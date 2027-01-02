<!--
SPDX-FileCopyrightText: 2026 kinetgraph

SPDX-License-Identifier: Apache-2.0
-->

# ADR-091: WorkflowSaga Forward Recovery, Parallel Execution, and Parameter Mapping

- **Status:** Proposed (Design Specification — Pending Review)
- **Date:** 2026-12-24 (Updated 2026-12-29)
- **Author:** kinetgraph architecture team
- **Related to:**
  - [ADR-034](./ADR-034-ToolCall-ECS-Components.md) — ToolCall ECS Components
  - [ADR-036](./ADR-036-Tool-Worker-Pattern.md) — Tool Worker Pattern
  - [ADR-069](./ADR-069-Agent-Concordo-Foundation.md) — Agent Concordo Foundation
  - [ADR-072](./ADR-072-WorkflowSaga-Concordo.md) — WorkflowSaga Concordo
  - [ADR-085](./ADR-085-Tool-Request-Identity-and-Reaper-Deadline.md) — Tool Request Identity and Reaper Deadline
  - [ADR-086](./ADR-086-Domain-Declared-Tool-Retry.md) — Domain-Declared Tool Retry
  - [ADR-088](./ADR-088-Declarative-Agent-Definition-over-Concordos.md) — Declarative Agent Definition over Concordos
  - [ADR-092](./ADR-092-Declarative-Definition-Versioning-and-In-Flight-Replay.md) — Declarative Definition Versioning
  - [ADR-093](./ADR-093-Declarative-Agent-Loader-Definition-Implementation-Split.md) — Declarative Agent Loader

---

## 1. Context and Problem Statement

`WorkflowSagaConcordo` (`ADR-072`) orchestrates multi-step tool workflows over the non-blocking `WorkerManager`. In real-world business and integration processes — where steps invoke external APIs, fiscal gateways, ERPs, or LLMs — three recurring patterns are currently awkward or impossible to express declaratively:

1. **External steps rarely support true rollback; they need forward recovery (fallback).** Most external integrations in Kinetgraph cannot be cleanly rolled back via LIFO compensation. Instead, when a primary tool fails or times out (e.g. primary SEFAZ NF-e endpoint or primary LLM provider), the workflow should advance via an ordered chain of **fallback tools** (e.g. NFC-e contingency or secondary model) rather than aborting.
2. **Independent steps run sequentially instead of in parallel.** Pre-flight validations or fan-out enrichments (e.g. validating CNPJ while querying inventory and pricing) must currently be chained one after another, even though `WorkerManager` already executes concurrent `tool.<name>.requested` events asynchronously off the dispatcher loop.
3. **Parameter names rarely match across external tools.** `SagaStepConfig.enrich_from` only copies keys verbatim (`tuple[str, ...]`). Integrating external services routinely requires renaming fields (`customer_tax_id -> cnpj`), disambiguating fields from parallel steps (`check_tax.total -> amount`), or passing static step-level parameters.

Addressing these three capabilities directly in `WorkflowSagaConcordo` covers the majority of complex integration workflows without introducing a third orchestration engine (such as a separate Behavior Tree runtime).

---

## 2. Detailed Design Specification

### 2.1 Explicit Parameter Mapping (`param_map` and `static_params`)

Extend `SagaStepConfig` alongside `enrich_from` so steps can map upstream fields into the target tool's expected parameter names and supply static JSON-serialisable constants:

```python
@dataclass(frozen=True, slots=True)
class SagaStepConfig:
    name: str
    tool_name: str | None
    compensate_tool: str | None = None
    skip_when: Specification | None = None
    proceed_when: Specification | None = None
    compensate_when: Specification | None = None
    enrich_from: tuple[str, ...] = ()
    param_map: Mapping[str, str] = field(default_factory=dict)
    static_params: Mapping[str, JsonValue] = field(default_factory=dict)
    fallback_tools: tuple[str, ...] = ()
    fallback_when: Specification | None = None
    timeout_ms: int = 30_000
    approval_timeout_ms: int | None = None
```

