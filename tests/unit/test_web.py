"""The web server (M8): /health and the Telegram webhook endpoint."""

import httpx
import pytest

from reminderbot.web.server import SECRET_HEADER, WEBHOOK_PATH, build_web_app

SECRET = "s3cret_value-1"


def client_for(app) -> httpx.AsyncClient:
    # Talks to the app directly in memory: no real network, no real server.
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test")


async def healthy() -> bool:
    return True


async def test_health_ok():
    async with client_for(build_web_app(healthy)) as client:
        response = await client.get("/health")
    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


@pytest.mark.parametrize("problem", ["unhealthy", "crash"])
async def test_health_unavailable(problem):
    async def check() -> bool:
        if problem == "crash":
            raise ConnectionError("database is down")
        return False

    async with client_for(build_web_app(check)) as client:
        response = await client.get("/health")
    assert response.status_code == 503


async def test_no_webhook_route_in_polling_mode():
    async with client_for(build_web_app(healthy)) as client:
        response = await client.post(WEBHOOK_PATH, json={"update_id": 1})
    assert response.status_code == 404


@pytest.fixture
def received() -> list[dict]:
    return []


@pytest.fixture
def webhook_app(received):
    async def sink(data: dict) -> None:
        received.append(data)

    return build_web_app(healthy, sink, SECRET)


async def test_webhook_accepts_updates_with_the_right_secret(webhook_app, received):
    async with client_for(webhook_app) as client:
        response = await client.post(
            WEBHOOK_PATH, json={"update_id": 7}, headers={SECRET_HEADER: SECRET}
        )
    assert response.status_code == 200
    assert received == [{"update_id": 7}]


@pytest.mark.parametrize("headers", [{}, {SECRET_HEADER: "wrong"}])
async def test_webhook_rejects_a_wrong_or_missing_secret(webhook_app, received, headers):
    async with client_for(webhook_app) as client:
        response = await client.post(WEBHOOK_PATH, json={"update_id": 7}, headers=headers)
    assert response.status_code == 403
    assert received == []


@pytest.mark.parametrize("body", [b"not json", b"[1, 2]"])
async def test_webhook_rejects_bad_bodies(webhook_app, received, body):
    async with client_for(webhook_app) as client:
        response = await client.post(WEBHOOK_PATH, content=body, headers={SECRET_HEADER: SECRET})
    assert response.status_code == 400
    assert received == []
