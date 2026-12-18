"""Phase 2 checks against the loaded database. Motif accounts are the synthetic generator's."""

from __future__ import annotations

import asyncio
import json
from decimal import Decimal

import asyncpg
import httpx

from app.db.postgres import _prepare
from app.db.queries import (
    account_ref_ts,
    find_cycles_72h,
    get_account_baseline_and_zscore,
    get_subgraph_edges,
    get_transactions_by_ids,
    get_typology_aggregates,
)
from app.services.citation_verifier import verify_citations
from app.services.opensanctions import screen_party
from app.services.pii_guard import mask_evidence, rehydrate
from app.services.retrieval import retrieve_statutes

DSN = "postgresql://aml_api:aml_api_dev@127.0.0.1:5432/aml"
CYCLE = "10:1001"
STRUCTURING = "10:2001"
FAN_OUT = "10:3001"
FAN_IN = "10:4001"
PASS_THROUGH = "10:5001"
CLEAN = "10:9001"


async def _pool() -> asyncpg.Pool:
    return await asyncpg.create_pool(DSN, min_size=1, max_size=2, init=_prepare, command_timeout=5)


def test_cycle_structuring_and_clean_accounts():
    async def body():
        pool = await _pool()
        try:
            async with pool.acquire() as conn:
                cycle_ref = await account_ref_ts(conn, CYCLE)
                cycles = await find_cycles_72h(conn, CYCLE, cycle_ref)
                assert cycles["timed_out"] is False
                assert cycles["cycles"], "expected a 72-hour cycle on the synthetic seed account"
                assert any(item["hops"] in {3, 4} and CYCLE in item["path"] for item in cycles["cycles"])

                structuring_ref = await account_ref_ts(conn, STRUCTURING)
                structuring = await get_typology_aggregates(conn, STRUCTURING, structuring_ref)
                assert structuring["structuring"] is True
                assert structuring["structuring_count"] >= 3

                fan_ref = await account_ref_ts(conn, FAN_OUT)
                fan = await get_typology_aggregates(conn, FAN_OUT, fan_ref)
                assert fan["fan_out"] is True

                fan_in_ref = await account_ref_ts(conn, FAN_IN)
                fan_in = await get_typology_aggregates(conn, FAN_IN, fan_in_ref)
                assert fan_in["fan_in"] is True

                pass_ref = await account_ref_ts(conn, PASS_THROUGH)
                passed = await get_typology_aggregates(conn, PASS_THROUGH, pass_ref)
                assert passed["pass_through"] is True

                clean_ref = await account_ref_ts(conn, CLEAN)
                clean = await get_typology_aggregates(conn, CLEAN, clean_ref)
                clean_cycles = await find_cycles_72h(conn, CLEAN, clean_ref)
                assert clean["structuring"] is False
                assert clean["fan_out"] is False
                assert clean["fan_in"] is False
                assert clean["pass_through"] is False
                assert clean_cycles["cycles"] == []

                baseline = await get_account_baseline_and_zscore(conn, CYCLE, "USD")
                assert baseline["z_score"] is not None and baseline["z_score"] >= 3
        finally:
            await pool.close()

    asyncio.run(body())


def test_account_lookup_uses_index():
    async def body():
        pool = await _pool()
        try:
            async with pool.acquire() as conn:
                rows = await conn.fetch(
                    """
                    EXPLAIN (ANALYZE, BUFFERS)
                    SELECT tx_id, amount FROM transactions
                    WHERE from_account = $1
                      AND ts >= '2022-09-01'
                      AND ts < '2022-09-10'
                    """,
                    CYCLE,
                )
                plan = "\n".join(row[0] for row in rows)
                assert "tx_from_ts" in plan
                assert "Seq Scan" not in plan
        finally:
            await pool.close()

    asyncio.run(body())


def test_cycle_query_timeout_is_structured():
    async def body():
        pool = await _pool()
        try:
            async with pool.acquire() as conn:
                ref = await account_ref_ts(conn, CYCLE)
                async with conn.transaction():
                    await conn.execute("SET LOCAL statement_timeout = '1ms'")
                    result = await find_cycles_72h(conn, CYCLE, ref)
                assert result["timed_out"] is True
                assert result["cycles"] == []
        finally:
            await pool.close()

    asyncio.run(body())


