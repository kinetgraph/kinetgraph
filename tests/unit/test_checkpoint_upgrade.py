# SPDX-FileCopyrightText: 2026 kinetgraph
# SPDX-License-Identifier: Apache-2.0
"""Upgrade-on-load for the value objects a checkpoint carries (ADR-005).

A slotted dataclass pickles as the positional list of its field values.
An instance written before a field was added carries a shorter list, and
the generated ``__setstate__`` leaves the new slot unset, so the first
read raises ``AttributeError``. ``restore_with_defaults`` pads the
missing trailing fields with their defaults, which upgrades a checkpoint
when it is loaded; the value objects a checkpoint carries install it as
their ``__setstate__``.

Only additive changes are safe: the padding is positional, so a field
inserted before the end would misalign every value after it.
"""

from __future__ import annotations

import dataclasses
import pickle
from datetime import UTC, datetime

import pytest

from kntgraph.concordos.saga import SagaProgressComponent
from kntgraph.core.components.memory import (
    ContinuityComponent,
    ProfileComponent,
    SessionComponent,
)
from kntgraph.core.world import AgentView
from kntgraph.core.world.components import ToolCallCompletion, ToolCallRequest

NOW = datetime(2026, 12, 26, 12, 0, tzinfo=UTC)


def _restore_from_older_state(instance: object, drop: int = 1) -> object:
    """Restore a new instance from ``instance``'s state minus ``drop`` fields.

    This is what unpickling does with a checkpoint written before the
    last ``drop`` fields existed.
    """
    cls = type(instance)
    older = cls.__new__(cls)
    state = list(instance.__getstate__())
    older.__setstate__(state[: len(state) - drop])
    return older


def _progress() -> SagaProgressComponent:
    """A saga progress component in the shape a checkpoint carries."""
    return SagaProgressComponent(
        saga_id="s1",
        saga_name="S",
        current_step="a",
        direction="forward",
        step_order=("a",),
        step_states={"a": "in_flight"},
        step_results={},
        compensate_stack=(),
        started_at=NOW,
    )


def test_agent_view_written_before_cursors_gets_an_empty_cursor_map() -> None:
    """A view pickled before ADR-074 reads its cursors as an empty map."""
    older = _restore_from_older_state(AgentView(agent_id="order-1"))

    assert older.cursors == {}
    assert older.agent_id == "order-1"


def test_saga_progress_written_before_definition_version_gets_none() -> None:
    """A progress pickled before ADR-092 reads its version as ``None``."""
    older = _restore_from_older_state(_progress())

    assert older.definition_version is None
    assert older.saga_id == "s1"
    assert older.step_states == {"a": "in_flight"}


@pytest.mark.parametrize(
    ("instance", "field", "expected"),
    [
        (
            ToolCallRequest(
                request_event_id="r",
                tool_name="t",
                agent_id="a",
                params={},
                requested_at=NOW,
                expires_at=NOW,
            ),
            "correlation_id",
            None,
        ),
        (
            ToolCallCompletion(request_event_id="r", status="completed"),
            "correlation_id",
            None,
        ),
        (
            SessionComponent(session_id="s", user_id="u", tenant_id="t"),
            "intent_event_id",
            None,
        ),
        (ProfileComponent(tenant_id="t", user_id="u"), "updated_at", 0.0),
        (ContinuityComponent(tenant_id="t", user_id="u"), "cleared_at", None),
        # ``RoleComponent`` is deliberately absent: it now declares its
        # layout history, and dropping its last field no longer simulates
        # an older checkpoint. Its removals are covered by
        # ``tests/unit/test_checkpoint_removal.py``.
    ],
)
def test_a_field_added_after_the_checkpoint_gets_its_default(
    instance: object,
    field: str,
    expected: object,
) -> None:
    """Every checkpointed value object pads the field it predates."""
    older = _restore_from_older_state(instance)

    assert getattr(older, field) == expected


def test_a_current_state_is_restored_unchanged() -> None:
    """A state that already carries every field restores the same value."""
    progress = _progress()

    assert _restore_from_older_state(progress, drop=0) == progress


def test_a_current_instance_round_trips_through_pickle() -> None:
    """The custom ``__setstate__`` does not change the pickle round-trip."""
    progress = _progress()

    assert pickle.loads(pickle.dumps(progress)) == progress


def test_a_missing_field_without_a_default_is_rejected() -> None:
    """A non-additive change is refused with a clear error, not a broken read."""
    from kntgraph.core.world import restore_with_defaults

    @dataclasses.dataclass(frozen=True, slots=True)
    class _Required:
        first: int
        second: int

    with pytest.raises(ValueError, match="second"):
        restore_with_defaults(_Required.__new__(_Required), [1])


def test_padding_uses_the_default_factory() -> None:
    """A field with a default factory gets a fresh value per instance."""
    from kntgraph.core.world import restore_with_defaults

    @dataclasses.dataclass(frozen=True, slots=True)
    class _WithFactory:
        first: int
        items: list[int] = dataclasses.field(default_factory=list)

    first = _WithFactory.__new__(_WithFactory)
    second = _WithFactory.__new__(_WithFactory)
    restore_with_defaults(first, [1])
    restore_with_defaults(second, [1])

    assert first.items == []
    assert first.items is not second.items
