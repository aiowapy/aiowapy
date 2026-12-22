from __future__ import annotations

import inspect
import logging
from collections.abc import Awaitable, Callable
from typing import Any

from aiowapy.events import AnyEvent, MessageEvent
from aiowapy.filters import F, Filter, TextFilter

__all__ = ["F", "Filter", "Router", "TextFilter"]

logger = logging.getLogger("aiowapy")

Handler = Callable[[Any], Awaitable[None] | None]


class Router:
    """Event handlers with optional filters, dispatched in registration order."""

    def __init__(self) -> None:
        self._handlers: list[tuple[type, tuple[Filter, ...], Handler]] = []
        self.on_error: Callable[[BaseException, AnyEvent], None] | None = None

    def on(self, event_type: type, *filters: Filter) -> Callable[[Handler], Handler]:
        def register(handler: Handler) -> Handler:
            self._handlers.append((event_type, filters, handler))
            return handler

        return register

    def message(self, *filters: Filter) -> Callable[[Handler], Handler]:
        return self.on(MessageEvent, *filters)

    def remove(self, handler: Handler) -> None:
        self._handlers = [item for item in self._handlers if item[2] != handler]

    async def dispatch(self, event: AnyEvent) -> int:
        """Call every matching handler; returns how many ran."""
        called = 0
        for event_type, filters, handler in list(self._handlers):
            if not isinstance(event, event_type):
                continue
            try:
                if not all(item(event) for item in filters):
                    continue
            except Exception as exc:  # a broken filter must not swallow the event
                self._report(exc, event)
                continue
            called += 1
            try:
                result = handler(event)
                if inspect.isawaitable(result):
                    await result
            except Exception as exc:
                self._report(exc, event)
        return called

    def _report(self, exc: BaseException, event: AnyEvent) -> None:
        if self.on_error is not None:
            try:
                self.on_error(exc, event)
            except Exception as hook_error:
                # Either exception's message may include the event payload.
                logger.error(
                    "on_error raised %s while reporting %s for %s",
                    type(hook_error).__name__,
                    type(exc).__name__,
                    type(event).__name__,
                )
        else:
            logger.exception("handler failed for %s", type(event).__name__, exc_info=exc)
