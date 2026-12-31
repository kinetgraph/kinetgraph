# SPDX-FileCopyrightText: 2026 kinetgraph
#
# SPDX-License-Identifier: Apache-2.0

"""
world.component -- The `Component` protocol.

Marker protocol for ECS Components (Domain Memory).
Users should inherit or implement this protocol when
creating domain-specific facts that must be projected
into the World.

Example:
    @dataclass(frozen=True, slots=True)
    class CompanySizeProjection(Component):
        company_size: str
"""

import dataclasses
from collections.abc import Callable, Sequence
from typing import ClassVar, Protocol, TypeVar


class DomainComponent:
    """
    Base class for Domain Memory ECS Components.
    """

    __domain_registry__: ClassVar[dict[str, type["DomainComponent"]]] = {}


class DataclassInstance(Protocol):
    """Structural type of a dataclass instance (``__dataclass_fields__``).

    The protocol exists so :func:`restore_with_defaults` can name what
    it restores without importing ``Any`` into a framework signature
    (kntgraph-type-discipline §3).
    """

    __dataclass_fields__: ClassVar[dict[str, "dataclasses.Field[object]"]]


def _append_default(values: list[object], field: "dataclasses.Field[object]") -> None:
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
    declared: list["dataclasses.Field[object]"],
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


T = TypeVar("T", bound=type[DomainComponent])


def domain_component(event_type: str) -> Callable[[T], T]:
    """
    Decorator to register a DomainComponent for auto-hydration during World folds.
    Must be applied AFTER @dataclass if slots=True is used.

    Example:
        @domain_component("my.event.loaded")
        @dataclass(frozen=True, slots=True)
        class MyComp(DomainComponent):
            pass

    Collision detection
    -------------------

    The registry is process-wide (a single
    ``ClassVar[dict]`` on :class:`DomainComponent`). When two
    modules register a different class for the same
    ``event_type``, the second import would silently overwrite
    the first and the fold would hydrate the wrong class for
    every subsequent event of that type — a subtle and
    load-order-dependent bug that is invisible to the test
    that registered last.

    To prevent this, the decorator detects three cases:

      1. ``event_type`` is already registered with the SAME
         class → idempotent re-registration (no-op).
      2. ``event_type`` is already registered with a DIFFERENT
         class → ``ValueError`` at import time. The error
         message names both classes and points to the
         ``__domain_registry__`` so the operator can either
         namespace the event_type or remove one of the
         registrations.
      3. ``event_type`` is not yet registered → registers
         normally.

    Test cleanup
    ------------

    Tests that use a namespaced event_type do not need any
    cleanup. Tests that reuse a generic event_type (e.g.
    ``"order.submit"``) collide; the namespacing is a one-line
    fix per test class.

    For tests that intentionally want a clean registry (rare;
    the registry is meant to be process-wide), call
    :func:`reset_domain_registry`.
    """

    def wrapper(cls: T) -> T:
        existing = DomainComponent.__domain_registry__.get(event_type)
        if existing is not None and existing is not cls:
            raise ValueError(
                f"Duplicate @domain_component registration for "
                f"event_type={event_type!r}: "
                f"{existing.__module__}.{existing.__name__} is already "
                f"registered; refusing to overwrite with "
                f"{cls.__module__}.{cls.__name__}. "
                f"Either namespace the event_type (e.g. "
                f"'{event_type}.{cls.__name__}'), remove one of the "
                f"decorator applications, or call "
                f"reset_domain_registry() before importing both "
                f"modules."
            )
        DomainComponent.__domain_registry__[event_type] = cls
        return cls

    return wrapper


def reset_domain_registry() -> None:
    """
    Clear the ``DomainComponent.__domain_registry__``.

    Test-only helper. Production code MUST NOT call this — the
    registry is meant to be process-wide so a domain component
    registered once at import time is reachable by every fold
    without re-registration. The few tests that need a clean
    registry (e.g. to assert the registry contract itself)
    should call this in their setup.
    """
    DomainComponent.__domain_registry__.clear()


__all__ = [
    "DataclassInstance",
    "DomainComponent",
    "domain_component",
    "reset_domain_registry",
    "restore_with_defaults",
]
