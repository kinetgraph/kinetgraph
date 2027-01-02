# SPDX-FileCopyrightText: 2026 kinetgraph
#
# SPDX-License-Identifier: Apache-2.0
"""Compatibility corpus — the definition-file format only grows (ADR-097).

The format carries no version field, and that is a decision, not an
omission: the commitment is that a file written today keeps loading, so the
only mechanism that can hold it is a corpus of files that must never stop
loading, plus a check that the corpus covers every key the schema declares.

A key that is removed, renamed or narrowed breaks a corpus file. A key
that is added without a corpus file fails the coverage assertion, which
forces the author to write the very file that will guard it from then on.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any, get_args

import pytest
import yaml

from kntgraph.agents import (
    AgentCapabilityRegistry,
    AgentDefinitionSchema,
    AgentLoaderError,
    RoleProjection,
    load_agent_dict,
    load_agent_yaml,
)
from kntgraph.concordos import Specification, StepContext
from kntgraph.core._typing import JsonValue
from kntgraph.core.world import DomainComponent

#: The corpus: every file here must load, forever.
CORPUS = Path(__file__).resolve().parents[1] / "definitions"

#: The Specification expression keys the loader compiles. They are not
#: Pydantic fields -- the loader reads them -- so they are named here.
_SPEC_EXPRESSION_KEYS = frozenset({"spec", "args", "all_of", "any_of", "not"})


@dataclass(frozen=True, slots=True)
class OrderComponent(DomainComponent):
    """The component the corpus registers as ``order``."""

    status: str = "draft"
    amount: float = 0.0
    order_id: str = ""


@dataclass(frozen=True, slots=True)
class AmountWithinLimit(Specification):
    """The guard the corpus names as ``amount_within_limit``."""

    min_amount: float
    max_amount: float

    def is_satisfied_by(self, ctx: StepContext) -> bool:
        order = ctx.get_component(OrderComponent)
        return order is not None and self.min_amount <= order.amount <= self.max_amount


@dataclass(frozen=True, slots=True)
class OrderIsFree(Specification):
    """The zero-argument predicate the corpus names as ``order_is_free``."""

    def is_satisfied_by(self, ctx: StepContext) -> bool:
        order = ctx.get_component(OrderComponent)
        return order is not None and order.amount == 0.0


class CompatRoleProjection(RoleProjection):
    """The projection the corpus registers as ``compat_role``."""


def _registry() -> AgentCapabilityRegistry:
    """The registry that resolves the corpus's symbolic names."""
    return (
        AgentCapabilityRegistry.default()
        .register_component("order", OrderComponent)
        .register_spec("amount_within_limit", AmountWithinLimit)
        .register_spec("order_is_free", OrderIsFree)
        .register_role_projection("compat_role", CompatRoleProjection)
    )


def _corpus_files() -> list[Path]:
    """Every definition file in the corpus."""
    return sorted(CORPUS.glob("*.yaml"))


def _schema_models() -> list[Any]:
    """Every Pydantic model the definition-file schema is built from.

    The nested models are reached through the annotations, so the public
    surface only has to export the top-level one.

    Returns:
        The models, deepest first.
    """
    found: list[Any] = []
    pending: list[Any] = [AgentDefinitionSchema]
    seen: set[int] = set()
    while pending:
        model = pending.pop()
        if id(model) in seen or not hasattr(model, "model_fields"):
            continue
        seen.add(id(model))
        found.append(model)
        for field in model.model_fields.values():
            for arg in get_args(field.annotation):
                pending.append(arg)
    return found


def _keys_of(node: object) -> set[str]:
    """Every mapping key in a parsed definition file, at any depth."""
    keys: set[str] = set()
    if isinstance(node, dict):
        for key, value in node.items():
            keys.add(str(key))
            keys |= _keys_of(value)
    elif isinstance(node, list):
        for item in node:
            keys |= _keys_of(item)
    return keys


def test_the_corpus_is_not_empty() -> None:
    """A corpus with no files would make every other test here vacuous."""
    assert _corpus_files(), f"no definition file under {CORPUS}"


@pytest.mark.parametrize("path", _corpus_files(), ids=lambda path: path.name)
def test_every_corpus_file_still_loads(path: Path) -> None:
    """A file written today must keep loading, with no migration."""
    definition = load_agent_yaml(path, registry=_registry())

    assert definition.name.startswith("compat-")


def test_the_corpus_covers_every_schema_key() -> None:
    """A key that enters the format must arrive with a file that uses it."""
    declared = {
        field_name for model in _schema_models() for field_name in model.model_fields
    } | _SPEC_EXPRESSION_KEYS

    used: set[str] = set()
    for path in _corpus_files():
        used |= _keys_of(load_agent_yaml_document(path))

    missing = sorted(declared - used)
    assert not missing, (
        f"the schema declares keys no corpus file uses: {missing}. Add a "
        f"definition file that exercises them, so the format's growth is "
        f"guarded by a file that must keep loading."
    )


def load_agent_yaml_document(path: Path) -> JsonValue:
    """The corpus file as data, for the key-coverage check.

    Args:
        path: The file to read.

    Returns:
        The parsed document.
    """
    return yaml.safe_load(path.read_text(encoding="utf-8"))


def test_an_unknown_key_is_refused_and_named() -> None:
    """The diagnostic that replaces a version field: fail closed, and say which key."""
    document: dict[str, JsonValue] = {
        "name": "compat-unknown-key",
        "policy": {"allowed_tools": []},
        "format_version": 1,
    }

    with pytest.raises(AgentLoaderError) as excinfo:
        load_agent_dict(document, registry=_registry())

    assert "format_version" in str(excinfo.value)
