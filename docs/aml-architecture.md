# AML Investigation Architecture

Production shape for the FIU-IND STR system. PostgreSQL 17.12 holds the ledger, baselines, pgvector chunks, and the audit log. FastAPI runs a fixed LangGraph. Gemini drafts only after a deterministic gate. The analyst signs the rehydrated narrative.

One database. Two external APIs on the request path: OpenSanctions for screening, Gemini for the STR draft.

## Stack

| Piece | Pin | Role |
| --- | --- | --- |
| Engine | PostgreSQL 17.12 | System of record. Support through November 2029. |
| Vectors | pgvector 1.0.0 | Embeddings live in `statute_chunks`. Exact nearest neighbor until the corpus grows. |
| Keyword search | `tsvector` + GIN | Built-in full text on statute chunks. |
| Fuzzy names | `pg_trgm` | Local UAPA watchlist only. Ledger accounts match by equality. |
| API | FastAPI, LangGraph, asyncpg | Pool of 10. `statement_timeout` 5 seconds. No ORM on the hop or fusion queries. |
| Draft model | Gemini via `google-genai` | Structured STR JSON. Called only after the gate. |
| Embeddings | `bge-small-en-v1.5` (fastembed) | 384 dimensions, pinned. Local, at index time. |
| Screening | OpenSanctions `/match` | Short TTL cache, plus the local UAPA list. |
| UI | React, Cytoscape | Graph capped at 150 nodes. |

PostgreSQL 18.7 is acceptable when the host image already bundles pgvector 1.0. Skip PostgreSQL 19 until 19.1. Host the database on Neon or the official pgvector image for Postgres 17. Ingest uses the direct connection. The API uses the pooled connection.

On a laptop: `shared_buffers` around 2GB, `work_mem` 32MB, and `maintenance_work_mem` 512MB during the index build. This volume runs on the primary. A read replica is a later step.

## System architecture

```mermaid
flowchart LR
  src["Sources<br/>HI-Small 5.07M · PMLA and FIU text · local UAPA list"]
  etl["Batch ingest<br/>COPY · account indexes · baselines · fastembed"]
  pg["PostgreSQL 17.12<br/>Ledger · baselines · pgvector 1.0 · tsvector · audit"]
  api["FastAPI + LangGraph<br/>SQL motifs · RRF · mask · citation check"]
  ui["Analyst workspace<br/>Queue · Cytoscape ≤150 · GS1 sign-off · JSON/XML"]
  os["OpenSanctions<br/>/match with a short TTL cache"]
  gem["Gemini<br/>Structured STR JSON from a masked pack"]

  src -->|Files| etl
  etl -->|Load| pg
  pg -->|SQL| api
  api -->|SSE| ui
  api -->|Screen| os
  api -->|Draft| gem
```

The API role can read the ledger and insert audit rows. It cannot update or delete `investigation_events`.

## Layers

| Layer | Responsibility | What it stores or calls |
| --- | --- | --- |
| 1 · Sources | Files and lists the batch job reads | IBM HI-Small transactions and accounts. PMLA rules, FIU-IND red flags, adverse media. A small local UAPA CSV. |
| 2 · Ingest | One-time and refresh jobs | `COPY` into `transactions` as `numeric(18,2)`. Indexes on `(from_account, ts)` and `(to_account, ts)`. `INSERT` of `account_baselines` and `daily_stats`. Heading chunks embedded at 384 dimensions. |
| 3 · PostgreSQL 17 | System of record | `transactions`, `account_baselines`, `daily_stats`, `statute_chunks` (`tsvector` + `vector(384)`), `watchlist_names` (`pg_trgm`), `investigation_events`, `token_maps`. |
| 4 · Investigation engine | Fixed graph, no planner model | Aggregates for velocity, structuring, fan-in, fan-out, and pass-through. Recursive CTE for a 72-hour cycle. Hybrid RRF. Column tokenization. Gemini draft. Exact citation check. |
| 5 · Analyst workspace | Human sign-off | Alert queue, fund-flow graph capped at 150 nodes, citation pills, evidence drawer by transaction id, approve or dismiss, FIU JSON and XML. |

HNSW stays off until the corpus grows. Statute retrieval uses exact nearest neighbor on `vector(384)` plus a GIN full-text index, fused in SQL with reciprocal rank fusion, k = 60, top 6 chunks. Add an HNSW index with `vector_cosine_ops` when adverse-media rows pass about 50,000:

