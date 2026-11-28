"""Courses (M7): reminders can be tagged with a course code such as "DCIT 201".

A course is created the first time a code is used (from a message, a photo or
/courses add). The database side lives in db/course_store.py.
"""

import re
from dataclasses import dataclass
from typing import Protocol

MAX_COURSE_NAME = 100

# Ghanaian university course codes look like "DCIT 201", "UGRC 150" or "MATH 223A":
# 2-5 letters, then 3 digits and an optional letter. We check the AI's answer
# against this, so a made-up or garbled "code" never becomes a course.
_CODE = re.compile(r"([A-Z]{2,5})\s*(\d{3}[A-Z]?)")


def normalize_course_code(raw: str | None) -> str | None:
    """'dcit201' / 'DCIT  201' -> 'DCIT 201'. None if it doesn't look like a course code."""
    if not raw:
        return None
    match = _CODE.fullmatch(" ".join(raw.upper().split()))
    if match is None:
        return None
    return f"{match[1]} {match[2]}"


@dataclass(frozen=True)
class CourseInfo:
    code: str
    name: str
    active_reminders: int


class CourseStore(Protocol):
    async def list_for_user(self, user_id: int) -> list[CourseInfo]: ...

    async def add(self, user_id: int, code: str, name: str) -> CourseInfo:
        """Create the course, or rename it if the code already exists."""
        ...

    async def remove(self, user_id: int, code: str) -> bool:
        """Delete the course. Its reminders stay, just without the tag."""
        ...
