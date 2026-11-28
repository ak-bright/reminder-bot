"""Photo -> tasks (M7): a whiteboard, timetable or assignment sheet, read by Claude Sonnet.

Like the parser, it uses structured outputs, so the answer is validated against
our pydantic schema (PhotoTasks). The user always confirms before anything is saved.
"""

import base64
from datetime import datetime
from typing import Protocol

import anthropic

from reminderbot.ai.parser import clean_items
from reminderbot.ai.prompts import VISION_SYSTEM, vision_user_text
from reminderbot.ai.schemas import ParsedItem, PhotoTasks
from reminderbot.logging_setup import get_logger

log = get_logger(__name__)

# The image types the API accepts, and its size limit for one image.
IMAGE_TYPES = {"image/jpeg", "image/png", "image/gif", "image/webp"}
MAX_IMAGE_BYTES = 5 * 1024 * 1024


class VisionError(Exception):
    """No usable answer (network, API error, cut off, ...)."""


class VisionRefused(VisionError):
    """The model declined to read this photo."""


class PhotoReader(Protocol):
    async def read(
        self, image: bytes, media_type: str, caption: str, now_local: datetime, timezone: str
    ) -> list[ParsedItem]: ...


class ClaudeVision:
    def __init__(self, client: anthropic.AsyncAnthropic, model: str, max_output_tokens: int):
        self._client = client
        self._model = model
        self._max_output_tokens = max_output_tokens

    async def read(
        self, image: bytes, media_type: str, caption: str, now_local: datetime, timezone: str
    ) -> list[ParsedItem]:
        if media_type not in IMAGE_TYPES or len(image) > MAX_IMAGE_BYTES:
            raise VisionError("unsupported image")
        content = [
            {
                "type": "image",
                "source": {
                    "type": "base64",
                    "media_type": media_type,
                    "data": base64.standard_b64encode(image).decode("ascii"),
                },
            },
            {"type": "text", "text": vision_user_text(caption, now_local, timezone)},
        ]
        try:
            response = await self._client.messages.parse(
                model=self._model,
                # A full timetable is a long list, so allow more than a chat answer.
                max_tokens=max(self._max_output_tokens, 4096),
                system=VISION_SYSTEM,
                messages=[{"role": "user", "content": content}],
                output_format=PhotoTasks,
                # Reading handwriting needs a bit more care than parsing a typed line.
                output_config={"effort": "medium"},
            )
        except anthropic.APIConnectionError as error:
            raise VisionError("could not reach the API") from error
        except anthropic.APIStatusError as error:
            log.warning("ai_error", purpose="vision", status=error.status_code)
            raise VisionError(f"API error {error.status_code}") from error
        except anthropic.AnthropicError as error:
            raise VisionError("unusable answer") from error

        log.info(
            "ai_usage",
            purpose="vision",
            model=self._model,
            input_tokens=response.usage.input_tokens,
            output_tokens=response.usage.output_tokens,
            stop_reason=response.stop_reason,
        )
        if response.stop_reason == "refusal":
            raise VisionRefused()
        parsed = response.parsed_output
        if response.stop_reason != "end_turn" or parsed is None:
            raise VisionError(f"no answer (stop_reason={response.stop_reason})")
        return clean_items([item for item in parsed.items if item.title.strip()])
