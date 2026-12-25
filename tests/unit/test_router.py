from __future__ import annotations

import asyncio
import re
from collections.abc import Callable

import pytest

from aiowapy.events import AnyEvent, MessageEvent, ReceiptEvent
from aiowapy.router import F, Filter, Router


def message(text: str | None = None, **kwargs: object) -> MessageEvent:
    return MessageEvent(
        chat_jid=str(kwargs.get("chat_jid", "1@s.whatsapp.net")),
        sender_jid=str(kwargs.get("sender_jid", "1@s.whatsapp.net")),
        message_id=str(kwargs.get("message_id", "M1")),
        text=text,
    )


async def test_handler_receives_matching_event() -> None:
    router = Router()
    seen: list[str] = []

    @router.message()
    async def handler(event: MessageEvent) -> None:
        seen.append(event.text or "")

    assert await router.dispatch(message("hello")) == 1
    assert seen == ["hello"]


async def test_text_filter_rejects_other_events() -> None:
    router = Router()
    seen: list[str] = []

    @router.message(F.text.contains("ping"))
    def handler(event: MessageEvent) -> None:
        seen.append(event.text or "")

    assert await router.dispatch(message("pong")) == 0
    assert seen == []


async def test_text_filter_equals_and_endswith() -> None:
    equals_filter = F.text.equals("ping")
    endswith_filter = F.text.endswith(".pdf")

    receipt = ReceiptEvent(
        chat_jid="1@s", sender_jid="1@s", message_ids=("M1",), receipt_type="delivered"
    )

    assert equals_filter(message("ping")) is True
    assert equals_filter(message("ping!")) is False
    assert equals_filter(message("a ping")) is False
    assert equals_filter(message(None)) is False
    assert equals_filter(receipt) is False

    assert endswith_filter(message("report.pdf")) is True
    assert endswith_filter(message("report.pdf.bak")) is False
    assert endswith_filter(message("pdf")) is False
    assert endswith_filter(message(None)) is False
    assert endswith_filter(receipt) is False

    router = Router()
    matched: list[tuple[str, str]] = []

    @router.message(F.text.equals("ping"))
    async def on_exact(event: MessageEvent) -> None:
        matched.append(("equals", event.text or ""))

    @router.message(F.text.endswith(".pdf"))
    async def on_suffix(event: MessageEvent) -> None:
        matched.append(("endswith", event.text or ""))

    assert await router.dispatch(message("ping")) == 1
    assert await router.dispatch(message("ping pong")) == 0
    assert await router.dispatch(message("report.pdf")) == 1
    assert await router.dispatch(message("report.pdf.bak")) == 0
    assert await router.dispatch(message(None)) == 0
    assert await router.dispatch(receipt) == 0
    assert matched == [("equals", "ping"), ("endswith", "report.pdf")]


async def test_text_filter_regexp() -> None:
    substring = F.text.regexp(r"order #\d+")
    anchored = F.text.regexp(r"^/buy\s+\w+$")
    insensitive = F.text.regexp(re.compile(r"urgent", re.IGNORECASE))
    receipt = ReceiptEvent(
        chat_jid="1@s", sender_jid="1@s", message_ids=("M1",), receipt_type="delivered"
    )

    # Positive substring matching via search (not fullmatch).
    assert substring(message("please check order #42 today")) is True
    assert substring(message("no order number here")) is False

    # Anchored expression.
    assert anchored(message("/buy apples")) is True
    assert anchored(message("hey /buy apples")) is False
    assert anchored(message("/buy apples now")) is False

    # Compiled pattern preserves flags.
    assert insensitive(message("URGENT issue")) is True
    assert insensitive(message("Urgent: help")) is True
    assert insensitive(message("routine update")) is False

    # Missing/empty text and non-message events do not match.
    for event in (message(None), message(""), receipt):
        assert substring(event) is False
        assert anchored(event) is False
        assert insensitive(event) is False

    # Invalid patterns fail eagerly at registration time.
    router = Router()
    with pytest.raises(re.error):

        @router.message(F.text.regexp("[unclosed"))
        async def bad(event: MessageEvent) -> None:  # pragma: no cover
            pass

    # Composition with &, |, and ~.
    combined = insensitive & ~substring
    assert combined(message("URGENT outage")) is True
    assert combined(message("URGENT order #99")) is False
    assert (substring | anchored)(message("/buy tea")) is True
    assert (substring | anchored)(message("hello")) is False

    seen: list[str] = []

    @router.message(insensitive & F.incoming)
    async def on_urgent(event: MessageEvent) -> None:
        seen.append(event.text or "")

    assert await router.dispatch(message("URGENT ping")) == 1
    assert await router.dispatch(message("normal ping")) == 0
    assert seen == ["URGENT ping"]


