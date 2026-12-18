# Limitations

This workspace is a local prototype. The checks below are the limits that affect how its outputs should be read.

## Data

The IBM HI-Small file is not in `data/raw/`. The loaded ledger is the synthetic generator: 4,415 transactions with planted cycle, structuring, fan-in, fan-out, pass-through, and clean accounts. Detection metrics from that ledger describe the generator. They are not real-world AML performance and they are not IBM HI-Small results.

`daily_stats.laundering_count` is an aggregate of `eval_labels`. The API role can read `daily_stats`, so the daily chart can show a label count even though `aml_api` cannot select `eval_labels` directly.

## Screening and drafting

`OPENSANCTIONS_API_KEY` and `GEMINI_API_KEY` are unset in the local environment used for verification. A live investigation therefore fails closed to `MANUAL_QUEUE` and does not call Gemini. Offline tests inject a screener and a drafter. Those tests do not prove the live OpenSanctions or Gemini calls.

The local watchlist is 12 fictional names. It is not the official UAPA list.

## Retrieval

The statute corpus is 7 prototype summaries, not official PMLA or FIU-IND reprints. Exact nearest-neighbor search is used because the corpus is far below the 50,000-chunk HNSW threshold. Jina is not on the request path.

## Graph and export

Cycle search stops at 4 hops and 72 hours, with a lateral limit of 200 edges per hop. A hub account on the full HI-Small file can still be expensive; a SQL timeout becomes `MANUAL_QUEUE`.

The JSON and XML packages are prototype STR structures. They are not a certified FIU-IND schema submission.

Analyst approval is stored in `investigation_events` rather than an in-memory LangGraph checkpoint. Export reads that stored draft after `STR_APPROVED`.

## Host

PostgreSQL is capped at 1.5 GB with conservative memory settings for an 8 GB Windows machine. The API statement timeout is 5 seconds.
