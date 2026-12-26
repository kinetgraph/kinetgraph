# SPDX-FileCopyrightText: 2026 kinetgraph
# SPDX-License-Identifier: Apache-2.0
"""Unit tests for the agent runtime rename (``AgentBundle`` -> ``AgentRuntime``).

The rename is a pure API change: the derived runtime keeps its shape
and its behaviour. The tests pin three things:

  - the new names exist and behave exactly as the old ones did;
  - the old names still resolve, emit ``DeprecationWarning`` and
    return the same objects (kntgraph-deprecation-policy §2.1: one
    minor cycle of warning, then removal);
  - the word "bundle" is gone from the agent layer's module layout.
"""

from __future__ import annotations

import importlib

import pytest

from kntgraph.agents import AgentDefinition, AgentRuntime, RoleSpec
from kntgraph.testing import AgentContractVerifier


def _definition() -> AgentDefinition:
    return AgentDefinition(name="checkout", persona=RoleSpec(persona="checkout"))


def test_runtime_is_derived_from_the_definition() -> None:
    """``AgentDefinition.runtime()`` returns the derived ``AgentRuntime``."""
    runtime = _definition().runtime()

    assert isinstance(runtime, AgentRuntime)
    assert runtime.name == "agent:checkout"
    assert [type(p).__name__ for p in runtime.projections] == ["RoleProjection"]


def test_runtime_module_is_agents_private_runtime() -> None:
    """The derivation lives in ``agents._runtime``; ``_bundle`` is gone."""
    module = importlib.import_module("kntgraph.agents._runtime")

    assert module.AgentRuntime is AgentRuntime
    with pytest.raises(ModuleNotFoundError):
        importlib.import_module("kntgraph.agents._bundle")


def test_deprecated_agent_bundle_alias_warns_and_is_the_same_class() -> None:
    """``kntgraph.agents.AgentBundle`` warns and resolves to ``AgentRuntime``."""
    import kntgraph.agents as agents

    with pytest.warns(DeprecationWarning, match="AgentRuntime"):
        legacy = agents.AgentBundle

    assert legacy is AgentRuntime


def test_unknown_attribute_still_raises_attribute_error() -> None:
    """The deprecation hook resolves only ``AgentBundle``."""
    import kntgraph.agents as agents

    with pytest.raises(AttributeError, match="no attribute"):
        _ = agents.NoSuchName


def test_deprecated_bundle_method_warns_and_returns_the_runtime() -> None:
    """``AgentDefinition.bundle()`` warns and returns the same runtime."""
    definition = _definition()

    with pytest.warns(DeprecationWarning, match="runtime"):
        legacy = definition.bundle()

    assert isinstance(legacy, AgentRuntime)
    assert legacy.name == definition.runtime().name


def test_deprecated_verify_bundle_derivation_warns_and_passes() -> None:
    """``verify_bundle_derivation`` warns and still verifies the runtime."""
    definition = _definition()

    with pytest.warns(DeprecationWarning, match="verify_runtime_derivation"):
        AgentContractVerifier.verify_bundle_derivation(definition)
