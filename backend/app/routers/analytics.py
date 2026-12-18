from fastapi import APIRouter, Query

from app.db.postgres import connection
from app.db.serialize import jsonable

router = APIRouter(prefix="/api/analytics", tags=["analytics"])


@router.get("/daily")
async def daily_stats(
    currency: str | None = Query(default=None),
    limit: int = Query(default=90, ge=1, le=366),
) -> dict:
    sql = """
        SELECT day, currency, tx_count, amount_sum, laundering_count
        FROM daily_stats
        WHERE ($1::text IS NULL OR currency = $1)
        ORDER BY day DESC
        LIMIT $2
    """
    async with connection() as conn:
        rows = await conn.fetch(sql, currency, limit)
    return {"items": [jsonable(row) for row in rows], "count": len(rows)}