def test_direction_shortcuts() -> None:
    incoming = MessageEvent(chat_jid="1@s", sender_jid="1@s", message_id="M1", from_me=False)
    outgoing = MessageEvent(chat_jid="1@s", sender_jid="1@s", message_id="M2", from_me=True)
    receipt = ReceiptEvent(
        chat_jid="1@s", sender_jid="1@s", message_ids=("M1",), receipt_type="delivered"
    )

    assert F.incoming(incoming) is True
    assert F.incoming(outgoing) is False
    assert F.outgoing(outgoing) is True
    assert F.outgoing(incoming) is False
    # An event without from_me matches neither direction.
    assert F.incoming(receipt) is False
    assert F.outgoing(receipt) is False

    incoming_text = MessageEvent(
        chat_jid="1@s", sender_jid="1@s", message_id="M3", text="hi", from_me=False
    )
    outgoing_text = MessageEvent(
        chat_jid="1@s", sender_jid="1@s", message_id="M4", text="hi", from_me=True
    )
    assert (F.incoming & F.text)(incoming_text) is True
    assert (F.incoming & F.text)(outgoing_text) is False
    assert (F.outgoing & F.text)(outgoing_text) is True
    assert (F.outgoing & F.text)(incoming_text) is False


def test_chat_type_shortcuts() -> None:
    group_from_private_sender = MessageEvent(
        chat_jid="123456@g.us",
        sender_jid="15551234567@s.whatsapp.net",
        message_id="M1",
        text="hello group",
    )
    private_pn = MessageEvent(
        chat_jid="15551234567@s.whatsapp.net",
        sender_jid="15551234567@s.whatsapp.net",
        message_id="M2",
        text="hello dm",
    )
    private_lid = MessageEvent(
        chat_jid="99887766@lid",
        sender_jid="99887766@lid",
        message_id="M3",
        text="hello lid",
    )
    group_no_text = MessageEvent(
        chat_jid="123456@g.us",
        sender_jid="15551234567@s.whatsapp.net",
        message_id="M4",
        text=None,
    )
    broadcast = MessageEvent(
        chat_jid="status@broadcast",
        sender_jid="15551234567@s.whatsapp.net",
        message_id="M5",
        text="status update",
    )
    unknown_domain = MessageEvent(
        chat_jid="12345@newsletter",
        sender_jid="12345@newsletter",
        message_id="M6",
        text="channel post",
    )
    receipt = ReceiptEvent(
        chat_jid="123456@g.us",
        sender_jid="15551234567@s.whatsapp.net",
        message_ids=("M1",),
        receipt_type="delivered",
    )
    private_receipt = ReceiptEvent(
        chat_jid="15551234567@s.whatsapp.net",
        sender_jid="15551234567@s.whatsapp.net",
        message_ids=("M2",),
        receipt_type="delivered",
    )

    # Group matches @g.us on chat_jid even when sender_jid is a private JID.
    assert F.group(group_from_private_sender) is True
    assert F.private(group_from_private_sender) is False

    # Private matches both @s.whatsapp.net and @lid on chat_jid.
    assert F.private(private_pn) is True
    assert F.group(private_pn) is False
    assert F.private(private_lid) is True
    assert F.group(private_lid) is False

    # Broadcasts, unknown domains, and non-message events match neither.
    for event in (broadcast, unknown_domain, receipt, private_receipt):
        assert F.group(event) is False
        assert F.private(event) is False

    # Composes cleanly with F.text.
    assert (F.group & F.text)(group_from_private_sender) is True
    assert (F.group & F.text)(group_no_text) is False
    assert (F.group & F.text)(private_pn) is False
    assert (F.private & F.text)(private_pn) is True
    assert (F.private & F.text)(private_lid) is True
    assert (F.private & F.text)(group_from_private_sender) is False
    assert (F.private & F.text)(broadcast) is False


