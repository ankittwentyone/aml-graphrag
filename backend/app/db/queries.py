"""Indexed SQL used by an investigation. Callers pass an aml_api connection."""

from __future__ import annotations

from decimal import Decimal
from uuid import UUID

import asyncpg

from app.constants import (
    CYCLE_HOURS,
    CYCLE_MAX_HOPS,
    FAN_MAX_DISPERSION,
    FAN_MIN_COUNTERPARTIES,
    LATERAL_LIMIT,
    PASS_THROUGH_HOURS,
    PASS_THROUGH_MAX_RELATIVE_DELTA,
    RECENT_WINDOW_HOURS,
    STRUCTURING_MAX,
    STRUCTURING_MIN,
    STRUCTURING_MIN_COUNT,
    SUBGRAPH_NODE_CAP,
)
from app.db.serialize import jsonable


def _money(value: Decimal | None) -> str | None:
    if value is None:
        return None
    return f"{value.quantize(Decimal('0.01')):.2f}"


def _timed_out(exc: Exception) -> bool:
    if isinstance(exc, TimeoutError | asyncpg.exceptions.QueryCanceledError):
        return True
    sqlstate = getattr(exc, "sqlstate", None)
    return sqlstate == "57014"


async def account_ref_ts(conn: asyncpg.Connection, account: str):
    return await conn.fetchval(
        """
        SELECT max(ts) FROM transactions
        WHERE from_account = $1 OR to_account = $1
        """,
        account,
    )


async def get_account_baseline_and_zscore(
    conn: asyncpg.Connection, account: str, currency: str
) -> dict:
    ref_ts = await account_ref_ts(conn, account)
    baseline = await conn.fetchrow(
        """
        SELECT n_90d, mean_amt, std_amt
        FROM account_baselines
        WHERE account = $1 AND currency = $2
        """,
        account,
        currency,
    )
    recent = await conn.fetchrow(
        """
        SELECT count(*)::int AS n, avg(amount) AS mean_amt
        FROM transactions
        WHERE from_account = $1 AND currency = $2
          AND ($3::timestamptz IS NULL OR ts > $3 - make_interval(hours => $4))
          AND ($3::timestamptz IS NULL OR ts <= $3)
        """,
        account,
        currency,
        ref_ts,
        RECENT_WINDOW_HOURS,
    )
    z_score = None
    if baseline and recent and baseline["std_amt"] and baseline["std_amt"] > 0 and recent["mean_amt"] is not None:
        z_score = float((recent["mean_amt"] - baseline["mean_amt"]) / baseline["std_amt"])
    return {
        "account": account,
        "currency": currency,
        "ref_ts": ref_ts.isoformat() if ref_ts else None,
        "n_prior": baseline["n_90d"] if baseline else 0,
        "mean_prior": _money(baseline["mean_amt"]) if baseline else None,
        "std_prior": _money(baseline["std_amt"]) if baseline else None,
        "n_recent": recent["n"] if recent else 0,
        "mean_recent": _money(recent["mean_amt"]) if recent else None,
        "z_score": z_score,
    }


