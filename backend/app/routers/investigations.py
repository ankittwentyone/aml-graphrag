from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import Response
from pydantic import BaseModel

from app.agent.graph import default_tools, investigation_graph
from app.agent.nodes import export_decision
from app.db.postgres import connection
from app.db.queries import (
    account_ref_ts,
    find_cycles_72h,
    get_account_baseline_and_zscore,
    get_subgraph_edges,
    get_transactions_by_ids,
)
from app.db.serialize import jsonable

router = APIRouter(prefix="/api/investigations", tags=["investigations"])


class OpenBody(BaseModel):
    alert_id: str


class DecisionBody(BaseModel):
    action: str
    edited_gs1: str | None = None
    reason: str | None = None


async def _load(investigation_id: str) -> dict:
    async with connection() as conn:
        row = await conn.fetchrow(
            """
            SELECT i.investigation_id, i.alert_id, i.status, i.created_at,
                   a.account, a.currency, a.score AS alert_score, a.hard_signal
            FROM investigations i
            JOIN alerts a ON a.alert_id = i.alert_id
            WHERE i.investigation_id = $1::uuid
            """,
            investigation_id,
        )
        if row is None:
            raise HTTPException(status_code=404, detail="investigation not found")
        snapshot = await conn.fetchrow(
            """
            SELECT kind, payload, ts FROM investigation_events
            WHERE investigation_id = $1::uuid
              AND kind IN ('AUTO_CLOSED', 'MANUAL_QUEUE', 'DRAFT_VERIFIED', 'STR_APPROVED', 'STR_DISMISSED')
            ORDER BY event_id DESC
            LIMIT 1
            """,
            investigation_id,
        )
    payload = snapshot["payload"] if snapshot else {}
    return {
        **jsonable(row),
        "latest_event": snapshot["kind"] if snapshot else None,
        "score": (payload or {}).get("score"),
        "motifs": (payload or {}).get("motifs"),
        "cycles": (payload or {}).get("cycles"),
        "chunks": (payload or {}).get("chunks"),
        "screening": (payload or {}).get("screening"),
        "draft": (payload or {}).get("draft"),
        "citation_errors": (payload or {}).get("citation_errors"),
        "llm_calls": (payload or {}).get("llm_calls", 0),
    }


@router.get("")
async def latest_investigation(alert_id: str) -> dict:
    async with connection() as conn:
        investigation_id = await conn.fetchval(
            """
            SELECT investigation_id FROM investigations
            WHERE alert_id = $1::uuid
            ORDER BY created_at DESC
            LIMIT 1
            """,
            alert_id,
        )
    return {"investigation_id": str(investigation_id) if investigation_id else None}


@router.post("")
async def open_investigation(body: OpenBody) -> dict:
    async with connection() as conn:
        alert = await conn.fetchrow("SELECT alert_id FROM alerts WHERE alert_id = $1::uuid", body.alert_id)
        if alert is None:
            raise HTTPException(status_code=404, detail="alert not found")
        investigation_id = await conn.fetchval(
            """
            INSERT INTO investigations (alert_id, status)
            VALUES ($1::uuid, 'OPEN')
            RETURNING investigation_id
            """,
            body.alert_id,
        )
    return {"investigation_id": str(investigation_id), "status": "OPEN"}


@router.get("/{investigation_id}")
async def get_investigation(investigation_id: str) -> dict:
    return await _load(investigation_id)


@router.post("/{investigation_id}/run")
async def run_investigation(investigation_id: str, tools: dict = Depends(default_tools)) -> dict:
    current = await _load(investigation_id)
    if current["status"] not in {"OPEN", "open"}:
        return {"investigation_id": investigation_id, "status": current["status"], "rerun": False, **current}
    result = await investigation_graph.ainvoke(
        {
            "investigation_id": investigation_id,
            "alert_id": current["alert_id"],
            "account": current["account"],
            "currency": current["currency"],
        },
        config={"configurable": tools},
    )
    return {
        "investigation_id": investigation_id,
        "status": result.get("status"),
        "score": result.get("score"),
        "stages": result.get("stages", []),
        "llm_calls": result.get("llm_calls", 0),
        "citation_errors": result.get("citation_errors", []),
    }


@router.get("/{investigation_id}/graph")
async def investigation_graph_view(investigation_id: str) -> dict:
    current = await _load(investigation_id)
    async with connection() as conn:
        graph = await get_subgraph_edges(conn, current["account"])
        ref = await account_ref_ts(conn, current["account"])
        cycles = await find_cycles_72h(conn, current["account"], ref)
    cycle_ids = [tx_id for cycle in cycles["cycles"] for tx_id in cycle["tx_ids"]]
    return {**graph, "cycle_tx_ids": cycle_ids, "timed_out": cycles["timed_out"]}


@router.get("/{investigation_id}/evidence/{tx_id}")
async def evidence(investigation_id: str, tx_id: str) -> dict:
    await _load(investigation_id)
    async with connection() as conn:
        rows = await get_transactions_by_ids(conn, [tx_id])
        if not rows:
            raise HTTPException(status_code=404, detail="transaction not found")
        baseline = await get_account_baseline_and_zscore(conn, rows[0]["from_account"], rows[0]["currency"])
    return {"transaction": rows[0], "baseline": baseline}


@router.post("/{investigation_id}/decision")
async def decision(investigation_id: str, body: DecisionBody) -> dict:
    if body.action not in {"APPROVE_STR", "DISMISS_FP"}:
        raise HTTPException(status_code=400, detail="unsupported action")
    current = await _load(investigation_id)
    if current["status"] != "PENDING_REVIEW":
        raise HTTPException(status_code=409, detail="investigation is not awaiting sign-off")
    try:
        action = "APPROVE_STR" if body.action == "APPROVE_STR" else "DISMISS_FP"
        result = await export_decision(investigation_id, action, body.edited_gs1, body.reason)
    except LookupError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    return result


@router.get("/{investigation_id}/export")
async def export(investigation_id: str, format: str = Query(default="json")) -> Response:
    current = await _load(investigation_id)
    if current["status"] != "STR_APPROVED":
        raise HTTPException(status_code=409, detail="export is available only after approval")
    async with connection() as conn:
        event = await conn.fetchrow(
            """
            SELECT payload FROM investigation_events
            WHERE investigation_id = $1::uuid AND kind = 'STR_APPROVED'
            ORDER BY event_id DESC LIMIT 1
            """,
            investigation_id,
        )
    package = (event["payload"] or {}).get("package") or {}
    if format == "xml":
        return Response(package.get("xml", ""), media_type="application/xml")
    return Response(package.get("json", ""), media_type="application/json")
