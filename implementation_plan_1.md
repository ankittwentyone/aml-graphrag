# Implementation Plan: AML Investigation & Auditable STR Generation Platform

## Execution Rules
- Read `README.md`, `docs/aml-architecture.md`, `high_level_design_hld.md`, `docker-compose.yml`, and `backend/sql/01_schema.sql` before making any edits.
- Execute the 4 phases **strictly in order**. Do not begin a new phase until all verification checks in the current phase pass with real terminal output.
- Do not stub out SQL queries, skip tests, or weaken fail-closed compliance rules.
- Target host constraints: **Windows, 8 GB RAM**. Keep Docker/PostgreSQL memory usage conservative.

---

## Phase 1: Resource Hardening, Schema Audit & Data Pipelines

### 1. Resource & Dependency Setup
- Update `docker-compose.yml` to add `mem_limit: 1536m` and tune PostgreSQL startup flags conservatively: `shared_buffers=256MB`, `work_mem=16MB`, `maintenance_work_mem=128MB`.
- Add `httpx`, `psycopg[binary]`, and `pytest` to `backend/requirements.txt` and install them into `backend/.venv`.

### 2. Audit & Patch `backend/sql/01_schema.sql`
- Confirm `statute_chunks.tsv` weights both `section` (weight `A`) and `body` (weight `B`) so codes like `RF-04` or `Rule 3(1)(D)` match full-text search.
- Confirm canonical `(bank, account)` keys are consistent across `transactions` (`from_account`, `to_account`), `tx_from_ts`, `tx_to_ts`, and `account_baselines`.
- Confirm `eval_labels` is completely separate from `transactions` and that `aml_api` has **no** `SELECT` privilege on `eval_labels`.
- Confirm `investigation_events` has an index on `(investigation_id, ts)` and that `aml_api` is insert-only (no `UPDATE` or `DELETE`).
- Confirm `alerts`, `investigations`, and `daily_stats` tables exist to support `/api/alerts`, `/api/investigations`, and `/api/analytics/daily`.

