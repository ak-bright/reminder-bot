"""Plain-language messages ("DS assignment due Friday 5pm") -> reminders (M4).

Flow for each message:
  1. The AI parser describes the tasks and times (ai/parser.py).
  2. Our own code works out the exact moment (core/when.py).
  3. Clear items are saved and confirmed straight away.
  4. Unclear items wait in a queue; we ask about them ONE question at a time,
     with buttons, and the user can also type the answer (CLAUDE.md rule 5).

M7 adds forwarded class-group messages, course codes and repeating reminders.
Photos (channels/photos.py) reuse prepare(), save_draft() and enqueue() from here.
"""

import asyncio
from datetime import timedelta
from zoneinfo import ZoneInfo

from reminderbot.ai.parser import MessageParser, ParserError
from reminderbot.ai.schemas import ParsedItem, ParsedMessage
from reminderbot.channels.ask import QuestionHandler
from reminderbot.channels.base import Button, Channel, IncomingEvent
from reminderbot.channels.replies import send_confirmation
from reminderbot.clock import Clock
from reminderbot.core.clarify import Clarification, ClarificationStore, Draft, PendingReminder
from reminderbot.core.crosscheck import dates_agree, worth_checking
from reminderbot.core.formatting import format_datetime
from reminderbot.core.models import ReminderKind
from reminderbot.core.recurrence import make_rule, occurrence_after
from reminderbot.core.reminders import ReminderInfo, ReminderService
from reminderbot.core.users import UserProfile
from reminderbot.core.when import (
    DEFAULT_TIME,
    Ask,
    Resolved,
    WhenSpec,
    describe_choice,
    resolve,
    time_of_day,
)
from reminderbot.logging_setup import get_logger
from reminderbot.strings import t

log = get_logger(__name__)

# Button data: "cl:<question token>:<choice number>", or "cl:<token>:x" for Cancel.
CLARIFY_PREFIX = "cl:"
CANCEL = "x"
CLARIFY_TTL = timedelta(hours=1)  # an unanswered question goes away after this
# Below this, we show the AI's answer and ask the user to confirm it.
CONFIDENCE_THRESHOLD = 0.7


