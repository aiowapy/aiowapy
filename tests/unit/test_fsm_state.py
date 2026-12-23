from __future__ import annotations

import importlib.util
import sys
from pathlib import Path
from types import ModuleType

import pytest

from aiowapy import State as TopLevelState
from aiowapy import StatesGroup as TopLevelStatesGroup
from aiowapy.fsm import (
    State,
    StateFilter,
    StateMatcher,
    StateMatcherProtocol,
    StatesGroup,
    any_state,
    default_state,
    is_state_matcher,
    normalize_state,
)
from aiowapy.fsm.state import State as DirectState
from aiowapy.fsm.state import StatesGroup as DirectStatesGroup


class Registration(StatesGroup):
    waiting_name = State()
    waiting_age = State()


class Checkout(StatesGroup):
    waiting_name = State()
    confirming = State()


class ExtendedRegistration(Registration):
    confirming = State()


def _load_dynamic_module(tmp_path: Path, module_name: str, source: str) -> ModuleType:
    file_path = tmp_path / f"{module_name}.py"
    file_path.write_text(source, encoding="utf-8")
    spec = importlib.util.spec_from_file_location(module_name, file_path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[module_name] = module
    try:
        spec.loader.exec_module(module)
    except Exception:
        sys.modules.pop(module_name, None)
        raise
    return module


def test_public_imports_match() -> None:
    assert TopLevelState is State is DirectState
    assert TopLevelStatesGroup is StatesGroup is DirectStatesGroup


def test_qualified_state_ids_and_metadata() -> None:
    expected_group_id = f"{__name__}.Registration"
    expected_name_id = f"{expected_group_id}:waiting_name"
    expected_age_id = f"{expected_group_id}:waiting_age"

    assert Registration.group_id() == expected_group_id
    assert Registration.waiting_name.id == expected_name_id
    assert Registration.waiting_name.name == "waiting_name"
    assert Registration.waiting_name.group is Registration
    assert Registration.waiting_name.group_id == expected_group_id
    assert Registration.waiting_age.id == expected_age_id
    assert Registration.states() == (Registration.waiting_name, Registration.waiting_age)
    assert Registration.state_ids() == frozenset({expected_name_id, expected_age_id})
    assert list(Registration) == [Registration.waiting_name, Registration.waiting_age]
    assert len(Registration) == 2
    assert repr(Registration.waiting_name) == f"<State {expected_name_id!r}>"


def test_same_named_fields_in_different_groups_never_match() -> None:
    assert Registration.waiting_name != Checkout.waiting_name
    assert Registration.waiting_name.id != Checkout.waiting_name.id
    assert hash(Registration.waiting_name) != hash(Checkout.waiting_name)

    assert Registration.waiting_name.matches_state(Registration.waiting_name) is True
    assert Registration.waiting_name.matches_state(Registration.waiting_name.id) is True
    assert Registration.waiting_name.matches_state(Checkout.waiting_name) is False
    assert Registration.waiting_name.matches_state(Checkout.waiting_name.id) is False
    assert Checkout.waiting_name.matches_state(Registration.waiting_name) is False

    # Short strings must never match qualified IDs.
    assert Registration.waiting_name.matches_state("waiting_name") is False
    assert Registration.waiting_name.matches_state("Registration:waiting_name") is False
    assert Registration.waiting_name.matches_state(None) is False

    # Group membership & matching remain isolated.
    assert Registration.waiting_name in Registration
    assert Registration.waiting_name.id in Registration
    assert Checkout.waiting_name not in Registration
    assert Registration.matches_state(Registration.waiting_age) is True
    assert Registration.matches_state(Checkout.waiting_name) is False
    assert Registration.matches_state(None) is False


def test_same_named_groups_in_different_modules_never_match(tmp_path: Path) -> None:
    code = (
        "from aiowapy.fsm.state import State, StatesGroup\n"
        "class Registration(StatesGroup):\n"
        "    waiting_name = State()\n"
        "    waiting_age = State()\n"
    )
    mod_a = _load_dynamic_module(tmp_path, "_aiowapy_test_fsm_mod_a", code)
    mod_b = _load_dynamic_module(tmp_path, "_aiowapy_test_fsm_mod_b", code)
    try:
        state_a = mod_a.Registration.waiting_name
        state_b = mod_b.Registration.waiting_name

        assert state_a.id == "_aiowapy_test_fsm_mod_a.Registration:waiting_name"
        assert state_b.id == "_aiowapy_test_fsm_mod_b.Registration:waiting_name"
        assert state_a != state_b
        assert state_a.matches_state(state_b) is False
        assert state_b.matches_state(state_a) is False
        assert mod_a.Registration.matches_state(state_b) is False
        assert mod_b.Registration.matches_state(state_a) is False
        assert state_b not in mod_a.Registration
        assert state_a not in mod_b.Registration
        assert state_a in {state_a}
        assert state_b not in {state_a}
    finally:
        sys.modules.pop("_aiowapy_test_fsm_mod_a", None)
        sys.modules.pop("_aiowapy_test_fsm_mod_b", None)


def test_same_named_nested_groups_in_different_scopes_never_match() -> None:
    def make_first() -> type[StatesGroup]:
        class Flow(StatesGroup):
            step = State()

        return Flow

    def make_second() -> type[StatesGroup]:
        class Flow(StatesGroup):
            step = State()

        return Flow

    flow_a = make_first()
    flow_b = make_second()
    step_a = flow_a.states()[0]
    step_b = flow_b.states()[0]
    assert step_a.id != step_b.id
    assert step_a != step_b
    assert step_a.matches_state(step_b) is False
    assert flow_a.matches_state(step_b) is False


def test_subclassing_states_group_preserves_parent_identities() -> None:
    assert ExtendedRegistration.waiting_name is Registration.waiting_name
    assert ExtendedRegistration.confirming.group is ExtendedRegistration
    assert ExtendedRegistration.states() == (
        Registration.waiting_name,
        Registration.waiting_age,
        ExtendedRegistration.confirming,
    )
    assert ExtendedRegistration.matches_state(Registration.waiting_name) is True
    assert ExtendedRegistration.matches_state(ExtendedRegistration.confirming) is True
    assert Registration.matches_state(ExtendedRegistration.confirming) is False


def test_composable_state_matching_contract() -> None:
    assert isinstance(Registration.waiting_name, StateMatcher)
    assert isinstance(Registration.waiting_name, StateMatcherProtocol)
    assert isinstance(Registration, StateMatcherProtocol)
    assert is_state_matcher(Registration.waiting_name) is True
    assert is_state_matcher(Registration) is True
    assert is_state_matcher(default_state) is True
    assert is_state_matcher(any_state) is True
    assert is_state_matcher(StatesGroup) is False
    assert is_state_matcher("not a matcher") is False

    either = Registration.waiting_name | Checkout.waiting_name
    assert either.matches_state(Registration.waiting_name) is True
    assert either.matches_state(Checkout.waiting_name) is True
    assert either.matches_state(Registration.waiting_age) is False
    assert either.matches_state(None) is False

    in_reg_not_age = StateFilter(Registration) & ~Registration.waiting_age
    assert in_reg_not_age.matches_state(Registration.waiting_name) is True
    assert in_reg_not_age.matches_state(Registration.waiting_age) is False
    assert in_reg_not_age.matches_state(Checkout.waiting_name) is False

    both_groups = StateFilter(Registration, Checkout)
    assert both_groups.matches_state(Registration.waiting_age) is True
    assert both_groups.matches_state(Checkout.confirming) is True
    assert both_groups.matches_state(None) is False

    state_or_group = Registration.waiting_name | Checkout
    assert state_or_group.matches_state(Registration.waiting_name) is True
    assert state_or_group.matches_state(Checkout.confirming) is True
    assert state_or_group.matches_state(Registration.waiting_age) is False

    outside_reg = ~StateFilter(Registration)
    assert outside_reg.matches_state(None) is True
    assert outside_reg.matches_state(Checkout.confirming) is True
    assert outside_reg.matches_state(Registration.waiting_name) is False

    assert default_state.matches_state(None) is True
    assert default_state.matches_state(Registration.waiting_name) is False
    assert any_state.matches_state(None) is True
    assert any_state.matches_state(Registration.waiting_name) is True

    flt = StateFilter(Registration.waiting_name, Checkout, None)
    assert flt.matches_state(Registration.waiting_name) is True
    assert flt.matches_state(Checkout.confirming) is True
    assert flt.matches_state(None) is True
    assert flt.matches_state(Registration.waiting_age) is False


def test_state_and_group_validation_guards() -> None:
    with pytest.raises(TypeError, match="cannot be instantiated"):
        Registration()

    # Python 3.11 wraps __set_name__ exceptions in RuntimeError; 3.12+ raises directly.
    with pytest.raises((TypeError, RuntimeError)) as non_group_exc:

        class NotAGroup:
            bad = State()

    root_non_group = non_group_exc.value.__cause__ or non_group_exc.value
    assert isinstance(root_non_group, TypeError)
    assert "StatesGroup subclass" in str(root_non_group)

    reused = State()
    with pytest.raises((ValueError, RuntimeError)) as dup_exc:

        class DuplicateState(StatesGroup):
            first = reused
            second = reused

    root_dup = dup_exc.value.__cause__ or dup_exc.value
    assert isinstance(root_dup, ValueError)
    assert "already bound" in str(root_dup)

    unbound = State()
    assert unbound.id is None
    assert unbound.name is None
    assert unbound.group is None
    assert unbound.group_id is None
    assert repr(unbound) == "<State (unbound)>"
    assert unbound == unbound
    assert unbound != State()
    assert unbound not in Registration

    with pytest.raises(ValueError, match="unbound"):
        unbound.matches_state(None)
    with pytest.raises(ValueError, match="bound"):
        normalize_state(unbound)
    with pytest.raises(ValueError, match="non-empty"):
        normalize_state("")
    with pytest.raises(ValueError, match="non-empty"):
        normalize_state("   ")
    with pytest.raises(TypeError, match="expected State"):
        normalize_state(123)  # type: ignore[arg-type]
    with pytest.raises(ValueError, match="at least one"):
        StateFilter()
    with pytest.raises(ValueError, match="unbound"):
        StateFilter(unbound)
    with pytest.raises(TypeError, match="StateFilter targets"):
        StateFilter("raw")  # type: ignore[arg-type]

    # Composition with unrelated operands delegates via NotImplemented.
    assert Registration.waiting_name.__and__(object()) is NotImplemented
    assert Registration.waiting_name.__or__(object()) is NotImplemented
