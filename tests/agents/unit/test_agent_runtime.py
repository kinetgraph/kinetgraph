# SPDX-FileCopyrightText: 2026 kinetgraph
# SPDX-License-Identifier: Apache-2.0
"""Unit tests for the agent runtime rename (``AgentBundle`` -> ``AgentRuntime``).

The rename is a pure API change: the derived runtime keeps its shape
and its behaviour. The tests pin two things:

  - the new names exist and behave as the old ones did;
  - the old names are gone -- the rename is a hard one, with no
    deprecation window (kntgraph-deprecation-policy §2.1: an API change
    updates every call site in the same commit).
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
    runtime = _definition().runtime(agent_id="checkout")

    assert isinstance(runtime, AgentRuntime)
    assert runtime.name == "agent:checkout"
    assert [type(p).__name__ for p in runtime.projections] == ["RoleProjection"]


def test_runtime_module_is_agents_private_runtime() -> None:
    """The derivation lives in ``agents._runtime``; ``_bundle`` is gone."""
    module = importlib.import_module("kntgraph.agents._runtime")

    assert module.AgentRuntime is AgentRuntime
    with pytest.raises(ModuleNotFoundError):
        importlib.import_module("kntgraph.agents._bundle")


def test_the_bundle_names_are_gone() -> None:
    """``AgentBundle``, ``bundle()`` and ``verify_bundle_derivation`` are gone."""
    agents = importlib.import_module("kntgraph.agents")

    with pytest.raises(AttributeError):
        _ = agents.AgentBundle
    assert not hasattr(AgentDefinition, "bundle")
    assert not hasattr(AgentContractVerifier, "verify_bundle_derivation")


def test_unknown_attribute_still_raises_attribute_error() -> None:
    """An unknown attribute on the package raises, as on any module."""
    agents = importlib.import_module("kntgraph.agents")

    with pytest.raises(AttributeError):
        _ = agents.NoSuchName
