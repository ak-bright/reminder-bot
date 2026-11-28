"""/digest (M7): choose when the daily morning summary arrives, or switch it off.

    /digest          show the current setting, with quick-pick buttons
    /digest 6:30     every day at 6:30 AM (your local time)
    /digest off      no digest
The scheduler sends it (scheduler/digest.py).
"""

from datetime import datetime, time
from zoneinfo import ZoneInfo

from reminderbot.channels.base import Button, Channel, IncomingEvent
from reminderbot.clock import Clock
from reminderbot.core.digest import DigestStore, parse_digest_time
from reminderbot.core.formatting import format_time
from reminderbot.core.users import UserProfile
from reminderbot.logging_setup import get_logger
from reminderbot.strings import t

log = get_logger(__name__)

# Button data: "dg:0630" for 6:30, or "dg:off".
DIGEST_PREFIX = "dg:"
OFF = "off"
QUICK_TIMES = [time(6, 0), time(7, 0), time(8, 0)]


class DigestCommands:
    def __init__(self, store: DigestStore, clock: Clock) -> None:
        self._store = store
        self._clock = clock

    async def on_command(
        self, event: IncomingEvent, user: UserProfile, channel: Channel, args: str
    ) -> None:
        lang = user.language
        if not args:
            current = await self._store.get_time(user.id)
            if current is None:
                text = t("digest.status_off", lang)
            else:
                text = t("digest.status_on", lang, time=self._label(current, user))
            rows = [[Button(self._label(at, user), _data(at)) for at in QUICK_TIMES]]
            rows.append([Button(t("digest.button_off", lang), DIGEST_PREFIX + OFF)])
            await channel.send_buttons(event.chat_id, text, rows)
            return
        if args.strip().lower() == OFF:
            await self._turn_off(event, user, channel)
            return
        at = parse_digest_time(args)
        if at is None:
            await channel.send_message(event.chat_id, t("digest.bad_time", lang, value=args))
            return
        await self._turn_on(event, user, channel, at)

    async def on_button(
        self, event: IncomingEvent, user: UserProfile, channel: Channel, data: str
    ) -> None:
        """`data` is what follows "dg:", e.g. "0700" or "off"."""
        if data == OFF:
            await self._turn_off(event, user, channel)
        elif len(data) == 4 and data.isdigit() and int(data[:2]) < 24 and int(data[2:]) < 60:
            await self._turn_on(event, user, channel, time(int(data[:2]), int(data[2:])))
        else:
            log.warning("bad_digest_button", data_len=len(data))

    async def _turn_on(
        self, event: IncomingEvent, user: UserProfile, channel: Channel, at: time
    ) -> None:
        now_local = self._clock.now().astimezone(ZoneInfo(user.timezone))
        # If that time has already passed today, the first digest comes tomorrow
        # (otherwise it would arrive straight away).
        skip_today = now_local.date() if now_local.time() >= at else None
        await self._store.set_time(user.id, at, skip_today)
        log.info("digest_set", user=user.channel_user_id)
        await channel.send_message(
            event.chat_id, t("digest.saved", user.language, time=self._label(at, user))
        )

    async def _turn_off(self, event: IncomingEvent, user: UserProfile, channel: Channel) -> None:
        await self._store.set_time(user.id, None, None)
        await channel.send_message(event.chat_id, t("digest.turned_off", user.language))

    def _label(self, at: time, user: UserProfile) -> str:
        # format_time wants a full datetime; any date works for showing a time of day.
        moment = datetime.combine(self._clock.now().date(), at, ZoneInfo(user.timezone))
        return format_time(moment, user.timezone)


def _data(at: time) -> str:
    return f"{DIGEST_PREFIX}{at.hour:02d}{at.minute:02d}"
