# SPDX-FileCopyrightText: 2026 kinetgraph
#
# SPDX-License-Identifier: Apache-2.0

"""The weather agent -- declared as data (ADR-088).

An agent is one ``AgentDefinition``: its capability policy, its state
machine and its workflows. The framework derives the installable
runtime from this declaration (``definition.runtime(...)`` yields the
systems and the projections the dispatcher registers), so nothing here
is hand-wired.

The declaration holds no runtime handle and no derived state. The
``Principal`` that authorises the agent's outbound requests is supplied
by the host at install time.
"""

from kntgraph.agents import AgentDefinition, ToolPolicy

from ..components.location_intent import LocationIntent

WEATHER_AGENT = AgentDefinition(
    name="weather",
    # The capability policy (ADR-088 §3.5): the names of the tools this
    # agent may request. The derived ``RoleProjection`` seeds it into
    # ``RoleComponent.allowed_tools``, which is what gate 2 of the
    # three-gate model reads. An empty allow-list forbids every tool --
    # the component is seeded, so the permissive fallback does not apply.
    policy=ToolPolicy(allowed_tools=("open_meteo_api",)),
    # The reactive cycle -- zero-token governance. ``None`` means
    # the agent declares no state machine.
    fsm=None,
    # The deliberative cycle -- tool orchestration with
    # compensation.
    sagas=(),
    # The domain components the agent's rules read, addressed by
    # their concrete class.
    domain_types=(LocationIntent,),
)
