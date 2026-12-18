from fastapi import APIRouter, HTTPException

from app.db.postgres import connection

router = APIRouter(prefix="/api/investigations", tags=["investigations"])


@router.get("/{investigation_id}")
async def get_investigation(investigation_id: str) -> dict:
    async with connection() as conn:
        row = await conn.fetchrow(
            """
            SELECT investigation_id, alert_id, status, created_at
            FROM investigations
            WHERE investigation_id = $1::uuid
            """,
            investigation_id,
        )
    if row is None:
        raise HTTPException(status_code=404, detail="investigation not found")
    return dict(row)


@router.post("/{investigation_id}/run")
async def run_investigation(investigation_id: str) -> dict:
    """Reserved for the LangGraph investigation run. Routing and lookup are live."""
    async with connection() as conn:
        row = await conn.fetchrow(
            """
            SELECT investigation_id, alert_id, status
            FROM investigations
            WHERE investigation_id = $1::uuid
            """,
            investigation_id,
        )
    if row is None:
        raise HTTPException(status_code=404, detail="investigation not found")
    return {
        "investigation_id": str(row["investigation_id"]),
        "status": row["status"],
        "pipeline": "not_started",
        "detail": "LangGraph investigation run is the next implementation step.",
    }
