<!--
SPDX-FileCopyrightText: 2026 kinetgraph

SPDX-License-Identifier: Apache-2.0
-->

# ADR-090: Agent External Interface and Fleet Topology Verification

- **Status:** Accepted (Implemented 2026-12-24; amended 2026-12-31)
- **Date:** 2026-12-24
- **Author:** kinetgraph architecture team
- **Related to:**
  - [ADR-012](./ADR-012-IntentRouter-HTTP-Gateway.md) — IntentRouter HTTP Gateway
  - [ADR-037](./ADR-037-Mandatory-Correlation-Propagation.md) — Mandatory Correlation Propagation
  - [ADR-040](./ADR-040-Messaging-Adapter-Intent-Ingestion.md) — Messaging Adapter Intent Ingestion
  - [ADR-065](./ADR-065-http-intake-event-driven-review.md) — HTTP Intake Event-Driven Review
  - [ADR-088](./ADR-088-Declarative-Agent-Definition-over-Concordos.md) — Declarative Agent Definition over Concordos
  - [ADR-089](./ADR-089-Architecture-Fitness-Harness-for-Model-Driven-Evolution.md) — Architecture Fitness Harness
  - [ADR-093](./ADR-093-Declarative-Agent-Loader-Definition-Implementation-Split.md) — Declarative Agent Loader

---

> **Amendment (2026-12-31).** `verify_fleet` gained `external_events`: the
> event types the host's adapters produce or consume outside the fleet.
> Without them the verifier could not tell a typo from a legitimately
> external event, and ADR-090 §3's own mitigation -- "explicitly bound to
> an outbound adapter in the host manifest" -- had no code behind it. A
> request port never needs a producer. `knt agent validate` exposes the
> declaration as the repeatable `--external-event`. See
> [`docs/tasks/declarative-agent-api-hardening.md`](../docs/tasks/declarative-agent-api-hardening.md).

> **Amendment (2026-12-31, strict topology).** `verify_fleet` gained
> `strict=True`: every agent must declare a non-empty interface. The empty
> `AgentInterface()` stays the default, because §3's own mitigation keeps it
> for backwards compatibility -- which is why the requirement is a mode and
> not a flip of the default. `knt agent validate` exposes it as `--strict`.
> See
> [`docs/tasks/declarative-agent-loose-ends.md`](../docs/tasks/declarative-agent-loose-ends.md).

## 1. Context and Problem Statement

`ADR-088` introduced `AgentDefinition` as the single declarative model of an agent (capability policy, FSM, sagas, domain types). However, an agent does not live in isolation: complex business and integration processes span multiple **bounded contexts** and interact with external systems (HTTP gateways, messaging channels, webhooks, ERPs).

Today, two boundaries remain implicit in code:

1. **External boundary (world <-> agent).** External signals (HTTP requests, webhooks, WhatsApp/messaging payloads) are translated by inbound adapters (`IntentRouter`, `MessagingAdapter`) into internal intents/events in the `EventLog`. Outbound interactions leave either through `@tool_worker` calls (already declared in `ToolPolicy.allowed_tools`) or through domain events consumed by outbound adapters. Because the agent declaration does not declare its inbound intents or outbound events, host boot and CI cannot verify whether every expected integration port is wired.
2. **Inter-context boundary (agent <-> agent).** When Context A emits `credit.approved` and Context B reacts to it, the dependency exists only in string literals scattered across FSM transitions, saga triggers, and custom systems. A typo or an unhandled failure event (`invoice.failed`) is only discovered at runtime — creating *"event soup"* as the fleet grows.

Structurally merging multiple agents' workflows into a single monolithic tree would violate bounded-context autonomy. Instead, integration across bounded contexts should remain **event-driven**, while the **event and port topology** becomes declarative and statically verifiable.

---

## 2. Decision

We introduce a declarative **external interface** (`AgentInterface`) on `AgentDefinition` following the **Ports & Adapters (Hexagonal)** boundary, paired with static fleet topology verification in `kntgraph.testing`.

### 2.1 The Declarative Interface (Ports, Not Adapters)

`AgentInterface` declares **what** crosses the agent's boundary, never **how** a transport adapter implements it (no HTTP routes, URLs, broker topics, or credentials belong in the model):

