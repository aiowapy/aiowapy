from __future__ import annotations

import pytest

from aiowapy.models import MEDIA_DOCUMENT, MEDIA_IMAGE, MEDIA_VIDEO, MediaInfo
from aiowapy.pb import bytes_field, parse_fields, varint_field_explicit
from aiowapy.protocol.messages import (
    FIELD_CONTEXT_MENTIONED_JID,
    FIELD_EXTENDED_TEXT,
    FIELD_QUOTED_CONTEXT,
    MessageError,
    QuoteRef,
    encode_edit,
    encode_media,
    encode_reaction,
    encode_revoke,
    encode_text,
    parse_message,
)

CHAT = "491234567890@s.whatsapp.net"
CHAT_DEVICE = "491234567890:2@s.whatsapp.net"
LID = "123456789012345@lid"
LID_DEVICE = "123456789012345:1@lid"
GROUP = "120363000000000001@g.us"
MSG = "3EB0ABCDEF"


def test_reaction_roundtrip() -> None:
    parsed = parse_message(encode_reaction(CHAT, MSG, "\U0001f44d", timestamp_ms=1_700_000_000_000))
    assert parsed.reaction is not None
    assert parsed.reaction.message_id == MSG
    assert parsed.reaction.text == "\U0001f44d"
    assert parsed.reaction.sender_jid is None


def test_group_reaction_carries_the_participant() -> None:
    parsed = parse_message(encode_reaction(GROUP, MSG, "\u2764", sender_jid=CHAT))
    assert parsed.reaction is not None
    assert parsed.reaction.sender_jid == CHAT


def test_empty_reaction_is_a_retraction() -> None:
    parsed = parse_message(encode_reaction(CHAT, MSG, ""))
    assert parsed.reaction is not None
    assert parsed.reaction.text == ""


def test_edit_roundtrip() -> None:
    parsed = parse_message(encode_edit(CHAT, MSG, "new text"))
    assert parsed.protocol is not None
    assert parsed.protocol.kind == "edit"
    assert parsed.protocol.message_id == MSG
    assert parsed.protocol.text == "new text"


def test_revoke_roundtrip() -> None:
    parsed = parse_message(encode_revoke(CHAT, MSG))
    assert parsed.protocol is not None
    assert parsed.protocol.kind == "revoke"
    assert parsed.protocol.message_id == MSG
    assert parsed.protocol.text is None


def test_quote_is_attached_to_extended_text() -> None:
    quote = QuoteRef(chat_jid=CHAT, message_id=MSG, sender_jid=CHAT, text="original")
    payload = encode_text("answer", quote=quote)
    fields = parse_fields(payload)
    assert 6 in fields  # extendedTextMessage
    parsed = parse_message(payload)
    assert parsed.text == "answer"
    assert parsed.quote is not None
    assert parsed.quote.message_id == MSG
    assert parsed.quote.sender_jid == CHAT
    assert parsed.quote.text == "original"


def test_plain_text_has_no_quote() -> None:
    assert parse_message(encode_text("plain")).quote is None


def test_long_text_with_quote_still_parses() -> None:
    quote = QuoteRef(chat_jid=CHAT, message_id=MSG, sender_jid=CHAT, text="x")
    text = "y" * 400
    parsed = parse_message(encode_text(text, quote=quote))
    assert parsed.text == text
    assert parsed.quote is not None


def test_unknown_protocol_message_is_ignored() -> None:
    from aiowapy.pb import message_field

    payload = bytes_field(12, bytes_field(1, bytes_field(3, b"ID")) + varint_field_explicit(2, 9))
    assert parse_message(payload).protocol is None
    assert parse_message(message_field(12, b"")).protocol is None


def _sample_media(media_type: str, caption: str | None = "look @491234567890") -> MediaInfo:
    return MediaInfo(
        media_type=media_type,
        mime_type="image/jpeg",
        url="https://mmg.example/x",
        direct_path="/v/t62/x",
        media_key=b"k" * 32,
        file_sha256=b"a" * 32,
        file_enc_sha256=b"b" * 32,
        file_length=10,
        caption=caption,
        file_name="doc.pdf" if media_type == MEDIA_DOCUMENT else None,
    )


def test_text_mentions_roundtrip_and_normalization() -> None:
    raw_mentions = (
        j for j in [CHAT_DEVICE, LID_DEVICE, CHAT, LID, "491234567890:5@s.whatsapp.net"]
    )
    payload = encode_text("hi @491234567890", mentions=raw_mentions)
    fields = parse_fields(payload)
    assert FIELD_EXTENDED_TEXT in fields
    inner = parse_fields(fields[FIELD_EXTENDED_TEXT][0])  # type: ignore[arg-type]
    assert len(inner[FIELD_QUOTED_CONTEXT]) == 1

    parsed = parse_message(payload)
    assert parsed.text == "hi @491234567890"
    assert parsed.quote is None
    assert parsed.mentions == (CHAT, LID)


