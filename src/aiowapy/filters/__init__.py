"""Event filters: `F` shortcuts and the predicate base class.

The package depends only on `aiowapy.events` and `aiowapy.models`, so filters
can be imported without a client, store or protocol layer.
"""

from __future__ import annotations

from collections.abc import Callable

from aiowapy.events import AnyEvent
from aiowapy.filters.base import Filter, _ChatDomainFilter, _Field, _Predicate
from aiowapy.filters.media import _MediaFilter
from aiowapy.filters.text import TextFilter
from aiowapy.models import (
    MEDIA_AUDIO,
    MEDIA_DOCUMENT,
    MEDIA_IMAGE,
    MEDIA_PTT,
    MEDIA_STICKER,
    MEDIA_VIDEO,
)

__all__ = ["F", "Filter", "TextFilter"]


class F:
    """Ready-made filters, in the style of a bot framework's `F` namespace.

    Direction shortcuts need no parentheses, e.g. `F.incoming & F.text`
    matches a text message that did not come from this account, while
    `F.outgoing` matches one that did.

    Chat-type shortcuts (`F.group`, `F.private`) inspect `MessageEvent.chat_jid`,
    never `sender_jid`, so a message sent by a private user inside a group matches
    only `F.group`. `F.private` matches `@s.whatsapp.net` and `@lid` chats directly
    rather than negating `F.group`, so unknown domains, broadcasts/status updates,
    and non-message events match neither.

    Media shortcuts (`F.photo`, `F.video`, `F.audio`, `F.voice`, `F.document`,
    `F.sticker`) need no parentheses and match `MessageEvent.media.media_type`,
    with `F.voice` matching only push-to-talk audio.
    """

    text = TextFilter()
    photo = _MediaFilter(MEDIA_IMAGE)
    video = _MediaFilter(MEDIA_VIDEO)
    audio = _MediaFilter(MEDIA_AUDIO)
    voice = _MediaFilter(MEDIA_PTT)
    document = _MediaFilter(MEDIA_DOCUMENT)
    sticker = _MediaFilter(MEDIA_STICKER)
    incoming = _Field("from_me", False)
    outgoing = _Field("from_me", True)
    group = _ChatDomainFilter("@g.us")
    private = _ChatDomainFilter("@s.whatsapp.net", "@lid")

    @staticmethod
    def chat(jid: str) -> Filter:
        return _Field("chat_jid", jid)

    @staticmethod
    def sender(jid: str) -> Filter:
        return _Field("sender_jid", jid)

    @staticmethod
    def message_id(message_id: str) -> Filter:
        return _Field("message_id", message_id)

    @staticmethod
    def from_me(value: bool = True) -> Filter:
        return _Field("from_me", value)

    @staticmethod
    def media(media_type: str | None = None) -> Filter:
        return _MediaFilter(media_type)

    @staticmethod
    def custom(predicate: Callable[[AnyEvent], bool]) -> Filter:
        return _Predicate(predicate)