class NaturalLanguage:
    def __init__(
        self,
        parser: MessageParser | None,
        reminders: ReminderService,
        clarifications: ClarificationStore,
        clock: Clock,
        max_input_chars: int,
        questions: QuestionHandler | None = None,
    ) -> None:
        self._parser = parser  # None when no ANTHROPIC_API_KEY is set
        self._questions = questions  # the study helper (M6); None = not switched on
        self._reminders = reminders
        self._clarifications = clarifications
        self._clock = clock
        self._max_input_chars = max_input_chars

    # --- a typed message ------------------------------------------------------

    async def on_text(self, event: IncomingEvent, user: UserProfile, channel: Channel) -> None:
        lang = user.language
        text = event.text.strip()
        if self._parser is None:
            await channel.send_message(event.chat_id, t("fallback.not_yet", lang))
            return
        if len(text) > self._max_input_chars:
            # Too long to send to the AI (cost control). We say so instead of cutting it.
            await channel.send_message(
                event.chat_id, t("nl.too_long", lang, max=self._max_input_chars)
            )
            return

        now = self._clock.now()
        try:
            now_local = now.astimezone(ZoneInfo(user.timezone))
            parsed = await self._parser.parse(
                text, now_local, user.timezone, forwarded=event.forwarded
            )
        except ParserError as error:
            log.warning("parse_failed", reason=str(error))
            await channel.send_message(event.chat_id, t("ai.unavailable", lang))
            return

        titled = [item for item in parsed.items if item.title]
        if event.forwarded:
            # A forwarded announcement is never a question to us, nor an answer to ours.
            if not titled:
                await channel.send_message(event.chat_id, t("forward.nothing", lang))
                return
            await self._handle_new_items(event, user, channel, titled, text)
            return

        if parsed.intent == "question":
            # A question goes to the study helper, even while we wait for an answer
            # to one of our own questions (that one simply stays open).
            if self._questions is None:
                await channel.send_message(event.chat_id, t("nl.question_not_yet", lang))
            else:
                await self._questions.on_question(event, user, channel, text)
            return

        open_question = await self._clarifications.get(user.id, now)
        if open_question is not None and not titled:
            # No new task in the message, so it's the answer to our question.
            await self._answer_typed(event, user, channel, open_question, parsed, text)
            return
        if not titled:
            await channel.send_message(event.chat_id, t("nl.not_understood", lang))
            return
        await self._handle_new_items(event, user, channel, titled, text)

    async def _handle_new_items(
        self,
        event: IncomingEvent,
        user: UserProfile,
        channel: Channel,
        items: list[ParsedItem],
        text: str,
    ) -> None:
        # dateparser's second opinion only makes sense when the message has one date.
        check_text = text if len(items) == 1 else None
        drafts, waiting, problems = await self.prepare(items, user, check_text, text)
        for draft in drafts:
            await self.save_draft(event, user, channel, draft)
        for problem in problems:
            await channel.send_message(event.chat_id, problem)
        await self.enqueue(event, user, channel, waiting)

    async def prepare(
        self,
        items: list[ParsedItem],
        user: UserProfile,
        check_text: str | None,
        source_text: str | None,
    ) -> tuple[list[Draft], list[PendingReminder], list[str]]:
        """Sort parsed items into: ready to save, needing a question, and messages
        about items we can't use."""
        drafts: list[Draft] = []
        waiting: list[PendingReminder] = []
        problems: list[str] = []
        for item in items:
            kind = _kind_for(item.when, ReminderKind(item.kind))
            if item.repeat != "none":
                result = self._plan_repeat(item, kind, user, source_text)
                if isinstance(result, Draft):
                    drafts.append(result)
                else:
                    problems.append(result)
                continue
            plan = await self._plan(item.when, item.confidence, user, check_text)
            if isinstance(plan, Resolved):
                drafts.append(
                    Draft(
                        item.title,
                        kind,
                        plan.due_at_utc,
                        plan.time_defaulted,
                        source_text,
                        item.course_code,
                    )
                )
            else:
                pending = _pending(item.title, kind, plan, source_text, None, item.course_code)
                waiting.append(pending)
        return drafts, waiting, problems

    def _plan_repeat(
        self, item: ParsedItem, kind: ReminderKind, user: UserProfile, source_text: str | None
    ) -> Draft | str:
        """A repeating reminder starts at its first occurrence from now. If the day is
        missing we say so (we don't guess which day "every week" means)."""
        lang = user.language
        days = list(item.repeat_days) or ([item.when.weekday] if item.when.weekday else [])
        if item.repeat == "weekly" and not days:
            return t("repeat.no_day", lang, title=item.title)
        try:
            at = time_of_day(item.when)
        except ValueError:
            return t("repeat.bad_time", lang, title=item.title)
        rule = make_rule(item.repeat, days)
        first = occurrence_after(rule, at or DEFAULT_TIME, user.timezone, self._clock.now())
        return Draft(item.title, kind, first, at is None, source_text, item.course_code, rule)

    async def enqueue(
        self,
        event: IncomingEvent,
        user: UserProfile,
        channel: Channel,
        waiting: list[PendingReminder],
    ) -> None:
        """Add unclear items to the question queue and ask the first question."""
        if not waiting:
            return
        # Keep any older unanswered items first; we never drop a reminder silently.
        open_question = await self._clarifications.get(user.id, self._clock.now())
        queue = (open_question.queue if open_question else []) + waiting
        await self._ask_next(event, user, channel, queue)

    async def save_draft(
        self, event: IncomingEvent, user: UserProfile, channel: Channel, draft: Draft
    ) -> None:
        await self._save(
            event,
            user,
            channel,
            draft.title,
            draft.kind,
            Resolved(draft.due_at_utc, draft.time_defaulted),
            draft.source_text,
            course_code=draft.course_code,
            recurrence_rule=draft.recurrence_rule,
        )

    async def _answer_typed(
        self,
        event: IncomingEvent,
        user: UserProfile,
        channel: Channel,
        question: Clarification,
        parsed: ParsedMessage,
        text: str,
    ) -> None:
        item, rest = question.queue[0], question.queue[1:]
        if parsed.intent != "reminder" or not parsed.items:
            await channel.send_message(event.chat_id, t("clarify.didnt_get", user.language))
            await self._ask(event, user, channel, question)
            return

        answer = parsed.items[0]
        kind = _kind_for(answer.when, item.kind)
        plan = await self._plan(answer.when, answer.confidence, user, text)
        if isinstance(plan, Resolved):
            await self._save(
                event,
                user,
                channel,
                item.title,
                kind,
                plan,
                item.source_text,
                item.edit_reminder_id,
                course_code=item.course_code,
            )
            await self._ask_next(event, user, channel, rest)
        else:
            # Still not clear: ask again about the same task, with the new options.
            again = _pending(
                item.title, kind, plan, item.source_text, item.edit_reminder_id, item.course_code
            )
            await self._ask_next(event, user, channel, [again, *rest])

    # --- a button press -------------------------------------------------------

    async def on_button(
        self, event: IncomingEvent, user: UserProfile, channel: Channel, data: str
    ) -> None:
        """`data` is what follows "cl:", e.g. "aB3dE5fG:0" or "aB3dE5fG:x"."""
        token, _, choice = data.partition(":")
        question = await self._clarifications.get(user.id, self._clock.now())
        if question is None or question.token != token:
            # An old button: the question was answered, replaced or has expired.
            await channel.send_message(event.chat_id, t("clarify.expired", user.language))
            return

        item, rest = question.queue[0], question.queue[1:]
        if choice == CANCEL:
            await channel.send_message(
                event.chat_id, t("clarify.cancelled", user.language, title=item.title)
            )
        elif choice.isdigit() and int(choice) < len(item.choices):
            chosen = item.choices[int(choice)]
            if chosen.due_at_utc <= self._clock.now():
                # They waited so long that this choice is now in the past: ask for a new time.
                again = _pending(
                    item.title,
                    item.kind,
                    Ask("clarify.past"),
                    item.source_text,
                    item.edit_reminder_id,
                    item.course_code,
                )
                await self._ask_next(event, user, channel, [again, *rest])
                return
            await self._save(
                event,
                user,
                channel,
                item.title,
                item.kind,
                chosen,
                item.source_text,
                item.edit_reminder_id,
                course_code=item.course_code,
            )
        else:
            log.warning("bad_clarify_button", data_len=len(data))
            return
        await self._ask_next(event, user, channel, rest)

    # --- /edit ----------------------------------------------------------------

    async def ask_new_time(
        self, event: IncomingEvent, user: UserProfile, channel: Channel, info: ReminderInfo
    ) -> None:
        """Ask "When is X due now?". The answer is handled like any other clarification."""
        if self._parser is None:
            await channel.send_message(event.chat_id, t("fallback.not_yet", user.language))
            return
        item = PendingReminder(
            title=info.title, kind=info.kind, question_key="edit.ask", edit_reminder_id=info.id
        )
        # The user just asked for this, so it goes before any older open questions.
        open_question = await self._clarifications.get(user.id, self._clock.now())
        older = open_question.queue if open_question else []
        await self._ask_next(event, user, channel, [item, *older])

    # --- helpers --------------------------------------------------------------

    async def _plan(
        self, spec: WhenSpec, confidence: float, user: UserProfile, check_text: str | None
    ) -> Resolved | Ask:
        """Work out the moment, and decide whether we must ask the user first."""
        now = self._clock.now()
        result = resolve(spec, user.timezone, now)
        if not isinstance(result, Resolved):
            return result

        unsure = confidence < CONFIDENCE_THRESHOLD
        if not unsure and check_text is not None and worth_checking(spec):
            # dateparser can be slow, so it runs in a thread to keep the bot responsive.
            agree = await asyncio.to_thread(
                dates_agree, check_text, result.due_at_utc, user.timezone, now
            )
            if not agree:
                log.info("crosscheck_disagrees")
                unsure = True
        if unsure:
            due = format_datetime(result.due_at_utc, user.timezone)
            return Ask("clarify.confirm", {"due": due}, [result])
        return result

    async def _save(
        self,
        event: IncomingEvent,
        user: UserProfile,
        channel: Channel,
        title: str,
        kind: ReminderKind,
        when: Resolved,
        source_text: str | None,
        edit_id: int | None = None,
        course_code: str | None = None,
        recurrence_rule: str | None = None,
    ) -> None:
        """Save a new reminder, or (with edit_id) move an existing one to the new time."""
        try:
            if edit_id is None:
                saved = await self._reminders.create(
                    user.id,
                    title,
                    when.due_at_utc,
                    kind,
                    source_text=source_text,
                    course_code=course_code,
                    recurrence_rule=recurrence_rule,
                )
            else:
                saved = await self._reminders.edit_due(user.id, edit_id, when.due_at_utc)
        except ValueError:  # the moment passed while we were working
            await channel.send_message(event.chat_id, t("nl.passed", user.language, title=title))
            return
        if saved is None:  # edited a reminder that was done or deleted meanwhile
            await channel.send_message(event.chat_id, t("reminder.gone", user.language))
            return
        log.info("reminder_saved", reminder_id=saved.id, edited=edit_id is not None)
        now = self._clock.now()
        await send_confirmation(channel, event.chat_id, saved, user, now, when.time_defaulted)

    async def _ask_next(
        self,
        event: IncomingEvent,
        user: UserProfile,
        channel: Channel,
        queue: list[PendingReminder],
    ) -> None:
        """Store what's still waiting and ask about the first one (or clear if none)."""
        expires = self._clock.now() + CLARIFY_TTL
        question = await self._clarifications.replace(user.id, queue, expires)
        if question is not None:
            await self._ask(event, user, channel, question)

    async def _ask(
        self, event: IncomingEvent, user: UserProfile, channel: Channel, question: Clarification
    ) -> None:
        lang = user.language
        item = question.queue[0]
        text = t(item.question_key, lang, title=item.title, **item.question_args)
        prefix = f"{CLARIFY_PREFIX}{question.token}:"
        rows = [
            [Button(describe_choice(choice, user.timezone), f"{prefix}{number}")]
            for number, choice in enumerate(item.choices)
        ]
        rows.append([Button(t("button.cancel", lang), f"{prefix}{CANCEL}")])
        await channel.send_buttons(event.chat_id, text, rows)


def _kind_for(spec: WhenSpec, suggested: ReminderKind) -> ReminderKind:
    # "in 2 hours" is always a one-off alert at that moment (CLAUDE.md rule 4).
    return ReminderKind.AT_TIME if spec.relative_minutes is not None else suggested


def _pending(
    title: str,
    kind: ReminderKind,
    ask: Ask,
    source_text: str | None,
    edit_reminder_id: int | None = None,
    course_code: str | None = None,
) -> PendingReminder:
    return PendingReminder(
        title=title,
        kind=kind,
        question_key=ask.question_key,
        question_args=ask.args,
        choices=ask.choices,
        source_text=source_text,
        edit_reminder_id=edit_reminder_id,
        course_code=course_code,
    )
