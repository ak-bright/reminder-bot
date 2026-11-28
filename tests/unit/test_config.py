import pytest
from pydantic import ValidationError

from reminderbot.config import Settings


@pytest.fixture(autouse=True)
def clean_env(monkeypatch):
    # Make sure a developer's real environment doesn't leak into these tests.
    for var in ("TELEGRAM_BOT_TOKEN", "DEFAULT_TIMEZONE", "MODEL_PARSER", "MODEL_ASSISTANT"):
        monkeypatch.delenv(var, raising=False)


def test_missing_token_is_an_error():
    with pytest.raises(ValidationError) as exc:
        Settings(_env_file=None)
    assert "telegram_bot_token" in str(exc.value)


def test_empty_token_is_an_error(monkeypatch):
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "   ")
    with pytest.raises(ValidationError):
        Settings(_env_file=None)


def test_defaults(monkeypatch):
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "123:abc")
    settings = Settings(_env_file=None)
    assert settings.default_timezone == "Africa/Accra"
    assert settings.model_parser == "claude-haiku-5-5"
    assert settings.model_assistant == "claude-sonnet-5-5"
    assert settings.ai_daily_limit == 30
    assert settings.scheduler_interval_seconds == 30


def test_token_is_hidden_when_printed(monkeypatch):
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "123:super-secret")
    settings = Settings(_env_file=None)
    assert "super-secret" not in repr(settings)
    assert settings.telegram_bot_token.get_secret_value() == "123:super-secret"


def test_models_come_from_env(monkeypatch):
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "123:abc")
    monkeypatch.setenv("MODEL_PARSER", "some-other-model")
    assert Settings(_env_file=None).model_parser == "some-other-model"


def test_invalid_default_timezone(monkeypatch):
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "123:abc")
    monkeypatch.setenv("DEFAULT_TIMEZONE", "Mars/Olympus")
    with pytest.raises(ValidationError):
        Settings(_env_file=None)


# --- M8: deployment settings ------------------------------------------------------------


@pytest.fixture
def token(monkeypatch):
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "123:abc")
    for var in ("BOT_MODE", "WEBHOOK_URL", "WEBHOOK_SECRET", "DATABASE_URL"):
        monkeypatch.delenv(var, raising=False)


def test_polling_is_the_default(token):
    settings = Settings(_env_file=None)
    assert settings.bot_mode == "polling"
    assert settings.port == 8080


@pytest.mark.parametrize(
    ("url", "secret"),
    [
        (None, "abc"),  # no address
        ("http://bot.example.com", "abc"),  # Telegram only calls https
        ("https://bot.example.com", None),  # no secret
        ("https://bot.example.com", "has spaces"),  # characters Telegram refuses
    ],
)
def test_webhook_mode_needs_https_url_and_secret(token, monkeypatch, url, secret):
    monkeypatch.setenv("BOT_MODE", "webhook")
    if url:
        monkeypatch.setenv("WEBHOOK_URL", url)
    if secret:
        monkeypatch.setenv("WEBHOOK_SECRET", secret)
    with pytest.raises(ValidationError):
        Settings(_env_file=None)


def test_valid_webhook_settings(token, monkeypatch):
    monkeypatch.setenv("BOT_MODE", "webhook")
    monkeypatch.setenv("WEBHOOK_URL", "https://bot.example.com")
    monkeypatch.setenv("WEBHOOK_SECRET", "a_long-Secret123")
    assert Settings(_env_file=None).bot_mode == "webhook"


@pytest.mark.parametrize(
    "given",
    ["postgres://u:p@db:5432/bot", "postgresql://u:p@db:5432/bot"],
)
def test_postgres_url_gets_the_async_driver(token, monkeypatch, given):
    # Hosting services hand out URLs like these; SQLAlchemy needs "+asyncpg".
    monkeypatch.setenv("DATABASE_URL", given)
    assert Settings(_env_file=None).database_url == "postgresql+asyncpg://u:p@db:5432/bot"
