<!--
SPDX-FileCopyrightText: 2026 kinetgraph

SPDX-License-Identifier: Apache-2.0
-->

# ADR-092: Declarative Definition Versioning and In-Flight Replay Compatibility

- **Status:** Accepted (Implemented 2026-12-24; amended 2026-12-30)
- **Date:** 2026-12-24
- **Author:** kinetgraph architecture team
- **Related to:**
  - [ADR-002](./ADR-002-Replay-Puro.md) — Pure Replay
  - [ADR-005](./ADR-005-Checkpoints-Idempotency.md) — Checkpoints and Idempotency
  - [ADR-057](./ADR-057-durabilidade-dos-dados.md) — Data Durability
  - [ADR-071](./ADR-071-BusinessFSM-Concordo.md) — BusinessFSM Concordo
  - [ADR-072](./ADR-072-WorkflowSaga-Concordo.md) — WorkflowSaga Concordo
  - [ADR-088](./ADR-088-Declarative-Agent-Definition-over-Concordos.md) — Declarative Agent Definition over Concordos
  - [ADR-093](./ADR-093-Declarative-Agent-Loader-Definition-Implementation-Split.md) — Declarative Agent Loader

---

## 1. Context and Problem Statement

Kinetgraph persists long-lived agent state via event sourcing (`EventLog`) and incremental checkpoints (`WorldCheckpoint`). Declarative definitions — `AgentDefinition`, `FSMConfig`, and `SagaConfig` — inevitably evolve over time: steps are added, renamed, or reordered; transitions change; timeouts and guards are adjusted.

Today, none of `AgentDefinition`, `FSMConfig`, or `SagaConfig` carry a **definition version**, and `SagaProgressComponent` does not record which version of a workflow started an in-flight execution. As a result:

1. **Silent replay drift.** If a deployment replaces `OrderFulfilment` (step `"charge"` renamed to `"capture_payment"`) while agents have in-flight executions, `SagaSystem` replays old events against the new config and can stall or misroute steps without a clear signal.
2. **No safe draining path.** Operators cannot run `v1` (to finish in-flight executions) alongside `v2` (for newly started executions) in the same dispatcher without manually inventing ad-hoc saga names (`OrderFulfilmentV2`).
3. **Prerequisite for externalised definitions (`ADR-093`).** Once definitions can be edited in YAML/JSON files and shipped frequently, unversioned definitions become a production reliability hazard.

---

## 2. Decision

We introduce explicit, lightweight **definition versioning** and a **pin-at-start, drain-in-flight** compatibility policy. Automatic state-migration engines are explicitly out of scope for v1.

### 2.1 Version Field on Declarative Models

Add an explicit `version: str = "1.0"` field (validated non-empty string, SemVer or monotonic version string) to:

- ~~`AgentDefinition.version`~~ — removed by the 2026-12-30 amendment below
- `FSMConfig.version`
- `SagaConfig.version`

The derived bundle identifier remains stable for single-version installs (`agent:<name>`), while versioned registration supports distinguishing coexisting versions when draining (`saga:<name>@<version>`).

> **Amendment (2026-12-30).** `AgentDefinition.version` was removed. The
> field was validated and never read, and `derive_runtime` names the
> runtime `agent:<name>` regardless of it, so it promised a coexistence
> the runtime does not deliver. The drain machinery is unchanged and
> lives where the in-flight state lives — `FSMConfig.version` and
> `SagaConfig.version`, which pin `definition_version` at start and
> drain side by side. A definition file carrying a top-level `version`
> is rejected with a message pointing at those two. Rationale and impact:
> [`docs/tasks/declarative-agent-api-hardening.md`](../docs/tasks/declarative-agent-api-hardening.md).

### 2.2 Pinning Version at Execution Start

1. When a saga starts (`saga.<name>.started`), the event payload records `"definition_version": config.version`.
2. `SagaProjection` materialises `definition_version: str | None = None` on `SagaProgressComponent` (`None` preserves backwards compatibility with legacy events persisted before this ADR).
3. `WorldCheckpoint` metadata may record the active definition versions for observability and auditability.

### 2.3 Replay & Coexistence Policy (v1)

- **Pin-at-start:** an in-flight saga execution always finishes under the `definition_version` recorded when it started.
- **Side-by-side draining:** a host may register both `SagaConfig(name="OrderFulfilment", version="1.0", ...)` (drain-only: handles already-started `v1` instances, does not accept new starts) and `version="2.0"` (active: accepts new starts and handles `v2` instances) on the same dispatcher until all `v1` instances reach terminal state.
- **Fail-fast on incompatible replay:** if a `SagaSystem` encounters an in-flight `SagaProgressComponent` whose `definition_version` does not match its own `config.version` (and no matching version handler is registered), it **does not** silently guess step transitions; it emits a structured `saga.<name>.version_mismatch` diagnostic event (and routes to DLQ / operator alert) instead of corrupting state.
- **Legacy compatibility:** in-flight events with `definition_version is None` continue to be handled by the active config without error.

### 2.4 Explicitly Out of Scope (v1)

- Automatic structural state migration (`v1` progress rewritten into `v2` progress).
- Hot-reloading definitions inside a running dispatcher process without restart.

---

## 3. Consequences

### Positive

- **Safe evolution of long-running workflows.** Operators can deploy breaking workflow edits without stranding or corrupting in-flight agents.
- **Fail-fast observability.** Version mismatches surface explicitly as typed events instead of silent hangs.
- **Zero impact on `ReactiveDispatcher`.** Version routing lives inside `SagaSystem` / `SagaProjection` and composition helpers, preserving `ADR-088 §3.6`.

### Negative & Mitigations

- **Temporary coexistence overhead.** While draining `v1`, both `v1` and `v2` definitions remain in the repository until in-flight `v1` instances complete.
  *Mitigation:* `knt` / observability queries (`in_flight_tasks`) already inspect active agents, making it straightforward to verify when `v1` count reaches zero and retire it.
- **Extra field on `SagaProgressComponent`.**
  *Mitigation:* Defaults to `None` so existing checkpoints and unit tests remain 100% backwards-compatible.

---

## 4. Acceptance Criteria (When Implemented)

- [x] `version: str = "1.0"` exists and is validated on `AgentDefinition`, `FSMConfig`, and `SagaConfig` — `AgentDefinition.version` was removed by the 2026-12-30 amendment.
- [x] `SagaProgressComponent.definition_version` is populated from `saga.<name>.started` and defaults to `None` for legacy events.
- [x] `SagaSystem` supports drain-only mode for retired versions and emits `saga.<name>.version_mismatch` on unhandled version mismatches.
- [x] Unit tests cover: legacy (`None`) compatibility, side-by-side `v1`/`v2` draining, and mismatch fail-fast behaviour.
