import logging

from fastapi import Depends, FastAPI
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.admin import router as admin_router
from app.api import router as api_router
from app.config import get_settings
from app.database import engine, get_session

logging.basicConfig(level=get_settings().log_level.upper())
app = FastAPI(title="OWL BOT API", version="0.1.0")
app.include_router(api_router)
app.include_router(admin_router)


@app.get("/health")
async def health(session: AsyncSession = Depends(get_session)) -> dict[str, str]:
    await session.execute(text("SELECT 1"))
    return {"status": "ok", "database": "ok"}


@app.on_event("shutdown")
async def close_database() -> None:
    await engine.dispose()
