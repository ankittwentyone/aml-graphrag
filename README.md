# AML investigation workspace

Local FIU-IND STR workspace: FastAPI, LangGraph, React, and PostgreSQL 17 with pgvector. The ledger, motif SQL, hybrid statute retrieval, citation checks, and analyst sign-off run against the database. Gemini drafting and live OpenSanctions matching stay off until the API keys in `backend/.env` are set.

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

- Python virtualenv at `backend/.venv` and the packages in `backend/requirements.txt` (FastAPI, Uvicorn, asyncpg, Pydantic Settings, LangGraph, google-genai, fastembed, httpx, psycopg, pytest).
- Frontend packages from the Vite React TypeScript template, plus Tailwind CSS and Cytoscape.js.
- Docker image `pgvector/pgvector:pg17`, container `aml-postgres`, host port 5432, database `aml`.
- Schema in `backend/sql/01_schema.sql`, applied by the container on first boot.

Local database passwords are development defaults in `docker-compose.yml`, `backend/.env.example`, and the schema file. They are not production credentials.

| Role | Login | Purpose |
| --- | --- | --- |
| `aml_admin` | `aml_admin_dev` | Container superuser. Migrations and first boot. |
| `aml_migrate` | `aml_migrate_dev` | Ledger load, baselines, embeddings. Owns the tables. |
| `aml_api` | `aml_api_dev` | API pool. `statement_timeout` 5 seconds. No access to `eval_labels`. Insert-only on `investigation_events`. |
| `aml_audit` | `aml_audit_dev` | Read-only on `investigation_events`. |

## Run

From the repository root, start the database:

```powershell
docker compose up -d
```

Backend, from `backend`:

```powershell
Copy-Item .env.example .env
.\.venv\Scripts\Activate.ps1
python -m uvicorn app.main:app --reload --host 127.0.0.1 --port 8000
```

Frontend, from `frontend`:

```powershell
Copy-Item .env.example .env
npm install
npm run dev
```

- API: http://127.0.0.1:8000
- OpenAPI: http://127.0.0.1:8000/docs
- UI: http://127.0.0.1:5173

Check the database:

```powershell
Invoke-RestMethod http://127.0.0.1:8000/health/db
```

Stop the database with `docker compose stop`. `docker compose down -v` deletes the data volume and re-runs the schema on the next start. The container is capped at 1.5 GB, with `shared_buffers=256MB`, `work_mem=16MB`, and `maintenance_work_mem=128MB`.

## Load data

From `pipelines`, using the backend virtualenv. `HI-Small_Trans.csv` is loaded when it is in `data/raw/`. If it is absent, the loader writes a synthetic ledger and says so. Synthetic results are not IBM HI-Small performance.

```powershell
cd pipelines
..\backend\.venv\Scripts\python.exe 01_load_transactions.py
..\backend\.venv\Scripts\python.exe 02_seed_watchlists_and_pmla.py
```

`--generate-sample` forces the synthetic ledger. `--max-rows N` stops the IBM file early. Account keys are `BANK:ACCOUNT`. `Is Laundering` is stored only in `eval_labels`, which `aml_api` cannot read.

Phase 1 was verified on the synthetic ledger (4,415 transactions, 35 labeled positives, 5 alerts, 8 daily rows, 12 watchlist names, 7 statute chunks). `GET /health/db` returned PostgreSQL 17.12, pgvector 1.0.0, role `aml_api`. A lookup on `from_account` used `tx_from_ts`. Full-text search for `RF-04` ranked the fan-out chunk first.

## Investigation pipeline

`POST /api/investigations` opens a case for an alert. `POST /api/investigations/{id}/run` walks baseline, enrich, gate, mask, draft, verify, and analyst review.

The gate auto-closes a low score only when screening returned `OK` and the SQL walk did not time out. A missing `OPENSANCTIONS_API_KEY`, an HTTP error, or a timeout is `FAILED` and the case goes to `MANUAL_QUEUE` with no Gemini call. A verified draft is stored in `investigation_events` as `DRAFT_VERIFIED` and the investigation stays `PENDING_REVIEW` until `POST /decision`. That stored draft is what approval exports, so sign-off still works after the API process restarts. `GET /export` returns JSON or XML only after `STR_APPROVED`.

Citation checks allow two retries after the first draft. A third failed draft moves the case to `MANUAL_QUEUE`.

`backend/tests` mocks Gemini and OpenSanctions. `pytest` from `backend` reported 12 passed. A live `POST /run` on the cycle account `10:1001`, with `OPENSANCTIONS_API_KEY` unset, returned `MANUAL_QUEUE`, `llm_calls` 0, a 9-node graph, 3 cycle transactions, and HTTP 409 on export. Live Gemini and live OpenSanctions were not called.

## Layout

```text
backend/
  app/
    main.py              FastAPI app, CORS, lifespan pool
    config.py            Settings from backend/.env
    db/                  asyncpg pool and raw SQL motifs
    routers/             /health, /api/alerts, /api/investigations,
                         /api/analytics, /api/audit
    agent/               LangGraph investigation nodes
    services/            Screening, retrieval, masking, draft, citations
  tests/                 Service checks and investigation paths
  sql/01_schema.sql
  requirements.txt
frontend/
  src/api/client.ts
  src/components/FundFlowGraph.tsx
  src/App.tsx            Alert queue, fund-flow pane, STR pane
pipelines/             Ledger COPY, baselines, watchlist, embeddings
data/pmla/               Statute markdown that gets embedded
data/raw/                Ledger files. Gitignored.
docker-compose.yml
docs/aml-architecture.md
high_level_design_hld.md
implementation_plan_1.md
```

## API

| Method | Path | Behavior |
| --- | --- | --- |
| GET | `/health` | Process is up. |
| GET | `/health/db` | Postgres version, pgvector version, and current role. |
| GET | `/api/alerts` | Alert queue from the loader. |
| GET | `/api/alerts/{alert_id}` | One alert. |
| POST | `/api/investigations` | Open an investigation for an alert. |
| GET | `/api/investigations/{id}` | Status, motifs, chunks, screening, and the stored draft. |
| POST | `/api/investigations/{id}/run` | Run the investigation graph. |
| GET | `/api/investigations/{id}/graph` | Subgraph capped at 150 nodes, plus cycle transaction ids. |
| GET | `/api/investigations/{id}/evidence/{tx_id}` | Ledger row and the sender baseline. |
| POST | `/api/investigations/{id}/decision` | `APPROVE_STR` or `DISMISS_FP`. |
| GET | `/api/investigations/{id}/export` | JSON or XML after approval. Otherwise HTTP 409. |
| GET | `/api/analytics/daily` | Rows from `daily_stats`. |
| GET | `/api/audit/events` | Append-only investigation events. |

## Still to build

The React workspace still needs the run button, citation pills, evidence drawer, and analytics tab. Place `HI-Small_Trans.csv` in `data/raw/` and rerun the loader to replace the synthetic ledger. Set `GEMINI_API_KEY` and `OPENSANCTIONS_API_KEY` before a live draft or a live sanctions match. The design is in `docs/aml-architecture.md`, `high_level_design_hld.md`, and `implementation_plan_1.md`.
