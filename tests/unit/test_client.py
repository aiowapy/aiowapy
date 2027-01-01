from __future__ import annotations

import asyncio
import gc
import logging
import time
from collections.abc import AsyncIterator
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import pytest

from aiowapy.client import STABLE_CONNECTION_TIME, Client, ClientError
from aiowapy.creds import DeviceCredentials, generate_credentials
from aiowapy.crypto.primitives import KeyPair, generate_keypair
from aiowapy.crypto.session import encrypt as signal_encrypt
from aiowapy.crypto.session import initiator_session, prekey_message
from aiowapy.crypto.xeddsa import sign
from aiowapy.events import ConnectedEvent, DisconnectedEvent, MessageEvent, ReceiptEvent
from aiowapy.pb import bytes_field, first_bytes, parse_fields
from aiowapy.protocol.media import MediaInfo
from aiowapy.protocol.messages import encode_text
from aiowapy.protocol.prekeys import pack_key_pair
from aiowapy.protocol.stream import child
from aiowapy.protocol.wabinary import Node, decode_node, encode_node
from aiowapy.store import SessionStore

ME = "491111111111:1@s.whatsapp.net"


@dataclass(frozen=True)
class Credentials:
    account: DeviceCredentials
    peer_identity: KeyPair
    one_time: KeyPair


PEER = "492222222222@s.whatsapp.net"
PEER_DEVICE = "492222222222:1@s.whatsapp.net"
GROUP = "120363000000000001@g.us"


class FakeServer:
    """Plays the server side of one connection: answers what the client asks."""

    def __init__(self) -> None:
        self.inbox: asyncio.Queue[bytes | None] = asyncio.Queue()
        self.sent: list[Node] = []
        self.closed = False
        self.connected = False
        self.peer_identity = generate_keypair()
        self.peer_signed = generate_keypair()
        self.peer_one_time = generate_keypair()

    async def connect(self) -> None:
        self.connected = True

    async def close(self) -> None:
        self.closed = True

    async def handshake(self, key_pair: object = None, client_payload: bytes = b"") -> object:
        return object()

    async def send_encrypted(self, payload: bytes) -> None:
        node = decode_node(payload)
        self.sent.append(node)
        self._auto_respond(node)

    async def recv_encrypted(self) -> bytes:
        frame = await self.inbox.get()
        if frame is None:
            raise ConnectionError("closed by the test")
        return frame

    def push(self, node: Node) -> None:
        self.inbox.put_nowait(encode_node(node))

    def nodes(self, tag: str) -> list[Node]:
        return [node for node in self.sent if node.tag == tag]

    # -- server behaviour ---------------------------------------------------

    def _auto_respond(self, node: Node) -> None:
        if node.tag == "iq" and node.attrs.get("xmlns") == "w:m":
            self.push(
                Node(
                    tag="iq",
                    attrs={"type": "result", "id": node.attrs.get("id", "")},
                    content=[
                        Node(
                            tag="media_conn",
                            attrs={"auth": "auth", "ttl": "600"},
                            content=[Node(tag="host", attrs={"hostname": "media.example"})],
                        )
                    ],
                )
            )
        elif node.tag == "iq" and node.attrs.get("xmlns") == "w:g2":
            if node.attrs.get("type") == "get":
                self.push(self._group_info(node))
            else:
                action = next(
                    (
                        item
                        for item in node.content
                        if item.tag in ("add", "remove", "promote", "demote")
                    ),  # type: ignore[union-attr]
                    None,
                )
                content = []
                if action is not None:
                    content = [Node(tag=action.tag, attrs={}, content=list(action.content or []))]
                self.push(
                    Node(
                        tag="iq",
                        attrs={"type": "result", "id": node.attrs.get("id", "")},
                        content=content,
                    )
                )
        elif node.tag == "iq" and node.attrs.get("xmlns") == "usync":
            self.push(self._device_list(node))
        elif (
            node.tag == "iq"
            and node.attrs.get("xmlns") == "encrypt"
            and node.attrs.get("type") == "get"
        ):
            if child(node, "digest") is not None:
                self.push(
                    Node(
                        tag="iq",
                        attrs={"type": "result", "id": node.attrs.get("id", "")},
                        content=[Node(tag="digest", attrs={}, content=b"x" * 32)],
                    )
                )
            else:
                self.push(self._bundles(node))
        elif node.tag == "iq":
            self.push(Node(tag="iq", attrs={"id": node.attrs.get("id", ""), "type": "result"}))
        elif node.tag == "message":
            self.push(
                Node(
                    tag="ack",
                    attrs={"id": node.attrs.get("id", ""), "class": "message"},
                )
            )

    def _group_info(self, node: Node) -> Node:
        return Node(
            tag="iq",
            attrs={"type": "result", "id": node.attrs.get("id", "")},
            content=[
                Node(
                    tag="group",
                    attrs={"id": GROUP.split("@")[0], "subject": "Team"},
                    content=[
                        Node(tag="participant", attrs={"jid": PEER}),
                        Node(
                            tag="participant", attrs={"jid": ME.split(":")[0] + "@s.whatsapp.net"}
                        ),
                    ],
                )
            ],
        )

    def _device_list(self, node: Node) -> Node:
        usync = node.content[0]  # type: ignore[index]
        user = usync.content[1].content[0].attrs["jid"]  # type: ignore[index,union-attr]
        return Node(
            tag="iq",
            attrs={"type": "result", "id": node.attrs.get("id", "")},
            content=[
                Node(
                    tag="usync",
                    attrs={},
                    content=[
                        Node(
                            tag="list",
                            attrs={},
                            content=[
                                Node(
                                    tag="user",
                                    attrs={"jid": user},
                                    content=[
                                        Node(
                                            tag="devices",
                                            attrs={},
                                            content=[
                                                Node(
                                                    tag="device-list",
                                                    attrs={},
                                                    content=[
                                                        Node(
                                                            tag="device",
                                                            attrs={"id": "1", "key-index": "1"},
                                                        )
                                                    ],
                                                )
                                            ],
                                        )
                                    ],
                                )
                            ],
                        )
                    ],
                )
            ],
        )

    def _bundles(self, node: Node) -> Node:
        users = [
            Node(
                tag="user",
                attrs={"jid": user.attrs["jid"]},
                content=[
                    Node(tag="registration", attrs={}, content=(7).to_bytes(4, "big")),
                    Node(tag="identity", attrs={}, content=self.peer_identity.public),
                    Node(
                        tag="skey",
                        attrs={},
                        content=[
                            Node(tag="id", attrs={}, content=(3).to_bytes(3, "big")),
                            Node(tag="value", attrs={}, content=self.peer_signed.public),
                            Node(
                                tag="signature",
                                attrs={},
                                content=sign(
                                    self.peer_identity.private, b"\x05" + self.peer_signed.public
                                ),
                            ),
                        ],
                    ),
                    Node(
                        tag="key",
                        attrs={},
                        content=[
                            Node(tag="id", attrs={}, content=(4).to_bytes(3, "big")),
                            Node(tag="value", attrs={}, content=self.peer_one_time.public),
                        ],
                    ),
                ],
            )
            for user in node.content[0].content  # type: ignore[index,union-attr]
        ]
        return Node(
            tag="iq",
            attrs={"type": "result", "id": node.attrs.get("id", "")},
            content=[Node(tag="list", attrs={}, content=users)],
        )


async def seeded_store(path: Path, credentials: DeviceCredentials) -> None:
    store = SessionStore(path)
    await store.open()
    try:
        stored = credentials.to_dict()
        stored["me"] = {"id": ME, "lid": None}
        await store.save_creds(stored)
    finally:
        await store.close()


def incoming_text(
    credentials: DeviceCredentials,
    text: str,
    *,
    peer_identity: KeyPair,
    one_time: KeyPair,
    one_time_id: int,
) -> Node:
    state = initiator_session(
        peer_identity,
        credentials.identity_public,
        credentials.signed_pre_key.key_pair.public,
        one_time.public,
        signed_pre_key_id=credentials.signed_pre_key.key_id,
        pre_key_id=one_time_id,
    )
    body = prekey_message(state, signal_encrypt(state, encode_text(text)), registration_id=9)
    return Node(
        tag="message",
        attrs={"id": "IN-1", "from": PEER, "t": "1700000000", "type": "text"},
        content=[
            Node(tag="enc", attrs={"v": "2", "type": "pkmsg", "jid": PEER_DEVICE}, content=body)
        ],
    )


async def connected_client(
    tmp_path: Path, *, auto_receipts: bool = True
) -> tuple[Client, FakeServer, Credentials]:
    credentials = generate_credentials()
    server = FakeServer()
    path = tmp_path / "bot.session"
    await seeded_store(path, credentials)
    store = SessionStore(path)
    await store.open()
    one_time = generate_keypair()
    await store.add_prekeys([(5, pack_key_pair(one_time.private, one_time.public))])
    await store.close()

    client = Client(
        path,
        transport_factory=lambda: server,
        auto_receipts=auto_receipts,
        push_name="bot",
    )
    server.push(Node(tag="success", attrs={"jid": ME, "lid": None}))
    await asyncio.wait_for(client.connect(), timeout=5)
    return client, server, Credentials(credentials, generate_keypair(), one_time)


async def test_login_queries_preserve_early_nodes(tmp_path: Path) -> None:
    server = FakeServer()
    path = tmp_path / "bot.session"
    await seeded_store(path, generate_credentials())
    seen: list[str] = []

    class RecordingClient(Client):
        async def _handle_node(self, node: Node) -> None:
            seen.append(node.tag)

    client = RecordingClient(path, transport_factory=lambda: server)
    server.push(Node(tag="success", attrs={"jid": ME, "lid": None}))
    for tag in ("ib", "notification", "message"):
        server.push(Node(tag=tag, attrs={}))
    try:
        await asyncio.wait_for(client.connect(), timeout=5)
        await asyncio.sleep(0)
        assert seen == ["ib", "notification", "message"]
    finally:
        await client.close()


