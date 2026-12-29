from __future__ import annotations

from enum import StrEnum
from typing import Literal


class MediaType(StrEnum):
    """WhatsApp media categories accepted by public send and filter APIs."""

    IMAGE = "image"
    VIDEO = "video"
    AUDIO = "audio"
    PTT = "ptt"
    DOCUMENT = "document"
    STICKER = "sticker"


MediaTypeLiteral = Literal["image", "video", "audio", "ptt", "document", "sticker"]
MediaTypeLike = MediaType | MediaTypeLiteral

_MEDIA_BY_VALUE: dict[str, MediaType] = {member.value: member for member in MediaType}


class MimeType(StrEnum):
    """Common MIME strings. Any other string is just as valid for ``mime_type``."""

    IMAGE_JPEG = "image/jpeg"
    IMAGE_WEBP = "image/webp"
    VIDEO_MP4 = "video/mp4"
    AUDIO_OGG = "audio/ogg"
    AUDIO_OGG_OPUS = "audio/ogg; codecs=opus"
    APPLICATION_PDF = "application/pdf"
    APPLICATION_OCTET_STREAM = "application/octet-stream"


MimeTypeLiteral = Literal[
    "image/jpeg",
    "image/webp",
    "video/mp4",
    "audio/ogg",
    "audio/ogg; codecs=opus",
    "application/pdf",
    "application/octet-stream",
]
# MIME types are open-ended, so ``str`` stays in the alias; the literals are editor hints.
MimeTypeLike = MimeType | MimeTypeLiteral | str


class ReceiptType(StrEnum):
    """Receipt types you can send. Retry receipts are built separately."""

    DELIVERY = "delivery"
    READ = "read"


ReceiptTypeLiteral = Literal["delivery", "read"]
# No ``str`` here: any other value is rejected when the receipt is built.
ReceiptTypeLike = ReceiptType | ReceiptTypeLiteral


def normalize_media_type(value: str) -> MediaType | str:
    """Return the matching ``MediaType`` for known wire strings, leaving unknown values intact."""
    if isinstance(value, MediaType):
        return value
    return _MEDIA_BY_VALUE.get(value, value)


__all__ = [
    "MediaType",
    "MediaTypeLike",
    "MediaTypeLiteral",
    "MimeType",
    "MimeTypeLike",
    "MimeTypeLiteral",
    "ReceiptType",
    "ReceiptTypeLike",
    "ReceiptTypeLiteral",
    "normalize_media_type",
]
