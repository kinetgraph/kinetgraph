# SPDX-FileCopyrightText: 2026 kinetgraph
# SPDX-License-Identifier: Apache-2.0
"""Red tests for item 4: the inert agent-level version must go.

``AgentDefinition.version`` is validated and never read.
``derive_runtime`` names the runtime ``agent:<name>`` regardless of
the version, so the field promises a coexistence the runtime does
not deliver, while ``FSMConfig.version`` and ``SagaConfig.version``
carry the drain machinery that does work.

The tests named ``*_keep_*`` and ``*_still_*`` are guards: green
today, and they must stay green after the removal.
"""

from __future__ import annotations

import dataclasses

import pytest

from kntgraph.agents import (
    AgentCapabilityRegistry,
    AgentDefinition,
    AgentLoaderError,
    RoleSpec,
    load_agent_dict,
)
from kntgraph.concordos.fsm import FSMConfig
from kntgraph.concordos.saga import SagaConfig, SagaStepConfig
from kntgraph.testing import AgentContractVerifier, AgentContractViolation


def test_agent_definition_has_no_version_field() -> None:
    """The field must leave the dataclass, not merely stop being read."""
    names = {field.name for field in dataclasses.fields(AgentDefinition)}
    assert "version" not in names

    definition = AgentDefinition(name="checkout", persona=RoleSpec(persona="checkout"))
    assert not hasattr(definition, "version")


def test_loader_rejects_a_top_level_version_key() -> None:
    """A definition file must not carry a key the model no longer has."""
    payload = {
        "name": "checkout",
        "version": "1.0",
        "persona": {"name": "checkout"},
    }

    with pytest.raises(AgentLoaderError, match="version"):
        load_agent_dict(payload, registry=AgentCapabilityRegistry.default())


def test_fsm_and_saga_configs_keep_their_own_version() -> None:
    """Guard: only the agent-level field goes; the drain machinery stays."""
    assert "version" in {field.name for field in dataclasses.fields(FSMConfig)}
    assert "version" in {field.name for field in dataclasses.fields(SagaConfig)}

    saga = SagaConfig(
        name="OrderFulfilment",
        steps=(SagaStepConfig(name="reserve", tool_name="reserve_inventory"),),
        version="2.0",
    )
    assert saga.version == "2.0"


def test_verify_fleet_still_rejects_duplicate_agent_names() -> None:
    """Guard: without a version, the name is the identity -- and it is checked."""
    first = AgentDefinition(name="checkout", persona=RoleSpec(persona="checkout"))
    second = AgentDefinition(name="checkout", persona=RoleSpec(persona="checkout"))

    with pytest.raises(AgentContractViolation, match="Duplicate"):
        AgentContractVerifier.verify_fleet((first, second))
