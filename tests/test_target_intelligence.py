import unittest

from app.target_intelligence import TargetInputError, TargetType, normalize_target


class NormalizeTargetTests(unittest.TestCase):
    def test_normalizes_handle_and_public_link(self) -> None:
        handle = normalize_target("@Example_Channel", TargetType.CHANNEL)
        link = normalize_target("https://t.me/Example_Channel", TargetType.CHANNEL)
        self.assertEqual(handle, link)
        self.assertEqual(handle.key, "@example_channel")

    def test_accepts_public_preview_link(self) -> None:
        result = normalize_target("https://t.me/s/Example_Channel/123", TargetType.CHANNEL)
        self.assertEqual(result.key, "@example_channel")

    def test_rejects_non_telegram_and_invite_links(self) -> None:
        for value in ("https://example.com/channel", "https://t.me/+privateInvite"):
            with self.subTest(value=value), self.assertRaises(TargetInputError):
                normalize_target(value, TargetType.GROUP)

    def test_numeric_id_is_only_for_user_targets(self) -> None:
        result = normalize_target("123456", TargetType.USER)
        self.assertEqual(result.numeric_id, 123456)
        with self.assertRaises(TargetInputError):
            normalize_target("123456", TargetType.GROUP)

    def test_invalid_usernames_rejected(self) -> None:
        for value in ("ab", "bad-name"):
            with self.subTest(value=value), self.assertRaises(TargetInputError):
                normalize_target(value, TargetType.USER)


if __name__ == "__main__":
    unittest.main()
