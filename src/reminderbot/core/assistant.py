"""What the AI study helper (M6) needs from the database: chat memory and a daily limit.

The database versions live in db/assistant_store.py.
"""

from dataclasses import dataclass
from datetime import date
from typing import Literal, Protocol

HISTORY_SIZE = 10  # messages of earlier conversation sent to the AI


@dataclass(frozen=True)
class ChatTurn:
    role: Literal["user", "assistant"]
    content: str


class ConversationStore(Protocol):
    async def recent(self, user_id: int, limit: int = HISTORY_SIZE) -> list[ChatTurn]:
        """The last `limit` messages, oldest first."""
        ...

    async def add_exchange(self, user_id: int, question: str, answer: str) -> None:
        """Save one question and its answer, keeping only the newest HISTORY_SIZE messages."""
        ...


class AiQuota(Protocol):
    """Cost control (CLAUDE.md rule 9): at most `limit` assistant calls per user per day."""

    async def try_use(self, user_id: int, today: date, limit: int) -> bool:
        """Count one call for `today` (the user's local date). False if the limit is reached."""
        ...

    async def give_back(self, user_id: int, today: date) -> None:
        """Undo try_use, when the call failed and the user got no answer."""
        ...
