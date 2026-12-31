<!--
SPDX-FileCopyrightText: 2026 kinetgraph

SPDX-License-Identifier: Apache-2.0
-->

# ADR-096: One dispatcher, per-system trigger

- **Status:** Accepted (Implemented)
- **Date:** 2026-12-29
- **Author:** kinetgraph architecture team
- **Related to:**
  - [ADR-018](./ADR-018-WorldIncremental-WorldSystem.md) — `WorldSystem` purity and the incremental World
  - [ADR-045](./ADR-045-Tool-Call-Request-TTL.md) — the tool-call request TTL and its sweeper
  - [ADR-068](./ADR-068-idle-redis-traffic-and-eventlog-subscribe.md) — push-first `subscribe` (one held connection, fan-in)
  - [ADR-069](./ADR-069-Agent-Concordo-Foundation.md) — the Concordo foundation (FSM + Saga)
  - [ADR-072](./ADR-072-WorkflowSaga-Concordo.md) — `WorkflowSagaConcordo` and `SagaTimeoutSystem`
  - [ADR-085](./ADR-085-Tool-Request-Identity-and-Reaper-Deadline.md) — reaper deadline from the tool's declared timeout
  - [ADR-087](./ADR-087-TTL-Sweeper-Stable-Failure-Identity.md) — stable failure identity (the sweep timestamp is not part of the event identity)
  - [ADR-092](./ADR-092-Declarative-Definition-Versioning-and-In-Flight-Replay.md) — definition versioning and replay compatibility

---

## 1. Context and Problem Statement

The framework drives systems from two classes: `ReactiveDispatcher` (event-driven, incremental fold per agent from a checkpoint) and `Runner` (schedule-driven, full `fold_world`). `core/system.py` describes the difference as "purely about cadence, not signature", but the two also differ in **fold strategy**, **cursor ownership** and **scope** (per agent vs whole log).

`ReactiveDispatcher` already has **two wake sources** in one loop: it blocks in `subscribe_many` (one held connection for N agents, ADR-068) until an event arrives *or* the fallback deadline passes, and the timeout arm runs the full `dispatch_once`.

What is missing is the **trigger of each system**. Every system is `(World) -> list[Event]` and runs on every tick; the knowledge of "who needs an idle tick" lives in the dispatcher:

```python
def _should_run_systems_on_idle_tick(self) -> bool:
    return self._tool_ttls is not None or self._has_unconsumed_work()
```

`self._tool_ttls` is a *dispatcher* property standing in for a *system* property, and `_has_unconsumed_work()` duck-types a private attribute (`_pending_results`) to detect a third kind of trigger ("this system has queued work"). The consequences:

- **`SagaTimeoutSystem` and `ToolCallTTLSweeperSystem` have no cadence of their own.** Their effective period is ticks × agents, and on a silent log their detection latency is bounded by `fallback_poll_interval`, not by the deadline they enforce.
- **Idle ticks are expensive.** With the sweeper auto-installed, every idle tick runs every system for every agent: 50 agents with a 1 s fallback is 50 system pipelines per second that find nothing.
- **Event-driven systems run on idle ticks because some *other* system needs them** — the rule is global.

A second dispatcher *type* (reactive vs cyclic) would not fix this. It would duplicate agent tracking, cursors and lifecycle, and it would break the fan-in property that makes the Redis path cheap (ADR-068 holds **one** connection for N agents). On the transport, event-vs-time is already a property of a single blocking read.

---

## 2. Decision

**One dispatcher, two wake sources (unchanged), and a trigger declared by each system.**

1. **No second reactive/cyclic dispatcher.** Event-vs-time stays a wake-source concern inside `ReactiveDispatcher`.