#### Source Path Syntax (`param_map`)
`param_map` maps `target_param_name -> source_ref`:
- **Flat key** (e.g. `"cnpj": "customer_tax_id"`): resolves against the previous step's result, then `initial_params`, then `ContinuityComponent` (same lookup chain as `enrich_from`).
- **Dotted step reference** (e.g. `"amount": "check_tax.total"` or `"city": "lookup_cep.address.city"`): resolves the first segment as a completed step name in `step_results`, then walks nested `Mapping` keys for remaining segments.
- **Explicit `initial.` prefix** (e.g. `"tenant": "initial.tenant_id"`): resolves directly from `initial_params`, avoiding ambiguity when a prior step also emitted a `tenant_id` key.

#### Resolution Precedence & Missing Keys
Parameters are assembled in strict deterministic order (later layers win):
1. Framework-injected keys: `saga_id`, `step_name` (and `fallback_index` when dispatching a fallback).
2. `enrich_from`: verbatim key copy from prior step results / `initial_params` / `ContinuityComponent`.
3. `param_map`: explicit renamed/dotted mappings.
4. `static_params`: step-level constant JSON values.

**Collision rule (contract-enforced):** declaring the same target parameter name in both `param_map` and `static_params` is rejected by `SagaContractVerifier.verify_step_configs` (fail-fast at design/load time instead of silently shadowing).

**Missing-key rule:** if a `param_map` source path does not exist at dispatch time, the target key is **omitted** (matching `enrich_from` behaviour — no implicit `None` injection). Tool input validation remains the tool's responsibility.

---

### 2.2 Forward-Recovery Fallback Chain (`fallback_tools` & `fallback_when`)

A tool step may declare an ordered sequence of alternative tools:
- `fallback_tools: tuple[str, ...] = ()` — ordered chain tried sequentially after the primary `tool_name` fails or times out.
- `fallback_when: Specification | None = None` — optional predicate evaluated against `StepContext` on failure/timeout. When `None` (default), **any** failure or timeout of the active attempt triggers the next fallback in the chain. When provided, the fallback chain advances only if `fallback_when.is_satisfied_by(ctx)` is `True`; otherwise the step fails immediately.

#### Execution & Event Semantics
- **Interaction with `ADR-086` retries:** `WorkerManager` exhausts the primary tool's own retry budget first and emits a single terminal `tool.<primary>.failed` (or step timeout). Only after that terminal failure does `SagaSystem` advance to `fallback_tools[0]`. The same applies between `fallback_tools[i]` and `fallback_tools[i + 1]`.
- **Correlation without completion collision:** Every fallback dispatch emits `tool.<fallback_tool>.requested` carrying:
  - `saga_id`
  - `step_name` (same logical step name)
  - `fallback_index` (`0` for `fallback_tools[0]`, `1` for `fallback_tools[1]`, etc.)
  `completion_for_step` matches `(step_name, fallback_index)` so an earlier primary failure event cannot re-trigger or shadow a subsequent fallback completion during pure replay (`ADR-002`).
- **Provenance in `step_results`:** When a step succeeds via fallback, `SagaProjection` stores the tool's result under `step_results[step_name]` as usual and records provenance in `SagaProgressComponent.step_resolved_by: Mapping[str, str]` (`step_name -> actual_tool_name`). Downstream steps read `step_results[step_name]` transparently without needing to know which fallback succeeded.
- **Gate 2 & Contract Verification:**
  - `AgentDefinition.referenced_tools()` includes `tool_name`, `compensate_tool`, **and** every tool in `fallback_tools`.
  - `AgentContractVerifier.verify_definition` requires every fallback tool to be admitted by `ToolPolicy.allowed_tools`.
  - `SagaContractVerifier.verify_step_configs` rejects:
    - `fallback_tools` on a human step (`tool_name is None`),
    - empty strings or duplicates in `fallback_tools` (including duplicating `tool_name`),
    - `fallback_when` declared without any `fallback_tools`.
- **Failure of the entire chain:** When the last fallback fails (or `fallback_when` is not satisfied), the step transitions to `failed` / `timed_out` and normal `SagaConfig.fail_when` / compensation rules apply.

---

### 2.3 Parallel Step Execution (Fan-Out / Join — Phase 2, wait-all only)

#### Declarative Shape
Introduce a frozen `SagaParallelGroup` stage alongside `SagaStepConfig` in `SagaConfig.steps`:

