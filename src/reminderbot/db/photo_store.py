"""SqlPhotoConfirmStore: tasks read from a photo, kept in `pending_actions` until the
user presses "Save all" or "Cancel" (so it survives a restart)."""

import secrets
from datetime import datetime
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from reminderbot.core.clarify import Draft, PendingReminder, PhotoConfirmation
from reminderbot.core.models import PendingKind, ReminderKind
from reminderbot.db.clarification_store import pending_from_json, pending_to_json
from reminderbot.db.repositories import PendingActionRepo

KIND = PendingKind.CONFIRM_PHOTO


class SqlPhotoConfirmStore:
    def __init__(self, session_factory: async_sessionmaker[AsyncSession]) -> None:
        self._session_factory = session_factory

    async def replace(
        self,
        user_id: int,
        drafts: list[Draft],
        waiting: list[PendingReminder],
        expires_at: datetime,
    ) -> PhotoConfirmation:
        token = secrets.token_urlsafe(6)
        payload = {
            "token": token,
            "drafts": [_draft_to_json(d) for d in drafts],
            "waiting": [pending_to_json(p) for p in waiting],
        }
        async with self._session_factory() as session:
            repo = PendingActionRepo(session)
            await repo.delete_kind(user_id, KIND)
            await repo.add(user_id, KIND, payload, expires_at)
            await session.commit()
        return PhotoConfirmation(token, list(drafts), list(waiting))

    async def get(self, user_id: int, now: datetime) -> PhotoConfirmation | None:
        async with self._session_factory() as session:
            row = await PendingActionRepo(session).find(user_id, KIND, now)
            if row is None:
                return None
            return PhotoConfirmation(
                token=row.payload["token"],
                drafts=[_draft_from_json(d) for d in row.payload.get("drafts", [])],
                waiting=[pending_from_json(p) for p in row.payload.get("waiting", [])],
            )

    async def clear(self, user_id: int) -> None:
        async with self._session_factory() as session:
            await PendingActionRepo(session).delete_kind(user_id, KIND)
            await session.commit()


def _draft_to_json(draft: Draft) -> dict[str, Any]:
    return {
        "title": draft.title,
        "kind": str(draft.kind),
        "due": draft.due_at_utc.isoformat(),  # always UTC
        "defaulted": draft.time_defaulted,
        "course_code": draft.course_code,
        "rule": draft.recurrence_rule,
    }


def _draft_from_json(data: dict[str, Any]) -> Draft:
    return Draft(
        title=data["title"],
        kind=ReminderKind(data["kind"]),
        due_at_utc=datetime.fromisoformat(data["due"]),
        time_defaulted=data["defaulted"],
        course_code=data.get("course_code"),
        recurrence_rule=data.get("rule"),
    )
