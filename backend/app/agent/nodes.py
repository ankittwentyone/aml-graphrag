"""Fixed investigation nodes. The token map is written to Postgres and is not kept on state."""

from __future__ import annotations

import asyncio
import time
from datetime import datetime

from langchain_core.runnables import RunnableConfig

from app.db.postgres import connection
from app.db.queries import (
    account_ref_ts,
    find_cycles_72h,
    get_account_baseline_and_zscore,
    get_subgraph_edges,
    get_transactions_by_ids,
    get_typology_aggregates,
    insert_investigation_event,
)
from app.services.citation_verifier import verify_citations
from app.services.opensanctions import screen_party
from app.services.pii_guard import mask_evidence, rehydrate
from app.services.retrieval import retrieve_statutes
from app.services.risk_score import score_investigation
from app.services.str_exporter import build_package, render_json, render_xml


def _stage(name: str, started: float) -> dict:
    return {"stages": [{"node": name, "ms": round((time.perf_counter() - started) * 1000, 1)}]}


async def _snapshot(conn, state: dict, kind: str) -> None:
    payload = {
        "status": state.get("status"),
        "score": state.get("score"),
        "motifs": state.get("motifs"),
        "cycles": state.get("cycles"),
        "chunks": state.get("chunks"),
        "screening": state.get("screening"),
        "draft": state.get("rehydrated") or state.get("draft"),
        "citation_errors": state.get("citation_errors"),
        "subgraph": state.get("subgraph"),
        "llm_calls": state.get("llm_calls", 0),
    }
    await insert_investigation_event(conn, state["investigation_id"], kind, payload)
    await conn.execute(
        "UPDATE investigations SET status = $2 WHERE investigation_id = $1::uuid",
        state["investigation_id"],
        state.get("status"),
    )
    score = state.get("score") or {}
    numeric = score.get("score") if isinstance(score, dict) else score
    hard = None
    if isinstance(score, dict) and score.get("hard"):
        hard = ",".join(score["hard"])
    if state.get("alert_id"):
        await conn.execute(
            """
            UPDATE alerts
            SET status = $2, score = COALESCE($3, score), hard_signal = COALESCE($4, hard_signal)
            WHERE alert_id = $1::uuid
            """,
            state["alert_id"],
            state.get("status"),
            numeric,
            hard,
        )


async def baseline(state: dict, config: RunnableConfig) -> dict:
    started = time.perf_counter()
    async with connection() as conn:
        ref = await account_ref_ts(conn, state["account"])
        base = await get_account_baseline_and_zscore(conn, state["account"], state["currency"])
    return {"ref_ts": ref.isoformat() if ref else None, "baseline": base, "retry_count": 0, **_stage("baseline", started)}


async def enrich(state: dict, config: RunnableConfig) -> dict:
    started = time.perf_counter()
    tools = config.get("configurable", {}) or {}
    screener = tools.get("screener")
    ref = state.get("ref_ts")
    if isinstance(ref, str):
        ref = datetime.fromisoformat(ref)

    async def motifs_job():
        async with connection() as conn:
            return await get_typology_aggregates(conn, state["account"], ref)

    async def cycles_job():
        async with connection() as conn:
            return await find_cycles_72h(conn, state["account"], ref)

    async def subgraph_job():
        async with connection() as conn:
            return await get_subgraph_edges(conn, state["account"])

    async def screen_job():
        async with connection() as conn:
            entity_name = await conn.fetchval(
                "SELECT entity_name FROM account_entities WHERE account = $1",
                state["account"],
            )
            if not entity_name:
                return {
                    "status": "FAILED",
                    "reason": "entity name missing",
                    "hits": [],
                    "local_hits": [],
                    "screened_name": None,
                }
            if screener is not None:
                result = await screener(conn, entity_name)
            else:
                result = await screen_party(conn, entity_name)
            result["screened_name"] = entity_name
            return result

    motifs, cycles, subgraph, screening = await asyncio.gather(
        motifs_job(), cycles_job(), subgraph_job(), screen_job()
    )
    query = " ".join(
        name
        for name, flag in (
            ("structuring", motifs["structuring"]),
            ("circular layering 72 hours", bool(cycles["cycles"])),
            ("rapid pass-through", motifs["pass_through"]),
            ("fan-out fan-in", motifs["fan_out"] or motifs["fan_in"]),
        )
        if flag
    ) or "PMLA suspicious transaction reporting"
    async with connection() as conn:
        chunks = await retrieve_statutes(conn, query)
    return {
        "motifs": motifs,
        "cycles": cycles,
        "subgraph": subgraph,
        "chunks": chunks,
        "screening": screening,
        "sql_timed_out": bool(cycles.get("timed_out")),
        "transaction_count": len(subgraph.get("edges", [])),
        **_stage("enrich", started),
    }


