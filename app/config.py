import base64
import binascii
import re
from functools import lru_cache
from pathlib import Path
from typing import Literal
from urllib.parse import urlparse

from pydantic import (
    AliasChoices,
    Field,
    SecretStr,
    ValidationError,
    field_validator,
    model_validator,
)
from pydantic_settings import BaseSettings, SettingsConfigDict
from sqlalchemy.engine import URL


class ConfigurationError(RuntimeError):
    pass


class Settings(BaseSettings):
    bot_token: SecretStr = Field(validation_alias=AliasChoices("BOT_TOKEN", "TELEGRAM_BOT_TOKEN"))
    bot_api_key: SecretStr = Field(min_length=32)
    owner_id: int = Field(gt=0, le=2**63 - 1)
    admin_ids: str = ""

    force_join_channel: str | None = None
    force_join_link: str | None = None

    payment_mode: Literal["manual"] = "manual"
    payment_instructions: str = ""

    database_path: Path = Path("data/owl.sqlite3")

    telegram_api_id: int | None = Field(default=None, gt=0)
    telegram_api_hash: SecretStr | None = None
    session_encryption_key: SecretStr | None = None

    bot_backend_url: str = "http://127.0.0.1:8000"
    support_contact: str | None = None
    log_level: str = "INFO"

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        env_ignore_empty=True,
        extra="ignore",
    )

    @field_validator("bot_token")
    @classmethod
    def validate_bot_token(cls, value: SecretStr) -> SecretStr:
        if not re.fullmatch(r"\d+:[A-Za-z0-9_-]{20,}", value.get_secret_value()):
            raise ValueError("must be a valid BotFather token")
        return value

    @field_validator("admin_ids")
    @classmethod
    def validate_admin_ids(cls, value: str) -> str:
        ids = [part.strip() for part in value.split(",") if part.strip()]
        if any(not item.isdecimal() or not 0 < int(item) <= 2**63 - 1 for item in ids):
            raise ValueError("must be a comma-separated list of positive Telegram numeric IDs")
        if len({int(item) for item in ids}) != len(ids):
            raise ValueError("must not contain duplicate Telegram numeric IDs")
        return ",".join(str(int(item)) for item in ids)

    @field_validator("force_join_channel")
    @classmethod
    def validate_force_join_channel(cls, value: str | None) -> str | None:
        if value is None:
            return None
        value = value.strip()
        if re.fullmatch(r"-?\d+", value) and int(value) != 0:
            return value
        username = value[1:] if value.startswith("@") else value
        if not re.fullmatch(r"[A-Za-z][A-Za-z0-9_]{4,31}", username):
            raise ValueError("must be a public channel username or positive numeric chat ID")
        return f"@{username}"

    @field_validator("force_join_link")
    @classmethod
    def validate_force_join_link(cls, value: str | None) -> str | None:
        if value is None:
            return None
        parsed = urlparse(value.strip())
        if parsed.scheme != "https" or parsed.hostname not in {"t.me", "www.t.me"}:
            raise ValueError("must be an https://t.me/ invitation or public channel link")
        if not parsed.path.strip("/"):
            raise ValueError("must include the channel or invitation path")
        return value.strip()

    @field_validator("telegram_api_hash")
    @classmethod
    def validate_api_hash(cls, value: SecretStr | None) -> SecretStr | None:
        if value is not None and not re.fullmatch(r"[A-Fa-f0-9]{32}", value.get_secret_value()):
            raise ValueError("must be a 32-character Telegram API hash")
        return value

    @field_validator("session_encryption_key")
    @classmethod
    def validate_encryption_key(cls, value: SecretStr | None) -> SecretStr | None:
        if value is None:
            return None
        try:
            decoded = base64.b64decode(
                value.get_secret_value().encode("ascii"),
                altchars=b"-_",
                validate=True,
            )
        except (UnicodeEncodeError, binascii.Error) as exc:
            raise ValueError("must be a valid Fernet key") from exc
        if len(decoded) != 32:
            raise ValueError("must be a valid Fernet key")
        return value

    @model_validator(mode="after")
    def validate_integrations(self) -> "Settings":
        if (self.telegram_api_id is None) != (self.telegram_api_hash is None):
            raise ValueError("TELEGRAM_API_ID and TELEGRAM_API_HASH must be configured together")
        if (self.force_join_channel is None) != (self.force_join_link is None):
            raise ValueError("FORCE_JOIN_CHANNEL and FORCE_JOIN_LINK must be set together")
        if self.force_join_channel and self.force_join_channel.startswith("@"):
            parsed = urlparse(self.force_join_link or "")
            path_parts = parsed.path.strip("/").split("/")
            if path_parts[0] == "s" and len(path_parts) > 1:
                channel_from_link = path_parts[1]
            else:
                channel_from_link = path_parts[0]
            channel_from_link = channel_from_link.lstrip("@")
            if channel_from_link.lower() != self.force_join_channel[1:].lower():
                raise ValueError(
                    "FORCE_JOIN_CHANNEL and FORCE_JOIN_LINK must identify the same channel"
                )
        return self

    @property
    def admin_user_ids(self) -> frozenset[int]:
        return frozenset(int(value) for value in self.admin_ids.split(",") if value)

    @property
    def database_url(self) -> URL:
        return URL.create("sqlite+aiosqlite", database=str(self.database_path.expanduser()))


@lru_cache
def get_settings() -> Settings:
    try:
        return Settings()
    except ValidationError as exc:
        descriptions = [
            f"{'.'.join(str(part) for part in error['loc'])}: {error['msg']}"
            for error in exc.errors(include_input=False)
        ]
        message = "Invalid OWL BOT configuration: " + "; ".join(descriptions)
        raise ConfigurationError(message) from None