def test_hybrid_rrf_ranks_the_matching_red_flag():
    async def body():
        pool = await _pool()
        try:
            async with pool.acquire() as conn:
                rows = await retrieve_statutes(conn, "FIU-IND RF-04 fan-out and fan-in smurfing")
                assert rows
                assert "RF-04" in rows[0]["section"]
                assert "body" in rows[0] and rows[0]["rrf"]
        finally:
            await pool.close()

    asyncio.run(body())


def test_opensanctions_timeout_fails_closed():
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.TimeoutException("timed out", request=request)

    async def body():
        pool = await _pool()
        try:
            transport = httpx.MockTransport(handler)
            async with pool.acquire() as conn:
                async with httpx.AsyncClient(transport=transport, timeout=5.0) as client:
                    result = await screen_party(conn, "Viktor Sokolov", client=client)
                assert result["status"] == "FAILED"
                assert result["hits"] == []
                assert any(hit["name"] == "Viktor Sokolov" for hit in result["local_hits"])
        finally:
            await pool.close()

    asyncio.run(body())


def test_pii_round_trip_hides_raw_values():
    async def body():
        pool = await _pool()
        try:
            async with pool.acquire() as conn:
                alert_id = await conn.fetchval("SELECT alert_id FROM alerts WHERE account = $1", CYCLE)
                investigation_id = await conn.fetchval(
                    """
                    INSERT INTO investigations (alert_id, status)
                    VALUES ($1, 'OPEN')
                    RETURNING investigation_id
                    """,
                    alert_id,
                )
                evidence = {
                    "account": CYCLE,
                    "bank": "10",
                    "party": "North Harbor Trading",
                    "transactions": [{"tx_id": "TX00000001", "amount": "25000.00"}],
                }
                masked = await mask_evidence(
                    conn,
                    investigation_id,
                    evidence,
                    [("account", CYCLE), ("bank", "10"), ("party", "North Harbor Trading")],
                )
                encoded = json.dumps(masked)
                assert CYCLE not in encoded
                assert "North Harbor Trading" not in encoded
                assert "TX00000001" in encoded
                assert "25000.00" in encoded
                restored = await rehydrate(conn, investigation_id, masked["account"])
                assert restored == CYCLE
        finally:
            await pool.close()

    asyncio.run(body())


def test_citation_verifier_rejects_fabricated_id_and_amount():
    chunk = {
        "chunk_id": "fiu-red-flags:3",
        "section": "FIU-IND RF-04 Fan-out and fan-in",
        "body": "Red flag RF-04 covers fan-out and fan-in.",
    }
    evidence = {
        "transactions": [{"tx_id": "TX00004400", "amount": "25000.00"}],
        "screening_hits": [{"hit_id": "os-sample-1"}],
        "chunks": [chunk],
    }
    valid = {
        "subject_summary": "Flow of 25000.00 [TX:TX00004400].",
        "detected_typology": "fan-out",
        "grounds_of_suspicion_gs1": [
            {
                "text": 'Payment 25000.00 [TX:TX00004400] matches "Red flag RF-04 covers fan-out and fan-in." [RULE:fiu-red-flags:3] and [OS:os-sample-1].',
                "citations": ["TX:TX00004400"],
            }
        ],
        "recommended_action": "Review",
    }
    assert verify_citations(valid, evidence) == []

    fabricated = {
        **valid,
        "grounds_of_suspicion_gs1": [{"text": "See [TX:TXDOESNOTEXIST] for 25000.00.", "citations": []}],
    }
    assert any("unknown transaction" in error for error in verify_citations(fabricated, evidence))

    wrong_amount = {
        **valid,
        "subject_summary": "Flow of 25000.01 [TX:TX00004400].",
        "grounds_of_suspicion_gs1": [{"text": "Amount 25000.01 [TX:TX00004400].", "citations": []}],
    }
    assert any("exact value" in error for error in verify_citations(wrong_amount, evidence))


def test_transaction_lookup_returns_exact_amount():
    async def body():
        pool = await _pool()
        try:
            async with pool.acquire() as conn:
                tx_id = await conn.fetchval(
                    """
                    SELECT tx_id FROM transactions
                    WHERE from_account = $1 AND amount = $2
                    """,
                    CYCLE,
                    Decimal("25000.00"),
                )
                rows = await get_transactions_by_ids(conn, [tx_id])
                assert rows[0]["amount"] == "25000.00"
                graph = await get_subgraph_edges(conn, CYCLE)
                assert len(graph["nodes"]) <= 150
                assert any(edge["tx_id"] == tx_id for edge in graph["edges"])
        finally:
            await pool.close()

    asyncio.run(body())