### 3. Build Data Pipelines (`pipelines/`, connecting as `aml_migrate`)
- **`pipelines/01_load_transactions.py`**:
  - Stream `data/raw/HI-Small_Trans.csv` via `psycopg` `COPY` using exact `numeric(18,2)` amounts, splitting duplicate CSV `Account` columns into canonical `from_account` and `to_account`, and routing `Is Laundering` strictly to `eval_labels`.
  - Support `--max-rows N` and `--generate-sample` (generates a realistic ~5,000-transaction synthetic dataset containing known 3-hop 72-hour cycles, structuring bands, fan-in/fan-out, rapid pass-through, and clean accounts so the pipeline can be verified immediately if `HI-Small_Trans.csv` is not yet in `data/raw/`).
  - Build `tx_from_ts` and `tx_to_ts` **after** `COPY` completes.
  - Populate `account_baselines` (using a rolling prior window appropriate for the dataset's actual timespan rather than assuming 90 days when `HI-Small` spans ~10 days), `daily_stats`, and initial candidate `alerts` via `INSERT ... SELECT`.
- **`pipelines/02_seed_watchlists_and_pmla.py`**:
  - Create clean starter compliance files if missing: `data/raw/local_uapa.csv` (10–15 sample watchlist/test entries) and `data/pmla/*.md` covering PMLA Section 12, Rule 3, and FIU-IND Red Flag Indicators (structuring, circular layering, rapid pass-through, fan-out/fan-in, sanctions hits).
  - Load `watchlist_names` (`pg_trgm`) and split PMLA Markdown by headings, embed at 384 dimensions with `fastembed` (`BAAI/bge-small-en-v1.5`), and insert into `statute_chunks`.

### 4. Phase 1 Verification Gate
- Recreate/apply the schema cleanly and run both pipeline scripts (use `data/raw/HI-Small_Trans.csv` if present, otherwise `--generate-sample`).
- Run `docker exec` `psql` row-count checks across all tables and run `EXPLAIN (ANALYZE, BUFFERS)` on a single-account lookup to confirm index usage.
- Verify `GET /health/db`, `GET /api/alerts`, and `GET /api/analytics/daily` return real rows.

---

## Phase 2: Raw SQL Motifs, Hybrid RRF & Compliance Services

Follow `docs/aml-architecture.md` strictly. Do not use an ORM on hop or fusion queries.

### 1. Database Query Layer (`backend/app/db/postgres.py`)
Use the `asyncpg` pool as `aml_api` with a 5-second `statement_timeout`:
- `get_account_baseline_and_zscore(account, currency)`: read `account_baselines` and recent window; compute velocity z-score per currency.
- `get_typology_aggregates(account, ref_ts)`: compute 24-hour structuring band count, fan-out/fan-in distinct counterparties + amount dispersion, and rapid pass-through (inbound/outbound sums close in amount within short dwell time, distinct counterparties).
- `find_cycles_72h(account, ref_ts)`: `WITH RECURSIVE` 3–4 hop closed-cycle walk within 72 hours, timestamps strictly moving forward, `CROSS JOIN LATERAL (... ORDER BY ts LIMIT 200)` per hop to contain hub accounts, and `text[]` visited-path tracking to prevent 2-hop ping-pong loops. Catch `QueryCanceledError` (5-second timeout) and return a structured `timed_out=True` result.
- `get_subgraph_edges(account, max_nodes=150)`: fetch bounded 2-hop ego-network nodes and edges capped at 150 nodes for Cytoscape.
- `hybrid_rrf_search(query_embedding, query_text, top_k=6)`: single SQL query with `WITH dense AS MATERIALIZED` (exact cosine `<=>`, limit 20) and `WITH sparse AS MATERIALIZED` (`ts_rank_cd` + `websearch_to_tsquery`, limit 20), RRF `k=60`, joined with `statute_chunks` to return `chunk_id, source, section, body, rrf`.
- `fuzzy_watchlist_lookup(party_name)`: `pg_trgm` similarity query against `watchlist_names`.
- `get_transactions_by_ids(tx_ids)` and append-only `insert_investigation_event(investigation_id, kind, payload)`.

### 2. Compliance Services (`backend/app/services/`)
- **`opensanctions.py`**: async `httpx` client calling OpenSanctions `/match` with short in-memory TTL cache + local `watchlist_names` check. Any HTTP error or timeout **must** return `status="FAILED"` (never silently clean).
- **`retrieval.py`**: embed investigation typology query using pinned `fastembed` (`BAAI/bge-small-en-v1.5`) in `asyncio.to_thread` and call `hybrid_rrf_search`.
- **`risk_score.py`**: deterministic scorecard with config weights matching `docs/aml-architecture.md`:
  - Hard escalates: sanctions/PEP match, 3–4 hop 72-hour cycle, or any motif + `z >= 3`.
  - Soft points: `z >= 3` (+25), `z >= 2` (+10), structuring (+20), fan-out/fan-in (+20), pass-through (+20), FIU typology chunk (+10); draft threshold `>= 40`.
  - Any SQL timeout or screening failure forces `MANUAL_QUEUE` with zero auto-close.
- **`pii_guard.py`**: deterministic column tokenization replacing account, bank, and party names with `ACCT_####` / `BANK_####` / `PARTY_####`, persisting mappings in PostgreSQL `token_maps` under `investigation_id`. Keep `tx_id` and exact `numeric(18,2)` decimal strings literal. Provide `rehydrate(investigation_id, text)`.
- **`llm_drafter.py`**: call `google-genai` with strict Pydantic JSON schema (`STRDraft` with `subject_summary`, `detected_typology`, `grounds_of_suspicion_gs1` list of cited claims, `recommended_action`) over **only** the masked evidence pack.
- **`citation_verifier.py`**: closed-world deterministic validator verifying:
  - Every `[TX:...]` tag exists in the investigation's evidence pack.
  - Every monetary amount associated with a cited transaction matches the exact `numeric(18,2)` decimal string from PostgreSQL.
  - Every `[OS:...]` tag exists in this investigation's screening result.
  - Every `[RULE:...]` tag exists in the top-6 retrieved chunks and any quoted statute span is an exact substring of that chunk's `body` or `section`.
- **`str_exporter.py`**: generate compliant FIU-IND structured JSON and XML reports containing the rehydrated GS1 narrative, transaction annex, and audit trail.

### 3. Phase 2 Verification Gate
- Write `pytest` tests in `backend/tests/test_services.py` covering: SQL motifs on known cycle/structuring/clean accounts, `EXPLAIN (ANALYZE)` index checks, Hybrid RRF ranking, OpenSanctions timeout -> fail-closed behavior, PII mask/rehydrate round-trip (confirming raw PII is absent from masked payload), and Citation Verifier catching fabricated TX IDs and off-by-one-cent amounts.
- Run `pytest` and resolve all failures.

---

## Phase 3: LangGraph Orchestration & Full Backend API

### 1. Fixed 8-Node LangGraph Engine (`backend/app/agent/`)
Implement `state.py`, `nodes.py`, and `graph.py`:
- `InvestigationState` **must not** store raw `token_maps` (only `investigation_id`, evidence pack, scores, masked draft, verification errors, retry count, and final status).
- Implement the 8 nodes from `docs/aml-architecture.md`:
  1. **`baseline`**: fetch account baseline + currency z-score.
  2. **`enrich`**: `asyncio.gather` running SQL motifs + subgraph fetch, hybrid RRF top-6 retrieval, and OpenSanctions/local UAPA screening. Record any timeout/error explicitly.
  3. **`gate`**: apply `risk_score.py` and evidence completeness check (all queries succeeded **and** `>= 3` transactions). Route to `AUTO_CLOSED` (append audit log, `END`), `MANUAL_QUEUE` (append audit log, `END`), or `mask`. Gemini is **never** called for `AUTO_CLOSED` or `MANUAL_QUEUE`.
  4. **`mask`**: tokenize parties/accounts/banks into `token_maps` and produce masked evidence pack.
  5. **`draft`**: call `llm_drafter.py` with masked pack (and prior `citation_errors` if retrying).
  6. **`verify`**: run `citation_verifier.py`. Conditional edge: if errors and `retry_count < 2` -> retry `draft`; if still failing after 2 retries -> `MANUAL_QUEUE` (log & `END`); if valid -> `interrupt`.
  7. **`interrupt`**: rehydrate the verified draft locally in the API process, store `PENDING_REVIEW` state, append `DRAFT_VERIFIED` event to `investigation_events`, and pause for analyst sign-off.
  8. **`export`**: invoked on analyst approval; lock audit event (`STR_APPROVED`) and generate FIU-IND JSON + XML export.

### 2. FastAPI Routers (`backend/app/routers/`)
- `POST /api/investigations/{id}/run`: execute LangGraph up to completion or `PENDING_REVIEW` (supporting SSE progress events or structured JSON response with stage timings).
- `GET /api/investigations/{id}`: return current status, risk score breakdown, motifs, top-6 statute chunks, screening results, and rehydrated STR draft.
- `GET /api/investigations/{id}/graph`: return Cytoscape-ready `{nodes, edges, cycle_tx_ids}` capped at `<= 150` nodes.
- `GET /api/investigations/{id}/evidence/{tx_id}`: return exact raw `transactions` row by primary key (plus baseline context) for the UI evidence drawer.
- `POST /api/investigations/{id}/decision`: accept `{action: "APPROVE_STR" | "DISMISS_FP", edited_gs1, reason}`, append an immutable audit event (`STR_APPROVED` or `STR_DISMISSED`), and update investigation status.
- `GET /api/investigations/{id}/export?format=json|xml`: return downloadable FIU-IND JSON or XML package (blocked unless status is `STR_APPROVED`).

### 3. Phase 3 Verification Gate
- Write end-to-end API integration tests in `backend/tests/test_investigation_flow.py` (mocking Gemini and OpenSanctions deterministically for offline reliability) verifying all 4 paths:
  1. Low-risk clean account -> `AUTO_CLOSED` (0 LLM calls).
  2. OpenSanctions timeout -> `MANUAL_QUEUE` (fail-closed).
  3. Hallucinated citation twice -> `MANUAL_QUEUE` (export blocked).
  4. High-risk cycle -> masked prompt verified -> valid citations -> rehydrated `PENDING_REVIEW` -> analyst `APPROVE_STR` -> JSON & XML export succeeds + append-only `investigation_events` verified.
- Run `pytest` and smoke-test live endpoints with Uvicorn.

---

## Phase 4: Interactive React Workspace & Evaluation Suite

### 1. Frontend Workspace (`frontend/src/`)
- Update `api/client.ts` with typed functions for all `/api/alerts`, `/api/investigations/*`, `/api/analytics/daily`, and `/api/audit/events` endpoints.
- Complete `App.tsx` as a 3-pane investigator workspace + Analytics & Audit tab:
  - **Left Pane (`AlertQueue`)**: alerts with risk badges, trigger motif, status filter chips (`OPEN`, `PENDING_REVIEW`, `MANUAL_QUEUE`, `AUTO_CLOSED`, `STR_APPROVED`, `STR_DISMISSED`), and a "Run Investigation" button showing live stage progress.
  - **Center Pane (`FundFlowGraph.tsx`)**: renders the `<= 150`-node Cytoscape.js subgraph; color-codes seed account, counterparties, watchlist hits, and highlights detected 3–4 hop cycle edges; supports external selection/zoom when a citation pill is clicked.
  - **Right Pane (`StrEditorPanel` + `EvidenceDrawer`)**: renders the rehydrated GS1 narrative where every `[TX:...]`, `[OS:...]`, and `[RULE:...]` tag is a clickable pill. Clicking a `[TX:...]` pill highlights the edge in Cytoscape **and** fetches `/api/investigations/{id}/evidence/{tx_id}` into the evidence drawer; clicking `[RULE:...]` displays the exact retrieved PMLA chunk. Include editable GS1 text, Approve & Export (download JSON / XML buttons), and Dismiss False Positive (with reason input).
  - **Analytics & Audit Tab**: renders `daily_stats` volume/alert trends and the append-only `investigation_events` audit timeline.

### 2. Quantitative Evaluation Suite (`eval/`)
- **`eval/eval_graph_detection.py`**: connect as a read-capable eval user to `eval_labels`, evaluate SQL motifs and composite scorecard on a chronological split (explicitly inspecting and handling IBM `HI-Small`'s post-Sep-10 tail artifact so metrics are not inflated), freeze thresholds on the validation split, and print Precision, Recall, F1, and dataset positive rate.
- **`eval/eval_retrieval_rrf.py`**: benchmark Dense-only (`pgvector`) vs. BM25-only (`tsvector`) vs. Hybrid RRF (plus optional `--use-jina` flag) on a 25-query PMLA/FIU-IND test JSON (`eval/pmla_queries.json`), printing nDCG@5 and Recall@10.
- **`eval/eval_citation_audit.py`**: run a test batch through the citation verifier and abstention gate, reporting fabricated citation rate, amount mismatch rate, and abstention accuracy.

### 3. Final Verification & Documentation Update
- Run `npm run build` in `frontend/` and confirm zero TypeScript/Vite build errors.
- Run `pytest` in `backend/` and run all 3 `eval/` scripts, reporting the output tables.
- Update `README.md` to reflect the completed features, add `LIMITATIONS.md` to the docs list, and remove redundant `npm install` from the daily run instructions.