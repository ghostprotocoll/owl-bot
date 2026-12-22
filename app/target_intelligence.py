from dataclasses import dataclass
from enum import StrEnum
from urllib.parse import unquote, urlparse


class TargetType(StrEnum):
    CHANNEL = "CHANNEL"
    GROUP = "GROUP"
    USER = "USER"


class TargetInputError(ValueError):
    pass


@dataclass(frozen=True)
class NormalizedTarget:
    key: str
    target_type: TargetType
    username: str | None
    numeric_id: int | None


def normalize_target(raw: str, target_type: TargetType) -> NormalizedTarget:
    value = raw.strip()
    if not value:
        raise TargetInputError("Enter a target.")

    if value.startswith("@"):
        value = value[1:]
    elif "://" in value:
        parsed = urlparse(value)
        if parsed.scheme not in {"http", "https"} or parsed.hostname not in {
            "t.me",
            "www.t.me",
            "telegram.me",
            "www.telegram.me",
        }:
            raise TargetInputError("Use a public t.me or telegram.me link.")
        parts = [unquote(part) for part in parsed.path.split("/") if part]
        if not parts or parts[0].lower() == "joinchat" or parts[0].startswith("+"):
            raise TargetInputError("Private invite links cannot be resolved.")
        if parts[0].lower() == "s":
            parts = parts[1:]
        if not parts:
            raise TargetInputError("The link does not contain a public username.")
        value = parts[0]

    if value.isdecimal():
        if target_type is not TargetType.USER:
            raise TargetInputError("Numeric IDs are only accepted for user checks.")
        numeric_id = int(value)
        if numeric_id <= 0 or numeric_id > 2**63 - 1:
            raise TargetInputError("Enter a valid positive Telegram ID.")
        return NormalizedTarget(str(numeric_id), target_type, None, numeric_id)

    if len(value) < 5 or len(value) > 32 or not value.isascii():
        raise TargetInputError("Telegram usernames must contain 5 to 32 ASCII characters.")
    if not value[0].isalpha() or not all(char.isalnum() or char == "_" for char in value):
        raise TargetInputError("That does not look like a Telegram username.")

    username = value.lower()
    return NormalizedTarget(f"@{username}", target_type, username, None)
