"""The daily digest (M7): /digest, and the scheduler sending it once a day.

"Now" is Wed 18 Nov 2026, 14:30 UTC.
"""

from datetime import UTC, datetime, time

import pytest

from reminderbot.core.digest import parse_digest_time
from reminderbot.db.digest_store import SqlDigestStore
from reminderbot.scheduler.digest import DigestSender
from reminderbot.strings import t
from tests.unit.test_natural_flow import msg, press, reply, task


@pytest.mark.parametrize(
    ("typed", "expected"),
    [
        ("7", time(7, 0)),
        ("7am", time(7, 0)),
        ("6:30", time(6, 30)),
        ("06.45", time(6, 45)),
        ("7 pm", time(19, 0)),
        ("12am", time(0, 0)),
        ("19:00", time(19, 0)),
        ("25:00", None),
        ("13pm", None),
        ("soon", None),
    ],
)
def test_parse_digest_time(typed, expected):
    assert parse_digest_time(typed) == expected


@pytest.fixture
def sender(session_factory, reminders, channel, clock) -> DigestSender:
    return DigestSender(SqlDigestStore(session_factory), reminders, {"fake": channel}, clock)


async def test_digest_is_sent_once_a_day_at_the_chosen_time(router, channel, parser, sender, clock):
    parser.answers.append(reply(task("Stats quiz", day_word="tomorrow", time="09:00")))
    await router.handle(msg("stats quiz tomorrow 9am"), channel)
    await router.handle(msg("/digest 7:00"), channel)
    # 7:00 has already passed today (it's 14:30), so the first one is tomorrow.
    assert channel.last["text"] == t("digest.saved", time="7:00 AM")
    assert await sender.run() == 0

    clock.set(datetime(2026, 11, 19, 6, 59, tzinfo=UTC))
    assert await sender.run() == 0  # not yet

    clock.set(datetime(2026, 11, 19, 7, 0, tzinfo=UTC))
    assert await sender.run() == 1
    text = channel.last["text"]
    assert text.startswith(t("digest.hello", name="friend"))
    assert "Stats quiz - 9:00 AM" in text  # due today, so only the time is shown

    clock.advance(minutes=30)
    assert await sender.run() == 0  # only once a day
    clock.set(datetime(2026, 11, 20, 7, 0, tzinfo=UTC))
    assert await sender.run() == 1  # and again the next morning


async def test_digest_uses_the_users_own_timezone(router, channel, sender, clock):
    await router.handle(msg("/timezone"), channel)
    await router.handle(press("tz:other"), channel)
    await router.handle(msg("America/New_York"), channel)  # UTC-5 in November
    await router.handle(msg("/digest 7am"), channel)

    clock.set(datetime(2026, 11, 19, 11, 59, tzinfo=UTC))  # 6:59 AM in New York
    assert await sender.run() == 0
    clock.set(datetime(2026, 11, 19, 12, 0, tzinfo=UTC))  # 7:00 AM in New York
    assert await sender.run() == 1
    assert t("digest.nothing") in channel.last["text"]


async def test_digest_buttons_and_off(router, channel, sender, clock):
    await router.handle(msg("/digest"), channel)
    assert channel.last["text"] == t("digest.status_off")
    labels = [(b.label, b.data) for row in channel.last["buttons"] for b in row]
    assert ("6:00 AM", "dg:0600") in labels

    await router.handle(press("dg:0600"), channel)
    assert channel.last["text"] == t("digest.saved", time="6:00 AM")
    await router.handle(press("dg:off"), channel)
    assert channel.last["text"] == t("digest.turned_off")

    clock.set(datetime(2026, 11, 19, 6, 0, tzinfo=UTC))
    assert await sender.run() == 0  # off means off


async def test_bad_digest_time(router, channel):
    await router.handle(msg("/digest whenever"), channel)
    assert channel.last["text"] == t("digest.bad_time", value="whenever")