async def wait_for_receipts(server: FakeServer, count: int) -> list[Node]:
    for _ in range(100):
        receipts = server.nodes("receipt")
        if len(receipts) >= count:
            return receipts
        await asyncio.sleep(0)
    return server.nodes("receipt")


async def test_peer_history_receipts(tmp_path: Path, monkeypatch) -> None:
    from unittest.mock import AsyncMock

    from aiowapy.messaging.receiving import MessageReceiver, ReceivedMessage
    from aiowapy.protocol.messages import ParsedMessage, ParsedProtocol

    client, server, _ = await connected_client(tmp_path, auto_receipts=False)
    try:
        parsed = ParsedMessage(protocol=ParsedProtocol("history_sync", "", raw=b"test"))
        received = ReceivedMessage(ME, ME, "sync-id", ME, None, False, parsed=parsed)
        monkeypatch.setattr(MessageReceiver, "receive", AsyncMock(return_value=received))
        monkeypatch.setattr(client, "_store_history", AsyncMock(return_value=True))
        node = Node(tag="message", attrs={"id": "sync-id", "from": ME, "category": "peer"})
        await client._handle_message(node)
        receipts = await wait_for_receipts(server, 2)
        assert [r.attrs["type"] for r in receipts] == ["hist_sync", "peer_msg"]
        assert all(r.attrs["to"] == "491111111111@s.whatsapp.net" for r in receipts)
        assert all(r.attrs["id"] == "sync-id" for r in receipts)
    finally:
        await client.close()


async def test_peer_history_failure_is_not_acknowledged(tmp_path: Path, monkeypatch) -> None:
    from unittest.mock import AsyncMock

    from aiowapy.messaging.receiving import MessageReceiver, ReceivedMessage
    from aiowapy.protocol.messages import ParsedMessage, ParsedProtocol

    client, server, _ = await connected_client(tmp_path, auto_receipts=False)
    try:
        parsed = ParsedMessage(protocol=ParsedProtocol("history_sync", "", raw=b"test"))
        received = ReceivedMessage(ME, ME, "sync-id", ME, None, False, parsed=parsed)
        monkeypatch.setattr(MessageReceiver, "receive", AsyncMock(return_value=received))
        monkeypatch.setattr(client, "_store_history", AsyncMock(return_value=False))
        node = Node(tag="message", attrs={"id": "sync-id", "from": ME, "category": "peer"})
        await client._handle_message(node)
        await asyncio.sleep(0)
        assert server.nodes("receipt") == []
    finally:
        await client.close()


async def test_connect_announces_presence(tmp_path: Path) -> None:
    client, server, _credentials = await connected_client(tmp_path)
    try:
        assert client.info is not None
        assert client.info.jid == ME
        presence = server.nodes("presence")
        assert presence and presence[0].attrs["type"] == "available"
        assert presence[0].attrs["name"] == "bot"
        assert client.connected
    finally:
        await client.close()


async def test_incoming_message_is_stored(tmp_path: Path) -> None:
    client, server, credentials = await connected_client(tmp_path)
    received: asyncio.Queue[MessageEvent] = asyncio.Queue()
    try:
        client.router.message()(received.put_nowait)
        node = incoming_text(
            credentials.account,
            "stored hello",
            peer_identity=credentials.peer_identity,
            one_time=credentials.one_time,
            one_time_id=5,
        )
        node.attrs["notify"] = "Alice"
        server.push(node)
        await asyncio.wait_for(received.get(), timeout=5)

        history = await client.get_chat_history(PEER)
        assert [message.text for message in history] == ["stored hello"]
        assert history[0].sender_jid == PEER
        assert history[0].timestamp == 1_700_000_000
        assert history[0].outgoing is False

        chat = await client.get_chat(PEER)
        assert chat is not None
        assert chat.push_name == "Alice"
        assert chat.name == "Alice"
    finally:
        await client.close()


async def test_sent_message_is_stored(tmp_path: Path) -> None:
    client, _server, _credentials = await connected_client(tmp_path)
    try:
        result = await client.send_text(PEER, "ping")
        history = await client.get_chat_history(PEER)
        assert len(history) == 1
        message = history[0]
        assert message.message_id == result.message_id
        assert message.text == "ping"
        assert message.outgoing is True
        assert message.sender_jid == ME

        chats = await client.get_chats()
        assert chats and chats[0].jid == PEER
        assert chats[0].total_messages == 1
    finally:
        await client.close()


async def test_get_chat_includes_message_stats_for_one_peer(tmp_path: Path) -> None:
    client, _server, _credentials = await connected_client(tmp_path)
    try:
        empty = "493333333333@s.whatsapp.net"
        await client.save_contact(PEER, "Alice", phone="492222222222")
        await client.set_contact_name(GROUP, "Family")
        await client.save_contact(empty, "Bob")
        await client.save_message(PEER, "M1", timestamp=20)
        await client.save_message(PEER, "M2", timestamp=10)
        await client.save_message(PEER, "M3")
        await client.save_message(GROUP, "M1", timestamp=30)

        listed = {chat.jid: chat for chat in await client.get_chats()}
        peer = await client.get_chat(PEER)
        assert peer is not None and peer == listed[PEER]
        assert peer.name == "Alice" and peer.phone == "492222222222"
        assert peer.total_messages == 3 and peer.last_message_at == 20

        group = await client.get_chat(GROUP)
        assert group is not None and group == listed[GROUP]
        assert group.total_messages == 1 and group.last_message_at == 30

        contact = await client.get_chat(empty)
        assert contact is not None and contact == listed[empty]
        assert contact.total_messages == 0 and contact.last_message_at is None
        assert await client.get_chat("unknown@s.whatsapp.net") is None
    finally:
        await client.close()


async def test_save_message_creates_chat_peer(tmp_path: Path) -> None:
    client, _server, _credentials = await connected_client(tmp_path)
    try:
        user = "494444444444@s.whatsapp.net"
        group = "120363000000000002@g.us"
        await client.save_message(user, "M1", "hello", timestamp=50)
        await client.save_message(group, "M2", "team", timestamp=60)

        peer = await client.get_chat(user)
        assert peer is not None
        assert peer.kind == "user"
        assert peer.total_messages == 1 and peer.last_message_at == 50
        chat = await client.get_chat(group)
        assert chat is not None
        assert chat.kind == "group"
        assert chat.total_messages == 1 and chat.last_message_at == 60
        listed = {item.jid: item for item in await client.get_chats()}
        assert peer == listed[user]
        assert chat == listed[group]
    finally:
        await client.close()


async def test_save_message_preserves_existing_peer_names(tmp_path: Path) -> None:
    client, _server, _credentials = await connected_client(tmp_path)
    try:
        store = client._require_store()
        await store.upsert_peer(PEER, "user", contact_name="Alice", phone="492222222222")
        await store.upsert_peer(GROUP, "group", subject="Team")
        await client.save_message(PEER, "M1", "hi", timestamp=10)
        await client.save_message(GROUP, "M2", "hello", timestamp=20)

        peer = await client.get_chat(PEER)
        assert peer is not None
        assert peer.kind == "user"
        assert peer.contact_name == "Alice" and peer.phone == "492222222222"
        group = await client.get_chat(GROUP)
        assert group is not None
        assert group.kind == "group"
        assert group.subject == "Team"
    finally:
        await client.close()


async def test_delete_chat_history_clears_only_that_chat(tmp_path: Path) -> None:
    client, server, _credentials = await connected_client(tmp_path)
    try:
        await client.save_contact(PEER, "Alice", phone="492222222222")
        for chat in (PEER, GROUP):
            await client.save_message(chat, "M1", "hello", timestamp=10)
            await client.save_message(chat, "M2", "bye", timestamp=20, outgoing=True)
            await client._require_store().set_reaction(chat, "M1", PEER, "\U0001f44d")
        sent_before = len(server.sent)

        await client.delete_chat_history(PEER)

        assert await client.get_chat_history(PEER) == []
        assert await client.reactions(PEER, "M1") == []
        peer = await client.get_chat(PEER)
        assert peer is not None
        assert peer.name == "Alice" and peer.phone == "492222222222"
        assert peer.total_messages == 0 and peer.last_message_at is None

        assert [item.message_id for item in await client.get_chat_history(GROUP)] == ["M2", "M1"]
        assert await client.reactions(GROUP, "M1") == [(PEER, "\U0001f44d")]
        assert len(server.sent) == sent_before

        await client.delete_chat_history("unknown@s.whatsapp.net")
        await client.save_message(PEER, "M1", "hello again", timestamp=30)
        assert [item.text for item in await client.get_chat_history(PEER)] == ["hello again"]
    finally:
        await client.close()


async def test_delete_chat_history_without_connection_fails(tmp_path: Path) -> None:
    client = Client(tmp_path / "bot.session")
    with pytest.raises(ClientError, match="the client is not connected"):
        await client.delete_chat_history(PEER)


async def test_contact_names_and_user_listing(tmp_path: Path) -> None:
    client, server, credentials = await connected_client(tmp_path)
    received: asyncio.Queue[MessageEvent] = asyncio.Queue()
    try:
        client.router.message()(received.put_nowait)
        server.push(
            incoming_text(
                credentials.account,
                "привет",
                peer_identity=credentials.peer_identity,
                one_time=credentials.one_time,
                one_time_id=5,
            )
        )
        await asyncio.wait_for(received.get(), timeout=5)

        await client.set_contact_name(PEER, "Мама")
        chat = await client.get_chat(PEER)
        assert chat is not None and chat.name == "Мама"

        users = await client.get_users()
        assert any(user.jid == PEER for user in users)
        assert await client.get_groups() == []
    finally:
        await client.close()


