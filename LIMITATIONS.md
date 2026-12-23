# Limitations

This workspace is a local prototype. The checks below are the limits that affect how its outputs should be read.

## Data

The loaded ledger is IBM HI-Small: 5,078,345 transactions and 5,177 laundering labels. HI-Small is itself a synthetic IBM simulator dataset, not a bank's production ledger. Rows after 2022-09-10 stay in the database, but baselines and alerts stop at 2022-09-10 23:59:59 UTC because later daily volume falls from hundreds of thousands of rows to a few hundred or fewer.

`daily_stats.laundering_count` is an aggregate of `eval_labels`. The API role can read `daily_stats`, so the daily chart can show a label count even though `aml_api` cannot select `eval_labels` directly.

## Screening and drafting

A direct OpenSanctions call and a direct Gemini draft succeeded with the local keys. Investigations screen the HI-Small `account_entities.entity_name`, such as `Partnership #30367`, and fail closed if that name is missing. Those names are IBM dataset labels, not real customers. A live run on `020:80010ECB0` returned screening `OK` with 0 hits and reached `PENDING_REVIEW` after one Gemini draft.

The local watchlist is 12 fictional names. It is not the official UAPA list.

## Retrieval

The statute corpus is 7 prototype summaries, not official PMLA or FIU-IND reprints. Exact nearest-neighbor search is used because the corpus is far below the 50,000-chunk HNSW threshold. Jina is not on the request path.

## Graph and export

Cycle search stops at 4 hops and 72 hours, with a lateral limit of 200 edges per hop. A hub account on the full HI-Small file can still be expensive; a SQL timeout becomes `MANUAL_QUEUE`.

The JSON and XML packages are prototype STR structures. They are not a certified FIU-IND schema submission.

Analyst approval is stored in `investigation_events` rather than an in-memory LangGraph checkpoint. Export reads that stored draft after `STR_APPROVED`.

## Host

PostgreSQL is capped at 1.5 GB with conservative memory settings for an 8 GB Windows machine. The API statement timeout is 5 seconds.
