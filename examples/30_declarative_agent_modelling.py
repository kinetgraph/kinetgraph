# SPDX-FileCopyrightText: 2026 kinetgraph
#
# SPDX-License-Identifier: Apache-2.0
"""
Example 30: Declarative agent modelling — a fleet of two agents.

This example shows the modelling style the framework settled on while
closing DEBT.md §2.42, and the contract that binds agents to each
other (ADR-088, ADR-090):

  1. An agent is **declared as data** — one frozen dataclass that
     names the capability policy, the cycles and the ports.
  2. The runtime is **derived** from that declaration, never
     hand-wired at each call site.
  3. Every business rule is a **Specification** that reads the same
     carrier wherever it runs: a guard written for one agent's state
     machine is the same rule another agent's saga evaluates.
  4. The **ports** are the contract between agents: a request port
     that can be refused, a fact that crosses the boundary, and a
     consumer that reacts to it.

Two agents talk through one domain event:

```
order-intake (the producer)          order-fulfilment (the consumer)
  request port  order.submitted        fact port  order.validated
  guard         amount within limit    saga.OrderFulfilment
  refusal       fsm.transition_rejected  reserve -> reserve_inventory
  emits         order.validated          charge  -> charge_payment (free orders skip)
                                         ship    -> create_shipment (compensated)
```

The intake agent decides: an order outside the accepted range is
**refused**, and a refusal is an event, not a silence. The order it
accepts becomes the fact `order.validated`, which is the only thing
the fulfilment agent knows about it.

## What the example shows

  1. **One declaration per agent** — the tool allow-list, the cycles
     and the ports declared together.
  2. **The derived runtime** — the runtime carries the live systems
     and projections; the declaration keeps no copy of them.
  3. **A request port that can be refused** — the guard is the
     acceptance decision (ADR-090).
  4. **A fact that crosses the boundary** and a consumer that reacts.
  5. **Type-indexed domain access** — a Specification reads
     ``ctx.get_component(OrderDomainComponent)`` and gets exactly
     that class, in either agent.
  6. **The fleet holds** — every declaration verifies, every declared
     port produces a caused reaction, and the choreography passes
     strict topology verification.

## Run with

    KNT_REDIS_FAKE=1 uv run python examples/30_declarative_agent_modelling.py

The example is pure: it builds a ``World`` via the SUT builders in
``kntgraph.testing`` and calls the real systems against it. No Redis,
no dispatcher, no external model.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime

from kntgraph.agents import AgentDefinition, AgentInterface, ToolPolicy
from kntgraph.concordos import Specification, StepContext, build_step_context
from kntgraph.concordos.fsm import BusinessFSMConcordo, FSMConfig, FSMTransition
from kntgraph.concordos.saga import (
    SagaConfig,
    SagaProgressComponent,
    SagaStepConfig,
    WorkflowSagaConcordo,
)
from kntgraph.core.components.memory import (
    ContinuityComponent,
    ProfileComponent,
    SessionComponent,
)
from kntgraph.core.event.correlation import CorrelationContext
from kntgraph.core.world import DomainComponent
from kntgraph.core.world.view import AgentView
from kntgraph.testing import (
    AgentContractVerifier,
    AgentViewBuilder,
    WorldBuilder,
    run_system,
)

FIXED_NOW = datetime(2026, 11, 5, 12, 0, tzinfo=UTC)


# ---------------------------------------------------------------------------
# The business object both agents read
# ---------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class OrderDomainComponent(DomainComponent):
    """The order's business state.

    ``status`` drives the intake agent's state machine; ``amount``
    drives the business rules. Both live on one component so a
    Specification can read them together, and the carrier addresses
    the component by its concrete class.
    """

    status: str = "draft"
    amount: float = 0.0
    order_id: str = ""


# ---------------------------------------------------------------------------
# Business rules as Specifications
# ---------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class AmountWithinLimit(Specification):
    """True when the order amount is within the accepted range.

    The Specification reads its component by concrete class through
    ``ctx.get_component``. It carries no reference to the agent, the
    state machine or the saga, which is what lets two agents evaluate
    the same rule.
    """

    min_amount: float
    max_amount: float

    def is_satisfied_by(self, ctx: StepContext) -> bool:
        order = ctx.get_component(OrderDomainComponent)
        if order is None:
            return False
        return self.min_amount <= order.amount <= self.max_amount


@dataclass(frozen=True, slots=True)
class IsHighValueCustomer(Specification):
    """True when the agent's profile tier is ``vip``.

    The profile is a memory tier; the carrier hydrates it from the
    view, so this Specification works unchanged in either cycle.
    """

    def is_satisfied_by(self, ctx: StepContext) -> bool:
        return ctx.profile is not None and ctx.profile.tier == "vip"


@dataclass(frozen=True, slots=True)
class OrderIsFree(Specification):
    """True when the order costs nothing.

    The saga uses this to skip the payment step: a free order has
    nothing to charge.
    """

    def is_satisfied_by(self, ctx: StepContext) -> bool:
        order = ctx.get_component(OrderDomainComponent)
        return order is not None and order.amount == 0.0


# ---------------------------------------------------------------------------
# The two declarations
# ---------------------------------------------------------------------------


INTAKE_FSM = FSMConfig(
    component_type=OrderDomainComponent,
    state_field="status",
    transitions={
        "draft": {
            # The guard is the acceptance decision: an order outside the
            # range never becomes a fact, and the refusal is an event.
            "order.submitted": FSMTransition(
                to="validated",
                guard=AmountWithinLimit(1.0, 100_000.0),
            ),
        },
    },
    # Entering ``validated`` publishes the fact the other agent consumes.
    on_entry={"validated": "order.validated"},
    terminal=frozenset({"validated"}),
)

INTAKE_AGENT = AgentDefinition(
    name="order-intake",
    # No tool: this agent decides, it does not orchestrate.
    policy=ToolPolicy(),
    fsm=BusinessFSMConcordo(config=INTAKE_FSM),
    domain_types=(OrderDomainComponent,),
    interface=AgentInterface(
        # A request port: it arrives from a driving adapter outside the
        # fleet, so it needs no producer -- only a way to say no.
        inbound_intents=("order.submitted",),
        outbound_events=("order.validated",),
    ),
)

FULFILMENT_SAGA = SagaConfig(
    name="OrderFulfilment",
    # The fact the intake agent publishes starts this workflow.
    trigger_event="order.validated",
    steps=(
        SagaStepConfig(
            name="reserve",
            tool_name="reserve_inventory",
            skip_when=IsHighValueCustomer(),
            compensate_tool="release_inventory",
        ),
        SagaStepConfig(
            name="charge",
            tool_name="charge_payment",
            skip_when=OrderIsFree(),
            compensate_tool="refund_payment",
        ),
        SagaStepConfig(
            name="ship",
            tool_name="create_shipment",
            compensate_tool="cancel_shipment",
        ),
    ),
)

FULFILMENT_AGENT = AgentDefinition(
    name="order-fulfilment",
    policy=ToolPolicy(
        allowed_tools=(
            "reserve_inventory",
            "release_inventory",
            "charge_payment",
            "refund_payment",
            "create_shipment",
            "cancel_shipment",
        ),
    ),
    sagas=(WorkflowSagaConcordo(config=FULFILMENT_SAGA),),
    domain_types=(OrderDomainComponent,),
    interface=AgentInterface(
        # A fact port: another agent in the fleet produces it.
        inbound_events=("order.validated",),
    ),
)

#: The fleet, as the verifier takes it.
FLEET = (INTAKE_AGENT, FULFILMENT_AGENT)


# ---------------------------------------------------------------------------
# An agent's view
# ---------------------------------------------------------------------------


def _view(
    agent_id: str,
    *,
    status: str,
    amount: float,
    tier: str = "standard",
    trigger: str | None = None,
    saga_started: bool = False,
) -> AgentView:
    """The agent's view: its domain component and three memory tiers.

    With ``saga_started``, the view also carries the saga's progress
    component and a ``saga.<name>.started`` trigger -- what makes the
    saga walk its steps.
    """
    builder = (
        AgentViewBuilder(agent_id)
        .with_component(OrderDomainComponent(status=status, amount=amount))
        .with_component(
            SessionComponent(session_id="sess-1", user_id="u-1", tenant_id="t-1")
        )
        .with_component(ProfileComponent(tenant_id="t-1", user_id="u-1", tier=tier))
        .with_component(
            ContinuityComponent(tenant_id="t-1", user_id="u-1", last_tools={})
        )
    )
    if saga_started:
        builder = builder.with_component(
            SagaProgressComponent(
                saga_id="saga-1",
                saga_name=FULFILMENT_SAGA.name,
                current_step="",
                direction="forward",
                step_order=tuple(s.name for s in FULFILMENT_SAGA.steps),
                step_states={},
                step_results={},
                compensate_stack=(),
                started_at=FIXED_NOW,
            )
        ).with_trigger(f"saga.{FULFILMENT_SAGA.name}.started", data={})
        return builder.build()
    if trigger is not None:
        builder = builder.with_trigger(trigger)
    return builder.build()


def _banner(msg: str) -> None:
    print("\n" + "=" * 72)
    print(msg)
    print("=" * 72)


# ---------------------------------------------------------------------------
# The demonstration
# ---------------------------------------------------------------------------


def main() -> None:
    print("=" * 72)
    print("Declarative agent modelling — a fleet of two agents")
    print("=" * 72)

    # The derivation requires an explicit scope: an unscoped role
    # projection would write this agent's tool policy onto every agent
    # in the dispatcher. The example serves five instances, so it names
    # them.
    order_ids = ("order-1", "order-2", "order-3", "order-4", "order-5")
    intake_runtime = INTAKE_AGENT.runtime(agent_ids=order_ids)
    fulfilment_runtime = FULFILMENT_AGENT.runtime(agent_ids=order_ids)

    # ------------------------------------------------------------------
    # 1. Two declarations, two derived runtimes.
    # ------------------------------------------------------------------
    _banner("1. Each declaration derives its own runtime")
    for agent, runtime in (
        (INTAKE_AGENT, intake_runtime),
        (FULFILMENT_AGENT, fulfilment_runtime),
    ):
        print(f"  agent:       {agent.name}")
        print(f"  ports:       {agent.interface}")
        print(f"  tools:       {agent.policy.allowed_tools}")
        print(f"  systems:     {[type(s).__name__ for s in runtime.systems]}")
        print(f"  projections: {[type(p).__name__ for p in runtime.projections]}")
    # The intake agent governs with a state machine; the fulfilment
    # agent orchestrates with a saga, its watchdog and its trigger.
    assert [type(s).__name__ for s in intake_runtime.systems] == ["FSMSystem"]
    assert [type(s).__name__ for s in fulfilment_runtime.systems] == [
        "SagaSystem",
        "SagaTimeoutSystem",
        "SagaTriggerSystem",
    ]

    # ------------------------------------------------------------------
    # 2. The request port can be refused.
    # ------------------------------------------------------------------
    _banner("2. Request port — the guard refuses an out-of-range order")
    fsm_system = next(
        s for s in intake_runtime.systems if type(s).__name__ == "FSMSystem"
    )
    view = _view("order-2", status="draft", amount=500_000.0, trigger="order.submitted")
    world = WorldBuilder().with_agent(view).build()
    out = run_system(fsm_system, world, correlation=CorrelationContext.new())
    types = [e.event_type for e in out]
    print(f"  events: {types}")
    assert "fsm.transition_rejected" in types

    # ------------------------------------------------------------------
    # 3. The accepted order becomes the fact that crosses the boundary.
    # ------------------------------------------------------------------
    _banner("3. Request port — the accepted order publishes order.validated")
    view = _view("order-1", status="draft", amount=250.0, trigger="order.submitted")
    world = WorldBuilder().with_agent(view).build()
    out = run_system(fsm_system, world, correlation=CorrelationContext.new())
    types = [e.event_type for e in out]
    print(f"  events: {types}")
    assert "fsm.transitioned" in types
    assert "order.validated" in types

    # ------------------------------------------------------------------
    # 4. The consumer reacts to the fact.
    # ------------------------------------------------------------------
    _banner("4. Fact port — the saga starts on order.validated")
    trigger_system = next(
        s for s in fulfilment_runtime.systems if type(s).__name__ == "SagaTriggerSystem"
    )
    view = _view("order-3", status="validated", amount=250.0, trigger="order.validated")
    world = WorldBuilder().with_agent(view).build()
    out = run_system(trigger_system, world, correlation=CorrelationContext.new())
    types = [e.event_type for e in out]
    print(f"  events: {types}")
    assert "saga.OrderFulfilment.started" in types

    # ------------------------------------------------------------------
    # 5. The saga walks its steps; a free order skips the charge.
    # ------------------------------------------------------------------
    _banner("5. The saga skips the charge step for a free order")
    saga_system = next(
        s for s in fulfilment_runtime.systems if type(s).__name__ == "SagaSystem"
    )
    view = _view(
        "order-4",
        status="validated",
        amount=0.0,
        tier="standard",
        saga_started=True,
    )
    world = WorldBuilder().with_agent(view).build()
    out = run_system(saga_system, world, correlation=CorrelationContext.new())
    types = [e.event_type for e in out]
    print(f"  events: {types}")
    assert "saga.OrderFulfilment.step_started" in types
    assert not any("charge" in t for t in types)

    # ------------------------------------------------------------------
    # 6. One Specification, two agents.
    # ------------------------------------------------------------------
    _banner("6. The same rule, evaluated by both agents")
    guard = AmountWithinLimit(1.0, 100_000.0)
    for agent_id, status in (("order-1", "draft"), ("order-4", "validated")):
        view = _view(agent_id, status=status, amount=250.0)
        world = WorldBuilder().with_agent(view).build()
        ctx = build_step_context(view, world, FIXED_NOW)
        order = ctx.get_component(OrderDomainComponent)
        print(f"  {agent_id}: component read by class -> {order}")
        print(f"  {agent_id}: guard satisfied -> {guard.is_satisfied_by(ctx)}")
        assert ctx.get_component(OrderDomainComponent) is not None
        assert guard.is_satisfied_by(ctx) is True

    vip = _view("order-5", status="validated", amount=50.0, tier="vip")
    world = WorldBuilder().with_agent(vip).build()
    ctx = build_step_context(vip, world, FIXED_NOW)
    print(f"  profile tier: {ctx.profile.tier if ctx.profile else None}")
    print(f"  vip rule satisfied: {IsHighValueCustomer().is_satisfied_by(ctx)}")
    assert IsHighValueCustomer().is_satisfied_by(ctx) is True

    # ------------------------------------------------------------------
    # 7. The fleet holds.
    # ------------------------------------------------------------------
    _banner("7. The fleet verifies — definitions, reactions, strict topology")
    for agent in FLEET:
        AgentContractVerifier.verify_definition(agent)
        AgentContractVerifier.verify_consumption(agent)
        print(f"  {agent.name}: definition and consumption verified")
    AgentContractVerifier.verify_fleet(FLEET, strict=True)
    print("  fleet: strict topology verified")
    print()
    print(AgentContractVerifier.render_fleet_mermaid(FLEET))

    print("\n" + "=" * 72)
    print("All assertions passed.")
    print("=" * 72)


if __name__ == "__main__":
    main()
