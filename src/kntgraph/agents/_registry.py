# SPDX-FileCopyrightText: 2026 kinetgraph
#
# SPDX-License-Identifier: Apache-2.0
"""agents._registry -- Explicit capability registry for declarative agents (ADR-093).

Separates agent definition data (YAML/JSON) from typed Python
capability implementations (``Specification``, ``DomainComponent``,
``RoleProjection``). No arbitrary ``importlib`` execution or ``eval``
is ever performed from configuration files.
"""

from __future__ import annotations

import dataclasses
import types
from collections.abc import Mapping
from typing import (
    TYPE_CHECKING,
    ForwardRef,
    Union,
    get_args,
    get_origin,
    get_type_hints,
)

from kntgraph.agents._projection import RoleProjection
from kntgraph.concordos import (
    ContinuityToolUsed,
    DomainStateIs,
    ProfileTierIs,
    Specification,
    StepCompleted,
    StepFailed,
    StepResultEquals,
    StepTimedOut,
)
from kntgraph.core.world.component import DomainComponent

if TYPE_CHECKING:
    from kntgraph.core._typing import JsonValue

__all__ = ["AgentCapabilityRegistry", "AgentLoaderError"]

#: A resolved field annotation: a class, a parameterised generic such
#: as ``list[str]``, a union such as ``str | None``, a forward
#: reference, or the source text of one. ``typing`` exposes no public
#: name for the union of all of them, so the checker names it here.
Annotation = type | types.UnionType | types.GenericAlias | ForwardRef | str


class AgentLoaderError(ValueError):
    """Structured error raised when an agent definition cannot be loaded."""

    def __init__(self, path: str, message: str) -> None:
        self.path = path
        self.message = message
        super().__init__(f"{path}: {message}")


def _annotation_carrier(
    spec_cls: type[Specification], field_name: str, annotation: Annotation
) -> type:
    """A throwaway class carrying one annotation, for resolution.

    ``get_type_hints`` resolves a class's annotations against its
    module's globals. Resolving one field at a time keeps an
    unresolvable annotation -- a name imported only under
    ``TYPE_CHECKING``, a dangling forward reference -- from
    disabling the check for the Specification's other fields.

    Args:
        spec_cls: The Specification the field belongs to.
        field_name: The field's name.
        annotation: The field's declared annotation.

    Returns:
        A class whose only annotation is that field's.
    """
    return type(
        "_AnnotationCarrier",
        (),
        {
            "__annotations__": {field_name: annotation},
            "__module__": spec_cls.__module__,
        },
    )


def _declared_field_types(spec_cls: type[Specification]) -> dict[str, Annotation]:
    """The resolved annotation of each dataclass field of a Specification.

    Args:
        spec_cls: The registered ``Specification`` subclass.

    Returns:
        Field name to annotation, omitting every field whose
        annotation cannot be resolved. Empty when the class is not a
        dataclass. An annotation this checker cannot read constrains
        nothing.
    """
    if not dataclasses.is_dataclass(spec_cls):
        return {}
    resolved: dict[str, Annotation] = {}
    for field in dataclasses.fields(spec_cls):
        try:
            hints = get_type_hints(
                _annotation_carrier(spec_cls, field.name, field.type)
            )
        except (NameError, TypeError):
            continue
        resolved[field.name] = hints[field.name]
    return resolved


def _annotation_name(annotation: Annotation) -> str:
    """A human-readable name for an annotation, for the error message."""
    return getattr(annotation, "__name__", None) or str(annotation)


def _matches_scalar(value: JsonValue, annotation: Annotation) -> bool | None:
    """Whether a JSON scalar satisfies a scalar annotation.

    Args:
        value: The value the definition file supplied.
        annotation: The declared field annotation.

    Returns:
        The verdict, or ``None`` when the annotation is not a scalar
        type this checker knows.
    """
    if annotation is type(None):
        return value is None
    if annotation is bool:
        return isinstance(value, bool)
    if annotation is int:
        return isinstance(value, int) and not isinstance(value, bool)
    if annotation is float:
        # A JSON number without a fraction is an ``int``; both are
        # acceptable for a float field. A bool is not a number here.
        return isinstance(value, int | float) and not isinstance(value, bool)
    if annotation is str:
        return isinstance(value, str)
    return None


