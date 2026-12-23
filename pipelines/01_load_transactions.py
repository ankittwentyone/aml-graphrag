"""Load a transaction ledger into PostgreSQL as aml_migrate.

Uses data/raw/HI-Small_Trans.csv when it is present. Otherwise, or with
--generate-sample, writes and loads a synthetic ledger. Synthetic rows are
not IBM HI-Small and must not be reported as real detection performance.

Canonical account keys are BANK:ACCOUNT in from_account and to_account.
Is Laundering is written only to eval_labels.
"""

from __future__ import annotations

import argparse
import csv
import json
import random
from collections.abc import Iterator
from datetime import datetime, timedelta, timezone
from decimal import Decimal, ROUND_HALF_UP
from pathlib import Path

from db import ROOT, connect

RAW = ROOT / "data" / "raw"
PROCESSED = ROOT / "data" / "processed"
HI_SMALL = RAW / "HI-Small_Trans.csv"
# HI-Small volume collapses after 2022-09-10. Later rows stay in the ledger,
# but baselines and alerts use this cutoff so the sparse tail is not treated as "now".
HI_SMALL_AS_OF = datetime(2022, 9, 10, 23, 59, 59, tzinfo=timezone.utc)
SYNTHETIC = RAW / "SYNTHETIC_HI_SMALL.csv"
MANIFEST = PROCESSED / "sample_manifest.json"
CENT = Decimal("0.01")
ANCHOR = datetime(2022, 9, 1, tzinfo=timezone.utc)

CYCLE = "10:1001"
STRUCTURING = "10:2001"
FAN_OUT = "10:3001"
FAN_IN = "10:4001"
PASS_THROUGH = "10:5001"
CLEAN = "10:9001"


def money(value: Decimal | str | float) -> Decimal:
    return Decimal(str(value)).quantize(CENT, rounding=ROUND_HALF_UP)


def canonical(bank: str, account: str) -> str:
    return f"{bank.strip()}:{account.strip()}"


def parse_ts(value: str) -> datetime:
    text = value.strip()
    for fmt in ("%Y/%m/%d %H:%M", "%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M", "%Y-%m-%dT%H:%M:%S"):
        try:
            parsed = datetime.strptime(text, fmt)
            return parsed.replace(tzinfo=timezone.utc)
        except ValueError:
            continue
    raise ValueError(f"unrecognized timestamp: {value}")


def iter_hi_small(path: Path, max_rows: int | None) -> Iterator[tuple]:
    with path.open(newline="", encoding="utf-8-sig") as handle:
        reader = csv.reader(handle)
        header = next(reader)
        if len(header) < 11:
            raise SystemExit(f"{path} does not look like HI-Small_Trans.csv: {header}")
        for index, row in enumerate(reader, start=1):
            if max_rows is not None and index > max_rows:
                break
            if len(row) < 11:
                continue
            paid = row[7].strip() or row[5].strip()
            currency = (row[8].strip() or row[6].strip() or "USD").upper()
            label = row[10].strip().lower() in {"1", "true", "yes"}
            yield (
                f"TX{index:08d}",
                parse_ts(row[0]),
                row[1].strip(),
                canonical(row[1], row[2]),
                row[3].strip(),
                canonical(row[3], row[4]),
                money(paid),
                currency,
                row[9].strip() or None,
                label,
            )


def _tx(serial: int, when: datetime, src: str, dst: str, amount: str, label: bool) -> tuple:
    src_bank, _ = src.split(":", 1)
    dst_bank, _ = dst.split(":", 1)
    return (
        f"TX{serial:08d}",
        when,
        src_bank,
        src,
        dst_bank,
        dst,
        money(amount),
        "USD",
        "WIRE",
        label,
    )


