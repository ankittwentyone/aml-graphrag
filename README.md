# AML investigation workspace

Local FIU-IND STR workspace: FastAPI, LangGraph, React, and PostgreSQL 17 with pgvector. Motif SQL, hybrid statute retrieval, citation checks, and analyst sign-off run against the database. Gemini drafting and live OpenSanctions matching stay off until the API keys in `backend/.env` are set.

Architecture notes are in `docs/aml-architecture.md`. Known limits are in `LIMITATIONS.md`.

## Prerequisites

- Git
- Python 3.12
- Node.js 20 or later, with npm
- Docker Desktop, for PostgreSQL 17 and pgvector

## Install

From the repository root:

```powershell
docker compose up -d
python -m venv backend/.venv
backend/.venv/Scripts/python.exe -m pip install -r backend/requirements.txt
cd frontend
npm install
cd ..
copy backend/.env.example backend/.env
copy frontend/.env.example frontend/.env
```

Then put the API keys in `backend/.env`. Do not commit that file.

| Variable | Required | Purpose |
| --- | --- | --- |
| `DATABASE_URL` | Yes | API connection as `aml_api`. |
| `MIGRATE_DATABASE_URL` | Yes for pipelines | Loader and seed scripts as `aml_migrate`. |
| `GEMINI_API_KEY` | Yes for a live STR draft | Gemini structured draft after the gate. |
| `OPENSANCTIONS_API_KEY` | Yes for live screening | OpenSanctions `/match`. A missing key fails closed to `MANUAL_QUEUE`. |
| `JINA_API_KEY` | No | Only `eval/eval_retrieval_rrf.py --use-jina`. |
| `VITE_API_URL` | Yes for the UI | Frontend API base URL. Default `http://127.0.0.1:8000`. |

## What setup installed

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

The IBM AML files are not in this repository. Download the HI-Small transactions and accounts files from the IBM Transactions for Anti-Money Laundering dataset, then place them here:

- `data/raw/HI-Small_Trans.csv`
- `archive/HI-Small_accounts.csv`

`pipelines/03_load_account_entities.py` reads the accounts file from `archive/`. If `HI-Small_Trans.csv` is absent, the transaction loader writes a synthetic ledger and says so. Synthetic rows are not IBM HI-Small.

From `pipelines`:

```powershell
cd pipelines
..\backend\.venv\Scripts\python.exe 01_load_transactions.py
..\backend\.venv\Scripts\python.exe 02_seed_watchlists_and_pmla.py
..\backend\.venv\Scripts\python.exe 03_load_account_entities.py
```

`--generate-sample` forces the synthetic ledger. `--max-rows N` stops the IBM file early. Account keys are `BANK:ACCOUNT`. `Is Laundering` is stored only in `eval_labels`.

The current database is IBM HI-Small: 5,078,345 transactions and 5,177 laundering labels. The file continues through 2022-09-18, but volume collapses after 2022-09-10. Baselines and alerts therefore use 2022-09-10 23:59:59 UTC as the as-of time. That window produced 346,640 baselines and 2,554 alerts. `pipelines/03_load_account_entities.py` loads HI-Small party names into `account_entities` without replacing the ledger. Watchlist names remain the 12 fictional sample entries, and statute chunks remain the 7 prototype summaries.

## Investigation workspace

The UI lists alerts, runs an investigation, draws the subgraph, and opens a ledger row or statute chunk from a citation. The queue opens on `OPEN` motif alerts, ordered with multi-motif and cycle cases first, and it can filter by trigger or search an account or entity name. Approve and export stay disabled until the investigation is `PENDING_REVIEW`. Export stays blocked until `STR_APPROVED`.

Set `GEMINI_API_KEY` and `OPENSANCTIONS_API_KEY` in `backend/.env` before a live draft. A missing OpenSanctions key fails closed to `MANUAL_QUEUE`. The drafter currently calls `gemini-3.5-flash-lite`.

A live investigation of HI-Small account `020:80010ECB0` screened `Partnership #30367`, escalated on a 72-hour cycle, called Gemini once, and reached `PENDING_REVIEW` with no citation errors.

The existing pytest suite still expects the synthetic accounts such as `10:1001`. Those accounts are not in the HI-Small load.

## Evaluation

From `eval`, using the backend virtualenv:

```powershell
..\backend\.venv\Scripts\python.exe eval_graph_detection.py
..\backend\.venv\Scripts\python.exe eval_retrieval_rrf.py
..\backend\.venv\Scripts\python.exe eval_citation_audit.py
```

The earlier evaluation figures were measured on the synthetic ledger and are not HI-Small results. The graph evaluation script scores every baseline account. That is 346,640 accounts on this load, so it was not rerun here.

- Retrieval on 25 queries and 7 chunks, from the earlier synthetic run: dense nDCG@5 0.891 and Recall@10 1.000; sparse nDCG@5 0.640 and Recall@10 0.620; hybrid nDCG@5 0.906 and Recall@10 1.000.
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
| GET | `/api/alerts` | Alert queue. Optional `status`, `signal`, and `q` filters. |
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

Place `HI-Small_Trans.csv` in `data/raw/` and `HI-Small_accounts.csv` in `archive/`, then rerun the loaders. Limits are listed in `LIMITATIONS.md`.
