import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock

from aiogram.exceptions import TelegramBadRequest
from aiogram.methods import GetChat

from app.operations import inspect_target
from app.target_intelligence import NormalizedTarget, TargetType


class InspectTargetTests(unittest.IsolatedAsyncioTestCase):
    async def test_unresolvable_chat_is_not_reported_as_unknown_or_banned(self) -> None:
        bot = SimpleNamespace(
            get_chat=AsyncMock(
                side_effect=TelegramBadRequest(
                    method=GetChat(chat_id="@example"),
                    message="chat not found",
                )
            )
        )
        target = NormalizedTarget("@example", TargetType.CHANNEL, "example", None)

        status, details = await inspect_target(bot, target)

        self.assertEqual(status, "UNABLE_TO_VERIFY")
        self.assertIn("private, or inaccessible", details["message"])

    async def test_chat_type_mismatch_is_not_accepted_as_accessible(self) -> None:
        chat = SimpleNamespace(
            title="Example",
            username="example",
            type="supergroup",
            description=None,
        )
        bot = SimpleNamespace(get_chat=AsyncMock(return_value=chat))
        target = NormalizedTarget("@example", TargetType.CHANNEL, "example", None)

        status, details = await inspect_target(bot, target)

        self.assertEqual(status, "UNABLE_TO_VERIFY")
        self.assertIn("type mismatch", details["message"])

    async def test_user_lookup_does_not_attempt_unsupported_bot_api_search(self) -> None:
        bot = SimpleNamespace(get_chat=AsyncMock())
        target = NormalizedTarget("@example", TargetType.USER, "example", None)

        status, _ = await inspect_target(bot, target)

        self.assertEqual(status, "UNVERIFIED")
        bot.get_chat.assert_not_awaited()

    async def test_check_victim_can_show_accessible_public_group_metadata(self) -> None:
        chat = SimpleNamespace(
            id=-100123,
            title="Example Group",
            username="example",
            type="supergroup",
            description="Public information",
        )
        bot = SimpleNamespace(
            get_chat=AsyncMock(return_value=chat),
            get_chat_member_count=AsyncMock(return_value=12),
        )
        target = NormalizedTarget("@example", TargetType.USER, "example", None)

        status, details = await inspect_target(bot, target, resolve_visible_users=True)

        self.assertEqual(status, "PUBLICLY_ACCESSIBLE")
        self.assertEqual(details["title"], "Example Group")
        self.assertEqual(details["member_count"], 12)


if __name__ == "__main__":
    unittest.main()