def test_chat_in_and_sender_in_match_exact_jids() -> None:
    group, alice, bob = "120363@g.us", "1@s.whatsapp.net", "2@s.whatsapp.net"
    alice_in_group = message("hi", chat_jid=group, sender_jid=alice)
    bob_in_private = message("hi", chat_jid=bob, sender_jid=bob)

    # Any of the given JIDs matches, and each filter reads only its own field.
    assert F.chat_in(group, bob)(alice_in_group) is True
    assert F.chat_in(group, bob)(bob_in_private) is True
    assert F.chat_in(alice)(alice_in_group) is False
    assert F.sender_in(alice, bob)(alice_in_group) is True
    assert F.sender_in(alice, bob)(bob_in_private) is True
    assert F.sender_in(group)(alice_in_group) is False

    # JIDs are compared whole: no prefix, device or domain matching.
    for other in ("1", "11@s.whatsapp.net", "1:2@s.whatsapp.net", "1@lid"):
        assert F.sender_in(other)(alice_in_group) is False

    # Composes with other filters.
    assert (F.chat_in(group, bob) & F.sender_in(alice))(alice_in_group) is True
    assert (F.chat_in(group, bob) & F.sender_in(alice))(bob_in_private) is False
    assert (~F.sender_in(alice))(bob_in_private) is True


def test_chat_in_and_sender_in_accept_flat_iterables() -> None:
    group, alice, bob = "120363@g.us", "1@s.whatsapp.net", "2@s.whatsapp.net"
    alice_in_group = message("hi", chat_jid=group, sender_jid=alice)
    bob_in_private = message("hi", chat_jid=bob, sender_jid=bob)

    for collection in ([group, bob], (group, bob), {group, bob}, frozenset({group, bob})):
        assert F.chat_in(collection)(alice_in_group) is True
        assert F.chat_in(collection)(bob_in_private) is True
    for collection in ([alice, bob], (alice, bob), {alice, bob}, frozenset({alice, bob})):
        assert F.sender_in(collection)(alice_in_group) is True
        assert F.sender_in(collection)(bob_in_private) is True

    generated = (jid for jid in (alice, bob))
    assert F.sender_in(generated)(alice_in_group) is True

    # Mixed positional JIDs and iterables are flattened one level.
    assert F.chat_in([group], bob)(bob_in_private) is True
    assert (F.chat_in([group], bob) & F.sender_in([alice]))(alice_in_group) is True
    assert (F.chat_in([group], bob) & F.sender_in([alice]))(bob_in_private) is False


def test_chat_in_and_sender_in_match_only_messages() -> None:
    jid = "1@s.whatsapp.net"
    receipt = ReceiptEvent(
        chat_jid=jid, sender_jid=jid, message_ids=("M1",), receipt_type="delivered"
    )

    assert F.chat_in(jid)(receipt) is False
    assert F.sender_in(jid)(receipt) is False