```python
@dataclass(frozen=True, slots=True)
class SagaParallelGroup:
    """A fan-out/join stage executing independent tool steps concurrently."""

    name: str
    steps: tuple[SagaStepConfig, ...]
```

`SagaConfig.steps` becomes `tuple[SagaStepConfig | SagaParallelGroup, ...]`. Existing sequential sagas remain 100% unchanged.

#### Semantics (v1: wait-all)

- Dispatches all non-skipped branch steps in the same tick (`N` concurrent `tool.<name>.requested` events handled asynchronously by `WorkerManager`).
- Each branch may independently use `skip_when`, `param_map`, `static_params`, `fallback_tools`, and its own `timeout_ms`.
- The group advances only when **every** branch has reached a terminal state (`completed`, `skipped`, `failed`, `timed_out`). Results of completed branches are preserved in `step_results` for observability and audit.
- If any branch ended in `failed` / `timed_out`, the group fails and the saga's normal `fail_when` / compensation rules apply.

#### Why v1 has no `join="any"`, no `fail_fast` and no group deadline

`WorkerManager` has **no per-request cancellation**: a dispatched tool runs to a terminal state. A `fail_fast` group or a `join="any"` group would therefore "abandon" branches that keep running -- their external side effects still happen, and their late completions would have to be ignored by the projection during replay. That is a semantic the framework does not need to carry for what this phase targets (read/validation fan-out and enrichment), so v1 drops it: **nothing is abandoned, and every dispatched request reaches a terminal state.**

Consequences of the reduction:

- a group cannot be short-circuited; a slow branch is bounded by its own `timeout_ms` (and, at the saga level, by `saga_timeout_ms` and the TTL sweeper);
- a downstream step runs only after every branch succeeded, so a dotted `param_map` reference into a branch (`check_tax.total`) always resolves -- the silent-omission hazard of a partially resolved group does not exist;
- `join`, `failure_policy`, `group_timeout_ms` and `group_states` are **deferred**: they return only together with an explicit cancellation story.

#### Compensation Rule for Parallel Groups

- **`compensate_tool` is forbidden on any `SagaStepConfig` inside a `SagaParallelGroup`**, enforced by `SagaContractVerifier.verify_step_configs`.
- Rationale: concurrent external side effects do not have a deterministic LIFO rollback order; parallel groups are designed for read/validation fan-out, redundant lookups, and forward-recovery integrations. If a workflow needs compensable effects, they belong in sequential steps before or after the parallel group.
- Human steps (`tool_name is None`) are also forbidden inside a `SagaParallelGroup` in v1 (keeps approval timeout semantics unambiguous).

### 2.4 Evolution of `SagaProgressComponent` & Replay Compatibility (`ADR-092`)

To support both fallback tracking (Phase 1) and concurrent active steps (Phase 2) without breaking existing checkpoints (`ADR-005`) or in-flight replays (`ADR-092`):

```python
@dataclass(frozen=True, slots=True)
class SagaProgressComponent(DomainComponent):
    # ... existing fields unchanged ...
    # Phase 1 additions (default-valued for restore_with_defaults):
    fallback_attempts: Mapping[str, int] = field(default_factory=dict)
    # step_name -> count of fallback attempts already dispatched (0 = primary only)
    step_resolved_by: Mapping[str, str] = field(default_factory=dict)
    # step_name -> actual tool_name that succeeded (primary or fallback)

    # Phase 2 additions (default-valued for restore_with_defaults):
    active_steps: tuple[str, ...] = ()
    # empty for legacy checkpoints; for sequential steps holds (current_step,)
    # for a parallel group holds the branch step names still in flight.
    # A group's own state is derived from the branch `step_states`, so the
    # wait-all v1 needs no `group_states` field.
```

- `SagaProgressComponent.__setstate__ = restore_with_defaults` guarantees checkpoints persisted prior to ADR-091 hydrate cleanly with empty defaults.
- `current_step` is retained for backwards compatibility (holds the current step name for sequential stages, or the `SagaParallelGroup.name` while a parallel stage is active).
- All new fields are deterministically reconstructible from the `EventLog` during pure replay (`ADR-002`).

---

### 2.5 Declarative Loader (`ADR-093`) Integration

