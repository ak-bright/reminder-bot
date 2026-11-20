"""Questions to the study helper (M6): limit check, context, answer, memory."""

from zoneinfo import ZoneInfo

from reminderbot.ai.assistant import AssistantError, AssistantRefused, StudyAssistant
from reminderbot.channels.base import Channel, IncomingEvent
from reminderbot.clock import Clock
from reminderbot.core.assistant import AiQuota, ConversationStore
from reminderbot.core.reminders import ReminderService
from reminderbot.core.users import UserProfile
from reminderbot.logging_setup import get_logger
from reminderbot.strings import t

log = get_logger(__name__)


class QuestionHandler:
    def __init__(
        self,
        assistant: StudyAssistant,
        reminders: ReminderService,
        memory: ConversationStore,
        quota: AiQuota,
        clock: Clock,
        daily_limit: int,
    ) -> None:
        self._assistant = assistant
        self._reminders = reminders
        self._memory = memory
        self._quota = quota
        self._clock = clock
        self._daily_limit = daily_limit

    async def on_question(
        self, event: IncomingEvent, user: UserProfile, channel: Channel, question: str
    ) -> None:
        lang = user.language
        now_local = self._clock.now().astimezone(ZoneInfo(user.timezone))
        today = now_local.date()  # the limit resets at the user's own midnight

        if not await self._quota.try_use(user.id, today, self._daily_limit):
            log.info("ai_limit_reached", user=user.channel_user_id)
            await channel.send_message(event.chat_id, t("ai.limit", lang, limit=self._daily_limit))
            return

        history = await self._memory.recent(user.id)
        reminders = await self._reminders.list_active(user.id)
        try:
            answer = await self._assistant.answer(
                question, history, reminders, now_local, user.timezone
            )
        except AssistantRefused:
            await self._quota.give_back(user.id, today)  # no answer, so it doesn't count
            await channel.send_message(event.chat_id, t("ai.refused", lang))
            return
        except AssistantError as error:
            await self._quota.give_back(user.id, today)
            log.warning("assistant_failed", reason=str(error))
            await channel.send_message(event.chat_id, t("ai.unavailable", lang))
            return

        await self._memory.add_exchange(user.id, question, answer)
        await channel.send_message(event.chat_id, answer)