@pytest.mark.parametrize("build", [F.chat_in, F.sender_in])
def test_chat_in_and_sender_in_validate_jids(build: Callable[..., Filter]) -> None:
    jid = "1@s.whatsapp.net"

    with pytest.raises(ValueError, match="at least one JID"):
        build()
    for empty in ([], (), set(), iter(())):
        with pytest.raises(ValueError, match="at least one JID"):
            build(empty)
    for jids in (("",), [""], (jid, ""), [jid, ""]):
        with pytest.raises(ValueError, match="must not be empty"):
            build(jids)

    for value in ([1], (None,), ["ok", 2]):
        with pytest.raises(TypeError, match="JIDs must be strings"):
            build(value)
    with pytest.raises(TypeError, match="JIDs must be strings or iterables"):
        build(None)
    for nested in ([[jid]], [("a", "b")], {("a", "b")}, [jid, ["nested"]]):
        with pytest.raises(TypeError, match="nested JID collections"):
            build(nested)


async def test_filters_combine() -> None:
    router = Router()
    seen: list[str] = []

    @router.message(F.text & F.chat("2@s.whatsapp.net"))
    async def handler(event: MessageEvent) -> None:
        seen.append(event.text or "")

    await router.dispatch(message("hi", chat_jid="1@s.whatsapp.net"))
    await router.dispatch(message("hi", chat_jid="2@s.whatsapp.net"))
    assert seen == ["hi"]


async def test_negation_and_or() -> None:
    router = Router()
    seen: list[str] = []

    @router.message(F.text.startswith("/") | F.sender("admin@s.whatsapp.net"))
    async def handler(event: MessageEvent) -> None:
        seen.append(event.text or "")

    await router.dispatch(message("/start"))
    await router.dispatch(message("hello", sender_jid="admin@s.whatsapp.net"))
    await router.dispatch(message("hello"))
    assert seen == ["/start", "hello"]

    router2 = Router()
    not_admin: list[str] = []

    @router2.message(~F.sender("admin@s.whatsapp.net"))
    async def other(event: MessageEvent) -> None:
        not_admin.append(event.text or "")

    await router2.dispatch(message("x", sender_jid="admin@s.whatsapp.net"))
    await router2.dispatch(message("y"))
    assert not_admin == ["y"]


def test_composed_filters_short_circuit() -> None:
    event = message("hi")

    def make_recorder(calls: list[str], name: str, result: bool):
        def predicate(_event: object) -> bool:
            calls.append(name)
            return result

        return F.custom(predicate)

    # False AND right -> short-circuits, skipping right.
    calls: list[str] = []
    assert (make_recorder(calls, "left", False) & make_recorder(calls, "right", True))(
        event
    ) is False
    assert calls == ["left"]

    # True AND right -> evaluates both in order.
    calls = []
    assert (make_recorder(calls, "left", True) & make_recorder(calls, "right", True))(event) is True
    assert calls == ["left", "right"]

    calls = []
    assert (make_recorder(calls, "left", True) & make_recorder(calls, "right", False))(
        event
    ) is False
    assert calls == ["left", "right"]

    # True OR right -> short-circuits, skipping right.
    calls = []
    assert (make_recorder(calls, "left", True) | make_recorder(calls, "right", False))(
        event
    ) is True
    assert calls == ["left"]

    # False OR right -> evaluates both in order.
    calls = []
    assert (make_recorder(calls, "left", False) | make_recorder(calls, "right", True))(
        event
    ) is True
    assert calls == ["left", "right"]

    calls = []
    assert (make_recorder(calls, "left", False) | make_recorder(calls, "right", False))(
        event
    ) is False
    assert calls == ["left", "right"]


async def test_event_type_is_respected() -> None:
    router = Router()
    seen: list[str] = []

    @router.on(ReceiptEvent)
    async def receipts(event: ReceiptEvent) -> None:
        seen.append("receipt")

    @router.message()
    async def messages(event: MessageEvent) -> None:
        seen.append("message")

    await router.dispatch(message("hi"))
    await router.dispatch(
        ReceiptEvent(
            chat_jid="1@s", sender_jid="1@s", message_ids=("M1",), receipt_type="delivered"
        )
    )
    assert seen == ["message", "receipt"]


