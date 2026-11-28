"""The Telegram adapter's M7/M8 parts: forwards, photos, and permanent send errors."""

from datetime import UTC, datetime

import pytest
from telegram import Chat, Document, Message, MessageOriginUser, PhotoSize, Update, User
from telegram.error import Forbidden, TimedOut

from reminderbot.channels.base import PermanentSendError
from reminderbot.channels.telegram.adapter import _send, event_from_update, image_of

USER = User(id=111, first_name="Kofi", is_bot=False)
CHAT = Chat(id=111, type=Chat.PRIVATE)
NOW = datetime(2026, 11, 18, 14, 30, tzinfo=UTC)


def test_forwarded_message_is_marked():
    origin = MessageOriginUser(date=NOW, sender_user=User(id=5, first_name="Rep", is_bot=False))
    message = Message(
        message_id=1, date=NOW, chat=CHAT, from_user=USER, text="Quiz Friday", forward_origin=origin
    )
    event = event_from_update(Update(update_id=1, message=message))
    assert event is not None and event.forwarded is True
    assert event.text == "Quiz Friday"


def test_photo_with_caption_becomes_event():
    sizes = (
        PhotoSize("small", "u1", 90, 90, file_size=1_000),
        PhotoSize("big", "u2", 1280, 960, file_size=200_000),
    )
    message = Message(
        message_id=2, date=NOW, chat=CHAT, from_user=USER, photo=sizes, caption="our timetable"
    )
    event = event_from_update(Update(update_id=2, message=message))
    assert event is not None
    assert event.text == "our timetable"  # the caption
    assert event.forwarded is False
    file_ref, media_type = image_of(message)
    assert file_ref.file_id == "big" and media_type == "image/jpeg"  # the largest size


def test_non_image_document_is_ignored():
    pdf = Document("doc", "u3", mime_type="application/pdf")
    message = Message(message_id=3, date=NOW, chat=CHAT, from_user=USER, document=pdf)
    assert image_of(message) is None
    assert event_from_update(Update(update_id=3, message=message)) is None


# --- M8: which send errors are permanent --------------------------------------------


async def test_blocked_bot_becomes_a_permanent_error():
    async def blocked():
        raise Forbidden("Forbidden: bot was blocked by the user")

    async def slow():
        raise TimedOut()

    with pytest.raises(PermanentSendError):
        await _send(blocked())
    with pytest.raises(TimedOut):  # worth retrying, so it stays as it is
        await _send(slow())
