"""/export (M7): the user's active reminders as an iCalendar (.ics) file.

Google Calendar, Outlook and Apple Calendar can all import it. The format is
RFC 5545: lines end with CRLF, long lines are folded, and some characters in
text must be escaped.
"""

from datetime import UTC, datetime, timedelta
from zoneinfo import ZoneInfo

from reminderbot.core.models import ReminderKind
from reminderbot.core.reminders import ReminderInfo

EVENT_LENGTH = timedelta(minutes=30)  # calendars want an end time; deadlines have none
ALARM_BEFORE = "-PT30M"  # the calendar app's own alert, 30 minutes before


def _escape(text: str) -> str:
    """Escape text values: backslash, semicolon, comma and newlines (RFC 5545 3.3.11)."""
    return (
        text.replace("\\", "\\\\")
        .replace(";", "\\;")
        .replace(",", "\\,")
        .replace("\r\n", "\\n")
        .replace("\n", "\\n")
    )


def _fold(line: str) -> str:
    """Lines may be at most 75 bytes; longer ones continue on lines starting with a space."""
    encoded = line.encode("utf-8")
    if len(encoded) <= 75:
        return line
    parts, current = [], b""
    for char in line:
        piece = char.encode("utf-8")
        # 74 on continuation lines, because of the leading space.
        if len(current) + len(piece) > (75 if not parts else 74):
            parts.append(current.decode("utf-8"))
            current = b""
        current += piece
    parts.append(current.decode("utf-8"))
    return "\r\n ".join(parts)


def _utc_stamp(moment: datetime) -> str:
    return moment.astimezone(UTC).strftime("%Y%m%dT%H%M%SZ")


def _local_stamp(moment: datetime, timezone: str) -> str:
    return moment.astimezone(ZoneInfo(timezone)).strftime("%Y%m%dT%H%M%S")


def build_calendar(reminders: list[ReminderInfo], timezone: str, now_utc: datetime) -> bytes:
    lines = [
        "BEGIN:VCALENDAR",
        "VERSION:2.0",
        "PRODID:-//ReminderBot//Student reminders//EN",
        "CALSCALE:GREGORIAN",
        "METHOD:PUBLISH",
        "X-WR-CALNAME:ReminderBot",
    ]
    for item in reminders:
        title = f"[{item.course_code}] {item.title}" if item.course_code else item.title
        end = item.due_at_utc + EVENT_LENGTH
        lines += [
            "BEGIN:VEVENT",
            f"UID:reminder-{item.id}@reminderbot",  # stable, so re-importing updates events
            f"DTSTAMP:{_utc_stamp(now_utc)}",
        ]
        if item.recurrence_rule:
            # A repeating event must stay at the same LOCAL time (e.g. across DST),
            # so it is written in the user's timezone, not UTC.
            lines += [
                f"DTSTART;TZID={timezone}:{_local_stamp(item.due_at_utc, timezone)}",
                f"DTEND;TZID={timezone}:{_local_stamp(end, timezone)}",
                f"RRULE:{item.recurrence_rule}",
            ]
        else:
            lines += [f"DTSTART:{_utc_stamp(item.due_at_utc)}", f"DTEND:{_utc_stamp(end)}"]
        kind = "Deadline" if item.kind == ReminderKind.DEADLINE else "Reminder"
        lines += [
            f"SUMMARY:{_escape(title)}",
            f"DESCRIPTION:{_escape(kind + ' from ReminderBot')}",
            "BEGIN:VALARM",
            "ACTION:DISPLAY",
            f"DESCRIPTION:{_escape(title)}",
            f"TRIGGER:{ALARM_BEFORE}",
            "END:VALARM",
            "END:VEVENT",
        ]
    lines.append("END:VCALENDAR")
    return ("\r\n".join(_fold(line) for line in lines) + "\r\n").encode("utf-8")