async def test_failing_handler_does_not_stop_the_rest() -> None:
    router = Router()
    errors: list[BaseException] = []
    seen: list[str] = []
    router.on_error = lambda exc, event: errors.append(exc)

    @router.on(ReceiptEvent)
    async def broken(event: ReceiptEvent) -> None:
        raise RuntimeError("boom")

    @router.on(ReceiptEvent)
    async def healthy(event: ReceiptEvent) -> None:
        seen.append("ok")

    receipt = ReceiptEvent(
        chat_jid="1@s", sender_jid="1@s", message_ids=("M1",), receipt_type="delivered"
    )
    assert await router.dispatch(receipt) == 2
    assert seen == ["ok"]
    assert len(errors) == 1


async def test_message_first_match_stops_after_first_matching_handler() -> None:
    router = Router()
    seen: list[str] = []

    @router.message(F.text.startswith("/start"))
    async def on_start(event: MessageEvent) -> None:
        seen.append("start")

    @router.on(MessageEvent, F.text)
    async def on_any_text(event: MessageEvent) -> None:
        seen.append("text")

    assert await router.dispatch(message("/start")) == 1
    assert seen == ["start"]

    seen.clear()
    assert await router.dispatch(message("hello")) == 1
    assert seen == ["text"]

    seen.clear()
    assert await router.dispatch(message(None)) == 0
    assert seen == []


async def test_message_on_registration_uses_first_match() -> None:
    router = Router()
    seen: list[str] = []

    @router.on(MessageEvent, F.text)
    async def first(event: MessageEvent) -> None:
        seen.append("first")

    @router.message()
    async def second(event: MessageEvent) -> None:
        seen.append("second")

    assert await router.dispatch(message("hi")) == 1
    assert seen == ["first"]


async def test_message_catch_all_ordering() -> None:
    # Catch-all registered first shadows more specific handlers registered after it.
    shadowing = Router()
    seen: list[str] = []

    @shadowing.message()
    async def catch_all(event: MessageEvent) -> None:
        seen.append("catch_all")

    @shadowing.message(F.text.equals("/cancel"))
    async def specific(event: MessageEvent) -> None:
        seen.append("specific")

    assert await shadowing.dispatch(message("/cancel")) == 1
    assert seen == ["catch_all"]

    # Registering specific handlers before the catch-all dispatches the specific one.
    ordered = Router()
    seen = []

    @ordered.message(F.text.equals("/cancel"))
    async def cancel(event: MessageEvent) -> None:
        seen.append("cancel")

    @ordered.message()
    async def fallback(event: MessageEvent) -> None:
        seen.append("fallback")

    assert await ordered.dispatch(message("/cancel")) == 1
    assert await ordered.dispatch(message("other")) == 1
    assert seen == ["cancel", "fallback"]


async def test_message_filter_failure_continues_search() -> None:
    router = Router()
    errors: list[BaseException] = []
    seen: list[str] = []
    router.on_error = lambda exc, event: errors.append(exc)

    def broken_filter(event: AnyEvent) -> bool:
        raise ValueError("bad filter")

    @router.message(F.custom(broken_filter))
    async def skipped(event: MessageEvent) -> None:  # pragma: no cover
        seen.append("skipped")

    @router.message(F.text)
    async def fallback(event: MessageEvent) -> None:
        seen.append(event.text or "")

    assert await router.dispatch(message("hi")) == 1
    assert seen == ["hi"]
    assert len(errors) == 1
    assert isinstance(errors[0], ValueError)


