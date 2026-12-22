import asyncio
import logging

import uvicorn

from app.bot import run_bot
from app.config import get_settings
from app.database import initialize_database


async def main() -> None:
    settings = get_settings()
    logging.basicConfig(level=settings.log_level.upper())
    await initialize_database()

    api_server = uvicorn.Server(
        uvicorn.Config(
            "app.main:app",
            host="127.0.0.1",
            port=8000,
            log_level=settings.log_level.lower(),
        )
    )
    api_task = asyncio.create_task(api_server.serve())
    try:
        while not api_server.started:
            if api_task.done():
                await api_task
                raise RuntimeError("The private OWL BOT API failed to start.")
            await asyncio.sleep(0.05)
        await run_bot()
    finally:
        api_server.should_exit = True
        await api_task

if __name__ == "__main__":
    asyncio.run(main())
