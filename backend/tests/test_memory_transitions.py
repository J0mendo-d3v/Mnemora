"""Tests for the memory state transition table (spec 7.2, D5)."""

import pytest

from mnemora.memory.enums import MemoryState
from mnemora.memory.errors import InvalidMemoryTransitionError
from mnemora.memory.transitions import ALLOWED_TRANSITIONS, ensure_transition


def test_deleted_is_terminal_in_the_transition_table() -> None:
    assert ALLOWED_TRANSITIONS[MemoryState.DELETED] == frozenset()
    for target in MemoryState:
        with pytest.raises(InvalidMemoryTransitionError):
            ensure_transition(MemoryState.DELETED, target)


def test_allowed_transitions_do_not_raise() -> None:
    for source, targets in ALLOWED_TRANSITIONS.items():
        for target in targets:
            ensure_transition(source, target)


def test_self_and_illegal_transitions_raise_typed_error() -> None:
    for state in MemoryState:
        with pytest.raises(InvalidMemoryTransitionError):
            ensure_transition(state, state)

    with pytest.raises(InvalidMemoryTransitionError):
        ensure_transition(MemoryState.DEPRECATED, MemoryState.ACTIVE)
    with pytest.raises(InvalidMemoryTransitionError):
        ensure_transition(MemoryState.ACTIVE, MemoryState.CANDIDATE)
