"""The study helper (M6): answers questions with Claude Sonnet.

It sees the last few messages of the conversation and the student's active
reminders, so "what's due this week?" and "help me plan for Friday's quiz" work.
The answer is plain text shown to the student as it is; we never parse it.
"""

from datetime import datetime
from typing import Protocol

import anthropic

from reminderbot.ai.prompts import ASSISTANT_SYSTEM, assistant_user_content, wrap_user
from reminderbot.core.assistant import ChatTurn
from reminderbot.core.formatting import format_datetime
from reminderbot.core.reminders import ReminderInfo
from reminderbot.logging_setup import get_logger

log = get_logger(__name__)

# If the model declines a request, the API retries it on a fallback model in the
# same call ("default" lets Anthropic pick by the reason for declining).
FALLBACK_BETA = "server-side-fallback-2026-07-01"
MAX_REMINDERS_IN_CONTEXT = 30
TELEGRAM_LIMIT = 4000  # Telegram allows 4096 characters per message


class AssistantError(Exception):
    """No usable answer (network, API error, empty reply, ...)."""


class AssistantRefused(AssistantError):
    """The model declined to answer this question."""


class StudyAssistant(Protocol):
    async def answer(
        self,
        question: str,
        history: list[ChatTurn],
        reminders: list[ReminderInfo],
        now_local: datetime,
        timezone: str,
    ) -> str: ...


class ClaudeAssistant:
    def __init__(self, client: anthropic.AsyncAnthropic, model: str, max_output_tokens: int):
        self._client = client
        self._model = model
        self._max_output_tokens = max_output_tokens

    async def answer(
        self,
        question: str,
        history: list[ChatTurn],
        reminders: list[ReminderInfo],
        now_local: datetime,
        timezone: str,
    ) -> str:
        messages = build_messages(question, history, reminders, now_local, timezone)
        try:
            response = await self._client.beta.messages.create(
                model=self._model,
                max_tokens=self._max_output_tokens,
                system=ASSISTANT_SYSTEM,
                messages=messages,
                # Chat answers don't need deep thinking: low effort is cheaper and faster.
                output_config={"effort": "low"},
                betas=[FALLBACK_BETA],
                fallbacks="default",
            )
        except anthropic.APIConnectionError as error:
            raise AssistantError("could not reach the API") from error
        except anthropic.APIStatusError as error:
            log.warning("ai_error", purpose="assistant", status=error.status_code)
            raise AssistantError(f"API error {error.status_code}") from error

        log.info(
            "ai_usage",
            purpose="assistant",
            model=response.model,  # can differ from ours if a fallback answered
            input_tokens=response.usage.input_tokens,
            output_tokens=response.usage.output_tokens,
            stop_reason=response.stop_reason,
        )
        if response.stop_reason == "refusal":
            raise AssistantRefused()
        text = "".join(block.text for block in response.content if block.type == "text").strip()
        if not text:
            raise AssistantError(f"empty answer (stop_reason={response.stop_reason})")
        if response.stop_reason == "max_tokens":
            text += " …"  # cut off by our output limit; still worth showing
        if len(text) > TELEGRAM_LIMIT:
            text = text[: TELEGRAM_LIMIT - 1] + "…"
        return text


def build_messages(
    question: str,
    history: list[ChatTurn],
    reminders: list[ReminderInfo],
    now_local: datetime,
    timezone: str,
) -> list[dict]:
    """Earlier turns, then the new question with the reminders attached."""
    messages = []
    for turn in history:
        if not messages and turn.role != "user":
            continue  # the API wants the conversation to start with the user
        content = wrap_user(turn.content) if turn.role == "user" else turn.content
        messages.append({"role": turn.role, "content": content})

    lines = [reminder_line(r, now_local, timezone) for r in reminders[:MAX_REMINDERS_IN_CONTEXT]]
    content = assistant_user_content(question, lines, now_local, timezone)
    messages.append({"role": "user", "content": content})
    return messages


def reminder_line(reminder: ReminderInfo, now_local: datetime, timezone: str) -> str:
    due = format_datetime(reminder.due_at_utc, timezone)
    line = f"- {reminder.title} | due {due}"
    return line + " | OVERDUE" if reminder.is_overdue(now_local) else line
