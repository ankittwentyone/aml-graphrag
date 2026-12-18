"""Four investigation paths. Gemini and OpenSanctions are injected so the suite stays offline."""

from __future__ import annotations

import asyncio

import asyncpg
from fastapi.testclient import TestClient

from app.agent.graph import default_tools
from app.db.postgres import _prepare
from app.main import app

API = "postgresql://aml_api:aml_api_dev@127.0.0.1:5432/aml"
MIGRATE = "postgresql://aml_migrate:aml_migrate_dev@127.0.0.1:5432/aml"
CLEAN = "10:9001"
CYCLE = "10:1001"


async def _open_case(account: str) -> str:
    admin = await asyncpg.connect(MIGRATE)
    api = await asyncpg.connect(API)
    try:
        alert_id = await admin.fetchval("SELECT alert_id FROM alerts WHERE account = $1 LIMIT 1", account)
        if alert_id is None:
            alert_id = await admin.fetchval(
                """
                INSERT INTO alerts (account, currency, status, score, hard_signal)
                VALUES ($1, 'USD', 'OPEN', 0, NULL)
                RETURNING alert_id
                """,
                account,
            )
        investigation_id = await api.fetchval(
            """
            INSERT INTO investigations (alert_id, status)
            VALUES ($1, 'OPEN')
            RETURNING investigation_id
            """,
            alert_id,
        )
        return str(investigation_id)
    finally:
        await admin.close()
        await api.close()


def _tools(screener, drafter=None):
    async def screen(conn, name):
        return await screener(conn, name)

    tools = {"screener": screen}
    if drafter is not None:
        tools["drafter"] = drafter
    return tools


def _ok_screen(hits=None):
    async def screen(conn, name):
        return {"status": "OK", "reason": None, "hits": hits or [], "local_hits": []}

    return screen


def _fail_screen():
    async def screen(conn, name):
        return {"status": "FAILED", "reason": "TimeoutException", "hits": [], "local_hits": []}

    return screen


def _valid_drafter(masked, errors):
    tx = masked["transactions"][0]
    chunk = masked["chunks"][0]
    quote = chunk["body"].split("\n")[0][:80]
    hit = (masked.get("screening_hits") or [{"hit_id": "local-hit"}])[0]
    return {
        "subject_summary": f"Amount {tx['amount']} [TX:{tx['tx_id']}].",
        "detected_typology": chunk["section"],
        "grounds_of_suspicion_gs1": [
            {
                "text": f"Amount {tx['amount']} [TX:{tx['tx_id']}] \"{quote}\" [RULE:{chunk['chunk_id']}] [OS:{hit['hit_id']}].",
                "citations": [tx["tx_id"]],
            }
        ],
        "recommended_action": "Analyst review",
    }


def _fake_drafter(masked, errors):
    return {
        "subject_summary": "Invented flow [TX:TXDOESNOTEXIST].",
        "detected_typology": "unknown",
        "grounds_of_suspicion_gs1": [{"text": "See [TX:TXDOESNOTEXIST] amount 1.00.", "citations": []}],
        "recommended_action": "File",
    }


def test_clean_account_auto_closes_without_llm():
    investigation_id = asyncio.run(_open_case(CLEAN))
    app.dependency_overrides[default_tools] = lambda: _tools(_ok_screen())
    try:
        with TestClient(app) as client:
            response = client.post(f"/api/investigations/{investigation_id}/run")
            assert response.status_code == 200, response.text
            body = response.json()
            assert body["status"] == "AUTO_CLOSED"
            assert body["llm_calls"] == 0
    finally:
        app.dependency_overrides.clear()


def test_screening_timeout_goes_to_manual_queue():
    investigation_id = asyncio.run(_open_case(CYCLE))
    app.dependency_overrides[default_tools] = lambda: _tools(_fail_screen())
    try:
        with TestClient(app) as client:
            response = client.post(f"/api/investigations/{investigation_id}/run")
            assert response.status_code == 200, response.text
            body = response.json()
            assert body["status"] == "MANUAL_QUEUE"
            assert body["llm_calls"] == 0
            blocked = client.get(f"/api/investigations/{investigation_id}/export")
            assert blocked.status_code == 409
    finally:
        app.dependency_overrides.clear()


def test_repeated_hallucinated_citations_are_not_exported():
    investigation_id = asyncio.run(_open_case(CYCLE))
    app.dependency_overrides[default_tools] = lambda: _tools(_ok_screen(), _fake_drafter)
    try:
        with TestClient(app) as client:
            response = client.post(f"/api/investigations/{investigation_id}/run")
            assert response.status_code == 200, response.text
            body = response.json()
            assert body["status"] == "MANUAL_QUEUE"
            assert body["llm_calls"] == 3
            blocked = client.get(f"/api/investigations/{investigation_id}/export")
            assert blocked.status_code == 409
    finally:
        app.dependency_overrides.clear()


def test_cycle_can_be_approved_and_exported():
    investigation_id = asyncio.run(_open_case(CYCLE))
    app.dependency_overrides[default_tools] = lambda: _tools(
        _ok_screen([{"hit_id": "os-sample-1", "caption": "sample", "score": 0.9}]),
        _valid_drafter,
    )
    try:
        with TestClient(app) as client:
            response = client.post(f"/api/investigations/{investigation_id}/run")
            assert response.status_code == 200, response.text
            assert response.json()["status"] == "PENDING_REVIEW"
            graph = client.get(f"/api/investigations/{investigation_id}/graph")
            assert graph.status_code == 200
            assert len(graph.json()["nodes"]) <= 150
            assert graph.json()["cycle_tx_ids"]
            tx_id = graph.json()["cycle_tx_ids"][0]
            evidence = client.get(f"/api/investigations/{investigation_id}/evidence/{tx_id}")
            assert evidence.status_code == 200
            assert evidence.json()["transaction"]["tx_id"] == tx_id
            decision = client.post(
                f"/api/investigations/{investigation_id}/decision",
                json={"action": "APPROVE_STR", "edited_gs1": "Analyst confirmed the loop.", "reason": "reviewed"},
            )
            assert decision.status_code == 200, decision.text
            exported = client.get(f"/api/investigations/{investigation_id}/export?format=json")
            xml = client.get(f"/api/investigations/{investigation_id}/export?format=xml")
            assert exported.status_code == 200
            assert "STR" in exported.text
            assert xml.status_code == 200
            assert "SuspiciousTransactionReport" in xml.text
            audit = client.get(f"/api/audit/events?investigation_id={investigation_id}")
            kinds = [item["kind"] for item in audit.json()["items"]]
            assert "DRAFT_VERIFIED" in kinds
            assert "STR_APPROVED" in kinds
    finally:
        app.dependency_overrides.clear()
