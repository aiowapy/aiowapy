from __future__ import annotations

from pathlib import Path
from typing import get_args

import mypy.api
import pytest

import aiowapy
from aiowapy import Client, MimeType, MimeTypeLike
from aiowapy.client import default_mime_type
from aiowapy.enums import MediaType, MimeTypeLiteral
from aiowapy.models import MediaInfo
from aiowapy.protocol.messages import encode_media

VENDOR = "application/vnd.example.report+json; charset=utf-8"


def test_enum_and_literal_parity() -> None:
    assert {member.value for member in MimeType} == set(get_args(MimeTypeLiteral))
    assert {default_mime_type(media) for media in MediaType} <= set(get_args(MimeTypeLiteral))
    assert aiowapy.MimeType is MimeType
    assert aiowapy.MimeTypeLike == MimeTypeLike


class _Uploaded(Exception):
    pass


class _CapturingMedia:
    """Records the ``mime_type`` handed to the upload and stops the send there."""

    def __init__(self) -> None:
        self.mime_type: object = None

    async def upload(self, data: bytes, media_type: str, **kwargs: object) -> None:
        self.mime_type = kwargs["mime_type"]
        raise _Uploaded


@pytest.mark.parametrize(
    ("given", "sent"),
    [
        (MimeType.APPLICATION_PDF, "application/pdf"),
        ("application/pdf", "application/pdf"),
        (VENDOR, VENDOR),
        (None, "application/octet-stream"),
    ],
)
async def test_send_media_passes_a_plain_string(
    given: MimeTypeLike | None,
    sent: str,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    client = Client(tmp_path / "bot.session")
    media = _CapturingMedia()
    monkeypatch.setattr(client, "_require_media", lambda: media)

    with pytest.raises(_Uploaded):
        await client.send_media("1@s.whatsapp.net", b"x", "document", mime_type=given)

    assert media.mime_type == sent
    assert type(media.mime_type) is str


def test_enum_and_string_encode_to_the_same_bytes() -> None:
    def encoded(mime_type: str) -> bytes:
        info = MediaInfo(
            media_type="document",
            mime_type=mime_type,
            url="https://mmg.whatsapp.net/v/t62.7119-24/abc",
            direct_path="/v/t62.7119-24/abc",
            media_key=b"\x01" * 32,
            file_sha256=b"\x02" * 32,
            file_enc_sha256=b"\x03" * 32,
            file_length=1,
        )
        return encode_media(info)

    assert encoded(MimeType.APPLICATION_PDF) == encoded("application/pdf")


def test_mypy_accepts_enum_literal_and_custom_strings(tmp_path: Path) -> None:
    snippet = tmp_path / "mime_calls.py"
    snippet.write_text(
        "\n".join(
            [
                "from aiowapy import Client, MimeType",
                "async def ok(c: Client, detected: str) -> None:",
                '    chat = "1@s.whatsapp.net"',
                '    await c.send_media(chat, b"x", "image", mime_type=MimeType.IMAGE_WEBP)',
                '    await c.send_image(chat, b"x", mime_type="image/jpeg")',
                '    await c.send_video(chat, b"x", mime_type="video/webm")',
                '    await c.send_audio(chat, b"x", mime_type=None)',
                '    await c.send_audio(chat, b"x", mime_type=MimeType.AUDIO_OGG_OPUS)',
                '    await c.send_document(chat, b"x", file_name="a", mime_type=detected)',
                '    await c.send_document(chat, b"x", file_name="a")',
            ]
        )
        + "\n",
        encoding="utf-8",
    )

    stdout, stderr, code = mypy.api.run(
        ["--strict", "--cache-dir", str(tmp_path / ".mypy_cache"), str(snippet)]
    )
    assert code == 0, f"mypy rejected a valid call:\n{stdout}\n{stderr}"
