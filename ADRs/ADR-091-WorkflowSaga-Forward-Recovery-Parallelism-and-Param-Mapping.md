<!--
SPDX-FileCopyrightText: 2026 kinetgraph

SPDX-License-Identifier: Apache-2.0
-->

# ADR-091: WorkflowSaga Forward Recovery, Parallel Execution, and Parameter Mapping

- **Status:** Proposed
- **Date:** 2026-12-24
- **Author:** kinetgraph architecture team
- **Related to:**
  - [ADR-036](./ADR-036-Tool-Worker-Pattern.md) — Tool Worker Pattern
  - [ADR-069](./ADR-069-Agent-Concordo-Foundation.md) — Agent Concordo Foundation
  - [ADR-072](./ADR-072-WorkflowSaga-Concordo.md) — WorkflowSaga Concordo
  - [ADR-085](./ADR-085-Tool-Request-Identity-and-Reaper-Deadline.md) — Tool Request Identity and Reaper Deadline
  - [ADR-086](./ADR-086-Domain-Declared-Tool-Retry.md) — Domain-Declared Tool Retry
  - [ADR-088](./ADR-088-Declarative-Agent-Definition-over-Concordos.md) — Declarative Agent Definition over Concordos
  - [ADR-092](./ADR-092-Declarative-Definition-Versioning-and-In-Flight-Replay.md) — Declarative Definition Versioning

---

## 1. Context and Problem Statement

`WorkflowSagaConcordo` (`ADR-072`) orchestrates multi-step tool workflows over the non-blocking `WorkerManager`. In real-world business and integration processes — where steps invoke external APIs, fiscal gateways, ERPs, or LLMs — three recurring patterns are currently awkward or impossible to express declaratively:

1. **External steps rarely support true rollback; they need forward recovery (fallback).** Most external integrations in Kinetgraph cannot be cleanly rolled back via LIFO compensation. Instead, when a primary tool fails or times out (e.g. primary SEFAZ NF-e endpoint or primary LLM provider), the workflow should advance via an alternative **fallback tool** (e.g. NFC-e contingency or secondary model) rather than aborting.
2. **Independent steps run sequentially instead of in parallel.** Pre-flight validations or fan-out enrichments (e.g. validating CNPJ while querying inventory and pricing) must currently be chained one after another, even though `WorkerManager` already executes concurrent `tool.<name>.requested` events asynchronously off the dispatcher loop.
3. **Parameter names rarely match across external tools.** `SagaStepConfig.enrich_from` only copies keys verbatim (`tuple[str, ...]`). Integrating external services routinely requires renaming fields (`customer_tax_id -> cnpj`), disambiguating fields from parallel steps (`check_tax.total -> amount`), or passing static step-level parameters.

Addressing these three capabilities directly in `WorkflowSagaConcordo` covers the majority of complex integration workflows without introducing a third orchestration engine (such as a separate Behavior Tree runtime).

---

## 2. Proposed Direction (High-Level)

### 2.1 Explicit Parameter Mapping (`param_map` and `static_params`)

Extend `SagaStepConfig` alongside `enrich_from` so steps can map upstream fields into the target tool's expected parameter names and supply static JSON-serialisable constants:

- `param_map: Mapping[str, str]` — maps `target_param_name -> source_ref` (supporting flat keys and dotted `step_name.field` lookups).
- `static_params: Mapping[str, JsonValue]` — constant tool arguments declared per step.
- Strict `JsonValue` typing (`kntgraph-type-discipline`), preserving deterministic replay.

### 2.2 Forward-Recovery Fallbacks

Allow a step to declare fallback tool(s) executed when the primary tool fails or times out, without requiring rollback/compensation semantics:

- Gate 2 (`RoleComponent.allowed_tools`) and `AgentDefinition.referenced_tools()` automatically include all declared fallback tools.
- When a fallback succeeds, the step completes normally and downstream steps continue via standard `step_results`.

### 2.3 Parallel Step Execution (Fan-Out / Join)

Allow a saga stage to dispatch multiple independent `tool.<name>.requested` events in the same tick and join their completions before advancing:

- Built strictly on existing non-blocking `WorkerManager` dispatch and `EventLog` projections — zero blocking inside `SagaSystem`.
- Focused on **forward recovery** and explicit join/failure handling rather than partial LIFO rollback of concurrent external effects.

### 2.4 Delivery Phasing

To keep cyclomatic complexity (`radon cc/mi`) and replay risk bounded, implementation should split into two phases:

- **Phase 1:** `param_map` / `static_params` + forward-recovery fallback.
- **Phase 2:** Parallel step groups (`fan-out` / `join`) and `SagaProgressComponent` multi-active-step tracking.

---

## 3. Open Decisions (To Be Resolved When Focusing on ADR-091)

The following design decisions are intentionally left open for a dedicated deep-dive session on this ADR before transitioning its status to `Accepted`:

1. **Fallback shape & trigger condition:**
   - Single `fallback_tool: str | None` vs. ordered fallback chain `fallback_tools: tuple[str, ...]`.
   - Trigger on any failure/timeout vs. optional `fallback_when: Specification | None`.
   - Exact shape of fallback provenance metadata in `step_results` (e.g. `resolved_by` tool name) and interaction with `ADR-086` retries.
2. **Parallel group join and partial-failure semantics:**
   - Supported join policies: `all` only, or also `any` (first success wins) and `quorum` (`k` of `n`).
   - Partial-failure policy under `all`: `fail_fast` (abort group on first branch failure) vs. `wait_all` (collect all branch outcomes before failing).
   - Per-branch `timeout_ms` vs. group-level deadline.
3. **Evolution of `SagaProgressComponent` for concurrent active steps:**
   - Representation of multiple in-flight steps (`active_steps: tuple[str, ...]` alongside or replacing scalar `current_step: str`) and backwards compatibility with existing `SagaProgressComponent` checkpoints (`ADR-092`).
4. **Parameter resolution precedence:**
   - Exact precedence order among `static_params`, `param_map`, `enrich_from`, `step_results`, `initial_params`, `DomainComponent`s, and `ContinuityComponent`.
   - Error vs. silent omission when a required `param_map` source path is missing.
5. **Interaction with legacy `compensate_tool`:**
   - Whether `compensate_tool` is forbidden on parallel groups (enforced by `SagaContractVerifier`) or allowed strictly on completed branches.

---

## 4. Consequences (Anticipated)

### Positive

- Covers parallel fan-out, fallback chains, and parameter adaptation inside the existing `WorkflowSagaConcordo` abstraction.
- Avoids fragmenting the framework with a third workflow engine.
- Gate 2 (`RoleComponent`) and `SagaContractVerifier` continue to act as the single enforcement and verification surface.

### Negative & Mitigations

- `SagaSystem` and `SagaProjection` state tracking become more complex under parallel execution.
  *Mitigation:* Phased rollout (Phase 1 before Phase 2), dedicated private helpers (following the `_gate2.py` / `_dispatch.py` split), and `SagaContractVerifier` invariants.
