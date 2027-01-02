# SPDX-FileCopyrightText: 2026 kinetgraph
#
# SPDX-License-Identifier: Apache-2.0
"""Tests for the verifier's failure paths and its Concordo-declared input.

The verifier is what a developer is told to trust, and its failure branches
were the least exercised code in the testing tier: the error a developer
reads when a declaration is wrong had no test pinning the condition that
raises it, nor the message it carries.

The round-trip's "Gate 2 denied a declared tool" check used to sit here as
an unreachable branch: ``has_tool_access`` is membership in
``RoleComponent.allowed_tools``, and the check above it already requires
that list to equal the declared policy. It is gone.
"""

from __future__ import annotations

from dataclasses import dataclass, field

import pytest

from kntgraph.agents import (
    AgentDefinition,
    AgentInterface,
    AgentRuntime,
    RoleProjection,
    ToolPolicy,
)
from kntgraph.concordos.fsm import BusinessFSMConcordo, FSMConfig, FSMTransition
from kntgraph.concordos.saga import SagaConfig, SagaStepConfig, WorkflowSagaConcordo
from kntgraph.core.world import DomainComponent
from kntgraph.testing import AgentContractVerifier, AgentContractViolation
from kntgraph.testing.agent_harness import _DISALLOWED_TOOL_PROBE


@dataclass(frozen=True, slots=True)
class OrderComponent(DomainComponent):
    """The component the fixtures govern."""

    status: str = "draft"


class NotADataclass(DomainComponent):
    """A component that is not a dataclass."""


@dataclass(frozen=True, slots=True)
class WithoutStateField(DomainComponent):
    """A component that declares no ``status`` field."""

    amount: float = 0.0


@dataclass(frozen=True, slots=True)
class WithFactoryState(DomainComponent):
    """A component whose state field comes from a factory."""

    status: str = field(default_factory=lambda: "draft")


@dataclass(frozen=True, slots=True)
class NonStringState(DomainComponent):
    """A component whose state field is not a state name."""

    status: int = 0


@dataclass(frozen=True, slots=True)
class Unbuildable(DomainComponent):
    """A component the consumption audit cannot build: no defaults."""

    status: str
    order_id: str


def _fsm(component: type[DomainComponent] = OrderComponent) -> FSMConfig:
    """A one-transition FSM over ``component``.

    Args:
        component: The component whose ``status`` field holds the state.

    Returns:
        The configuration.
    """
    return FSMConfig(
        component_type=component,
        state_field="status",
        transitions={"draft": {"order.submitted": FSMTransition(to="approved")}},
        terminal=frozenset({"approved"}),
    )


def _definition(**kwargs: object) -> AgentDefinition:
    """A minimal declaration over ``OrderComponent``.

    Args:
        kwargs: The declaration's fields; ``policy`` defaults to an empty
            allow-list.

    Returns:
        The declaration.
    """
    kwargs.setdefault("policy", ToolPolicy())
    return AgentDefinition(name="checkout", **kwargs)  # type: ignore[arg-type]


# ---------------------------------------------------------------------------
# The inferred initial state
# ---------------------------------------------------------------------------


def test_a_component_that_is_not_a_dataclass_is_a_violation() -> None:
    """The initial state cannot be inferred from a plain class."""
    with pytest.raises(AgentContractViolation, match="not a dataclass"):
        AgentContractVerifier.verify_definition(_definition(fsm=_fsm(NotADataclass)))


def test_a_component_without_the_state_field_is_a_violation() -> None:
    """The FSM reads a field the component does not declare."""
    with pytest.raises(AgentContractViolation, match="does not declare"):
        AgentContractVerifier.verify_definition(
            _definition(fsm=_fsm(WithoutStateField))
        )


def test_a_state_field_with_a_factory_is_the_initial_state() -> None:
    """A ``default_factory`` is where the runtime reads the state from."""
    AgentContractVerifier.verify_definition(_definition(fsm=_fsm(WithFactoryState)))


def test_a_state_default_that_is_not_a_name_is_a_violation() -> None:
    """A state is a name; an ``int`` default is not one."""
    with pytest.raises(AgentContractViolation, match="not a state name"):
        AgentContractVerifier.verify_definition(_definition(fsm=_fsm(NonStringState)))


# ---------------------------------------------------------------------------
# The derived runtime's surface
# ---------------------------------------------------------------------------


def test_a_concordo_declared_definition_verifies() -> None:
    """A declaration may hold Concordos instead of raw configs."""
    definition = _definition(
        policy=ToolPolicy(allowed_tools=("reserve",)),
        fsm=BusinessFSMConcordo(config=_fsm()),
        sagas=(
            WorkflowSagaConcordo(
                config=SagaConfig(
                    name="OrderFulfilment",
                    steps=(SagaStepConfig(name="reserve", tool_name="reserve"),),
                )
            ),
        ),
    )

    AgentContractVerifier.verify_runtime_derivation(definition)


