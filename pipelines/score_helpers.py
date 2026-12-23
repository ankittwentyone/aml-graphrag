"""Shared investigation scoring used by candidate scripts."""

from __future__ import annotations

import time

import asyncpg

from app.db.queries import (
    account_ref_ts,
    find_cycles_72h,
    get_account_baseline_and_zscore,
    get_subgraph_edges,
    get_typology_aggregates,
)
from app.services.risk_score import score_investigation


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
