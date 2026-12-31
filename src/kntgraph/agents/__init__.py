# SPDX-FileCopyrightText: 2026 kinetgraph
#
# SPDX-License-Identifier: Apache-2.0

"""
kntgraph.agents -- declarative agents and vertical adapters over Kinetgraph.

This package provides:

  - ``tools/``        -- concrete tool adapters (LiteLLM, ...).
  - ``role_systems/`` -- semantic role systems that emit tool requests
                         under Gate 2 authorisation (ADR-060).
  - ``config/``       -- environment-driven LLM and budget configuration.
  - ``knowledge/``    -- solution projection into the knowledge graph.
  - ``memory/``       -- solution lookup, extraction, and promotion.

Declarative agent model (ADR-088)
---------------------------------

Above the tools and role systems, this package provides the
**declarative model of an agent**: the developer fills one frozen
dataclass and the framework derives the installable runtime from it.

  - ``RoleSpec``       -- persona and capability policy.
  - ``AgentDefinition`` -- the agent: persona, role event type, FSM,
    sagas, domain types, and optional extensibility hooks.
  - ``AgentRuntime``   -- the derived runtime (systems + projections).
  - ``RoleProjection`` -- materialises ``RoleComponent`` from the
    role event stream.

    definition = AgentDefinition(
        name="checkout",
        persona=RoleSpec(
            persona="checkout",
            allowed_tools=("reserve_inventory", "charge_payment"),
        ),
        fsm=fsm_config,
        sagas=(saga_config,),
    )

    definition.install(dispatcher, principal=principal)

See ADR-088 and ``docs/declarative_agent_modelling.md``.
"""

from kntgraph.agents._definition import AgentDefinition, AgentInterface, ToolPolicy
from kntgraph.agents._loader import load_agent_dict, load_agent_json, load_agent_yaml
from kntgraph.agents._projection import RoleProjection
from kntgraph.agents._registry import AgentCapabilityRegistry, AgentLoaderError
from kntgraph.agents._runtime import AgentRuntime

__all__ = [
    "AgentCapabilityRegistry",
    "AgentDefinition",
    "AgentInterface",
    "AgentLoaderError",
    "AgentRuntime",
    "RoleProjection",
    "ToolPolicy",
    "load_agent_dict",
    "load_agent_json",
    "load_agent_yaml",
]
