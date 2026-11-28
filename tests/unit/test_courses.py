"""Course tags and /courses (M7)."""

import pytest

from reminderbot.ai.parser import clean_items
from reminderbot.ai.schemas import ParsedItem
from reminderbot.channels.courses import split_code
from reminderbot.core.courses import normalize_course_code
from reminderbot.strings import t
from tests.ai.test_parsing_cases import when
from tests.unit.test_natural_flow import msg, reply


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("DCIT 201", "DCIT 201"),
        ("dcit201", "DCIT 201"),
        ("  ugrc   150 ", "UGRC 150"),
        ("MATH 223A", "MATH 223A"),
        ("Data Structures", None),  # a name, not a code
        ("201", None),
        ("", None),
        (None, None),
    ],
)
def test_normalize_course_code(raw, expected):
    assert normalize_course_code(raw) == expected


def test_split_code():
    assert split_code("DCIT 201 Data Structures") == ("DCIT 201", "Data Structures")
    assert split_code("dcit201 Data Structures") == ("DCIT 201", "Data Structures")
    assert split_code("Data Structures") == (None, "Data Structures")


def coursework(title: str, code: str | None, **when_fields) -> ParsedItem:
    return ParsedItem(
        title=title,
        kind="deadline",
        when=when(**when_fields),
        confidence=0.95,
        course_code=code,
    )


def test_parser_output_with_a_made_up_code_gets_no_course():
    [item] = clean_items([coursework("Essay", "Data Structures", weekday="friday")])
    assert item.course_code is None


async def test_a_course_code_tags_the_reminder(router, channel, parser):
    parser.answers.append(
        reply(coursework("Assignment 2", "dcit 201", weekday="friday", time="17:00"))
    )
    await router.handle(msg("DCIT 201 assignment 2 due Friday 5pm"), channel)
    assert channel.last["text"].startswith("Got it. [DCIT 201] Assignment 2, due Fri 20 Nov")

    parser.answers.append(reply(coursework("Quiz", "DCIT 201", weekday="monday", time="09:00")))
    await router.handle(msg("DCIT 201 quiz Monday 9am"), channel)
    parser.answers.append(reply(coursework("Essay", None, weekday="tuesday")))
    await router.handle(msg("essay Tuesday"), channel)

    await router.handle(msg("/courses"), channel)
    assert t("courses.item", code="DCIT 201", name="", count=2) in channel.last["text"]

    await router.handle(msg("/courses dcit 201"), channel)
    text = channel.last["text"]
    assert text.startswith(t("courses.show_header", code="DCIT 201"))
    assert "[DCIT 201] Assignment 2" in text and "[DCIT 201] Quiz" in text
    assert "Essay" not in text

    await router.handle(msg("/list"), channel)
    assert "[DCIT 201] Quiz" in channel.last["text"]


async def test_add_and_remove_courses(router, channel, parser, session_factory):
    await router.handle(msg("/courses"), channel)
    assert channel.last["text"] == t("courses.empty")

    await router.handle(msg("/courses add UGRC 150 Critical Thinking"), channel)
    assert channel.last["text"] == t("courses.added", code="UGRC 150")
    await router.handle(msg("/courses"), channel)
    assert "• UGRC 150 - Critical Thinking (0 active)" in channel.last["text"]

    # A reminder for it, then remove the course: the reminder stays, untagged.
    parser.answers.append(reply(coursework("Reading", "UGRC 150", weekday="friday")))
    await router.handle(msg("UGRC 150 reading Friday"), channel)
    await router.handle(msg("/courses remove UGRC 150"), channel)
    assert channel.last["text"] == t("courses.removed", code="UGRC 150")
    await router.handle(msg("/list"), channel)
    assert "1. Reading - Fri 20 Nov, 8:00 AM" in channel.last["text"]

    await router.handle(msg("/courses add Data Structures"), channel)
    assert channel.last["text"] == t("courses.bad_code")
