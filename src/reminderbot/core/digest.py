"""The daily morning digest (M7): one message a day with what's overdue, due today
and due in the coming week, sent at the time each user picks with /digest.
"""

import re
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from typing import Protocol
from zoneinfo import ZoneInfo

from reminderbot.core.formatting import format_datetime, format_time
from reminderbot.core.reminders import ReminderInfo
from reminderbot.strings import t

DIGEST_DAYS = 7  # the digest looks this far ahead
MAX_PER_SECTION = 10

# What the user types after /digest: "7", "7am", "7:30", "07:30", "6.45pm", "19:00".
_TYPED_TIME = re.compile(r"(\d{1,2})(?:[:.](\d{2}))?\s*(am|pm)?", re.IGNORECASE)


def parse_digest_time(text: str) -> time | None:
    """The time of day the user typed, or None if it isn't one."""
    match = _TYPED_TIME.fullmatch(text.strip())
    if match is None:
        return None
    hour, minute = int(match[1]), int(match[2] or 0)
    suffix = (match[3] or "").lower()
    if suffix:
        if not 1 <= hour <= 12:
            return None
        hour = hour % 12 + (12 if suffix == "pm" else 0)  # 12am = 0:00, 12pm = 12:00
    if hour > 23 or minute > 59:
        return None
    return time(hour, minute)


@dataclass(frozen=True)
class DigestUser:
    """A user who wants a digest, with what the scheduler needs to send it."""

    id: int
    channel: str
    channel_user_id: str
    name: str | None
    timezone: str
    language: str
    digest_time: time
    last_digest_date: date | None


class DigestStore(Protocol):
    async def get_time(self, user_id: int) -> time | None: ...

    async def set_time(self, user_id: int, at: time | None, skip_today: date | None) -> None:
        """Save the digest time (None = off). `skip_today` marks today's digest as
        already sent, when the chosen time has passed today."""
        ...

    async def users_with_digest(self) -> list[DigestUser]: ...

    async def claim(self, user_id: int, local_today: date) -> bool:
        """Record that today's digest is being sent. False if it already was."""
        ...


def is_digest_due(user: DigestUser, now_utc: datetime) -> bool:
    """True once the user's chosen local time has come today and today's digest hasn't gone."""
    local = now_utc.astimezone(ZoneInfo(user.timezone))
    return local.time() >= user.digest_time and user.last_digest_date != local.date()


def digest_text(
    reminders: list[ReminderInfo], name: str | None, timezone: str, lang: str, now_utc: datetime
) -> str:
    """The message itself. `reminders` are the active ones due within DIGEST_DAYS."""
    zone = ZoneInfo(timezone)
    today = now_utc.astimezone(zone).date()
    overdue = [r for r in reminders if r.due_at_utc <= now_utc]
    due_today = [
        r
        for r in reminders
        if r.due_at_utc > now_utc and r.due_at_utc.astimezone(zone).date() == today
    ]
    later = [r for r in reminders if r.due_at_utc.astimezone(zone).date() > today]

    lines = [t("digest.hello", lang, name=name or t("start.friend", lang))]
    if not reminders:
        lines.append(t("digest.nothing", lang))
        return "\n".join(lines)

    def section(key: str, items: list[ReminderInfo], show_day: bool) -> None:
        if not items:
            return
        lines.append("")
        lines.append(t(key, lang))
        for item in items[:MAX_PER_SECTION]:
            when = (
                format_datetime(item.due_at_utc, timezone)
                if show_day
                else format_time(item.due_at_utc, timezone)
            )
            title = f"[{item.course_code}] {item.title}" if item.course_code else item.title
            lines.append(t("digest.item", lang, title=title, when=when))
        if len(items) > MAX_PER_SECTION:
            lines.append(t("list.more", lang, count=len(items) - MAX_PER_SECTION))

    section("digest.overdue", overdue, show_day=True)
    section("digest.today", due_today, show_day=False)
    section("digest.week", later, show_day=True)
    if not due_today:
        lines.extend(["", t("digest.free_today", lang)])
    return "\n".join(lines)


def digest_window_end(now_utc: datetime) -> datetime:
    return now_utc + timedelta(days=DIGEST_DAYS)
