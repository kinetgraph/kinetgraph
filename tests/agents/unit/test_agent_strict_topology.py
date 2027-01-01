# SPDX-FileCopyrightText: 2026 kinetgraph
#
# SPDX-License-Identifier: Apache-2.0
"""Red tests: the strict topology mode (ADR-090).

``verify_fleet`` treats an empty ``AgentInterface`` as opt-in: an agent
that declares nothing passes, and a fleet of such agents is verified as
an empty choreography. Strict mode requires every agent to declare a
non-empty interface, so the topology the verifier checks is the topology
the fleet actually has.

The test named ``*_still_*`` is a guard: green today, and it must stay
green after the fix.
"""

from __future__ import annotations

import pytest

from kntgraph.agents import AgentDefinition, AgentInterface, ToolPolicy
from kntgraph.testing import AgentContractVerifier, AgentContractViolation


def _agent(name: str, *, interface: AgentInterface | None = None) -> AgentDefinition:
    """An agent declaring ``interface``, or nothing at all."""
    return AgentDefinition(
        name=name,
        policy=ToolPolicy(),
        interface=AgentInterface() if interface is None else interface,
    )


def test_strict_fleet_rejects_an_agent_without_an_interface() -> None:
    """Strict mode refuses an agent that declares no port at all."""
    silent = _agent("silent")

    with pytest.raises(AgentContractViolation, match="silent"):
        AgentContractVerifier.verify_fleet((silent,), strict=True)


def test_strict_fleet_accepts_a_fully_declared_fleet() -> None:
    """Every agent declaring its ports passes strict verification."""
    intake = _agent(
        "intake",
        interface=AgentInterface(
            inbound_intents=("webhook.payment_received",),
            outbound_events=("payment.recorded",),
            terminal_events=("payment.recorded",),
        ),
    )

    AgentContractVerifier.verify_fleet((intake,), strict=True)


def test_verify_fleet_still_allows_an_undeclared_interface() -> None:
    """Guard: the default mode keeps the empty interface opt-in."""
    AgentContractVerifier.verify_fleet((_agent("silent"),))
