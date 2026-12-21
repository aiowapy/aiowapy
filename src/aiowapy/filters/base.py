from __future__ import annotations

from collections.abc import Callable

from aiowapy.events import AnyEvent, MessageEvent


class Filter:
    """Predicate over an event, combinable with `&`, `|` and `~`."""

    def __call__(self, event: AnyEvent) -> bool:  # pragma: no cover - abstract
        raise NotImplementedError

    def __and__(self, other: Filter) -> Filter:
        return _All(self, other)

    def __or__(self, other: Filter) -> Filter:
        return _AnyOf(self, other)

    def __invert__(self) -> Filter:
        return _Not(self)


class _All(Filter):
    def __init__(self, *filters: Filter) -> None:
        self._filters = filters

    def __call__(self, event: AnyEvent) -> bool:
        return all(item(event) for item in self._filters)


class _AnyOf(Filter):
    def __init__(self, *filters: Filter) -> None:
        self._filters = filters

    def __call__(self, event: AnyEvent) -> bool:
        return any(item(event) for item in self._filters)


class _Not(Filter):
    def __init__(self, inner: Filter) -> None:
        self._inner = inner

    def __call__(self, event: AnyEvent) -> bool:
        return not self._inner(event)


class _Field(Filter):
    def __init__(self, name: str, expected: object) -> None:
        self._name = name
        self._expected = expected

    def __call__(self, event: AnyEvent) -> bool:
        return bool(getattr(event, self._name, None) == self._expected)


class _Predicate(Filter):
    def __init__(self, predicate: Callable[[AnyEvent], bool]) -> None:
        self._predicate = predicate

    def __call__(self, event: AnyEvent) -> bool:
        return self._predicate(event)


class _ChatDomainFilter(Filter):
    """Matches MessageEvent.chat_jid against allowed WhatsApp JID domains."""

    def __init__(self, *domains: str) -> None:
        self._domains = domains

    def __call__(self, event: AnyEvent) -> bool:
        if not isinstance(event, MessageEvent):
            return False
        chat_jid = event.chat_jid
        return isinstance(chat_jid, str) and any(chat_jid.endswith(d) for d in self._domains)
