# AML investigation workspace

Local FIU-IND STR workspace: FastAPI, LangGraph, React, and PostgreSQL 17 with pgvector. Motif SQL, hybrid statute retrieval, citation checks, and analyst sign-off run against the database. Gemini drafting and live OpenSanctions matching stay off until the API keys in `backend/.env` are set.

## Machine check

Already on this machine before setup:

| Tool | Version | Used for |
| --- | --- | --- |
| Windows | 10.0.26300 | Host |
| Git | 2.51.0 | Source control |
| Python | 3.12.4 (`python` on PATH). 3.13.14 is also installed and unused. | Backend |
| pip | 26.2 | Python packages |
| Node.js | 24.18.0 | Frontend |
| npm | 11.16.0 | Frontend packages |
| Docker CLI and Desktop | 27.3.1 | PostgreSQL container. The engine was stopped; Desktop was started during setup. |
| winget | 1.30.320 | Available, not used |

Not installed, and not required for this layout: pnpm, Yarn, uv, Poetry, Chocolatey, a native `psql` client.

## What setup installed

- Python virtualenv at `backend/.venv` and the packages in `backend/requirements.txt`.
- Frontend packages, including Tailwind CSS and Cytoscape.js. `frontend/node_modules` is already installed.
- Docker image `pgvector/pgvector:pg17`, container `aml-postgres`, host port 5432, database `aml`.
- Schema in `backend/sql/01_schema.sql`, applied by the container on first boot.

Local database passwords are development defaults. They are not production credentials.

| Role | Login | Purpose |
| --- | --- | --- |
| `aml_admin` | `aml_admin_dev` | Container superuser. Migrations and first boot. |
| `aml_migrate` | `aml_migrate_dev` | Ledger load, baselines, embeddings, and offline evaluation. Owns the tables. |
| `aml_api` | `aml_api_dev` | API pool. `statement_timeout` 5 seconds. No access to `eval_labels`. Insert-only on `investigation_events`. |
| `aml_audit` | `aml_audit_dev` | Read-only on `investigation_events`. |

## Run

From the repository root:

```powershell
docker compose up -d
```

Backend, from `backend`:

```powershell
.\.venv\Scripts\python.exe -m uvicorn app.main:app --reload --host 127.0.0.1 --port 8000
```

Frontend, from `frontend`:

```powershell
npm run dev
```

- API: http://127.0.0.1:8000
- OpenAPI: http://127.0.0.1:8000/docs
- UI: http://127.0.0.1:5173

If `backend/.env` or `frontend/.env` is missing, copy the matching `.env.example` first. Stop the database with `docker compose stop`. `docker compose down -v` deletes the data volume and re-runs the schema on the next start.

## Load data

From `pipelines`. `HI-Small_Trans.csv` is loaded when it is in `data/raw/`. If it is absent, the loader writes a synthetic ledger and says so.

```powershell
cd pipelines
..\backend\.venv\Scripts\python.exe 01_load_transactions.py
..\backend\.venv\Scripts\python.exe 02_seed_watchlists_and_pmla.py
```

`--generate-sample` forces the synthetic ledger. `--max-rows N` stops the IBM file early. Account keys are `BANK:ACCOUNT`. `Is Laundering` is stored only in `eval_labels`.

The current database is the synthetic ledger: 4,415 transactions, 35 labeled positives, 8 daily rows, 12 watchlist names, and 7 statute chunks. The original load produced 5 alerts. Later investigation tests added a clean-account alert for `10:9001`.

## Investigation workspace

The UI lists alerts, runs an investigation, draws the subgraph, and opens a ledger row or statute chunk from a citation. Approve and export stay disabled until the investigation is `PENDING_REVIEW`. Export stays blocked until `STR_APPROVED`.

A live run with `OPENSANCTIONS_API_KEY` unset returns `MANUAL_QUEUE` and does not call Gemini. Set both keys before a live draft.

`pytest` from `backend` reported 12 passed. `npm run build` completed with no TypeScript errors.

## Evaluation

From `eval`, using the backend virtualenv:

```powershell
..\backend\.venv\Scripts\python.exe eval_graph_detection.py
..\backend\.venv\Scripts\python.exe eval_retrieval_rrf.py
..\backend\.venv\Scripts\python.exe eval_citation_audit.py
```

These figures are from the synthetic ledger. They are not IBM HI-Small performance.

- Graph detection, chronological test split: 18 accounts, 5 positives, precision 0.250, recall 0.800, F1 0.381. Transaction positive rate 0.0079. The validation split contained no positive accounts, because the planted patterns sit at the end of the synthetic timeline.
- Retrieval on 25 queries and 7 chunks: dense nDCG@5 0.891 and Recall@10 1.000; sparse nDCG@5 0.640 and Recall@10 0.620; hybrid nDCG@5 0.906 and Recall@10 1.000. Recall@10 is measured on a corpus smaller than 10 chunks.
- Citation audit: fabricated citation caught 1/1, amount mismatch caught 1/1, abstention accuracy 5/5.

`--use-jina` exits unless a separate 384-d Jina column exists. The stored embeddings are `BAAI/bge-small-en-v1.5`.

## Layout

```text
backend/               FastAPI, LangGraph, SQL, tests
frontend/              React workspace
pipelines/             Ledger COPY, baselines, watchlist, embeddings
eval/                  Detection, retrieval, and citation checks
data/pmla/             Statute markdown that gets embedded
docs/aml-architecture.md
LIMITATIONS.md
implementation_plan_1.md
```

## API

| Method | Path | Behavior |
| --- | --- | --- |
| GET | `/health/db` | Postgres version, pgvector version, and current role. |
| GET | `/api/alerts` | Alert queue. Optional `status` filter. |
| GET | `/api/investigations?alert_id=` | Latest investigation for an alert, if one exists. |
| POST | `/api/investigations` | Open an investigation for an alert. |
| POST | `/api/investigations/{id}/run` | Run the investigation graph. |
| GET | `/api/investigations/{id}` | Status, motifs, chunks, screening, and the stored draft. |
| GET | `/api/investigations/{id}/graph` | Subgraph capped at 150 nodes, plus cycle transaction ids. |
| GET | `/api/investigations/{id}/evidence/{tx_id}` | Ledger row and the sender baseline. |
| POST | `/api/investigations/{id}/decision` | `APPROVE_STR` or `DISMISS_FP`. |
| GET | `/api/investigations/{id}/export` | JSON or XML after approval. Otherwise HTTP 409. |
| GET | `/api/analytics/daily` | Rows from `daily_stats`. |
| GET | `/api/audit/events` | Append-only investigation events. |

Place `HI-Small_Trans.csv` in `data/raw/` and rerun the loader to replace the synthetic ledger. Limits are listed in `LIMITATIONS.md`.