async def get_typology_aggregates(
    conn: asyncpg.Connection, account: str, ref_ts
) -> dict:
    structuring = await conn.fetchval(
        """
        SELECT count(*)::int
        FROM transactions
        WHERE from_account = $1
          AND ts > $2::timestamptz - interval '24 hours'
          AND ts <= $2::timestamptz
          AND amount >= $3 AND amount < $4
        """,
        account,
        ref_ts,
        STRUCTURING_MIN,
        STRUCTURING_MAX,
    )
    fan_out = await conn.fetchrow(
        """
        SELECT count(DISTINCT to_account)::int AS n,
               coalesce(stddev_samp(amount) / nullif(avg(amount), 0), 0) AS dispersion
        FROM transactions
        WHERE from_account = $1
          AND ts > $2::timestamptz - interval '24 hours'
          AND ts <= $2::timestamptz
        """,
        account,
        ref_ts,
    )
    fan_in = await conn.fetchrow(
        """
        SELECT count(DISTINCT from_account)::int AS n,
               coalesce(stddev_samp(amount) / nullif(avg(amount), 0), 0) AS dispersion
        FROM transactions
        WHERE to_account = $1
          AND ts > $2::timestamptz - interval '24 hours'
          AND ts <= $2::timestamptz
        """,
        account,
        ref_ts,
    )
    flow = await conn.fetchrow(
        """
        WITH inbound AS (
          SELECT from_account AS counterparty, sum(amount) AS total
          FROM transactions
          WHERE to_account = $1
            AND ts > $2::timestamptz - make_interval(hours => $3)
            AND ts <= $2::timestamptz
          GROUP BY from_account
        ),
        outbound AS (
          SELECT to_account AS counterparty, sum(amount) AS total
          FROM transactions
          WHERE from_account = $1
            AND ts > $2::timestamptz - make_interval(hours => $3)
            AND ts <= $2::timestamptz
          GROUP BY to_account
        )
        SELECT
          coalesce((SELECT sum(total) FROM inbound), 0) AS inbound_sum,
          coalesce((SELECT sum(total) FROM outbound), 0) AS outbound_sum,
          EXISTS (
            SELECT 1 FROM inbound i
            JOIN outbound o ON i.counterparty <> o.counterparty
          ) AS distinct_counterparties
        """,
        account,
        ref_ts,
        PASS_THROUGH_HOURS,
    )
    inbound_sum = flow["inbound_sum"]
    outbound_sum = flow["outbound_sum"]
    relative = None
    pass_through = False
    if inbound_sum and outbound_sum and inbound_sum > 0 and outbound_sum > 0:
        relative = abs(inbound_sum - outbound_sum) / max(inbound_sum, outbound_sum)
        pass_through = bool(flow["distinct_counterparties"]) and relative <= PASS_THROUGH_MAX_RELATIVE_DELTA
    fan_out_hit = fan_out["n"] >= FAN_MIN_COUNTERPARTIES and Decimal(fan_out["dispersion"]) <= FAN_MAX_DISPERSION
    fan_in_hit = fan_in["n"] >= FAN_MIN_COUNTERPARTIES and Decimal(fan_in["dispersion"]) <= FAN_MAX_DISPERSION
    return {
        "structuring_count": structuring,
        "structuring": structuring >= STRUCTURING_MIN_COUNT,
        "fan_out_count": fan_out["n"],
        "fan_out_dispersion": float(fan_out["dispersion"]),
        "fan_out": fan_out_hit,
        "fan_in_count": fan_in["n"],
        "fan_in_dispersion": float(fan_in["dispersion"]),
        "fan_in": fan_in_hit,
        "pass_through": pass_through,
        "inbound_sum": _money(inbound_sum),
        "outbound_sum": _money(outbound_sum),
        "pass_through_relative_delta": float(relative) if relative is not None else None,
    }


async def find_cycles_72h(conn: asyncpg.Connection, account: str, ref_ts) -> dict:
    sql = f"""
        WITH RECURSIVE walk AS (
          SELECT t.tx_id, t.from_account, t.to_account, t.ts,
                 ARRAY[t.from_account, t.to_account]::text[] AS path,
                 ARRAY[t.tx_id]::text[] AS tx_path,
                 t.ts AS started_at,
                 1 AS depth
          FROM transactions t
          WHERE t.from_account = $1
            AND t.ts <= $2::timestamptz
            AND t.ts > $2::timestamptz - interval '{CYCLE_HOURS} hours'
          UNION ALL
          SELECT nxt.tx_id, nxt.from_account, nxt.to_account, nxt.ts,
                 w.path || nxt.to_account,
                 w.tx_path || nxt.tx_id,
                 w.started_at,
                 w.depth + 1
          FROM walk w
          CROSS JOIN LATERAL (
            SELECT tx_id, from_account, to_account, ts
            FROM transactions
            WHERE from_account = w.to_account
              AND ts > w.ts
              AND ts <= $2::timestamptz
              AND ts <= w.started_at + interval '{CYCLE_HOURS} hours'
              AND (
                (w.depth >= 2 AND to_account = $1)
                OR NOT to_account = ANY (w.path)
              )
            ORDER BY ts
            LIMIT {LATERAL_LIMIT}
          ) nxt
          WHERE w.depth < {CYCLE_MAX_HOPS}
            AND w.to_account <> $1
        )
        SELECT path, tx_path, depth
        FROM walk
        WHERE depth BETWEEN 3 AND {CYCLE_MAX_HOPS}
          AND to_account = $1
    """
    try:
        rows = await conn.fetch(sql, account, ref_ts)
    except Exception as exc:
        if _timed_out(exc):
            return {"cycles": [], "timed_out": True}
        raise
    cycles = [
        {"path": list(row["path"]), "tx_ids": list(row["tx_path"]), "hops": row["depth"]}
        for row in rows
    ]
    return {"cycles": cycles, "timed_out": False}


