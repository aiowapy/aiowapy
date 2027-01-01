from __future__ import annotations

from collections.abc import Mapping
from typing import Any

import pytest

from aiowapy.fsm import FSMContext, FSMManager, FSMStorage, MemoryStorage, State, StatesGroup

ALICE = "111@s.whatsapp.net"
BOB = "222@s.whatsapp.net"


class Registration(StatesGroup):
    waiting_name = State()
    waiting_age = State()


class LoggingStorage:
    """A second backend, to check that contexts use only the contract."""

    def __init__(self) -> None:
        self.inner = MemoryStorage()
        self.writes: list[tuple[str, str]] = []

    async def get_state(self, key: str) -> str | None:
        return await self.inner.get_state(key)

    async def set_state(self, key: str, state: str | None) -> None:
        self.writes.append(("state", key))
        await self.inner.set_state(key, state)

    async def get_data(self, key: str) -> dict[str, Any]:
        return await self.inner.get_data(key)

    async def set_data(self, key: str, data: Mapping[str, Any]) -> None:
        self.writes.append(("data", key))
        await self.inner.set_data(key, data)


@pytest.fixture(params=[MemoryStorage, LoggingStorage])
def context(request: pytest.FixtureRequest) -> FSMContext:
    storage: FSMStorage = request.param()
    return FSMManager(storage).get_context(ALICE)


async def test_missing_keys(context: FSMContext) -> None:
    assert await context.get_state() is None
    assert await context.get_data() == {}


async def test_switching_state_keeps_data(context: FSMContext) -> None:
    await context.set_state(Registration.waiting_name)
    await context.update_data(name="Ada")
    await context.set_state(Registration.waiting_age)

    assert await context.get_state() == Registration.waiting_age.id
    assert await context.get_data() == {"name": "Ada"}


async def test_update_merges_and_set_replaces(context: FSMContext) -> None:
    await context.set_data({"name": "Ada", "age": 1})

    assert await context.update_data({"age": 36}, city="London") == {
        "name": "Ada",
        "age": 36,
        "city": "London",
    }

    await context.set_data({"name": "Grace"})
    assert await context.get_data() == {"name": "Grace"}


async def test_data_is_copied_in_and_out(context: FSMContext) -> None:
    tags = ["a"]
    await context.set_data({"tags": tags})
    tags.append("b")

    returned = await context.get_data()
    returned["tags"].append("c")
    updated = await context.update_data()
    updated["tags"].append("d")

    assert await context.get_data() == {"tags": ["a"]}


async def test_clear_removes_state_and_data(context: FSMContext) -> None:
    await context.set_state(Registration.waiting_name)
    await context.update_data(name="Ada")

    await context.clear()

    assert await context.get_state() is None
    assert await context.get_data() == {}


async def test_senders_are_independent() -> None:
    manager = FSMManager()
    await manager.get_context(ALICE).set_state(Registration.waiting_name)
    await manager.get_context(ALICE).update_data(name="Ada")

    assert await manager.get_context(BOB).get_state() is None
    assert await manager.get_context(BOB).get_data() == {}


async def test_managers_do_not_share_storage() -> None:
    first, second = FSMManager(), FSMManager()
    await first.get_context(ALICE).set_state(Registration.waiting_name)

    assert await second.get_context(ALICE).get_state() is None


async def test_invalid_input_is_rejected() -> None:
    with pytest.raises(ValueError):
        FSMManager().get_context("")
    with pytest.raises(ValueError):
        await FSMManager().get_context(ALICE).set_state("  ")
    with pytest.raises(ValueError):
        await FSMManager().get_context(ALICE).set_state(State())
