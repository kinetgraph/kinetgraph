# SPDX-FileCopyrightText: 2026 kinetgraph
# SPDX-License-Identifier: Apache-2.0
"""Red tests for item 5: the fleet verifier must know what is external.

``verify_fleet`` requires an in-fleet producer for every
``interface.inbound_events`` entry, which contradicts ADR-090's own
definition -- "domain event types produced by other agents /
bounded contexts". An event that legitimately crosses the fleet
boundary therefore fails validation, and the only workaround today
is inventing a phantom producer agent.

The declaration model does not change: ``inbound_events`` is the
right port. What changes is that the host can declare the events
its adapters produce and consume outside the fleet.

The test named ``*_still_*`` is a guard: green today, and it must
stay green after the fix.
"""

from __future__ import annotations

import pytest

from kntgraph.agents import AgentDefinition, AgentInterface, RoleSpec
from kntgraph.testing import AgentContractVerifier, AgentContractViolation


def _agent(
    name: str,
    *,
    inbound_intents: tuple[str, ...] = (),
    inbound_events: tuple[str, ...] = (),
    outbound_events: tuple[str, ...] = (),
    terminal_events: tuple[str, ...] = (),
) -> AgentDefinition:
    return AgentDefinition(
        name=name,
        persona=RoleSpec(persona=name),
        interface=AgentInterface(
            inbound_intents=inbound_intents,
            inbound_events=inbound_events,
            outbound_events=outbound_events,
            terminal_events=terminal_events,
        ),
    )


def test_verify_fleet_accepts_an_external_producer() -> None:
    """An event produced by an adapter outside the fleet is not a defect."""
    billing = _agent(
        "billing",
        inbound_events=("credit.approved",),
        outbound_events=("invoice.issued",),
        terminal_events=("invoice.issued",),
    )

    AgentContractVerifier.verify_fleet((billing,), external_events=("credit.approved",))


def test_verify_fleet_accepts_an_external_consumer() -> None:
    """A non-terminal event consumed only outside the fleet is not a defect."""
    antifraud = _agent(
        "antifraud",
        inbound_intents=("order.submitted",),
        outbound_events=("credit.approved",),
    )

    AgentContractVerifier.verify_fleet(
        (antifraud,), external_events=("credit.approved",)
    )


def test_verify_fleet_still_rejects_an_undeclared_event() -> None:
    """Guard: a producer-less event nobody declared is still a typo."""
    billing = _agent("billing", inbound_events=("credit.approved",))

    with pytest.raises(AgentContractViolation, match="credit.approved"):
        AgentContractVerifier.verify_fleet((billing,))