async def test_user_and_group_listings_are_bounded(tmp_path: Path) -> None:
    client, _server, _credentials = await connected_client(tmp_path)
    try:
        for index in range(3):
            jid = f"4910000000{index:02d}@s.whatsapp.net"
            await client.set_contact_name(jid, f"Contact {index}")
        await client.set_contact_name(GROUP, "Team")

        assert len(await client.get_users()) == 3
        assert len(await client.get_users(limit=1)) == 1
        assert [group.jid for group in await client.get_groups()] == [GROUP]
        assert [group.jid for group in await client.get_groups(limit=1)] == [GROUP]
        assert await client.get_users(limit=0) == []

        with pytest.raises(ValueError):
            await client.get_users(limit=-1)
        with pytest.raises(ValueError):
            await client.get_groups(limit=-1)
    finally:
        await client.close()


async def test_chat_history_and_chats_reject_negative_limits(tmp_path: Path) -> None:
    client, _server, _credentials = await connected_client(tmp_path)
    try:
        await client.save_message(PEER, "M1", "hi")
        assert await client.get_chat_history(PEER, limit=0) == []
        assert await client.get_chats(limit=0) == []

        with pytest.raises(ValueError, match="limit"):
            await client.get_chat_history(PEER, limit=-1)
        with pytest.raises(ValueError, match="limit"):
            await client.get_chats(limit=-1)
    finally:
        await client.close()


async def test_history_paging(tmp_path: Path) -> None:
    client, _server, _credentials = await connected_client(tmp_path)
    try:
        for index in range(5):
            await client._record_outgoing(PEER, f"M{index}", encode_text(f"t{index}"))
        page = await client.get_chat_history(PEER, limit=2)
        assert [message.message_id for message in page] == ["M4", "M3"]
        older = await client.get_chat_history(PEER, limit=2, before_timestamp=page[-1].timestamp)
        assert all(message.message_id not in {"M4", "M3"} for message in older)
    finally:
        await client.close()


async def test_history_paging_with_tied_timestamps(tmp_path: Path) -> None:
    client, _server, _credentials = await connected_client(tmp_path)
    try:
        for message_id in ("M1", "M2", "M3"):
            await client.save_message(PEER, message_id, message_id, timestamp=100)
        await client.save_message(PEER, "M0", "M0", timestamp=99)

        seen: list[str] = []
        before_timestamp: int | None = None
        before_message_id: str | None = None
        while True:
            page = await client.get_chat_history(
                PEER,
                limit=2,
                before_timestamp=before_timestamp,
                before_message_id=before_message_id,
            )
            if not page:
                break
            seen.extend(message.message_id for message in page)
            before_timestamp = page[-1].timestamp
            before_message_id = page[-1].message_id

        assert seen == ["M3", "M2", "M1", "M0"]
    finally:
        await client.close()


async def test_incoming_text_reaches_the_router(tmp_path: Path) -> None:
    client, server, credentials = await connected_client(tmp_path)
    received: asyncio.Queue[MessageEvent] = asyncio.Queue()
    try:
        client.router.message()(received.put_nowait)
        server.push(
            incoming_text(
                credentials.account,
                "hello from a peer",
                peer_identity=credentials.peer_identity,
                one_time=credentials.one_time,
                one_time_id=5,
            )
        )
        event = await asyncio.wait_for(received.get(), timeout=5)
        assert event.text == "hello from a peer"
        assert event.chat_jid == PEER
        assert event.sender_jid == PEER
        assert event.timestamp == 1_700_000_000
        receipts = server.nodes("receipt")
        assert receipts and receipts[0].attrs["type"] == "delivery"
    finally:
        await client.close()


async def test_undecryptable_message_asks_for_a_retry(tmp_path: Path) -> None:
    client, server, _credentials = await connected_client(tmp_path)
    try:
        server.push(
            Node(
                tag="message",
                attrs={"id": "BROKEN", "from": PEER, "t": "1700000000"},
                content=[
                    Node(
                        tag="enc",
                        attrs={"v": "2", "type": "msg", "jid": PEER_DEVICE},
                        content=b"\x33" + b"\x00" * 40,
                    )
                ],
            )
        )
        for _ in range(100):
            if server.nodes("receipt"):
                break
            await asyncio.sleep(0.01)
        receipts = server.nodes("receipt")
        assert receipts
        receipt = receipts[0]
        assert receipt.attrs["type"] == "retry"
        assert receipt.attrs["id"] == "BROKEN"
        assert receipt.attrs["to"] == PEER
        retry = child(receipt, "retry")
        assert retry is not None and retry.attrs["count"] == "1"
        assert child(receipt, "registration") is not None
    finally:
        await client.close()


async def test_send_text_encrypts_for_every_device(tmp_path: Path) -> None:
    client, server, _credentials = await connected_client(tmp_path)
    try:
        result = await client.send_text(PEER, "ping")
        assert result.sent == [PEER_DEVICE]
        assert result.acked is True
        messages = server.nodes("message")
        assert messages and messages[0].attrs["to"] == PEER
        participants = messages[0].content[0]  # type: ignore[index]
        assert participants.tag == "participants"
        enc = participants.content[0].content[0]  # type: ignore[index,union-attr]
        assert enc.attrs["type"] == "pkmsg"
        assert participants.content[0].attrs["jid"] == PEER_DEVICE  # type: ignore[index,union-attr]
        assert messages[0].attrs["phash"].startswith("2:")
    finally:
        await client.close()


@pytest.mark.parametrize(
    "chat_jid, path",
    [(PEER, "private"), (GROUP, "group"), (PEER, "outbox")],
    ids=["deliver-private", "deliver-group", "send-with-outbox"],
)
async def test_failed_local_history_write_is_logged_and_send_still_returns(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    chat_jid: str,
    path: str,
) -> None:
    client, _server, _credentials = await connected_client(tmp_path)
    try:
        store = client._require_store()

        async def failing_save(*_args: object, **_kwargs: object) -> None:
            raise OSError("disk full")

        monkeypatch.setattr(store, "save_message", failing_save)
        with caplog.at_level(logging.WARNING, logger="aiowapy"):
            if path == "outbox":
                result = await client._send_with_outbox(
                    client._require_messenger(),
                    chat_jid,
                    encode_text("secret ping"),
                    wait_for_message=True,
                )
            else:
                result = await client.send_text(chat_jid, "secret ping")
        assert result.acked is True
        warnings = [r for r in caplog.records if r.levelno == logging.WARNING]
        assert warnings, "expected a warning about the outgoing message that was not recorded"
        logged = warnings[0].getMessage()
        assert result.message_id in logged and chat_jid in logged
        assert "secret ping" not in logged and "disk full" not in logged
    finally:
        await client.close()


async def test_retry_request_resends_the_message(tmp_path: Path) -> None:
    client, server, _credentials = await connected_client(tmp_path)
    try:
        result = await client.send_text(PEER, "ping")
        retries_before = len(server.nodes("message"))
        server.push(
            Node(
                tag="receipt",
                attrs={"id": result.message_id, "from": PEER, "type": "retry", "t": "1"},
                content=[
                    Node(
                        tag="retry",
                        attrs={"count": "1", "id": result.message_id, "t": "1", "v": "1"},
                    )
                ],
            )
        )
        for _ in range(100):
            if len(server.nodes("message")) > retries_before:
                break
            await asyncio.sleep(0.01)
        assert len(server.nodes("message")) > retries_before
    finally:
        await client.close()


async def test_retry_from_another_chat_does_not_resend(tmp_path: Path) -> None:
    client, server, _credentials = await connected_client(tmp_path)
    try:
        result = await client.send_text(PEER, "ping")
        sent_before = len(server.nodes("message"))
        server.push(
            Node(
                tag="receipt",
                attrs={
                    "id": result.message_id,
                    "from": "499999999999@s.whatsapp.net",
                    "type": "retry",
                },
                content=[Node(tag="retry", attrs={"count": "1", "id": result.message_id})],
            )
        )
        await asyncio.sleep(0.1)
        assert len(server.nodes("message")) == sent_before
    finally:
        await client.close()


async def test_read_receipts_reach_the_router(tmp_path: Path) -> None:
    client, server, _credentials = await connected_client(tmp_path)
    receipts: asyncio.Queue[ReceiptEvent] = asyncio.Queue()
    try:
        client.router.on(ReceiptEvent)(receipts.put_nowait)
        server.push(
            Node(
                tag="receipt",
                attrs={"id": "M1", "from": PEER, "type": "read", "t": "1700000000"},
            )
        )
        event = await asyncio.wait_for(receipts.get(), timeout=5)
        assert event.receipt_type == "read"
        assert event.message_ids == ("M1",)
    finally:
        await client.close()


async def test_mark_read_sends_a_receipt(tmp_path: Path) -> None:
    client, server, credentials = await connected_client(tmp_path, auto_receipts=False)
    received: asyncio.Queue[MessageEvent] = asyncio.Queue()
    try:
        client.router.message()(received.put_nowait)
        server.push(
            incoming_text(
                credentials.account,
                "hi",
                peer_identity=credentials.peer_identity,
                one_time=credentials.one_time,
                one_time_id=5,
            )
        )
        event = await asyncio.wait_for(received.get(), timeout=5)
        assert server.nodes("receipt") == []
        await client.mark_read(event)
        receipts = server.nodes("receipt")
        assert receipts and receipts[0].attrs["type"] == "read"
    finally:
        await client.close()


