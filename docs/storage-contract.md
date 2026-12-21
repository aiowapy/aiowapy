# Storage contract

This document records the guarantees of `SessionStore` in
`src/aiowapy/store/sqlite.py`. Tests in `tests/unit/test_store_*.py` pin these
behaviours. External storage implementations must preserve them after the repository
decision in C2; they are not accepted on SQLite-specific behaviour alone.

## Isolation and account ownership

- A SQLite `SessionStore` owns exactly one database file, one file per account
  session. Never point two accounts at the same file. The file is the account boundary:
  JIDs, prekeys, peers, messages, and app-state keys live inside that account only.
- Shared-database implementations must carry an explicit account ID. Every table key,
  primary key, unique index, LID mapping, and query (`SELECT`, `INSERT`, `UPDATE`,
  `DELETE`, upserts, and aggregates) must include the account ID or be constrained by an
  account-scoped foreign key. A connection must not implicitly mean "the current
  account", and no lookup may match a JID, message ID, prekey ID, or app-state key
  across accounts.
- `tests/unit/test_store_isolation.py` pins that the same peer JID in two session files
  stays independent before and after reopening.

## `open` / `close`

- `await open()` creates parent directories and the database file with mode `0600`.
  An existing file is tightened to `0600` before SQLite opens it.
- After opening, the connection uses `journal_mode=WAL`, `synchronous=NORMAL`,
  `busy_timeout=5000`, and `foreign_keys=ON`.
- `open()` is idempotent while the store is open. After `close()`, the same instance may
  be opened again and keeps the data in the file.
- `open()` applies numbered SQL migrations in order and stores the current number in
  `meta.schema_version`. Published migrations `0001` through `0006` are immutable; new
  schema changes add a new numbered file. Existing rows survive every upgrade.
- If opening or migration fails, the connection is closed, the store is left not open,
  and the exception propagates.
- `await close()` is idempotent. After it returns, operations on that instance raise
  `StoreNotOpenError` until `open()` is called again. `async with SessionStore(path)`
  opens on entry and closes on exit.

## `_tx(write=...)`

- `_tx` is an async context manager that yields the open `aiosqlite.Connection` and
  holds the store's shared `asyncio.Lock` for its full lifetime. All transactions on one
  store are serialized, so a reader never observes uncommitted state over the shared
  connection.
- Calling `_tx` while the store is closed raises `StoreNotOpenError`.
- With `write=True`, normal exit commits before control returns. Any exception or
  cancellation (`BaseException`, including `asyncio.CancelledError`) rolls back every
  statement in the block and is re-raised. With `write=False`, the block neither commits
  nor rolls back.
- The lock is not re-entrant. Code inside `_tx` must use the yielded connection and must
  not call another `SessionStore` method that opens a nested `_tx`.
- Public write methods commit before returning. Once a call returns, another connection
  to the same file can observe the committed row. `tests/unit/test_store_durability.py`
  pins commit-before-return, rollback on exception and cancellation, and concurrent
  write serialization.

## `session_lock(jid)`

- `session_lock(jid)` is an async context manager backed by one `asyncio.Lock` per
  device JID. Operations for the same JID are serialized; different JIDs can proceed
  concurrently.
- The lock is released on normal exit, exception, or cancellation, and a cancelled
  waiter does not block a later holder.
- It is an in-process lock for multi-step read-modify-write sequences such as Signal
  session updates. It does not replace `_tx` database serialization and does not
  coordinate separate processes or separate `SessionStore` instances.

## `upsert_peer` / `get_peer`

- `upsert_peer(jid, kind, *, phone=None, push_name=None, contact_name=None,
  subject=None)` inserts a row or updates the row keyed by `jid`.
- `kind` is always written. Optional fields use `COALESCE(excluded.<field>,
  peers.<field>)`: passing `None` never clears or overwrites a previously stored value.
  Passing a non-`None` value replaces that field only. `last_update_on` is refreshed on
  every upsert.
- `get_peer(jid)` returns a dict of the stored row, including `jid`, `kind`, optional
  fields, and `last_update_on`, or `None` when the peer does not exist.
- `list_peers(kind=None)` optionally filters by `kind` and orders by
  `last_update_on DESC, jid`. `delete_peer(jid)` removes only that peer.
- `tests/unit/test_store_durability.py` pins that `None` does not erase filled peer
  fields.

## Durability checks

Run the storage suite and lint checks offline:

```bash
uv run --offline pytest tests/unit/test_store_*.py
uv run --offline ruff check tests/unit/test_store_schema.py tests/unit/test_store_durability.py
uv run --offline ruff format --check tests/unit/test_store_schema.py tests/unit/test_store_durability.py
```
