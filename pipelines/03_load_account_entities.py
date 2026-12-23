"""Load HI-Small account entity names. Does not touch the transaction ledger."""

from __future__ import annotations

import csv
from pathlib import Path

from db import ROOT, connect

ACCOUNTS = ROOT / "archive" / "HI-Small_accounts.csv"


def main() -> None:
    if not ACCOUNTS.exists():
        raise SystemExit(f"missing {ACCOUNTS}")
    with connect() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                CREATE TABLE IF NOT EXISTS account_entities (
                  account        text PRIMARY KEY,
                  bank_id        text NOT NULL,
                  bank_name      text NOT NULL,
                  account_number text NOT NULL,
                  entity_id      text NOT NULL,
                  entity_name    text NOT NULL
                )
                """
            )
            cur.execute(
                "CREATE INDEX IF NOT EXISTS account_entities_name_trgm ON account_entities USING gin (entity_name gin_trgm_ops)"
            )
            cur.execute("TRUNCATE account_entities")
            with ACCOUNTS.open(newline="", encoding="utf-8-sig") as handle:
                reader = csv.DictReader(handle)
                with cur.copy(
                    """
                    COPY account_entities (
                      account, bank_id, bank_name, account_number, entity_id, entity_name
                    ) FROM STDIN
                    """
                ) as copy:
                    loaded = 0
                    for row in reader:
                        bank_id = row["Bank ID"].strip()
                        account_number = row["Account Number"].strip()
                        copy.write_row(
                            (
                                f"{bank_id}:{account_number}",
                                bank_id,
                                row["Bank Name"].strip(),
                                account_number,
                                row["Entity ID"].strip(),
                                row["Entity Name"].strip(),
                            )
                        )
                        loaded += 1
            # Accounts CSV strips leading zeros; the ledger keeps the transaction-file bank id.
            cur.execute(
                """
                CREATE TEMP TABLE ledger_accounts AS
                SELECT DISTINCT from_account AS account FROM transactions
                UNION
                SELECT DISTINCT to_account FROM transactions
                """
            )
            cur.execute(
                """
                UPDATE account_entities e
                SET account = l.account,
                    bank_id = split_part(l.account, ':', 1)
                FROM ledger_accounts l
                WHERE split_part(l.account, ':', 2) = e.account_number
                  AND ltrim(split_part(l.account, ':', 1), '0')
                      = coalesce(nullif(ltrim(e.bank_id, '0'), ''), '0')
                  AND e.account <> l.account
                """
            )
            cur.execute("GRANT SELECT ON account_entities TO aml_api")
            cur.execute(
                """
                SELECT count(*) FROM alerts a
                JOIN account_entities e ON e.account = a.account
                """
            )
            matched = cur.fetchone()[0]
        conn.commit()
    print(f"account_entities={loaded} alerts_with_entity={matched}")


if __name__ == "__main__":
    main()
