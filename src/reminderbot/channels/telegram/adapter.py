"""TelegramChannel: our Channel interface implemented with the Telegram Bot API."""

from collections.abc import Awaitable
from dataclasses import replace

from telegram import Bot, InputFile, Message, Update
from telegram.error import BadRequest, Forbidden

from reminderbot.channels.base import Button, Channel, IncomingEvent, PermanentSendError
from reminderbot.channels.telegram.keyboards import to_inline_keyboard

CHANNEL_NAME = "telegram"
# Images sent "as a file" (no compression). Telegram photos are always JPEG.
IMAGE_DOCUMENT_TYPES = {"image/jpeg", "image/png", "image/webp", "image/gif"}
MAX_IMAGE_BYTES = 5 * 1024 * 1024  # the AI's limit for one image


class TelegramChannel(Channel):
    name = CHANNEL_NAME

    def __init__(self, bot: Bot) -> None:
        self._bot = bot

    async def send_message(self, chat_id: str, text: str) -> None:
        # No parse_mode: we send plain text, so user content never breaks formatting.
        await _send(self._bot.send_message(chat_id=int(chat_id), text=text))

    async def send_buttons(self, chat_id: str, text: str, buttons: list[list[Button]]) -> None:
        await _send(
            self._bot.send_message(
                chat_id=int(chat_id), text=text, reply_markup=to_inline_keyboard(buttons)
            )
        )

    async def send_document(self, chat_id: str, filename: str, data: bytes, caption: str) -> None:
        await _send(
            self._bot.send_document(
                chat_id=int(chat_id), document=InputFile(data, filename=filename), caption=caption
            )
        )


async def _send(call: Awaitable[object]) -> None:
    """Run a Bot API call, turning "this can never work" errors into PermanentSendError.

    Forbidden = the user blocked the bot or deleted their account.
    BadRequest = Telegram rejected the request itself (e.g. chat not found).
    Network errors and timeouts stay as they are: those are worth retrying.
    """
    try:
        await call
    except (Forbidden, BadRequest) as error:
        raise PermanentSendError(type(error).__name__) from error


def event_from_update(update: Update) -> IncomingEvent | None:
    """Translate a Telegram Update into our IncomingEvent (None if we don't handle it).

    For a photo, the event has no image bytes yet: downloading is async, so
    with_image() below adds them.
    """
    user = update.effective_user
    chat = update.effective_chat
    if user is None or chat is None:
        return None

    if update.callback_query is not None:
        return IncomingEvent(
            channel=CHANNEL_NAME,
            channel_user_id=str(user.id),
            chat_id=str(chat.id),
            button_data=update.callback_query.data or "",
            display_name=user.first_name,
        )

    message = update.effective_message
    if message is None or (message.text is None and image_of(message) is None):
        return None
    return IncomingEvent(
        channel=CHANNEL_NAME,
        channel_user_id=str(user.id),
        chat_id=str(chat.id),
        text=message.text or message.caption or "",  # a photo's caption is its text
        display_name=user.first_name,
        forwarded=message.forward_origin is not None,
    )


def image_of(message: Message):
    """(the file to download, its media type), or None if the message has no usable image."""
    if message.photo:
        biggest = message.photo[-1]  # Telegram sends several sizes, smallest first
        return biggest, "image/jpeg"
    document = message.document
    if document is not None and document.mime_type in IMAGE_DOCUMENT_TYPES:
        return document, document.mime_type
    return None


async def with_image(event: IncomingEvent, message: Message) -> IncomingEvent:
    """Download the message's image into the event. A too-big image becomes
    empty bytes, so the photo handler can tell the user."""
    found = image_of(message)
    if found is None:
        return event
    file_ref, media_type = found
    if file_ref.file_size is not None and file_ref.file_size > MAX_IMAGE_BYTES:
        return replace(event, image=b"", image_type=media_type)
    telegram_file = await file_ref.get_file()
    data = bytes(await telegram_file.download_as_bytearray())
    return replace(event, image=data, image_type=media_type)
