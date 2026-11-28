"""Repeating reminders ("every Monday 8am", "lecture every Tue and Thu 10am") (M7).

We store a small subset of the RFC 5545 RRULE format, so /export can copy it
straight into the .ics file:

    FREQ=DAILY
    FREQ=WEEKLY;BYDAY=MO,WE

The time of day is not in the rule: it is the local time of the reminder's
`due_at_utc`. When one occurrence passes, the reminder moves on to the next one
(see scheduler/recurring.py). We wrote this ourselves instead of using dateutil,
because dateutil is only meant to back up the AI parser (CLAUDE.md).
"""

from datetime import UTC, date, datetime, time, timedelta
from typing import Literal
from zoneinfo import ZoneInfo

from reminderbot.core.formatting import join_list
from reminderbot.strings import DEFAULT_LANGUAGE, t

Frequency = Literal["daily", "weekly"]

# Our weekday names (core/when.py) -> RRULE's two-letter codes. Monday first,
# like Python's date.weekday().
DAY_CODES = ["MO", "TU", "WE", "TH", "FR", "SA", "SU"]
WEEKDAY_NAMES = ["monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"]


class RecurrenceError(ValueError):
    """A rule we don't understand (should never happen with rules we wrote)."""


def make_rule(frequency: Frequency, weekdays: list[str]) -> str:
    """('weekly', ['monday', 'wednesday']) -> 'FREQ=WEEKLY;BYDAY=MO,WE'."""
    if frequency == "daily":
        return "FREQ=DAILY"
    if not weekdays:
        raise RecurrenceError("a weekly rule needs at least one day")
    numbers = sorted({WEEKDAY_NAMES.index(day) for day in weekdays})
    return "FREQ=WEEKLY;BYDAY=" + ",".join(DAY_CODES[n] for n in numbers)


def _days_of(rule: str) -> set[int] | None:
    """The weekday numbers a rule allows; None means every day."""
    parts = dict(part.split("=", 1) for part in rule.split(";") if "=" in part)
    if parts.get("FREQ") == "DAILY":
        return None
    if parts.get("FREQ") == "WEEKLY" and parts.get("BYDAY"):
        try:
            return {DAY_CODES.index(code) for code in parts["BYDAY"].split(",")}
        except ValueError:
            raise RecurrenceError(rule) from None
    raise RecurrenceError(rule)


def occurrence_after(rule: str, at: time, timezone: str, after_utc: datetime) -> datetime:
    """The first occurrence strictly after `after_utc`, at local time `at`, in UTC.

    We work with the local calendar, so a weekly 8:00 AM class stays at 8:00 AM
    local even when daylight saving time starts or ends (e.g. America/New_York).
    """
    days = _days_of(rule)
    zone = ZoneInfo(timezone)
    start = after_utc.astimezone(zone).date()
    for offset in range(8):  # within 8 days we always reach an allowed weekday
        day: date = start + timedelta(days=offset)
        if days is not None and day.weekday() not in days:
            continue
        moment = datetime.combine(day, at, tzinfo=zone).astimezone(UTC)
        if moment > after_utc:
            return moment
    raise RecurrenceError(rule)  # unreachable for valid rules


def next_occurrence(
    rule: str, current_due_utc: datetime, timezone: str, after_utc: datetime
) -> datetime:
    """The next occurrence after `after_utc`, at the same local time as `current_due_utc`."""
    at = current_due_utc.astimezone(ZoneInfo(timezone)).time()
    return occurrence_after(rule, at, timezone, after_utc)


def describe(rule: str, lang: str = DEFAULT_LANGUAGE) -> str:
    """'every day', 'every Monday', 'every Monday and Wednesday'."""
    days = _days_of(rule)
    if days is None:
        return t("repeat.daily", lang)
    names = [t(f"weekday.{WEEKDAY_NAMES[n]}", lang) for n in sorted(days)]
    return t("repeat.weekly", lang, days=join_list(names, lang))
