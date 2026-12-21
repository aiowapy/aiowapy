from __future__ import annotations

import asyncio
import re

import pytest

from aiowapy.events import AnyEvent, MessageEvent, ReceiptEvent
from aiowapy.router import F, Router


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

    @router.message()
    async def broken(event: MessageEvent) -> None:
        raise RuntimeError("boom")

    @router.message()
    async def healthy(event: MessageEvent) -> None:
        seen.append("ok")

    assert await router.dispatch(message("hi")) == 2
    assert seen == ["ok"]
    assert len(errors) == 1


def media_event(media_type: str) -> MessageEvent:
    from aiowapy.protocol.media import MediaInfo

    return MessageEvent(
        chat_jid="1@s.whatsapp.net",
        sender_jid="1@s.whatsapp.net",
        message_id="M1",
        media=MediaInfo(
            media_type=media_type,
            mime_type="application/octet-stream",
            url="https://x",
            direct_path="/d",
            media_key=b"k" * 32,
            file_sha256=b"a" * 32,
            file_enc_sha256=b"b" * 32,
            file_length=10,
        ),
    )


@pytest.mark.parametrize(
    ("filter_name", "expected_media_type"),
    [
        ("photo", "image"),
        ("video", "video"),
        ("audio", "audio"),
        ("voice", "ptt"),
        ("document", "document"),
        ("sticker", "sticker"),
    ],
)
def test_media_shortcuts(filter_name: str, expected_media_type: str) -> None:
    filter_ = getattr(F, filter_name)
    assert filter_(media_event(expected_media_type)) is True
    for other in ("image", "video", "audio", "ptt", "document", "sticker"):
        if other != expected_media_type:
            assert filter_(media_event(other)) is False
    assert filter_(message("just text")) is False
    receipt = ReceiptEvent(
        chat_jid="1@s", sender_jid="1@s", message_ids=("M1",), receipt_type="read"
    )
    assert filter_(receipt) is False


def test_media_shortcuts_keep_voice_and_audio_distinct() -> None:
    assert F.audio(media_event("audio")) is True
    assert F.audio(media_event("ptt")) is False
    assert F.voice(media_event("ptt")) is True
    assert F.voice(media_event("audio")) is False


def test_media_shortcuts_and_generic_media_compose() -> None:
    image = media_event("image")
    assert F.media()(image) is True
    assert F.media("image")(image) is True
    assert F.media("video")(image) is False
    assert (F.photo & F.incoming)(image) is True
    assert (F.photo & ~F.outgoing)(image) is True
    assert (F.photo | F.video)(media_event("video")) is True
    assert (F.photo | F.video)(image) is True
    assert (F.photo | F.video)(media_event("audio")) is False
    assert (~F.photo)(image) is False
    assert (~F.photo)(media_event("video")) is True


def test_text_matches_regex() -> None:
    def event(text: str | None) -> MessageEvent:
        return MessageEvent(
            chat_jid="1@s.whatsapp.net",
            sender_jid="1@s.whatsapp.net",
            message_id="M1",
            text=text,
        )

    assert F.text.matches("ping")(event("xx ping yy")) is True
    assert F.text.matches("^hello")(event("hello there")) is True
    assert F.text.matches("^hello")(event("say hello")) is False
    assert F.text.matches(r"\.pdf$")(event("report.pdf")) is True
    assert F.text.matches(r"\.pdf$")(event("report.pdf.bak")) is False
    flags_filter = F.text.matches(re.compile(r"^HELLO", re.IGNORECASE))
    assert flags_filter(event("hello there")) is True
    assert flags_filter(event("HELLO")) is True
    assert flags_filter(event("say hello")) is False
    assert F.text.matches("ping")(event(None)) is False
    assert F.text.matches("ping")(event("")) is False
    assert (F.text.matches("ping") & F.incoming)(event("ping")) is True
    assert (F.text.matches("ping") & ~F.outgoing)(event("ping")) is True
    assert (F.text.matches("ping") | F.text.equals("pong"))(event("pong")) is True


def test_text_matches_invalid_pattern_fails_at_registration() -> None:
    router = Router()
    with pytest.raises(re.error):

        @router.message(F.text.matches("["))
        async def handler(event: MessageEvent) -> None:
            del event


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
    assert await router.dispatch(event) == expected
    assert seen == [event]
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

    async def replacement(event: MessageEvent) -> None:
        calls.append(f"replacement:{event.text}")

    async def second(event: MessageEvent) -> None:
        calls.append(f"second:{event.text}")

    @router.message()
    async def first(event: MessageEvent) -> None:
        nonlocal swapped
        calls.append(f"first:{event.text}")
        if not swapped:
            swapped = True
            router.remove(second)
            router.message()(replacement)

    router.message()(second)

    assert await router.dispatch(message("one")) == 2
    assert calls == ["first:one", "second:one"]

    assert await router.dispatch(message("two")) == 2
    assert calls == ["first:one", "second:one", "first:two", "replacement:two"]


def test_filter_classes_keep_identity_after_split() -> None:
    from aiowapy.filters import F as FiltersF
    from aiowapy.filters.base import Filter as BaseFilter
    from aiowapy.filters.media import _MediaFilter as MediaFilter
    from aiowapy.filters.text import TextFilter as FiltersTextFilter
    from aiowapy.router import Filter, TextFilter

    assert FiltersF is F
    assert Filter is BaseFilter
    assert TextFilter is FiltersTextFilter
    assert type(F.text) is FiltersTextFilter
    assert type(F.photo) is MediaFilter
    assert isinstance(F.media("image"), MediaFilter)
    assert isinstance(F.custom(lambda event: True), BaseFilter)
    assert type(F.text).__module__ == "aiowapy.filters.text"
    assert type(F.photo).__module__ == "aiowapy.filters.media"
    assert type(F.group).__module__ == "aiowapy.filters.base"


async def test_filters_behave_after_split() -> None:
    router = Router()
    seen: list[str] = []

    @router.message(F.custom(lambda event: event.message_id == "M1") & F.text.matches("ping"))
    async def handler(event: MessageEvent) -> None:
        seen.append(event.text or "")

    assert await router.dispatch(message("ping now")) == 1
    assert await router.dispatch(message("pong now")) == 0
    assert seen == ["ping now"]
