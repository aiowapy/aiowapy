from __future__ import annotations

from collections.abc import Iterator
from typing import Any, Protocol, TypeGuard, runtime_checkable


@runtime_checkable
class StateMatcherProtocol(Protocol):
    """Contract evaluated by the router against a sender's active FSM state.

    Implementations compare a sender's current state (a bound :class:`State`,
    its stable qualified string ID, or ``None`` when the sender has no active
    state) without consulting any global registry.
    """

    def matches_state(self, current: State | str | None) -> bool: ...


def normalize_state(state: State | str | None) -> str | None:
    """Return the stable qualified state ID for ``state``, or ``None``.

    Accepts ``None``, a bound :class:`State`, or a non-empty qualified state ID
    string. Rejects unbound :class:`State` instances and empty/whitespace strings.
    """
    if state is None:
        return None
    if isinstance(state, State):
        if state.id is None:
            raise ValueError("State must be bound to a StatesGroup subclass before use")
        return state.id
    if isinstance(state, str):
        if not state or not state.strip():
            raise ValueError("state identifier must be a non-empty string")
        return state
    raise TypeError(f"expected State, str, or None, got {type(state).__name__}")


def is_state_matcher(obj: object) -> TypeGuard[StateMatcherProtocol]:
    """Return True if ``obj`` implements the FSM state-matching contract."""
    if isinstance(obj, StateMatcher):
        return True
    return isinstance(obj, _StatesGroupMeta) and obj is not StatesGroup


def _coerce_matcher(obj: object) -> StateMatcher | None:
    if isinstance(obj, StateMatcher):
        return obj
    if isinstance(obj, _StatesGroupMeta) and obj is not StatesGroup:
        return _GroupMatcher(obj)
    return None


class StateMatcher:
    """Composable predicate over a sender's active FSM state.

    Supports boolean composition via ``&``, ``|``, and ``~`` with other
    :class:`StateMatcher` instances (including :class:`State` and
    :class:`StatesGroup` subclasses). Returns ``NotImplemented`` for unrelated
    operands so router filters can participate in composition when integrated.
    """

    def matches_state(self, current: State | str | None) -> bool:  # pragma: no cover - abstract
        raise NotImplementedError

    def __and__(self, other: object) -> StateMatcher:
        rhs = _coerce_matcher(other)
        if rhs is None:
            return NotImplemented
        return _AllStateMatchers(self, rhs)

    def __or__(self, other: object) -> StateMatcher:
        rhs = _coerce_matcher(other)
        if rhs is None:
            return NotImplemented
        return _AnyStateMatcher(self, rhs)

    def __invert__(self) -> StateMatcher:
        return _NotStateMatcher(self)


class _AllStateMatchers(StateMatcher):
    def __init__(self, *matchers: StateMatcher) -> None:
        self._matchers = matchers

    def matches_state(self, current: State | str | None) -> bool:
        return all(matcher.matches_state(current) for matcher in self._matchers)


class _AnyStateMatcher(StateMatcher):
    def __init__(self, *matchers: StateMatcher) -> None:
        self._matchers = matchers

    def matches_state(self, current: State | str | None) -> bool:
        return any(matcher.matches_state(current) for matcher in self._matchers)


class _NotStateMatcher(StateMatcher):
    def __init__(self, inner: StateMatcher) -> None:
        self._inner = inner

    def matches_state(self, current: State | str | None) -> bool:
        return not self._inner.matches_state(current)


class _DefaultStateMatcher(StateMatcher):
    """Matches only when the sender has no active FSM state (``None``)."""

    def matches_state(self, current: State | str | None) -> bool:
        return normalize_state(current) is None

    def __repr__(self) -> str:
        return "<StateMatcher default_state>"


class _AnyActiveOrEmptyStateMatcher(StateMatcher):
    """Matches every FSM state, including ``None``."""

    def matches_state(self, current: State | str | None) -> bool:
        normalize_state(current)
        return True

    def __repr__(self) -> str:
        return "<StateMatcher any_state>"


class State(StateMatcher):
    """Single step inside a :class:`StatesGroup`.

    Declare instances as class attributes on a :class:`StatesGroup` subclass::

        class Registration(StatesGroup):
            waiting_name = State()
            waiting_age = State()

    When bound, each ``State`` derives a stable qualified identifier of the form
    ``"<module>.<qualname>:<attribute>"`` without using any global registry.
    """

    def __init__(self) -> None:
        self._group: type[StatesGroup] | None = None
        self._name: str | None = None
        self._id: str | None = None

    def __set_name__(self, owner: type[Any], name: str) -> None:
        if not issubclass(owner, StatesGroup) or owner is StatesGroup:
            raise TypeError(
                f"State attribute {name!r} must be declared on a StatesGroup subclass, "
                f"not {owner.__qualname__}"
            )
        if self._id is not None and (self._group is not owner or self._name != name):
            raise ValueError(
                f"State instance is already bound to {self._id!r}; "
                f"create a separate State() for {owner.__module__}.{owner.__qualname__}:{name}"
            )
        self._group = owner
        self._name = name
        self._id = f"{owner.__module__}.{owner.__qualname__}:{name}"

    @property
    def id(self) -> str | None:
        """Stable qualified identifier ``"<module>.<qualname>:<attr>"``, or ``None`` if unbound."""
        return self._id

    @property
    def name(self) -> str | None:
        """Attribute name on the owning :class:`StatesGroup`, or ``None`` if unbound."""
        return self._name

    @property
    def group(self) -> type[StatesGroup] | None:
        """Owning :class:`StatesGroup` subclass, or ``None`` if unbound."""
        return self._group

    @property
    def group_id(self) -> str | None:
        """Qualified group identifier ``"<module>.<qualname>"``, or ``None`` if unbound."""
        if self._group is None:
            return None
        return self._group.group_id()

    def matches_state(self, current: State | str | None) -> bool:
        """Return True iff ``current`` matches this state's exact qualified ID."""
        if self._id is None:
            raise ValueError("unbound State cannot match states")
        current_id = normalize_state(current)
        return current_id is not None and current_id == self._id

    def __eq__(self, other: object) -> bool:
        if isinstance(other, State):
            if self._id is None or other._id is None:
                return self is other
            return self._id == other._id
        return NotImplemented

    def __hash__(self) -> int:
        if self._id is None:
            return object.__hash__(self)
        return hash(self._id)

    def __repr__(self) -> str:
        if self._id is None:
            return "<State (unbound)>"
        return f"<State {self._id!r}>"


