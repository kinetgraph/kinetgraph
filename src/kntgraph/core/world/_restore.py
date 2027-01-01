# SPDX-FileCopyrightText: 2026 kinetgraph
# SPDX-License-Identifier: Apache-2.0
"""world._restore -- restore a pickled slotted dataclass onto its fields.

A slotted dataclass pickles as the positional list of its field values,
so a checkpoint predating an added field is short and one predating a
removed field has a surplus. This module maps either onto the current
fields. ``restore_with_defaults`` is re-exported from
:mod:`kntgraph.core.world.component`, where its callers import it.
"""

from __future__ import annotations

import dataclasses
from collections.abc import Sequence
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from kntgraph.core.world.component import DataclassInstance

__all__ = ["restore_with_defaults"]


def _append_default(values: list[object], field: dataclasses.Field[object]) -> None:
    """Append a field's declared default, or refuse when it has none.

    Args:
        values: The value list being assembled.
        field: The field whose default is needed.

    Raises:
        ValueError: When the field declares neither a default nor a
            default factory.
    """
    if field.default is not dataclasses.MISSING:
        values.append(field.default)
        return
    if field.default_factory is not dataclasses.MISSING:
        values.append(field.default_factory())
        return
    raise ValueError(
        f"restore_with_defaults: field {field.name!r} has no default "
        "and is missing from the pickled state; a field added without "
        "a default cannot be upgraded on load."
    )


def _values_from_layout(
    declared: list[dataclasses.Field[object]],
    values: list[object],
    layouts: Sequence[Sequence[str]],
) -> list[object]:
    """Map a pickled state onto the current fields through a declared layout.

    The state is positional and nameless, so which layout wrote it can
    only be inferred from its length. An unknown length, or two layouts
    of the same length, are refused rather than guessed: a wrong guess
    would assign one field's value to another.

    Args:
        declared: The class's current fields, in declaration order.
        values: The pickled state, positionally.
        layouts: The field-name tuples the class has been pickled with,
            oldest first. The newest entry must list the current fields.

    Returns:
        One value per declared field: the pickled value when the matched
        layout names the field, the field's default otherwise.

    Raises:
        ValueError: When no layout explains the state's length, when
            several do, or when a missing field has no default.
    """
    matches = [layout for layout in layouts if len(layout) == len(values)]
    if not matches:
        raise ValueError(
            "restore_with_defaults: no declared layout explains a state of "
            f"length {len(values)}; add the layout to __checkpoint_layouts__ "
            "or migrate the checkpoint."
        )
    if len(matches) > 1:
        raise ValueError(
            "restore_with_defaults: ambiguous layouts for a state of length "
            f"{len(values)} ({[tuple(layout) for layout in matches]}); a "
            "checkpoint cannot be mapped safely."
        )
    by_name = dict(zip(matches[0], values, strict=True))
    resolved: list[object] = []
    for field in declared:
        if field.name in by_name:
            resolved.append(by_name[field.name])
        else:
            _append_default(resolved, field)
    return resolved


def restore_with_defaults(instance: DataclassInstance, state: Sequence[object]) -> None:
    """Restore a pickled slotted dataclass across additive and removed fields.

    ``__getstate__`` of a slotted dataclass is the positional list of its
    field values. An instance pickled before a field was added carries a
    shorter list, and the generated ``__setstate__`` leaves the new slot
    unset, so the first read raises ``AttributeError``. This restores the
    state and fills each missing trailing field with its default, which
    upgrades a checkpoint when it is loaded (ADR-005). ADR-074's
    ``AgentView.cursors`` and ADR-092's
    ``SagaProgressComponent.definition_version`` are the two fields that
    made the gap visible.

    Removing a field is safe only when the class declares its layout
    history in ``__checkpoint_layouts__`` (the field-name tuples it has
    been pickled with, oldest first): the state is matched by length,
    the names that no longer exist are dropped, and an unknown or
    ambiguous length is refused. A class that declares nothing keeps
    the positional behaviour, where a surplus value -- a checkpoint
    written by a newer version -- is ignored.

    Args:
        instance: The instance being restored, already allocated.
        state: The pickled field values, in declaration order. The list
            is heterogeneous by construction (datetimes, mappings,
            components), so no narrower element type than ``object``
            describes it.
    """
    declared = list(instance.__dataclass_fields__.values())
    layouts = getattr(instance, "__checkpoint_layouts__", None)
    if layouts is None:
        values = list(state)
        for missing in declared[len(values) :]:
            _append_default(values, missing)
    else:
        values = _values_from_layout(declared, list(state), layouts)
    # ``strict=False``: a surplus value (a checkpoint written by a newer
    # version) is ignored, as the generated ``__setstate__`` does.
    for field, value in zip(declared, values, strict=False):
        object.__setattr__(instance, field.name, value)
