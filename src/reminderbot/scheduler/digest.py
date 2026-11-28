"""Send each user's daily digest once their chosen local time has come (M7).

Runs on every scheduler tick. Today's digest is "claimed" with a conditional
UPDATE before sending, so it goes out at most once a day, even after a restart
or with two copies of the bot running. If sending fails we don't retry: the
digest is only a summary, and every reminder still has its own alerts (with retries).
"""

from zoneinfo import ZoneInfo

from reminderbot.channels.base import Channel
from reminderbot.clock import Clock
from reminderbot.core.digest import DigestStore, digest_text, is_digest_due
from reminderbot.core.reminders import ReminderService
from reminderbot.logging_setup import get_logger

log = get_logger(__name__)


class DigestSender:
    def __init__(
        self,
        store: DigestStore,
        reminders: ReminderService,
        channels: dict[str, Channel],
        clock: Clock,
    ) -> None:
        self._store = store
        self._reminders = reminders
        self._channels = channels
        self._clock = clock

    async def run(self) -> int:
        """Returns how many digests were sent."""
        now = self._clock.now()
        sent = 0
        for user in await self._store.users_with_digest():
            if not is_digest_due(user, now):
                continue
            channel = self._channels.get(user.channel)
            if channel is None:
                continue
            local_today = now.astimezone(ZoneInfo(user.timezone)).date()
            if not await self._store.claim(user.id, local_today):
                continue  # already sent today (e.g. by another copy of the bot)
            items = await self._reminders.list_next_days(user.id, days=7)
            text = digest_text(items, user.name, user.timezone, user.language, now)
            try:
                await channel.send_message(user.channel_user_id, text)
            except Exception as exc:  # noqa: BLE001 - one user's failure must not stop the rest
                log.warning("digest_send_failed", user_id=user.id, error=type(exc).__name__)
                continue
            sent += 1
            log.info("digest_sent", user_id=user.id, items=len(items))
        return sent