def _doctored_runtime(monkeypatch: pytest.MonkeyPatch, **changes: object) -> None:
    """Make ``AgentDefinition.runtime`` return a runtime with ``changes`` applied."""
    original = AgentDefinition.runtime

    def fake(self: AgentDefinition, **kwargs: object) -> AgentRuntime:
        runtime = original(self, **kwargs)  # type: ignore[arg-type]
        fields: dict[str, object] = {
            "name": runtime.name,
            "systems": runtime.systems,
            "projections": runtime.projections,
        }
        fields.update(changes)
        return AgentRuntime(**fields)  # type: ignore[arg-type]

    monkeypatch.setattr(AgentDefinition, "runtime", fake)


def test_a_wrong_runtime_name_is_a_violation(monkeypatch: pytest.MonkeyPatch) -> None:
    """The derived identifier is part of the contract."""
    _doctored_runtime(monkeypatch, name="agent:other")

    with pytest.raises(AgentContractViolation, match="agent:checkout"):
        AgentContractVerifier.verify_runtime_derivation(_definition(fsm=_fsm()))


def test_a_wrong_system_count_is_a_violation(monkeypatch: pytest.MonkeyPatch) -> None:
    """A runtime that dropped a system is caught."""
    _doctored_runtime(monkeypatch, systems=())

    with pytest.raises(AgentContractViolation, match="derived 0 systems"):
        AgentContractVerifier.verify_runtime_derivation(_definition(fsm=_fsm()))


