"""Score HI-Small motif alerts with the same SQL the investigation gate uses."""

from __future__ import annotations

import asyncio
import json
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))

import asyncpg

from app.db.postgres import _prepare
from app.db.queries import (
    account_ref_ts,
    find_cycles_72h,
    get_account_baseline_and_zscore,
    get_subgraph_edges,
    get_typology_aggregates,
)
from app.services.risk_score import score_investigation

DSN = "postgresql://aml_api:aml_api_dev@127.0.0.1:5432/aml"


async def score_account(conn: asyncpg.Connection, account: str, currency: str) -> dict:
    started = time.perf_counter()
    ref = await account_ref_ts(conn, account)
    baseline = await get_account_baseline_and_zscore(conn, account, currency)
    motifs = await get_typology_aggregates(conn, account, ref)
    cycles = await find_cycles_72h(conn, account, ref)
    subgraph = await get_subgraph_edges(conn, account)
    decision = score_investigation(
        z_score=baseline.get("z_score"),
        motifs=motifs,
        cycle_count=len(cycles.get("cycles") or []),
        screening_status="OK",
        screening_hits=0,
        sql_timed_out=bool(cycles.get("timed_out")),
        transaction_count=len(subgraph.get("edges") or []),
        typology_hit=True,
    )
    entity = await conn.fetchval("SELECT entity_name FROM account_entities WHERE account = $1", account)
    return {
        "account": account,
        "currency": currency,
        "entity_name": entity,
        "z": baseline.get("z_score"),
        "structuring": motifs["structuring"],
        "fan_in": motifs["fan_in"],
        "fan_out": motifs["fan_out"],
        "pass_through": motifs["pass_through"],
        "cycles": len(cycles.get("cycles") or []),
        "timed_out": cycles.get("timed_out"),
        "edges": len(subgraph.get("edges") or []),
        "gate": decision,
        "ms": int((time.perf_counter() - started) * 1000),
    }


async def main() -> None:
    pool = await asyncpg.create_pool(DSN, min_size=1, max_size=2, init=_prepare, command_timeout=5)
    try:
        async with pool.acquire() as conn:
            rows = await conn.fetch(
                """
                SELECT account, currency, hard_signal, score, status
                FROM alerts
                WHERE status = 'OPEN'
                  AND hard_signal = ANY($1::text[])
                ORDER BY CASE hard_signal
                  WHEN 'structuring' THEN 0
                  WHEN 'fan_out' THEN 1
                  ELSE 2
                END, account
                """,
                sys.argv[1:] or ["structuring", "fan_out"],
            )
        results = []
        for row in rows:
            async with pool.acquire() as conn:
                try:
                    item = await score_account(conn, row["account"], row["currency"])
                except Exception as exc:
                    item = {
                        "account": row["account"],
                        "currency": row["currency"],
                        "error": type(exc).__name__,
                        "detail": str(exc)[:200],
                    }
                item["alert_signal"] = row["hard_signal"]
                item["alert_score"] = row["score"]
                results.append(item)
                gate = item.get("gate") or {}
                print(
                    json.dumps(
                        {
                            "account": item["account"],
                            "signal": row["hard_signal"],
                            "status": gate.get("status"),
                            "score": gate.get("score"),
                            "hard": gate.get("hard"),
                            "z": item.get("z"),
                            "motifs": {
                                "structuring": item.get("structuring"),
                                "fan_in": item.get("fan_in"),
                                "fan_out": item.get("fan_out"),
                                "pass_through": item.get("pass_through"),
                            },
                            "cycles": item.get("cycles"),
                            "edges": item.get("edges"),
                            "ms": item.get("ms"),
                            "error": item.get("error"),
                        }
                    ),
                    flush=True,
                )
        draftable = [
            item
            for item in results
            if (item.get("gate") or {}).get("status") == "DRAFT" and (item.get("edges") or 0) >= 3
        ]
        print(json.dumps({"scored": len(results), "draftable": len(draftable)}), flush=True)
    finally:
        await pool.close()


if __name__ == "__main__":
    asyncio.run(main())
