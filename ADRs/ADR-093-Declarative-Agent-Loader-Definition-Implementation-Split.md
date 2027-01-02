<!--
SPDX-FileCopyrightText: 2026 kinetgraph

SPDX-License-Identifier: Apache-2.0
-->

# ADR-093: Declarative Agent Loader — Separating Agent Definition from Capability Implementation

- **Status:** Accepted (Implemented 2026-12-24; amended 2026-12-31)
- **Date:** 2026-12-24
- **Author:** kinetgraph architecture team
- **Related to:**
  - [ADR-036](./ADR-036-Tool-Worker-Pattern.md) — Tool Worker Pattern
  - [ADR-069](./ADR-069-Agent-Concordo-Foundation.md) — Agent Concordo Foundation
  - [ADR-073](./ADR-073-Concordo-Bundle-Format.md) — Concordo Bundle Format
  - [ADR-088](./ADR-088-Declarative-Agent-Definition-over-Concordos.md) — Declarative Agent Definition over Concordos
  - [ADR-089](./ADR-089-Architecture-Fitness-Harness-for-Model-Driven-Evolution.md) — Architecture Fitness Harness
  - [ADR-090](./ADR-090-Agent-External-Interface-and-Fleet-Topology.md) — Agent External Interface and Fleet Topology
  - [ADR-091](./ADR-091-WorkflowSaga-Forward-Recovery-Parallelism-and-Param-Mapping.md) — WorkflowSaga Forward Recovery, Parallelism, and Parameter Mapping
  - [ADR-092](./ADR-092-Declarative-Definition-Versioning-and-In-Flight-Replay.md) — Declarative Definition Versioning
  - [ADR-097](./ADR-097-Definition-File-Format-Evolution.md) — the format only grows; there is no version field

---

> **Amendment (2026-12-31).** The loader's surface moved with the
> declarative model: `policy` is required and `persona` no longer exists,
> a top-level `version` is rejected (ADR-092 amendment), and a declared
> request port needs a guarded FSM transition, because a definition file
> cannot declare systems. See
> [`docs/tasks/declarative-agent-api-hardening.md`](../docs/tasks/declarative-agent-api-hardening.md).

## 1. Context and Problem Statement

`ADR-073` introduced a YAML/JSON bundle loader for `FSMConfig` and `SagaConfig`, and `ADR-088` established the Python `AgentDefinition` model while explicitly deferring serialisation (`ADR-088 §2.1`, `§3.2`).

Two gaps remain today:

1. **No declarative loader for `AgentDefinition`.** Teams cannot yet declare a complete agent (name, `policy`, external interface, FSM, sagas, domain types) in a YAML/JSON file and load it into an `AgentDefinition`.
2. **Unfinished guard wiring in `ADR-073`.** `_bundle_to_concordos` (`src/kntgraph/concordos/__init__.py`) still does not wire YAML guards into `FSMTransition.guard`, and the expression mini-language (`ADR-073 §4.4`) remains in `DEV` status because string expressions cannot safely reference typed `DomainComponent` classes (`docs/declarative_agent_modelling.md §6`).

At the same time, mixing **process/agent declaration** with **executable capability code** in the same Python modules makes operational review, multi-tenant configuration, and role separation harder: business/process owners want to read and review *what* the agent does, while engineers implement and test *how* each tool, domain component, and predicate works.

---

## 2. Decision

We introduce a **Declarative Agent Loader** (`load_agent_yaml`, `load_agent_json`, `load_agent_dict`) built on a strict **separation of responsibilities** between two artefacts:

1. **Agent Definition (Data — YAML/JSON):** declares *who* the agent is, *what* its boundaries and policies are, and *how* its workflows are orchestrated. Contains **zero executable code** and **zero `eval`**.
2. **Capability Implementation (Typed Python Code):** implements the atomic, testable building blocks (`@tool_worker`s, `DomainComponent`s, `Specification`s, and optional `RoleProjection` subclasses) and registers them by stable symbolic name in an explicit **registry**.

The Python `AgentDefinition` API remains the **canonical source of truth**; YAML/JSON is a validated, serialisable projection that compiles into the exact same frozen `AgentDefinition` dataclass.

### 2.1 The Two Sides of the Separation

| Concern | Lives In | Authored & Verified By |
| :--- | :--- | :--- |
| Agent identity, `policy.allowed_tools` | Agent YAML/JSON | Process / Domain review + Pydantic schema + `AgentContractVerifier` |
| External interface (`inbound_intents`, `inbound_events`, `outbound_events` — `ADR-090`) | Agent YAML/JSON | Fleet topology check (`verify_fleet`) |
| FSM states, transitions, guard references, Saga steps and their Specification predicates | Agent YAML/JSON | `FSMContractVerifier` + `SagaContractVerifier` |
| `@tool_worker` implementations & `ToolACL` | Python (`tools/`) | Unit/integration tests + `AdapterContractVerifier` |
| `DomainComponent` dataclasses | Python (`components/`) | `pyright` + ECS fold tests |
| `Specification` predicates (with typed params) | Python (`specs/`) | Pure unit tests + `SpecRegistry` |

### 2.2 Explicit Capability Registry (Replacing Ad-Hoc Mini-Language for Production)

Rather than parsing arbitrary expression strings (`MiniLangSpec`), the loader resolves every symbolic reference through an explicit, immutable registry passed by the host:

```python
registry = AgentCapabilityRegistry.default()  # built-in specs: profile_tier_is, continuity_tool_used, ...
registry.register_component("order", OrderDomainComponent)
registry.register_spec("amount_within_limit", AmountWithinLimit)
registry.register_spec("order_is_free", OrderIsFree)

definition = load_agent_yaml("agents/order_fulfilment.yaml", registry=registry)
AgentContractVerifier.verify_definition(definition, initial_state="draft")
```

- **Combinators in data:** the YAML schema supports declarative boolean composition (`all_of`, `any_of`, `not`) over registered `Specification` names, compiling directly to `AndSpec` / `OrSpec` / `NotSpec` (`ADR-069 §2`).
- **Strict Pydantic validation:** unknown keys, unregistered spec/component names, invalid spec constructor arguments, or tools missing from `allowed_tools` fail fast at load time with a dotted error path (matching `ConcordoBundleError` in `ADR-073`).
- **No arbitrary dynamic imports by default:** unlike dotted-path `importlib` lookups, an explicit registry prevents a configuration file from importing arbitrary Python symbols at runtime.
- **Request ports must be refusable:** a declared `inbound_intents` entry needs an FSM transition carrying a guard. A definition file cannot declare systems, so a guarded transition is its only refusal path, and a saga trigger cannot refuse (`ADR-090`). The loader rejects the file with the dotted path of the port.

### 2.3 Illustrative Agent Definition File

```yaml
name: order-fulfilment

policy:
  allowed_tools:
    - reserve_inventory
    - release_inventory
    - charge_payment
    - refund_payment
    - create_shipment
    - cancel_shipment

interface:
  inbound_intents: [order.submitted]
  inbound_events: [credit.approved]
  outbound_events: [order.approval_confirmed, order.fulfilled]
  terminal_events: [order.fulfilled]

domain_types: [order]

fsm:
  component: order
  state_field: status
  terminal: [cancelled]
  transitions:
    draft:
      order.submitted:
        to: validating
        guard:
          spec: amount_within_limit
          args: { min_amount: 1.0, max_amount: 100000.0 }
    validating:
      order.approved:
        to: approved
        guard:
          spec: amount_within_limit
          args: { min_amount: 1.0, max_amount: 100000.0 }

sagas:
  - name: OrderFulfilment
    version: "1.0"
    steps:
      - name: reserve
        tool: reserve_inventory
        compensate_tool: release_inventory
        skip_when: { spec: profile_tier_is, args: { tier: vip } }
      - name: charge
        tool: charge_payment
        compensate_tool: refund_payment
        skip_when: { spec: order_is_free }
```

### 2.4 Relationship to ADR-073

- Extends `ADR-073` from bare `FSMConfig`/`SagaConfig` bundles up to full `AgentDefinition` loading.
- Closes the `ADR-073` guard-wiring gap by resolving named `Specification`s through `AgentCapabilityRegistry` instead of depending on the `DEV`-status mini-language for production guards.
- Remains a vertical concern under `src/kntgraph/agents/` (respecting `tests/architecture/test_agent_awareness.py` and `ADR-088 §3.6`).

---

## 3. Consequences

### Positive

- **Clear separation of responsibilities.** Engineers build and unit-test reusable, strongly-typed capabilities (`@tool_worker`, `DomainComponent`, `Specification`); agent definitions compose them purely as data.
- **Security by construction.** No `eval`, no arbitrary `importlib` loading from YAML, and Gate 2 (`ToolPolicy.allowed_tools`) + Gate 1 (`ToolACL`) remain strictly enforced.
- **Uniform verification.** A loaded `AgentDefinition` passes through the exact same `AgentContractVerifier` (`verify_definition`, `verify_runtime_derivation`, `verify_role_roundtrip`, `verify_fleet`) as a Python-authored one.
- **Single source of truth.** Because `AgentDefinition` already accepts raw `FSMConfig` and `SagaConfig`, the loader builds pure data objects without instantiating live runtime systems until `.runtime()` / `.install()`.

### Negative & Mitigations

- **Two-artefact indirection.** Readers must check the Python registry to inspect a `Specification`'s implementation.
  *Mitigation:* Keep `Specification` names descriptive and self-documenting, and expose a CLI command (`knt agent validate`) that validates definitions against the project's registry in CI.
- **Boilerplate registering specs/components.**
  *Mitigation:* Ship built-in specs (`profile_tier_is`, `continuity_tool_used`, `domain_state_is`, `step_completed`, `step_failed`, `step_timed_out`, `step_result_equals`) pre-registered in `AgentCapabilityRegistry.default()`. Decorator helpers are not provided: registration is an explicit call.

---

## 4. Acceptance Criteria (When Implemented)

- [x] `AgentCapabilityRegistry` exists in `src/kntgraph/agents/` with built-in framework specs pre-registered and strict duplicate/unknown-name errors.
- [x] `load_agent_dict`, `load_agent_yaml`, and `load_agent_json` validate via Pydantic and return a frozen `AgentDefinition` (including wired `FSMTransition.guard` and `SagaStepConfig` specs via `all_of`/`any_of`/`not`).
- [x] Loaded definitions pass `AgentContractVerifier` end-to-end without special cases.
- [x] No arbitrary `importlib` execution from YAML strings; only explicitly registered capabilities can be bound.
- [x] `tests/architecture/test_agent_awareness.py` and `scripts/design_gate.py` pass with zero boundary violations.
