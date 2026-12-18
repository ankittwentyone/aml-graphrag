from fastapi import APIRouter, HTTPException

from app.db.postgres import connection

router = APIRouter(tags=["health"])


@router.get("/health")
async def health() -> dict[str, str]:
    return {"status": "ok"}


@router.get("/health/db")
async def health_db() -> dict[str, str]:
    try:
        async with connection() as conn:
            version = await conn.fetchval("SELECT version()")
            vector = await conn.fetchval(
                "SELECT extversion FROM pg_extension WHERE extname = 'vector'"
            )
            role = await conn.fetchval("SELECT current_user")
    except Exception as exc:
        raise HTTPException(status_code=503, detail=f"database unavailable: {exc}") from exc

    return {
        "status": "ok",
        "role": role,
        "postgres": version,
        "pgvector": vector or "missing",
    }