async def test_event_mark_read_sends_a_receipt(tmp_path: Path) -> None:
    client, server, credentials = await connected_client(tmp_path, auto_receipts=False)
    received: asyncio.Queue[MessageEvent] = asyncio.Queue()
    try:
        client.router.message()(received.put_nowait)
        server.push(
            incoming_text(
                credentials.account,
                "hi",
                peer_identity=credentials.peer_identity,
                one_time=credentials.one_time,
                one_time_id=5,
            )
        )
        event = await asyncio.wait_for(received.get(), timeout=5)
        assert server.nodes("receipt") == []
        assert event.raw is not None

        await event.mark_read()
        await event.mark_read(receipt_type="delivery")

        expected = {"id": event.message_id, "to": event.raw.attrs["from"]}
        assert [node.attrs for node in server.nodes("receipt")] == [
            {**expected, "type": "read"},
            {**expected, "type": "delivery"},
        ]
    finally:
        await client.close()


async def test_presence_and_typing_helpers(tmp_path: Path) -> None:
    client, server, _credentials = await connected_client(tmp_path)
    try:
        await client.send_presence(available=False)
        await client.subscribe_presence(PEER)
        await client.send_typing(PEER, composing=True)
        presence = server.nodes("presence")
        unavailable = [node for node in presence if node.attrs.get("type") == "unavailable"]
        assert unavailable
        subscribe = [node for node in presence if node.attrs.get("type") == "subscribe"]
        assert subscribe and subscribe[0].attrs["to"] == PEER
        chatstate = server.nodes("chatstate")
        assert chatstate and chatstate[0].content[0].tag == "composing"  # type: ignore[index]
    finally:
        await client.close()


async def test_send_typing_recording_audio_and_stopped_states(tmp_path: Path) -> None:
    client, server, _credentials = await connected_client(tmp_path)
    try:
        await client.send_typing(PEER, composing=True, media="audio")
        await client.send_typing(PEER, composing=False)
        await client.send_typing(PEER, composing=False, media="audio")

        chatstates = server.nodes("chatstate")
        assert len(chatstates) == 3
        assert [node.attrs["to"] for node in chatstates] == [PEER, PEER, PEER]

        children = [node.content[0] for node in chatstates]  # type: ignore[index]
        assert [item.tag for item in children] == ["composing", "paused", "paused"]
        assert children[0].attrs == {"media": "audio"}
        assert "media" not in children[1].attrs
        assert "media" not in children[2].attrs
    finally:
        await client.close()


async def test_connected_and_disconnected_events(tmp_path: Path) -> None:
    credentials = generate_credentials()
    server = FakeServer()
    path = tmp_path / "bot.session"
    await seeded_store(path, credentials)
    client = Client(path, transport_factory=lambda: server, reconnect=False)
    events: list[object] = []
    client.router.on(ConnectedEvent)(events.append)
    client.router.on(DisconnectedEvent)(events.append)
    server.push(Node(tag="success", attrs={"jid": ME}))
    await asyncio.wait_for(client.connect(), timeout=5)
    server.inbox.put_nowait(None)  # drop the connection
    for _ in range(100):
        if any(isinstance(event, DisconnectedEvent) for event in events):
            break
        await asyncio.sleep(0.01)
    await client.close()
    assert any(isinstance(event, ConnectedEvent) for event in events)
    assert any(isinstance(event, DisconnectedEvent) for event in events)


async def test_send_text_without_connection_fails(tmp_path: Path) -> None:
    client = Client(tmp_path / "bot.session")
    with pytest.raises(ClientError):
        await client.send_text(PEER, "hi")


async def test_double_connect_is_rejected(tmp_path: Path) -> None:
    client, _server, _credentials = await connected_client(tmp_path)
    try:
        with pytest.raises(ClientError):
            await client.connect()
    finally:
        await client.close()


class CountingServer(FakeServer):
    """Counts how often the client closes the transport; accepts the login by default."""

    def __init__(self, *, accept: bool = True) -> None:
        super().__init__()
        self.close_calls = 0
        self.reached = asyncio.Event()
        if accept:
            self.push(Node(tag="success", attrs={"jid": ME}))

    async def connect(self) -> None:
        await super().connect()
        self.reached.set()

    async def close(self) -> None:
        await super().close()
        self.close_calls += 1


@pytest.fixture
async def loop_errors() -> AsyncIterator[list[dict[str, object]]]:
    """Collect what asyncio reports for lost tasks and unretrieved exceptions."""
    errors: list[dict[str, object]] = []
    asyncio.get_running_loop().set_exception_handler(lambda _loop, context: errors.append(context))
    yield errors
    gc.collect()
    assert errors == []


async def client_tasks() -> list[str]:
    """Names of the client's tasks, after giving finished ones a chance to leave."""
    for _ in range(10):
        await asyncio.sleep(0)
    names = (task.get_name() for task in asyncio.all_tasks())
    return sorted(name for name in names if name.startswith("wapy-"))


SERVING_TASKS = ["wapy-connect", "wapy-dispatch", "wapy-keepalive"]


@pytest.mark.usefixtures("loop_errors")
@pytest.mark.parametrize("concurrent", [False, True])
async def test_close_twice_disconnects_once(tmp_path: Path, concurrent: bool) -> None:
    path = tmp_path / "bot.session"
    await seeded_store(path, generate_credentials())
    server = CountingServer()
    client = Client(path, transport_factory=lambda: server)
    disconnects: list[DisconnectedEvent] = []
    client.router.on(DisconnectedEvent)(disconnects.append)
    await asyncio.wait_for(client.connect(), timeout=5)
    assert await client_tasks() == SERVING_TASKS
    if concurrent:
        await asyncio.gather(client.close(), client.close())
    else:
        await client.close()
        await client.close()
    assert server.close_calls == 1
    assert disconnects == []
    assert not client.connected
    assert await client_tasks() == []


@pytest.mark.usefixtures("loop_errors")
async def test_close_before_connect_is_harmless(tmp_path: Path) -> None:
    path = tmp_path / "bot.session"
    await seeded_store(path, generate_credentials())
    server = CountingServer()
    client = Client(path, transport_factory=lambda: server)
    await client.close()
    assert server.close_calls == 0
    await asyncio.wait_for(client.connect(), timeout=5)
    assert client.connected
    await client.close()
    assert server.close_calls == 1


@pytest.mark.usefixtures("loop_errors")
async def test_context_manager_closes_after_a_dropped_connection(tmp_path: Path) -> None:
    path = tmp_path / "bot.session"
    await seeded_store(path, generate_credentials())
    first, second = CountingServer(), CountingServer()
    servers = iter([first, second])
    client = Client(path, transport_factory=lambda: next(servers), reconnect_delay=0)
    connects: asyncio.Queue[ConnectedEvent] = asyncio.Queue()
    disconnects: list[DisconnectedEvent] = []
    client.router.on(ConnectedEvent)(connects.put_nowait)
    client.router.on(DisconnectedEvent)(disconnects.append)
    async with client:
        await asyncio.wait_for(connects.get(), timeout=5)
        first.inbox.put_nowait(None)  # drop the connection
        await asyncio.wait_for(connects.get(), timeout=5)
        assert client.connected
        assert await client_tasks() == SERVING_TASKS
        await client.close()  # __aexit__ closes once more
    assert (first.close_calls, second.close_calls) == (1, 1)
    assert [event.reason for event in disconnects] == ["connection closed"]
    assert await client_tasks() == []


@pytest.mark.usefixtures("loop_errors")
async def test_close_while_waiting_to_reconnect(tmp_path: Path) -> None:
    path = tmp_path / "bot.session"
    await seeded_store(path, generate_credentials())
    server = CountingServer()
    servers = iter([server])
    client = Client(
        path,
        transport_factory=lambda: next(servers),
        reconnect_delay=3600,
        max_reconnect_delay=3600,
    )
    disconnects: asyncio.Queue[DisconnectedEvent] = asyncio.Queue()
    client.router.on(DisconnectedEvent)(disconnects.put_nowait)
    await asyncio.wait_for(client.connect(), timeout=5)
    server.inbox.put_nowait(None)  # drop the connection
    await asyncio.wait_for(disconnects.get(), timeout=5)
    assert await client_tasks() == ["wapy-connect"]
    await asyncio.wait_for(client.close(), timeout=5)
    await client.close()
    assert disconnects.empty()
    assert server.close_calls == 1
    assert await client_tasks() == []


@pytest.mark.usefixtures("loop_errors")
async def test_close_from_a_disconnected_handler_stops_reconnecting(tmp_path: Path) -> None:
    path = tmp_path / "bot.session"
    await seeded_store(path, generate_credentials())
    server = CountingServer()
    servers = iter([server])
    client = Client(path, transport_factory=lambda: next(servers), reconnect_delay=3600)
    disconnects: list[DisconnectedEvent] = []

    @client.router.on(DisconnectedEvent)
    async def close(event: DisconnectedEvent) -> None:
        disconnects.append(event)
        await client.close()

    await asyncio.wait_for(client.connect(), timeout=5)
    server.inbox.put_nowait(None)  # drop the connection
    await asyncio.wait_for(client._done.wait(), timeout=5)
    assert await client_tasks() == []
    assert len(disconnects) == 1
    assert server.close_calls == 1


@pytest.mark.usefixtures("loop_errors")
async def test_close_while_connecting_fails_the_pending_connect(tmp_path: Path) -> None:
    path = tmp_path / "bot.session"
    await seeded_store(path, generate_credentials())
    server = CountingServer(accept=False)
    client = Client(path, transport_factory=lambda: server)
    connecting = asyncio.create_task(client.connect())
    await asyncio.wait_for(server.reached.wait(), timeout=5)
    await client.close()
    with pytest.raises(ClientError, match="closed while connecting"):
        await asyncio.wait_for(connecting, timeout=5)
    await client.close()
    assert server.close_calls == 1
    assert await client_tasks() == []


