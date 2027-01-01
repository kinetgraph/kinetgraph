# SPDX-FileCopyrightText: 2026 kinetgraph
#
# SPDX-License-Identifier: Apache-2.0

"""The weather agent -- declared as data (ADR-088).

An agent is one ``AgentDefinition``: its capability policy, its state
machine and its workflows. The framework derives the installable
runtime from this declaration (``definition.runtime(agent_ids=...)``
yields the systems and the projections the dispatcher registers, and
requires an explicit scope), so nothing here is hand-wired.

The declaration holds no runtime handle and no derived state. The
``Principal`` that authorises the agent's outbound requests is supplied
by the host at install time.
"""

from kntgraph.agents import AgentDefinition, AgentInterface, ToolPolicy

from ..components.location_intent import LocationIntent
from ..concordos.weather_fsm_concordo import WeatherFSMConcordo
from ..concordos.weather_saga_concordo import WeatherSagaConcordo


WEATHER_AGENT = AgentDefinition(
    name="weather",
    policy=ToolPolicy(
        # The capability policy (ADR-088 §3.5): the names of the
        # tools this agent may request. It is projected into
        # ``RoleComponent.allowed_tools``, which is what gate 2 of
        # the three-gate model reads. An empty allow-list forbids
        # every tool -- the component is installed, so the
        # permissive fallback does not apply.
        allowed_tools=("open_meteo_api",),
    ),
    # External contract (ADR-090): the fact this agent reacts to. The
    # gateway produces it outside the fleet, so a fleet verification
    # declares it external.
    interface=AgentInterface(inbound_events=("weather.requested",)),
    # The reactive cycle -- zero-token governance.
    fsm=WeatherFSMConcordo,
    # The deliberative cycle -- tool orchestration with compensation.
    sagas=(WeatherSagaConcordo,),
    # The domain components the agent's rules read, addressed by
    # their concrete class.
    domain_types=(LocationIntent,),
)
