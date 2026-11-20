"""Database versions of core/assistant.py: chat memory and the daily AI limit."""

from datetime import date

from sqlalchemy import case, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from reminderbot.core.assistant import HISTORY_SIZE, ChatTurn
from reminderbot.db.models import User
from reminderbot.db.repositories import ConversationRepo


class SqlConversationStore:
    def __init__(self, session_factory: async_sessionmaker[AsyncSession]) -> None:
        self._session_factory = session_factory

    async def recent(self, user_id: int, limit: int = HISTORY_SIZE) -> list[ChatTurn]:
        async with self._session_factory() as session:
            rows = await ConversationRepo(session).recent(user_id, limit)
            return [ChatTurn(row.role, row.content) for row in rows]

    async def add_exchange(self, user_id: int, question: str, answer: str) -> None:
        async with self._session_factory() as session:
            repo = ConversationRepo(session)
            await repo.add(user_id, "user", question)
            await repo.add(user_id, "assistant", answer)
            await repo.trim(user_id, keep=HISTORY_SIZE)
            await session.commit()


class SqlAiQuota:
    def __init__(self, session_factory: async_sessionmaker[AsyncSession]) -> None:
        self._session_factory = session_factory

    async def try_use(self, user_id: int, today: date, limit: int) -> bool:
        # One conditional UPDATE does the check and the count together, so two
        # messages arriving at the same moment can't both slip past the limit.
        # The counter starts again at 1 on a new day.
        query = (
            update(User)
            .where(
                User.id == user_id,
                User.ai_calls_date.is_(None)
                | (User.ai_calls_date != today)
                | (User.ai_calls_today < limit),
            )
            .values(
                ai_calls_today=case(
                    (User.ai_calls_date == today, User.ai_calls_today + 1), else_=1
                ),
                ai_calls_date=today,
            )
        )
        async with self._session_factory() as session:
            result = await session.execute(query)
            await session.commit()
            return result.rowcount == 1

    async def give_back(self, user_id: int, today: date) -> None:
        query = (
            update(User)
            .where(User.id == user_id, User.ai_calls_date == today, User.ai_calls_today > 0)
            .values(ai_calls_today=User.ai_calls_today - 1)
        )
        async with self._session_factory() as session:
            await session.execute(query)
            await session.commit()