async def gate(state: dict, config: RunnableConfig) -> dict:
    started = time.perf_counter()
    screening = state.get("screening") or {}
    hits = list(screening.get("hits") or []) + list(screening.get("local_hits") or [])
    decision = score_investigation(
        z_score=(state.get("baseline") or {}).get("z_score"),
        motifs=state.get("motifs") or {},
        cycle_count=len((state.get("cycles") or {}).get("cycles") or []),
        screening_status=screening.get("status", "FAILED"),
        screening_hits=len(hits) if screening.get("status") == "OK" else 0,
        sql_timed_out=bool(state.get("sql_timed_out")),
        transaction_count=state.get("transaction_count") or 0,
        typology_hit=bool(state.get("chunks")),
    )
    status = decision["status"]
    update = {"score": decision, "status": status, **_stage("gate", started)}
    if status in {"AUTO_CLOSED", "MANUAL_QUEUE"}:
        async with connection() as conn:
            await _snapshot(conn, {**state, **update}, status)
    return update


async def mask(state: dict, config: RunnableConfig) -> dict:
    started = time.perf_counter()
    edges = (state.get("subgraph") or {}).get("edges") or []
    tx_ids = [edge["tx_id"] for edge in edges]
    async with connection() as conn:
        transactions = await get_transactions_by_ids(conn, tx_ids)
        secrets = [("account", state["account"])]
        screened_name = (state.get("screening") or {}).get("screened_name")
        if screened_name:
            secrets.append(("party", screened_name))
        for row in transactions:
            secrets.append(("account", row["from_account"]))
            secrets.append(("account", row["to_account"]))
            secrets.append(("bank", row["from_bank"]))
            secrets.append(("bank", row["to_bank"]))
        evidence = {
            "account": state["account"],
            "transactions": transactions,
            "chunks": state.get("chunks") or [],
            "screening_hits": (state.get("screening") or {}).get("hits") or [],
            "motifs": state.get("motifs"),
            "cycles": state.get("cycles"),
        }
        masked = await mask_evidence(conn, state["investigation_id"], evidence, secrets)
    return {"masked_evidence": masked, **_stage("mask", started)}


async def draft(state: dict, config: RunnableConfig) -> dict:
    started = time.perf_counter()
    tools = config.get("configurable", {}) or {}
    drafter = tools.get("drafter")
    errors = state.get("citation_errors") or []
    if drafter is None:
        from app.services.llm_drafter import draft_str

        result = draft_str(state.get("masked_evidence") or {}, errors or None)
    else:
        result = drafter(state.get("masked_evidence") or {}, errors or None)
        if hasattr(result, "__await__"):
            result = await result
    payload = result.model_dump() if hasattr(result, "model_dump") else result
    return {"draft": payload, "llm_calls": 1, **_stage("draft", started)}


