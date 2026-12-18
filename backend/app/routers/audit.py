from fastapi import APIRouter, Query

from app.db.postgres import connection
from app.db.serialize import jsonable

router = APIRouter(prefix="/api/audit", tags=["audit"])


@router.get("/events")
async def list_events(
    investigation_id: str | None = Query(default=None),
    limit: int = Query(default=100, ge=1, le=500),
) -> dict:
    # aml_api can SELECT investigation_events. The read-only aml_audit role is for review tools.
    sql = """
        SELECT event_id, investigation_id, ts, kind, payload
        FROM investigation_events
        WHERE ($1::uuid IS NULL OR investigation_id = $1::uuid)
        ORDER BY ts DESC
        LIMIT $2
    """
    async with connection() as conn:
        rows = await conn.fetch(sql, investigation_id, limit)
    return {"items": [jsonable(row) for row in rows], "count": len(rows)}