```sql
CREATE INDEX statute_chunks_emb ON statute_chunks
  USING hnsw (embedding vector_cosine_ops)
  WITH (m = 16, ef_construction = 64);
-- on that query only:
-- SET LOCAL hnsw.ef_search = 100;
```

Five million transaction rows stay one table. Monthly partitioning is the step to add when the table grows through tens of millions.

## Schema

Store amounts as `numeric(18,2)` at load time so the citation check can compare an exact decimal string. The IBM CSV repeats the account column. Name the two sides `from_account` and `to_account` in the `COPY` mapping.

Build `tx_from_ts` and `tx_to_ts` after the first `COPY`.

```sql
CREATE EXTENSION IF NOT EXISTS vector;
CREATE EXTENSION IF NOT EXISTS pg_trgm;

CREATE TABLE transactions (
  tx_id          text PRIMARY KEY,
  ts             timestamptz NOT NULL,
  from_bank      text NOT NULL,
  from_account   text NOT NULL,
  to_bank        text NOT NULL,
  to_account     text NOT NULL,
  amount         numeric(18,2) NOT NULL,
  currency       text NOT NULL,
  payment_format text,
  is_laundering  boolean
);

CREATE INDEX tx_from_ts ON transactions (from_account, ts);
CREATE INDEX tx_to_ts   ON transactions (to_account, ts);

CREATE TABLE account_baselines (
  account   text NOT NULL,
  currency  text NOT NULL,
  n_90d     integer NOT NULL,
  mean_amt  numeric NOT NULL,
  std_amt   numeric NOT NULL,
  PRIMARY KEY (account, currency)
);

CREATE TABLE statute_chunks (
  chunk_id  text PRIMARY KEY,
  source    text NOT NULL,
  section   text,
  body      text NOT NULL,
  tsv       tsvector GENERATED ALWAYS AS
              (to_tsvector('english', body)) STORED,
  embedding vector(384) NOT NULL
);

CREATE INDEX statute_chunks_tsv ON statute_chunks USING gin (tsv);

CREATE TABLE watchlist_names (
  name_id bigserial PRIMARY KEY,
  name    text NOT NULL,
  list    text NOT NULL
);

CREATE INDEX watchlist_names_trgm
  ON watchlist_names USING gin (name gin_trgm_ops);

CREATE TABLE investigation_events (
  event_id         bigserial PRIMARY KEY,
  investigation_id uuid NOT NULL,
  ts               timestamptz NOT NULL DEFAULT now(),
  kind             text NOT NULL,
  payload          jsonb NOT NULL
);

CREATE TABLE token_maps (
  investigation_id uuid NOT NULL,
  token            text NOT NULL,
  value            text NOT NULL,
  PRIMARY KEY (investigation_id, token)
);
```

`daily_stats` is the pre-aggregated table the dashboard reads, so chart loads do not scan the 5.07M-row ledger. Fill it in the same batch job as `account_baselines`.

### Roles

| Role | Allowed | Used by |
| --- | --- | --- |
| `aml_migrate` | `CREATE`, `COPY`, index builds | One-shot loader. Direct Neon DSN, not the pooler. |
| `aml_api` | `SELECT` on ledger, baselines, chunks. `INSERT` on events and token maps. | FastAPI pool. `statement_timeout` 5s. |
| `aml_audit` | `SELECT` on `investigation_events` | Export and review. No writers. |

```sql
REVOKE UPDATE, DELETE ON investigation_events FROM aml_api;
```

## Hybrid retrieval

Reciprocal rank fusion runs in one SQL statement. k = 60. Each leg returns 20 ids. The draft sees the top 6. Jina is an optional flag in the retrieval eval, not a call on this path.

Lock the embedding width to the model. `bge-small-en-v1.5` is 384 dimensions, so the column is `vector(384)`. Changing models means a new column and a re-embed. Cosine distance is `<=>`, the operator an HNSW index with `vector_cosine_ops` will serve later.