async def get_subgraph_edges(
    conn: asyncpg.Connection, account: str, max_nodes: int = SUBGRAPH_NODE_CAP
) -> dict:
    ref_ts = await account_ref_ts(conn, account)
    rows = await conn.fetch(
        """
        WITH first_hop AS (
          SELECT tx_id, from_account, to_account, amount, ts
          FROM transactions
          WHERE (from_account = $1 OR to_account = $1)
            AND ($2::timestamptz IS NULL OR ts > $2 - interval '72 hours')
            AND ($2::timestamptz IS NULL OR ts <= $2)
        ),
        neighbors AS (
          SELECT from_account AS account FROM first_hop
          UNION
          SELECT to_account FROM first_hop
        ),
        second_hop AS (
          SELECT t.tx_id, t.from_account, t.to_account, t.amount, t.ts
          FROM transactions t
          JOIN neighbors n ON t.from_account = n.account OR t.to_account = n.account
          WHERE ($2::timestamptz IS NULL OR t.ts > $2 - interval '72 hours')
            AND ($2::timestamptz IS NULL OR t.ts <= $2)
        )
        SELECT DISTINCT tx_id, from_account, to_account, amount, ts
        FROM (
          SELECT * FROM first_hop
          UNION ALL
          SELECT * FROM second_hop
        ) edges
        ORDER BY amount DESC, ts DESC
        """,
        account,
        ref_ts,
    )
    nodes: list[str] = []
    seen = set()
    for row in rows:
        for name in (row["from_account"], row["to_account"]):
            if name not in seen:
                seen.add(name)
                nodes.append(name)
            if len(seen) >= max_nodes:
                break
        if len(seen) >= max_nodes:
            break
    allowed = set(nodes)
    if account not in allowed and len(allowed) < max_nodes:
        allowed.add(account)
    edges = []
    for row in rows:
        if row["from_account"] in allowed and row["to_account"] in allowed:
            edges.append(
                {
                    "tx_id": row["tx_id"],
                    "source": row["from_account"],
                    "target": row["to_account"],
                    "amount": _money(row["amount"]),
                    "ts": row["ts"].isoformat(),
                }
            )
    return {
        "nodes": [{"id": name, "label": name} for name in allowed],
        "edges": edges,
        "truncated": len(seen) >= max_nodes,
    }


async def hybrid_rrf_search(
    conn: asyncpg.Connection,
    query_embedding: list[float],
    query_text: str,
    top_k: int = 6,
) -> list[dict]:
    literal = "[" + ",".join(f"{float(value):.7f}" for value in query_embedding) + "]"
    rows = await conn.fetch(
        """
        WITH dense AS MATERIALIZED (
          SELECT chunk_id,
                 row_number() OVER (ORDER BY embedding <=> $1::vector) AS rnk
          FROM statute_chunks
          ORDER BY embedding <=> $1::vector
          LIMIT 20
        ),
        sparse AS MATERIALIZED (
          SELECT chunk_id,
                 row_number() OVER (ORDER BY ts_rank_cd(tsv, q) DESC) AS rnk
          FROM statute_chunks,
               websearch_to_tsquery('english', $2) q
          WHERE tsv @@ q
          LIMIT 20
        ),
        fused AS (
          SELECT coalesce(d.chunk_id, s.chunk_id) AS chunk_id,
                 coalesce(1.0 / (60 + d.rnk), 0)
               + coalesce(1.0 / (60 + s.rnk), 0) AS rrf
          FROM dense d
          FULL OUTER JOIN sparse s USING (chunk_id)
        )
        SELECT c.chunk_id, c.source, c.section, c.body, f.rrf
        FROM fused f
        JOIN statute_chunks c ON c.chunk_id = f.chunk_id
        ORDER BY f.rrf DESC
        LIMIT $3
        """,
        literal,
        query_text,
        top_k,
    )
    return [jsonable(row) for row in rows]


async def fuzzy_watchlist_lookup(conn: asyncpg.Connection, party_name: str) -> list[dict]:
    rows = await conn.fetch(
        """
        SELECT name_id, name, list, similarity(name, $1) AS score
        FROM watchlist_names
        WHERE name % $1 OR similarity(name, $1) > 0.3
        ORDER BY score DESC
        LIMIT 5
        """,
        party_name,
    )
    return [
        {
            "name_id": row["name_id"],
            "name": row["name"],
            "list": row["list"],
            "score": float(row["score"]),
        }
        for row in rows
    ]


async def get_transactions_by_ids(conn: asyncpg.Connection, tx_ids: list[str]) -> list[dict]:
    if not tx_ids:
        return []
    rows = await conn.fetch(
        """
        SELECT tx_id, ts, from_bank, from_account, to_bank, to_account,
               amount, currency, payment_format
        FROM transactions
        WHERE tx_id = ANY($1::text[])
        """,
        tx_ids,
    )
    found = {row["tx_id"]: jsonable(row) for row in rows}
    return [found[tx_id] for tx_id in tx_ids if tx_id in found]


async def insert_investigation_event(
    conn: asyncpg.Connection, investigation_id: UUID | str, kind: str, payload: dict
) -> int:
    return await conn.fetchval(
        """
        INSERT INTO investigation_events (investigation_id, kind, payload)
        VALUES ($1::uuid, $2, $3::jsonb)
        RETURNING event_id
        """,
        str(investigation_id),
        kind,
        payload,
    )
