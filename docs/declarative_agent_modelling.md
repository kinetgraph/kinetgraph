<!--
SPDX-FileCopyrightText: 2026 kinetgraph

SPDX-License-Identifier: Apache-2.0
-->

# Declarative Agent Modelling — a guide (ADR-088, DEBT §2.42)

This guide describes **how to model an agentic application in
Kinetgraph** with the style the framework settled on: the agent is
declared as data, the runtime is derived from that declaration, and
every business rule reads the same carrier in both execution cycles.

It is the companion to
[`examples/30_declarative_agent_modelling.py`](../examples/30_declarative_agent_modelling.py),
which runs the whole model end to end.

---

## 1. The four moves

### Move 1 — Declare the agent as data

One frozen dataclass carries everything the agent *is*: its capability
policy, its state machine, its workflows, and the domain types its
rules read.

```python
from kntgraph.agents import AgentDefinition, ToolPolicy


@dataclass(frozen=True, slots=True)
class ToolPolicy:
    allowed_tools: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class AgentDefinition:
    name: str
    policy: ToolPolicy
    fsm: BusinessFSMConcordo | FSMConfig | None = None
    sagas: tuple[WorkflowSagaConcordo | SagaConfig, ...] = ()
    domain_types: tuple[type[DomainComponent], ...] = ()
    extra_systems: tuple[WorldSystem, ...] = ()
    extra_projections: tuple[WorldProjection, ...] = ()
    role_projection_cls: type[RoleProjection] = RoleProjection
    interface: AgentInterface = AgentInterface()
```

The definition holds **no runtime handles** — no dispatcher, no
credential, no derived state. That is what keeps it serialisable in
principle and reviewable in practice.

### Move 2 — Derive the runtime

The runtime is derived from the declaration by a method on it:

```python
runtime = definition.runtime(agent_ids=("order-1",))
```

The scope is **mandatory**: `agent_id` or `agent_ids`. An unscoped role projection would write the
agent's capability policy onto every agent in the dispatcher, and the
last projection registered would silently win.

The runtime carries the live objects the dispatcher registers:

```python
@dataclass(frozen=True, slots=True)
class AgentRuntime:
    name: str
    systems: tuple[WorldSystem, ...]
    projections: tuple[WorldProjection, ...]
```

It **repeats no field** from the definition, so the two cannot
disagree. It is ephemeral: built at install time, discarded
afterwards. Its `name` is derived (`agent:<name>`), which is what
lets the runtime go through the catalog path:

```python
catalog = ConcordoCatalog(*(d.runtime(agent_ids=ids) for d, ids in fleet))
catalog.install_all(dispatcher)
```

The projection family is where the role becomes a component: the
runtime always carries a `RoleProjection`, which materialises
`RoleComponent` from the role event stream and **seeds** the declared
policy onto in-scope agents that carry no `RoleComponent` yet — so
gate 2 is closed from the first fold, not only after the first role
event.

### Move 3 — Install

```python
definition.install(dispatcher, principal=principal)
```

Installation registers the derived systems and projections, and
tells the dispatcher to watch the agent the principal identifies.
The principal is a runtime credential the host supplies; it is
never stored in the declaration.

### Move 4 — Write the rules as Specifications

A business rule is a pure predicate over the carrier. It reads the
agent's domain component **by its concrete class** and the memory
tiers the carrier hydrates.

```python
@dataclass(frozen=True, slots=True)
class AmountWithinLimit(Specification):
    min_amount: float
    max_amount: float

    def is_satisfied_by(self, ctx: StepContext) -> bool:
        order = ctx.get_component(OrderDomainComponent)
        if order is None:
            return False
        return self.min_amount <= order.amount <= self.max_amount
```

---

## 2. The two execution cycles

An agent runs two cycles, and they share the same rules.

### The reactive cycle — zero-token governance