2. **The trigger is declared by the system, optionally and duck-typed.** A system may expose `interval_s: float | None`; absent or `None` means "runs on ticks with new events" (today's behaviour). It is **not** a member of the `WorldSystem` Protocol: `WorldSystem` is `@runtime_checkable`, and adding a data member would make `isinstance` require it on every existing system. The dispatcher reads it with `getattr`, as it already does for pending work.

3. **A third trigger is named, not guessed.** A system with queued work exposes `has_pending_work() -> bool`; the duck-typed `_pending_results` check goes away.

4. **Cadence is derived from the deadlines the system enforces.** `SagaTimeoutSystem` computes its interval from the configs it already holds: `min(saga_timeout_ms, approval_timeout_ms) / k`, clamped to `[floor, ceiling]`. The TTL sweeper does the same from its `ToolCallTTL` — which today it does not receive, so the dispatcher passes `tool_ttls` when it auto-installs the sweeper (or the host constructs it with one). `k`, floor and ceiling are named constants (initial proposal: `k = 4`, floor `100 ms`, ceiling `5 s`). The user's declared time drives the cadence; there is no per-system tuning.

5. **Fixed step, no catch-up.** The dispatcher keeps `next_due_at` per system (monotonic) and advances it to `now + interval_s` after a run. A sweep slower than its interval therefore never accumulates — the clamp is inherent, there is no spiral — and the detection overshoot is bounded by one interval. Catch-up is deliberately absent: a tick here is I/O (checkpoint load, log read, append, save), so replaying ticks on a silent log is pure waste. It can return later as an opt-in per system if one needs a rigid cadence.

6. **The wake deadline follows the cadence.** `block_ms = min(fallback, next due)`, so a cyclic system's cadence does not depend on the fallback interval, and the loop wakes *more* often when something is due — never less. No path in this decision makes the dispatcher slower to react to an event.

7. **Due-times are evaluated once per tick, not per agent.** Systems run per agent today (`run_systems_and_persist(agent_id, world)`), so a due system still runs once per tracked agent -- that is required, because each agent's world has to be swept. What happens once per tick is the *evaluation*: `_begin_tick` computes the due set and advances the deadlines, so the cadence does not drift with the number of tracked agents. Evaluating per agent would advance `next_due_at` on the first agent and leave the others out of the run.

8. **The tick floor is opt-in and off by default.** `min_tick_interval_s = 0` until the natural tick rate under burst is measured. When enabled it bounds CPU in cascades, but it caps ingestion throughput (ticks/s × events per batch), so it is never a default.

9. **`Runner` is a fold-strategy variant, not a trigger variant.** It stays the sweep runner (full `fold_world`, no checkpoint) used by the consolidator. The legacy `ReactiveSystem` / `CyclicSystem` aliases are retired when their users are gone, under the deprecation policy (one minor cycle of `DeprecationWarning`, then removal).

10. **Out of scope.** Per-request cancellation in `WorkerManager` (no `join="any"` / `fail_fast` without it, ADR-091 §2.3), and a per-step latency budget (an SLO assertion in the contract verifier).

---

## 3. Consequences

### Positive

- **A time-driven system gets a cadence it can state and a bound it can document**: detection at most `d/k` after the deadline, instead of "whatever the tick rate happened to be".
- **Idle ticks stop running everything for everyone.** With the sweeper installed, an idle tick runs only what is due — a measurable reduction in per-second pipelines.
- **The dispatcher stops knowing about systems.** `_should_run_systems_on_idle_tick` and its `tool_ttls` / `_pending_results` proxies disappear; the knowledge moves to the system that owns it.
- **Tighter wake-ups, never looser.** `block_ms = min(fallback, next due)` only shortens the blocking read.
- **Testable cadence.** The dispatcher's monotonic clock is patchable per module, so cadence tests are deterministic without wall-clock assertions.

### Negative & Mitigations

- **A cyclic system can now be *later* than today in a busy log** (it no longer runs on every tick).
  *Mitigation:* the bound is explicit (`d/k`) and the derived cadence is documented per system; `k` is a named constant, not a hidden default.
- **A hand-written system that relies on idle ticks stops running on a silent log** unless it declares `interval_s`.
  *Mitigation:* one attribute, documented in the migration note below; the framework's own cyclic systems declare theirs.
- **More wake-ups when a cyclic system is due more often than the fallback.** Each timeout-arm wake runs a full `dispatch_once`.
  *Mitigation:* an idle wake can run only the due systems instead of the whole per-agent pipeline — an optimisation this decision enables.
- **A Protocol-adjacent concept lives outside the Protocol** (duck-typed `interval_s`).
  *Mitigation:* deliberate, and the reason is recorded in §2.2: `WorldSystem` is `runtime_checkable`, and a data member would break `isinstance` for every existing system.

---

## 4. Impact on applications

- **Hosts that install the dispatcher**: nothing to change. Same Redis primitives (one blocking `subscribe` plus the fallback), same events, same schemas.
- **Applications with their own systems**: event-driven systems are unchanged. A system that depends on running when the log is silent must declare `interval_s` — one attribute, no signature change.
- **Sagas**: timeout detection latency becomes bounded and documented (`d/k`) instead of traffic-dependent. With the deadline guard (a separate item), a saga never acts past its declared deadline.
- **Ingestion throughput**: unchanged while the tick floor stays off. If it is ever enabled, the ceiling is `ticks/s × events per batch`.
- **Verification**: the framework and verticals coverage baselines are re-frozen from Python 3.12 and verified on 3.12, 3.13 and 3.14.

---

## 5. Impact on Redis load

Measured against the current implementation, with **N** tracked agents:

- **A sweep costs N x (`GET` of the pickled World checkpoint + `XRANGE`).** The pipeline is per agent and each agent's world lives in its own checkpoint, so this is unchanged by this ADR.
- **The derived cadence is never lower than the fallback interval.** The policy clamps at `CADENCE_CEILING_S = 5 s` and `KNT_FALLBACK_POLL_INTERVAL` defaults to `5 s`, so the common case (a 300 s saga timeout, a 300 s TTL) sweeps exactly as often as today. A tight deadline sweeps *more* often: a 4 s approval timeout derives a 1 s cadence, five times the current rate.
- **What does drop is the work per sweep.** Today an idle tick runs *every* system for *every* agent whenever the TTL sweeper is installed (an LLM-calling role system included). After this change an idle tick runs only the due systems plus any system reporting pending work. The round-trips stay; the CPU and the side effects per sweep fall.

The O(N) cost is addressed in this delivery. The dispatcher probes the cheap cursor first (ADR-068 §3.5 P5b) and keeps an agent out of the sweep entirely when it has no new events, no system reports pending work, and the deadline its last sweep recorded is still in the future. Each sweep records `_next_check_at[agent]` from what the systems report: `SagaTimeoutSystem` and `ToolCallTTLSweeperSystem` expose `seconds_until_next_deadline(world, agent_id)` and the dispatcher keeps the earliest. An idle fleet therefore costs N cursor probes instead of N checkpoint loads; an agent that was never swept is swept once, and a store without a cursor key falls back to the full load.

---

## 6. Breaking changes

**API: none in the first delivery.**

- `WorldSystem` is untouched (§2.2), so no existing system fails an `isinstance` check.
- `Runner` is untouched.
- No event type, payload shape or Redis topology changes.

**Behaviour: two changes an application can feel.**

1. **Cyclic systems run on a declared cadence.** In a busy log a `saga.<name>.timed_out` (or a `ttl_expired` failure) can arrive up to `d/k` later than it would today; on a silent log it arrives earlier than today. A hand-written system that relies on idle ticks needs `interval_s`.
2. **The deadline guard** (separate item, not in this delivery): a saga whose deadline has passed no longer dispatches steps. A saga whose declared `saga_timeout_ms` is shorter than its real duration changes behaviour — it stops acting instead of "working with a late timeout".

**API: one break, later and optional.** Retiring the `ReactiveSystem` / `CyclicSystem` aliases removes imports; it follows the deprecation policy, or an ADR exception.

---

## 7. Delivery

One PR, framework-only:

1. `interval_s` / `has_pending_work()` read by the dispatcher; the per-tick due set; `next_due_at` with `now + interval_s`; `block_ms = min(fallback, next due)`.
2. `SagaTimeoutSystem` and `ToolCallTTLSweeperSystem` declare a derived interval; the dispatcher passes `tool_ttls` when it auto-installs the sweeper.
3. `_should_run_systems_on_idle_tick` and the `_pending_results` duck-typing are removed.
4. Deterministic cadence tests (patched monotonic per module) — no wall-clock assertions.
5. `Runner` documentation only.
6. The agent skip (§5): the cursor probe before the World load, `_next_check_at` per agent, and `seconds_until_next_deadline` on the two time-driven systems.
7. End-to-end coverage against a real Redis -- the per-system trigger, the agent skip and the saga deadline firing while a request is still in flight -- with the test-only `SlowTool` (`kntgraph.testing.tools`) that keeps a request in flight until the test releases it.

### Acceptance Criteria (When Implemented)

- [x] A system with no `interval_s` runs exactly as today (event ticks); a system with `interval_s` runs when due and not on every tick.
- [x] `block_ms` never exceeds `min(fallback, next due)`; an event-driven tick is never delayed by this decision.
- [x] The due set is computed once per tick, not per agent.
- [x] `SagaTimeoutSystem`'s interval is derived from `min(saga_timeout_ms, approval_timeout_ms)` with named `k`, floor and ceiling; the sweeper's from its `ToolCallTTL`.
- [x] `has_pending_work()` replaces the `_pending_results` duck-typing.
- [x] The tick floor defaults to off.
- [x] An idle agent with nothing due is not loaded: no new events, no pending work, and a recorded deadline still in the future.
- [x] New events, pending work and an agent that was never swept always load the World; a store without a cursor key falls back to the full load.
- [x] Cadence tests are deterministic (no wall-clock assertions) and the gate passes on 3.12, 3.13 and 3.14. The radon baseline was re-frozen from the default interpreter on this branch and verified green on all three runtimes; freezing from the lowest measurement across runtimes remains the policy for any future re-freeze.
