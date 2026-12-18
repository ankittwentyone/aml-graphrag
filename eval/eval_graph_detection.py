"""Score SQL motifs against eval_labels. Connects as aml_migrate, not aml_api."""

from __future__ import annotations

import asyncio
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

import asyncpg

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))

from app.db.postgres import _prepare
from app.db.queries import account_ref_ts, find_cycles_72h, get_account_baseline_and_zscore, get_typology_aggregates
from app.services.risk_score import score_investigation

MIGRATE = "postgresql://aml_migrate:aml_migrate_dev@127.0.0.1:5432/aml"
MANIFEST = ROOT / "data" / "processed" / "sample_manifest.json"
HI_SMALL_CUTOFF = datetime(2022, 9, 11, tzinfo=timezone.utc)


def _source() -> str:
    if MANIFEST.exists():
        payload = json.loads(MANIFEST.read_text(encoding="utf-8"))
        return "synthetic" if payload.get("synthetic") else "hi-small"
    return "unknown"


def _metrics(rows: list[tuple[bool, bool]]) -> dict[str, float]:
    tp = sum(1 for truth, pred in rows if truth and pred)
    fp = sum(1 for truth, pred in rows if not truth and pred)
    fn = sum(1 for truth, pred in rows if truth and not pred)
    precision = tp / (tp + fp) if tp + fp else 0.0
    recall = tp / (tp + fn) if tp + fn else 0.0
    f1 = 2 * precision * recall / (precision + recall) if precision + recall else 0.0
    return {"n": len(rows), "precision": precision, "recall": recall, "f1": f1, "positives": tp + fn}


async def _score_account(conn: asyncpg.Connection, account: str, currency: str) -> bool:
    ref = await account_ref_ts(conn, account)
    baseline = await get_account_baseline_and_zscore(conn, account, currency)
    motifs = await get_typology_aggregates(conn, account, ref)
    cycles = await find_cycles_72h(conn, account, ref)
    decision = score_investigation(
        z_score=baseline.get("z_score"),
        motifs=motifs,
        cycle_count=len(cycles["cycles"]),
        screening_status="OK",
        screening_hits=0,
        sql_timed_out=bool(cycles["timed_out"]),
        transaction_count=3,
        typology_hit=False,
    )
    return decision["status"] != "AUTO_CLOSED"


async def main() -> None:
    source = _source()
    pool = await asyncpg.create_pool(MIGRATE, min_size=1, max_size=2, init=_prepare, command_timeout=30)
    async with pool.acquire() as conn:
        bounds = await conn.fetchrow("SELECT min(ts) AS start, max(ts) AS stop, count(*) AS n FROM transactions")
        labeled = await conn.fetchval("SELECT count(*) FROM eval_labels WHERE is_laundering")
        positive_rate = (labeled / bounds["n"]) if bounds["n"] else 0.0
        cutoff = None
        if source == "hi-small" and bounds["stop"] and bounds["stop"] >= HI_SMALL_CUTOFF:
            cutoff = HI_SMALL_CUTOFF
        accounts = await conn.fetch(
            """
            SELECT b.account, b.currency, min(t.ts) AS first_ts,
                   bool_or(coalesce(l.is_laundering, false)) AS positive
            FROM account_baselines b
            JOIN transactions t
              ON t.from_account = b.account OR t.to_account = b.account
            LEFT JOIN eval_labels l ON l.tx_id = t.tx_id
            WHERE ($1::timestamptz IS NULL OR t.ts < $1)
            GROUP BY b.account, b.currency
            ORDER BY min(t.ts), b.account
            """,
            cutoff,
        )
        scored: list[tuple[datetime, bool, bool]] = []
        for row in accounts:
            predicted = await _score_account(conn, row["account"], row["currency"])
            scored.append((row["first_ts"], bool(row["positive"]), predicted))
    await pool.close()

    n = len(scored)
    valid_end = int(n * 0.8)
    validation = [(truth, pred) for _, truth, pred in scored[int(n * 0.6) : valid_end]]
    test = [(truth, pred) for _, truth, pred in scored[valid_end:]]
    print(f"source={source}")
    if source == "synthetic":
        print("These figures are synthetic-ledger results. They are not IBM HI-Small performance.")
    if cutoff:
        print(f"Excluded HI-Small transactions on or after {cutoff.date()} because labels thin out after 2022-09-10.")
    else:
        print("HI-Small post-2022-09-10 tail exclusion did not apply.")
    print(f"transactions={bounds['n']} labeled_positives={labeled} positive_rate={positive_rate:.4f}")
    print(f"accounts_scored={n} thresholds_frozen=DRAFT_THRESHOLD_40")
    for name, rows in (("validation", validation), ("test", test)):
        metrics = _metrics(rows)
        print(
            f"{name}: n={metrics['n']} positives={metrics['positives']} "
            f"precision={metrics['precision']:.3f} recall={metrics['recall']:.3f} f1={metrics['f1']:.3f}"
        )
        if metrics["positives"] == 0:
            print(f"{name}: no positive accounts fell in this chronological split.")


if __name__ == "__main__":
    asyncio.run(main())
