# High-Level Design (HLD): AML Investigation & Auditable STR Generation Platform

A plain-English architectural guide for an auditable Anti-Money Laundering (AML) investigation and FIU-IND Suspicious Transaction Report (STR) drafting platform built on a single **PostgreSQL 17.12 + pgvector 1.0.0** database, **FastAPI + LangGraph**, **OpenSanctions**, and **Gemini**.

---

## 1. Problem & Goals

### The Problem
Legacy rule-based Transaction Monitoring Systems (TMS) evaluate isolated transactions against static thresholds. As a result, banks face **85%–95% false-positive alert rates**, while compliance analysts spend 20–60 minutes per alert stitching together transaction ledgers, multi-hop fund flows, sanctions watchlists, and PMLA/FIU-IND regulatory rules. Under India's **Prevention of Money Laundering Act (PMLA), 2002**, reporting entities must file an evidence-backed STR with **FIU-IND** within **7 working days** of establishing reasonable grounds of suspicion.

Standard vector-only RAG chatbots cannot solve this problem: they cannot run exact decimal aggregations, compute 90-day velocity baselines, or trace 3–4 hop circular money flows—and unguarded LLMs frequently hallucinate transaction IDs, amounts, or statutory references.

### Core System Goals
1. **Single-Database Simplicity:** Store the transaction ledger, precomputed baselines, hybrid RAG chunks (`pgvector` + `tsvector`), local watchlists (`pg_trgm`), PII token maps, and append-only audit logs inside **PostgreSQL 17.12**—eliminating dual-write sync bugs and heavy local infrastructure.
2. **Deterministic Detection First:** Compute velocity Z-scores, structuring bands, fan-in/fan-out, pass-through ratios, and 72-hour multi-hop cycles in SQL before invoking any generative model.
3. **Fail-Closed Compliance Gating:** Auto-close low-risk noise only when every check succeeds; route SQL timeouts, watchlist timeouts, or thin evidence straight to a manual review queue.
4. **Privacy-Preserving Synthesis:** Mask customer names, account numbers, and bank identifiers locally before calling Gemini, and re-hydrate real identifiers only inside the local API and analyst workspace.
5. **Zero Fabricated Citations:** Verify every `[TX:...]`, `[OS:...]`, and `[RULE:...]` tag and every decimal amount against raw PostgreSQL rows before an analyst ever sees a draft.
6. **Human-in-the-Loop Governance:** Analysts inspect interactive fund-flow graphs, click inline citations to view raw evidence, edit the Grounds of Suspicion (`GS1`), and sign off before exporting FIU-IND JSON/XML packages.

---

## 2. System Architecture & Security Model

The platform uses **one database** (PostgreSQL 17.12) and **two external APIs on the request path** (OpenSanctions for live screening, Gemini for structured STR drafting).

```mermaid
flowchart LR
  src["1. Data Sources<br/>IBM HI-Small Ledger · PMLA & FIU-IND Text · Local UAPA CSV"]
  etl["2. Batch Ingest (aml_migrate)<br/>COPY numeric(18,2) · Account Indexes · Baselines · fastembed"]
  pg["3. PostgreSQL 17.12 (System of Record)<br/>Ledger · Baselines · pgvector 1.0 · tsvector · pg_trgm · Audit"]
  api["4. FastAPI + LangGraph (aml_api)<br/>Motif SQL · Hybrid RRF · PII Mask · Citation Verifier"]
  ui["5. Analyst Workspace (React + Cytoscape)<br/>Alert Queue · Graph <=150 Nodes · GS1 Sign-Off · JSON/XML"]
  os["OpenSanctions API<br/>/match + Short TTL Cache"]
  gem["Gemini API (google-genai)<br/>Structured STR JSON from Masked Pack"]

  src -->|Files| etl
  etl -->|Direct DSN| pg
  pg -->|Pooled asyncpg| api
  api -->|SSE + REST| ui
  api -->|Screen| os
  api -->|Masked Draft| gem
```

