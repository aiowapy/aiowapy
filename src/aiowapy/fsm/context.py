"""Sender-bound access to FSM storage."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from aiowapy.fsm.state import State, normalize_state
from aiowapy.fsm.storage import FSMStorage, MemoryStorage


class FSMContext:
    """The state and data of one sender."""

    def __init__(self, storage: FSMStorage, sender_jid: str) -> None:
        if not sender_jid:
            raise ValueError("sender_jid must be a non-empty string")
        self._storage = storage
        self._sender_jid = sender_jid

    @property
    def sender_jid(self) -> str:
        return self._sender_jid

    async def get_state(self) -> str | None:
        """Return the qualified ID of the active state, or `None`."""
        return await self._storage.get_state(self._sender_jid)

    async def set_state(self, state: State | str | None) -> None:
        """Move to `state`, keeping the data. `None` leaves no active state."""
        await self._storage.set_state(self._sender_jid, normalize_state(state))

    async def get_data(self) -> dict[str, Any]:
        return await self._storage.get_data(self._sender_jid)

    async def set_data(self, data: Mapping[str, Any]) -> None:
        """Replace all of the data."""
        await self._storage.set_data(self._sender_jid, data)

    async def update_data(
        self, data: Mapping[str, Any] | None = None, /, **values: Any
    ) -> dict[str, Any]:
        """Merge `data` and keyword values into the data, and return the result.

        This reads and then writes: it does not guard against another task updating
        the same sender in between.
        """
        merged = await self.get_data()
        merged.update(data or {})
        merged.update(values)
        await self.set_data(merged)
        return await self.get_data()

    async def clear(self) -> None:
        """Remove both the state and the data."""
        await self._storage.set_state(self._sender_jid, None)
        await self._storage.set_data(self._sender_jid, {})


class FSMManager:
    """Hands out an `FSMContext` for each sender, all backed by one storage.

    Without a `storage`, each manager gets its own `MemoryStorage`.
    """

    def __init__(self, storage: FSMStorage | None = None) -> None:
        self._storage: FSMStorage = storage if storage is not None else MemoryStorage()

    @property
    def storage(self) -> FSMStorage:
        return self._storage

    def get_context(self, sender_jid: str) -> FSMContext:
        return FSMContext(self._storage, sender_jid)
