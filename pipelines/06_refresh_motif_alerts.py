"""Rewrite OPEN motif labels from investigation SQL. Does not delete alerts or transactions."""

from __future__ import annotations

import asyncio
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))
sys.path.insert(0, str(ROOT / "pipelines"))

import asyncpg

from app.db.postgres import _prepare
from db import connect
from score_helpers import score_account

API_DSN = "postgresql://aml_api:aml_api_dev@127.0.0.1:5432/aml"


def signal_for(item: dict) -> str:
    names = []
    if item["cycles"]:
        names.append("cycle")
    if item["structuring"]:
        names.append("structuring")
    if item["fan_in"]:
        names.append("fan_in")
    if item["fan_out"]:
        names.append("fan_out")
    if item["pass_through"]:
        names.append("pass_through")
    if names:
        return ",".join(names)
    z = item.get("z")
    if z is not None and z >= 3:
        return "velocity"
    return "review"


async def main() -> None:
    pool = await asyncpg.create_pool(API_DSN, min_size=1, max_size=2, init=_prepare, command_timeout=5)
    updates: list[tuple] = []
    confirmed = 0
    demoted = 0
    failed = 0
    try:
        async with pool.acquire() as conn:
            rows = await conn.fetch(
                """
                SELECT alert_id, account, currency, hard_signal
                FROM alerts
                WHERE status = 'OPEN'
                  AND (
                    hard_signal IN ('structuring', 'fan_in', 'fan_out', 'pass_through', 'cycle')
                    OR position(',' IN coalesce(hard_signal, '')) > 0
                  )
                """
            )
        for row in rows:
            async with pool.acquire() as conn:
                try:
                    item = await score_account(conn, row["account"], row["currency"])
                except Exception:
                    failed += 1
                    updates.append((row["alert_id"], "review", None))
                    continue
            signal = signal_for(item)
            score = item["gate"]["score"] if item["gate"]["status"] == "DRAFT" else item["gate"]["score"]
            updates.append((row["alert_id"], signal, score))
            if signal in {"velocity", "review"}:
                demoted += 1
            else:
                confirmed += 1
    finally:
        await pool.close()

    with connect() as conn:
        with conn.cursor() as cur:
            for alert_id, signal, score in updates:
                cur.execute(
                    """
                    UPDATE alerts
                    SET hard_signal = %s, score = COALESCE(%s, score)
                    WHERE alert_id = %s AND status = 'OPEN'
                    """,
                    (signal, score, alert_id),
                )
        conn.commit()
    print(f"refreshed={len(updates)} confirmed_motif={confirmed} demoted={demoted} failed={failed}")


if __name__ == "__main__":
    asyncio.run(main())
