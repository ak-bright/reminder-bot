"""/courses (M7): see your courses, a course's reminders, and add or remove courses.

    /courses                         list courses with how many reminders each has
    /courses DCIT 201                that course's active reminders
    /courses add DCIT 201 Data Structures
    /courses remove DCIT 201         (its reminders stay, just untagged)

Reminders get their course automatically when the message or photo mentions
a code, e.g. "DCIT 201 assignment due Friday".
"""

from reminderbot.channels.base import Channel, IncomingEvent
from reminderbot.channels.manage import ReminderCommands
from reminderbot.core.courses import MAX_COURSE_NAME, CourseStore, normalize_course_code
from reminderbot.core.reminders import ReminderService
from reminderbot.core.users import UserProfile
from reminderbot.strings import t


def split_code(text: str) -> tuple[str | None, str]:
    """'DCIT 201 Data Structures' -> ('DCIT 201', 'Data Structures').
    Also accepts 'DCIT201 ...'. (None, text) if it doesn't start with a code."""
    words = text.split()
    for size in (2, 1):  # "DCIT 201" is two words, "DCIT201" one
        code = normalize_course_code(" ".join(words[:size]))
        if code is not None:
            return code, " ".join(words[size:])
    return None, text


class CourseCommands:
    def __init__(
        self, courses: CourseStore, reminders: ReminderService, manage: ReminderCommands
    ) -> None:
        self._courses = courses
        self._reminders = reminders
        self._manage = manage  # to print reminders exactly like /list

    async def on_command(
        self, event: IncomingEvent, user: UserProfile, channel: Channel, args: str
    ) -> None:
        action, _, rest = args.partition(" ")
        if not args:
            text = await self._list(user)
        elif action.lower() == "add":
            text = await self._add(user, rest)
        elif action.lower() in ("remove", "delete"):
            text = await self._remove(user, rest)
        else:
            text = await self._show(user, args)
        await channel.send_message(event.chat_id, text)

    async def _list(self, user: UserProfile) -> str:
        lang = user.language
        courses = await self._courses.list_for_user(user.id)
        if not courses:
            return t("courses.empty", lang)
        lines = [t("courses.header", lang)]
        for course in courses:
            name = "" if course.name == course.code else f" - {course.name}"
            lines.append(
                t("courses.item", lang, code=course.code, name=name, count=course.active_reminders)
            )
        lines += ["", t("courses.hint", lang)]
        return "\n".join(lines)

    async def _add(self, user: UserProfile, rest: str) -> str:
        code, name = split_code(rest)
        if code is None:
            return t("courses.bad_code", user.language)
        name = " ".join(name.split())[:MAX_COURSE_NAME] or code
        await self._courses.add(user.id, code, name)
        return t("courses.added", user.language, code=code)

    async def _remove(self, user: UserProfile, rest: str) -> str:
        code, _ = split_code(rest)
        if code is None:
            return t("courses.bad_code", user.language)
        removed = await self._courses.remove(user.id, code)
        return t("courses.removed" if removed else "courses.unknown", user.language, code=code)

    async def _show(self, user: UserProfile, text: str) -> str:
        code, _ = split_code(text)
        if code is None:
            return t("courses.bad_code", user.language)
        items = await self._reminders.list_for_course(user.id, code)
        if not items:
            return t("courses.none_due", user.language, code=code)
        header = t("courses.show_header", user.language, code=code)
        return "\n".join([header, *self._manage.list_lines(items, user)])