```python
@dataclass(frozen=True, slots=True)
class AgentInterface:
    """Declarative boundary between an agent and its environment.

    Inbound and outbound transports (HTTP, webhooks, messaging,
    outbound subscribers) bind to these ports at deployment time
    in their respective adapters.
    """

    inbound_intents: tuple[str, ...] = ()
    inbound_events: tuple[str, ...] = ()
    outbound_events: tuple[str, ...] = ()
    terminal_events: tuple[str, ...] = ()
```

- **`inbound_intents`**: internal intent/event types ingested from external driving adapters (HTTP `IntentRouter`, messaging adapters, schedulers). Because these originate outside the agent fleet, the topology verifier does **not** require another agent to produce them; instead, the host/adapter layer can verify that an inbound adapter is bound to each declared intent.
- **`inbound_events`**: domain event types produced by **other agents / bounded contexts** that this agent reacts to.
- **`outbound_events`**: domain event types emitted by this agent (for downstream agents or outbound adapters subscribed to the `EventLog`).
- **`terminal_events`**: subset of `outbound_events` that intentionally terminate a process (or are observed only externally), so the verifier does not flag them as unconsumed.
- **Outbound synchronous/request-response tools** remain exclusively in `ToolPolicy.allowed_tools` (`ADR-088 §3.5`), preserving a single source of truth for Gate 2.

`AgentDefinition` gains an optional `interface: AgentInterface = AgentInterface()` field.

### 2.2 Static Fleet Topology Verification (CI Fitness Gate)

`AgentContractVerifier.verify_fleet(definitions)` is extended to construct the virtual **event choreography graph** across all declared agents without merging their runtime systems:

1. **Missing producer check:** every event in an agent's `interface.inbound_events` must appear in at least one agent's `interface.outbound_events`.
2. **Unhandled event check:** every event in `interface.outbound_events` not listed in `interface.terminal_events` should be consumed by at least one agent's `interface.inbound_events` (or explicitly bound to an outbound adapter in the host manifest).
3. **Non-terminal cycle detection:** detect cycles in the inter-agent event graph (`A -> B -> A`) that have no terminal exit.
4. **Local consistency:** every event declared in the agent's own FSM `on_entry` or transitions is cross-checked against `interface` when `interface` is populated.
5. **Living documentation:** the verified graph can be exported as a Mermaid flowchart directly from the fleet's `AgentDefinition`s.

### 2.3 Dispatcher Invariant Unchanged

Per `ADR-088 §3.6`, `ReactiveDispatcher` remains completely ignorant of `AgentInterface` and agent topology. Adapter binding happens in the composition root / host layer, and topology verification runs in `kntgraph.testing` during CI.

---

## 3. Consequences

### Positive

- **Zero structural coupling between bounded contexts.** Each context owns its own `DomainComponent`s, FSM, and Sagas, integrating strictly through domain events and `correlation_id` (`ADR-037`).
- **Clean Hexagonal boundary.** Protocols (HTTP, webhooks, messaging, gRPC) stay inside adapters; `AgentDefinition` stays pure, serialisable data.
- **Early defect detection in CI.** Typos in cross-context event names and unhandled failure events fail unit tests instead of hanging silently in production.

### Negative & Mitigations

- **Extra declaration surface.** Teams must list `inbound_intents`, `inbound_events`, and `outbound_events` when opting into topology verification.
  *Mitigation:* `interface` defaults to an empty `AgentInterface()` for full backwards compatibility; partial adoption is allowed and the CLI scanner can infer defaults from FSM/Saga configs.
- **Silent non-response in choreography.** Event-driven integration cannot detect a crashed downstream context purely from static topology.
  *Mitigation:* Runtime SLA monitoring remains the job of `ToolCallTTLSweeperSystem`, DLQ, and cyclic watchdog systems on the `Runner`.

---

## 4. Acceptance Criteria (When Implemented)

- [x] `AgentInterface` frozen dataclass exists in `src/kntgraph/agents/` with `__post_init__` validation (no blank/duplicate entries; `terminal_events` must be a subset of `outbound_events`).
- [x] `AgentDefinition.interface` defaults to `AgentInterface()`.
- [x] `AgentContractVerifier.verify_fleet` checks missing producers, unconsumed non-terminal events, and non-terminal cycles, with happy-path and failure-mode tests.
- [x] `tests/architecture/test_agent_awareness.py` continues to pass (zero framework awareness of `AgentInterface`).
