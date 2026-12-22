from sqlalchemy.ext.asyncio import AsyncSession

from app.models import SystemSetting, utc_now


async def get_setting(session: AsyncSession, key: str, default: str) -> str:
    record = await session.get(SystemSetting, key)
    return record.value if record is not None else default


async def set_setting(session: AsyncSession, key: str, value: str, actor_id: int) -> None:
    record = await session.get(SystemSetting, key)
    if record is None:
        session.add(SystemSetting(key=key, value=value, updated_by=actor_id))
    else:
        record.value = value
        record.updated_by = actor_id
        record.updated_at = utc_now()
