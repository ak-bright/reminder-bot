"""Repeating reminders (M7): the rule maths, saving one, moving on, and /done.

"Now" is Wed 18 Nov 2026, 14:30 UTC (Accra = UTC).
"""

from datetime import UTC, datetime, time

from reminderbot.ai.schemas import ParsedItem
from reminderbot.core.models import AlertStatus
from reminderbot.core.recurrence import describe, make_rule, next_occurrence, occurrence_after
from reminderbot.db.repositories import AlertRepo
from reminderbot.scheduler.loop import Scheduler
from reminderbot.scheduler.recurring import RecurringRoller
from reminderbot.strings import t
from tests.ai.test_parsing_cases import when
from tests.unit.test_natural_flow import msg, press, reply, saved_reminders

NOW = datetime(2026, 11, 18, 14, 30, tzinfo=UTC)


def repeating(title: str, repeat: str, days: list[str], **when_fields) -> ParsedItem:
    return ParsedItem(
        title=title,
        kind="at_time",
        when=when(**when_fields),
        confidence=0.95,
        repeat=repeat,
        repeat_days=days,
    )


# --- the rule maths ---------------------------------------------------------------


def test_make_rule_and_describe():
    assert make_rule("daily", []) == "FREQ=DAILY"
    rule = make_rule("weekly", ["wednesday", "monday", "monday"])
    assert rule == "FREQ=WEEKLY;BYDAY=MO,WE"  # sorted, no duplicates
    assert describe(rule) == "every Monday and Wednesday"
    assert describe("FREQ=DAILY") == "every day"


def test_next_weekly_occurrence():
    rule = "FREQ=WEEKLY;BYDAY=MO,WE"
    # Wednesday 14:30: today's 8:00 has passed, so the next is Monday 23 Nov.
    assert occurrence_after(rule, time(8, 0), "Africa/Accra", NOW) == datetime(
        2026, 11, 23, 8, 0, tzinfo=UTC
    )
    # ... but today's 18:00 is still ahead.
    assert occurrence_after(rule, time(18, 0), "Africa/Accra", NOW) == datetime(
        2026, 11, 18, 18, 0, tzinfo=UTC
    )


def test_occurrence_keeps_local_time_across_dst():
    # New York leaves daylight saving time on Sun 1 Nov 2026 (UTC-4 -> UTC-5).
    # A Monday 9:00 AM class must stay at 9:00 AM local, so its UTC time shifts.
    before = datetime(2026, 10, 26, 13, 0, tzinfo=UTC)  # Mon 26 Oct, 9:00 AM EDT
    after = next_occurrence("FREQ=WEEKLY;BYDAY=MO", before, "America/New_York", before)
    assert after == datetime(2026, 11, 2, 14, 0, tzinfo=UTC)  # Mon 2 Nov, 9:00 AM EST


# --- saving one from a message ----------------------------------------------------------


async def test_every_monday_message_saves_a_repeating_reminder(
    router, channel, parser, session_factory
):
    parser.answers.append(
        reply(repeating("Lecture", "weekly", ["monday"], weekday="monday", time="08:00"))
    )
    await router.handle(msg("lecture every Monday 8am"), channel)

    [reminder] = await saved_reminders(session_factory)
    assert reminder.recurrence_rule == "FREQ=WEEKLY;BYDAY=MO"
    assert reminder.due_at_utc == datetime(2026, 11, 23, 8, 0, tzinfo=UTC)
    assert t("remind.repeats", repeat="every Monday") in channel.last["text"]


async def test_weekly_without_a_day_asks_instead_of_guessing(
    router, channel, parser, session_factory
):
    parser.answers.append(reply(repeating("Group meeting", "weekly", [], time="16:00")))
    await router.handle(msg("group meeting every week 4pm"), channel)
    assert channel.last["text"] == t("repeat.no_day", title="Group meeting")
    assert await saved_reminders(session_factory) == []


# --- moving on when an occurrence passes -------------------------------------------------


async def _make_monday_lecture(router, channel, parser):
    parser.answers.append(
        reply(repeating("Lecture", "weekly", ["monday"], weekday="monday", time="08:00"))
    )
    await router.handle(msg("lecture every Monday 8am"), channel)


async def test_scheduler_moves_it_to_next_week_after_it_is_sent(
    router, channel, parser, session_factory, clock
):
    await _make_monday_lecture(router, channel, parser)
    roller = RecurringRoller(session_factory, clock)
    scheduler = Scheduler(session_factory, {"fake": channel}, clock, jobs=[roller.run])

    clock.set(datetime(2026, 11, 23, 8, 0, 10, tzinfo=UTC))  # Monday, just after 8:00
    assert await scheduler.tick() == 1  # the alert goes out first...
    assert channel.last["text"] == t("alert.at_time", title="Lecture")

    [reminder] = await saved_reminders(session_factory)  # ...then it moves on a week
    assert reminder.due_at_utc == datetime(2026, 11, 30, 8, 0, tzinfo=UTC)
    async with session_factory() as session:
        alerts = await AlertRepo(session).list_for_reminder(reminder.id)
    assert [(a.send_at_utc, a.status) for a in alerts] == [
        (datetime(2026, 11, 23, 8, 0, tzinfo=UTC), AlertStatus.SENT),
        (datetime(2026, 11, 30, 8, 0, tzinfo=UTC), AlertStatus.PENDING),
    ]

    # Running again (or a second copy of the bot) changes nothing.
    assert await roller.run() == 0
    clock.set(datetime(2026, 11, 30, 8, 0, 10, tzinfo=UTC))
    assert await scheduler.tick() == 1  # next Monday's alert arrives too


async def test_a_restart_after_a_missed_week_catches_up_once(
    router, channel, parser, session_factory, clock
):
    await _make_monday_lecture(router, channel, parser)
    # The bot was off for over a week. A fresh roller (as after a restart) moves the
    # reminder straight to the next FUTURE Monday, not to a Monday already past.
    clock.set(datetime(2026, 12, 2, 12, 0, tzinfo=UTC))  # Wed 2 Dec
    assert await RecurringRoller(session_factory, clock).run() == 1
    [reminder] = await saved_reminders(session_factory)
    assert reminder.due_at_utc == datetime(2026, 12, 7, 8, 0, tzinfo=UTC)


async def test_done_on_a_repeating_reminder_skips_to_the_next_one(
    router, channel, parser, session_factory
):
    await _make_monday_lecture(router, channel, parser)
    [reminder] = await saved_reminders(session_factory)

    await router.handle(press(f"done:{reminder.id}"), channel)
    assert channel.last["text"] == t(
        "done.ok_repeating", title="Lecture", next="Mon 30 Nov, 8:00 AM"
    )
    [still_there] = await saved_reminders(session_factory)  # still active, a week later
    assert still_there.due_at_utc == datetime(2026, 11, 30, 8, 0, tzinfo=UTC)


async def test_list_marks_repeating_reminders(router, channel, parser):
    await _make_monday_lecture(router, channel, parser)
    await router.handle(msg("/list"), channel)
    assert "Lecture - Mon 23 Nov, 8:00 AM 🔁" in channel.last["text"]