### Technology Stack

| Component | Version / Pin | Role |
| --- | --- | --- |
| **Database** | PostgreSQL 17.12 | System of record (supported through Nov 2029). Hosted on Neon or native Postgres 17. |
| **Vector Search** | `pgvector` 1.0.0 | Stores 384-dim embeddings in `statute_chunks`. Exact nearest neighbor until corpus > 50K rows. |
| **Keyword Search** | `tsvector` + GIN | Built-in full-text search weighted across `section` (A) and `body` (B). |
| **Fuzzy Matching** | `pg_trgm` + GIN | Fuzzy matching on local UAPA watchlist names (`watchlist_names`). |
| **Backend API** | FastAPI, LangGraph, `asyncpg` | Pool of 10 connections, 5-second `statement_timeout`, raw SQL for hop/fusion queries. |
| **Embeddings** | `BAAI/bge-small-en-v1.5` (`fastembed`) | 384-dim ONNX embeddings run locally at index and query time (no PyTorch). |
| **Drafting LLM** | Gemini (`google-genai`) | Structured JSON output for FIU-IND STR sections, called only after deterministic gates pass. |
| **External Screening** | OpenSanctions `/match` | Live sanctions and PEP screening with short TTL cache + local UAPA fallback. |
| **Frontend** | React, Tailwind, Cytoscape.js | 3-pane investigator workspace with interactive subgraph capped at 150 nodes. |

### Defense-in-Depth Security & Privacy Model
* **Role Separation at the DB Layer:**
  * `aml_migrate`: Runs one-time `CREATE`, `COPY`, and index builds over a direct connection.
  * `aml_api`: Has `SELECT` on ledger, baselines, and chunks, and `INSERT`-only on `investigation_events` and `token_maps`. `UPDATE` and `DELETE` on `investigation_events` are explicitly revoked. Cannot read ground-truth `eval_labels`.
  * `aml_audit`: Read-only access to `investigation_events` for compliance review and export.
* **PII Tokenization Boundary:** Account IDs, bank codes, and party names are replaced with deterministic tokens (`ACCT_####`, `ENTITY_####`) stored in `token_maps` under the `investigation_id`. The token map is never placed in LangGraph state or sent to Gemini.
* **Exact Decimal Preservation:** Transaction amounts are stored as `numeric(18,2)` and passed as exact decimal strings so floating-point rounding never breaks citation verification.
* **Transport & Timeout Hygiene:** TLS enforced on all database and API connections; 5-second SQL `statement_timeout` prevents runaway recursive walks from starving the pool.

---

## 3. Data & Retrieval Architecture

### Core PostgreSQL Tables
* `transactions`: Normalized ledger (`tx_id`, `ts`, `from_account`, `to_account`, `amount numeric(18,2)`, `currency`, `payment_format`) with canonical `BANK:ACCOUNT` identifiers and composite B-tree indexes on `(from_account, ts)` and `(to_account, ts)`.
* `eval_labels`: Isolated ground-truth table (`tx_id`, `is_laundering`) inaccessible to `aml_api` to prevent accidental leakage.
* `account_baselines` & `daily_stats`: Precomputed 90-day per-currency mean/std/count baselines and dashboard aggregates so live requests and charts never full-scan millions of rows.
* `statute_chunks`: Heading-chunked PMLA rules, FIU-IND red-flag indicators, and adverse media with `tsv` (`tsvector`, weighted `section` + `body`) and `embedding` (`vector(384)`). Transaction rows are never embedded.
* `watchlist_names`: Local India MHA/UAPA watchlist indexed with `gin_trgm_ops`.
* `investigation_events`: Append-only JSONB audit log indexed on `(investigation_id, ts)`.
* `token_maps`: Local-only reversible PII mapping keyed by `(investigation_id, token)`.