async def test_message_handler_failure_stops_without_trying_next_handler() -> None:
    router = Router()
    errors: list[BaseException] = []
    seen: list[str] = []
    router.on_error = lambda exc, event: errors.append(exc)

    @router.message(F.text)
    async def broken(event: MessageEvent) -> None:
        seen.append("broken")
        raise RuntimeError("boom")

    @router.message()
    async def fallback(event: MessageEvent) -> None:  # pragma: no cover
        seen.append("fallback")

    assert await router.dispatch(message("hi")) == 1
    assert seen == ["broken"]
    assert len(errors) == 1
    assert isinstance(errors[0], RuntimeError)


async def test_message_handler_cancellation_propagates() -> None:
    router = Router()
    seen: list[str] = []

    @router.message()
    async def cancelled(event: MessageEvent) -> None:
        raise asyncio.CancelledError

    @router.message()
    async def fallback(event: MessageEvent) -> None:  # pragma: no cover
        seen.append("fallback")

    with pytest.raises(asyncio.CancelledError):
        await router.dispatch(message("hi"))
    assert seen == []


async def test_non_message_events_preserve_fan_out() -> None:
    router = Router()
    seen: list[str] = []

    @router.on(ReceiptEvent)
    async def first(event: ReceiptEvent) -> None:
        seen.append("first")

    @router.on(ReceiptEvent)
    async def second(event: ReceiptEvent) -> None:
        seen.append("second")

    receipt = ReceiptEvent(
        chat_jid="1@s", sender_jid="1@s", message_ids=("M1",), receipt_type="delivered"
    )
    assert await router.dispatch(receipt) == 2
    assert seen == ["first", "second"]


async def test_media_filter() -> None:
    from aiowapy.protocol.media import MediaInfo

    router = Router()
    seen: list[str] = []

    @router.message(F.media())
    async def handler(event: MessageEvent) -> None:
        seen.append(event.media.media_type if event.media else "none")

    image = MediaInfo(
        media_type="image",
        mime_type="image/jpeg",
        url="https://x",
        direct_path="/d",
        media_key=b"k" * 32,
        file_sha256=b"a" * 32,
        file_enc_sha256=b"b" * 32,
        file_length=10,
    )
    await router.dispatch(
        MessageEvent(chat_jid="1@s", sender_jid="1@s", message_id="1", media=image)
    )
    await router.dispatch(message("text only"))
    assert seen == ["image"]


