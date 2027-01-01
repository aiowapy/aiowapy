from __future__ import annotations

import asyncio
import weakref
from collections.abc import Iterable
from dataclasses import InitVar, dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Protocol, overload

from aiowapy.enums import ReceiptType, ReceiptTypeLike
from aiowapy.protocol.media import MediaInfo
from aiowapy.protocol.wabinary import Node

if TYPE_CHECKING:
    from aiowapy.messaging.messenger import SendResult


class _MessageClient(Protocol):
    async def download_media(self, media: MediaInfo) -> bytes: ...

    async def send_text(
        self,
        jid: str,
        text: str,
        *,
        quote: str | None = None,
        mentions: Iterable[str] = (),
        wait_for_message: bool = True,
    ) -> SendResult: ...

    async def send_reaction(
        self,
        chat_jid: str,
        message_id: str,
        text: str,
        *,
        sender_jid: str | None = None,
        wait_for_message: bool = False,
    ) -> SendResult: ...

    async def mark_read(
        self, event: MessageEvent, *, receipt_type: ReceiptTypeLike = ReceiptType.READ
    ) -> None: ...


def _write_new_file(path: Path, data: bytes) -> None:
    """Write `data` to a file that must not exist yet, leaving nothing behind on failure."""
    with path.open("xb") as file:
        try:
            file.write(data)
            file.flush()
        except BaseException:
            path.unlink(missing_ok=True)
            raise


_EVENT_CLIENTS: dict[int, tuple[weakref.ref[MessageEvent], _MessageClient]] = {}


def _discard_client(key: int, ref: weakref.ref[MessageEvent]) -> None:
    entry = _EVENT_CLIENTS.get(key)
    if entry is not None and entry[0] is ref:
        _EVENT_CLIENTS.pop(key, None)


@dataclass(frozen=True, slots=True, weakref_slot=True)
class MessageEvent:
    """A decrypted incoming message: text, an attachment, or both."""

    chat_jid: str
    sender_jid: str
    message_id: str
    text: str | None = None
    media: MediaInfo | None = None
    timestamp: int | None = None
    from_me: bool = False
    sender_key: bool = False
    raw: Node | None = None
    mentions: tuple[str, ...] = field(default=(), kw_only=True)
    _client: InitVar[_MessageClient | None] = field(default=None, kw_only=True)

    def __post_init__(self, _client: _MessageClient | None) -> None:
        if _client is not None:
            key = id(self)
            ref = weakref.ref(self)
            _EVENT_CLIENTS[key] = (ref, _client)
            weakref.finalize(self, _discard_client, key, ref)

    def _require_client(self) -> _MessageClient:
        entry = _EVENT_CLIENTS.get(id(self))
        if entry is not None and entry[0]() is self:
            return entry[1]
        raise RuntimeError(
            "MessageEvent is not bound to a client; construct it via Client or pass _client"
        )

    async def answer(
        self,
        text: str,
        *,
        mentions: Iterable[str] = (),
        wait_for_message: bool = True,
    ) -> SendResult:
        """Send a text message to the same chat without quoting this message."""
        return await self._require_client().send_text(
            self.chat_jid,
            text,
            mentions=mentions,
            wait_for_message=wait_for_message,
        )

    async def reply(
        self,
        text: str,
        *,
        mentions: Iterable[str] = (),
        wait_for_message: bool = True,
    ) -> SendResult:
        """Send a text message to the same chat quoting this message."""
        return await self._require_client().send_text(
            self.chat_jid,
            text,
            quote=self.message_id,
            mentions=mentions,
            wait_for_message=wait_for_message,
        )

    async def react(self, emoji: str, *, wait_for_message: bool = False) -> SendResult:
        """React to this message with an emoji (or empty string to remove)."""
        sender = self.sender_jid if self.chat_jid.endswith("@g.us") else None
        return await self._require_client().send_reaction(
            self.chat_jid,
            self.message_id,
            emoji,
            sender_jid=sender,
            wait_for_message=wait_for_message,
        )

    @overload
    async def download(self, destination: None = None) -> bytes: ...

    @overload
    async def download(self, destination: str | Path) -> Path: ...

    async def download(self, destination: str | Path | None = None) -> bytes | Path:
        """Fetch and decrypt the attachment of this message.

        Without `destination` the bytes are returned. With it they are written to that
        file and its `Path` is returned. An existing file is never overwritten
        (`FileExistsError`), and the parent directory must exist. The attachment's own
        file name is chosen by the sender, so it is never used to build a path.
        """
        if self.media is None:
            raise ValueError("this message has no attachment")
        client = self._require_client()
        if destination is None:
            return await client.download_media(self.media)
        path = Path(destination)
        # Checked early to skip a pointless download; the "x" mode below is the guarantee.
        if await asyncio.to_thread(path.exists):
            raise FileExistsError(f"destination already exists: {path}")
        data = await client.download_media(self.media)
        await asyncio.to_thread(_write_new_file, path, data)
        return path

    async def mark_read(self, *, receipt_type: ReceiptTypeLike = ReceiptType.READ) -> None:
        """Tell the sender this message was read (or just delivered)."""
        await self._require_client().mark_read(self, receipt_type=receipt_type)


__all__ = ["MessageEvent"]
