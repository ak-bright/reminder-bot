"""All configuration comes from environment variables (or a local .env file).

pydantic-settings reads each field from the env var with the same name in UPPER_CASE,
e.g. `telegram_bot_token` <- TELEGRAM_BOT_TOKEN.
"""

from typing import Literal

from pydantic import SecretStr, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

from reminderbot.core.timezones import is_valid_timezone

DEFAULT_DATABASE_URL = "sqlite+aiosqlite:///./reminderbot.db"


def async_database_url(url: str) -> str:
    """Hosting services usually hand out 'postgres://...' or 'postgresql://...'.
    SQLAlchemy needs to be told to use the async driver: 'postgresql+asyncpg://...'."""
    for prefix in ("postgres://", "postgresql://"):
        if url.startswith(prefix):
            return "postgresql+asyncpg://" + url.removeprefix(prefix)
    return url


class DatabaseSettings(BaseSettings):
    """Only the database URL. Used by the `alembic` command, which shouldn't need
    a Telegram token just to update the database."""

    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    database_url: str = DEFAULT_DATABASE_URL

    @field_validator("database_url")
    @classmethod
    def _async_driver(cls, value: str) -> str:
        return async_database_url(value)


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    # Required. SecretStr hides the value if the settings object is ever printed or logged.
    telegram_bot_token: SecretStr

    # AI (used from M4). Model names live here, never in the logic.
    anthropic_api_key: SecretStr | None = None
    model_parser: str = "claude-haiku-5-5"
    model_assistant: str = "claude-sonnet-5-5"
    ai_daily_limit: int = 30
    ai_max_input_chars: int = 2000
    ai_max_output_tokens: int = 1024

    # Database. SQLite file in development; Postgres URL in production (M8).
    database_url: str = DEFAULT_DATABASE_URL

    # Behaviour
    default_timezone: str = "Africa/Accra"
    scheduler_interval_seconds: int = 30

    # How Telegram reaches us (M8). "polling": we ask Telegram for new messages
    # (easy, works on a laptop). "webhook": Telegram sends them to our public HTTPS
    # address (better for servers). Both modes serve GET /health on PORT.
    bot_mode: Literal["polling", "webhook"] = "polling"
    webhook_url: str | None = None  # public base address, e.g. https://bot.example.com
    webhook_secret: SecretStr | None = None  # Telegram sends it back on every update
    host: str = "0.0.0.0"
    port: int = 8080

    # Logging
    log_level: str = "INFO"
    log_json: bool = False

    @field_validator("database_url")
    @classmethod
    def _async_driver(cls, value: str) -> str:
        return async_database_url(value)

    @model_validator(mode="after")
    def _check_webhook(self) -> "Settings":
        if self.bot_mode == "webhook":
            if not self.webhook_url or not self.webhook_url.startswith("https://"):
                raise ValueError("BOT_MODE=webhook needs WEBHOOK_URL starting with https://")
            secret = self.webhook_secret.get_secret_value() if self.webhook_secret else ""
            # Telegram allows 1-256 characters: letters, digits, _ and -.
            allowed = all((c.isascii() and c.isalnum()) or c in "_-" for c in secret)
            if not 0 < len(secret) <= 256 or not allowed:
                raise ValueError("BOT_MODE=webhook needs WEBHOOK_SECRET (letters, digits, _ or -)")
        return self

    @field_validator("default_timezone")
    @classmethod
    def _check_timezone(cls, value: str) -> str:
        if not is_valid_timezone(value):
            raise ValueError(f"unknown timezone: {value!r}")
        return value

    @field_validator("telegram_bot_token")
    @classmethod
    def _check_token_not_empty(cls, value: SecretStr) -> SecretStr:
        if not value.get_secret_value().strip():
            raise ValueError("TELEGRAM_BOT_TOKEN is empty")
        return value
