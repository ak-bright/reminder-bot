"""SqlCourseStore: the database version of core's CourseStore."""

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from reminderbot.core.courses import CourseInfo
from reminderbot.db.repositories import CourseRepo


class SqlCourseStore:
    def __init__(self, session_factory: async_sessionmaker[AsyncSession]) -> None:
        self._session_factory = session_factory

    async def list_for_user(self, user_id: int) -> list[CourseInfo]:
        async with self._session_factory() as session:
            repo = CourseRepo(session)
            counts = await repo.count_active(user_id)
            return [
                CourseInfo(course.code or course.name, course.name, counts.get(course.id, 0))
                for course in await repo.list_for_user(user_id)
            ]

    async def add(self, user_id: int, code: str, name: str) -> CourseInfo:
        async with self._session_factory() as session:
            repo = CourseRepo(session)
            course = await repo.get_or_create(user_id, code, name)
            course.name = name  # an existing course just gets the new name
            count = (await repo.count_active(user_id)).get(course.id, 0)
            await session.commit()
            return CourseInfo(code, name, count)

    async def remove(self, user_id: int, code: str) -> bool:
        async with self._session_factory() as session:
            repo = CourseRepo(session)
            course = await repo.get_by_code(user_id, code)
            if course is None:
                return False
            await repo.delete(course)
            await session.commit()
            return True
