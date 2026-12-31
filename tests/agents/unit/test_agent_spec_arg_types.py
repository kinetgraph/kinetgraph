# SPDX-FileCopyrightText: 2026 kinetgraph
# SPDX-License-Identifier: Apache-2.0
"""Tests for item 2: the ``Specification`` argument type checker.

``AgentCapabilityRegistry.resolve_spec`` validates the JSON arguments
a definition file supplies against the ``Specification``'s declared
field types. A frozen dataclass validates neither presence nor type,
so without this check a mistyped value in a definition file only
explodes when the predicate is evaluated.

The checker understands the JSON scalars, optionals, lists, tuples
and string-keyed mappings. An annotation it cannot read -- a custom
class, an unresolvable forward reference, a Specification that is
not a dataclass -- constrains nothing, because a checker that
rejects what it cannot read would reject valid definitions.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field

import pytest

from kntgraph.agents import AgentCapabilityRegistry, AgentLoaderError
from kntgraph.concordos import Specification, StepContext
from kntgraph.core._typing import JsonValue


@dataclass(frozen=True, slots=True)
class _Scalars(Specification):
    """One field per JSON scalar."""

    text: str
    count: int
    ratio: float
    flag: bool

    def is_satisfied_by(self, ctx: StepContext) -> bool:
        return True


@dataclass(frozen=True, slots=True)
class _Optional(Specification):
    """A field that accepts ``None``."""

    text: str | None = None

    def is_satisfied_by(self, ctx: StepContext) -> bool:
        return self.text is not None


@dataclass(frozen=True, slots=True)
class _Containers(Specification):
    """The container shapes a definition file can supply."""

    tags: tuple[str, ...] = ()
    pair: tuple[str, int] = ("", 0)
    counts: dict[str, int] = field(default_factory=dict)
    items: list[str] = field(default_factory=list)

    def is_satisfied_by(self, ctx: StepContext) -> bool:
        return True


@dataclass(frozen=True, slots=True)
class _Unknown(Specification):
    """A field whose annotation the checker does not understand."""

    payload: object = None

    def is_satisfied_by(self, ctx: StepContext) -> bool:
        return self.payload is not None


@dataclass(frozen=True, slots=True)
class _BareContainers(Specification):
    """Container annotations without parameters, plus a ``Mapping``."""

    tags: tuple = ()
    counts: dict = field(default_factory=dict)
    items: list = field(default_factory=list)
    lookup: Mapping[str, int] = field(default_factory=dict)

    def is_satisfied_by(self, ctx: StepContext) -> bool:
        return True


@dataclass(frozen=True, slots=True)
class _Unresolvable(Specification):
    """A field whose annotation cannot be resolved at all."""

    ghost: DoesNotExist = None  # noqa: F821  # unresolvable on purpose

    def is_satisfied_by(self, ctx: StepContext) -> bool:
        return True


class _PlainSpec(Specification):
    """A Specification that is not a dataclass."""

    def __init__(self, **kwargs: object) -> None:
        self.kwargs = kwargs

    def is_satisfied_by(self, ctx: StepContext) -> bool:
        return True


def _registry() -> AgentCapabilityRegistry:
    return (
        AgentCapabilityRegistry.default()
        .register_spec("scalars", _Scalars)
        .register_spec("optional", _Optional)
        .register_spec("containers", _Containers)
        .register_spec("bare", _BareContainers)
        .register_spec("unknown", _Unknown)
        .register_spec("unresolvable", _Unresolvable)
        .register_spec("plain", _PlainSpec)
    )


@pytest.mark.parametrize(
    ("name", "args", "field_name"),
    [
        ("scalars", {"text": 1, "count": 1, "ratio": 1.0, "flag": True}, "text"),
        ("scalars", {"text": None, "count": 1, "ratio": 1.0, "flag": True}, "text"),
        (
            "scalars",
            {"text": "a", "count": 1.0, "ratio": 1.0, "flag": True},
            "count",
        ),
        (
            "scalars",
            {"text": "a", "count": True, "ratio": 1.0, "flag": True},
            "count",
        ),
        (
            "scalars",
            {"text": "a", "count": 1, "ratio": "1.0", "flag": True},
            "ratio",
        ),
        (
            "scalars",
            {"text": "a", "count": 1, "ratio": True, "flag": True},
            "ratio",
        ),
        (
            "scalars",
            {"text": "a", "count": 1, "ratio": 1.0, "flag": "yes"},
            "flag",
        ),
        ("optional", {"text": 1}, "text"),
        ("containers", {"tags": ["a", 1]}, "tags"),
        ("containers", {"tags": "a"}, "tags"),
        ("containers", {"pair": ["a"]}, "pair"),
        ("containers", {"pair": ["a", "b"]}, "pair"),
        ("containers", {"pair": "a"}, "pair"),
        ("containers", {"counts": {1: 1}}, "counts"),
        ("containers", {"counts": {"a": "b"}}, "counts"),
        ("containers", {"counts": []}, "counts"),
        ("containers", {"items": [1]}, "items"),
        ("containers", {"items": "a"}, "items"),
    ],
    ids=[
        "int-for-str",
        "none-for-str",
        "float-for-int",
        "bool-for-int",
        "str-for-float",
        "bool-for-float",
        "str-for-bool",
        "int-for-optional-str",
        "bad-element-in-variadic-tuple",
        "scalar-for-variadic-tuple",
        "short-fixed-tuple",
        "bad-element-in-fixed-tuple",
        "scalar-for-fixed-tuple",
        "non-str-key-in-mapping",
        "bad-value-in-mapping",
        "list-for-mapping",
        "bad-element-in-list",
        "scalar-for-list",
    ],
)
def test_a_mistyped_argument_is_rejected(
    name: str, args: dict[str, JsonValue], field_name: str
) -> None:
    """A JSON value the declared field cannot hold fails at resolve time."""
    with pytest.raises(AgentLoaderError, match=field_name):
        _registry().resolve_spec(name, args)


@pytest.mark.parametrize(
    ("name", "args"),
    [
        ("scalars", {"text": "a", "count": 1, "ratio": 1.0, "flag": True}),
        ("scalars", {"text": "a", "count": 1, "ratio": 1, "flag": False}),
        ("optional", {"text": None}),
        ("optional", {"text": "a"}),
        (
            "containers",
            {
                "tags": ["a", "b"],
                "pair": ["a", 1],
                "counts": {"a": 1},
                "items": ["x"],
            },
        ),
        ("containers", {}),
        ("unknown", {"payload": {"anything": [1, 2]}}),
        ("unresolvable", {"ghost": "value"}),
        ("plain", {"anything": 1}),
    ],
    ids=[
        "scalars",
        "int-for-float",
        "none-for-optional",
        "str-for-optional",
        "containers",
        "containers-defaults",
        "unknown-annotation",
        "unresolvable-annotation",
        "not-a-dataclass",
    ],
)
def test_a_well_typed_argument_is_accepted(
    name: str, args: dict[str, JsonValue]
) -> None:
    """A value the declared field can hold resolves into a Specification."""
    assert _registry().resolve_spec(name, args) is not None


def test_a_bare_container_annotation_constrains_nothing() -> None:
    """A ``tuple`` / ``dict`` / ``list`` without parameters accepts any container."""
    spec = _registry().resolve_spec(
        "bare",
        {
            "tags": ["a", 1],
            "counts": {1: "b"},
            "items": [1],
            "lookup": {"a": 1},
        },
    )

    assert spec is not None


def test_a_mapping_annotation_is_checked() -> None:
    """``Mapping[str, int]`` is validated like ``dict[str, int]``."""
    with pytest.raises(AgentLoaderError, match="lookup"):
        _registry().resolve_spec("bare", {"lookup": {"a": "b"}})


def test_the_error_path_names_the_argument() -> None:
    """The dotted path of the spec expression reaches the argument."""
    with pytest.raises(AgentLoaderError) as excinfo:
        _registry().resolve_spec(
            "scalars",
            {"text": 1, "count": 1, "ratio": 1.0, "flag": True},
            path="sagas[0].steps[1].skip_when",
        )

    assert excinfo.value.path == "sagas[0].steps[1].skip_when.args.text"


def test_a_builtin_json_value_field_accepts_any_json() -> None:
    """``StepResultEquals.value`` is a recursive union: anything JSON fits."""
    spec = AgentCapabilityRegistry.default().resolve_spec(
        "step_result_equals",
        {"step_name": "charge", "field": "status", "value": {"nested": [1, "a", None]}},
    )

    assert spec is not None


def test_a_builtin_scalar_field_is_still_checked() -> None:
    """The built-in specs are checked exactly like a vertical's."""
    with pytest.raises(AgentLoaderError, match="step_name"):
        AgentCapabilityRegistry.default().resolve_spec(
            "step_result_equals",
            {"step_name": 1, "field": "status", "value": None},
        )
