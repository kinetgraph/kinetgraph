# SPDX-FileCopyrightText: 2026 kinetgraph
# SPDX-License-Identifier: Apache-2.0
"""Red specs for F4b: a checkpoint restore that survives a field removal.

``restore_with_defaults`` zips the class's **current** fields with the
pickled positional state, so removing ``persona`` and ``instructions``
from ``RoleComponent`` would put the old persona string into
``allowed_tools`` and gate 2 would evaluate a substring match. The
state is positional and nameless, so the removal cannot be inferred:
the class declares its layout history and the routine matches by
length, refusing an unknown or ambiguous length instead of guessing.

The specs named ``*_keeps_*`` are guards: green today, and they must
stay green after the change.
"""

from __future__ import annotations

import dataclasses
from dataclasses import dataclass

import pytest

from kntgraph.core.components.role import RoleComponent
from kntgraph.core.world.component import restore_with_defaults


def _restore(cls: type, state: list[object]) -> object:
    """Restore a fresh instance of ``cls`` from a pickled state."""
    instance = cls.__new__(cls)
    instance.__setstate__(state)
    return instance


def test_role_component_carries_only_the_allow_list() -> None:
    """The component is the policy; the persona fields are gone."""
    names = {field.name for field in dataclasses.fields(RoleComponent)}

    assert names == {"allowed_tools"}


def test_role_component_declares_its_layout_history() -> None:
    """Every layout the component has ever been pickled with, oldest first."""
    layouts = getattr(RoleComponent, "__checkpoint_layouts__", None)

    assert layouts == (
        ("persona", "instructions"),
        ("persona", "instructions", "allowed_tools"),
        ("allowed_tools",),
    )


def test_an_old_state_drops_the_removed_fields() -> None:
    """A three-field state restores the allow-list, not the persona."""
    role = _restore(
        RoleComponent,
        ["fulfilment", "You fulfil orders.", ["reserve_inventory"]],
    )

    assert role.allowed_tools == ["reserve_inventory"]  # type: ignore[attr-defined]
    assert not hasattr(role, "persona")
    assert not hasattr(role, "instructions")


def test_an_old_two_field_state_pads_the_allow_list() -> None:
    """A state that predates ``allowed_tools`` gets its default."""
    role = _restore(RoleComponent, ["fulfilment", "You fulfil orders."])

    assert role.allowed_tools == []  # type: ignore[attr-defined]
    assert not hasattr(role, "persona")


def test_the_current_state_round_trips() -> None:
    """The layout the component writes today restores into itself."""
    role = _restore(RoleComponent, [["reserve_inventory"]])

    assert role.allowed_tools == ["reserve_inventory"]  # type: ignore[attr-defined]


def test_an_unknown_state_length_is_refused() -> None:
    """A length no declared layout explains must fail loud, not guess."""
    with pytest.raises(ValueError, match="length"):
        _restore(RoleComponent, ["a", "b", ["c"], "surplus"])


def test_an_ambiguous_layout_set_is_refused() -> None:
    """Two layouts of the same length cannot be told apart."""

    @dataclass(frozen=True, slots=True)
    class _Ambiguous:
        a: str = ""
        b: str = ""

        __setstate__ = restore_with_defaults
        __checkpoint_layouts__ = (("a", "b"), ("b", "a"))

    with pytest.raises(ValueError, match="ambiguous"):
        _restore(_Ambiguous, ["x", "y"])


def test_a_class_without_layouts_keeps_positional_padding() -> None:
    """Guard: a class that declares nothing keeps today's behaviour."""

    @dataclass(frozen=True, slots=True)
    class _Additive:
        a: str = "a"
        b: str = "b"

        __setstate__ = restore_with_defaults

    instance = _restore(_Additive, ["x"])

    assert instance.a == "x"  # type: ignore[attr-defined]
    assert instance.b == "b"  # type: ignore[attr-defined]
