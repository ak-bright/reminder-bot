"""Move repeating reminders on to their next date once the current one has passed (M7).

Runs on every scheduler tick. Like alerts, it only looks at the database, so a
restart loses nothing: a reminder whose date passed while the bot was down is
moved on at the first tick after it starts again.
"""

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from reminderbot.clock import Clock
from reminderbot.core.alerts import compute_alert_times
from reminderbot.core.models import ReminderKind
from reminderbot.core.recurrence import RecurrenceError, next_occurrence
from reminderbot.db.repositories import AlertRepo, ReminderRepo
from reminderbot.logging_setup import get_logger

log = get_logger(__name__)


class RecurringRoller:
    def __init__(self, session_factory: async_sessionmaker[AsyncSession], clock: Clock) -> None:
        self._session_factory = session_factory
        self._clock = clock

    async def run(self) -> int:
        """Returns how many reminders were moved on."""
        now = self._clock.now()
        async with self._session_factory() as session:
            due = await ReminderRepo(session).due_repeating(now)
            # Copy what we need, so each reminder can be handled in its own session.
            work = [
                (r.id, r.recurrence_rule, r.due_at_utc, r.kind, r.alert_offsets, r.user.timezone)
                for r in due
            ]

        moved = 0
        for reminder_id, rule, old_due, kind, offsets, timezone in work:
            try:
                new_due = next_occurrence(rule, old_due, timezone, after_utc=now)
            except RecurrenceError:
                log.error("bad_recurrence_rule", reminder_id=reminder_id)
                continue
            alert_times = compute_alert_times(new_due, ReminderKind(kind), now, offsets)
            async with self._session_factory() as session:
                # Conditional: if another scheduler already moved it, we do nothing.
                if not await ReminderRepo(session).move_due(reminder_id, old_due, new_due):
                    continue
                alerts = AlertRepo(session)
                for when in alert_times:
                    await alerts.schedule(reminder_id, when)
                await session.commit()  # new date and its alerts together
            moved += 1
            log.info("reminder_repeated", reminder_id=reminder_id)
        return moved
