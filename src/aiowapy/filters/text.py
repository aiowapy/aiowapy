from __future__ import annotations

import re

from aiowapy.events import AnyEvent
from aiowapy.filters.base import Filter, _All, _Predicate


class TextFilter(Filter):
    """Matches events that carry text, optionally constrained by substring or prefix."""

    def __call__(self, event: AnyEvent) -> bool:
        text = getattr(event, "text", None)
        return isinstance(text, str) and bool(text)

    def contains(self, fragment: str) -> Filter:
        return _All(self, _Predicate(lambda event: fragment in (getattr(event, "text", "") or "")))

    def startswith(self, prefix: str) -> Filter:
        return _All(
            self, _Predicate(lambda event: (getattr(event, "text", "") or "").startswith(prefix))
        )

    def endswith(self, suffix: str) -> Filter:
        return _All(
            self, _Predicate(lambda event: (getattr(event, "text", "") or "").endswith(suffix))
        )

    def equals(self, expected: str) -> Filter:
        return _All(self, _Predicate(lambda event: getattr(event, "text", None) == expected))

    def matches(self, pattern: str | re.Pattern[str]) -> Filter:
        compiled = re.compile(pattern)
        return _All(
            self,
            _Predicate(lambda event: compiled.search(getattr(event, "text", "") or "") is not None),
        )
