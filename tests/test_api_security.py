import importlib
import os
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from fastapi import HTTPException
from pydantic import SecretStr


class BotAuthorizationTests(unittest.IsolatedAsyncioTestCase):
    @classmethod
    def setUpClass(cls) -> None:
        with patch.dict(
            os.environ,
            {
                "BOT_TOKEN": f"123456:{'t' * 32}",
                "BOT_API_KEY": "t" * 32,
                "OWNER_ID": "123456789",
                "DATABASE_PATH": "/tmp/owlbot-test.sqlite3",
            },
        ):
            cls.api_module = importlib.import_module("app.api")

    async def test_accepts_the_configured_internal_key(self) -> None:
        key = "a" * 32
        with patch.object(
            self.api_module,
            "get_settings",
            return_value=SimpleNamespace(bot_api_key=SecretStr(key)),
        ):
            await self.api_module.require_bot_authorization(f"Bearer {key}")

    async def test_rejects_missing_or_incorrect_internal_key(self) -> None:
        key = "a" * 32
        with patch.object(
            self.api_module,
            "get_settings",
            return_value=SimpleNamespace(bot_api_key=SecretStr(key)),
        ):
            for authorization in (None, "Bearer wrong", key):
                with (
                    self.subTest(authorization=authorization),
                    self.assertRaises(HTTPException) as ctx,
                ):
                    await self.api_module.require_bot_authorization(authorization)
                self.assertEqual(ctx.exception.status_code, 401)


if __name__ == "__main__":
    unittest.main()