async def test_media_shortcuts() -> None:
    from aiowapy.models import (
        MEDIA_AUDIO,
        MEDIA_DOCUMENT,
        MEDIA_IMAGE,
        MEDIA_PTT,
        MEDIA_STICKER,
        MEDIA_VIDEO,
        MediaInfo,
    )

    def media_event(media_type: str, **kwargs: object) -> MessageEvent:
        info = MediaInfo(
            media_type=media_type,
            mime_type="application/octet-stream",
            url="https://x",
            direct_path="/d",
            media_key=b"k" * 32,
            file_sha256=b"a" * 32,
            file_enc_sha256=b"b" * 32,
            file_length=10,
        )
        return MessageEvent(
            chat_jid=str(kwargs.get("chat_jid", "1@s.whatsapp.net")),
            sender_jid="1@s.whatsapp.net",
            message_id="M1",
            media=info,
            text=kwargs.get("text") if isinstance(kwargs.get("text"), str) else None,
        )

    shortcuts = {
        F.photo: MEDIA_IMAGE,
        F.video: MEDIA_VIDEO,
        F.audio: MEDIA_AUDIO,
        F.voice: MEDIA_PTT,
        F.document: MEDIA_DOCUMENT,
        F.sticker: MEDIA_STICKER,
    }
    all_types = list(shortcuts.values())
    text_only = message("plain text")
    receipt = ReceiptEvent(
        chat_jid="1@s.whatsapp.net",
        sender_jid="1@s.whatsapp.net",
        message_ids=("M1",),
        receipt_type="delivered",
    )

    for flt, expected in shortcuts.items():
        for media_type in all_types:
            assert flt(media_event(media_type)) is (media_type == expected)
        assert flt(text_only) is False
        assert flt(receipt) is False

    # Voice notes stay distinct from regular audio.
    assert F.voice(media_event(MEDIA_AUDIO)) is False
    assert F.audio(media_event(MEDIA_PTT)) is False

    # Composition with |, &, and ~.
    assert (F.photo | F.video)(media_event(MEDIA_IMAGE)) is True
    assert (F.photo | F.video)(media_event(MEDIA_VIDEO)) is True
    assert (F.photo | F.video)(media_event(MEDIA_STICKER)) is False
    assert (F.audio & ~F.voice)(media_event(MEDIA_AUDIO)) is True
    assert (F.audio & ~F.voice)(media_event(MEDIA_PTT)) is False
    assert (F.photo & F.text)(media_event(MEDIA_IMAGE, text="caption")) is True
    assert (F.photo & F.text)(media_event(MEDIA_IMAGE)) is False

    # F.media("image") continues working alongside shortcuts.
    assert F.media("image")(media_event(MEDIA_IMAGE)) is True
    assert F.media("image")(media_event(MEDIA_VIDEO)) is False

    router = Router()
    seen: list[str] = []

    @router.message(F.photo)
    async def on_photo(event: MessageEvent) -> None:
        seen.append("photo")

    @router.message(F.voice)
    async def on_voice(event: MessageEvent) -> None:
        seen.append("voice")

    assert await router.dispatch(media_event(MEDIA_IMAGE)) == 1
    assert await router.dispatch(media_event(MEDIA_PTT)) == 1
    assert await router.dispatch(media_event(MEDIA_AUDIO)) == 0
    assert seen == ["photo", "voice"]


async def test_remove_handler() -> None:
    router = Router()
    seen: list[str] = []

    @router.message()
    async def handler(event: MessageEvent) -> None:
        seen.append("x")

    router.remove(handler)
    assert await router.dispatch(message("hi")) == 0


async def test_custom_filter_and_message_id() -> None:
    router = Router()
    seen: list[str] = []

    @router.message(F.custom(lambda event: event.message_id == "M1"))
    async def handler(event: MessageEvent) -> None:
        seen.append(event.message_id)

    await router.dispatch(message("hi", message_id="M2"))
    await router.dispatch(message("hi", message_id="M1"))
    assert seen == ["M1"]


@pytest.mark.parametrize(("fail_filter", "expected"), [(True, 1), (False, 2)])
async def test_broken_error_hook_does_not_stop_dispatch(
    fail_filter: bool, expected: int, caplog: pytest.LogCaptureFixture
) -> None:
    router = Router()
    seen: list[ReceiptEvent] = []
    errors: list[BaseException] = []
    event = ReceiptEvent(
        chat_jid="1@s", sender_jid="1@s", message_ids=("private payload",), receipt_type="delivered"
    )

    def report(exc: BaseException, current: AnyEvent) -> None:
        errors.append(exc)
        raise ValueError(current)

    def predicate(current: AnyEvent) -> bool:
        if fail_filter:
            raise LookupError(current)
        return True

    router.on_error = report

    @router.on(ReceiptEvent, F.custom(predicate))
    async def broken(current: ReceiptEvent) -> None:
        raise RuntimeError(current)

    router.on(ReceiptEvent)(seen.append)
    assert await router.dispatch(event) == expected
    assert seen == [event]
    assert len(errors) == 1
    assert type(errors[0]) is (LookupError if fail_filter else RuntimeError)
    assert type(errors[0]).__name__ in caplog.text
    assert "ValueError" in caplog.text
    assert "on_error" in caplog.text
    assert "private payload" not in caplog.text


