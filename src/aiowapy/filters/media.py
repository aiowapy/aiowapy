from __future__ import annotations

from aiowapy.events import AnyEvent
from aiowapy.filters.base import Filter


class _MediaFilter(Filter):
    def __init__(self, media_type: str | None) -> None:
        self._media_type = media_type

    def __call__(self, event: AnyEvent) -> bool:
        media = getattr(event, "media", None)
        if media is None:
            return False
        return self._media_type is None or media.media_type == self._media_type
