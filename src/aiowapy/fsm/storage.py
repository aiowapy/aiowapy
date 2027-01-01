"""Async storage for FSM state and data, keyed by sender JID."""

from __future__ import annotations

from collections.abc import Mapping
from copy import deepcopy
from typing import Any, Protocol


class FSMStorage(Protocol):
    """Where the state and data of each sender are kept.

    `key` is the sender JID. A missing state is `None` and missing data is an empty
    dict. Implementations must not share objects with the caller: changing a value
    that was passed in or returned must not change what is stored.
    """

    async def get_state(self, key: str) -> str | None:
        """Return the qualified state ID for `key`, or `None`."""
        ...

    async def set_state(self, key: str, state: str | None) -> None:
        """Store the state ID for `key`. `None` removes it. Data is not touched."""
        ...

    async def get_data(self, key: str) -> dict[str, Any]:
        """Return the data stored for `key`."""
        ...

    async def set_data(self, key: str, data: Mapping[str, Any]) -> None:
        """Replace the data for `key`. Empty data removes it. State is not touched."""
        ...


class MemoryStorage:
    """Keeps everything in memory, so a restart clears it."""

    def __init__(self) -> None:
        self._states: dict[str, str] = {}
        self._data: dict[str, dict[str, Any]] = {}

    async def get_state(self, key: str) -> str | None:
        return self._states.get(key)

    async def set_state(self, key: str, state: str | None) -> None:
        if state is None:
            self._states.pop(key, None)
        else:
            self._states[key] = state

    async def get_data(self, key: str) -> dict[str, Any]:
        return deepcopy(self._data.get(key, {}))

    async def set_data(self, key: str, data: Mapping[str, Any]) -> None:
        if data:
            self._data[key] = deepcopy(dict(data))
        else:
            self._data.pop(key, None)
