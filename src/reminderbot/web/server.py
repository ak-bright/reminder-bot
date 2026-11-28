"""The web app (Starlette), served by uvicorn in both bot modes.

    GET  /health    200 if the database answers and the scheduler is running, else 503.
                    Docker and hosting services poll this to restart a broken bot.
    POST /telegram  webhook mode only: Telegram delivers each update here.

This module knows nothing about Telegram's types: main.py passes in a function
that turns the JSON into an update and queues it for python-telegram-bot.
"""

import secrets
from collections.abc import Awaitable, Callable
from typing import Any

from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import JSONResponse, Response
from starlette.routing import Route

from reminderbot.logging_setup import get_logger

log = get_logger(__name__)

WEBHOOK_PATH = "/telegram"
# Telegram puts our secret in this header, so we know the request really is from Telegram.
SECRET_HEADER = "X-Telegram-Bot-Api-Secret-Token"
MAX_UPDATE_BYTES = 1_000_000  # real updates are a few KB; refuse anything huge

HealthCheck = Callable[[], Awaitable[bool]]
UpdateSink = Callable[[dict[str, Any]], Awaitable[None]]


def build_web_app(
    health_check: HealthCheck,
    on_update: UpdateSink | None = None,
    webhook_secret: str | None = None,
) -> Starlette:
    async def health(_request: Request) -> Response:
        try:
            healthy = await health_check()
        except Exception:  # noqa: BLE001 - any failure simply means "not healthy"
            log.warning("health_check_failed", exc_info=True)
            healthy = False
        if healthy:
            return JSONResponse({"status": "ok"})
        return JSONResponse({"status": "unavailable"}, status_code=503)

    async def telegram_update(request: Request) -> Response:
        sent_secret = request.headers.get(SECRET_HEADER, "")
        # compare_digest takes the same time whether the guess is close or not.
        if not webhook_secret or not secrets.compare_digest(sent_secret, webhook_secret):
            log.warning("webhook_bad_secret")
            return Response(status_code=403)
        body = await request.body()
        if len(body) > MAX_UPDATE_BYTES:
            return Response(status_code=413)
        try:
            data = await request.json()
        except ValueError:
            return Response(status_code=400)
        if not isinstance(data, dict):
            return Response(status_code=400)
        assert on_update is not None  # the route only exists when on_update is given
        await on_update(data)
        return Response(status_code=200)  # Telegram retries anything that isn't 2xx

    routes = [Route("/health", health, methods=["GET"])]
    if on_update is not None:
        routes.append(Route(WEBHOOK_PATH, telegram_update, methods=["POST"]))
    return Starlette(routes=routes)
