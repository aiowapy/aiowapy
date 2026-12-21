from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest

from aiowapy.errors import StoreNotOpenError
from aiowapy.store import SCHEMA_VERSION, SessionStore
from aiowapy.store.sqlite import migration_files


async def test_open_creates_file_with_private_permissions(tmp_path: Path) -> None:
    path = tmp_path / "bot.session"
    store = SessionStore(path)
    await store.open()
    try:
        assert path.exists()
        assert path.stat().st_mode & 0o777 == 0o600
    finally:
        await store.close()


async def test_open_tightens_existing_file_permissions(tmp_path: Path) -> None:
    path = tmp_path / "bot.session"
    path.touch()
    path.chmod(0o644)
    store = SessionStore(path)
    await store.open()
    try:
        assert path.stat().st_mode & 0o777 == 0o600
    finally:
        await store.close()


async def test_open_applies_initial_migration(tmp_path: Path) -> None:
    store = SessionStore(tmp_path / "bot.session")
    await store.open()
    try:
        assert await store.get_meta("schema_version") == str(SCHEMA_VERSION)
        async with store._tx(write=False) as conn:
            cursor = await conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")
            tables = {row["name"] for row in await cursor.fetchall()}
    finally:
        await store.close()
    assert {"meta", "creds", "prekeys", "sessions", "identity_keys"} <= tables
    assert {"app_state_keys", "app_state_ver"} <= tables


async def test_reopen_keeps_data_and_does_not_reapply_migrations(tmp_path: Path) -> None:
    path = tmp_path / "bot.session"
    first = SessionStore(path)
    await first.open()
    await first.set_meta("probe", "42")
    await first.close()

    second = SessionStore(path)
    await second.open()
    try:
        assert await second.get_meta("probe") == "42"
        assert await second.get_meta("schema_version") == str(SCHEMA_VERSION)
    finally:
        await second.close()


async def test_open_is_idempotent_and_reopen_preserves_data(tmp_path: Path) -> None:
    path = tmp_path / "bot.session"
    store = SessionStore(path)
    await store.open()
    try:
        await store.set_meta("probe", "42")
        await store.open()
        assert await store.get_meta("probe") == "42"
    finally:
        await store.close()

    with pytest.raises(StoreNotOpenError):
        await store.get_meta("probe")

    await store.open()
    try:
        assert await store.get_meta("probe") == "42"
    finally:
        await store.close()


@pytest.mark.parametrize("start_version", range(1, SCHEMA_VERSION))
async def test_migration_preserves_existing_data(tmp_path: Path, start_version: int) -> None:
    path = tmp_path / "bot.session"
    device_jid = "491111111111:0@s.whatsapp.net"
    group_jid = "120363000000000001@g.us"
    with sqlite3.connect(path) as raw:
        for number, migration in migration_files():
            if number > start_version:
                break
            raw.executescript(migration.read_text(encoding="utf-8"))
        raw.execute(
            "INSERT INTO meta (key, value) VALUES ('schema_version', ?)",
            (str(start_version),),
        )
        raw.execute("INSERT INTO meta (key, value) VALUES ('probe', '42')")
        raw.execute("INSERT INTO creds (id, data) VALUES (1, ?)", (b'{"me":"test"}',))
        raw.execute(
            "INSERT INTO prekeys (id, key_pair, uploaded) VALUES (1, ?, 1)",
            (b"prekey",),
        )
        raw.execute(
            "INSERT INTO sessions (jid, record) VALUES (?, ?)",
            (device_jid, b"session-record"),
        )
        raw.execute(
            "INSERT INTO identity_keys (jid, key) VALUES (?, ?)",
            (device_jid, b"identity-key"),
        )
        if start_version >= 2:
            raw.execute(
                "INSERT INTO groups (jid, record, fetched) VALUES (?, ?, ?)",
                (group_jid, b"group-record", 123.5),
            )
            raw.execute(
                "INSERT INTO sender_keys (group_jid, sender, record) VALUES (?, ?, ?)",
                (group_jid, device_jid, b"sender-key"),
            )
        if start_version >= 3:
            raw.execute(
                "INSERT INTO app_state_data "
                "(collection, index_json, value, timestamp, value_mac) "
                "VALUES (?, ?, ?, ?, ?)",
                ("regular", "index", b"app-state", 10, b"mac"),
            )

    store = SessionStore(path)
    await store.open()
    try:
        assert await store.get_meta("schema_version") == str(SCHEMA_VERSION)
        assert await store.get_meta("probe") == "42"
        assert await store.load_creds() == {"me": "test"}
        assert await store.get_prekey(1) == b"prekey"
        assert await store.get_session(device_jid) == b"session-record"
        assert await store.get_identity(device_jid) == b"identity-key"
        if start_version >= 2:
            assert await store.get_group(group_jid) == (b"group-record", 123.5)
            assert await store.get_sender_key(group_jid, device_jid) == b"sender-key"
        if start_version >= 3:
            assert await store.list_app_state("regular") == [("index", b"app-state", 10)]
    finally:
        await store.close()


async def test_reopen_recovers_missing_schema_version(tmp_path: Path) -> None:
    path = tmp_path / "bot.session"
    store = SessionStore(path)
    await store.open()
    await store.set_meta("probe", "42")
    async with store._tx(write=True) as conn:
        await conn.execute("DELETE FROM meta WHERE key = 'schema_version'")
    await store.close()

    reopened = SessionStore(path)
    await reopened.open()
    try:
        assert await reopened.get_meta("schema_version") == str(SCHEMA_VERSION)
        assert await reopened.get_meta("probe") == "42"
    finally:
        await reopened.close()


async def test_operations_require_open_store(tmp_path: Path) -> None:
    store = SessionStore(tmp_path / "bot.session")
    with pytest.raises(StoreNotOpenError):
        await store.get_meta("schema_version")


async def test_file_is_valid_sqlite(tmp_path: Path) -> None:
    path = tmp_path / "bot.session"
    store = SessionStore(path)
    await store.open()
    await store.close()
    with sqlite3.connect(path) as raw:
        assert raw.execute("SELECT count(*) FROM meta").fetchone()[0] >= 1