def test_text_with_quote_and_mentions_shares_one_context_info() -> None:
    quote = QuoteRef(chat_jid=GROUP, message_id=MSG, sender_jid=CHAT, text="original")
    payload = encode_text("reply @491234567890", quote=quote, mentions=[CHAT_DEVICE, LID])
    fields = parse_fields(payload)
    inner = parse_fields(fields[FIELD_EXTENDED_TEXT][0])  # type: ignore[arg-type]
    assert len(inner[FIELD_QUOTED_CONTEXT]) == 1

    parsed = parse_message(payload)
    assert parsed.text == "reply @491234567890"
    assert parsed.quote is not None
    assert parsed.quote.message_id == MSG
    assert parsed.quote.sender_jid == CHAT
    assert parsed.quote.text == "original"
    assert parsed.mentions == (CHAT, LID)


def test_no_mentions_keeps_encoding_byte_for_byte_unchanged() -> None:
    assert encode_text("hello") == encode_text("hello", mentions=())
    assert encode_text("hello", mentions=[]) == bytes_field(1, b"hello")
    assert parse_message(encode_text("hello")).mentions == ()

    long_text = "x" * 300
    assert encode_text(long_text) == encode_text(long_text, mentions=())
    long_inner = parse_fields(parse_fields(encode_text(long_text))[FIELD_EXTENDED_TEXT][0])  # type: ignore[arg-type]
    assert FIELD_QUOTED_CONTEXT not in long_inner

    quote = QuoteRef(chat_jid=CHAT, message_id=MSG, sender_jid=CHAT, text="orig")
    assert encode_text("reply", quote=quote) == encode_text("reply", quote=quote, mentions=())

    media = _sample_media(MEDIA_IMAGE)
    assert encode_media(media) == encode_media(media, mentions=())
    assert encode_edit(GROUP, MSG, "fixed") == encode_edit(GROUP, MSG, "fixed", mentions=())


@pytest.mark.parametrize("media_type", [MEDIA_IMAGE, MEDIA_VIDEO, MEDIA_DOCUMENT])
def test_media_caption_mentions_roundtrip(media_type: str) -> None:
    info = _sample_media(media_type)
    payload = encode_media(info, mentions=[CHAT_DEVICE, LID, CHAT])
    parsed = parse_message(payload)
    assert parsed.media is not None
    assert parsed.media.caption == info.caption
    assert parsed.quote is None
    assert parsed.mentions == (CHAT, LID)


def test_edit_with_mentions_roundtrip() -> None:
    payload = encode_edit(GROUP, MSG, "edited @491234567890", mentions=[CHAT_DEVICE, LID])
    parsed = parse_message(payload)
    assert parsed.protocol is not None
    assert parsed.protocol.kind == "edit"
    assert parsed.protocol.message_id == MSG
    assert parsed.protocol.text == "edited @491234567890"
    assert parsed.protocol.mentions == (CHAT, LID)


@pytest.mark.parametrize(
    "bad_mentions",
    [
        CHAT,
        "",
        b"491234567890@s.whatsapp.net",
        [GROUP],
        ["status@broadcast"],
        ["12345@newsletter"],
        ["@s.whatsapp.net"],
        ["@lid"],
        ["491234567890"],
        [""],
        ["491234567890:abc@s.whatsapp.net"],
        ["491234567890:-1@s.whatsapp.net"],
        ["491234567890_1@s.whatsapp.net"],
        ["49123 456@s.whatsapp.net"],
        [123],
    ],
)
def test_bad_mentions_input_is_rejected(bad_mentions: object) -> None:
    with pytest.raises(MessageError):
        encode_text("hello", mentions=bad_mentions)  # type: ignore[arg-type]
    with pytest.raises(MessageError):
        encode_media(_sample_media(MEDIA_IMAGE), mentions=bad_mentions)  # type: ignore[arg-type]
    with pytest.raises(MessageError):
        encode_edit(GROUP, MSG, "hello", mentions=bad_mentions)  # type: ignore[arg-type]


def test_incoming_mentions_ignore_bad_utf8_and_malformed_entries() -> None:
    context = b"".join(
        (
            bytes_field(FIELD_CONTEXT_MENTIONED_JID, b"\xff\xfe@s.whatsapp.net"),
            bytes_field(FIELD_CONTEXT_MENTIONED_JID, b"not-a-jid"),
            bytes_field(FIELD_CONTEXT_MENTIONED_JID, GROUP.encode("utf-8")),
            varint_field_explicit(FIELD_CONTEXT_MENTIONED_JID, 42),
            bytes_field(FIELD_CONTEXT_MENTIONED_JID, CHAT_DEVICE.encode("utf-8")),
            bytes_field(FIELD_CONTEXT_MENTIONED_JID, LID_DEVICE.encode("utf-8")),
            bytes_field(FIELD_CONTEXT_MENTIONED_JID, CHAT.encode("utf-8")),
        )
    )
    body = bytes_field(1, b"hello") + bytes_field(FIELD_QUOTED_CONTEXT, context)
    parsed = parse_message(bytes_field(FIELD_EXTENDED_TEXT, body))
    assert parsed.text == "hello"
    assert parsed.quote is None
    assert parsed.mentions == (CHAT, LID)


def test_corrupt_context_info_does_not_break_message_parsing() -> None:
    bad_context = b"\xff\xff\xff\xff\xff\xff\xff\xff\xff\xff\x02"  # invalid >64-bit varint
    body = bytes_field(1, b"still readable") + bytes_field(FIELD_QUOTED_CONTEXT, bad_context)
    parsed = parse_message(bytes_field(FIELD_EXTENDED_TEXT, body))
    assert parsed.text == "still readable"
    assert parsed.quote is None
    assert parsed.mentions == ()
