import asyncio
from collections.abc import AsyncIterator
from pathlib import Path

from alembic import command
from alembic.config import Config
from sqlalchemy import event
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from app.config import get_settings

settings = get_settings()
settings.database_path.expanduser().parent.mkdir(parents=True, exist_ok=True)
engine = create_async_engine(settings.database_url, pool_pre_ping=True)
SessionLocal = async_sessionmaker(engine, expire_on_commit=False)


@event.listens_for(engine.sync_engine, "connect")
def enable_sqlite_foreign_keys(connection, _record) -> None:
    cursor = connection.cursor()
    cursor.execute("PRAGMA foreign_keys=ON")
    cursor.close()


async def get_session() -> AsyncIterator[AsyncSession]:
    async with SessionLocal() as session:
        yield session


async def initialize_database() -> None:
    settings = get_settings()
    database_path = settings.database_path.expanduser()
    database_path.parent.mkdir(parents=True, exist_ok=True)
    alembic_config_path = Path(__file__).resolve().parent.parent / "alembic.ini"
    url = settings.database_url.render_as_string(hide_password=False).replace("%", "%%")

    def upgrade_schema() -> None:
        config = Config(str(alembic_config_path))
        config.set_main_option("sqlalchemy.url", url)
        command.upgrade(config, "head")

    await asyncio.to_thread(upgrade_schema)
