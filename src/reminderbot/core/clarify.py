"""Reminders waiting for an answer from the user ("Which Friday do you mean?").

When a message has unclear items, they wait in a queue. The bot asks about the
first one; when it's answered (by a button or a typed reply) the next one is asked.
The queue is stored in the database (`pending_actions`), so it survives a restart.
"""

from dataclasses import dataclass, field
from datetime import datetime
from typing import Protocol

from reminderbot.core.models import ReminderKind
from reminderbot.core.when import Resolved


@dataclass
class PendingReminder:
    title: str
    kind: ReminderKind
    question_key: str  # strings.py key of the question to ask
    question_args: dict[str, str] = field(default_factory=dict)
    choices: list[Resolved] = field(default_factory=list)  # one button per choice
    source_text: str | None = None
    edit_reminder_id: int | None = None  # set when this is /edit: move that reminder
    course_code: str | None = None


@dataclass(frozen=True)
class Draft:
    """A reminder that is clear and ready to save (e.g. waiting for "Save all" on a photo)."""

    title: str
    kind: ReminderKind
    due_at_utc: datetime
    time_defaulted: bool = False
    source_text: str | None = None
    course_code: str | None = None
    recurrence_rule: str | None = None


@dataclass
class Clarification:
    # A random code put on the buttons, so an old button can't answer a newer question.
    # (Not the row id: SQLite reuses the id of a deleted row.)
    token: str
    queue: list[PendingReminder]


@dataclass
class PhotoConfirmation:
    """Tasks read from a photo, waiting for the user to press "Save all" (M7)."""

    token: str  # random, like Clarification.token
    drafts: list[Draft]  # clear ones, saved on "Save all"
    waiting: list[PendingReminder]  # unclear ones, asked about after saving


class PhotoConfirmStore(Protocol):
    async def replace(
        self,
        user_id: int,
        drafts: list[Draft],
        waiting: list[PendingReminder],
        expires_at: datetime,
    ) -> PhotoConfirmation:
        """Store this (replacing any older photo still waiting)."""
        ...

    async def get(self, user_id: int, now: datetime) -> PhotoConfirmation | None: ...

    async def clear(self, user_id: int) -> None: ...


class ClarificationStore(Protocol):
    async def get(self, user_id: int, now: datetime) -> Clarification | None:
        """The user's open clarification, if any (and not expired)."""
        ...

    async def replace(
        self, user_id: int, queue: list[PendingReminder], expires_at: datetime
    ) -> Clarification | None:
        """Drop the old clarification and store this queue. An empty queue just clears it."""
        ...
