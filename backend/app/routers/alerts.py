from fastapi import APIRouter, HTTPException, Query

from app.db.postgres import connection
from app.db.serialize import jsonable

router = APIRouter(prefix="/api/alerts", tags=["alerts"])


@router.get("")
async def list_alerts(
    status: str | None = Query(default=None),
    limit: int = Query(default=50, ge=1, le=200),
) -> dict:
    sql = """
        SELECT alert_id, account, currency, status, score, hard_signal, created_at
        FROM alerts
        WHERE ($1::text IS NULL OR status = $1)
        ORDER BY created_at DESC
        LIMIT $2
    """
    async with connection() as conn:
        rows = await conn.fetch(sql, status, limit)
    return {"items": [jsonable(row) for row in rows], "count": len(rows)}


@router.get("/{alert_id}")
async def get_alert(alert_id: str) -> dict:
    async with connection() as conn:
        row = await conn.fetchrow(
            """
            SELECT alert_id, account, currency, status, score, hard_signal, created_at
            FROM alerts
            WHERE alert_id = $1::uuid
            """,
            alert_id,
        )
    if row is None:
        raise HTTPException(status_code=404, detail="alert not found")
    return jsonable(row)
