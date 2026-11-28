"""Photos (M7): a whiteboard, timetable or assignment sheet -> reminders.

1. The vision model lists the tasks it can read (ai/vision.py).
2. We work out each date exactly as for a typed message (NaturalLanguage.prepare).
3. We show what we found with [Save all] [Cancel]. Nothing is saved before that.
4. On "Save all", the clear tasks are saved and the unclear ones are asked about,
   one question at a time, like any other clarification.
"""

from datetime import timedelta
from zoneinfo import ZoneInfo

from reminderbot.ai.vision import PhotoReader, VisionError, VisionRefused
from reminderbot.channels.base import Button, Channel, IncomingEvent
from reminderbot.channels.natural import NaturalLanguage
from reminderbot.clock import Clock
from reminderbot.core.assistant import AiQuota
from reminderbot.core.clarify import Draft, PhotoConfirmStore
from reminderbot.core.formatting import format_datetime
from reminderbot.core.recurrence import describe
from reminderbot.core.users import UserProfile
from reminderbot.logging_setup import get_logger
from reminderbot.strings import t

log = get_logger(__name__)

# Button data: "ph:<token>:ok" (Save all) or "ph:<token>:x" (Cancel).
PHOTO_PREFIX = "ph:"
SAVE = "ok"
CANCEL = "x"
CONFIRM_TTL = timedelta(hours=1)


class PhotoHandler:
    def __init__(
        self,
        reader: PhotoReader | None,
        natural: NaturalLanguage,
        store: PhotoConfirmStore,
        quota: AiQuota | None,
        clock: Clock,
        daily_limit: int,
    ) -> None:
        self._reader = reader  # None when no ANTHROPIC_API_KEY is set
        self._natural = natural
        self._store = store
        self._quota = quota
        self._clock = clock
        self._daily_limit = daily_limit

    async def on_photo(self, event: IncomingEvent, user: UserProfile, channel: Channel) -> None:
        lang = user.language
        if self._reader is None:
            await channel.send_message(event.chat_id, t("photo.not_available", lang))
            return
        if not event.image:  # empty: the adapter found it too big to download
            await channel.send_message(event.chat_id, t("photo.too_big", lang))
            return

        now_local = self._clock.now().astimezone(ZoneInfo(user.timezone))
        today = now_local.date()
        # A photo uses the bigger model, so it counts towards the daily AI limit.
        if self._quota and not await self._quota.try_use(user.id, today, self._daily_limit):
            await channel.send_message(event.chat_id, t("ai.limit", lang, limit=self._daily_limit))
            return

        await channel.send_message(event.chat_id, t("photo.reading", lang))
        try:
            items = await self._reader.read(
                event.image, event.image_type or "image/jpeg", event.text, now_local, user.timezone
            )
        except VisionError as error:
            if self._quota:
                await self._quota.give_back(user.id, today)  # no answer, so it doesn't count
            log.warning("vision_failed", reason=str(error) or type(error).__name__)
            key = "photo.refused" if isinstance(error, VisionRefused) else "photo.failed"
            await channel.send_message(event.chat_id, t(key, lang))
            return

        log.info("photo_read", items=len(items))
        drafts, waiting, problems = await self._natural.prepare(items, user, None, None)
        if not drafts and not waiting:
            await channel.send_message(event.chat_id, t("photo.nothing", lang))
            for problem in problems:
                await channel.send_message(event.chat_id, problem)
            return

        expires = self._clock.now() + CONFIRM_TTL
        confirmation = await self._store.replace(user.id, drafts, waiting, expires)
        lines = [t("photo.found", lang, count=len(drafts) + len(waiting))]
        number = 0
        for number, draft in enumerate(drafts, start=1):
            lines.append(f"{number}. {self._draft_line(draft, user)}")
        for offset, pending in enumerate(waiting, start=number + 1):
            title = (
                f"[{pending.course_code}] {pending.title}" if pending.course_code else pending.title
            )
            lines.append(f"{offset}. " + t("photo.item_unclear", lang, title=title))
        lines += problems
        lines += ["", t("photo.confirm", lang)]

        prefix = f"{PHOTO_PREFIX}{confirmation.token}:"
        buttons = [
            [
                Button(t("button.save_all", lang), prefix + SAVE),
                Button(t("button.cancel", lang), prefix + CANCEL),
            ]
        ]
        await channel.send_buttons(event.chat_id, "\n".join(lines), buttons)

    def _draft_line(self, draft: Draft, user: UserProfile) -> str:
        title = f"[{draft.course_code}] {draft.title}" if draft.course_code else draft.title
        line = f"{title} - {format_datetime(draft.due_at_utc, user.timezone)}"
        if draft.recurrence_rule:
            line += f" (🔁 {describe(draft.recurrence_rule, user.language)})"
        return line

    async def on_button(
        self, event: IncomingEvent, user: UserProfile, channel: Channel, data: str
    ) -> None:
        """`data` is what follows "ph:", e.g. "aB3dE5fG:ok"."""
        token, _, choice = data.partition(":")
        confirmation = await self._store.get(user.id, self._clock.now())
        if confirmation is None or confirmation.token != token or choice not in (SAVE, CANCEL):
            # An old button: already answered, replaced by a newer photo, or expired.
            await channel.send_message(event.chat_id, t("photo.expired", user.language))
            return
        await self._store.clear(user.id)  # answered: pressing again does nothing
        if choice == CANCEL:
            await channel.send_message(event.chat_id, t("photo.cancelled", user.language))
            return
        for draft in confirmation.drafts:
            await self._natural.save_draft(event, user, channel, draft)
        await self._natural.enqueue(event, user, channel, confirmation.waiting)
