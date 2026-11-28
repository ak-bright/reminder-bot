"""Photo -> tasks (M7): nothing is saved until the user presses "Save all".

The vision model is the FakePhotoReader from conftest.py. "Now" is Wed 18 Nov 2026, 14:30 UTC.
"""

from datetime import UTC, datetime

from reminderbot.ai.schemas import ParsedItem
from reminderbot.ai.vision import VisionError
from reminderbot.channels.base import IncomingEvent
from reminderbot.db.repositories import UserRepo
from reminderbot.strings import t
from tests.ai.test_parsing_cases import when
from tests.unit.test_natural_flow import buttons, press, saved_reminders


def photo(caption: str = "") -> IncomingEvent:
    return IncomingEvent(
        channel="fake",
        channel_user_id="42",
        chat_id="42",
        text=caption,
        image=b"\xff\xd8 fake jpeg",
        image_type="image/jpeg",
    )


def item(title: str, code: str | None = None, repeat: str = "none", days=(), **when_fields):
    return ParsedItem(
        title=title,
        kind="at_time" if repeat != "none" else "deadline",
        when=when(**when_fields),
        confidence=0.9,
        course_code=code,
        repeat=repeat,
        repeat_days=list(days),
    )


async def test_photo_tasks_are_shown_then_saved(router, channel, photo_reader, session_factory):
    photo_reader.answers.append(
        [
            item("Assignment 3", "DCIT 201", weekday="friday", time="17:00"),
            item("Lecture", "UGRC 150", "weekly", ["tuesday"], weekday="tuesday", time="10:00"),
            item("Project", day_word="next_week"),  # unclear: which day?
        ]
    )
    await router.handle(photo("from the board"), channel)
    assert channel.sent[0]["text"] == t("photo.reading")
    assert photo_reader.calls == [(b"\xff\xd8 fake jpeg", "image/jpeg", "from the board")]

    summary = channel.last
    assert summary["text"].startswith(t("photo.found", count=3))
    assert "1. [DCIT 201] Assignment 3 - Fri 20 Nov, 5:00 PM" in summary["text"]
    assert "2. [UGRC 150] Lecture - Tue 24 Nov, 10:00 AM (🔁 every Tuesday)" in summary["text"]
    assert "3. " + t("photo.item_unclear", title="Project") in summary["text"]
    assert await saved_reminders(session_factory) == []  # nothing saved yet

    save, cancel = buttons(summary)
    assert save[0] == t("button.save_all")
    await router.handle(press(save[1]), channel)
    saved = await saved_reminders(session_factory)
    assert [(r.title, r.recurrence_rule) for r in saved] == [
        ("Assignment 3", None),
        ("Lecture", "FREQ=WEEKLY;BYDAY=TU"),
    ]
    assert channel.last["text"] == t("clarify.which_day", title="Project")  # then the question

    # The buttons only work once.
    await router.handle(press(save[1]), channel)
    assert channel.last["text"] == t("photo.expired")
    assert len(await saved_reminders(session_factory)) == 2


async def test_cancel_saves_nothing(router, channel, photo_reader, session_factory):
    photo_reader.answers.append([item("Quiz", weekday="friday", time="09:00")])
    await router.handle(photo(), channel)
    _, cancel = buttons(channel.last)
    await router.handle(press(cancel[1]), channel)
    assert channel.last["text"] == t("photo.cancelled")
    assert await saved_reminders(session_factory) == []


async def test_photo_without_tasks(router, channel, photo_reader):
    photo_reader.answers.append([])
    await router.handle(photo(), channel)
    assert channel.last["text"] == t("photo.nothing")


async def test_vision_failure_does_not_use_up_the_daily_limit(
    router, channel, photo_reader, session_factory
):
    photo_reader.answers.append(VisionError("API error 529"))
    await router.handle(photo(), channel)
    assert channel.last["text"] == t("photo.failed")
    async with session_factory() as session:
        user = await UserRepo(session).get_by_identity("fake", "42")
    assert user.ai_calls_today == 0


async def test_too_big_image(router, channel, photo_reader):
    big = IncomingEvent(channel="fake", channel_user_id="42", chat_id="42", image=b"")
    await router.handle(big, channel)
    assert channel.last["text"] == t("photo.too_big")
    assert photo_reader.calls == []


async def test_waiting_too_long_before_saving(
    router, channel, photo_reader, clock, session_factory
):
    photo_reader.answers.append([item("Quiz", weekday="friday", time="09:00")])
    await router.handle(photo(), channel)
    save, _ = buttons(channel.last)
    clock.set(datetime(2026, 11, 18, 16, 0, tzinfo=UTC))  # 1.5 h later: expired
    await router.handle(press(save[1]), channel)
    assert channel.last["text"] == t("photo.expired")
    assert await saved_reminders(session_factory) == []