def test_a_wrong_projection_count_is_a_violation(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A runtime that dropped a projection is caught."""
    _doctored_runtime(monkeypatch, projections=())

    with pytest.raises(AgentContractViolation, match="derived 0 projections"):
        AgentContractVerifier.verify_runtime_derivation(_definition(fsm=_fsm()))


def test_two_role_projections_are_a_violation(monkeypatch: pytest.MonkeyPatch) -> None:
    """Exactly one projection of the declared class must be derived."""
    original = AgentDefinition.runtime

    def fake(self: AgentDefinition, **kwargs: object) -> AgentRuntime:
        runtime = original(self, **kwargs)  # type: ignore[arg-type]
        role = runtime.projections[-1]
        return AgentRuntime(
            name=runtime.name,
            systems=runtime.systems,
            projections=(role, role),
        )

    monkeypatch.setattr(AgentDefinition, "runtime", fake)

    with pytest.raises(AgentContractViolation, match="expected exactly 1"):
        AgentContractVerifier.verify_runtime_derivation(_definition(fsm=_fsm()))


def test_a_round_trip_without_the_role_projection_is_a_violation(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The round-trip has no projection to read the seeded policy from."""
    _doctored_runtime(monkeypatch, projections=())

    with pytest.raises(AgentContractViolation, match="has no"):
        AgentContractVerifier.verify_role_roundtrip(_definition(fsm=_fsm()))


def test_a_role_projection_that_seeds_another_policy_is_a_violation() -> None:
    """A projection that seeds a different allow-list breaks the round-trip."""

    class WrongPolicyProjection(RoleProjection):
        """A test double: it seeds an allow-list the declaration does not have."""

        def __call__(self, world, events):  # type: ignore[no-untyped-def]
            self._spec = ToolPolicy(allowed_tools=("something_else",))
            return super().__call__(world, events)

    definition = _definition(
        policy=ToolPolicy(allowed_tools=("reserve",)),
        fsm=_fsm(),
        role_projection_cls=WrongPolicyProjection,
    )

    with pytest.raises(AgentContractViolation, match="does not match"):
        AgentContractVerifier.verify_role_roundtrip(definition)


def test_a_policy_that_allows_the_probe_tool_is_a_violation() -> None:
    """The probe exists to prove gate 2 denies what the policy does not list."""
    definition = _definition(
        policy=ToolPolicy(allowed_tools=(_DISALLOWED_TOOL_PROBE,)),
        fsm=_fsm(),
    )

    with pytest.raises(AgentContractViolation, match="undeclared probe tool"):
        AgentContractVerifier.verify_role_roundtrip(definition)


# ---------------------------------------------------------------------------
# The consumption audit
# ---------------------------------------------------------------------------


def test_an_agent_without_ports_has_nothing_to_audit() -> None:
    """No declared port means no reaction to demand."""
    AgentContractVerifier.verify_consumption(_definition(fsm=_fsm()))


def test_the_audit_reads_a_concordo_declared_fsm() -> None:
    """The audit resolves the FSM config whichever form it was declared in."""
    definition = _definition(
        fsm=BusinessFSMConcordo(config=_fsm()),
        interface=AgentInterface(inbound_intents=("order.submitted",)),
    )

    AgentContractVerifier.verify_consumption(definition)


class _SilentFsmConcordo:
    """A Concordo-shaped FSM that contributes no system.

    Today's ``FSMSystem`` refuses every trigger it has no transition for,
    so an agent with a real FSM always reacts -- by refusing. This shape
    is the one that reaches the audit's other outcome: a declared FSM
    whose states react to nothing.
    """

    def __init__(self, config: FSMConfig) -> None:
        self.name = "fsm:silent"
        self.config = config
        self.systems: tuple[object, ...] = ()
        self.projections: tuple[object, ...] = ()


def test_a_declared_fsm_that_reacts_in_no_state_is_a_violation() -> None:
    """Every declared state is probed; none reacting is a violation."""
    definition = _definition(
        fsm=_SilentFsmConcordo(_fsm()),  # type: ignore[arg-type]
        interface=AgentInterface(inbound_intents=("order.submitted",)),
    )

    with pytest.raises(AgentContractViolation, match="no derived system reacts"):
        AgentContractVerifier.verify_consumption(definition)


def test_an_fsm_without_declared_states_is_probed_state_less() -> None:
    """A degenerate FSM declares no state, so the audit probes once."""
    definition = _definition(
        fsm=FSMConfig(
            component_type=OrderComponent,
            state_field="status",
            transitions={},
        ),
        interface=AgentInterface(inbound_intents=("order.submitted",)),
    )

    with pytest.raises(AgentContractViolation, match="no derived system reacts"):
        AgentContractVerifier.verify_consumption(definition)


def test_a_component_the_audit_cannot_build_is_a_violation() -> None:
    """A component whose fields have no defaults cannot be audited."""
    definition = _definition(
        fsm=_fsm(Unbuildable),
        interface=AgentInterface(inbound_intents=("order.submitted",)),
    )

    with pytest.raises(AgentContractViolation, match="cannot build"):
        AgentContractVerifier.verify_consumption(definition)


# ---------------------------------------------------------------------------
# A system that declares what it consumes
# ---------------------------------------------------------------------------


def test_a_system_may_declare_a_single_event_type() -> None:
    """``consumed_events`` accepts one event type as well as a collection."""

    class SingleEventSystem:
        """A system that declares one consumed event type."""

        consumed_events = "order.submitted"

        def __call__(self, world):  # type: ignore[no-untyped-def]
            return []

    definition = _definition(
        fsm=_fsm(),
        extra_systems=(SingleEventSystem(),),
        interface=AgentInterface(inbound_intents=("order.submitted",)),
    )

    AgentContractVerifier.verify_definition(definition)


def test_a_diamond_choreography_is_not_a_cycle() -> None:
    """Two paths converging on one agent is not a loop."""
    a = AgentDefinition(
        name="a",
        policy=ToolPolicy(),
        interface=AgentInterface(
            inbound_intents=("start",), outbound_events=("b.ping", "c.ping")
        ),
    )
    b = AgentDefinition(
        name="b",
        policy=ToolPolicy(),
        interface=AgentInterface(
            inbound_events=("b.ping",), outbound_events=("d.ping",)
        ),
    )
    c = AgentDefinition(
        name="c",
        policy=ToolPolicy(),
        interface=AgentInterface(
            inbound_events=("c.ping",), outbound_events=("d.ping",)
        ),
    )
    d = AgentDefinition(
        name="d",
        policy=ToolPolicy(),
        interface=AgentInterface(
            inbound_events=("d.ping",),
            outbound_events=("done",),
            terminal_events=("done",),
        ),
    )

    AgentContractVerifier.verify_fleet((a, b, c, d))


def test_a_system_that_emits_an_unrelated_event_does_not_react() -> None:
    """An emitted event the trigger did not cause is not a reaction."""
    from kntgraph.core.event import Event
    from kntgraph.core.event.correlation import CorrelationContext

    class NoisySystem:
        """A system that emits something the port did not cause."""

        consumed_events = ("order.submitted",)

        def __call__(self, world):  # type: ignore[no-untyped-def]
            return [
                Event.create(
                    event_type="noise",
                    agent_id="checkout",
                    event_class="domain",
                    correlation=CorrelationContext.new(),
                    data={},
                )
            ]

    definition = _definition(
        extra_systems=(NoisySystem(),),
        interface=AgentInterface(inbound_intents=("order.submitted",)),
    )

    with pytest.raises(AgentContractViolation, match="no derived system reacts"):
        AgentContractVerifier.verify_consumption(definition)


def test_a_system_may_declare_only_a_request_event_type() -> None:
    """``consumed_events`` absent falls back to the role-system convention."""
    from kntgraph.core.event import Event

    class RoleStyleSystem:
        """A system that declares its port the way the role systems do."""

        REQUEST_EVENT_TYPE = "order.submitted"
        consumed_events = None

        def __call__(self, world) -> list[Event]:  # type: ignore[no-untyped-def]
            return []

    definition = _definition(
        fsm=_fsm(),
        extra_systems=(RoleStyleSystem(),),
        interface=AgentInterface(inbound_intents=("order.submitted",)),
    )

    AgentContractVerifier.verify_definition(definition)