@pytest.mark.usefixtures("loop_errors")
@pytest.mark.parametrize("step", ["open", "load_creds"])
async def test_close_while_opening_the_store_fails_the_pending_connect(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, step: str
) -> None:
    path = tmp_path / "bot.session"
    await seeded_store(path, generate_credentials())
    entered, release = asyncio.Event(), asyncio.Event()
    stores: list[SessionStore] = []
    original = getattr(SessionStore, step)

    async def paused(store: SessionStore) -> object:
        stores.append(store)
        entered.set()
        await release.wait()
        return await original(store)

    monkeypatch.setattr(SessionStore, step, paused)
    server = CountingServer()
    client = Client(path, transport_factory=lambda: server)
    connecting = asyncio.create_task(client.connect())
    await asyncio.wait_for(entered.wait(), timeout=5)
    closing = asyncio.create_task(client.close())
    asyncio.get_running_loop().call_soon(release.set)  # runs after close() has started
    with pytest.raises(ClientError, match="closed while connecting"):
        await asyncio.wait_for(connecting, timeout=5)
    await asyncio.wait_for(closing, timeout=5)
    assert [store._conn for store in stores] == [None]
    assert not server.reached.is_set()
    assert await client_tasks() == []


@pytest.mark.usefixtures("loop_errors")
async def test_close_from_a_connected_handler_is_not_a_failure(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    path = tmp_path / "bot.session"
    await seeded_store(path, generate_credentials())
    server = CountingServer()
    client = Client(path, transport_factory=lambda: server)
    connect_returned = asyncio.Event()
    disconnects: list[DisconnectedEvent] = []
    client.router.on(DisconnectedEvent)(disconnects.append)

    @client.router.on(ConnectedEvent)
    async def close(_event: ConnectedEvent) -> None:
        await connect_returned.wait()
        await client.close()

    await asyncio.wait_for(client.connect(), timeout=5)
    connect_returned.set()
    await asyncio.wait_for(client._done.wait(), timeout=5)
    assert await client_tasks() == []
    assert disconnects == []
    assert server.close_calls == 1
    assert [record for record in caplog.records if record.levelname == "ERROR"] == []


async def test_send_text_to_a_group_uses_sender_keys(tmp_path: Path) -> None:
    client, server, _credentials = await connected_client(tmp_path)
    try:
        result = await client.send_text(GROUP, "hello group")
        assert result.acked is True
        node = server.nodes("message")[-1]
        assert node.attrs["to"] == GROUP
        assert node.attrs["phash"].startswith("2:")
        kinds = [item.attrs["type"] for item in node.content if item.tag == "enc"]
        assert kinds == ["skmsg"]
    finally:
        await client.close()


async def test_incoming_group_message_is_decrypted(tmp_path: Path) -> None:
    from aiowapy.crypto.sender_key import SenderKeyState, distribution_message, encrypt
    from aiowapy.protocol.messages import encode_sender_key_distribution, group_enc_node

    client, server, credentials = await connected_client(tmp_path)
    received: asyncio.Queue[MessageEvent] = asyncio.Queue()
    try:
        client.router.message()(received.put_nowait)

        sender_state = SenderKeyState.create(key_id=5)
        skdm = encode_sender_key_distribution(GROUP, distribution_message(sender_state))
        peer = generate_keypair()
        state = initiator_session(
            peer,
            credentials.account.identity_public,
            credentials.account.signed_pre_key.key_pair.public,
            credentials.one_time.public,
            signed_pre_key_id=credentials.account.signed_pre_key.key_id,
            pre_key_id=5,
        )
        envelope = prekey_message(state, signal_encrypt(state, skdm), registration_id=9)
        server.push(
            Node(
                tag="message",
                attrs={"id": "G-1", "from": GROUP, "participant": PEER, "t": "1700000001"},
                content=[
                    Node(
                        tag="enc",
                        attrs={"v": "2", "type": "pkmsg", "jid": PEER_DEVICE},
                        content=envelope,
                    ),
                    group_enc_node(encrypt(sender_state, encode_text("group hello"))),
                ],
            )
        )
        event = await asyncio.wait_for(received.get(), timeout=5)
        assert event.text == "group hello"
        assert event.chat_jid == GROUP
        assert event.sender_jid == PEER
    finally:
        await client.close()


class FakeMediaTransport:
    def __init__(self) -> None:
        self.posts: list[tuple[str, bytes, dict[str, str]]] = []
        self.download_payload = b""

    async def post(self, url: str, data: bytes, headers: dict[str, str]) -> bytes:
        self.posts.append((url, data, headers))
        return b'{"url": "https://mmg.example/blob", "direct_path": "/v/t62/blob"}'

    async def get(self, url: str) -> bytes:
        return self.download_payload


async def test_send_image_uploads_and_sends(tmp_path: Path) -> None:
    credentials = generate_credentials()
    server = FakeServer()
    media = FakeMediaTransport()
    path = tmp_path / "bot.session"
    await seeded_store(path, credentials)
    client = Client(path, transport_factory=lambda: server, media_transport=media)
    server.push(Node(tag="success", attrs={"jid": ME}))
    await asyncio.wait_for(client.connect(), timeout=5)
    try:
        picture = b"\x89PNG" + b"x" * 64
        result = await client.send_image(PEER, picture, caption="look")
        assert result.acked is True
        node = server.nodes("message")[-1]
        assert node.attrs["type"] == "image"
        url, payload, _headers = media.posts[0]
        assert "mms/image/" in url
        assert len(payload) > len(picture)
    finally:
        await client.close()


async def test_download_media_decrypts(tmp_path: Path) -> None:
    import hashlib

    from aiowapy.crypto.media import encrypt_media
    from aiowapy.protocol.media import MEDIA_IMAGE, MediaInfo

    credentials = generate_credentials()
    server = FakeServer()
    media = FakeMediaTransport()
    path = tmp_path / "bot.session"
    await seeded_store(path, credentials)
    client = Client(path, transport_factory=lambda: server, media_transport=media)
    server.push(Node(tag="success", attrs={"jid": ME}))
    await asyncio.wait_for(client.connect(), timeout=5)
    try:
        plaintext = b"attachment bytes"
        media_key = b"\x07" * 32
        encrypted = encrypt_media(media_key, MEDIA_IMAGE, plaintext)
        media.download_payload = encrypted.payload
        info = MediaInfo(
            media_type=MEDIA_IMAGE,
            mime_type="image/png",
            url="https://mmg.example/blob",
            direct_path="/v/t62/blob",
            media_key=media_key,
            file_sha256=hashlib.sha256(plaintext).digest(),
            file_enc_sha256=encrypted.file_enc_sha256,
            file_length=len(plaintext),
        )
        assert await client.download_media(info) == plaintext
    finally:
        await client.close()


async def test_group_helpers_use_the_group_service(tmp_path: Path) -> None:
    client, server, _credentials = await connected_client(tmp_path)
    try:
        info = await client.group_info(GROUP)
        assert info.jid == GROUP
        assert info.subject == "Team"
        participants = await client.update_group_participants(GROUP, "add", [PEER])
        assert [item.jid for item in participants] == [PEER]
    finally:
        await client.close()


async def test_app_state_keys_are_stored_and_synced(tmp_path: Path) -> None:
    from aiowapy.crypto.primitives import hkdf
    from aiowapy.pb import bytes_field, message_field, varint_field
    from aiowapy.protocol.appstate import expand_keys

    client, server, credentials = await connected_client(tmp_path)
    try:
        key_id = b"\x09\x08\x07\x06"
        key_data = bytes(range(32))
        share = message_field(
            1,
            bytes_field(1, bytes_field(1, key_id)) + bytes_field(2, bytes_field(1, key_data)),
        )
        protocol = varint_field(2, 6) + bytes_field(7, share)
        payload = message_field(12, protocol)

        peer = generate_keypair()
        state = initiator_session(
            peer,
            credentials.account.identity_public,
            credentials.account.signed_pre_key.key_pair.public,
            credentials.one_time.public,
            signed_pre_key_id=credentials.account.signed_pre_key.key_id,
            pre_key_id=5,
        )
        envelope = prekey_message(state, signal_encrypt(state, payload), registration_id=9)
        server.push(
            Node(
                tag="message",
                attrs={"id": "KEY-1", "from": PEER, "t": "1"},
                content=[
                    Node(
                        tag="enc",
                        attrs={"v": "2", "type": "pkmsg", "jid": PEER_DEVICE},
                        content=envelope,
                    )
                ],
            )
        )
        for _ in range(100):
            if client._store is not None:
                stored = await client._store.get_app_state_key(key_id)
                if stored == key_data:
                    break
            await asyncio.sleep(0.01)
        assert client._store is not None
        assert await client._store.get_app_state_key(key_id) == key_data
        assert expand_keys(key_data).value_mac != hkdf(key_data, 32, b"x")
    finally:
        await client.close()


async def test_reconnect_after_a_dropped_connection(tmp_path: Path) -> None:
    credentials = generate_credentials()
    server = FakeServer()
    path = tmp_path / "bot.session"
    await seeded_store(path, credentials)
    client = Client(
        path,
        transport_factory=lambda: server,
        push_name="bot",
        reconnect_delay=0.05,
        max_reconnect_delay=0.05,
    )
    connects: list[ConnectedEvent] = []
    client.router.on(ConnectedEvent)(connects.append)
    server.push(Node(tag="success", attrs={"jid": ME}))
    await asyncio.wait_for(client.connect(), timeout=5)
    try:
        server.inbox.put_nowait(None)  # drop the connection
        for _ in range(200):
            if connects:
                break
            await asyncio.sleep(0.01)
        server.push(Node(tag="success", attrs={"jid": ME}))
        for _ in range(200):
            if client.connected and connects:
                break
            await asyncio.sleep(0.01)
        assert connects, "the client never reconnected"
        assert client.connected
    finally:
        await client.close()


class RefusingServer(FakeServer):
    """A server that cannot be reached."""

    async def connect(self) -> None:
        raise ConnectionError("refused by the test")


def accepting_server() -> FakeServer:
    server = FakeServer()
    server.push(Node(tag="success", attrs={"jid": ME}))
    return server


@pytest.fixture
def backoff(monkeypatch: pytest.MonkeyPatch) -> list[float]:
    """Record the delays the connection loop asks for, without waiting for them."""
    delays: list[float] = []
    real_sleep = asyncio.sleep

    async def fake_sleep(delay: float) -> None:
        task = asyncio.current_task()
        if task is not None and task.get_name() == "wapy-connect":
            delays.append(delay)
            delay = 0
        await real_sleep(delay)

    monkeypatch.setattr(asyncio, "sleep", fake_sleep)
    return delays


@pytest.mark.parametrize(
    ("options", "expected"),
    [
        ({}, [1.0, 2.0, 4.0, 8.0, 16.0, 30.0, 30.0]),
        ({"reconnect_delay": 0.5, "max_reconnect_delay": 3.0}, [0.5, 1.0, 2.0, 3.0, 3.0]),
        ({"reconnect_delay": 2.0, "max_reconnect_delay": 8.0}, [2.0, 4.0, 8.0, 8.0]),
    ],
)
async def test_reconnect_delay_doubles_up_to_the_maximum(
    tmp_path: Path, backoff: list[float], options: dict[str, float], expected: list[float]
) -> None:
    path = tmp_path / "bot.session"
    await seeded_store(path, generate_credentials())
    servers = iter([*(RefusingServer() for _ in expected), accepting_server()])
    client = Client(path, transport_factory=lambda: next(servers), **options)
    try:
        await asyncio.wait_for(client.connect(), timeout=5)
        assert backoff == expected
    finally:
        await client.close()


class FakeClock:
    """Stands in for the `time` module that the client reads."""

    def __init__(self) -> None:
        self.now = 1000.0

    def monotonic(self) -> float:
        return self.now

    def time(self) -> float:
        return time.time()


@pytest.fixture
def clock(monkeypatch: pytest.MonkeyPatch) -> FakeClock:
    fake = FakeClock()
    monkeypatch.setattr("aiowapy.client.time", fake)
    return fake


async def test_reconnect_delay_restarts_after_a_stable_connection(
    tmp_path: Path, backoff: list[float], clock: FakeClock
) -> None:
    path = tmp_path / "bot.session"
    await seeded_store(path, generate_credentials())
    first, second, third = accepting_server(), accepting_server(), accepting_server()
    servers = iter([RefusingServer(), RefusingServer(), first, RefusingServer(), second, third])
    client = Client(path, transport_factory=lambda: next(servers))
    connects: asyncio.Queue[ConnectedEvent] = asyncio.Queue()
    client.router.on(ConnectedEvent)(connects.put_nowait)
    try:
        await asyncio.wait_for(client.connect(), timeout=5)
        await asyncio.wait_for(connects.get(), timeout=5)
        assert backoff == [1.0, 2.0]

        backoff.clear()
        clock.now += STABLE_CONNECTION_TIME
        first.inbox.put_nowait(None)  # drop the connection
        await asyncio.wait_for(connects.get(), timeout=5)
        assert backoff == [1.0, 2.0]

        backoff.clear()
        clock.now += STABLE_CONNECTION_TIME
        second.inbox.put_nowait(None)
        await asyncio.wait_for(connects.get(), timeout=5)
        assert backoff == [1.0]
    finally:
        await client.close()


@pytest.mark.parametrize("uptime", [0.0, STABLE_CONNECTION_TIME - 1])
async def test_reconnect_delay_keeps_growing_when_logins_are_dropped_early(
    tmp_path: Path, backoff: list[float], clock: FakeClock, uptime: float
) -> None:
    path = tmp_path / "bot.session"
    await seeded_store(path, generate_credentials())
    accepting = [accepting_server() for _ in range(8)]
    servers = iter(accepting)
    client = Client(path, transport_factory=lambda: next(servers))
    connects: asyncio.Queue[ConnectedEvent] = asyncio.Queue()
    client.router.on(ConnectedEvent)(connects.put_nowait)
    try:
        await asyncio.wait_for(client.connect(), timeout=5)
        await asyncio.wait_for(connects.get(), timeout=5)
        for server in accepting[:-1]:
            clock.now += uptime
            server.inbox.put_nowait(None)  # drop the connection
            await asyncio.wait_for(connects.get(), timeout=5)
        assert backoff == [1.0, 2.0, 4.0, 8.0, 16.0, 30.0, 30.0]
    finally:
        await client.close()


async def test_reconnect_disabled_stops_after_a_dropped_connection(
    tmp_path: Path, backoff: list[float]
) -> None:
    path = tmp_path / "bot.session"
    await seeded_store(path, generate_credentials())
    server = accepting_server()
    servers = iter([server])
    client = Client(path, transport_factory=lambda: next(servers), reconnect=False)
    disconnects: list[DisconnectedEvent] = []
    client.router.on(DisconnectedEvent)(disconnects.append)
    try:
        await asyncio.wait_for(client.connect(), timeout=5)
        server.inbox.put_nowait(None)  # drop the connection
        await asyncio.wait_for(client.run(), timeout=5)
        assert [event.reason for event in disconnects] == ["connection closed"]
        assert backoff == []
    finally:
        await client.close()


@pytest.mark.parametrize("code", ["401", "403", "409"])
async def test_logged_out_code_never_schedules_a_reconnect(
    tmp_path: Path, backoff: list[float], code: str
) -> None:
    path = tmp_path / "bot.session"
    await seeded_store(path, generate_credentials())
    server = accepting_server()
    servers = iter([server])
    client = Client(path, transport_factory=lambda: next(servers))
    disconnects: list[DisconnectedEvent] = []
    client.router.on(DisconnectedEvent)(disconnects.append)
    try:
        await asyncio.wait_for(client.connect(), timeout=5)
        server.push(Node(tag="stream:error", attrs={"code": code}))
        await asyncio.wait_for(client.run(), timeout=5)
        assert [event.reason for event in disconnects] == [f"stream error {code}"]
        assert backoff == []
    finally:
        await client.close()


async def test_logged_out_stream_error_stops_reconnecting(tmp_path: Path) -> None:
    credentials = generate_credentials()
    server = FakeServer()
    path = tmp_path / "bot.session"
    await seeded_store(path, credentials)
    client = Client(
        path,
        transport_factory=lambda: server,
        reconnect_delay=0.05,
        max_reconnect_delay=0.05,
    )
    disconnects: list[DisconnectedEvent] = []
    server.push(Node(tag="success", attrs={"jid": ME}))
    await asyncio.wait_for(client.connect(), timeout=5)
    client.router.on(DisconnectedEvent)(disconnects.append)
    server.push(Node(tag="stream:error", attrs={"code": "401"}))
    for _ in range(200):
        if disconnects:
            break
        await asyncio.sleep(0.01)
    await asyncio.wait_for(client.run(), timeout=5)
    assert disconnects and "401" in disconnects[-1].reason
    assert not client.connected
    await client.close()


async def incoming_payload(
    credentials: Credentials,
    payload: bytes,
    *,
    message_id: str,
    one_time_id: int = 5,
    attrs: dict[str, str] | None = None,
) -> Node:
    peer = credentials.peer_identity
    state = initiator_session(
        peer,
        credentials.account.identity_public,
        credentials.account.signed_pre_key.key_pair.public,
        credentials.one_time.public,
        signed_pre_key_id=credentials.account.signed_pre_key.key_id,
        pre_key_id=one_time_id,
    )
    body = prekey_message(state, signal_encrypt(state, payload), registration_id=9)
    return Node(
        tag="message",
        attrs={"id": message_id, "from": PEER, "t": "1700000100", "type": "text", **(attrs or {})},
        content=[
            Node(
                tag="enc",
                attrs={"v": "2", "type": "pkmsg", "jid": PEER_DEVICE},
                content=body,
            )
        ],
    )


async def test_incoming_reaction_is_stored_and_dispatched(tmp_path: Path) -> None:
    from aiowapy.events import ReactionEvent
    from aiowapy.protocol.messages import encode_reaction

    client, server, credentials = await connected_client(tmp_path)
    events: asyncio.Queue[ReactionEvent] = asyncio.Queue()
    try:
        client.router.on(ReactionEvent)(events.put_nowait)
        node = await incoming_payload(
            credentials,
            encode_reaction(PEER, "TARGET-1", "\U0001f44d"),
            message_id="R-1",
        )
        server.push(node)
        event = await asyncio.wait_for(events.get(), timeout=5)
        assert event.message_id == "TARGET-1"
        assert event.text == "\U0001f44d"
        assert event.sender_jid == PEER
        assert await client.reactions(PEER, "TARGET-1") == [(PEER, "\U0001f44d")]
    finally:
        await client.close()


async def test_incoming_edit_and_revoke_update_the_stored_message(tmp_path: Path) -> None:
    from aiowapy.events import EditEvent, RevokeEvent
    from aiowapy.protocol.messages import encode_edit, encode_revoke

    client, server, credentials = await connected_client(tmp_path)
    edits: asyncio.Queue[EditEvent] = asyncio.Queue()
    revokes: asyncio.Queue[RevokeEvent] = asyncio.Queue()
    try:
        client.router.on(EditEvent)(edits.put_nowait)
        client.router.on(RevokeEvent)(revokes.put_nowait)
        await client.save_message(PEER, "M-1", "old text", sender_jid=PEER, timestamp=1000)

        peer = credentials.peer_identity
        state = initiator_session(
            peer,
            credentials.account.identity_public,
            credentials.account.signed_pre_key.key_pair.public,
            credentials.one_time.public,
            signed_pre_key_id=credentials.account.signed_pre_key.key_id,
            pre_key_id=5,
        )
        edit_body = prekey_message(
            state, signal_encrypt(state, encode_edit(PEER, "M-1", "new text")), registration_id=9
        )
        server.push(
            Node(
                tag="message",
                attrs={"id": "E-1", "from": PEER, "t": "1700000100"},
                content=[
                    Node(
                        tag="enc",
                        attrs={"v": "2", "type": "pkmsg", "jid": PEER_DEVICE},
                        content=edit_body,
                    )
                ],
            )
        )
        edit = await asyncio.wait_for(edits.get(), timeout=5)
        assert edit.text == "new text"
        stored = await client.get_message(PEER, "M-1")
        assert stored is not None and stored.text == "new text"

        server.push(
            Node(
                tag="message",
                attrs={"id": "V-1", "from": PEER, "t": "1700000101"},
                content=[
                    Node(
                        tag="enc",
                        attrs={"v": "2", "type": "msg", "jid": PEER_DEVICE},
                        content=signal_encrypt(state, encode_revoke(PEER, "M-1")),
                    )
                ],
            )
        )
        revoke = await asyncio.wait_for(revokes.get(), timeout=5)
        assert revoke.message_id == "M-1"
        removed = await client.get_message(PEER, "M-1")
        assert removed is not None and removed.text is None
    finally:
        await client.close()


async def test_send_reaction_edit_and_revoke(tmp_path: Path) -> None:
    client, server, _credentials = await connected_client(tmp_path)
    try:
        reaction = await client.send_reaction(PEER, "M-1", "\U0001f44d")
        node = server.nodes("message")[-1]
        assert node.attrs["type"] == "reaction"
        assert node.attrs["id"] == reaction.message_id
        assert node.content[0].content[0].tag == "to"  # type: ignore[index]
        assert node.content[0].content[0].content[0].tag == "enc"  # type: ignore[index]

        await client.edit_message(PEER, "M-1", "fixed")
        assert server.nodes("message")[-1].attrs["type"] == "text"

        await client.revoke_message(PEER, "M-1")
        assert server.nodes("message")[-1].attrs["type"] == "text"
    finally:
        await client.close()


@pytest.mark.parametrize("chat", [PEER, GROUP])
async def test_outgoing_edit_and_revoke_update_the_stored_message(
    tmp_path: Path, chat: str
) -> None:
    client, _server, _credentials = await connected_client(tmp_path)
    try:
        sent = await client.send_text(chat, "helo")

        await client.edit_message(chat, sent.message_id, "hello")
        history = await client.get_chat_history(chat)
        assert [(m.message_id, m.text) for m in history] == [(sent.message_id, "hello")]

        await client.revoke_message(chat, sent.message_id)
        history = await client.get_chat_history(chat)
        assert [(m.message_id, m.text) for m in history] == [(sent.message_id, None)]

        # Neither a late edit nor a replay of the history brings the text back.
        await client.edit_message(chat, sent.message_id, "again")
        await client.save_message(chat, sent.message_id, "helo", outgoing=True)
        stored = await client.get_message(chat, sent.message_id)
        assert stored is not None and stored.text is None
    finally:
        await client.close()


async def test_outgoing_edit_and_revoke_of_a_message_that_is_not_stored(tmp_path: Path) -> None:
    client, _server, _credentials = await connected_client(tmp_path)
    try:
        await client.edit_message(PEER, "OLD-1", "new text")
        await client.revoke_message(PEER, "OLD-2")
        assert await client.get_chat_history(PEER) == []

        # The revoke is remembered for when the message arrives with the history.
        await client.save_message(PEER, "OLD-2", "secret", outgoing=True)
        stored = await client.get_message(PEER, "OLD-2")
        assert stored is not None and stored.text is None
    finally:
        await client.close()


@pytest.mark.parametrize("chat", [PEER, GROUP])
async def test_outgoing_reaction_is_stored_for_the_target_message(
    tmp_path: Path, chat: str
) -> None:
    own = "491111111111@s.whatsapp.net"  # ME without the device number
    client, _server, _credentials = await connected_client(tmp_path)
    try:
        sent = await client.send_text(chat, "hello")

        await client.send_reaction(chat, sent.message_id, "\U0001f44d")
        assert await client.reactions(chat, sent.message_id) == [(own, "\U0001f44d")]

        # Reacting again replaces our reaction and leaves the ones of other people alone.
        assert client._store is not None
        await client._store.set_reaction(chat, sent.message_id, PEER, "\U0001f389")
        await client.send_reaction(chat, sent.message_id, "\U0001f602")
        assert sorted(await client.reactions(chat, sent.message_id)) == sorted(
            [(own, "\U0001f602"), (PEER, "\U0001f389")]
        )

        await client.send_reaction(chat, sent.message_id, "")
        assert await client.reactions(chat, sent.message_id) == [(PEER, "\U0001f389")]

        history = await client.get_chat_history(chat)
        assert [(m.message_id, m.text) for m in history] == [(sent.message_id, "hello")]
    finally:
        await client.close()


async def test_own_reaction_from_another_device_shares_one_row(tmp_path: Path) -> None:
    from aiowapy.events import ReactionEvent
    from aiowapy.protocol.messages import encode_reaction

    own = "491111111111@s.whatsapp.net"  # ME without the device number
    client, server, credentials = await connected_client(tmp_path)
    events: asyncio.Queue[ReactionEvent] = asyncio.Queue()
    try:
        client.router.on(ReactionEvent)(events.put_nowait)
        node = await incoming_payload(
            credentials,
            encode_reaction(GROUP, "TARGET-1", "\U0001f44d"),
            message_id="R-1",
            attrs={"from": GROUP, "participant": "491111111111:2@s.whatsapp.net"},
        )
        server.push(node)
        event = await asyncio.wait_for(events.get(), timeout=5)
        chat = event.chat_jid
        assert chat == GROUP
        assert await client.reactions(chat, "TARGET-1") == [(own, "\U0001f44d")]

        await client.send_reaction(chat, "TARGET-1", "\U0001f602")
        assert await client.reactions(chat, "TARGET-1") == [(own, "\U0001f602")]

        await client.send_reaction(chat, "TARGET-1", "")
        assert await client.reactions(chat, "TARGET-1") == []
    finally:
        await client.close()


async def test_reply_carries_a_quote(tmp_path: Path) -> None:
    from aiowapy.protocol.messages import parse_message

    client, server, _credentials = await connected_client(tmp_path)
    try:
        await client.save_message(PEER, "ORIGINAL", "question", sender_jid=PEER, timestamp=1000)
        reference = await client._quote_ref(PEER, "ORIGINAL")
        from aiowapy.protocol.messages import encode_text, parse_message

        parsed = parse_message(encode_text("answer", quote=reference))
        assert parsed.text == "answer"
        assert parsed.quote is not None
        assert parsed.quote.message_id == "ORIGINAL"
        assert parsed.quote.text == "question"
    finally:
        await client.close()


async def test_incoming_history_chunk_is_stored(tmp_path: Path) -> None:
    import gzip

    from aiowapy.events import HistorySyncEvent
    from aiowapy.pb import bytes_field, varint_field
    from aiowapy.protocol.history import encode_conversation, encode_history_message
    from aiowapy.protocol.messages import encode_text

    client, server, credentials = await connected_client(tmp_path)
    events: asyncio.Queue[HistorySyncEvent] = asyncio.Queue()
    try:
        client.router.on(HistorySyncEvent)(events.put_nowait)

        inner = encode_history_message(
            PEER, "H-1", encode_text("old message"), timestamp=1234, participant=PEER
        )
        blob = bytes_field(2, encode_conversation(PEER, [inner], name="Alice"))
        blob += varint_field(6, 100)  # progress: this is the last chunk
        notification = bytes_field(11, gzip.compress(blob)) + varint_field(9, 100)
        protocol = varint_field(2, 5) + bytes_field(6, notification)

        server.push(
            await incoming_payload(credentials, bytes_field(12, protocol), message_id="HS-1")
        )
        event = await asyncio.wait_for(events.get(), timeout=5)
        assert event.messages == 1
        assert event.has_more is False

        history = await client.get_chat_history(PEER)
        assert [message.text for message in history] == ["old message"]
        assert history[0].timestamp == 1234
    finally:
        await client.close()


async def test_download_stored_rejects_text_only_message(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    client, _server, _credentials = await connected_client(tmp_path)
    try:
        await client.save_message(PEER, "TEXT-1", "plain text", sender_jid=PEER, timestamp=1000)
        stored = await client.get_message(PEER, "TEXT-1")
        assert stored is not None
        assert stored.media is None

        async def unexpected_download(*_args: object, **_kwargs: object) -> bytes:
            raise AssertionError("download_media should not be called for a text-only message")

        monkeypatch.setattr(client, "download_media", unexpected_download)
        with pytest.raises(ClientError, match="no attachment"):
            await client.download_stored(stored)
    finally:
        await client.close()


def test_session_path_resolution_and_workdir(tmp_path: Path) -> None:
    # Bare name and explicit .session resolve identically without double-appending.
    c1 = Client("bot", workdir=tmp_path)
    c2 = Client("bot.session", workdir=tmp_path)
    assert c1._path == tmp_path / "bot.session"
    assert c2._path == tmp_path / "bot.session"

    # Nested relative path creates missing parent directories under workdir.
    nested = Client("accounts/prod/bot", workdir=tmp_path)
    assert nested._path == tmp_path / "accounts" / "prod" / "bot.session"
    assert nested._path.parent.is_dir()

    # Absolute paths ignore workdir.
    other = tmp_path / "abs" / "main"
    c_abs = Client(other, workdir=tmp_path / "ignored")
    assert c_abs._path == tmp_path / "abs" / "main.session"
    assert not (tmp_path / "ignored").exists()

    # Existing .session file is reused cleanly.
    existing = tmp_path / "reuse.session"
    existing.write_bytes(b"sqlite")
    c_reuse = Client(tmp_path / "reuse")
    assert c_reuse._path == existing
    assert existing.read_bytes() == b"sqlite"


@pytest.mark.parametrize(
    "bad_name",
    ["", "   ", ".", "..", "dir/", ".session", "bot.txt", "bot.db", "sub/bot.sqlite"],
)
def test_session_path_validation_leaves_filesystem_unchanged(tmp_path: Path, bad_name: str) -> None:
    target_dir = tmp_path / "sessions"
    with pytest.raises(ValueError):
        Client(bad_name, workdir=target_dir)
    assert not target_dir.exists()


def test_session_path_rejects_existing_extensionless_file(tmp_path: Path) -> None:
    legacy = tmp_path / "legacy"
    legacy.write_bytes(b"old-data")
    with pytest.raises(ValueError, match="-wal"):
        Client(legacy)
    assert legacy.exists()
    assert not (tmp_path / "legacy.session").exists()

    # When both names exist, refuse to guess or overwrite either file.
    modern = tmp_path / "legacy.session"
    modern.write_bytes(b"new-data")
    with pytest.raises(ValueError, match="both"):
        Client(legacy)
    assert legacy.read_bytes() == b"old-data"
    assert modern.read_bytes() == b"new-data"


@pytest.mark.parametrize("session_arg", ["bot", "bot.session"])
def test_session_path_rejects_existing_directory(tmp_path: Path, session_arg: str) -> None:
    sessions = tmp_path / "sessions"
    existing_dir = sessions / "bot.session"
    existing_dir.mkdir(parents=True)
    existing_dir.chmod(0o755)
    marker = existing_dir / "keep.txt"
    marker.write_text("preserve me", encoding="utf-8")

    before_mode = existing_dir.stat().st_mode & 0o777
    with pytest.raises(ValueError, match="directory"):
        Client(session_arg, workdir=sessions)

    assert existing_dir.is_dir()
    assert (existing_dir.stat().st_mode & 0o777) == before_mode
    assert marker.read_text(encoding="utf-8") == "preserve me"


async def test_group_mentions_outgoing_incoming_and_retry(tmp_path: Path) -> None:
    from aiowapy.crypto.sender_key import SenderKeyState, distribution_message, encrypt
    from aiowapy.protocol.messages import (
        MessageError,
        encode_sender_key_distribution,
        group_enc_node,
        parse_message,
    )

    lid = "123456789012345@lid"
    credentials = generate_credentials()
    server = FakeServer()
    media = FakeMediaTransport()
    path = tmp_path / "bot.session"
    await seeded_store(path, credentials)
    store = SessionStore(path)
    await store.open()
    one_time = generate_keypair()
    await store.add_prekeys([(5, pack_key_pair(one_time.private, one_time.public))])
    await store.close()

    client = Client(
        path,
        transport_factory=lambda: server,
        media_transport=media,
        auto_receipts=False,
    )
    server.push(Node(tag="success", attrs={"jid": ME}))
    await asyncio.wait_for(client.connect(), timeout=5)
    received: asyncio.Queue[MessageEvent] = asyncio.Queue()
    try:
        client.router.message()(received.put_nowait)

        # Outgoing text, quoted reply, send_group_text, and media captions preserve mentions.
        await client.save_message(GROUP, "ORIG-1", "hello", sender_jid=PEER, timestamp=100)
        res_text = await client.send_text(GROUP, "hi @peer", mentions=[PEER_DEVICE, lid])
        res_reply = await client.send_text(
            GROUP, "reply @peer", quote="ORIG-1", mentions=[PEER_DEVICE]
        )
        res_group = await client.send_group_text(GROUP, "team @peer", mentions=[PEER])
        res_img = await client.send_image(
            GROUP, b"img", caption="pic @peer", mentions=[PEER_DEVICE]
        )
        res_vid = await client.send_video(GROUP, b"vid", caption="vid @peer", mentions=[lid])
        res_doc = await client.send_document(
            GROUP, b"doc", file_name="a.txt", caption="doc @peer", mentions=[PEER_DEVICE, lid]
        )

        parsed_text = parse_message(client._outbox[res_text.message_id].payload)
        assert parsed_text.mentions == (PEER, lid)
        assert parsed_text.quote is None

        parsed_reply = parse_message(client._outbox[res_reply.message_id].payload)
        assert parsed_reply.mentions == (PEER,)
        assert parsed_reply.quote is not None and parsed_reply.quote.message_id == "ORIG-1"

        assert parse_message(client._outbox[res_group.message_id].payload).mentions == (PEER,)
        assert parse_message(client._outbox[res_img.message_id].payload).mentions == (PEER,)
        assert parse_message(client._outbox[res_vid.message_id].payload).mentions == (lid,)
        assert parse_message(client._outbox[res_doc.message_id].payload).mentions == (PEER, lid)

        # Bare string or invalid mention fails before any upload or send.
        uploads_before = len(media.posts)
        with pytest.raises(MessageError):
            await client.send_image(GROUP, b"img", caption="bad", mentions=PEER)  # type: ignore[arg-type]
        assert len(media.posts) == uploads_before

        # Incoming group message carries parsed mentions on MessageEvent.
        sender_state = SenderKeyState.create(key_id=7)
        skdm = encode_sender_key_distribution(GROUP, distribution_message(sender_state))
        peer_kp = generate_keypair()
        state = initiator_session(
            peer_kp,
            credentials.identity_public,
            credentials.signed_pre_key.key_pair.public,
            one_time.public,
            signed_pre_key_id=credentials.signed_pre_key.key_id,
            pre_key_id=5,
        )
        envelope = prekey_message(state, signal_encrypt(state, skdm), registration_id=9)
        body = encode_text("ping @me", mentions=[ME, lid])
        server.push(
            Node(
                tag="message",
                attrs={"id": "G-MENTION", "from": GROUP, "participant": PEER, "t": "1700000002"},
                content=[
                    Node(
                        tag="enc",
                        attrs={"v": "2", "type": "pkmsg", "jid": PEER_DEVICE},
                        content=envelope,
                    ),
                    group_enc_node(encrypt(sender_state, body)),
                ],
            )
        )
        event = await asyncio.wait_for(received.get(), timeout=5)
        assert event.text == "ping @me"
        assert event.mentions == ("491111111111@s.whatsapp.net", lid)
    finally:
        await client.close()


class _StubMedia:
    async def upload(self, data: bytes, media_type: str, **details: Any) -> MediaInfo:
        return MediaInfo(
            media_type=media_type,
            url="https://media.example/x",
            direct_path="/x",
            media_key=b"k" * 32,
            file_sha256=b"s" * 32,
            file_enc_sha256=b"e" * 32,
            file_length=len(data),
            mime_type=details["mime_type"],
            caption=details["caption"],
            file_name=details["file_name"],
        )


def _context_info(payload: bytes) -> dict[int, bytes]:
    """The `ContextInfo` of a media `Message`; empty when it has none."""
    (values,) = parse_fields(payload).values()
    body = values[0]
    assert isinstance(body, bytes)
    context = parse_fields(body).get(17)
    if context is None:
        return {}
    assert isinstance(context[0], bytes)
    return {number: first_bytes(parse_fields(context[0]), number) for number in range(1, 5)}


_MEDIA_SENDS: list[tuple[str, dict[str, Any]]] = [
    ("send_media", {"media_type": "image"}),
    ("send_image", {}),
    ("send_video", {}),
    ("send_audio", {}),
    ("send_audio", {"voice_note": True}),
    ("send_document", {"file_name": "a.pdf"}),
]


@pytest.mark.parametrize(("method", "options"), _MEDIA_SENDS)
@pytest.mark.parametrize(("chat", "sender"), [(PEER, PEER), (GROUP, "493333333333@s.whatsapp.net")])
async def test_media_send_quotes_the_stored_message(
    method: str,
    options: dict[str, Any],
    chat: str,
    sender: str,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    client, _server, _credentials = await connected_client(tmp_path)
    sent: list[bytes] = []

    async def capture(jid: str, payload: bytes, **_kwargs: Any) -> None:
        sent.append(payload)

    monkeypatch.setattr(client, "_require_media", _StubMedia)
    monkeypatch.setattr(client, "_deliver", capture)
    try:
        await client.save_message(chat, "Q1", "original", sender_jid=sender)
        send = getattr(client, method)

        await send(chat, b"data", quote="Q1", **options)
        await send(chat, b"data", quote="NEVER-SEEN", **options)
        await send(chat, b"data", **options)

        assert _context_info(sent[0]) == {
            1: b"Q1",
            2: sender.encode(),
            3: bytes_field(1, b"original"),
            4: chat.encode(),
        }
        # A message we never stored is still quoted by id, without its body.
        assert _context_info(sent[1]) == {
            1: b"NEVER-SEEN",
            2: chat.encode(),
            3: b"",
            4: chat.encode(),
        }
        assert _context_info(sent[2]) == {}
    finally:
        await client.close()
