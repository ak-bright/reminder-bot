"""Build the python-telegram-bot Application and run it (polling or webhook mode).

We run the Application ourselves instead of using run_polling()/run_webhook(),
so that our own web server (web/server.py, for /health and the webhook) runs in
the same event loop. This is python-telegram-bot's "custom webhook" pattern:
the web server hands each update to `app.update_queue`.
"""

from collections.abc import Awaitable, Callable
from typing import Any

from telegram import Bot, BotCommand, Update
from telegram.ext import Application, CallbackQueryHandler, MessageHandler, filters

from reminderbot.channels.router import Router
from reminderbot.channels.telegram.handlers import make_handlers
from reminderbot.logging_setup import get_logger
from reminderbot.strings import t
from reminderbot.web.server import WEBHOOK_PATH

log = get_logger(__name__)

ALLOWED_UPDATES = [Update.MESSAGE, Update.CALLBACK_QUERY]

# Shown in Telegram's "/" menu, in this order.
MENU_COMMANDS = [
    "list",
    "today",
    "week",
    "done",
    "edit",
    "delete",
    "courses",
    "digest",
    "export",
    "remind",
    "timezone",
    "help",
]

AppHook = Callable[[Application], Awaitable[None]]


def build_application(token: str, router: Router, webhook: bool = False) -> Application:
    builder = Application.builder().token(token)
    if webhook:
        builder = builder.updater(None)  # no polling: updates arrive through our web server
    app = builder.build()
    on_update, on_unsupported, on_error = make_handlers(router)

    # Private chats only (decision from planning). All text, commands included,
    # goes to the router, which understands commands itself; that keeps the logic
    # identical for future channels such as WhatsApp.
    # Photos and image files (M7) go the same way; forwarded messages are text too.
    accepted = filters.TEXT | filters.PHOTO | filters.Document.IMAGE
    app.add_handler(MessageHandler(filters.ChatType.PRIVATE & accepted, on_update))
    # Anything else in a private chat (voice notes, stickers, videos...) gets a
    # friendly "I can't read that" instead of silence.
    app.add_handler(MessageHandler(filters.ChatType.PRIVATE & ~accepted, on_unsupported))
    app.add_handler(CallbackQueryHandler(on_update))
    app.add_error_handler(on_error)
    return app


async def register_commands(bot: Bot) -> None:
    """Fill Telegram's "/" menu so users can pick a command instead of typing it."""
    await bot.set_my_commands([BotCommand(name, t(f"menu.{name}")) for name in MENU_COMMANDS])


def update_sink(app: Application) -> Callable[[dict[str, Any]], Awaitable[None]]:
    """For webhook mode: turn the JSON Telegram posted into an Update and queue it."""

    async def put(data: dict[str, Any]) -> None:
        await app.update_queue.put(Update.de_json(data, app.bot))

    return put


async def run(
    app: Application,
    serve: Callable[[], Awaitable[None]],
    on_started: AppHook,
    on_stopping: AppHook,
    webhook_url: str | None = None,
    webhook_secret: str | None = None,
) -> None:
    """Start the bot, run `serve()` (the web server) until it stops, then shut down.

    With `webhook_url` we tell Telegram to send updates there; otherwise we poll.
    """
    async with app:  # connects to Telegram (initialize) and disconnects at the end
        await register_commands(app.bot)
        await on_started(app)
        await app.start()  # starts processing updates from app.update_queue
        try:
            if webhook_url:
                await app.bot.set_webhook(
                    url=webhook_url.rstrip("/") + WEBHOOK_PATH,
                    secret_token=webhook_secret,
                    allowed_updates=ALLOWED_UPDATES,
                )
                log.info("webhook_set")  # never log the URL with its secret path parts
            else:
                # start_polling also removes any webhook left over from webhook mode.
                await app.updater.start_polling(allowed_updates=ALLOWED_UPDATES)
            await serve()  # returns on Ctrl+C or SIGTERM (e.g. `docker stop`)
        finally:
            if app.updater is not None and app.updater.running:
                await app.updater.stop()
            await app.stop()
            await on_stopping(app)