The FSM (`BusinessFSMConcordo`) reacts to domain events. A
transition may carry a guard; when the guard is not satisfied, the
FSM emits `fsm.transition_rejected` with `reason="guard_failed"`
and **no LLM is invoked**.

```python
INTAKE_FSM = FSMConfig(
    component_type=OrderDomainComponent,
    state_field="status",
    transitions={
        "draft": {
            "order.submitted": FSMTransition(
                to="validated",
                guard=AmountWithinLimit(1.0, 100_000.0),
            ),
        },
    },
    on_entry={"validated": "order.validated"},
    terminal=frozenset({"validated"}),
)
```

The guard is the acceptance decision of a **request port**: the order that
does not satisfy it never becomes the fact `order.validated`, and the
refusal is the event `fsm.transition_rejected`.

### The deliberative cycle — tool orchestration

The Saga (`WorkflowSagaConcordo`) walks its steps. Each step may
declare `skip_when`, `proceed_when` and `compensate_when` — the
same `Specification` protocol the FSM guard uses.

```python
FULFILMENT_SAGA = SagaConfig(
    name="OrderFulfilment",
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
```

The `trigger_event` is the **fact port** this agent consumes: the event the
intake agent publishes starts the workflow.

### Why the same rule works in both

Before DEBT §2.42, the two cycles built the carrier differently:
the FSM populated the memory tiers while two Saga paths passed
`None` for everything. A Specification written for a guard
therefore behaved differently as a skip condition.

Now the carrier is built in **one place**:

```python
from kntgraph.concordos import build_step_context

ctx = build_step_context(view, world, now)
```

Every FSM and Saga evaluation routes through it, so the same view
yields the same observations in either cycle. A guard and a skip
condition are interchangeable.

---

## 3. Reading the carrier

### The domain component, by class

```python
order = ctx.get_component(OrderDomainComponent)
if order is not None and order.status == "paid":
    ...
```

The lookup is **by exact class**, not by `isinstance`. Every domain
component shares the `DomainComponent` superclass, so a supertype
match returns an arbitrary component when the agent carries
several. `ctx.get_component` returns that class or nothing.

When a Specification cannot name the class — the built-in
`DomainStateIs` is the canonical case — it names a field instead and
the carrier resolves it:

```python
from kntgraph.concordos import find_domain_component

component = find_domain_component(ctx, "status")
```

The resolution is deterministic: zero or several matches yield
`None`, so the Specification never reads an arbitrary component.

### The memory tiers

| Attribute | Tier | Carries |
| :--- | :--- | :--- |
| `ctx.session` | Session | the active dialogue |
| `ctx.continuity` | Continuity | the sliding window (recent tools, entities) |
| `ctx.profile` | Profile | identity, preferences, billing tier |

A tier the agent does not carry is `None`. The Specification reads
`ctx.profile.tier` and treats `None` as "not a VIP customer".

### The step surface

`ctx.step_results` and `ctx.step_states` carry the saga's
progress. They are empty in the FSM cycle.

### The clock

`ctx.now` is the dispatcher's tick timestamp. A Specification MUST
read it rather than `datetime.now()` — the latter breaks
deterministic replay.

### Cross-agent access

A Specification that needs another agent's view accepts a
`cross_agent_resolver` callable and calls it inside
`is_satisfied_by`. The resolver is a closure over the post-fold
world, built by the system. The carrier itself never holds the
world: that would make every guard an O(N) scan over the fleet.

---

## 4. Authorisation — one policy, two gates

The agent's capability policy lives in one place: `ToolPolicy.allowed_tools`.

```python
definition = AgentDefinition(
    name="order-fulfilment",
    policy=ToolPolicy(
        allowed_tools=("reserve_inventory", "charge_payment", "create_shipment"),
    ),
    ...
)
```

That list is projected into `RoleComponent.allowed_tools`, which is
what the framework reads before a tool request leaves the agent
(gate 2). The other gates are unchanged:

1. **Gate 1** — the `WorkerManager` ACL checks the principal.
2. **Gate 2** — `RoleComponent.allowed_tools` checks the agent's
   policy.
3. **Gate 3** — the tool's own implementation checks whatever else
   it needs.

### The projection

The runtime's `RoleProjection` **seeds** `RoleComponent` onto every
in-scope agent view and reads no event: the policy is static
configuration, so no runtime input can change it. That matters because
`has_tool_access` is permissive when no role is installed — the seed
is what closes gate 2 from the first fold. A vertical that needs a
different projection of the policy passes a `RoleProjection` subclass
through `role_projection_cls`.

---

## 5. External interface, versioning, YAML loading, and contract verification

- **External interface (`ADR-090`):** declare `AgentInterface(inbound_intents=..., inbound_events=..., outbound_events=..., terminal_events=...)` on `AgentDefinition`. `AgentContractVerifier.verify_definition` verifies local alignment with FSM transitions, FSM `on_entry`, and `SagaConfig.trigger_event`; `AgentContractVerifier.verify_fleet` verifies inter-agent choreography and exports Mermaid diagrams via `render_fleet_mermaid`.
- **Definition versioning (`ADR-092`):** set `version` on `FSMConfig` and `SagaConfig`. `SagaTriggerSystem` pins `definition_version` at start; retired versions can drain side-by-side (`drain_only=True` + `draining_versions`). The agent declaration itself carries no version — the drain machinery lives where the in-flight state lives.
- **YAML/JSON loading (`ADR-093`):** separate agent definitions (YAML/JSON) from typed capability implementations using `AgentCapabilityRegistry` + `load_agent_yaml` / `load_agent_json` / `load_agent_dict`.

## 6. The checklist

When modelling an agent in this style:

- [ ] The agent is **one** declaration: policy, FSM, sagas, domain
      types.
- [ ] The declaration holds **no** runtime handle and **no** derived
      state.
- [ ] The runtime is **derived**, never hand-wired.
- [ ] Every business rule is a `Specification` — a pure predicate, no
      I/O, no mutation.
- [ ] Rules read the domain component **by class**, not by
      supertype.
- [ ] Rules read the clock from `ctx.now`.
- [ ] A rule used in both cycles goes through
      `build_step_context` — no ad-hoc `StepContext` construction
      anywhere in the codebase.
- [ ] The tool allow-list appears **once**, in `ToolPolicy`.

---

## 7. What this style does not give you

- **Prompt assembly.** Formatting memory tiers into an LLM prompt is
  a separate concern with its own trust boundaries.
- **A typed domain scope in the mini-language.** The bundle
  mini-language cannot name a Python class, so it has no `agent.*`
  scope. Bundle expressions read the trigger event and the step
  results; domain facts reach Python Specifications through
  `ctx.get_component`.
- **Agent discovery.** Spawning, termination and multi-agent
  discovery stay outside the declaration.

---

## 8. Where to read next

| Topic | Document |
| :--- | :--- |
| The condition language | [`specification_pattern.md`](./specification_pattern.md) |
| The state machine | [`business_fsm.md`](./business_fsm.md) |
| The memory tiers | [`memory_model.md`](./memory_model.md) |
| The two cycles, in full | [ADR-069](../ADRs/ADR-069-Agent-Concordo-Foundation.md) |
| The declaration | [ADR-088](../ADRs/ADR-088-Declarative-Agent-Definition-over-Concordos.md) |
| External interface & fleet topology | [ADR-090](../ADRs/ADR-090-Agent-External-Interface-and-Fleet-Topology.md) |
| Definition versioning | [ADR-092](../ADRs/ADR-092-Declarative-Definition-Versioning-and-In-Flight-Replay.md) |
| Declarative YAML/JSON loader | [ADR-093](../ADRs/ADR-093-Declarative-Agent-Loader-Definition-Implementation-Split.md) |
