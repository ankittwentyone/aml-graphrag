"""Column tokenization. The token map stays in Postgres, not in the prompt."""

from __future__ import annotations

import json
from uuid import UUID

import asyncpg

PREFIX = {"account": "ACCT", "bank": "BANK", "party": "PARTY"}


async def _existing(conn: asyncpg.Connection, investigation_id: str) -> dict[str, str]:
    rows = await conn.fetch(
        "SELECT token, value FROM token_maps WHERE investigation_id = $1::uuid",
        investigation_id,
    )
    return {row["value"]: row["token"] for row in rows}


async def mask_evidence(
    conn: asyncpg.Connection,
    investigation_id: UUID | str,
    evidence: dict,
    secrets: list[tuple[str, str]],
) -> dict:
    investigation_id = str(investigation_id)
    mapping = await _existing(conn, investigation_id)
    counters = {kind: 0 for kind in PREFIX}
    for token in mapping.values():
        prefix, _, number = token.partition("_")
        for kind, kind_prefix in PREFIX.items():
            if prefix == kind_prefix and number.isdigit():
                counters[kind] = max(counters[kind], int(number))

    ordered = sorted({(kind, value) for kind, value in secrets if value}, key=lambda item: len(item[1]), reverse=True)
    for kind, value in ordered:
        if value in mapping:
            continue
        counters[kind] += 1
        token = f"{PREFIX[kind]}_{counters[kind]:04d}"
        await conn.execute(
            """
            INSERT INTO token_maps (investigation_id, token, value)
            VALUES ($1::uuid, $2, $3)
            ON CONFLICT DO NOTHING
            """,
            investigation_id,
            token,
            value,
        )
        mapping[value] = token

    def walk(value):
        if isinstance(value, dict):
            return {key: walk(item) for key, item in value.items()}
        if isinstance(value, list):
            return [walk(item) for item in value]
        if isinstance(value, str):
            if value in mapping:
                return mapping[value]
            masked = value
            for raw, token in sorted(mapping.items(), key=lambda item: len(item[0]), reverse=True):
                if len(raw) >= 6:
                    masked = masked.replace(raw, token)
            return masked
        return value

    return walk(evidence)


async def rehydrate(conn: asyncpg.Connection, investigation_id: UUID | str, text: str) -> str:
    rows = await conn.fetch(
        """
        SELECT token, value FROM token_maps
        WHERE investigation_id = $1::uuid
        ORDER BY length(token) DESC
        """,
        str(investigation_id),
    )
    for row in rows:
        text = text.replace(row["token"], row["value"])
    return text
