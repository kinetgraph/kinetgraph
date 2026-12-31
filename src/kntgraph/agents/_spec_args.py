# SPDX-FileCopyrightText: 2026 kinetgraph
# SPDX-License-Identifier: Apache-2.0
"""agents._spec_args -- type-check a definition file's Specification arguments.

A frozen dataclass validates neither presence nor type, so a mistyped
value in a definition file would only explode at evaluation time. This
module resolves each declared field annotation and checks the supplied
JSON value against it.

An annotation the checker cannot read constrains nothing: rejecting
what cannot be read would reject valid definitions.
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

if TYPE_CHECKING:
    from kntgraph.concordos import Specification
    from kntgraph.core._typing import JsonValue

__all__ = ["validate_spec_args"]

#: A resolved field annotation: a class, a parameterised generic such
#: as ``list[str]``, a union such as ``str | None``, a forward
#: reference, or the source text of one. ``typing`` exposes no public
#: name for the union of all of them, so the checker names it here.
Annotation = type | types.UnionType | types.GenericAlias | ForwardRef | str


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


def validate_spec_args(
    spec_cls: type[Specification],
    kwargs: Mapping[str, JsonValue],
    *,
    path: str,
    error_cls: type[Exception],
) -> None:
    """Reject an argument whose JSON type does not match the declared field.

    A frozen dataclass validates neither the presence nor the type of
    what it is handed, so a mistyped value in a definition file would
    otherwise only explode when the Specification is evaluated.

    Args:
        spec_cls: The registered ``Specification`` subclass.
        kwargs: The arguments the definition file supplied.
        path: The dotted path of the spec expression, for the error.

    Args:
        error_cls: The loader's error type, raised on a mismatch.

    Raises:
        Exception: Of ``error_cls``, when an argument's type does not
            match the declared field.
    """
    declared = _declared_field_types(spec_cls)
    for field_name, value in kwargs.items():
        annotation = declared.get(field_name)
        if annotation is None:
            continue
        if not _value_matches(value, annotation):
            raise error_cls(
                f"{path}.args.{field_name}",
                f"expected {_annotation_name(annotation)}, got {type(value).__name__}",
            )
