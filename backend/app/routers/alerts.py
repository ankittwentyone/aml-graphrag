from fastapi import APIRouter, HTTPException, Query

from app.db.postgres import connection
from app.db.serialize import jsonable

router = APIRouter(prefix="/api/alerts", tags=["alerts"])

RISK_ORDER = """
    CASE
      WHEN position(',' IN coalesce(hard_signal, '')) > 0 THEN 0
      WHEN hard_signal IN ('cycle', 'cycle_72h') THEN 1
      WHEN hard_signal = 'pass_through' THEN 2
      WHEN hard_signal = 'structuring' THEN 3
      WHEN hard_signal IN ('fan_out', 'fan_in') THEN 4
      WHEN hard_signal = 'review' THEN 5
      ELSE 6
    END,
    score DESC NULLS LAST,
    account
"""


@router.get("")
async def list_alerts(
    status: str | None = Query(default=None),
    signal: str | None = Query(default=None),
    q: str | None = Query(default=None),
    limit: int = Query(default=100, ge=1, le=200),
) -> dict:
    sql = f"""
        SELECT a.alert_id, a.account, a.currency, a.status, a.score, a.hard_signal, a.created_at,
               e.entity_name
        FROM alerts a
        LEFT JOIN account_entities e ON e.account = a.account
        WHERE ($1::text IS NULL OR a.status = $1)
          AND (
            $2::text IS NULL
            OR a.hard_signal = $2
            OR (
              $2 = 'motif' AND (
                a.hard_signal IN ('structuring', 'fan_in', 'fan_out', 'pass_through', 'cycle', 'cycle_72h')
                OR position(',' IN coalesce(a.hard_signal, '')) > 0
              )
            )
            OR ($2 = 'multi' AND position(',' IN coalesce(a.hard_signal, '')) > 0)
          )
          AND (
            $3::text IS NULL
            OR a.account ILIKE '%' || $3 || '%'
            OR coalesce(e.entity_name, '') ILIKE '%' || $3 || '%'
          )
        ORDER BY {RISK_ORDER}
        LIMIT $4
    """
    async with connection() as conn:
        rows = await conn.fetch(sql, status, signal, q, limit)
        total = await conn.fetchval(
            """
            SELECT count(*) FROM alerts a
            LEFT JOIN account_entities e ON e.account = a.account
            WHERE ($1::text IS NULL OR a.status = $1)
              AND (
                $2::text IS NULL
                OR a.hard_signal = $2
                OR (
              $2 = 'motif' AND (
                a.hard_signal IN ('structuring', 'fan_in', 'fan_out', 'pass_through', 'cycle', 'cycle_72h')
                OR position(',' IN coalesce(a.hard_signal, '')) > 0
              )
            )
                OR ($2 = 'multi' AND position(',' IN coalesce(a.hard_signal, '')) > 0)
              )
              AND (
                $3::text IS NULL
                OR a.account ILIKE '%' || $3 || '%'
                OR coalesce(e.entity_name, '') ILIKE '%' || $3 || '%'
              )
            """,
            status,
            signal,
            q,
        )
    return {"items": [jsonable(row) for row in rows], "count": total}


@router.get("/{alert_id}")
async def get_alert(alert_id: str) -> dict:
    async with connection() as conn:
        row = await conn.fetchrow(
            """
            SELECT a.alert_id, a.account, a.currency, a.status, a.score, a.hard_signal, a.created_at,
                   e.entity_name
            FROM alerts a
            LEFT JOIN account_entities e ON e.account = a.account
            WHERE a.alert_id = $1::uuid
            """,
            alert_id,
        )
    if row is None:
        raise HTTPException(status_code=404, detail="alert not found")
    return jsonable(row)