def _matches_tuple(value: JsonValue, args: tuple[Annotation, ...]) -> bool:
    """Whether a value satisfies a variadic or fixed tuple annotation."""
    if not isinstance(value, list | tuple):
        return False
    if len(args) == 2 and args[1] is Ellipsis:
        return all(_value_matches(item, args[0]) for item in value)
    if len(value) != len(args):
        return False
    return all(_value_matches(item, arg) for item, arg in zip(value, args, strict=True))


def _matches_mapping(value: JsonValue, args: tuple[Annotation, ...]) -> bool:
    """Whether a value satisfies a ``dict[K, V]`` / ``Mapping[K, V]`` annotation."""
    return isinstance(value, dict) and all(
        _value_matches(key, args[0]) and _value_matches(item, args[1])
        for key, item in value.items()
    )


def _matches_container(value: JsonValue, annotation: Annotation) -> bool | None:
    """Whether a value satisfies a container annotation.

    Args:
        value: The value the definition file supplied.
        annotation: The declared field annotation.

    Returns:
        The verdict, or ``None`` when the annotation is not a container
        this checker knows.
    """
    origin = get_origin(annotation)
    args = get_args(annotation)
    if origin is list and args:
        return isinstance(value, list) and all(
            _value_matches(item, args[0]) for item in value
        )
    if origin is tuple and args:
        return _matches_tuple(value, args)
    if (origin is dict or origin is Mapping) and len(args) == 2:
        return _matches_mapping(value, args)
    return None


def _value_matches(value: JsonValue, annotation: Annotation) -> bool:
    """Whether a JSON value satisfies a declared field annotation.

    The checker validates what it understands -- the JSON scalars,
    optionals, lists, tuples and string-keyed mappings -- and accepts
    anything else, including a container annotation written without
    parameters. An annotation it cannot read must not reject a valid
    definition.

    Args:
        value: The value the definition file supplied.
        annotation: The declared field annotation.

    Returns:
        ``True`` when the value satisfies the annotation.
    """
    origin = get_origin(annotation)
    args = get_args(annotation)
    if origin is types.UnionType or origin is Union:
        return any(_value_matches(value, arg) for arg in args)
    scalar = _matches_scalar(value, annotation)
    if scalar is not None:
        return scalar
    container = _matches_container(value, annotation)
    if container is not None:
        return container
    return True


def _validate_spec_args(
    spec_cls: type[Specification],
    kwargs: Mapping[str, JsonValue],
    *,
    path: str,
) -> None:
    """Reject an argument whose JSON type does not match the declared field.

    A frozen dataclass validates neither the presence nor the type of
    what it is handed, so a mistyped value in a definition file would
    otherwise only explode when the Specification is evaluated.

    Args:
        spec_cls: The registered ``Specification`` subclass.
        kwargs: The arguments the definition file supplied.
        path: The dotted path of the spec expression, for the error.

    Raises:
        AgentLoaderError: When an argument's type does not match.
    """
    declared = _declared_field_types(spec_cls)
    for field_name, value in kwargs.items():
        annotation = declared.get(field_name)
        if annotation is None:
            continue
        if not _value_matches(value, annotation):
            raise AgentLoaderError(
                f"{path}.args.{field_name}",
                f"expected {_annotation_name(annotation)}, got {type(value).__name__}",
            )


def _validate_reg_name(name: str, kind: str, existing: Mapping[str, object]) -> None:
    if not name or not name.strip():
        raise ValueError(f"{kind} registry name must be a non-empty string.")
    if name in existing:
        raise ValueError(f"{kind} registry contains duplicate name {name!r}.")