class _GroupMatcher(StateMatcher):
    def __init__(self, group: _StatesGroupMeta) -> None:
        self._group = group

    def matches_state(self, current: State | str | None) -> bool:
        return self._group.matches_state(current)

    def __repr__(self) -> str:
        return f"<GroupMatcher {self._group.group_id()!r}>"


class _StatesGroupMeta(type):
    """Metaclass powering :class:`StatesGroup` identity, iteration, and matching."""

    __states__: tuple[State, ...]
    __state_ids__: frozenset[str]

    def __new__(
        mcs,
        name: str,
        bases: tuple[type, ...],
        namespace: dict[str, Any],
        /,
        **kwargs: Any,
    ) -> _StatesGroupMeta:
        cls = super().__new__(mcs, name, bases, namespace, **kwargs)
        ordered: list[State] = []
        seen_ids: set[str] = set()
        for base in reversed(cls.__mro__):
            if base is object or base is cls:
                continue
            if isinstance(base, _StatesGroupMeta) and hasattr(base, "__states__"):
                for st in base.__states__:
                    if st.id is not None and st.id not in seen_ids:
                        seen_ids.add(st.id)
                        ordered.append(st)
        for value in namespace.values():
            if isinstance(value, State) and value.id is not None and value.id not in seen_ids:
                seen_ids.add(value.id)
                ordered.append(value)
        cls.__states__ = tuple(ordered)
        cls.__state_ids__ = frozenset(seen_ids)
        return cls

    def group_id(cls) -> str:
        """Stable qualified identifier ``"<module>.<qualname>"`` for this group."""
        return f"{cls.__module__}.{cls.__qualname__}"

    def states(cls) -> tuple[State, ...]:
        """Declared :class:`State` instances belonging to this group in definition order."""
        return cls.__states__

    def state_ids(cls) -> frozenset[str]:
        """Frozen set of qualified string identifiers for all states in this group."""
        return cls.__state_ids__

    def matches_state(cls, current: State | str | None) -> bool:
        """Return True iff ``current`` matches any state in this group."""
        current_id = normalize_state(current)
        return current_id is not None and current_id in cls.__state_ids__

    def __contains__(cls, item: object) -> bool:
        if isinstance(item, State):
            return item.id is not None and item.id in cls.__state_ids__
        if isinstance(item, str):
            return item in cls.__state_ids__
        return False

    def __iter__(cls) -> Iterator[State]:
        return iter(cls.__states__)

    def __len__(cls) -> int:
        return len(cls.__states__)


class StatesGroup(metaclass=_StatesGroupMeta):
    """Namespace base class grouping related :class:`State` steps.

    Subclasses cannot be instantiated; use the class itself to match any state
    in the group, or access individual attributes (e.g. ``Registration.waiting_name``).
    """

    def __new__(cls, *args: object, **kwargs: object) -> StatesGroup:
        raise TypeError(f"{cls.__qualname__} is a StatesGroup and cannot be instantiated")


class StateFilter(StateMatcher):
    """Matches if the sender's active state satisfies any of the given targets.

    Targets may be individual :class:`State` objects, :class:`StatesGroup`
    subclasses, composed :class:`StateMatcher` instances, or ``None`` (matching
    when the sender has no active state).
    """

    def __init__(
        self,
        *targets: State | type[StatesGroup] | StateMatcher | None,
    ) -> None:
        if not targets:
            raise ValueError("StateFilter requires at least one state, group, matcher, or None")
        compiled: list[StateMatcher] = []
        for target in targets:
            if target is None:
                compiled.append(default_state)
            else:
                matcher = _coerce_matcher(target)
                if matcher is None:
                    raise TypeError(
                        "StateFilter targets must be State, StatesGroup subclass, "
                        f"StateMatcher, or None; got {type(target).__name__}"
                    )
                if isinstance(target, State) and target.id is None:
                    raise ValueError("StateFilter cannot accept an unbound State")
                compiled.append(matcher)
        self._targets = tuple(compiled)

    def matches_state(self, current: State | str | None) -> bool:
        return any(target.matches_state(current) for target in self._targets)


default_state: StateMatcher = _DefaultStateMatcher()
any_state: StateMatcher = _AnyActiveOrEmptyStateMatcher()