def generate_sample(max_rows: int | None) -> list[tuple]:
    rng = random.Random(42)
    rows: list[tuple] = []
    serial = 1

    def add(when: datetime, src: str, dst: str, amount: str, label: bool) -> None:
        nonlocal serial
        rows.append(_tx(serial, when, src, dst, amount, label))
        serial += 1

    noise_accounts = [f"20:{i:04d}" for i in range(1, 81)]
    for day in range(7):
        for _ in range(620):
            src, dst = rng.sample(noise_accounts, 2)
            amount = Decimal(rng.randint(80, 4500)) + Decimal(rng.randint(0, 99)) / 100
            add(ANCHOR + timedelta(days=day, hours=rng.randint(0, 23), minutes=rng.randint(0, 59)), src, dst, str(amount), False)

    for day in range(6):
        for account, base in (
            (CYCLE, 180),
            (STRUCTURING, 220),
            (FAN_OUT, 260),
            (FAN_IN, 240),
            (PASS_THROUGH, 300),
            (CLEAN, 410),
        ):
            amount = Decimal(base) + Decimal(day * 17) + Decimal("0.25") * (day + 1)
            add(
                ANCHOR + timedelta(days=day, hours=11),
                account,
                f"21:{day:02d}{account[-2:]}",
                str(amount),
                False,
            )

    spike = ANCHOR + timedelta(days=7, hours=9)
    add(spike, CYCLE, "11:1002", "25000.00", True)
    add(spike + timedelta(hours=5), "11:1002", "12:1003", "24800.00", True)
    add(spike + timedelta(hours=10), "12:1003", CYCLE, "24700.00", True)

    for offset, amount in enumerate(("9600.00", "9750.50", "9899.00", "9400.25", "9550.00", "9700.75")):
        add(spike + timedelta(minutes=20 * offset), STRUCTURING, f"13:{8100 + offset}", amount, True)

    for offset in range(12):
        add(spike + timedelta(minutes=15 * offset), FAN_OUT, f"14:{8200 + offset}", f"{1500 + offset * 15}.00", True)

    for offset in range(12):
        add(spike + timedelta(minutes=12 * offset), f"15:{8300 + offset}", FAN_IN, f"{1600 + offset * 10}.00", True)

    add(spike, "16:8400", PASS_THROUGH, "50000.00", True)
    add(spike + timedelta(hours=2), PASS_THROUGH, "17:8401", "49500.00", True)

    for hour in range(4):
        add(spike + timedelta(hours=hour), CLEAN, f"18:{8500 + hour}", f"{390 + hour * 25}.40", False)

    if max_rows is not None:
        rows = rows[:max_rows]
    return rows


def write_synthetic_csv(rows: list[tuple]) -> None:
    RAW.mkdir(parents=True, exist_ok=True)
    with SYNTHETIC.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.writer(handle)
        writer.writerow(
            [
                "Timestamp",
                "From Bank",
                "Account",
                "To Bank",
                "Account",
                "Amount Received",
                "Receiving Currency",
                "Amount Paid",
                "Payment Currency",
                "Payment Format",
                "Is Laundering",
            ]
        )
        for tx_id, ts, from_bank, from_account, to_bank, to_account, amount, currency, fmt, label in rows:
            writer.writerow(
                [
                    ts.strftime("%Y/%m/%d %H:%M"),
                    from_bank,
                    from_account.split(":", 1)[1],
                    to_bank,
                    to_account.split(":", 1)[1],
                    amount,
                    currency,
                    amount,
                    currency,
                    fmt or "",
                    "1" if label else "0",
                ]
            )


def write_manifest(source: str, path: Path, row_count: int) -> None:
    PROCESSED.mkdir(parents=True, exist_ok=True)
    payload = {
        "source": source,
        "path": str(path),
        "row_count": row_count,
        "synthetic": source == "synthetic",
        "accounts": {
            "cycle": CYCLE,
            "structuring": STRUCTURING,
            "fan_out": FAN_OUT,
            "fan_in": FAN_IN,
            "pass_through": PASS_THROUGH,
            "clean": CLEAN,
        }
        if source == "synthetic"
        else {},
        "note": (
            "Synthetic rows are generated by this pipeline. They are not IBM HI-Small."
            if source == "synthetic"
            else "IBM HI-Small ledger loaded from the supplied CSV."
        ),
    }
    MANIFEST.write_text(json.dumps(payload, indent=2), encoding="utf-8")