```sql
-- $1 embedding, $2 websearch query text
WITH dense AS MATERIALIZED (
  SELECT chunk_id,
         row_number() OVER (ORDER BY embedding <=> $1) AS rnk
  FROM statute_chunks
  ORDER BY embedding <=> $1
  LIMIT 20
),
sparse AS MATERIALIZED (
  SELECT chunk_id,
         row_number() OVER (
           ORDER BY ts_rank_cd(tsv, q) DESC) AS rnk
  FROM statute_chunks,
       websearch_to_tsquery('english', $2) q
  WHERE tsv @@ q
  LIMIT 20
)
SELECT COALESCE(d.chunk_id, s.chunk_id) AS chunk_id,
       COALESCE(1.0 / (60 + d.rnk), 0)
     + COALESCE(1.0 / (60 + s.rnk), 0) AS rrf
FROM dense d
FULL OUTER JOIN sparse s USING (chunk_id)
ORDER BY rrf DESC
LIMIT 6;
```

Transaction rows are never embedded.

## Multi-hop detection

Most typology signals are aggregates on the account/time index. The recursive walk is only for a closed cycle and a short layering chain. A hub account is contained with a lateral `LIMIT` of about 200 edges per hop.

| Signal | Query shape | Index |
| --- | --- | --- |
| 90-day velocity z-score | Read `account_baselines`. Compare the recent window mean to `mean_amt` and `std_amt`. One z per currency. | Primary key `(account, currency)` |
| Structuring band | Count payments in a band just under a round threshold, over 24 hours. | `tx_from_ts` |
| Fan-out / fan-in | `COUNT(DISTINCT counterparty)` and amount dispersion in a short window. | `tx_from_ts` / `tx_to_ts` |
| Pass-through | Inbound and outbound sums for one account, close in amount, dwell of a few hours, different counterparty. | Both account indexes |
| Cycle, 3–4 hops, 72 hours | `WITH RECURSIVE` walk, time moving forward, lateral limit about 200 edges per hop. A hit is a return to the origin at depth 3 or 4. | `tx_from_ts` |

A cycle query that misses the index hits the 5-second statement timeout and goes to the manual queue. That failure is abstention, the same as a sanctions timeout.

## Investigation workflow

Phase 1 triages in SQL. Phase 2 drafts only when the evidence pack can support a Grounds of Suspicion narrative.

```mermaid
flowchart TD
  alert["Alert<br/>Precomputed z-score, structuring count, or daily candidate"]
  account["Account lookup<br/>Equality on bank and account"]
  enrich["Parallel enrich<br/>Motif SQL · hybrid RRF top 6 · OpenSanctions /match"]
  gate{"Hard signal or score ≥ 40?"}
  closed["Auto-close<br/>Score and signals written to the audit log"]
  evidence{"Enough evidence?<br/>Queries succeeded and at least 3 transactions"}
  queue["Manual queue<br/>Timeout, failed SQL, or a thin pack"]
  mask["Tokenize parties<br/>Account, bank, and name. Amounts and tx ids stay literal"]
  draft["Gemini draft<br/>Structured JSON. Amounts copied as decimal strings"]
  verify{"Citations exact?"}
  review["Rehydrate and review<br/>Analyst edits the GS1. Tokens resolve locally"]
  approve{"Approve STR?"}
  export["FIU export<br/>JSON and XML. Audit row locked"]
  dismiss["Dismiss<br/>Reason stored for threshold review"]

  alert --> account --> enrich --> gate
  gate -->|No| closed
  gate -->|Yes| evidence
  evidence -->|No| queue
  evidence -->|Yes| mask --> draft --> verify
  verify -->|Retry ≤ 2| draft
  verify -->|2 failures| queue
  verify -->|Yes| review --> approve
  approve -->|Yes| export
  approve -->|No| dismiss
```

## Runtime sequence

One investigation request. Motif SQL, retrieval, and screening run together. The model is called only after the gate.

```mermaid
sequenceDiagram
  actor UI as React UI
  participant API as FastAPI
  participant PG as PostgreSQL 17
  participant OS as OpenSanctions
  participant GEM as Gemini

  UI->>API: POST /investigations/{id}/run
  API->>PG: Baseline for account and currency
  PG-->>API: 90-day mean, std, count
  Note over API: Parallel enrich. Await all three before the gate.
  API->>PG: Aggregates and 4-hop cycle
  API->>PG: Dense plus full-text, RRF top 6
  API->>OS: /match party names
  PG-->>API: Motifs, transactions, chunks
  OS-->>API: Scores, or a timeout
  Note over API: Hard signal or score ≥ 40 continues. Otherwise auto-close.
  API->>GEM: Masked pack, literal amounts and tx ids
  GEM-->>API: STR JSON with TX and RULE tags
  API->>PG: Every id in the pack, amount exact
  PG-->>API: Pass, or the mismatch list
  Note over GEM: Mismatch returns to Gemini at most twice, then the manual queue.
  API->>PG: INSERT investigation_events
  API-->>UI: Rehydrated GS1 and ≤150 nodes
  UI->>API: Approve or dismiss
  API->>PG: Sign-off and lock the export
  API-->>UI: FIU JSON and XML
```

