"""Score HI-Small pattern accounts with investigation SQL. Does not write alerts."""

from __future__ import annotations

import asyncio
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))
sys.path.insert(0, str(ROOT / "pipelines"))

import asyncpg

from app.db.postgres import _prepare
from score_helpers import score_account

PATTERNS = ROOT / "archive" / "HI-Small_Patterns.txt"
DSN = "postgresql://aml_api:aml_api_dev@127.0.0.1:5432/aml"


def pattern_accounts() -> list[tuple[str, str]]:
    found: dict[str, str] = {}
    kind = ""
    for line in PATTERNS.read_text(encoding="utf-8").splitlines():
        if line.startswith("BEGIN LAUNDERING ATTEMPT"):
            kind = line.split(" - ", 1)[1].split(":", 1)[0].strip()
            continue
        if line.startswith("END ") or not line.strip() or line[0].isalpha():
            continue
        parts = line.split(",")
        if len(parts) < 5:
            continue
        for bank, account in ((parts[1], parts[2]), (parts[3], parts[4])):
            key = f"{bank.strip()}:{account.strip()}"
            found.setdefault(key, kind)
    return list(found.items())


async def main() -> None:
    wanted = set(sys.argv[1:]) or {"CYCLE", "FAN-IN", "FAN-OUT", "GATHER-SCATTER", "SCATTER-GATHER", "STACK"}
    accounts = [(account, kind) for account, kind in pattern_accounts() if kind in wanted]
    pool = await asyncpg.create_pool(DSN, min_size=1, max_size=2, init=_prepare, command_timeout=5)
    draftable = 0
    scored = 0
    try:
        for account, kind in accounts:
            async with pool.acquire() as conn:
                currency = await conn.fetchval(
                    """
                    SELECT currency FROM transactions
                    WHERE from_account = $1 OR to_account = $1
                    GROUP BY currency
                    ORDER BY count(*) DESC
                    LIMIT 1
                    """,
                    account,
                )
                if currency is None:
                    print(json.dumps({"account": account, "pattern": kind, "error": "missing"}), flush=True)
                    continue
                try:
                    item = await score_account(conn, account, currency)
                except Exception as exc:
                    print(json.dumps({"account": account, "pattern": kind, "error": type(exc).__name__}), flush=True)
                    continue
            scored += 1
            gate = item["gate"]
            motifs = [name for name in ("structuring", "fan_in", "fan_out", "pass_through") if item[name]]
            if item["cycles"]:
                motifs.append("cycle")
            row = {
                "account": account,
                "pattern": kind,
                "currency": currency,
                "entity": item["entity_name"],
                "status": gate["status"],
                "score": gate["score"],
                "hard": gate["hard"],
                "z": item["z"],
                "motifs": motifs,
                "cycles": item["cycles"],
                "edges": item["edges"],
                "ms": item["ms"],
            }
            if gate["status"] == "DRAFT":
                draftable += 1
                print(json.dumps(row), flush=True)
        print(json.dumps({"scored": scored, "draftable": draftable}), flush=True)
    finally:
        await pool.close()


if __name__ == "__main__":
    asyncio.run(main())