def load(
    rows: Iterator[tuple] | list[tuple],
    labels: Iterator[tuple] | None = None,
    as_of: datetime | None = None,
) -> tuple[int, int]:
    loaded = 0
    positives = 0

    with connect() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                TRUNCATE investigation_events, token_maps, investigations, alerts,
                         account_baselines, daily_stats, eval_labels, transactions
                RESTART IDENTITY CASCADE
                """
            )
            cur.execute("DROP INDEX IF EXISTS tx_from_ts")
            cur.execute("DROP INDEX IF EXISTS tx_to_ts")
            with cur.copy(
                """
                COPY transactions (
                  tx_id, ts, from_bank, from_account, to_bank, to_account,
                  amount, currency, payment_format
                ) FROM STDIN
                """
            ) as copy:
                for row in rows:
                    copy.write_row(tuple(row[:9]))
                    loaded += 1
            label_rows = labels if labels is not None else ()
            with cur.copy("COPY eval_labels (tx_id, is_laundering) FROM STDIN") as copy:
                for tx_id, label in label_rows:
                    copy.write_row((tx_id, label))
                    if label:
                        positives += 1
            cur.execute("CREATE INDEX tx_from_ts ON transactions (from_account, ts)")
            cur.execute("CREATE INDEX tx_to_ts ON transactions (to_account, ts)")
            cur.execute("ANALYZE transactions")
            cur.execute(
                """
                INSERT INTO account_baselines (account, currency, n_90d, mean_amt, std_amt)
                WITH span AS (
                  SELECT coalesce(%s::timestamptz, max(ts)) AS max_ts, min(ts) AS min_ts
                  FROM transactions
                  WHERE %s::timestamptz IS NULL OR ts <= %s
                ),
                windows AS (
                  SELECT max_ts, min_ts,
                    CASE
                      WHEN max_ts - min_ts >= interval '90 days' THEN interval '90 days'
                      ELSE max_ts - min_ts
                    END AS prior_span,
                    CASE
                      WHEN max_ts - min_ts >= interval '2 days' THEN interval '1 day'
                      ELSE GREATEST(max_ts - min_ts, interval '1 minute') / 5
                    END AS recent_span
                  FROM span
                )
                SELECT t.from_account, t.currency,
                       count(*)::int,
                       avg(t.amount),
                       coalesce(stddev_samp(t.amount), 0)
                FROM transactions t
                CROSS JOIN windows w
                WHERE t.ts >= w.max_ts - w.prior_span
                  AND t.ts < w.max_ts - w.recent_span
                GROUP BY t.from_account, t.currency
                HAVING count(*) >= 2
                """,
                (as_of, as_of, as_of),
            )
            cur.execute(
                """
                INSERT INTO daily_stats (day, currency, tx_count, amount_sum, laundering_count)
                SELECT t.ts::date, t.currency, count(*), sum(t.amount),
                       count(*) FILTER (WHERE e.is_laundering)
                FROM transactions t
                LEFT JOIN eval_labels e ON e.tx_id = t.tx_id
                GROUP BY t.ts::date, t.currency
                """
            )
            cur.execute(
                """
                INSERT INTO alerts (account, currency, status, score, hard_signal)
                WITH span AS (
                  SELECT coalesce(%s::timestamptz, max(ts)) AS max_ts, min(ts) AS min_ts
                  FROM transactions
                  WHERE %s::timestamptz IS NULL OR ts <= %s
                ),
                windows AS (
                  SELECT max_ts,
                    CASE
                      WHEN max_ts - min_ts >= interval '2 days' THEN interval '1 day'
                      ELSE GREATEST(max_ts - min_ts, interval '1 minute') / 5
                    END AS recent_span
                  FROM span
                ),
                recent AS (
                  SELECT t.from_account AS account, t.currency,
                         avg(t.amount) AS recent_mean,
                         count(*) FILTER (
                           WHERE t.amount >= 8000 AND t.amount < 10000
                         ) AS structuring_n,
                         count(DISTINCT t.to_account) AS fan_out_n
                  FROM transactions t
                  CROSS JOIN windows w
                  WHERE t.ts >= w.max_ts - w.recent_span
                    AND t.ts <= w.max_ts
                  GROUP BY t.from_account, t.currency
                ),
                inbound AS (
                  SELECT t.to_account AS account, t.currency,
                         count(DISTINCT t.from_account) AS fan_in_n
                  FROM transactions t
                  CROSS JOIN windows w
                  WHERE t.ts >= w.max_ts - w.recent_span
                    AND t.ts <= w.max_ts
                  GROUP BY t.to_account, t.currency
                ),
                combined AS (
                  SELECT coalesce(r.account, i.account) AS account,
                         coalesce(r.currency, i.currency) AS currency,
                         r.recent_mean,
                         coalesce(r.structuring_n, 0) AS structuring_n,
                         coalesce(r.fan_out_n, 0) AS fan_out_n,
                         coalesce(i.fan_in_n, 0) AS fan_in_n
                  FROM recent r
                  FULL OUTER JOIN inbound i
                    ON i.account = r.account AND i.currency = r.currency
                ),
                scored AS (
                  SELECT c.account, c.currency,
                         CASE
                           WHEN b.std_amt > 0 AND c.recent_mean IS NOT NULL
                             THEN (c.recent_mean - b.mean_amt) / b.std_amt
                           ELSE NULL
                         END AS z,
                         c.structuring_n,
                         c.fan_out_n,
                         c.fan_in_n
                  FROM combined c
                  LEFT JOIN account_baselines b
                    ON b.account = c.account AND b.currency = c.currency
                )
                SELECT account, currency, 'OPEN',
                       LEAST(100, GREATEST(
                         coalesce(round(z * 10), 0),
                         CASE WHEN structuring_n >= 3 THEN 40 ELSE 0 END,
                         CASE WHEN fan_out_n >= 8 OR fan_in_n >= 8 THEN 40 ELSE 0 END
                       ))::int,
                       CASE
                         WHEN structuring_n >= 3 THEN 'structuring'
                         WHEN fan_out_n >= 8 THEN 'fan_out'
                         WHEN fan_in_n >= 8 THEN 'fan_in'
                         WHEN z >= 3 THEN 'velocity'
                         ELSE 'review'
                       END
                FROM scored
                WHERE structuring_n >= 3
                   OR fan_out_n >= 8
                   OR fan_in_n >= 8
                   OR z >= 2
                """,
                (as_of, as_of, as_of),
            )
        conn.commit()
    return loaded, positives


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--max-rows", type=int, default=None)
    parser.add_argument("--generate-sample", action="store_true")
    args = parser.parse_args()

    if args.generate_sample or not HI_SMALL.exists():
        rows = generate_sample(args.max_rows)
        write_synthetic_csv(rows)
        source = "synthetic"
        path = SYNTHETIC
        print(f"IBM HI-Small file not used. Loading synthetic ledger: {path}")
        loaded, positives = load(rows, ((row[0], row[9]) for row in rows))
    else:
        source = "hi-small"
        path = HI_SMALL
        print(f"Loading IBM HI-Small ledger: {path}")
        loaded, positives = load(
            iter_hi_small(path, args.max_rows),
            ((row[0], row[9]) for row in iter_hi_small(path, args.max_rows)),
            as_of=HI_SMALL_AS_OF,
        )
        print(f"alert_window_as_of={HI_SMALL_AS_OF.isoformat()}")
    write_manifest(source, path, loaded)
    print(f"loaded_transactions={loaded} eval_positives={positives} source={source}")


if __name__ == "__main__":
    main()