`src/kntgraph/agents/_loader_schemas.py` and `src/kntgraph/agents/_loader.py` will expose the new fields directly in YAML/JSON agent definitions (keeping the schema parity test in `test_agent_consolidation.py` green):

```yaml
sagas:
  - name: OrderFulfilment
    trigger_event: order.submitted
    steps:
      # Phase 2: parallel pre-flight group
      - parallel: preflight_checks
        steps:
          - name: check_tax
            tool: tax_service
            param_map:
              cnpj: initial.customer_tax_id
            static_params:
              regime: simples
          - name: check_stock
            tool: inventory_service
            param_map:
              sku: initial.product_sku
      # Phase 1: sequential step with param_map + fallback chain
      - name: emit_invoice
        tool: sefaz_nfe
        fallback_tools:
          - sefaz_nfce_contingency
          - manual_queue_fallback
        fallback_when:
          spec: step_timed_out
          step_name: emit_invoice
        param_map:
          total_tax: check_tax.total
          warehouse: check_stock.warehouse_id
        static_params:
          currency: BRL
```

---

## 3. Delivery Phasing

To keep cyclomatic complexity (`radon cc/mi`), diff size, and replay risk bounded, implementation is split into two independent PRs:

### Phase 1 — Parameter Mapping & Forward-Recovery Fallback
1. Extend `SagaStepConfig` with `param_map`, `static_params`, `fallback_tools`, `fallback_when`.
2. Extend `SagaProgressComponent` with `fallback_attempts` and `step_resolved_by`.
3. Update `_dispatch.py`, `_join.py`, `_system.py`, `_state.py` to resolve `param_map`/`static_params` and drive the ordered fallback chain cleanly under pure replay.
4. Update `AgentDefinition.referenced_tools()`, `SagaContractVerifier.verify_step_configs`, `AgentContractVerifier`, and `ADR-093` loader schemas/loader.
5. Full unit + real-SUT integration tests (including fallback after primary failure/timeout, `fallback_when` gating, Gate 2 denial on undeclared fallback tool, dotted `param_map` + `static_params` + collision rejection).

### Phase 2 — Parallel Step Groups (Fan-Out / Join, wait-all)
1. Add `SagaParallelGroup` (fan-out of all non-skipped branches in one tick; the group advances when every branch is terminal).
2. Extend `SagaProgressComponent` with `active_steps`. No group deadline in v1: each branch is bounded by its own `timeout_ms`.
3. Implement dedicated private helper module `src/kntgraph/concordos/saga/_parallel.py` (keeping `_system.py` under 500 lines and CC <= 10).
4. Update `SagaContractVerifier` (reject `compensate_tool` and human steps inside parallel groups, unique names across steps and groups), `AgentDefinition.referenced_tools()`, and the `ADR-093` loader.
5. Full unit + real-SUT concurrency tests (fan-out of N branches, a failing branch failing the group **after** every branch is terminal, per-branch `timeout_ms`, and replay determinism).

## 4. Consequences

### Positive
- Covers parameter adaptation, forward-recovery fallback chains, and parallel fan-out/join inside the existing `WorkflowSagaConcordo` abstraction.
- Avoids fragmenting the framework with a third workflow engine.
- Gate 2 (`RoleComponent`), `SagaContractVerifier`, `AgentContractVerifier`, and `knt agent validate` remain the single enforcement and verification surface.
- Checkpoint and replay backwards compatibility (`ADR-002`, `ADR-005`, `ADR-092`) are preserved via `restore_with_defaults` and `(step_name, fallback_index)` join keys.

### Negative & Mitigations
- `SagaSystem` and `SagaProjection` state tracking become richer under fallback chains and parallel execution.
  *Mitigation:* Phased rollout (Phase 1 before Phase 2), dedicated private helpers (`_parallel.py`, following the `_gate2.py` / `_dispatch.py` split), and `SagaContractVerifier` invariants. Phase 2 is deliberately wait-all: no `join`, no `failure_policy` and no group deadline, so the state machine carries no "abandoned branch" semantics.
- Forbidding `compensate_tool` inside parallel groups means workflows needing rollback must place compensable steps sequentially.
  *Mitigation:* Explicitly documented and enforced at contract-verification time; aligns with Kinetgraph's external-integration model where parallel steps are typically reads/validations or forward-recovery actions.