async def verify(state: dict, config: RunnableConfig) -> dict:
    started = time.perf_counter()
    errors = verify_citations(state.get("draft") or {}, state.get("masked_evidence") or {})
    if errors and state.get("retry_count", 0) < 2:
        return {
            "citation_errors": errors,
            "retry_count": state.get("retry_count", 0) + 1,
            "status": "RETRY",
            **_stage("verify", started),
        }
    if errors:
        update = {
            "citation_errors": errors,
            "retry_count": state.get("retry_count", 0) + 1,
            "status": "MANUAL_QUEUE",
            **_stage("verify", started),
        }
        async with connection() as conn:
            await _snapshot(conn, {**state, **update}, "MANUAL_QUEUE")
        return update
    return {"citation_errors": [], "status": "VERIFIED", **_stage("verify", started)}


async def interrupt(state: dict, config: RunnableConfig) -> dict:
    started = time.perf_counter()
    draft = state.get("draft") or {}
    async with connection() as conn:
        rehydrated_claims = []
        for claim in draft.get("grounds_of_suspicion_gs1", []):
            text = claim.get("text", "") if isinstance(claim, dict) else str(claim)
            rehydrated_claims.append(await rehydrate(conn, state["investigation_id"], text))
        rehydrated = {
            **draft,
            "subject_summary": await rehydrate(conn, state["investigation_id"], draft.get("subject_summary", "")),
            "detected_typology": await rehydrate(conn, state["investigation_id"], draft.get("detected_typology", "")),
            "recommended_action": await rehydrate(conn, state["investigation_id"], draft.get("recommended_action", "")),
            "grounds_of_suspicion_gs1": [
                {"text": text, "citations": claim.get("citations", []) if isinstance(claim, dict) else []}
                for text, claim in zip(rehydrated_claims, draft.get("grounds_of_suspicion_gs1", []), strict=False)
            ],
        }
        update = {"rehydrated": rehydrated, "status": "PENDING_REVIEW"}
        await _snapshot(conn, {**state, **update}, "DRAFT_VERIFIED")
    return {**update, **_stage("interrupt", started)}


async def export_decision(investigation_id: str, action: str, edited_gs1: str | None, reason: str | None) -> dict:
    async with connection() as conn:
        event = await conn.fetchrow(
            """
            SELECT payload FROM investigation_events
            WHERE investigation_id = $1::uuid AND kind = 'DRAFT_VERIFIED'
            ORDER BY event_id DESC
            LIMIT 1
            """,
            investigation_id,
        )
        if event is None:
            raise LookupError("no verified draft")
        draft = (event["payload"] or {}).get("draft") or {}
        if edited_gs1:
            draft = {**draft, "grounds_of_suspicion_gs1": [{"text": edited_gs1, "citations": []}]}
        transactions = await get_transactions_by_ids(
            conn,
            [edge["tx_id"] for edge in ((event["payload"] or {}).get("subgraph") or {}).get("edges", [])],
        )
        if action == "APPROVE_STR":
            package = build_package(investigation_id, draft, transactions, [])
            rendered = {"json": render_json(package), "xml": render_xml(package)}
            await insert_investigation_event(
                conn,
                investigation_id,
                "STR_APPROVED",
                {"draft": draft, "reason": reason, "package": rendered},
            )
            await conn.execute(
                "UPDATE investigations SET status = 'STR_APPROVED' WHERE investigation_id = $1::uuid",
                investigation_id,
            )
            await conn.execute(
                """
                UPDATE alerts SET status = 'STR_APPROVED'
                WHERE alert_id = (SELECT alert_id FROM investigations WHERE investigation_id = $1::uuid)
                """,
                investigation_id,
            )
            return {"status": "STR_APPROVED"}
        await insert_investigation_event(
            conn,
            investigation_id,
            "STR_DISMISSED",
            {"draft": draft, "reason": reason or ""},
        )
        await conn.execute(
            "UPDATE investigations SET status = 'STR_DISMISSED' WHERE investigation_id = $1::uuid",
            investigation_id,
        )
        await conn.execute(
            """
            UPDATE alerts SET status = 'STR_DISMISSED'
            WHERE alert_id = (SELECT alert_id FROM investigations WHERE investigation_id = $1::uuid)
            """,
            investigation_id,
        )
        return {"status": "STR_DISMISSED"}
