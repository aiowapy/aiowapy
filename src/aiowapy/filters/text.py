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

    def regexp(self, pattern: str | re.Pattern[str]) -> Filter:
        """Match non-empty text with ``re.search`` using a compiled or string pattern.

        Compiles string patterns once during filter construction so invalid
        expressions raise ``re.error`` at registration time. Compiled flags are
        preserved as given.

        Example::

            @client.router.message(F.text.regexp(re.compile(r"order\\s+#\\d+", re.IGNORECASE)))
            async def on_order(event: MessageEvent) -> None:
                ...
        """
        compiled = pattern if isinstance(pattern, re.Pattern) else re.compile(pattern)
        return _All(
            self,
            _Predicate(lambda event: compiled.search(getattr(event, "text", "") or "") is not None),
        )