### Hybrid Retrieval (One-Query RRF)
1. Embed the investigation typology query locally with `bge-small-en-v1.5` (384 dims).
2. Execute a single SQL query combining the top-20 exact cosine hits (`embedding <=> $1`) and top-20 full-text hits (`ts_rank_cd(tsv, websearch_to_tsquery(...))`) via **Reciprocal Rank Fusion ($k = 60$)**.
3. Return the **top 6** chunks (`chunk_id`, `source`, `section`, `body`, `rrf`) directly to the evidence pack. *(An optional HNSW index is added only if adverse-media rows exceed ~50,000.)*

### Multi-Hop Motif Detection
* **Indexed Aggregates:** 90-day velocity Z-score (per currency), 24-hour structuring band counts, fan-out/fan-in counterparty dispersion, and short-dwell pass-through ratios run as fast B-tree index lookups.
* **Bounded Recursive Walk:** A `WITH RECURSIVE` query traces 3–4 hop closed cycles within 72 hours using forward-moving timestamps, a visited-path array, and a `LATERAL LIMIT 200` per hop to contain hub accounts. Any query exceeding the 5-second `statement_timeout` fails closed into the manual queue.

---

## 4. Core Investigation Pipeline (LangGraph)

### Workflow Overview

```mermaid
flowchart TD
  alert["1. Alert Trigger<br/>Precomputed Z-score, structuring, or daily candidate"]
  account["2. Account Lookup<br/>Canonical bank:account equality"]
  enrich["3. Parallel Enrich (asyncio.gather)<br/>Motif SQL · Hybrid RRF Top 6 · OpenSanctions /match"]
  gate{"4. Hard Signal or<br/>Score >= 40?"}
  closed["Auto-Close<br/>All checks succeeded; rationale logged"]
  evidence{"5. Sufficient Evidence?<br/>All checks OK & >= 3 txns"}
  queue["Manual Review Queue<br/>Timeout, SQL error, or thin evidence"]
  mask["6. PII Tokenization<br/>Mask parties to token_maps; keep literal tx_ids & amounts"]
  draft["7. Gemini Structured Draft<br/>FIU-IND JSON with TX, OS & RULE citations"]
  verify{"8. Citations &<br/>Amounts Exact?"}
  review["9. Local Re-Hydration & HITL Review<br/>Analyst inspects graph, clicks citations, edits GS1"]
  approve{"10. Approve STR?"}
  export["FIU-IND Export<br/>JSON + XML + Locked Audit Event"]
  dismiss["Dismiss False Positive<br/>Reason logged for threshold tuning"]

  alert --> account --> enrich --> gate
  gate -->|No| closed
  gate -->|Yes| evidence
  evidence -->|No| queue
  evidence -->|Yes| mask --> draft --> verify
  verify -->|Retry <= 2| draft
  verify -->|2 Failures| queue
  verify -->|Yes| review --> approve
  approve -->|Yes| export
  approve -->|No| dismiss
```

### Runtime Sequence

```mermaid
sequenceDiagram
  actor UI as React + Cytoscape UI
  participant API as FastAPI + LangGraph
  participant PG as PostgreSQL 17
  participant OS as OpenSanctions
  participant GEM as Gemini API

  UI->>API: POST /investigations/{id}/run (SSE)
  API->>PG: Fetch 90-day baseline (account, currency)
  PG-->>API: mean_amt, std_amt, n_90d
  par Parallel Enrichment
    API->>PG: Motif aggregates + 4-hop 72h cycle CTE
    API->>PG: Hybrid RRF (pgvector + tsvector) top 6
    API->>OS: /match party names (+ local UAPA pg_trgm)
  end
  PG-->>API: Motifs, transactions, statute chunks
  OS-->>API: Watchlist scores (or timeout -> fail closed)
  Note over API: Gate: Hard signal or score >= 40 & evidence OK
  API->>PG: INSERT token_maps (masked parties)
  loop Citation Verification (max 2 retries)
    API->>GEM: Masked evidence pack + literal tx_ids/amounts
    GEM-->>API: Structured FIU-IND STR JSON
    API->>API: Verify every TX/OS/RULE id & exact decimal amount
  end
  API->>PG: INSERT investigation_events (append-only)
  API-->>UI: Re-hydrated GS1 draft + subgraph (<=150 nodes)
  UI->>API: POST /decision (Approve or Dismiss)
  API->>PG: Append signed decision event
  API-->>UI: FIU-IND JSON & XML package
```

