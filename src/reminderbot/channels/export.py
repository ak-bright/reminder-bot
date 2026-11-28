"""/export (M7): send the user's active reminders as an .ics calendar file."""

from reminderbot.channels.base import Channel, IncomingEvent
from reminderbot.clock import Clock
from reminderbot.core.ics import build_calendar
from reminderbot.core.reminders import ReminderService
from reminderbot.core.users import UserProfile
from reminderbot.logging_setup import get_logger
from reminderbot.strings import t

log = get_logger(__name__)

FILENAME = "reminderbot.ics"


class ExportCommand:
    def __init__(self, reminders: ReminderService, clock: Clock) -> None:
        self._reminders = reminders
        self._clock = clock

    async def on_command(self, event: IncomingEvent, user: UserProfile, channel: Channel) -> None:
        items = await self._reminders.list_active(user.id)
        if not items:
            await channel.send_message(event.chat_id, t("export.empty", user.language))
            return
        data = build_calendar(items, user.timezone, self._clock.now())
        log.info("calendar_exported", count=len(items), size=len(data))
        caption = t("export.caption", user.language, count=len(items))
        await channel.send_document(event.chat_id, FILENAME, data, caption)