@pytest.mark.parametrize(("fail_filter", "expect_second"), [(True, True), (False, False)])
async def test_message_broken_error_hook_respects_first_match(
    fail_filter: bool, expect_second: bool, caplog: pytest.LogCaptureFixture
) -> None:
    router = Router()
    seen: list[MessageEvent] = []
    errors: list[BaseException] = []
    event = message("private payload")

    def report(exc: BaseException, current: AnyEvent) -> None:
        errors.append(exc)
        raise ValueError(current)

    def predicate(current: AnyEvent) -> bool:
        if fail_filter:
            raise LookupError(current)
        return True

    router.on_error = report

    @router.message(F.custom(predicate))
    async def broken(current: MessageEvent) -> None:
        raise RuntimeError(current)

    router.message()(seen.append)
    assert await router.dispatch(event) == 1
    assert seen == ([event] if expect_second else [])
    assert len(errors) == 1
    assert type(errors[0]) is (LookupError if fail_filter else RuntimeError)
    assert type(errors[0]).__name__ in caplog.text
    assert "ValueError" in caplog.text
    assert "on_error" in caplog.text
    assert "private payload" not in caplog.text


async def test_error_hook_cancellation_propagates() -> None:
    router = Router()

    def cancel(exc: BaseException, current: AnyEvent) -> None:
        raise asyncio.CancelledError

    router.on_error = cancel

    @router.message()
    async def broken(event: MessageEvent) -> None:
        raise RuntimeError

    with pytest.raises(asyncio.CancelledError):
        await router.dispatch(message())


def test_filter_error_does_not_swallow_the_event() -> None:
    router = Router()
    errors: list[BaseException] = []
    router.on_error = lambda exc, event: errors.append(exc)

    @router.message(F.custom(lambda event: 1 / 0))  # type: ignore[arg-type,return-value]
    async def handler(event: MessageEvent) -> None:  # pragma: no cover
        raise AssertionError("must not run")

    assert router._handlers


async def test_router_registration_changes_apply_on_next_dispatch() -> None:
    router = Router()
    calls: list[str] = []
    swapped = False

    def receipt(msg_id: str) -> ReceiptEvent:
        return ReceiptEvent(
            chat_jid="1@s", sender_jid="1@s", message_ids=(msg_id,), receipt_type="delivered"
        )

    async def replacement(event: ReceiptEvent) -> None:
        calls.append(f"replacement:{event.message_ids[0]}")

    async def second(event: ReceiptEvent) -> None:
        calls.append(f"second:{event.message_ids[0]}")

    @router.on(ReceiptEvent)
    async def first(event: ReceiptEvent) -> None:
        nonlocal swapped
        calls.append(f"first:{event.message_ids[0]}")
        if not swapped:
            swapped = True
            router.remove(second)
            router.on(ReceiptEvent)(replacement)

    router.on(ReceiptEvent)(second)

    assert await router.dispatch(receipt("one")) == 2
    assert calls == ["first:one", "second:one"]

    assert await router.dispatch(receipt("two")) == 2
    assert calls == ["first:one", "second:one", "first:two", "replacement:two"]


async def test_message_dispatch_uses_handler_snapshot_during_filter_search() -> None:
    router = Router()
    calls: list[str] = []
    mutated = False

    async def added_during_search(event: MessageEvent) -> None:
        calls.append(f"added:{event.text}")

    async def original_second(event: MessageEvent) -> None:
        calls.append(f"second:{event.text}")

    def mutating_filter(event: AnyEvent) -> bool:
        nonlocal mutated
        if not mutated:
            mutated = True
            router.remove(original_second)
            router.message()(added_during_search)
        return False

    @router.message(F.custom(mutating_filter))
    async def first(event: MessageEvent) -> None:  # pragma: no cover
        calls.append("first")

    router.message()(original_second)

    assert await router.dispatch(message("one")) == 1
    assert calls == ["second:one"]

    assert await router.dispatch(message("two")) == 1
    assert calls == ["second:one", "added:two"]