### Deterministic Risk Scorecard & Gating
* **Hard Escalate (Immediate):** Sanctions/PEP/UAPA match; 3–4 hop closed cycle within 72 hours; or any motif combined with a 90-day velocity Z-score $\ge 3$.
* **Point-Based Scoring (Draft Threshold $\ge 40$):** Velocity $z \ge 3$ (+25), Velocity $z \ge 2$ (+10), 24h structuring band (+20), Fan-out/fan-in (+20), Pass-through (+20), Retrieved FIU-IND typology chunk (+10).
* **Fail-Closed Abstention:** Any OpenSanctions timeout, 5-second SQL timeout, `< 3` verified transactions, or citation verification failure after 2 retries routes directly to the **Manual Review Queue**.

---

## 5. Product Views

### 1. Analyst Investigation Workspace (3-Pane UI)
* **Left Rail — Alert Queue:** Filterable by status (`Pending Review`, `Manual Queue`, `Auto-Closed`, `Escalated`, `Dismissed`) with transparent risk-score and hard-signal badges.
* **Center Canvas — Interactive Fund-Flow Graph:** Powered by **Cytoscape.js** and hard-capped at **150 priority-sorted nodes** so older laptops stay responsive. Highlights circular loops, pass-through hops, and watchlist-matched entities.
* **Right Pane — STR Editor & Evidence Drawer:** Displays the re-hydrated FIU-IND `GS1` Grounds of Suspicion. Every `[TX:...]`, `[OS:...]`, and `[RULE:...]` tag renders as a clickable pill that highlights the corresponding edge/node on the graph and fetches the exact primary-key row or statute chunk in the evidence drawer. Includes a permanent banner: *"Compliance Decision Support Only — Human Sign-Off Required Before Filing."*

### 2. Compliance & Governance View
* **Audit Trail Inspector:** Chronological, read-only view of `investigation_events` showing exact SQL signals, retrieved chunks, screening status, retry counts, and analyst decisions.
* **Macro Analytics Dashboard:** Reads `daily_stats` to display transaction volume trends, alert conversion rates, false-positive dismissal reasons, and threshold backtesting without scanning the raw ledger.

---

## 6. Evaluation Plan & Success Metrics

Thresholds are tuned on a **time-based split** of the dataset and frozen before running the citation audit.

| Evaluation Dimension | Metric | Baseline / Comparison | Target Outcome |
| --- | --- | --- | --- |
| **Motif & Anomaly Detection** | Precision, Recall, F1 (reported alongside positive rate) | Static single-transaction threshold vs. SQL Motifs + Recursive Cycle | Higher F1 and recall on multi-hop laundering patterns |
| **Hybrid Retrieval Quality** | nDCG@5, Recall@10 on curated PMLA/FIU-IND queries | Dense-only vs. BM25-only vs. Hybrid RRF (plus opt-in Jina reranker eval) | Hybrid RRF outperforms single-leg baselines |
| **Citation Faithfulness** | Fabricated TX/OS/RULE ID rate & decimal amount mismatch rate | Unverified LLM draft vs. Verifier-gated 2-retry loop | **0.0%** fabricated IDs or amount mismatches in approved drafts |
| **Abstention Reliability** | Abstention accuracy on injected timeouts & sparse alerts | Naive fail-open pipeline vs. Fail-closed gate | **100%** routing to Manual Queue on timeout or thin evidence |
| **Latency & Resource Footprint** | p50 / p95 investigation latency & peak local RAM | Full-table scan vs. indexed aggregates + precomputed baselines | **< 8 sec** end-to-end; **< 500 MB** local backend RAM |