"""Forwarded class-group messages and /export (M7). "Now" is Wed 18 Nov 2026, 14:30 UTC."""

from datetime import UTC, datetime

from reminderbot.ai.schemas import ParsedMessage
from reminderbot.channels.base import IncomingEvent
from reminderbot.core.ics import build_calendar
from reminderbot.core.models import ReminderKind
from reminderbot.core.reminders import ReminderInfo
from reminderbot.strings import t
from tests.unit.test_natural_flow import msg, reply, saved_reminders, task

NOW = datetime(2026, 11, 18, 14, 30, tzinfo=UTC)


def forwarded(text: str) -> IncomingEvent:
    return IncomingEvent(
        channel="fake", channel_user_id="42", chat_id="42", text=text, forwarded=True
    )


# --- forwarded messages ---------------------------------------------------------------


async def test_forwarded_announcement_becomes_reminders(router, channel, parser, session_factory):
    parser.answers.append(
        reply(
            task("Stats assignment", weekday="friday", time="17:00"),
            task("Physics quiz", weekday="monday", time="09:00"),
        )
    )
    await router.handle(
        forwarded("Class rep: stats assignment Fri 5pm, physics quiz Mon 9am"), channel
    )
    assert parser.forwarded == [True]  # the parser is told it was forwarded
    assert [r.title for r in await saved_reminders(session_factory)] == [
        "Stats assignment",
        "Physics quiz",
    ]


async def test_forwarded_message_without_tasks(router, channel, parser, session_factory):
    parser.answers.append(ParsedMessage(intent="question", items=[]))
    await router.handle(forwarded("Who has the slides for today?"), channel)
    # Not sent to the study helper: the question was for the group, not for us.
    assert channel.last["text"] == t("forward.nothing")
    assert await saved_reminders(session_factory) == []


async def test_forwarded_command_is_not_run(router, channel, parser):
    parser.answers.append(ParsedMessage(intent="other", items=[]))
    await router.handle(forwarded("/delete"), channel)
    assert channel.last["text"] == t("forward.nothing")


# --- the .ics file ---------------------------------------------------------------------


def test_calendar_file_format():
    reminders = [
        ReminderInfo(
            1,
            "Essay, part 1; draft",
            datetime(2026, 11, 20, 17, 0, tzinfo=UTC),
            ReminderKind.DEADLINE,
            course_code="DCIT 201",
        ),
        ReminderInfo(
            2,
            "Lecture",
            datetime(2026, 11, 23, 13, 0, tzinfo=UTC),
            ReminderKind.AT_TIME,
            recurrence_rule="FREQ=WEEKLY;BYDAY=MO",
        ),
        ReminderInfo(3, "x" * 120, datetime(2026, 11, 25, 9, 0, tzinfo=UTC), ReminderKind.DEADLINE),
    ]
    data = build_calendar(reminders, "America/New_York", NOW)
    text = data.decode("utf-8")
    lines = text.split("\r\n")

    assert text.endswith("\r\n") and "\n" not in text.replace("\r\n", "")  # CRLF only
    assert lines[0] == "BEGIN:VCALENDAR" and lines[-2] == "END:VCALENDAR"
    assert text.count("BEGIN:VEVENT") == 3
    assert "UID:reminder-1@reminderbot" in lines
    assert "DTSTART:20261120T170000Z" in lines  # one-off: in UTC
    assert r"SUMMARY:[DCIT 201] Essay\, part 1\; draft" in lines  # escaped
    # Repeating: local time + timezone, so it stays at 8:00 AM across DST.
    assert "DTSTART;TZID=America/New_York:20261123T080000" in lines
    assert "RRULE:FREQ=WEEKLY;BYDAY=MO" in lines
    assert all(len(line.encode()) <= 75 for line in lines)  # long lines are folded
    assert any(line.startswith(" ") for line in lines)


async def test_export_sends_a_calendar_file(router, channel, parser):
    await router.handle(msg("/export"), channel)
    assert channel.last["text"] == t("export.empty")

    parser.answers.append(reply(task("Stats quiz", weekday="friday", time="09:00")))
    await router.handle(msg("stats quiz friday 9am"), channel)
    await router.handle(msg("/export"), channel)
    filename, data = channel.last["file"]
    assert filename == "reminderbot.ics"
    assert b"SUMMARY:Stats quiz" in data
    assert channel.last["text"] == t("export.caption", count=1)
