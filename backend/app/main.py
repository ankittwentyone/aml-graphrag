from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.config import get_settings
from app.db.postgres import close_pool, init_pool
from app.routers import alerts, analytics, audit, health, investigations


@asynccontextmanager
async def lifespan(_app: FastAPI):
    await init_pool()
    try:
        yield
    finally:
        await close_pool()


settings = get_settings()

app = FastAPI(title=settings.app_name, lifespan=lifespan)
app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origin_list,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(health.router)
app.include_router(alerts.router)
app.include_router(investigations.router)
app.include_router(analytics.router)
app.include_router(audit.router)
