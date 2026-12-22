import os
import unittest
from unittest.mock import patch

from pydantic import ValidationError

from app.config import ConfigurationError, Settings, get_settings

BASE_ENV = {
    "BOT_TOKEN": f"123456:{'t' * 32}",
    "BOT_API_KEY": "a" * 32,
    "OWNER_ID": "123456789",
    "DATABASE_PATH": "data/owl.sqlite3",
}


class SettingsTests(unittest.TestCase):
    def settings_from(self, overrides: dict[str, str] | None = None) -> Settings:
        values = {**BASE_ENV, **(overrides or {})}
        with patch.dict(os.environ, values, clear=True):
            return Settings(_env_file=None)

    def test_reads_owner_and_admin_ids_as_numeric_ids(self) -> None:
        settings = self.settings_from({"ADMIN_IDS": "987654321,456789123"})

        self.assertEqual(settings.owner_id, 123456789)
        self.assertEqual(settings.admin_user_ids, {987654321, 456789123})

    def test_rejects_invalid_or_duplicate_admin_ids(self) -> None:
        for value in ("username", "123,123"):
            with self.subTest(value=value), self.assertRaises(ValidationError):
                self.settings_from({"ADMIN_IDS": value})

    def test_force_join_requires_matching_channel_and_public_link(self) -> None:
        settings = self.settings_from(
            {
                "FORCE_JOIN_CHANNEL": "@OwlBotNews",
                "FORCE_JOIN_LINK": "https://t.me/OwlBotNews",
            }
        )
        self.assertEqual(settings.force_join_channel, "@OwlBotNews")

        with self.assertRaises(ValidationError):
            self.settings_from(
                {
                    "FORCE_JOIN_CHANNEL": "@OwlBotNews",
                    "FORCE_JOIN_LINK": "https://t.me/AnotherChannel",
                }
            )

    def test_rejects_partial_mtproto_configuration(self) -> None:
        with self.assertRaises(ValidationError):
            self.settings_from({"TELEGRAM_API_ID": "12345"})

    def test_startup_error_does_not_expose_secret_values(self) -> None:
        token = "do-not-print-this-token"
        with patch.dict(
            os.environ,
            {
                "BOT_TOKEN": token,
                "BOT_API_KEY": "too-short",
                "OWNER_ID": "not-a-number",
            },
            clear=True,
        ):
            get_settings.cache_clear()
            try:
                with self.assertRaises(ConfigurationError) as context:
                    get_settings()
            finally:
                get_settings.cache_clear()

        self.assertNotIn(token, str(context.exception))


if __name__ == "__main__":
    unittest.main()
