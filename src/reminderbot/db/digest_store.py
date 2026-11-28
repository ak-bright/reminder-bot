"""SqlDigestStore: the database version of core's DigestStore."""

from datetime import date, time

from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from reminderbot.core.digest import DigestUser
from reminderbot.db.models import User


class SqlDigestStore:
    def __init__(self, session_factory: async_sessionmaker[AsyncSession]) -> None:
        self._session_factory = session_factory

    async def get_time(self, user_id: int) -> time | None:
        async with self._session_factory() as session:
            return await session.scalar(select(User.daily_digest_time).where(User.id == user_id))

    async def set_time(self, user_id: int, at: time | None, skip_today: date | None) -> None:
        values: dict = {"daily_digest_time": at}
        if skip_today is not None:
            values["last_digest_date"] = skip_today
        async with self._session_factory() as session:
            await session.execute(update(User).where(User.id == user_id).values(**values))
            await session.commit()

    async def users_with_digest(self) -> list[DigestUser]:
        # Every user with a digest time. Fine for thousands of users; with far more
        # we would pre-filter by UTC time window here.
        async with self._session_factory() as session:
            rows = await session.scalars(select(User).where(User.daily_digest_time.is_not(None)))
            return [
                DigestUser(
                    id=row.id,
                    channel=row.channel,
                    channel_user_id=row.channel_user_id,
                    name=row.name,
                    timezone=row.timezone,
                    language=row.language,
                    digest_time=row.daily_digest_time,
                    last_digest_date=row.last_digest_date,
                )
                for row in rows
            ]

    async def claim(self, user_id: int, local_today: date) -> bool:
        # One conditional UPDATE, like claiming an alert: if two schedulers run,
        # only one of them sends today's digest.
        query = (
            update(User)
            .where(
                User.id == user_id,
                User.last_digest_date.is_(None) | (User.last_digest_date != local_today),
            )
            .values(last_digest_date=local_today)
        )
        async with self._session_factory() as session:
            result = await session.execute(query)
            await session.commit()
            return result.rowcount == 1
