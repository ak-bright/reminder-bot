"""Entry point: this is the only place where all the pieces are wired together."""

import asyncio
import contextlib
import sys

import anthropic
import uvicorn
from pydantic import ValidationError
from sqlalchemy import text
from telegram.ext import Application

from reminderbot.ai.assistant import ClaudeAssistant
from reminderbot.ai.parser import ClaudeParser
from reminderbot.ai.vision import ClaudeVision
from reminderbot.channels.ask import QuestionHandler
from reminderbot.channels.natural import NaturalLanguage
from reminderbot.channels.photos import PhotoHandler
from reminderbot.channels.router import Router, StudentFeatures
from reminderbot.channels.telegram.adapter import TelegramChannel
from reminderbot.channels.telegram.app import build_application, run, update_sink
from reminderbot.clock import SystemClock
from reminderbot.config import Settings
from reminderbot.core.reminders import ReminderService
from reminderbot.core.users import UserService
from reminderbot.db.assistant_store import SqlAiQuota, SqlConversationStore
from reminderbot.db.clarification_store import SqlClarificationStore
from reminderbot.db.course_store import SqlCourseStore
from reminderbot.db.digest_store import SqlDigestStore
from reminderbot.db.migrate import upgrade_to_latest
from reminderbot.db.photo_store import SqlPhotoConfirmStore
from reminderbot.db.reminder_store import SqlReminderStore
from reminderbot.db.session import create_engine, create_session_factory
from reminderbot.db.user_store import SqlUserStore
from reminderbot.logging_setup import get_logger, setup_logging
from reminderbot.scheduler.digest import DigestSender
from reminderbot.scheduler.loop import Scheduler
from reminderbot.scheduler.recurring import RecurringRoller
from reminderbot.web.server import build_web_app


def load_settings() -> Settings:
    try:
        return Settings()
    except ValidationError as exc:
        # Show which env vars are missing or invalid, without printing their values.
        problems = "\n".join(
            f"  - {'.'.join(str(p) for p in err['loc']).upper()}: {err['msg']}"
            for err in exc.errors()
        )
        print(f"Configuration error. Check your .env file:\n{problems}", file=sys.stderr)
        sys.exit(1)


def build_ai(
    settings: Settings,
) -> tuple[ClaudeParser, ClaudeAssistant, ClaudeVision] | tuple[None, None, None]:
    """The AI parser, study helper and photo reader, or Nones without an API key.

    Without AI the bot still works, but only with the strict /remind format.
    """
    key = settings.anthropic_api_key
    if key is None or not key.get_secret_value().strip():
        get_logger(__name__).warning("ai_disabled", reason="ANTHROPIC_API_KEY is not set")
        return None, None, None
    # 60 s timeout: a parse takes a second or two, an answer a few seconds.
    client = anthropic.AsyncAnthropic(api_key=key.get_secret_value(), timeout=60.0)
    parser = ClaudeParser(client, settings.model_parser, settings.ai_max_output_tokens)
    assistant = ClaudeAssistant(client, settings.model_assistant, settings.ai_max_output_tokens)
    # Photos use the assistant model (Sonnet): reading images needs the stronger model.
    vision = ClaudeVision(client, settings.model_assistant, settings.ai_max_output_tokens)
    return parser, assistant, vision


def main() -> None:
    settings = load_settings()
    setup_logging(settings.log_level, settings.log_json)
    log = get_logger(__name__)

    # Create or update the database tables before anything uses them.
    upgrade_to_latest(settings.database_url)
    log.info("database_ready", dialect=settings.database_url.split(":", 1)[0])

    clock = SystemClock()
    engine = create_engine(settings.database_url)
    session_factory = create_session_factory(engine)
    users = UserService(SqlUserStore(session_factory, clock), settings.default_timezone)
    reminders = ReminderService(SqlReminderStore(session_factory), clock)
    parser, assistant, vision = build_ai(settings)
    quota = SqlAiQuota(session_factory)
    questions = None
    if assistant is not None:
        questions = QuestionHandler(
            assistant,
            reminders,
            SqlConversationStore(session_factory),
            quota,
            clock,
            settings.ai_daily_limit,
        )
    natural = NaturalLanguage(
        parser,
        reminders,
        SqlClarificationStore(session_factory),
        clock,
        settings.ai_max_input_chars,
        questions,
    )
    photos = PhotoHandler(
        vision,
        natural,
        SqlPhotoConfirmStore(session_factory),
        quota,
        clock,
        settings.ai_daily_limit,
    )
    digest_store = SqlDigestStore(session_factory)
    student = StudentFeatures(SqlCourseStore(session_factory), digest_store, photos)
    router = Router(users, reminders, natural, clock, student)

    webhook = settings.bot_mode == "webhook"
    app = build_application(settings.telegram_bot_token.get_secret_value(), router, webhook)
    background: list[asyncio.Task] = []

    async def start_scheduler(app: Application) -> None:
        # Runs once the bot is connected, so app.bot is ready to send messages.
        channels = {TelegramChannel.name: TelegramChannel(app.bot)}
        jobs = [
            RecurringRoller(session_factory, clock).run,  # repeating reminders (M7)
            DigestSender(digest_store, reminders, channels, clock).run,  # daily digest (M7)
        ]
        scheduler = Scheduler(
            session_factory, channels, clock, settings.scheduler_interval_seconds, jobs
        )
        background.append(asyncio.create_task(scheduler.run_forever()))

    async def stop_everything(_app: Application) -> None:
        for task in background:
            task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await task
        await engine.dispose()

    async def healthy() -> bool:
        # Healthy = the database answers quickly and the scheduler loop is still alive.
        async with asyncio.timeout(5):
            async with engine.connect() as connection:
                await connection.execute(text("SELECT 1"))
        return bool(background) and not any(task.done() for task in background)

    secret = settings.webhook_secret.get_secret_value() if settings.webhook_secret else None
    web_app = build_web_app(healthy, update_sink(app) if webhook else None, secret)
    # access_log=False: request lines are noise, and we never want URLs in our logs.
    server = uvicorn.Server(
        uvicorn.Config(
            web_app, host=settings.host, port=settings.port, log_level="warning", access_log=False
        )
    )

    log.info(
        "bot_starting",
        mode=settings.bot_mode,
        port=settings.port,
        default_timezone=settings.default_timezone,
    )
    asyncio.run(
        run(
            app,
            server.serve,
            on_started=start_scheduler,
            on_stopping=stop_everything,
            webhook_url=settings.webhook_url if webhook else None,
            webhook_secret=secret,
        )
    )
    log.info("bot_stopped")


if __name__ == "__main__":
    main()
