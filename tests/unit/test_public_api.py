from __future__ import annotations

import aiowapy
import aiowapy.events

EVENT_NAMES = (
    "ChatStateEvent",
    "ConnectedEvent",
    "DisconnectedEvent",
    "EditEvent",
    "HistorySyncEvent",
    "MessageEvent",
    "NotificationEvent",
    "PresenceEvent",
    "ReceiptEvent",
    "ReactionEvent",
    "RevokeEvent",
)


def test_event_exports_are_the_events_module_objects() -> None:
    for name in EVENT_NAMES:
        exported = getattr(aiowapy, name)
        source = getattr(aiowapy.events, name)
        assert exported is source
        assert aiowapy.__all__.count(name) == 1


def test_all_exports_resolve_to_package_attributes() -> None:
    for name in aiowapy.__all__:
        assert getattr(aiowapy, name) is not None


def test_filter_exports_are_the_filters_module_objects() -> None:
    import aiowapy.filters
    import aiowapy.filters.base
    import aiowapy.filters.text
    import aiowapy.router

    assert aiowapy.F is aiowapy.router.F
    assert aiowapy.router.F is aiowapy.filters.F
    assert aiowapy.router.Filter is aiowapy.filters.Filter
    assert aiowapy.filters.Filter is aiowapy.filters.base.Filter
    assert aiowapy.router.TextFilter is aiowapy.filters.TextFilter
    assert aiowapy.filters.TextFilter is aiowapy.filters.text.TextFilter
