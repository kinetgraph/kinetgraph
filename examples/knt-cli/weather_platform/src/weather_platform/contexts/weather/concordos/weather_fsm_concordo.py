# SPDX-FileCopyrightText: 2026 kinetgraph
#
# SPDX-License-Identifier: Apache-2.0

"""The WeatherFSMConcordo -- the reactive cycle of the weather context.

A BusinessFSM Concordo is the agent's **zero-token governance**:
it reacts to domain events and guards the transitions. A
transition whose guard is not satisfied emits
``fsm.transition_rejected``; no model is called and no token is
spent (ADR-069, ADR-071).

The agent declaration references this instance directly -- the
runtime is derived from the declaration, never hand-wired.
"""

from kntgraph.concordos.fsm import BusinessFSMConcordo, FSMConfig, FSMTransition

from ..components.location_intent import LocationIntent


WeatherFSMConcordo = BusinessFSMConcordo(FSMConfig(
    component_type=LocationIntent,
    state_field="status",
    transitions={
        "draft": {
            "weather.requested": FSMTransition(to="fetching"),
        },
    },
    on_entry={},
    terminal=frozenset({"fetching"}),
))
