"""The same database code on real Postgres (production). Skipped unless TEST_POSTGRES_URL
is set; CI sets it and runs a Postgres container. It WIPES that database, so never
point it at real data. Example:

    TEST_POSTGRES_URL=postgresql+asyncpg://test:test@localhost:5432/test
"""

import asyncio
import os
from datetime import UTC, date, datetime, timedelta

import pytest
from alembic import command

from reminderbot.clock import FakeClock
from reminderbot.core.models import ReminderKind
from reminderbot.core.reminders import ReminderService
from reminderbot.db.assistant_store import SqlAiQuota
from reminderbot.db.digest_store import SqlDigestStore
from reminderbot.db.migrate import alembic_config, upgrade_to_latest
from reminderbot.db.models import User
from reminderbot.db.reminder_store import SqlReminderStore
from reminderbot.db.repositories import UserRepo
from reminderbot.db.session import create_engine, create_session_factory
from reminderbot.scheduler.loop import Scheduler
from tests.conftest import FakeChannel

POSTGRES_URL = os.environ.get("TEST_POSTGRES_URL")
pytestmark = pytest.mark.skipif(not POSTGRES_URL, reason="set TEST_POSTGRES_URL to run")


def reset_database(url: str) -> None:
    command.downgrade(alembic_config(url), "base")  # drop every table we own
    upgrade_to_latest(url)  # and build them again from the migrations


async def test_reminders_alerts_quota_and_digest_on_postgres():
    # Migrations use asyncio.run(), which can't run inside this test's event loop.
    await asyncio.to_thread(reset_database, POSTGRES_URL)
    engine = create_engine(POSTGRES_URL)
    session_factory = create_session_factory(engine)
    clock = FakeClock(datetime(2026, 11, 18, 14, 30, tzinfo=UTC))
    try:
        async with session_factory() as session:
            user = await UserRepo(session).add(
                User(channel="fake", channel_user_id="42", timezone="Africa/Accra")
            )
            await session.commit()

        reminders = ReminderService(SqlReminderStore(session_factory), clock)
        saved = await reminders.create(
            user.id,
            "Assignment",
            clock.now() + timedelta(hours=2),
            ReminderKind.DEADLINE,
            course_code="DCIT 201",
            recurrence_rule="FREQ=WEEKLY;BYDAY=WE",
        )
        [listed] = await reminders.list_for_course(user.id, "DCIT 201")
        assert listed.id == saved.id
        assert listed.due_at_utc == saved.due_at_utc  # timezone-aware UTC comes back

        channel = FakeChannel()
        clock.advance(minutes=91)  # past the 30-minutes-before alert
        assert await Scheduler(session_factory, {"fake": channel}, clock).tick() == 1

        quota = SqlAiQuota(session_factory)
        assert await quota.try_use(user.id, date(2026, 11, 18), limit=1)
        assert not await quota.try_use(user.id, date(2026, 11, 18), limit=1)

        digest = SqlDigestStore(session_factory)
        assert await digest.claim(user.id, date(2026, 11, 18))
        assert not await digest.claim(user.id, date(2026, 11, 18))
    finally:
        await engine.dispose()
