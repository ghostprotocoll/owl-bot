import importlib
import os
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from fastapi import HTTPException


class AdminAuthorizationTests(unittest.IsolatedAsyncioTestCase):
    @classmethod
    def setUpClass(cls) -> None:
        with patch.dict(
            os.environ,
            {
                "BOT_TOKEN": f"123456:{'t' * 32}",
                "BOT_API_KEY": "t" * 32,
                "OWNER_ID": "111",
                "DATABASE_PATH": "/tmp/owlbot-admin-test.sqlite3",
            },
        ):
            cls.admin_module = importlib.import_module("app.admin")

    async def test_owner_is_always_super_admin_without_database_record(self) -> None:
        session = SimpleNamespace(get=AsyncMock())
        settings = SimpleNamespace(owner_id=111, admin_user_ids=frozenset())
        with patch.object(self.admin_module, "get_settings", return_value=settings):
            role = await self.admin_module.require_admin(session, 111, "settings")

        self.assertEqual(role, "super_admin")
        session.get.assert_not_awaited()

    async def test_unauthorized_numeric_id_is_rejected(self) -> None:
        session = SimpleNamespace(get=AsyncMock(return_value=None))
        settings = SimpleNamespace(owner_id=111, admin_user_ids=frozenset())
        with patch.object(self.admin_module, "get_settings", return_value=settings):
            with self.assertRaises(HTTPException) as ctx:
                await self.admin_module.require_admin(session, 222, "dashboard")

        self.assertEqual(ctx.exception.status_code, 403)
        self.assertIn("ACCESS DENIED.", ctx.exception.detail)

    async def test_analyst_cannot_restrict_users(self) -> None:
        record = SimpleNamespace(role="analyst")
        session = SimpleNamespace(get=AsyncMock(return_value=record))
        settings = SimpleNamespace(owner_id=111, admin_user_ids=frozenset())
        with patch.object(self.admin_module, "get_settings", return_value=settings):
            with self.assertRaises(HTTPException) as ctx:
                await self.admin_module.require_admin(session, 333, "users")

        self.assertEqual(ctx.exception.status_code, 403)


if __name__ == "__main__":
    unittest.main()