## LangGraph nodes

1. **baseline** — Read `account_baselines` and the recent window. Z-score is per currency.
2. **enrich** — `asyncio.gather` of motif SQL, hybrid retrieval, and OpenSanctions. Record a failed call as failed.
3. **gate** — Auto-close, manual queue, or continue. Gemini is not invoked on the first two.
4. **mask** — Write the token map to `token_maps`. The map is not part of the prompt.
5. **draft** — `google-genai` structured output over the evidence pack only.
6. **verify** — Closed world. Conditional edge back to draft, at most twice, else the manual queue.
7. **interrupt** — Rehydrate in the API process. LangGraph pauses for the analyst.
8. **export** — On approve, write JSON and XML and append the locked audit event.

## Gate

Hard signals escalate on their own. Points order the queue and cover weaker combinations. Draft threshold is 40.

| Signal | Effect |
| --- | --- |
| Sanctions or PEP match | Hard escalate |
| Closed cycle, 3–4 hops, within 72 hours | Hard escalate |
| Any motif and a 90-day velocity z-score ≥ 3 | Hard escalate |
| Velocity z ≥ 3 alone | 25 points |
| Velocity z ≥ 2 | 10 points |
| Structuring band in 24 hours | 20 points |
| Fan-out or fan-in | 20 points |
| Pass-through | 20 points |
| Retrieved FIU typology chunk | 10 points |
| Screening timeout or SQL timeout | Manual queue, no auto-close |
| Citation mismatch after 2 retries | Manual queue, no export |

Auto-close only when no hard signal fired, the soft score is under 40, and baseline, walk, and screening all succeeded.

### Masking

| Field | Sent to Gemini | Checked how |
| --- | --- | --- |
| Account, bank, party name | `ACCT_####` token | Rehydrated only in the local editor and the local audit row |
| Transaction id | Literal | Must be a member of the evidence pack |
| Amount and currency | Exact decimal string | Must equal the `numeric(18,2)` value |
| Statute or red-flag sentence | Retrieved chunk text | Quoted span must be a substring of a returned chunk |
| Sanction hit | Hit id and matcher score | Id must be in this investigation’s match response |

The token map lives in `token_maps` under the investigation id. It is not in the prompt and not in LangGraph state. The model transcript keeps tokens. The compliance file keeps real identifiers, locally.

## Layout

```text
pipelines/
  01_schema.sql            # extensions, tables, roles
  02_load_transactions.py  # COPY, then the two account indexes, then baselines
  03_index_pmla.py         # heading chunks, fastembed, INSERT embedding + tsv

backend/app/db/postgres.py # asyncpg: baseline, aggregates, recursive walk,
                           # hybrid RRF, tx lookup, audit insert
backend/app/services/      # sanctions, risk_score, pii_guard,
                           # llm_drafter, citation_verifier, str_exporter
```

There is no DuckDB client, Neo4j client, or Jina client on the request path.

## Build order

1. **Schema and COPY.** Create the database on Postgres 17 with pgvector. Load HI-Small through `COPY` as `numeric(18,2)`. Build `tx_from_ts` and `tx_to_ts`. Fill `account_baselines` and `daily_stats` with `INSERT … SELECT`.
2. **Scorecard on SQL.** Velocity, structuring, fan-in, and fan-out run as aggregates. Confirm an investigation does a handful of index lookups with `EXPLAIN (ANALYZE, BUFFERS)`.
3. **Recursive cycle.** Add the 72-hour walk with a lateral cap. Timeouts land in the manual queue.
4. **Chunks and RRF.** Embed with one local model into `vector(384)`. The keyword leg is the GIN `tsvector`. The fusion query returns 6 chunk ids.
5. **Draft, verify, UI.** LangGraph gates, masking, and the citation loop. The evidence drawer loads the transaction by primary key.

Report motif precision and recall on the full HI-Small file, with the positive rate beside F1. Choose thresholds on a time-based split, then freeze them before the citation eval.