class AgentCapabilityRegistry:
    """Explicit symbol table mapping symbolic names to typed Python capabilities."""

    __slots__ = ("_components", "_role_projections", "_specs")

    def __init__(self) -> None:
        self._specs: dict[str, type[Specification]] = {}
        self._components: dict[str, type[DomainComponent]] = {}
        self._role_projections: dict[str, type[RoleProjection]] = {}

    @classmethod
    def default(cls) -> AgentCapabilityRegistry:
        """Create a registry pre-populated with built-in framework Specifications."""
        registry = cls()
        for name, spec_cls in (
            ("domain_state_is", DomainStateIs),
            ("profile_tier_is", ProfileTierIs),
            ("continuity_tool_used", ContinuityToolUsed),
            ("step_completed", StepCompleted),
            ("step_failed", StepFailed),
            ("step_timed_out", StepTimedOut),
            ("step_result_equals", StepResultEquals),
        ):
            registry.register_spec(name, spec_cls)
        return registry

    def register_spec(
        self, name: str, spec_cls: type[Specification]
    ) -> AgentCapabilityRegistry:
        """Register a ``Specification`` subclass under a symbolic name."""
        _validate_reg_name(name, "Specification", self._specs)
        self._specs[name] = spec_cls
        return self

    def register_component(
        self, name: str, component_cls: type[DomainComponent]
    ) -> AgentCapabilityRegistry:
        """Register a concrete ``DomainComponent`` subclass under a symbolic name."""
        _validate_reg_name(name, "DomainComponent", self._components)
        if component_cls is DomainComponent:
            raise ValueError(
                "Cannot register abstract DomainComponent base; "
                "register a concrete subclass."
            )
        self._components[name] = component_cls
        return self

    def register_role_projection(
        self, name: str, projection_cls: type[RoleProjection]
    ) -> AgentCapabilityRegistry:
        """Register a ``RoleProjection`` subclass under a symbolic name."""
        _validate_reg_name(name, "RoleProjection", self._role_projections)
        if not issubclass(projection_cls, RoleProjection):
            raise ValueError(f"{projection_cls.__name__} must subclass RoleProjection.")
        self._role_projections[name] = projection_cls
        return self

    def resolve_spec(
        self,
        name: str,
        args: Mapping[str, JsonValue] | None = None,
        *,
        path: str = "<spec>",
    ) -> Specification:
        """Instantiate a registered ``Specification`` with validated kwargs.

        Args:
            name: The symbolic name the definition file used.
            args: The arguments the definition file supplied.
            path: The dotted path of the spec expression, for the error.

        Returns:
            The instantiated Specification.

        Raises:
            AgentLoaderError: When the name is unregistered, an
                argument's type does not match the declared field, or
                the constructor refuses the arguments.
        """
        spec_cls = self._specs.get(name)
        if spec_cls is None:
            raise AgentLoaderError(
                path, f"unregistered specification {name!r} in capability registry"
            )
        kwargs = dict(args) if args else {}
        _validate_spec_args(spec_cls, kwargs, path=path)
        try:
            return spec_cls(**kwargs)
        except (TypeError, ValueError) as exc:
            raise AgentLoaderError(
                path, f"invalid arguments for specification {name!r}: {exc}"
            ) from exc

    def resolve_component(
        self, name: str, *, path: str = "<component>"
    ) -> type[DomainComponent]:
        """Resolve a registered ``DomainComponent`` subclass by name."""
        comp_cls = self._components.get(name)
        if comp_cls is None:
            raise AgentLoaderError(
                path, f"unregistered domain component {name!r} in capability registry"
            )
        return comp_cls

    def resolve_role_projection(
        self, name: str, *, path: str = "<role_projection>"
    ) -> type[RoleProjection]:
        """Resolve a registered ``RoleProjection`` subclass by name."""
        proj_cls = self._role_projections.get(name)
        if proj_cls is None:
            raise AgentLoaderError(
                path, f"unregistered role projection {name!r} in capability registry"
            )
        return proj_cls
