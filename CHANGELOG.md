<!--
SPDX-FileCopyrightText: 2026 kinetgraph

SPDX-License-Identifier: Apache-2.0
-->

# Changelog

All notable changes to Kinetgraph will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

---

## [Unreleased]

### Removed
- **Legacy Concordo bundle loader (`ADR-073`, superseded by `ADR-093`).**
  Removed `kntgraph.concordos._loader`, `kntgraph.concordos.schemas`,
  `kntgraph.concordos._mini_lang`, `kntgraph.concordos._spec_registry`,
  the top-level exports (`ConcordoBundleError`, `LoadedBundle`,
  `load_bundle_dict`, `load_bundle_json`, `load_bundle_yaml`), and
  `ConcordoCatalog.from_yaml` / `.from_json` / `.from_dict`. Use the
  declarative agent loader (`load_agent_yaml`, `load_agent_json`,
  `load_agent_dict`) and `knt agent validate` instead.

- **`AgentBundle`, `AgentDefinition.bundle()` and
  `AgentContractVerifier.verify_bundle_derivation`** — replaced by
  `AgentRuntime`, `runtime()` and `verify_runtime_derivation`.
- **`kntgraph.core.long_poll` (ADR-065 §5.1).** `await_terminal_event`
  existed for two consumers: the LLM dispatcher's long-poll, which is gone,
  and the HTTP status endpoint, removed with it. The poll interval it
  defined moved to the SSE loop, its only remaining user.
- **The long-poll status endpoint (ADR-065 §5.1).** `GET
  /agents/{agent_id}/events/{event_id}/status` was deprecated in v0.14 for
  one minor cycle; the replacement is the SSE subscribe endpoint (`GET
  /agents/{agent_id}/events?causation_id=<event_id>`). The 202 response no
  longer carries `status_url`, which pointed at it.
- **`PoolDeprecationWarning` (ADR-078).** The symbol was kept until v0.20
  so downstream `warnings.filterwarnings` policies could detect the pool
  deprecation. The warning itself continues under a private category while
  the internal pool and the auto-promotion remain deprecated.
- **The `acl`-less `WorkerManager.register` form (ADR-066 §4.4).** The
  deprecation promised removal in v0.18. `acl` is now a required keyword:
  pass `acl=default_acl()` for the framework baseline, `acl=ToolACL(...)`
  for a stricter policy, or `acl=None` to opt out explicitly -- which is
  what omitting the kwarg used to mean.
- **`role_event_type`, `match_persona` and `RoleSpec.persona`.** The role
  event carried a persona and instructions that gate 2 never read, and
  `RoleProjection` reads no event.
- **`AgentDefinition.version`.** The field was never read and
  `derive_runtime` ignored it, so it promised a coexistence the runtime
  does not deliver. Version the state machine and the workflows instead
  (`fsm.version`, `sagas[].version`); a definition file carrying a
  top-level `version` is rejected with a message that says so.
- **`reconnect_redis_after_runtime_error`** — deprecated in ADR-082 §3.3
  with removal target v0.19.0; `reconnect_redis_after_transport_error`
  is the only name.
- **`SolutionPromoter`, `SolutionPromotionBus` and the adapter's
  `PromoteStats`** — the bus-driven adapter is replaced by
  `SolutionPromoterSystem`. No re-export and no deprecation cycle: the
  classes were never constructed outside tests, and ADR-095 records the
  exception to the deprecation policy.

### Added
- **Deterministic clock injection (`now: Clock | None = None`) in agent
  runtime derivation.** `AgentDefinition.runtime`, `derive_runtime`,
  `BusinessFSMConcordo`, and `WorkflowSagaConcordo` now accept an
  optional `now` clock so tests and deterministic hosts can pin
  timestamps across derived FSM and Saga systems.
- **Boot-time tool verification (`AgentContractVerifier.verify_registered_tools`).**
  Verifies that every tool referenced in `ToolPolicy.allowed_tools` is
  registered on the host, accepting either a `Collection[str]` or a
  `WorkerManager` (via `list_descriptors()`).
- **CLI agent validation (`knt agent validate`, `ADR-093`).**
  Loads JSON/YAML agent definitions (single file or fleet directory),
  runs `AgentContractVerifier` (definition, runtime derivation, role
  round-trip, consumption audit, and fleet choreography topology),
  supports `--registry module:attr`, `--initial-state`,
  `--external-event` (repeatable) and `--strict`, and emits a Mermaid
  flowchart with `--mermaid`.
- **Declarative `agent.py.jinja` template updated (`ADR-090`).**
  `knt new agent` now scaffolds `interface=AgentInterface()` on the
  generated `AgentDefinition`.
- **Declarative `trigger_event` in agent YAML/JSON loader (`ADR-093`).**
  `SagaConfigSchema` and `load_agent_dict` now accept `trigger_event`,
  so YAML/JSON agent definitions can wire `SagaTriggerSystem` directly.
- **Local `AgentInterface` consistency check (`ADR-090 §2.2`).**
  `AgentContractVerifier.verify_definition` cross-checks FSM transitions,
  non-tool FSM `on_entry` events, and Saga `trigger_event`s against a
  populated `AgentInterface` (opt-in when `interface` is empty).
- **A saga declares the event that starts it (`SagaConfig.trigger_event`).**
  The field the bundle format already carried (ADR-073 §4.5) reaches
  the Python config, and the bundle loader no longer drops it. A
  declared trigger adds `SagaTriggerSystem` to
  `WorkflowSagaConcordo`: it turns the trigger into
  `saga.<name>.started` with an id derived from the trigger event, so a
  re-fold cannot start a second instance (ADR-069 §7.1), and it pins
  `definition_version` at the start (ADR-092 §2.2). A trigger arriving
  while an instance is in flight starts nothing.
- **Compensation completion events.**
  `saga.<name>.<step>.compensated` — the marker the fold projection
  already read — is now emitted when a compensation tool completes, and
  `saga.<name>.compensated` when the stack empties. The projection folds
  the latter into the `compensated` direction.
- **`tool_name_from_entry_event`** in `kntgraph.concordos.fsm`: the
  single place that tells an `on_entry` domain event from a
  `tool.<name>.requested` target, shared by the FSM system and the agent
  definition's tool derivation.
- **`completion_for_step`** in `kntgraph.concordos.saga`: the one join
  between a step and its tool completion. A forward request names its
  step under `step_name`, a compensation under `compensating_step`, so
  two steps sharing a tool cannot read each other's completion.
- **A `Protocol` method or an `@abstractmethod` raises
  `NotImplementedError`** (ADR-094). A stub body of `...`, `pass` or a
  docstring only is callable and returns `None`, so a mis-wired call is
  silent; a docstring-only body also reads as an *implemented* body to
  pyright, which then demands a return on every path. The rule is
  enforced in the conditional regime: the known sites are inventoried as
  `stub-body` in `.debt-baseline.json`, and the architecture step fails
  only on a site the baseline does not record.
- **`pii_blocked` in the promoter's `PromoteStats`**, and
  `SolutionExtractor.candidate_from_extracted`, which rebuilds the
  `(Problem, Action, Outcome)` triple from the flat
  `solution.candidate_extracted` event.

- **Every request ends resolved.** A deterministic liveness suite
  (`tests/unit/tools/test_request_resolution.py`) pins that a request
  which reaches a tool stream ends with exactly one
  `tool.<name>.completed` or `tool.<name>.failed` carrying its
  `causation_id` -- through a tool result, a raised exception (the
  retry-budget escalation), an ACL denial, a request without a
  principal, and a tool that never returns (the TTL backstop's
  `ttl_expired`). The tools are gated, the dispatcher is driven tick by
  tick and the sweeper's clock is injected, so no assertion depends on
  elapsed time.

- **A declared port must produce a caused reaction
  (`AgentContractVerifier.verify_consumption`, `ADR-090`).** For each
  declared inbound port, in each state the agent declares, the derived
  systems run against a view triggered by that port, and at least one
  emitted event must reference the trigger through `causation_id`. A
  refusal counts as a reaction; silence does not.
- **A definition file's request ports must be refusable (`ADR-093`).**
  `load_agent_*` rejects an `inbound_intents` entry with no guarded FSM
  transition, naming the dotted path of the port: a file cannot declare
  systems, so a guarded transition is its only refusal path.
- **Typed parse errors in the loader.** A malformed JSON or YAML document
  raises `AgentLoaderError` instead of a third-party parse error, and
  PyYAML is a core dependency: `knt agent validate` accepts `.yaml`, so a
  default install must be able to read one.
- **A duplicate Concordo name fails fast (`ADR-069 §4`).**
  `ConcordoCatalog` raises `DuplicateConcordoNameError` instead of keeping
  the first bundle and dropping the second in silence.

### Changed
- **`AgentBundle` is now `AgentRuntime`.** The derived runtime of an
  `AgentDefinition` no longer carries the word "bundle", which belongs
  to the Concordo file format (ADR-073). `AgentDefinition.bundle()` is
  `runtime()`, `derive_bundle` is `derive_runtime`,
  `AgentContractVerifier.verify_bundle_derivation` is
  `verify_runtime_derivation`, and the module `agents/_bundle.py` is
  `agents/_runtime.py`. The rename is a hard one: the old names are
  gone (kntgraph-deprecation-policy §2.1).
- **The SSE generator is a module-level `sse_event_stream`.** The
  poll-and-yield loop moved out of the endpoint closure, with its
  cursor, filters, heartbeat interval and block window as parameters.
  The test-only `_sse_test_close_after_first_batch` hook is gone. It
  now lives in its own module, `intent_router/_sse.py`, together with
  the batch read, the event filters and the frame encoder.
- **An FSM `on_entry` tool request passes through Gate 2.** The FSM
  entry path now shares `concordos._gate2.emit_tool_or_gate2_denied`
  with the saga: a tool outside `RoleComponent.allowed_tools` yields
  `tool.<name>.failed` with `error="permission_denied"` instead of a
  request.
- **`referenced_tools()` covers FSM `on_entry` tool targets**, so
  `missing_allowed_tools()` — and `AgentContractVerifier.verify_definition`
  — see every tool the agent's components can request.
- **The HTTP gateway emits the canonical request payload.** An accepted
  intent now carries `params` (ADR-036) instead of the legacy `args`,
  the authenticated `producer_principal_id` (without which Gate 1
  denies every ACL-protected tool), and the `type` discriminator that
  the event type alone loses.
- **A saga's forward tool request carries `step_name`** in its params,
  next to the `saga_id` it already carried. Tools receive it like any
  other param; the join reads it.
- **`SolutionPromoterSystem` is the only promoter** (ADR-095). It
  rebuilds the candidate from the event, redacts it (fail-closed) and
  writes it through `async upsert(candidate)` — the shape the real
  `SolutionProjector` implements. The system is now `async`, its
  `graph_pool` parameter is `projector`, and the redactor is required:
  the promoter never writes unredacted data.

- **`RoleSpec` is now `ToolPolicy`, and `AgentDefinition.persona` is
  `policy`.** The capability policy is the only thing the role carried
  that anything authorised on: `ToolPolicy` has `allowed_tools` and
  nothing else, `RoleProjection` seeds the declared policy onto every
  in-scope view instead of reading an event, and gate 2 keeps reading the
  projected `RoleComponent` (ADR-088 amendment).
- **Deriving a runtime requires an explicit scope.** `runtime()`,
  `install()` and `RoleProjection` refuse to run unscoped: an unscoped
  projection would write one agent's tool policy onto every agent in the
  dispatcher, where the last one registered silently wins.
- **A declared domain surface is enforced at derivation.** `domain_types`
  that excludes the component the agent's own FSM governs makes
  `derive_runtime` raise, so `runtime()`, `install()` and the catalog path
  fail fast. An empty surface still constrains nothing, and `StepContext`
  stays a free read.

### Deprecated
- **`kntgraph.agents.role_systems` — removed in `v0.22.0`.** The package
  predates the declarative agent model: its systems consume an intent
  event and emit a tool request directly, bypassing the agent's FSM and
  sagas. The supported path is the LLM as a `@tool_worker` named in
  `ToolPolicy.allowed_tools` and driven by saga steps.

### Fixed
- **Drain-only sagas no longer trigger new executions (`ADR-092`).**
  `WorkflowSagaConcordo` no longer attaches `SagaTriggerSystem` when
  `drain_only=True` (and `SagaTriggerSystem` guards against `drain_only`
  directly), preventing retired versions from starting new saga instances
  alongside the active version.
- **Saga projection isolation across versions and multi-saga agents.**
  `SagaProjection` now folds only batches that contain events for its own
  `saga.<name>.*` and matching `definition_version`, preventing a `v2`
  projection from overwriting a draining `v1` instance's `step_order` and
  preventing a second saga on the same `AgentDefinition` from hijacking an
  active saga's `SagaProgressComponent`.
- **An idle SSE stream no longer spins the event loop.** The
  poll-and-yield loop slept only after a read failure; an empty batch
  went straight back to the read, so a log whose read returns
  immediately (the `read` fallback, an in-memory log) never suspended
  and the connection could not be cancelled. It now sleeps between
  empty batches.
- **Two steps sharing a tool no longer read each other's completion.**
  The forward path joined on the tool name alone and returned the first
  request's completion, so step `b` recorded step `a`'s result. Both
  paths now read the completion of the step's own request.
- **A compensation tool's completion is no longer read as a forward
  step's.** While a saga is compensating, a `tool.*` event is the
  rollback's own outcome: a completion records the compensation, a
  failure or timeout routes to `compensation_failed` and the DLQ. A
  tool event arriving after the saga reached a terminal direction
  advances nothing.
- **A new saga instance starts from a clean history.**
  `saga.<name>.started` resets the step states, results and compensate
  stack, so a finished instance's steps no longer leak into the next.
- **The promoter wrote raw PII, and the documented path was broken.**
  `SolutionPromoterSystem` had no redaction gate, and the example handed
  it a `SolutionProjector` through a payload shape the projector does not
  implement (`upsert_solution(dict)`), so the first candidate raised
  `AttributeError` outside the fail-soft tuple. Both are gone with the
  unified promoter.
- **`pii_blocked` was unreachable and the `Redactor` alias lied.** The
  gate's `redact_candidate` never returned `None`, and the alias typed
  the redactor as a sync callable while every call site awaited it. The
  promoter now owns the fail-closed policy, and the alias describes an
  awaitable and is importable at runtime.
- **The non-blocking concurrency test was flaky.** It asserted wall-clock
  budgets against tools that slept 3.0s and 0.05s, so under load it
  reported a blocked agent that never existed. The tools are gated and
  the dispatcher is driven tick by tick: the invariant is interleaving,
  not elapsed time.
- **The complexity gate was red on the SSE extraction.**
  `sse_event_stream` reached CC 16 and dragged `routes.py` below its
  maintainability baseline; the module split puts every block under the
  ceiling.

- **The FSM scenario tests measured speed instead of resolution.** The
  fast-fail and interleaved scenarios in `test_fsm_concurrency_scenarios.py`
  and `test_fsm_specification_scenarios.py` asserted wall-clock budgets
  (`< 0.5s`, `>= 2.8s`, a 2s delta) against tools that slept up to 10s, so
  under load they failed without any request being left unresolved -- and
  they would not have caught a tool that never returned. The tools are now
  gated, the dispatcher is driven tick by tick, and the assertions are
  about interleaving and terminal resolution.

- **The long-poll and starvation tests measured latency instead of the
  property they exist for.** `test_returns_none_on_timeout` asserted an
  elapsed-time window and the WorkerManager probe asserted a 200ms budget
  for the fast tool; both fail under load without the code misbehaving.
  The long-poll test now drives the loop's clock and counts the reads
  (`timeout_s / poll_interval_s`); the probe gates both tools and asserts
  they are in flight concurrently, keeping its eight iterations to catch an
  intermittent serialisation. `await_terminal_event` reads the framework's
  canonical `core.clock.monotonic`, which is what makes the loop's clock
  patchable per module.

- **The retry-budget test measured the clock instead of the budget.**
  `test_retry_respects_max_total_seconds` asserted `elapsed < 3.0` against
  a storage that really slept, which fails under load without the budget
  being violated. The loop's clock and backoff sleep are now driven by the
  test, which pins the contract directly: one retry inside the budget, a
  backoff capped to the remaining time, and no backoff at all once the
  budget is spent -- a new test covers that last branch.

## [0.20.4] — 2026-12-24

### Added
- **Agent contract verifier (`AgentContractVerifier`).**
  `kntgraph.testing` now exports `AgentContractVerifier` and
  `AgentContractViolation` (ADR-088 §5, ADR-089) to verify
  policy coherence (`allowed_tools` vs. saga tools),
  `domain_types` alignment with the FSM, sub-concordo
  contracts, bundle derivation, `RoleProjection` Gate 2
  round-trips, and fleet name uniqueness.
- **Validation and tool introspection on `RoleSpec` and
  `AgentDefinition`.** Both dataclasses now validate
  non-empty identifiers, reject blank/duplicate tools,
  abstract `DomainComponent` entries, and duplicate saga
  names in `__post_init__`. `AgentDefinition` also exposes
  `referenced_tools()` and `missing_allowed_tools()`.
- **Raw configs, extensibility hooks, and archetype install
  on `AgentDefinition`.** `AgentDefinition` now accepts raw
  `FSMConfig` and `SagaConfig` instances directly alongside
  Concordos, supports `extra_systems`, `extra_projections`,
  and custom `role_projection_cls` subclasses, defaults
  `role_event_type` to `"role.assigned"`, and allows
  `install(dispatcher, *, principal=None, agent_ids=())`
  for multi-instance archetypes.

### Changed
- **Read-only properties on `RoleProjection`.** Exposes
  `spec`, `event_type`, `agent_id`, and `match_persona` as
  read-only properties matching its docstring, and cleaned
  up the obsolete `kntgraph.agents` package docstring.

### Fixed
- **Multi-agent `RoleProjection` isolation.** Installing
  multiple agents sharing `role.assigned` on the same
  `ReactiveDispatcher` previously caused the last
  `RoleProjection` to overwrite every agent's
  `RoleComponent` policy. `RoleProjection` now supports
  `agent_id` and `match_persona` scoping, and
  `AgentDefinition.install(..., principal=...)` scopes the
  derived projection to `principal.agent_id`.
- **Gate 2 enforcement in `WorkflowSagaConcordo`.** Saga
  step dispatch and compensation rollback now check
  `RoleComponent.allowed_tools` via `has_tool_access`
  before emitting `tool.<name>.requested`, emitting
  `tool.<name>.failed` with `error="permission_denied"`
  when disallowed (preserving legacy permissive behaviour
  when no `RoleComponent` is present). Updated
  `examples/30_declarative_agent_modelling.py` so its
  `allowed_tools` covers compensation tools as well.


## [0.20.3] — 2026-12-10

### Added
- **One canonical builder for tool requests.**
  `build_tool_request_event` (`kntgraph.tools`) is now the
  single producer of `tool.<name>.requested` events, with
  the ADR-036 wire shape
  `data={"tool": ..., "params": {...}}`. `ToolAwareSystem`,
  the saga (forward and compensation) and the FSM
  `on_entry` all build their requests through it, so the
  shape cannot drift between producers.
- **The saga remembers how it started.**
  `SagaProgressComponent.initial_params` carries the
  payload of `saga.<name>.started` across ticks (the
  field defaults to empty, so existing constructions keep
  working), letting later steps resolve `enrich_from`
  fields from the saga's original inputs.
- **Design gate rule `KNT-TOOL-001`.** `scripts/design_gate.py`
  fails the build when framework code emits a
  `tool.<name>.requested` event whose `data` literal has no
  `params` key — the mistake behind the fix below.

### Changed
- **`enrich_from` reads more of the agent's context.** A
  saga step now resolves each field from, in order: the
  previous step results, the trigger payload, the initial
  `saga.<name>.started` payload, the agent's
  `DomainComponent`s (JSON-serialisable attributes only) and
  the `ContinuityComponent`. Selection stays explicit — only
  the fields named in `enrich_from` reach the tool.
- **`AgentViewBuilder.with_trigger` mirrors the real fold.**
  Each call now replaces the previous string-keyed trigger
  payload and keeps the typed components, as
  `project_default` does in production. A test that relied
  on payloads accumulating across several triggers must
  declare the one it needs last.

### Fixed
- **Saga tools received no parameters.** `SagaSystem`
  emitted `tool.<name>.requested` with the parameters at
  the top level of `data`, but the `WorkerManager` reads
  them from `data["params"]` — so every tool a saga called
  ran as `invoke(**{})`, in the forward path and in the
  compensation path alike. Both now use the ADR-036
  envelope.
- **Saga steps after the first lost their context.** The
  next step was dispatched from the previous tool's
  completion event, whose payload carries neither the
  `saga_id` nor the accumulated `step_results`, so
  `enrich_from` found nothing from step two on. The saga
  now hands both, plus the initial payload, to every
  dispatch.
- **FSM `on_entry` tool requests were empty.** An
  `on_entry` that targets a `tool.<name>.requested` event
  now delivers `{"state": <target state>}` as the tool's
  parameters instead of dropping them.
- **An explicit `executor_factory` crashed the tool.**
  Registering a tool with `AsyncInProcFactory()` or
  `ProcessPoolFactory(...)` — the very remedy the
  `PoolDeprecationWarning` recommends — failed at dispatch
  with `WorkerStrategyError: ... requires '__tool_cls__'`,
  because only the default path handed the tool class to
  the factory. Both built-in factories now receive it;
  custom factories still get the params untouched.
- **The lock resolved a vulnerable `filelock`.** The `uv`
  override held `filelock` at the 4.2.x line, and that line
  carries 30 known CVEs (CVE-2026-144333..CVE-2026-144405)
  — the `audit` gate failed on every one of them. The
  override floor is now 4.3.0, the first release that clears
  the whole wave; 4.2.12 fixes only part of it.


## [0.20.2] — 2026-11-20

### Added
- **Typed reads over the tool-call slots.** `AgentView` now
  exposes the two derived tool-call slots as typed
  properties: `view.tool_requests` is a
  `Mapping[str, ToolCallRequest]` and
  `view.tool_completions` is a
  `Mapping[str, ToolCallCompletion]` (the slots of
  ADR-034). A slot that is missing, is not a mapping, or
  carries an entry with a non-`str` key or a wrong-typed
  value degrades to an empty mapping — or the entry is
  skipped — so a tampered or hand-built view cannot break
  the caller's type contract.

### Changed
- **The framework reads tool calls through the typed
  accessors.** The solution extractor and the solution
  lookup, the role systems, the saga system, the tool-call
  projection, the observability helpers (the in-flight and
  the stuck-in-queue queries), the TTL sweeper and
  `ToolAwareSystem` now go through `view.tool_requests` /
  `view.tool_completions` instead of reaching into the raw
  `components` bag — the heterogeneous ECS bag whose value
  side is the documented `Any` exception (ADR-080). The
  `dict[str, Any]` and the bare `object` escapes the raw
  access required are gone (ADR-081), and
  `InFlightTask.parameters` is typed `Mapping[str, JsonValue]`.


## [0.20.1] — 2026-11-18

### Added
- **The application chooses how GLiNER runs.** The GLiNER2
  adapters now take the model you already have:
  `GlinerIntentAdapter(model=...)`, `GlinerFieldFinder(model=...)`
  and `GlinerArgumentAdapter(..., model=...)`. With a model in
  hand, the adapter imports nothing and loads nothing — a
  remote service, an ONNX runtime, or a local `GLiNER2`. The
  contracts are public: `IntentModel` and `FieldFinderModel`
  (`kntgraph.knowledge.extraction`).

### Fixed
- **`kntgraph[gliner]` no longer sends you in circles.** The
  extra ships the *adapter*, not the inference runtime:
  `gliner2` does not depend on `torch` (it lives in the
  `local` extra of that package), so the install ended with
  `ModuleNotFoundError: No module named 'torch'` — and the
  error message pointed back at the extra. The message now
  names the missing runtime and shows the choice:
  `uv add "gliner2[local]"` for local inference, or inject
  the model you already run.
- **The GLiNER2 field finder no longer finds nothing.** The
  parser expected one match per label, but the library
  returns a *list* of matches (`{"entities": {"org": [{"text":
  ..., "confidence": ...}]}}`) — so the value never parsed and
  every lookup came back empty. The first match (the strongest
  — the library sorts by confidence) is taken now. The parser
  had no behaviour test; the shapes it accepts are pinned now.


## [0.20.0] — 2026-11-18

### Added
- **A `curl | sh` installer for the CLI.** `scripts/install.sh`
  installs `kntgraph[cli,crypto]` — the scaffolder and the
  Ed25519 dependency the `knt keys` command needs:

  ```bash
  curl -LsSf https://raw.githubusercontent.com/kinetgraph/kinetgraph/main/scripts/install.sh | sh
  ```

  It is POSIX sh (dash, ash, bash-as-sh), needs only a
  Python 3.12+ interpreter, and is user-local: it never
  touches the system Python and never needs root. With `uv` on
  the PATH it delegates to `uv tool install`; without it, it
  builds its own virtual environment and uses `pip`.

  The package is pure Python (`py3-none-any`), so there is
  **one artifact for every platform** — no OS or CPU
  detection, no binary download.

  Options: `--version <v>` pins a release, `--uninstall`
  removes the installation. `KNT_HOME`, `KNT_BIN_DIR` and
  `KNT_PYTHON` override the layout and the interpreter.

- **`knt --version`.** The CLI reports its version; the
  installer uses it to verify its own work.

### Changed
- **The `knt` CLI now scaffolds the declarative agent model
  (ADR-088).** `knt new agent <context>.<Name>` emits one
  `AgentDefinition` — persona, capability policy, role event,
  state machine, workflows, domain types — instead of the
  hand-wired `get_<agent>_systems()` / `get_<agent>_tools()`
  helpers. The declaration is **derived from the context**: the
  tool allow-list is the context's tools, the domain types are
  its components, and the two execution cycles are its
  Concordos.

  ```python
  WEATHER_AGENT = AgentDefinition(
      name="weather",
      persona=RoleSpec(
          persona="weather",
          allowed_tools=("open_meteo_api",),
      ),
      role_event_type="role.assigned",
      fsm=WeatherFSMConcordo,
      sagas=(WeatherSagaConcordo,),
      domain_types=(LocationIntent,),
  )
  ```

  The context's dispatcher installs the declaration instead of
  aggregating systems by hand:

  ```python
  WEATHER_AGENT.install(
      dispatcher,
      principal=Principal.from_agent_id(
          "weather.weather",
          level=PrincipalLevel.agent,
          key_id="local-dev",
      ),
  )
  ```

- **`knt concordo` is context-scoped, and its output is
  importable.** The commands take the bounded context as part
  of the target — `knt concordo add fsm <context>.<Name>` and
  `knt concordo new saga <context>.<Name>` — and the generated
  files land in `src/<package>/contexts/<context>/concordos/`.

  **Breaking:** the target no longer accepts a bare name; the
  old form exits with the format error. The generated
  Concordos moved from `src/<package>/concordos/` to the
  context's `concordos/` directory, and the state machine now
  imports its component from the context
  (`from ..components.<module> import <Component>`). The
  previous import path pointed at a package that did not
  exist, so the generated file did not even import.

- **The scaffolded component is a `DomainComponent`.** The
  agent's rules read a domain component by its exact class
  (ADR-088 §3.3), and the FSM's `component_type` requires a
  `DomainComponent` subclass. The generated component now
  derives from it and carries the `status` field the state
  machine advances.

- **The CLI keeps the derived files in sync.** The agent
  declaration and the context's dispatcher are rendered from
  the context's artifacts. Every `knt new` / `knt concordo`
  command regenerates them **when they are still the
  template's untouched output**; a file the user edited by
  hand is never overwritten — the CLI prints a hint and points
  at `knt upgrade apply <path> --force`.

- **The scanner reads the AST, not the filename.** A renamed
  class, a renamed tool or a renamed constant is followed
  correctly. The filename of a Concordo cannot be reversed
  into its class name (the CamelCase of
  `invoice_fsm_concordo.py` is not `InvoiceFSMConcordo`).

- **The scaffolded context has one dispatcher, and the second
  loop is explicit.** The context's `dispatcher.py` hosts
  **every** system of the context: the systems are pure
  (`(World) -> list[Event]`), so they need no isolation from
  each other, and the dispatcher runs them all once per tick
  over the same post-fold World. The framework's second loop —
  the `Runner`, which hosts the work no event triggers — is no
  longer conjured out of a filename convention: `knt new sweep
  <context>.<Name>` scaffolds a sweep explicitly, and the
  context's dispatcher grows a `build_<context>_runner()` that
  registers it.

  **Breaking:** the `with_supervisor` block of the dispatcher
  template is gone, together with the `_supervisor` filename
  heuristic behind it. A supervisor is now just another agent
  declaration, installed on the dispatcher like any other. The
  `Runner` itself stays in the framework — ADR-010, ADR-057 and
  ADR-068 depend on it.

### Fixed
- **The framework runs on Python 3.13.** The CI gate runs the
  whole suite on **both** 3.12 and 3.13, and the coverage
  baselines are frozen from the **lowest** measurement across the
  supported runtimes. A baseline frozen on a newer interpreter
  failed the older one by a fraction of a percentage point — the
  gate was red on 3.12 while it was green on the developer's
  machine.
- **`knt upgrade check` no longer reports a phantom drift.**
  The HTTP-gateway files (`consumer.py`, `core/config.py`)
  were listed as boilerplate in every project, including the
  ones the gateway was never scaffolded into.
- **The generated Concordo stub test no longer asserts a
  missing attribute.** It asserted `Concordo.version`, which
  the `Concordo` Protocol does not define.
- **The Concordos and the agent declaration no longer import
  a package that does not exist.** The state machine imported
  `<package>.components`; the components live in
  `<package>.contexts.<context>.components`.
- **Adding an artifact no longer drops the context's other
  artifacts from the derived files.** The "state before the
  new artifact" the refresh compares against did not exclude
  the sweeps, so a second sweep made the dispatcher look
  hand-edited and it was never regenerated.


## [0.19.1] — 2026-11-17

### Fixed
- **The CLI works with the `[cli]` extra alone.** The `keys`
  command imported `cryptography` at the top of its module.
  `cryptography` belongs to the `[crypto]` extra, and the CLI
  is installable with the `[cli]` extra alone — so the import
  broke **every** `knt` command with a
  `ModuleNotFoundError`, including the ones that never touch a
  key. The import is now deferred into the command, and the
  failure names the extra to install.

## [0.19.0] — 2026-11-08

### Added
- **The declarative agent model (ADR-088).** `kntgraph.agents` now
  provides `RoleSpec`, `AgentDefinition`, `AgentBundle` and
  `RoleProjection`. The developer fills one frozen dataclass — its
  persona, its capability policy, its FSM, its sagas and the domain
  types its rules read — and the framework derives the installable
  runtime from it. The bundle repeats no field of the declaration,
  so the two cannot disagree, and it satisfies the `Concordo`
  Protocol (ADR-069 §3.2), so the catalog path still works.

  ```python
  definition = AgentDefinition(
      name="order-fulfilment",
      persona=RoleSpec(
          persona="fulfilment",
          allowed_tools=("reserve_inventory", "charge_payment"),
      ),
      role_event_type="role.assigned",
      fsm=BusinessFSMConcordo(config=ORDER_FSM),
      sagas=(WorkflowSagaConcordo(config=ORDER_SAGA),),
  )
  definition.install(dispatcher, principal=principal)
  ```

- **`RoleProjection` — the framework's role materialisation.** The
  agent's `RoleComponent` is now projected from the role event
  stream by the framework, replacing the per-vertical pattern in
  which each application defined its own component subclass and its
  own `@domain_component` registration. The capability policy comes
  from `RoleSpec.allowed_tools` and never from the event: dropping
  it would silently disable gate 2 of the three-gate model, because
  `has_tool_access` is permissive when no role is installed.

- **The architectural harness (ADR-089, levels 3 and 4).**
  `tests/architecture/` holds one check per architectural rule, and
  `docs/tasks/` holds execution plans whose Definition of Done is
  verifiable — every item carries an executable command. The
  inventory of the known debt lives in `.debt-baseline.json` and is
  queried with `uv run python scripts/debt.py <file>`; the
  fix-on-touch and migrate-on-touch policies are in
  `.agents/rules/`. See `.agents/skills/kntgraph-harness/SKILL.md`.

- **A canonical `StepContext` builder.** `build_step_context` in
  `kntgraph.concordos` is the single construction path for the
  carrier every `Specification` evaluates against. The FSM guard,
  the Saga `skip_when`, the Saga `proceed_when` and the Saga
  `compensate_when` now read the same memory tiers and the same
  domain components, so a Specification written for one execution
  cycle works unchanged in the other. Closes `DEBT.md` §2.42.

- **`StepContext.session`.** The carrier now exposes the active
  dialogue tier alongside `continuity` and `profile` (ADR-042).
  A Specification could previously not read the session at all.

- **`StepContext.get_component(MyComponent)`.** Domain components
  are addressed by their concrete class. The old single
  `domain` field resolved through the `DomainComponent`
  superclass and therefore returned an arbitrary component when
  the agent carried several.

### Changed
- **The mini-language lost the `agent.<field>` scope and the
  `domain_state_is` built-in.** A bundle expression cannot name a
  Python class, so it had no way to resolve a domain component
  unambiguously. The mini-language is in DEV status (ADR-073
  §4.4); a typed domain scope is future work. The Python API
  keeps full access through `ctx.get_component`.

- **`MappingProxyType` is banned across the codebase and the ban
  is enforced.** Rule `KNT-TYPE-004` in the design gate
  (ADR-089) fails the build on any use of the name. The rule
  binds the verticals too: the wrapper breaks pickling of the ECS
  components that carry such mappings. The last production use —
  a class-level regex table in `knowledge/extraction/argument/` —
  became a `ClassVar[Mapping[str, str]]` holding a plain dict
  (ADR-079 §6.2 / §6.5).

### Fixed
- **A Saga `skip_when` and a Saga `compensate_when` saw an empty
  carrier.** Both paths built the `StepContext` with `None` for
  every memory tier and for the domain component, so a
  Specification that checked the agent's profile or its domain
  state always evaluated against nothing.

- **`AgentView.get_component` no longer returns an arbitrary
  component.** The fallback matched by `isinstance`, so asking for
  a base class returned whichever component the bag held first — a
  result that depended on the bag's insertion order, against the
  `World = fold(events)` invariant. The match is now by exact class,
  so a base type never resolves to a subclass. `FSMConfig` also
  rejects `component_type=DomainComponent`, which would otherwise
  leave the FSM silently stopped.


## [0.18.2] — 2026-11-05

### Notes
- **Same code as `0.18.1`; the release notes live there.** The two
  versions were cut from the same commit and differ only in
  `CHANGELOG.md` and `README.md`. `0.18.1` reached PyPI first; this
  version is the one the README badge points at.

## [0.18.1] — 2026-11-05

### Added
- **The architecture fitness harness (ADR-089).** The project
  documents its architectural standards as *skills* — prose
  guidance that an agent loads on demand. Advisory rules drift:
  a model that reads only the file it is editing never sees the
  invariant it is about to break. The harness turns those rules
  into a deterministic gate that runs on every commit.

  Two enforcement pillars ship:

  - `scripts/design_gate.py` — a static boundary linter over
    the source tree. It rejects a framework package importing
    from a vertical (`src/kntgraph/core` → `src/kntgraph/agents`,
    the ADR-042 line), a third-party client SDK escaping
    `infra/adapters` (ADR-047 / ADR-077), a `TypedDict` in
    framework code where a frozen dataclass belongs (ADR-079),
    and a `dict[str, Any]` annotation on a wire event payload
    (ADR-067 / ADR-079). Each violation names the rule, the
    file and line, and the ADR that fixes it, so the failure
    message is the correction.

  - `kntgraph.testing.concordo_harness` — contract verifiers
    for the three Concordos. `FSMContractVerifier` walks the
    transition graph for reachability and dead ends, asserts
    the fold stays pure, and checks the zero-token governance
    rule. `SagaContractVerifier` checks step uniqueness and
    context dependencies, then exercises LIFO compensation.
    `AdapterContractVerifier` asserts a storage adapter
    translates a third-party exception into `Result.err` and
    lets `asyncio.CancelledError` propagate rather than
    swallowing it (ADR-047 / ADR-077).

  The gate is wired into `scripts/ci.py` as the `design` step,
  ahead of lint. A violation fails the build with a
  machine-actionable message instead of reaching review.

- **`kntgraph.testing` contract verifiers are part of the
  public API.** The harness is exported from
  `kntgraph.testing` with an explicit `__all__`, so a
  downstream project can assert its own FSMs and Sagas against
  the same contracts the framework holds itself to.

- **The declarative agent definition (ADR-088).**
  The ADR lands; the implementation is not in this release. It
  introduces `AgentDefinition` — a frozen dataclass in the
  `agents` vertical that declares an agent's persona, FSM, sagas,
  and domain surface in one place. The framework derives an
  ephemeral `AgentBundle` from it and installs the bundle's
  systems and projections on the dispatcher.

  The `AgentDefinition` is the only developer-facing object: it
  carries no runtime credential (`Principal` is passed to
  `install()`) and no derived state, so a future serialisation
  format can attach to the model layer without redesigning the
  abstraction. The dispatcher stays unaware of agents; agent
  knowledge lives in the composition layer.

  The unified `StepContext` construction that the earlier draft
  bundled into this ADR is tracked as technical debt in
  `DEBT.md` §2.42: the carrier is built in five places with
  differing content, and two Saga paths pass `domain`,
  `continuity` and `profile` as `None`.

### Fixed
- **The retry backoff uses the non-deprecated `tenacity` API.**
  `wait_exponential_jitter(initial=...)` is deprecated in favour of
  `multiplier=...`; the two are equivalent (`initial=X` sets
  `multiplier=X`), so the backoff schedule is unchanged. The
  deprecation warning was failing the suite, which turns warnings
  into errors. The `tenacity` floor moves to `>=9.2.1`, the first
  release on PyPI that accepts `multiplier=...`.

  The retry docstrings now state the schedule correctly: the delay
  before attempt *n* is `base_delay * 2**(n-1)` **plus** a random
  number in [0, 1] second, capped at `max_delay`. The jitter is
  added to the computed delay, not a fraction of it.

### Notes
- **This section documents `0.18.1` and `0.18.2`, which ship the
  same code.** The release workflow cut the `v0.18.1` tag and the
  publish workflow uploaded that tag to PyPI, but the GitHub
  Release was never opened for it: the workflow's push of the
  release commit to `main` was rejected by branch protection, and
  the run aborted before the release step. A later run then bumped
  the version to `0.18.2` and cut that tag. The two tags differ
  only in `CHANGELOG.md` and `README.md`; `git diff v0.18.1 v0.18.2
  -- src/ tests/ scripts/` is empty.

  Both versions are therefore the same release. The notes live
  here, under the earlier number, because that is where the
  release's content was recorded; `0.18.2` is the version the
  README badge points at.


## [0.18.0] — 2026-10-26

### Changed
- **The reaper derives the tool's deadline instead of reading a
  published one (ADR-085 §3.2, issue #83).** A tool's latency
  budget belongs to the tool, and the `WorkerManager` is the
  component that knows the tools. The reaper — which runs inside
  the manager — therefore derives the deadline directly:

  ```
  requested_at + timeout − now
  ```

  `requested_at` is the request event's own `timestamp`, which
  travels in the queued payload. This is the same pattern the
  reaper already used for `idempotent`: a declared property read
  straight off the registered tool.

  **Why.** The previous design had the router write a
  pre-computed `ttl_remaining` into the request, and the two
  halves were never joined — no production code called
  `ToolRouter.publish_timeouts()`, so a declared `timeout_seconds`
  was recorded and then **silently ignored**. Every operator had to
  write their own wiring helper, and a tool slower than the global
  `reaper_idle_time` (300 s) was reclaimed **while it still ran** —
  the same request executing twice, in parallel. That is the exact
  failure ADR-085 exists to prevent.

  Deriving the deadline removes the missing link: there is nothing
  to publish, so there is no wiring to get wrong. It also removes
  two defects the pre-computed TTL had — the value went stale while
  the request waited in the queue, and it spread the decision about
  execution time into the router, the lower-level component that
  only writes a request to a queue.

  ```python
  @tool_worker(name="document_parser", timeout_seconds=900)
  class DocumentParser:
      async def invoke(self, *, idempotency_key: str) -> Result[dict, ToolError]: ...
      async def invoke(self, *, idempotency_key: str) -> Result[dict, ToolError]:
          ...
  ```

  The tool declares its budget; the framework applies it. No wiring.

### Removed
- **`ToolRouter.publish_timeouts()`** — the router is blind to
  execution time. It writes the request to the queue and nothing
  else. Use the tool's own `timeout_seconds` declaration.
- **`ToolRouter(tool_ttls=...)`** — the dispatcher's per-tool TTL
  no longer reaches the queue. The tool's declared budget is the
  authority; the reaper's global `reaper_idle_time` remains the
  fallback for a tool that declares none.


## [0.17.1] — 2026-10-26

### Fixed
- **The reaper no longer reclaims a tool that is still running
  (ADR-085).** `XAUTOCLAIM`'s `min_idle_time` counts from the last
  delivery, and a message being processed is in the PEL without an
  `XACK` — so a tool slower than the global `reaper_idle_time` (300 s)
  was reclaimed **while it still ran**, and the same request executed
  twice, in parallel. Verified against a live Redis: `XAUTOCLAIM`
  reclaimed a message whose tool had 10 s left to run.

  - **The reclaim threshold is per message.** The request carries
    its remaining TTL, so a slow tool is not reclaimed early.
    `reaper_idle_time` is the fallback for a payload with no TTL.
    `XAUTOCLAIM` takes one `min_idle_time` per batch, but the TTL
    lives in the payload — which only returns *with* the claim. The
    reaper therefore reads the PEL (`XPENDING`) for the idle time
    and the stream (`XRANGE`) for the payload, then claims each
    message individually. A batch claim would take ownership of
    messages that are not ready to be reclaimed.

  - **The tool owns its timeout.** `@tool_worker(timeout_seconds=)`
    declares it, `WorkerManager.register()` publishes it, and the
    router writes it into the request. The declaration lives with
    the tool that has the latency, instead of being split between
    the tool and the dispatcher's `ToolCallTTL.per_tool_ttls` —
    where a divergence re-opened the duplicate execution.

  - **A non-idempotent tool is never re-executed.** The reaper
    resolves such a request with a failure instead; ADR-075 §3.5
    promised this for the sweeper and the reaper never had it.

  - **The TTL sweeper now takes its fallback from
    `core.clock.utcnow()`** instead of calling `datetime.now()`
    directly, so the framework has one wall-clock source.

- **The TTL sweeper's failure event carries a stable identity
  (ADR-087).** The emitted event's `data` carried `swept_at` — the
  wall-clock time of *that* sweep — and the `event_id` is derived
  from the `data`. Every tick therefore minted a **new** `event_id`
  for the **same** expired request, and the EventLog — which dedupes
  on `event_id` — could not collapse them. Measured in production:
  three `tool.<name>.failed` events with the same
  `request_event_id` and three different `event_id`s, repeated in
  two agents.

  The `event_id` is now derived from the request's **stable**
  properties only; `swept_at` stays in the payload (it is useful
  audit information) and is excluded from the identity. The
  invariant is restored: one expired request produces exactly one
  failure event, regardless of how many ticks observed it, how many
  dispatcher processes ran, or how many times the process restarted.

  The generalisable rule: **a derived identity must be a function
  of the thing it identifies, not of the observation.**

- **The tool-queue dedup no longer depends on a value the re-emit
  changes (ADR-083, ADR-085 §1.5).** The queue-boundary dedup
  (`ToolRouter(dedup=True)`) collapses a repeated `XADD` of the
  same event. It cannot help a re-emitter whose `event_id` changes
  — and the framework's own role systems were such a re-emitter:
  they passed only `causation_id`, which is auto-referential (the
  request overwrites `last_event_id`, so the next request's cause
  is the previous request). The `idempotency_key` mode of
  `generate_deterministic_event_id` — which excludes the
  `causation_id` from the hash — was available and unconnected.

  The ADR-083 premise is corrected: the replays in the backoffice
  incident of 2026-10-14 carried the **same** `event_id` (the
  re-emitter passed a stable `idempotency_key`), which is why the
  dedup did resolve that backlog.

### Added
- **`@tool_worker(timeout_seconds=...)` and
  `@tool_worker(idempotent=...)`.** `timeout_seconds` is the tool's
  own latency budget: the declared value travels with the request,
  so the reaper reclaims it on that threshold rather than the
  global `reaper_idle_time`. `idempotent` declares whether
  re-invoking the tool is safe; a non-idempotent tool is resolved
  with a failure rather than re-run. Both are additive, with
  defaults that preserve today's behaviour.

- **`WorkerManager.published_timeouts()` and
  `WorkerManager.published_timeout_for()`.** The tool's declared
  timeout, held by the manager that registered the tool. The reaper
  reads it to decide when a pending request may be reclaimed.

  `ToolRouter.publish_timeouts()` was the first cut of this wiring
  and is gone — see the issue-83 change below.

### Documentation
- **ADR-085** — the request-identity and reaper-deadline record
  (retrofit for the three changes that shipped in `8d1fba2`).
- **ADR-086** — the domain-declared retry contract (`try_again` /
  `attempt`), formalising the `idempotency_key` + `attempt` shape a
  vertical already uses.
- **ADR-087** — the TTL sweeper's stable failure identity.


## [0.17.0] — 2026-10-24

### Changed
- **ADR-084 ratified — one Redis connection pool per process,
  owned by the caller.** This is a **breaking change** for any
  caller that builds a Redis-backed component without passing
  `client=`.

  - **`RedisPool.aclose()` now closes the pool it built.**
    redis-py only closes the connection pool when the *client*
    owns it, and `from_settings` passes the pool explicitly — so
    `client.aclose()` left the pool open. The connections leaked
    for the life of the process. Measured against a live Redis:
    the server still reported the same connected-client count
    after `aclose()`.

  - **`create_*` factories require `client=`.** Calling one
    without it now raises `RedisClientRequiredError` instead of
    silently building a pool the caller cannot reach. Before,
    three factories meant three connection pools for one Redis
    (3 × `redis_max_connections` potential sockets), none of
    which could be closed. Migration:

    ```python
    # before
    log = create_event_log_storage(settings)

    # after — one pool, shared, closed by the caller
    pool = create_redis_pool(settings)
    log = create_event_log_storage(settings, client=pool.client)
    # ... at shutdown:
    await pool.aclose()
    ```

  - **`close_transport()` closes the sockets, not the pool.**
    `client.aclose()` releases the connection *object* back to
    the pool **without closing its socket**, so the next command
    reused the same (possibly half-open) TCP — the ADR-082
    "force the next op to reconnect" promise was not kept.
    `pool.disconnect()` closes the socket and leaves the pool
    usable, so a sibling adapter no longer loses its transport.

  - **Pool saturation is no longer a transport failure.**
    `MaxConnectionsError` inherits from redis-py's
    `ConnectionError`, so the consumer loop treated a saturated
    pool as a broken transport and tore the pool down — every
    sibling consumer lost its socket and raised the same error.
    A momentary burst became a reconnect storm. Saturation now
    backs off (0.25 s, doubling to a 2 s ceiling) and logs
    `worker.pool_saturated`; the pool is left alone.

  - **New documentation** —
    `docs/redis_connection_lifecycle.md` covers the ownership
    rule, the `KNT_REDIS_MAX_CONNECTIONS` sizing rule, and the
    shutdown path.

- **ADR-078 ratified — the `WorkerManager` no longer creates an
  internal `ProcessPoolExecutor` implicitly.** This is a
  **breaking change** for any tool with a sync `invoke`.

  - **A tool must now declare how it runs.** `register()` raises
    `WorkerStrategyError` for a sync tool with no
    `executor_factory`. The `__tool_worker_cpu_bound__` marker
    no longer exempts it — the previous gate was a no-op,
    because `is_cpu_bound` classified *every* sync `invoke` as
    cpu-bound, so the marker always reached the implicit pool
    instead of raising. Migration:

    ```python
    # before
    manager.register(DoclingTool)

    # after — own the pool
    pool = ProcessPoolExecutor(
        max_workers=1, mp_context=multiprocessing.get_context("spawn")
    )
    manager.register(DoclingTool, executor_factory=ProcessPoolFactory(pool, concurrency=1))
    ```

    Async tools are unaffected: `AsyncInProcFactory` remains the
    default and needs no factory.

  - **`legacy_pool=True` on `WorkerManager(...)`** restores the
    previous behaviour for one more minor and emits a single
    `PoolDeprecationWarning` at boot. It is removed in v0.19
    with the pool. It also exempts a sync tool from the
    registration gate, so an unmigrated caller keeps working:
    `register(SyncTool)` succeeds when the flag is set, the
    pool opens in `start()`, and dispatch reaches it through
    `default_factory_for(tool_cls, pool=...)`.

  - **`max_pool_workers` no longer creates a pool**, only sizes
    one when `legacy_pool=True`.

  - **`_invoke_tool_sync` honours both `invoke` shapes.** The
    boundary ran every tool through
    `loop.run_until_complete(tool.invoke(...))`, which raises
    `TypeError: An asyncio.Future, a coroutine or an awaitable is
    required` for a **sync** `def invoke` — the exact shape
    `ProcessPoolFactory` and the legacy pool exist to run. It now
    branches on the declared shape: a sync `invoke` is called
    directly (no loop to drive — being in a worker process is
    the point), an `async def invoke` is still driven on a fresh
    loop. The branch reads `inspect.iscoroutinefunction` rather
    than inspecting the returned value, so an `async def
    invoke` is never materialised outside the loop.

  - **The legacy dispatch branch is deleted.** `_dispatch.py` no
    longer routes cpu-bound tools through
    `run_in_executor(self._pool, ...)`; with no implicit pool
    that call would have silently fallen back to the event loop's
    default *thread* executor, stalling the Manager's loop on a
    blocking tool. This also required correcting §4.4 of the ADR,
    which gated the pool on `max_pool_workers is None` — the
    default value, whose documented meaning is "size the pool".

  - **`is_cpu_bound` removed** (last production caller gone)
    rather than kept as a shim.

  - **`default_factory_for(tool_cls, *, pool=None)`** now takes
    the caller's pool.

  - **`PoolDeprecationWarning` for auto-promoted async tools now
    fires once per (tool, process)** rather than once per factory
    instance; the default path built a fresh factory per
    dispatch, so it warned on every single message.

  - **Tools that crash their own process must declare a pool.**
    A tool calling `os._exit`, `sys.exit`, `SIGKILL`, or hitting
    a native segfault used to kill a pool worker while the
    Manager survived and the reaper recovered the message. Under
    `AsyncInProcFactory` it runs on the Manager's event loop, so
    the crash takes down the Manager: no consume loop, no
    reaper, no `XAUTOCLAIM`, and the pending message is never
    recovered. Such tools must register a `ProcessPoolFactory`.

### Added
- **ADR-082 — Redis transport defense-in-depth.** Closes
  the loop on the 2026-10-07 post-mortem
  (`soldi/backoffice/docs/ADRs/adr-013-fork-kntgraph-para-correcoes-de-oom.md`):
  the three residual transport-resilience mechanisms the
  backoffice has been maintaining in
  `soldi/backoffice/src/backoffice/infra/resilience_patch.py:1-227`
  ship as framework defaults. The `resilience_patch.py`
  monkey-patch can be deleted in the backoffice's next
  minor.

  - `infra/redis/_transport.py` (NEW, 70 L): the single
    source of truth for transport-class detection —
    `is_transport_error(e)` predicate (class-based, no
    substring matching) and the `TRANSPORT_ERRORS` tuple
    re-used by the consumer `except` clauses. Covers
    `redis.exceptions.ConnectionError` / `TimeoutError` /
    `BusyLoadingError`, builtin `ConnectionError` /
    `TimeoutError` / `OSError`, and `RuntimeError` (the
    `redis-py` "Transport is closed" pattern the
    post-mortem identified).
  - `infra/redis/_event_log/_adapter.py`: NEW
    `EventLogStorage.close_transport()` Protocol method;
    `RedisEventLogAdapter.close_transport()` is a
    best-effort `aclose()` with the same transport-
    exception swallow as `RedisPool.aclose`
    (`infra/redis/_pool.py:111-129`). `EventLog`
    forwards (`stream/event_log/store.py`). No more
    `getattr(self._log, "_redis")` reach-through in the
    dispatcher — the framework's own anti-pattern
    (`stream/event_log/store.py:373, 389, 392`).
  - `infra/config/_redis.py`: NEW
    `redis_health_check_interval: float = 15.0` setting
    (env `KNT_REDIS_HEALTH_CHECK_INTERVAL`; set to `0`
    to disable byte-for-byte the redis-py default).
    Wired in `infra/redis/_pool.py` via
    `health_check_interval=settings.redis_health_check_interval`.
    Stays below typical NAT idle timeouts (60 s for AWS
    NAT Gateway, 120 s for most on-prem firewalls).
  - `tools/_message_handlers.py`: NEW canonical name
    `reconnect_redis_after_transport_error(redis: RedisLike)`
    (parameter tightened from `Any` to the typed
    `RedisLike` Protocol — `kntgraph-type-discipline`
    ratchet). The old `reconnect_redis_after_runtime_error`
    is now a one-line wrapper emitting
    `DeprecationWarning(stacklevel=2)` with the **v0.19**
    removal target in the message. `WorkerManager`
    gained `_reconnect_after_transport_error` (internal;
    no deprecation wrapper — the old method is renamed
    directly). `WorkerManager._consume_loop` switched
    from `isinstance(e, RuntimeError)` to
    `is_transport_error(e)` — the wider transport-class
    catch replaces the pre-`fe6ba89` exception-class
    coverage that the post-mortem flagged as
    insufficient.
  - `runner/reactive.py`: `_wake_once` narrows
    `except Exception` + `# noqa: BLE001` to
    `except TRANSPORT_ERRORS as e:` (the same tuple as
    the predicate). On the failure path, calls
    `await self._log.close_transport()` before the
    fallback dispatch so the next `_log.subscribe`
    reconnects instead of reusing the broken client
    (the 30-60 s latency spike the patch was working
    around). Application-class exceptions (e.g.
    `ValueError`) now propagate to the outer `_loop()`
    where they are logged + backed off — strictly
    better than the prior catch-all.
  - 27 new unit tests across
    `tests/unit/infra/redis/test_transport.py` (5),
    `tests/unit/infra/redis/test_pool.py` (3),
    `tests/unit/tools/test_message_handlers.py` (4),
    `tests/unit/tools/test_manager.py` (5),
    `tests/unit/stream/event_log/test_event_log_refactor.py`
    (1 forwarder test), and
    `tests/unit/runner/test_reactive_wake_up.py` (3).
    Pin the new transport-class tuple, the deprecation
    warning, the wider catch in `_consume_loop`, the
    `EventLog.close_transport` Protocol method, the
    narrow catch in `_wake_once`, and the
    `redis_health_check_interval` knob.

  Deprecations: `reconnect_redis_after_runtime_error`
  is deprecated in favour of
  `reconnect_redis_after_transport_error`; removal in
  v0.19 (per `kntgraph-deprecation-policy` §2.1). The
  removal target is documented in the `DeprecationWarning`
  message and committed to this changelog.

  Backwards compatible: `KNT_REDIS_HEALTH_CHECK_INTERVAL=0`
  opts out of the health check byte-for-byte; the wider
  catch covers strictly more than the pre-ADR-082 code;
  the deprecation wrapper is a no-op for callers that
  haven't updated yet.

  Follow-up (out of this release): `git rm` of
  `soldi/backoffice/src/backoffice/infra/resilience_patch.py`
  and the `apply_resilience_patches()` call site in
  the backoffice repo, gated on this ADR shipping.

- **ADR-078 v0.18.0 step 1 ships (the default switch).**
  ``WorkerManager._dispatch_to_tool`` now uses
  ``default_factory_for(tool_cls)`` as the fallback for
  async tools (selects ``AsyncInProcFactory``) instead of
  calling the tool's ``invoke`` directly. Sync tools
  without a registered ``executor_factory`` raise
  ``WorkerStrategyError`` at ``register()`` time. The
  ``max_pool_workers`` kwarg and the ``__tool_worker_cpu_bound__``
  marker are deprecated; the public symbols stay through
  v0.18 and are removed in v0.19. See
  ``docs/tool_execution.md`` for the migration recipe and
  the
  three-strategy decision tree (factory / pool / async).

### Fixed
- **ADR-076 auth-adapter prefix plumbing (closes
  DEBT §2.35 follow-up #2):** `RedisAPIKeyStorage`
  now accepts the `key_prefix=` field and composes
  every `knt:api:keys:<digest>` binding key with
  the operator-set `KNT_REDIS_KEY_PREFIX`. Two
  services sharing one Redis with different
  prefixes no longer cross-talk at the auth
  binding table (the gap that v0.16.1 left open
  in the auth layer).

  - `RedisAPIKeyStorage` is now a `frozen=True`
    dataclass with a `key_prefix` field validated
    at construction via `validate_prefix` (the
    same fail-fast pattern every other adapter
    uses). The module-level `storage_key(prefix,
    digest)` helper is the canonical composition
    point (used by the migration script and
    external code); the storage instance has the
    same logic via `RedisAPIKeyStorage.storage_key`.
  - `RedisAPIKeyVerifier.from_redis(client, *,
    key_prefix="")` accepts the prefix and
    threads it through to the underlying storage.
  - New `create_api_key_storage(settings=...)`
    factory in `infra/redis/_factory.py` (uses the
    shared `_resolve_key_prefix` helper).
  - CLI scaffold (`main.py.jinja`) reads
    `fresh_settings().redis_key_prefix` once and
    threads it through every constructor.
  - 17 new unit tests in
    `tests/unit/infra/redis/_auth/test_auth_prefix.py`
    (the module-level `storage_key` helper, the
    storage instance `storage_key` method, the
    factory, and the verifier `from_redis`).
  - 2 new integration tests in
    `tests/integration/infra/test_redis_prefix.py`
    (`TestAPIKeyStorageKeyPrefix`) cover the
    end-to-end isolation between two services
    sharing one Redis with different prefixes.
  - Zero behaviour change for single-service
    deploys (`key_prefix=""` default is
    byte-for-byte identical to pre-v0.16.0).
- **ADR-076 world-checkpoint prefix plumbing (closes
  the DEBT §2.35 follow-up that v0.16.1 left open in
  the world-checkpoint layer):** `RedisWorldCheckpointStorage`
  now accepts the `key_prefix=` field and composes
  every `knt:world:<agent_id>` checkpoint and
  `knt:world-cursor:<agent_id>` cursor key with the
  operator-set `KNT_REDIS_KEY_PREFIX`. Two services
  sharing one Redis with different prefixes no longer
  cross-talk at the world-checkpoint layer.

  - `RedisWorldCheckpointStorage.__init__` gains a
    keyword-only `key_prefix=""` parameter;
    `validate_prefix` runs at construction (the same
    fail-fast pattern every other adapter uses).
  - Module-level `storage_key(prefix, agent_id)` and
    `cursor_key(prefix, agent_id)` helpers now accept
    the prefix as the first positional arg and
    compose via `namespaced`. Both retain the
    backward-compatible single-arg form:
    `storage_key(agent_id)` returns the unprefixed
    legacy key (was: `f"knt:world:{agent_id}"`).
  - Storage instance gains `storage_key(agent_id)`
    and `cursor_key(agent_id)` methods that thread
    `self.key_prefix` through to the helpers, so every
    `load` / `load_cursor` / `save` / `discard` call
    hits the namespaced Redis key (was: three direct
    `storage_key(...)` / `cursor_key(...)` literals).
  - `ReactiveDispatcher.__init__` (the default-`redis`
    path that constructs `IncrementalWorldStore`
    from `RedisWorldCheckpointStorage`) now passes
    `key_prefix=key_prefix` to the storage so the
    dispatcher honours `KNT_REDIS_KEY_PREFIX` for
    checkpoints out-of-the-box.
  - 10 new unit tests in
    `tests/unit/infra/redis/test_world_checkpoint_prefix.py`:
    3 helper tests for the module-level
    `storage_key` / `cursor_key` composition (empty
    prefix, trailing colon, single-arg backward
    compat), 6 tests for the storage instance
    (construction validation, instance methods, and
    the namespaced `load` / `load_cursor` / `save` /
    `discard` paths), and 1 test asserting the
    dispatcher's default world-store wiring threads
    the prefix through.
  - Existing tests in
    `tests/unit/runner/test_reactive_wake_up.py`
    updated to thread `key_prefix="test_wakeup:"`
    through the dispatcher and storage, asserting
    the namespaced keys are used end-to-end (the
    cursor-key-split and wake-up-loop suites).
  - Zero behaviour change for single-service
    deploys (`key_prefix=""` default is
    byte-for-byte identical to pre-v0.16.0).

### Added
- **ADR-077 -- Centralised Redis exception translation.**
  Every storage adapter in `src/kntgraph/infra/redis/`
  now routes its third-party Redis surface through
  two helpers in the new module
  `src/kntgraph/infra/redis/_translation.py`:

  - ``translate_redis_call(op, *, op_name, error_cls,
    key=None, **log_ctx) -> Result[T, E]`` — the
    main entry; awaits the Redis operation, logs
    failures, returns ``Err(error_cls(...))`` on the
    third-party transport surface.
  - ``translate_redis_call_fall_back(op, *,
    op_name, fallback, key=None, **log_ctx) -> T |
    fallback`` — the fail-open variant; returns the
    ``fallback`` instead of ``Err``. The Solution
    tier's read-side uses this (per ADR-049 §2.1.3
    "read fails open, write fails closed").

  The catch list lives in **one** place
  (``_translation.py`` lines 73-79). The 13 ``except
  Exception`` blocks that were scattered across the
  memory tiers, checkpoint, world-checkpoint, and
  DLQ adapters are gone -- each ``try/except`` is
  replaced with a single ``result = await
  translate_redis_call(...)`` followed by an
  ``is_err()`` check. New exception categories
  (e.g. when ``redis-py`` releases) are added in
  one place, not 13. ``asyncio.CancelledError`` is
  documented as guaranteed to propagate (per
  ADR-077 §2.5); the helper does not catch
  ``BaseException``. 21 unit tests pin the contract
  in ``tests/unit/infra/redis/test_translation.py``:
  the catch list, the fail-open variant, the
  ``CancelledError`` propagation guarantee, the
  constructor-introspection path
  (``SolutionStoreError`` does not accept ``key=``;
  the helper drops it), and the structured log
  payload.

- **Framework-canonical homes for the audit's
  "framework→vertical leak" findings.** The
  three types that the runner / infra-graph layers
  imported from the verticals (Audit Prioridade 1)
  were relocated to the framework; the verticals
  re-export for back-compat:

  - ``CachedSolution`` is now in
    ``src/kntgraph/core/components/solution.py`` (a
    new module). The Redis Solution store
    (``infra/redis/_memory/_solution.py``) imports
    from the canonical home; the vertical
    (``agents/memory/solution_lookup.py``)
    re-exports. The wire-format docstring on the
    new class documents the ``result`` field as the
    framework's ``Mapping[str, JsonValue]`` shape
    (AGENTS.md §1.1).
  - ``DLQAdapter`` Protocol + ``DLQReason`` enum +
    ``DeadLetterEvent`` dataclass (with the wire
    codec) are now in
    ``src/kntgraph/runner/_dlq_protocol.py`` (a
    new module). The runner's ``tool_call_ttl_sweeper``
    and ``_observability`` import from the canonical
    home; the vertical
    (``events/dlq/values.py``) re-exports for the
    existing ``from kntgraph.events.dlq.values
    import DeadLetterEvent`` callers.
  - ``GraphAdapter`` Protocol + ``GraphError`` class
    + ``GraphQueryResult`` dataclass are now in
    ``src/kntgraph/infra/graph/_protocol.py`` (a
    new module). The graph adapter, pool, and
    lite-pool import from the canonical home; the
    vertical (``knowledge/graph/_protocol.py``)
    re-exports.

- **Typed fold states for the memory projection.**
  ``src/kntgraph/core/world/_fold_state.py`` (a
  new module) defines three frozen dataclasses
  that replace the 9 ``dict[str, Any]`` fold-state
  sites in
  ``src/kntgraph/core/world/projection_memory.py``
  (Audit Prioridade 4):

  - ``SessionFoldState`` (8 fields: ``session_id``,
    ``messages``, ``context``, ``started_at``,
    ``ended_at``, ``user_id``, ``tenant_id``,
    ``intent_event_id``).
  - ``ProfileFoldState`` (6 fields: ``preferences``,
    ``tier``, ``created_at``, ``updated_at``,
    ``tenant_id``, ``user_id``).
  - ``ContinuityFoldState`` (8 fields: ``last_tools``,
    ``last_entities``, ``last_categories``,
    ``created_at``, ``updated_at``, ``cleared_at``,
    ``tenant_id``, ``user_id``).

  Each handler returns a *new* fold state via
  ``dataclasses.replace``; the fold is a chain of
  ``replace`` calls (immutable, frozen). The
  ``_build_*_component`` builders accept the typed
  state directly, and the per-event handler tables
  (``_SESSION_HANDLERS`` etc.) are typed
  ``dict[str, Callable[[Event, FoldState],
  FoldState]]``. Tests: 30 new scenarios in
  ``tests/unit/core/test_projection_memory.py``
  (the existing suite was extended; no test was
  removed). ``projection.py`` keeps the
  ``dict[Any, Any]`` for the ECS components bag
  (the audit's intentional exception -- per
  ``core/components/memory.py`` §78 the components
  bag is heterogeneous and ``Mapping[str, Any]`` is
  the correct shape).

- **SagaState typed fold.** The same pattern
  applied to the Concordos saga fold:
  ``src/kntgraph/concordos/saga/_state.py`` now
  has a ``SagaState`` frozen dataclass (9 fields)
  replacing the previous bare ``dict[str, Any]``.
  The 17 ``dict[str, Any]`` references in the
  per-event handlers and the ``_HANDLERS`` table
  are now typed. The fold's ``_init_state``,
  ``_apply_step_snapshot``, and the per-event
  handlers (``_on_started``, ``_on_step_started``
  etc.) all use ``replace(state, ...)``; the
  ``_build_component`` builder accepts the typed
  state. Tests: 0 changes (the existing 253
  ``tests/unit/concordos/`` tests pass unchanged --
  the fold's wire shape is preserved).

- **JsonValue discipline in the wire codec.**
  ``src/kntgraph/stream/event_log/codec.py`` now
  uses ``Mapping[str, JsonValue]`` (instead of
  ``dict[str, Any]``) for both
  ``event_to_redis`` (return type) and
  ``parse_event`` (the ``mdata`` parameter). The
  internal ``s()`` helper accepts both ``str`` and
  ``bytes`` keys (the codec supports both
  ``decode_responses=True`` and ``False``); the
  runtime ``isinstance`` check makes the dispatch
  type-safe. 43 existing
  ``tests/unit/stream/`` tests pass unchanged --
  the wire format is preserved.

### Changed
- **Memory Result contract.** ``BaseShortTermMemory``
  and the three concrete managers
  (``SessionManager``, ``ProfileManager``,
  ``ContinuityManager``) now return ``Result`` from
  every mutating op:

  - ``read``, ``write_cache``, ``refresh_cache``,
    ``refresh_cache_incremental``, ``invalidate_cache``,
    ``list_active``, ``list_for_tenant``,
    ``recency_suggest``, ``fold_from_log`` all return
    ``Result[T, MemoryError]`` (or the appropriate
    per-tier exception family).
  - ``read`` returns ``Ok(None)`` on clean miss and
    ``Ok(state)`` on hit; ``Err(MemoryError(...))`` on
    transport failure (per Audit P2 / AGENTS.md §6:
    "wrap-in-result, no fail-soft").
  - The fold's per-tier inner ``try/except Exception``
    blocks in the BASE class are gone (the
    per-step ``translate_redis_call`` covers the
    catch list; the BASE class trusts the Protocol).
  - ``_build_session_component`` (the public-facing
    reader) returns ``Result[Component | None,
    MemoryError]``; the existing
    ``ComponentNotFoundError`` semantics collapse
    into ``Ok(None)`` (clean miss) +
    ``Err(MemoryError(...))`` (storage failure).
  - ``MemoryMiss`` (the framework's "no such key"
    exception) is NOT used as a raised exception --
    it was a clean miss, which is a success with
    ``Ok(None)``, not an error. The class stays in
    the hierarchy (back-compat) but the API
    surface has migrated to the Result channel.

- **DLQ Result contract.** ``DeadLetterQueue.append``
  + ``reprocess`` + ``discard`` return
  ``Result[str|Event|bool, PersistenceError]`` (per
  AGENTS.md §6); the per-op errors propagate to the
  caller instead of being swallowed. The internal
  ``_find_entry`` and ``_drop_entry`` are typed
  ``Result[..., PersistenceError]`` and route through
  the same narrow catch list as the memory tiers.

- **DeadLetterQueue.append 3-step split (DEBT
  §2.39, closed).** The 80-line ``append`` method
  that issued 4 sequential Redis calls inside one
  ``try/except Exception: # noqa: BLE001`` was
  refactored into 3 per-step helpers:
  ``_do_stream_append`` (writes the stream entry +
  claims the idempotency placeholder),
  ``_bump_reason_counter`` (operator-dashboard
  hint, fail-soft), ``_set_agent_head`` (HSETNX,
  fail-soft). Each helper does ONE Redis call and
  routes through ``translate_redis_call``. The
  ``PLACEHOLDER`` early-return is preserved. The
  external ``except: pass`` in the legacy sync
  helper at ``_route_to_dlq`` is replaced with a
  structured log warning (the operator sees the
  failure, the sweeper doesn't crash). The
  ``_find_entry`` path is split into
  ``_find_via_queue`` (the legacy storage scan)
  and ``_find_via_index`` (the new per-event_id
  index) so the two storage shapes are explicit.

- **Catch list ADR-077 §2.3 lives in one place.**
  Before the refactor, the same ``except
  (redis_exceptions.RedisError, ConnectionError,
  TimeoutError, OSError) as exc: ...`` block was
  duplicated in 13 methods across the memory tiers,
  checkpoint, world-checkpoint, and DLQ adapters.
  After the refactor, the catch list is defined
  once in
  ``src/kntgraph/infra/redis/_translation.py``
  (lines 73-79) and every adapter call site reads
  ``translate_redis_call(...)``. New third-party
  exception categories (e.g. when ``redis-py``
  releases) are added in one place, not 13.

- **RedisProtocol tightening in tests.** 2 test
  files used ``RuntimeError("redis down")`` to
  simulate a Redis transport failure; both now use
  ``redis_exceptions.RedisError("redis down")``
  (the test mock contract now matches the actual
  third-party surface). Affected:
  ``tests/unit/infra/test_world_checkpoint.py``
  and the corresponding DLQ storage test. The
  pre-existing 1 test failure
  (``test_world_checkpoint_store_returns_empty_checkpoint_on_storage_error``)
  is now fixed as a side-effect of this alignment.

- **Mutable default fix in RegexFieldFinder.**
  The class-level ``_PATTERNS: dict[str, str] = {...}``
  in
  ``src/kntgraph/knowledge/extraction/argument/_finder.py``
  (RUF012: mutable defaults are a footgun) is now
  wrapped in ``MappingProxyType`` -- an immutable
  view over the same literal dict. The dict is
  no longer mutable through the class, and
  ``ruft`` no longer flags the 4 RUF012 sites.

- **SagaState datetime init.** The
  ``started_at or datetime.min`` default in
  ``_build_component`` is replaced with
  ``started_at or utcnow()`` (the framework's
  canonical clock source from
  ``core.clock.utcnow``). The previous default
  triggered ``DTZ901`` ("datetime.min without
  timezone") in ruff; the new default is a
  timezone-aware UTC ``datetime``. The wire shape
  is preserved (the
  ``SagaProgressComponent.started_at`` field is
  always populated).

### Fixed
- **TypeError -> TypeError at session._build_session_state.**
  The two ``raise TypeError("messages is not a
  list")`` /
  ``raise TypeError("context is not a dict")`` sites
  in
  ``src/kntgraph/memory/session.py`` (renamed in
  this session from ``src/kntgraph/memory/``) are
  now ``raise TypeError(...)`` -- the convention
  for ``isinstance`` checks is ``TypeError`` (the
  value is of the wrong type), not ``ValueError``
  (the value is malformed). Matches the
  project-wide convention. The two tests in
  ``tests/unit/memory/test_managers_unit.py``
  that pinned the old
  ``pytest.raises(TypeError, ...)`` are unchanged
  (the assertion was already correct; the production
  code was the one that diverged).

- **4-value cleanup at KNt test framework.** The
  pre-existing
  ``tests/unit/infra/redis/_auth/test_protocol_auth.py``
  and
  ``tests/unit/infra/redis/_checkpoint/test_protocol_check.py``
  had 7 RUF012 ("Mutable default value for class
  attribute") errors from the ``EXCLUDED: dict[str,
  str] = {...}`` block-attribute. The
  ``RegexFieldFinder`` fix (above) brings the total
  RUF012 count in ``src/`` and ``tests/`` to 0.

- **Unused ``# type: ignore`` in
  ``src/kntgraph/tools/manager.py:639``.** Ruff's
  ``reportUnnecessaryTypeIgnoreComment: "error"``
  gate flagged an unused suppression; the comment
  was removed (the call site does not need a
  suppression -- ``_invoke_tool_sync`` is properly
  typed for ``run_in_executor``). The
  ``_invoke_tool_sync`` is now passed as a bare
  callable argument.

- **3 ``Self`` covariant-return errors in
  ``src/kntgraph/agents/tools/llm.py``** (the
  ``_StreamDone`` and ``_StreamTimeout``
  singletons' ``__new__`` methods). Pyright's
  invariant return-type checker rejected
  ``cls._instance`` (typed as
  ``Self | <SentinelType>``) as the return value
  of a method declared to return ``Self``. The
  fix is an explicit ``cast("Self", cls._instance)``
  after the singleton branch; the docstring
  documents why the cast is safe (the singleton
  is a stable instance across the process
  lifetime).


## [0.16.3] — 2026-09-26

### Fixed
- **ADR-076 auth-adapter prefix plumbing (closes
  DEBT §2.35 follow-up #2):** `RedisAPIKeyStorage`
  now accepts the `key_prefix=` field and composes
  every `knt:api:keys:<digest>` binding key with
  the operator-set `KNT_REDIS_KEY_PREFIX`. Two
  services sharing one Redis with different
  prefixes no longer cross-talk at the auth
  binding table (the gap that v0.16.1 left open
  in the auth layer).

  - `RedisAPIKeyStorage` is now a `frozen=True`
    dataclass with a `key_prefix` field validated
    at construction via `validate_prefix` (the
    same fail-fast pattern every other adapter
    uses). The module-level `storage_key(prefix,
    digest)` helper is the canonical composition
    point (used by the migration script and
    external code); the storage instance has the
    same logic via `RedisAPIKeyStorage.storage_key`.
  - `RedisAPIKeyVerifier.from_redis(client, *,
    key_prefix="")` accepts the prefix and
    threads it through to the underlying storage.
  - New `create_api_key_storage(settings=...)`
    factory in `infra/redis/_factory.py` (uses the
    shared `_resolve_key_prefix` helper).
  - CLI scaffold (`main.py.jinja`) reads
    `fresh_settings().redis_key_prefix` once and
    threads it through every constructor.
  - 17 new unit tests in
    `tests/unit/infra/redis/_auth/test_auth_prefix.py`
    (the module-level `storage_key` helper, the
    storage instance `storage_key` method, the
    factory, and the verifier `from_redis`).
  - 2 new integration tests in
    `tests/integration/infra/test_redis_prefix.py`
    (`TestAPIKeyStorageKeyPrefix`) cover the
    end-to-end isolation between two services
    sharing one Redis with different prefixes.
  - Zero behaviour change for single-service
    deploys (`key_prefix=""` default is
    byte-for-byte identical to pre-v0.16.0).
- **ADR-076 world-checkpoint prefix plumbing (closes
  the DEBT §2.35 follow-up that v0.16.1 left open in
  the world-checkpoint layer):** `RedisWorldCheckpointStorage`
  now accepts the `key_prefix=` field and composes
  every `knt:world:<agent_id>` checkpoint and
  `knt:world-cursor:<agent_id>` cursor key with the
  operator-set `KNT_REDIS_KEY_PREFIX`. Two services
  sharing one Redis with different prefixes no longer
  cross-talk at the world-checkpoint layer.

  - `RedisWorldCheckpointStorage.__init__` gains a
    keyword-only `key_prefix=""` parameter;
    `validate_prefix` runs at construction (the same
    fail-fast pattern every other adapter uses).
  - Module-level `storage_key(prefix, agent_id)` and
    `cursor_key(prefix, agent_id)` helpers now accept
    the prefix as the first positional arg and
    compose via `namespaced`. Both retain the
    backward-compatible single-arg form:
    `storage_key(agent_id)` returns the unprefixed
    legacy key (was: `f"knt:world:{agent_id}"`).
  - Storage instance gains `storage_key(agent_id)`
    and `cursor_key(agent_id)` methods that thread
    `self.key_prefix` through to the helpers, so every
    `load` / `load_cursor` / `save` / `discard` call
    hits the namespaced Redis key (was: three direct
    `storage_key(...)` / `cursor_key(...)` literals).
  - `ReactiveDispatcher.__init__` (the default-`redis`
    path that constructs `IncrementalWorldStore`
    from `RedisWorldCheckpointStorage`) now passes
    `key_prefix=key_prefix` to the storage so the
    dispatcher honours `KNT_REDIS_KEY_PREFIX` for
    checkpoints out-of-the-box.
  - 10 new unit tests in
    `tests/unit/infra/redis/test_world_checkpoint_prefix.py`:
    3 helper tests for the module-level
    `storage_key` / `cursor_key` composition (empty
    prefix, trailing colon, single-arg backward
    compat), 6 tests for the storage instance
    (construction validation, instance methods, and
    the namespaced `load` / `load_cursor` / `save` /
    `discard` paths), and 1 test asserting the
    dispatcher's default world-store wiring threads
    the prefix through.
  - Existing tests in
    `tests/unit/runner/test_reactive_wake_up.py`
    updated to thread `key_prefix="test_wakeup:"`
    through the dispatcher and storage, asserting
    the namespaced keys are used end-to-end (the
    cursor-key-split and wake-up-loop suites).
  - Zero behaviour change for single-service
    deploys (`key_prefix=""` default is
    byte-for-byte identical to pre-v0.16.0).

## [0.16.2] — 2026-09-25

### Fixed
- **ADR-076 auth-adapter prefix plumbing (closes
  DEBT §2.35 follow-up #2):** `RedisAPIKeyStorage`
  now accepts the `key_prefix=` field and composes
  every `knt:api:keys:<digest>` binding key with
  the operator-set `KNT_REDIS_KEY_PREFIX`. Two
  services sharing one Redis with different
  prefixes no longer cross-talk at the auth
  binding table (the gap that v0.16.1 left open
  in the auth layer).

  - `RedisAPIKeyStorage` is now a `frozen=True`
    dataclass with a `key_prefix` field validated
    at construction via `validate_prefix` (the
    same fail-fast pattern every other adapter
    uses). The module-level `storage_key(prefix,
    digest)` helper is the canonical composition
    point (used by the migration script and
    external code); the storage instance has the
    same logic via `RedisAPIKeyStorage.storage_key`.
  - `RedisAPIKeyVerifier.from_redis(client, *,
    key_prefix="")` accepts the prefix and
    threads it through to the underlying storage.
  - New `create_api_key_storage(settings=...)`
    factory in `infra/redis/_factory.py` (uses the
    shared `_resolve_key_prefix` helper).
  - CLI scaffold (`main.py.jinja`) reads
    `fresh_settings().redis_key_prefix` once and
    threads it through every constructor.
  - 17 new unit tests in
    `tests/unit/infra/redis/_auth/test_auth_prefix.py`
    (the module-level `storage_key` helper, the
    storage instance `storage_key` method, the
    factory, and the verifier `from_redis`).
  - 2 new integration tests in
    `tests/integration/infra/test_redis_prefix.py`
    (`TestAPIKeyStorageKeyPrefix`) cover the
    end-to-end isolation between two services
    sharing one Redis with different prefixes.
  - Zero behaviour change for single-service
    deploys (`key_prefix=""` default is
    byte-for-byte identical to pre-v0.16.0).

## [0.16.1] — 2026-09-25
- **ADR-076 tools-layer prefix plumbing (closes DEBT §2.35):**
  `WorkerManager`, `ToolRouter`, and `ReactiveDispatcher`
  now accept the `key_prefix=` kwarg and compose
  every tool-queue Stream key (`knt:tools:<name>:queue`)
  with the operator-set `KNT_REDIS_KEY_PREFIX`.
  Two services sharing one Redis with different
  prefixes no longer cross-talk at the tool
  dispatcher (the gap that v0.16.0 left open).

  - New helper module
    `src/kntgraph/infra/redis/_tools/_keys.py`
    with `TOOL_QUEUE_KEY_TEMPLATE` and
    `tool_queue_key(prefix, tool_name)` (the
    single source of truth for the per-tool
    Stream key, mirroring
    `infra/redis/_event_log/_keys.py`).
  - `WorkerManager.__init__` gains a keyword-only
    `key_prefix=""` parameter; the consumer-group
    creation, the consume loop, and the reaper
    loop all flow through a private
    `_stream_key(tool_name)` helper so the prefix
    applies uniformly (was: three separate
    `f"knt:tools:{tool_name}:queue"` literals at
    `manager.py:344,381,695`).
  - `ToolRouter.__init__` gains the same
    `key_prefix=""` parameter; the single literal
    at `router.py:57` becomes the same helper
    (canonical and legacy event shapes both flow
    through it).
  - `ReactiveDispatcher.__init__` gains the same
    `key_prefix=""` parameter; it composes with
    the existing `tool_stream_prefix` via
    `namespaced` so the `stuck_in_queue` query
    targets the prefixed stream (`"acme:knt:tools"`,
    not `"knt:tools"`).
  - CLI scaffold (`main.py.jinja`,
    `dispatcher.py.jinja`) reads
    `fresh_settings().redis_key_prefix` once and
    threads it through every constructor so a
    CLI-generated app honours the env var
    out-of-the-box.
  - 21 new tests:
    `tests/unit/infra/redis/test_tools_keys.py`
    (8), `tests/unit/tools/test_manager.py`
    `TestKeyPrefix` (5),
    `tests/unit/tools/test_router.py`
    `TestKeyPrefix` (4),
    `tests/unit/runner/test_reactive_dispatcher_init_branches.py`
    `TestKeyPrefix` (4), and the new
    `tests/integration/infra/test_redis_prefix.py`
    end-to-end isolation test (3, requires the
    `integration` CI step).
  - Zero behaviour change for single-service
    deploys (`key_prefix=""` default is
    byte-for-byte identical to pre-v0.16.0).
    `scripts/migrate_redis_keys.py` already
    scans `knt:*` broadly, so the migration
    script needs no change.

## [0.16.0] — 2026-09-24

### Added

- **Service-scoped Redis key prefix via `KNT_REDIS_KEY_PREFIX` (ADR-076):**
  New env var scopes every Redis key the framework writes under
  a configurable namespace, so two services sharing one Redis do
  not cross-talk. Default is empty string (pre-076 wire format,
  byte-for-byte). Validated at boot; one-shot migration script
  (`scripts/migrate_redis_keys.py`) uses `SCAN` + `RENAME`
  (atomic, preserves TTL) to adopt the prefix in existing
  deployments. See `docs/adr-068-operational.md` (Key namespace
  prefix) for the operator playbook.


## [0.15.3] — 2026-09-14

### Fixed

- **ADR-037 correlation propagation (audit-trail integrity):**
  The `ReactiveDispatcher` previously opened
  `correlation_middleware.scope()` on every tick without a
  `correlation_id` argument, which caused the underlying
  `CorrelationMiddleware.start()` to mint a fresh `uuid4()` per
  tick. Every system that pulled
  `correlation_middleware.current()` therefore received a
  brand-new correlation_id — unrelated to the entry event's
  flow id — and the audit chain broke at the dispatcher
  boundary (entry event → system-emitted child events were
  assigned different correlation_ids).

  The dispatcher now:

  - **Threads the trigger event's correlation** into the
    per-tick scope via `correlation_middleware.continue_from(entry)`.
    Systems inherit the entry's correlation_id (or, on idle
    ticks, the last-known `view.last_event_correlation` from
    the projection).
  - **Handles lifecycle events correctly** in mixed batches.
    The first event of a batch may be an `agent.spawned`
    bootstrap that has a fresh correlation_id; the
    dispatcher picks the LAST domain event in the batch (or
    falls back to `view.last_event_correlation`).

  Concretely:

  - `correlation_middleware.scope()` now accepts an optional
    `correlation_id` kwarg and propagates it instead of
    minting a fresh one.
  - `AgentView.last_event_correlation` (new field) carries
    the most-recent domain event's `CorrelationContext`,
    populated by the default projection and preserved
    across lifecycle events.
  - `IncrementalWorldStore` forwards `last_event_correlation`
    on idle ticks via `_anchor_event(...)`.

### Added

- **`BaseShortTermMemory.invalidate_cache(*key_parts)`:**
  Force a cold-rebuild of a memory tier by dropping BOTH the
  cache payload AND the fold cursor (ADR-068 §3.4 P4). The
  next `refresh_cache_incremental` call sees the cold state
  and seeds a fresh cursor + payload.
- **`ShortMemoryStorage.delete_fold_cursor(key)`** (new
  Protocol method) on all three tiers (continuity, profile,
  session). Idempotent.

## [0.15.2] — 2026-09-10

### Changed

- **Default TTL on event_id idempotency index (ADR-019 §X):**
  `RedisEventLogAdapter` now writes a 24h TTL on every
  idempotency-index entry by default. The previous
  "no TTL" semantics meant a single ``XADD`` race that
  evaded the dedup window kept the index entry forever
  and silently blocked all later retries on the same
  ``event_id`` even days later; the 24h cap matches
  the framework's notion of "an event's interesting
  lifetime" and lets operators explicitly opt into a
  longer window via ``idempotency_ttl=`` when they need
  it. Idempotency window is now opt-in per adapter
  (default: ``IDEMPOTENCY_TTL_DEFAULT = 86_400``).

## [0.15.1] — 2026-09-10

### Fixed

- **ReactiveDispatcher push-first spin-loop fix (ADR-068 §3.2):**
  Fixed CPU-bound 0ms spin-loop in `ReactiveDispatcher._wake_once()`
  when `wake_on_event=True` and no agents have durable cursors
  seeded yet (`_has_subscribable_agents()` is `False`), or when
  `subscribe()` fails. `_wake_once()` now sleeps `_interval`
  before returning without blocking on `subscribe()`, bounding
  unseeded/idle Redis queries to the configured `poll_interval` cadence.

## [0.15.0] — 2026-09-07

### Added

- **ADR-069 — Agent Concordos (BusinessFSM + WorkflowSaga):**
  composable behavioral patterns that wire existing framework
  modules into coherent end-to-end behaviors. New `concordos/`
  package with:
  - **Specification Pattern** (`concordos/base.py`,
    `concordos/specs.py`): `Specification` ABC + `Composable`
    mixin (`and_`/`or_`/`not_`), `StepContext`, `ViewTrigger`,
    and built-in specs (`StepCompleted`, `StepFailed`,
    `StepTimedOut`, `StepResultEquals`, `DomainStateIs`,
    `ProfileTierIs`, `ContinuityToolUsed`).
  - **C-01 BusinessFSM** (`concordos/fsm/`): `FSMSystem`
    (pure WorldSystem), `FSMConfig`/`FSMTransition`,
    `FSMAuditComponent`, `BusinessFSMConcordo`.
  - **C-02 WorkflowSaga** (`concordos/saga/`): `SagaSystem`
    (start/advance/failure/compensation/DLQ), `SagaTimeoutSystem`
    (deterministic `event_id`), `SagaConfig`/`SagaStepConfig`,
    `SagaProgressComponent`, `WorkflowSagaConcordo`.
  - **Concordo Protocol + Catalog** (`concordos/__init__.py`):
    `Concordo` (runtime-checkable) and `ConcordoCatalog`
    (idempotent install, dedup by name).
  - **CLI scaffold** (`knt concordo add fsm` / `knt concordo
    new saga`): generates typed config + stub test.
  - **SUT builders** (`kntgraph.testing`): `AgentViewBuilder` /
    `WorldBuilder` / `run_system` — build a `World` without
    mocks, Redis, or fabricated `Event` envelopes.
  - **Clock module** (`core/clock.py`): `utcnow` (single
    source), `Clock` type, `injectable_clock`, `monotonic`
    re-export; `infra/checkpoint.utcnow` and
    `core/event/validators.utcnow` now re-export it.

- **ADR-068 Phase 4 (P4):** incremental cache refresh via
  a **parallel fold-cursor key** (`<cache_key>:fold_cursor`),
  not inside the cache payload. `BaseShortTermMemory`
  gains `refresh_cache_incremental(*key_parts)` that:
  - reads the cursor from the parallel key (missing →
    cold fallback `refresh_cache` — auto-seeds the cursor
    for the next call);
  - reads the EventLog delta via
    `read_after_cursor(agent_id, cursor)` (empty → no-op,
    zero Redis writes);
  - delegates the merge to the subclass's
    `_fold_incremental(existing, delta)` hook (default
    returns `None` → cold fallback; subclasses MAY
    override for per-event delta merge).

  The cache payload wire format (Hash for
  Profile/Continuity, JSON for Session) is **bit-identical
  to legacy** — no `__fold_cursor__` injection, no
  `delete_first` flag leaks, no payload-mutation. Legacy
  caches and `Projector.write_cache` keep working without
  migration. Two new Protocol methods on
  `ShortMemoryStorage`
  (`read_fold_cursor` / `write_fold_cursor`) keep the
  domain / infra separation explicit; the base never
  touches the raw Redis client. Each adapter owns its
  TTL policy for the parallel key: Session honours the
  manager TTL, Profile uses no TTL (matches the cache
  payload), Continuity uses sliding TTL (matches the
  cache payload). `CacheWarmer.pump_once` always calls
  `refresh_cache_incremental`; the Consolidator zero
  Redis I/O on the hot path (it only dedups by
  `view.last_event_id`).

- **ADR-068 Phase 1 (P1):** the `EventLog.subscribe`
  notification primitive. New `xread` on the `RedisLike`
  Protocol (blocking multi-stream read); new
  `EventLog.subscribe(agent_ids, cursors=..., block_ms=...,
  count=...)` delegating to the storage adapter, returning
  `(new_cursors, events)` — one held connection serves N
  agent streams (fan-in), per-agent cursor semantics
  (present → strictly-after via the exclusive `(` form;
  absent → full backlog), timeout → `({}, [])` so the
  notification stays a hint closed by the caller's fallback
  poll. Backed by blocking-faithful fakeredis `xread` in
  unit tests (behaviour tests, not mock-heavy).

- **ADR-068 Phase 0 (P8 + P5a):** idle-traffic mitigation.
  New `ReactiveSettingsMixin` (`infra/config/_reactive.py`)
  exposes the observer-loop cadences as `KNT_` env knobs —
  `KNT_REACTIVE_POLL_INTERVAL` (default 0.25),
  `KNT_REACTIVE_REDISCOVERY_SECONDS` (default 5.0),
  `KNT_WARMER_PUMP_INTERVAL` (default 0.25) and
  `KNT_FALLBACK_POLL_INTERVAL` (default 5.0, reserved for
  Phase 1) — all validated positive. `ReactiveDispatcher`
  and `CacheWarmer.run_forever` resolve their defaults
  through the knobs when the caller passes `None`
  (explicit values keep the legacy behaviour). The
  `IncrementalWorldStore` checkpoint payload is now
  zlib-compressed (level 6) with wire-format sniffing on
  load, so pre-compression checkpoints stay readable
  during a rolling upgrade. `WorkerManager._consume_loop`
  reads up to 8 messages per `XREADGROUP` round-trip
  (was exactly 1), cutting the per-message RTT cost under
  bursty load.

### Fixed

- **Pyright baseline cleared.** Five pre-existing pyright
  errors closed (none caused by this release's code):
  - `agents/role_systems/_base.py:210` — `causation_id`
    now passed as `UUID(str(last_eid))` instead of a
    bare `str` (matches `Event.causation_id: Optional[UUID]`).
  - `infra/redis/_client.py:54` —
    `PipelineLike.set.value` widened from `str` to
    `str | bytes` (matches `RedisLike.set`).
  - `runner/reactive.py:605` — obsolete `# type: ignore`
    removed now that `EventLog.subscribe` is a formal
    Protocol method (not a union).
  - `security/principal.py:365` — `Policy.allows` uses
    `...` (canonical Protocol body) instead of
    `pass` so the declared `-> bool` is satisfied.
  Net effect: pyright drops from 5 baseline errors to 0.

- **`scripts/quality_report.py` flake in `gate_tests`.**
  When invoked directly (not via `uv run`), the
  subprocess did not inherit `KNT_REDIS_FAKE=1` and four
  tests in `tests/unit/runner/test_reactive_wake_up.py`
  failed with `ConnectionError 111` against
  `127.0.0.1:6379`. `gate_tests` now injects
  `KNT_REDIS_FAKE=1` via `subprocess.run(env=...)` so the
  gate is CI-stable.

### Added (documentation)

- **ADR-068 (Proposed):** idle Redis traffic — the
  `EventLog.subscribe` primitive and the incremental read
  paths. Audits every polling loop that touches Redis
  (ReactiveDispatcher at 4 Hz per agent, Runner's
  per-tick full-history re-fold, the
  Consolidator/CacheWarmer full-stream refresh, the SSE
  100 ms per-client poll) and proposes the push-first
  read model: blocking `XREAD` wake-up with a durable
  cursor + 5 s fallback poll, cursor-in-cache incremental
  memory refresh, dirty-only checkpoint saves, and
  `KNT_`-owned cadences. Phased plan P0–P4; Phase 0 (env
  knobs, `count>1`, checkpoint compression) is the
  immediate mitigation.

## [0.14.2] — 2026-08-31

### Fixed

- **Ownership rule for derived components in the default fold
  (ADR-067).** `_apply_event` used to merge the previous view's
  derived components with `dict.update(preserved)`, which let a
  stale component overwrite the value the current event had just
  produced. Every subclass of `DomainComponent` passed
  `_is_derived_component_key`, so a typed component registered
  via `@domain_component` (ADR-059) was frozen at its FIRST
  event — a First-Event-Wins that contradicted the documented
  last-event-wins contract. The fold now applies a single rule:
  a domain event writes only the component keys it produced
  itself. Registered class keys follow last-event-wins when the
  event re-derives the class; every other derived key survives
  untouched. Overlay-owned string keys (`tool_requests` /
  `tool_completions`) can never be overwritten by a domain
  event; a colliding `event_type` is logged at WARNING
  (`projection.overlay_key_collision`). Regression pins in
  `tests/unit/test_core_view_world.py`.

- **Implicit materialisation of profile and continuity memory
  (ADR-067).** `project_memory` and the Redis-tier folds gated
  `ProfileComponent` / `ContinuityComponent` (and
  `ProfileState` / `ContinuityState`) on an explicit
  `profile.created` / `continuity.created` event; verticals
  that emit bare `profile.preference_set` events never saw a
  component. The components (and states) now materialise when
  the batch or stream carries ANY event of the tier, with
  `created_at == 0.0` when no `created` exists — the honest
  value for "never formally created". The identity fields are
  recovered from the agent_id convention when the events do not
  carry them; a one-part id (`profile:{tenant_id}`) yields an
  empty `user_id`. Session keeps the explicit gate (its
  identity is payload-borne). **Contract change:** `read()` on
  `ProfileManager` / `ContinuityManager` may now return a state
  with `created_at == 0.0` where it previously returned `None`.


## [0.14.1] — 2026-08-29

### Added
- **Pluggable `WorldProjection` interface on `ReactiveDispatcher`.**
  The dispatcher accepts a new `projections=[...]` kwarg that
  composes caller-supplied post-fold projections in order,
  after the built-in memory hydration (ADR-042 §6.1) and
  before the tool-call overlay (ADR-044 §2.3). The framework
  exposes the protocol in
  `:mod:kntgraph.runner.reactive_extensions` and a built-in
  `:class:MemoryHydrationProjection` that wraps
  `:func:project_memory` for callers that prefer objects to
  bare functions. **The legacy monkey-patch
  (`examples/05b_session_chat_ecs.py::_install_projection_shim`)
  is removed**; the dispatcher does the same work natively.
  See [ADR-042](ADRs/ADR-042-hydration-pipeline.md) for the
  full hydration pipeline design.

- **Three-Gate Model for tool authorisation (ADR-060 §3.0,
  ADR-061 §5, ADR-066).** The framework now enforces
  authorisation at three independent layers:

    1. **Gate 2 — System-level (role persona).** A new
       `:class:RoleComponent` in
       `:mod:kntgraph.core.components.role` carries
       `persona` / `instructions` / `allowed_tools`. The
       `:meth:_BaseRoleSystem._build_request_event` reads
       the view's `RoleComponent` before emitting a tool
       request; when the role forbids the target tool, the
       system emits `intent.validation_failed` with
       `reason="role_does_not_allow_tool"` instead of
       `tool.<name>.requested`. The check is **opt-in**:
       deployments that do not install a `RoleComponent`
       keep the legacy unconditional emission behaviour.

    2. **Gate 1 — Worker-level (per-tool ACL).** The
       `:meth:WorkerManager.register` accepts an
       `acl=` kwarg with a `_UNSET` sentinel; the
       `_process_message` consults `acl_for(name)` before
       running the worker. Missing-principal requests are
       denied with `acl_denied_no_principal`;
       role-insufficient requests with `acl_denied:<reason>`.
       The framework baseline is `default_acl()`
       (`PrincipalLevel.agent`, tenant-unpinned).

    3. **Gate 3 — Tool-level** (the LLM worker itself; the
       worker's own `invoke` implementation). The LLM
       worker remains a pure I/O adapter; gates 1 + 2
       gate the request before the worker runs.

- **`MemoryHydrationProjection` exposed in
  `:mod:kntgraph.runner`.** The built-in memory hydration
  projection is now part of the public surface, mirroring
  the Jinja scaffold template shape
  (`cli/templates/routing/components.py.jinja`). The
  function `:func:has_tool_access` is the policy primitive
  used by `_BaseRoleSystem` and any caller that needs the
  same gate semantics outside the dispatcher.

- **`Event.producer_principal_id` (ADR-066 §4.1).** A new
  optional field on `:class:Event` carries the producer's
  `Principal.agent_id`. The API layer (`api/intent_router/routes.py`)
  stamps it from `principal_ctx`. The Worker path reads it
  from the event payload to recover the principal for the
  gate-1 ACL check. The wire format encodes `None` as `""`
  so the field round-trips through the EventLog codec.

### Fixed
- **Correlation context bound inside dispatcher/runner ticks
  (ADR-037 follow-up).** `Runner.tick_once` and
  `_systems_runner.append_system_outgoing` now open a
  `correlation_middleware.scope()` around the system
  execution loop. Previously, neither the `ReactiveDispatcher`
  nor the `Runner` bound a `CorrelationContext` to the
  contextvar during a tick, so `WorldSystem`/`CyclicSystem`
  code that called `correlation_middleware.current()` (e.g.
  to build events via `Event.domain_from`) received `None`
  and crashed with `TypeError: Event.create requires a
  non-None 'correlation' (ADR-037)`. Consumers like the
  `backoffice` project worked around this with a project-
  local monkey-patch (`correlation_guard.py`); the fix makes
  that shim unnecessary. 2 new tests in
  `tests/unit/runner/test_correlation_in_tick.py` reproduce
  the crash and verify the fix for both loops.

- **`SessionComponent.session_id` honours the
  `session.started` event payload (DEBT §2.33).** Previously,
  the projection derived `session_id` from the `agent_id`
  (`session:ecs-demo` → `ecs-demo`) and ignored the wire
  value. The fold now captures `state["session_id"]` from
  the event payload (alongside `user_id` / `tenant_id`);
  `_build_session_component` prefers the wire value when
  present and falls back to the `agent_id` derivation when
  absent (legacy replays keep working). 4 new tests cover
  the wire path, the fallback, the empty-string fallback,
  and the multi-tick preservation.

### Changed
- **`Role` enum removed (ADR-060 §2.0).** The legacy
  `Role` enum (v0.14 deprecation target) is removed in
  v0.14.0. `:class:PrincipalLevel` is the single canonical
  RBAC permission enum going forward.

    **Migration**: callers using `Role.X` or
    `Principal(role=Role.X, ...)` MUST migrate to
    `PrincipalLevel.X` and
    `Principal(level=PrincipalLevel.X, ...)`. The enum
    values are unchanged (`"service"`, `"agent"`,
    `"admin"`), so serialised principals keep
    round-tripping. The `:attr:Principal.level` field is
    now required (was optional in v0.14-pre). The
    `PrincipalLevel.from_role` helper was removed
    (no `Role` to convert from); use
    `PrincipalLevel._coerce` for raw-string deserialisation.

- **`ToolACL.required_role` → `ToolACL.required_level`.**
  The ACL field now uses `PrincipalLevel` instead of the
  legacy `Role`. The default remains
  `PrincipalLevel.agent`.

- **`DefaultPolicy.allows` reads `principal.level`.** The
  Zero-Trust Level 2 policy no longer reads `principal.role`;
  the `principal.level < min_level` check uses
  `PrincipalLevel` for both sides.

- **`WorkerManager.register` (no `acl=` kwarg) emits a
  `DeprecationWarning`.** The warning points to
  `acl=default_acl()`, `acl=ToolACL(...)`, or the explicit
  `acl=None` opt-out. The warning is removed in v0.18
  (ADR-066 §4.4); the no-`acl=` form becomes a hard error.

- **`ToolRegistry` deprecated (ADR-066 §4.4).** The
  framework's `ToolRegistry` is deprecated in favour of
  `WorkerManager`. The warning fires on construction; the
  module is removed in v0.18. The CLI scaffold
  (`cli/templates/dispatcher.py.jinja`) flipped to
  `WorkerManager.register(tool, acl=default_acl())`.

### Migration guide
- **From 0.13.x to 0.14.0:**

    - Replace `Role.X` with `PrincipalLevel.X` everywhere.
    - Replace `Principal(role=Role.X, tenant_id=..., key_id=...)`
      with `Principal(level=PrincipalLevel.X, tenant_id=..., key_id=...)`.
    - Replace `ToolACL(required_role=Role.X)` with
      `ToolACL(required_level=PrincipalLevel.X)`.
    - Replace `WorkerManager.register(tool_cls)` with
      `WorkerManager.register(tool_cls, acl=default_acl())`
      (or `acl=ToolACL(...)` for stricter policies).
    - Replace `ToolRegistry()` with `WorkerManager(...)` —
      see the new `WorkerManager.acl_for(name)` accessor
      that mirrors `ToolRegistry.acl_for`.

  The migration script `scripts/migrate_principals.py`
  continues to work for the wire field `role` (kept as the
  JSON key for backward compatibility with pre-0.14
  serialised principals); the value now carries the
  `PrincipalLevel` string.


## [0.13.0] — 2026-08-21

### Added
- **Domain Memory via ECS Components.** Introduced a new, native architectural pattern for persisting durable, structural domain facts without relying on volatile sliding windows (`Continuity`). Systems can now fold domain events into pure ECS Components (`@dataclass(frozen=True, slots=True)`), which are attached to the `World` entity and accessed with type safety (e.g. `world.get_component(CompanySizeProjection)`). See [ADR-059](ADRs/ADR-059-Domain-Memory-ECS-Components.md) for details.
- **Custom Projections and Data Durability.** Implemented data durability strategy including Iceberg offloading and disaster recovery procedures. See [ADR-057](ADRs/ADR-057-durabilidade-dos-dados.md) and [ADR-058](ADRs/ADR-058-disaster-recovery.md) for details.

## [0.12.1] — 2026-08-14

### Added
- **Worker Invocation Module.** Implemented worker invocation module and enforced spawn method.

### Changed
- Refactored complexity metrics and improved version bumping script.

### Fixed
- Reliability on execution fixes.

## [0.11.1] — 2026-08-05

### Fixed
- **``ReactiveDispatcher`` now discovers agents created
  after ``start()``.** Previously, ``_bootstrap_agents``
  ran exactly once on the very first tick and
  ``_tracked_agents`` was treated as immutable. Any
  tenant that emitted its first ``EventLog`` event
  after the dispatcher booted was silently ignored:
  its events stayed in the log, no fold occurred, and
  downstream ``WorldSystem`` instances never saw them.
  The bug surfaced in production for HTTP-driven
  intake flows where a tenant's first intent lands
  minutes or hours after the service starts. The
  dispatcher now re-runs ``_bootstrap_agents()`` every
  ``rediscovery_interval_seconds`` (configurable kw,
  default ``5.0``) and merges newcomers into
  ``_tracked_agents`` idempotently. Regression test
  in ``tests/unit/runner/test_reactive_dynamic_agents.py``
  reproduces the failure mode (TDD red → green).
  Migration: callers that need tighter E2E feedback
  loops may pass ``rediscovery_interval_seconds=0.2``
  (the backoffice's monthly_closing dispatcher
  honours ``KNT_REDISCOVERY_INTERVAL_SECONDS``).

## [0.11.0] — 2026-08-02

### Added
- **PyPI publishing via Trusted Publishing (ADR-052,
  Accepted):** the v0.11.0 release is the first
  distribution on PyPI at
  <https://pypi.org/project/kntgraph/>. The release
  workflow is split into two (`release.yml` cuts the
  tag + opens the GitHub Release; `publish.yml`
  builds the wheel from the tag and uploads to PyPI
  via `pypa/gh-action-pypi-publish` with an OIDC
  short-lived token). The `pypi` GitHub Environment
  is the human-in-the-loop gate; the publish
  workflow fails fast with a clear diagnostic if the
  tag is missing on the remote (`git ls-remote`
  pre-check). 17 contract tests in
  `tests/scripts/test_workflow_split.py` enforce the
  split (release.yml contains no PyPI action;
  publish.yml contains no tag-cut step; the
  committer identity is set before the
  `bump_version.py` tag step; the CHANGELOG commit
  lands before the tag so `git show vX.Y.Z:
  CHANGELOG.md` shows the dated section, not the
  previous release).
- **PEP 639 license metadata (+ `setuptools>=77`
  floor):** `pyproject.toml` now declares
  `license = "Apache-2.0"` (the modern
  `License-Expression` form, replacing the
  `License :: OSI Approved :: Apache Software
  License` classifier which setuptools ≥ 77
  rejects when the `license =` field is set). 11
  canonical PyPI classifiers are added (Operating
  System, Intended Audience, Programming Language,
  Topic, Typing). The `[build-system]::requires`
  floor is bumped from `setuptools>=61.0` to
  `setuptools>=77` to make the PEP 639 minimum
  explicit.
- **Operator runbook
  (`docs/pypi_publishing_runbook.md`):** the
  one-time setup (PyPI Trusted Publisher + GitHub
  `pypi` Environment) and the per-release
  `gh workflow run` flow are documented with the
  exact PyPI form fields and the exact `gh`
  commands. Failure-mode runbook (§4) covers the
  pre-check failure, the sanity-check mismatch,
  `invalid-publisher`, duplicate uploads, wheel
  build failures, and the "release without
  publish" orphan risk.
- **CLI Boilerplate Generation v2 (ADR-053):** the
  `knt` CLI's templates are now aligned with the
  framework's current contracts. The historical
  `agent.py.jinja` template referenced the
  never-implemented `CapabilityPolicy` class; the
  `event.py.jinja` template imported
  `correlation_middleware` from the historical
  `core.correlation` path; the `tool.py.jinja`
  template emitted the pre-ADR-047 return type
  `Result[dict, Exception]`. All these are fixed.
  New templates: `consumer.py.jinja` (3-responsibility
  Redis Streams consumer pattern) and
  `config.py.jinja` (Pydantic Settings subclass
  inheriting the framework's `KNT_` env prefix).
  The `dispatcher.py.jinja` template now threads
  `redis` and `tool_router` through the
  `ReactiveDispatcher` constructor and supports a
  `with_supervisor` flag for the two-layer
  (Reactive + Cyclic) wiring. The `main.py.jinja`
  template likewise threads the two arguments
  through the dispatcher factory placeholder.
  All templates replace the Jinja
  `{# #}` SPDX comment (which was stripped at render
  time, defeating the REUSE 3.3 lint gate) with
  Python `#` comments (the header survives the
  render).
- **`knt upgrade` regeneration workflow (ADR-053):**
  the new sub-command has three modes
  (`check` / `apply <path>` / `apply-all [--force]`)
  that re-render the boilerplate against the current
  templates. The `check` mode is content-based
  (renders the template against the discovered
  context and `difflib.unified_diff`s the result).
  The `apply-all` mode respects local edits
  (skips files with drift + local modifications
  unless `--force` is passed). The `--check`
  mode is the canonical CI gate for "did the
  operator's framework version drift the
  boilerplate".

### Fixed
- **`scripts/update_version_badge.py` regex bug
  (caught by v0.11.0):** the regex was
  `^\[!\[\s*Version\s*\]` (looking for `[![Version]`
  with TWO opening brackets). The actual badge is
  `![Version]...` (ONE opening bracket). The bug
  meant the existing badge was never matched, so the
  script silently **appended** a new badge instead of
  **replacing** the old one. Fixed to
  `^!\[Version\]` (the canonical markdown image
  alt-text escape).
- **`scripts/readme_stats.py::_version_badge()`
  followed the latest tag, not the dev
  `__version__`:** when the working tree is dirty
  (mid-edit), `setuptools_scm` infers
  `0.11.1.dev0+g<sha>` to signal "not the tagged
  release". The badge used to pick `0.10.1`/`0.11.1`
  (the inferred next minor) instead of the actual
  `0.11.0` (the latest tag). The badge now derives
  from `git describe --tags --abbrev=0` (the tag)
  with a fallback to `__version__` when no tag is
  reachable. Tests updated to assert the tag-derived
  version.
- **`release.yml` ordering: CHANGELOG commit lands
  before the tag (caught by v0.11.0):** the original
  ordering ran `bump_version.py` (which creates the
  annotated tag at HEAD) **before** the
  `git commit CHANGELOG.md` step, so the tag pointed
  at the commit **before** the new dated section. The
  `v0.11.0` tag was therefore created with a
  CHANGELOG that still showed `[0.10.0]` as the latest
  entry. The workflow now commits the CHANGELOG,
  sets the committer identity, and **then** creates
  the tag (so the tag points at the commit with the
  new section).
- **`release.yml` committer identity (caught by
  v0.11.0):** the GitHub Actions runner does not
  ship with `user.name`/`user.email` configured by
  default, so `bump_version.py` failed with
  `empty ident name not allowed` on the
  `git tag -a vX.Y.Z` invocation. The fix is a
  dedicated `Set git committer identity` step with
  `env: GIT_AUTHOR_*` / `GIT_COMMITTER_*` (belt-and-
  braces) and `git config user.name`/
  `user.email` in the `run:` block. The identity is
  set **before** the tag step (whichever ordering
  is chosen by the workflow).

### Removed (docs)
- **`FMH_*` env-var references** (the pre-rename
  prefix from the `fmh_backend` / `fmh_agents`
  packages, see ADR-036): all references in the
  README, `REFERENCE.md`, `SECURITY.md`,
  `GETTING_STARTED.md`, `examples/05b_session_chat_ecs.py`,
  `examples/knt-cli/weather_platform/.env.example`,
  and `tests/agents/unit/tools/test_litellm_worker.py`
  were replaced with `KNT_*` (the canonical
  prefix in `infra.config._base.py`). The
  `FMH_CRYPTO_ENABLED=1` mention in `SECURITY.md`
  is also gone (the env var never existed in
  `src/`; the cryptographic event signing is
  opt-in via `settings.event_signing_enabled`).

### Tool-Adapter Pattern — `HttpClientLike` Protocol (ADR-047, DEBT §2.24):** the
  framework now owns the I/O boundary for async HTTP clients
  (`HttpClientLike` / `HttpResponseLike` in
  `src/kntgraph/infra/http/_client.py`). The
  `HttpxHttpClientAdapter` wraps `httpx2.AsyncClient` with a
  lazy import; verticals inject the adapter via DI. The
  framework-level Protocol catalogue (ADR-047 §2.2.4) now
  lists `LLMTransport` / `EmbeddingProvider` / `RedisLike` /
  `HttpClientLike` as the four I/O boundaries a ToolWorker
  can reuse.
- **CLI test suite collect-time skip (DEBT §2.25):** the
  `tests/unit/cli/` directory now ships a `conftest.py` that
  uses `collect_ignore_glob` to skip the directory at
  collect time when the optional `typer` dependency is
  missing. The pattern is the standard Python community
  fix for optional-dependency test directories. The
  `scripts/ci.py::_run_step` step now tolerates pytest
  exit code 5 ("no tests ran") on the `tests` step with a
  guard that the output mentions "no tests ran", so the
  CI gate passes in both the default (no `[cli]` extra) and
  the `uv sync --extra cli` configurations.
- **CC gate detects new blocks (DEBT §2.26):** the
  `gate_complexity` in `scripts/ci.py` previously detected
  only "block grew in CC" regressions. Blocks added by a
  refactor that landed above CC=10 silently passed the
  gate (10 new offenders were hidden from CI). The gate
  now flags `CC new offender: <key> = <N>` when a block has
  no baseline entry and CC > 10, with a hint that the
  operator must refactor or update the baseline before
  merging.

### Changed
- **Tool-Adapter Pattern — Workers refactored to typed errors
  (ADR-047, DEBT §2.24):** the `invoke` signatures of every
  existing `@tool_worker` in the codebase were tightened from
  `Result[dict, Exception]` to `Result[dict, ToolError]`
  (AGENTS.md §6.1). The original exception is preserved as
  `__cause__` on the `ToolError` for diagnostics.
  Affected Workers:
  - `LiteLLMToolWorker` (`src/kntgraph/agents/tools/llm.py`).
  - `OpenMeteoApi` (`examples/knt-cli/weather_platform/.../tools/open_meteo_api.py`).
    The Worker was also refactored to receive the new
    `HttpClientLike` via DI; the `httpx` import is no longer
    in the Worker's module path.
  - `SessionRecorderTool` (in `examples/05b_session_chat_ecs.py`
    and `examples/05c_session_chat_ecs_roles.py`).
  - `WeatherTool` (`examples/19_tool_worker_pattern.py`).
  - The `knt new tool` CLI template
    (`src/kntgraph/cli/templates/tool.py.jinja`).
- **ADR-047 §3.1 / §3.2 / §5 / §6.4 aligned with the canonical
  code:** the `LLMTransport` Protocol returns the LiteLLM-style
  dict (not a discriminated envelope), the `LLMResponse`
  dataclass is the LLM-side envelope the `LiteLLMToolWorker`
  returns to the `WorkerManager`, and the `AdapterResponse`
  base class proposal from §6.4 is deferred to ADR-049. The
  ADR **status** remains `Draft` (the §6.1 `StreamsWorker` /
  §6.2 cancellation follow-ups are still open; "Accepted"
  is gated on ADR-049).
- **Cyclomatic complexity — 10 offenders refactored to CC ≤ 10
  (DEBT §2.26):** all 10 functions over CC=10 in the previous
  baseline were broken into per-event-type dispatch tables
  (or single-responsibility helpers) and dropped to A/B
  rank. The radon baseline (`.radon-baseline.json`) was
  regenerated. The 10 refactors:

  | File | Function | CC before | CC after |
  | --- | --- | --- | --- |
  | `memory/profile.py` | `_fold_profile_events` | 18 | 4 |
  | `agents/role_systems/__init__.py` | `_BaseRoleSystem.__call__` | 16 | 8 |
  | `core/world/projection_memory.py` | `project_memory` | 13 | 4 |
  | `core/world/projection_memory.py` | `_fold_session` | 13 | 4 |
  | `core/world/projection_memory.py` | `_fold_profile` | 13 | 4 |
  | `core/world/projection_memory.py` | `_fold_continuity` | 13 | 4 |
  | `memory/session.py` | `_fold_session_events` | 11 | 4 |
  | `agents/tools/arg_validation.py` | `validate_args` | 11 | 4 |
  | `agents/tools/llm.py` | `LiteLLMTransportAdapter` | 11 | 5 |
  | `core/world/projection_tool_calls.py` | `overlay_tool_calls` | 11 | 4 |

  The shared pattern is the **dispatch table**:
  ``_HANDLERS: dict[str, Callable[[Event, dict], None]]``
  with one small handler per event type; the fold itself
  is a linear ``for`` loop. Net effect: ``avg 2.56 → 2.49``
  CC, ``237 → 237`` A-rank files (MI), ``1263 → 1309`` CC
  blocks (more, smaller).

### Removed
- **Raw Redis client constructors (F5 cleanup / Breaking):**
  - Removed backward-compatibility wrappers from `EventLog`, `IncrementalWorldStore`, `SessionManager`, `ProfileManager`, and `ContinuityManager` constructors. They now strictly require their Protocol-compliant storage adapters (`EventLogStorage`, `WorldCheckpointStorage`, `ShortMemoryStorage`) instead of accepting raw Redis clients directly. Updated all test files and call sites accordingly.

### Added
- **Pure ECS Role Architecture (ADR-039):**
  - Introduced `RoleComponent` as a pure, immutable data component to store agent personas, instructions, and permitted tool inventories.
  - Introduced `IntentComponent` to model in-flight user intent requests inside the ECS World projection.
  - Implemented `IntentResolutionSystem` as a pure `WorldSystem` to process pending intents, perform Zero-Trust security checks (`ToolACL`), and check semantic capability permissions.
  - Added comprehensive unit tests in [test_resolution.py](file:///home/adriano/Projects/kinetgraph/kinetgraph/tests/agents/unit/roles/test_resolution.py) validating security constraints, semantic capabilities, and fail-fast scenarios.
- **Messaging Ingestion Proposal (ADR-040):**
  - Proposed `--use-intent-messaging` CLI option for asynchronous message-based ingestion.
  - Documented three ingestion models (HTTP-only, Messaging-only, Hybrid) and detailed how a background consumer can ingest intents concurrently to the `EventLog`.
- **Derived component preservation (ADR-044 + 05b shim):** the
  default domain projection's `_apply_event` now preserves
  a closed set of **derived component keys** (string keys
  `tool_requests` / `tool_completions` and class keys
  `SessionComponent` / `ProfileComponent` /
  `ContinuityComponent`) across a domain fold. The previous
  rule replaced the entire `components` dict on every
  domain event, which clobbered the tool-call overlay slots
  AND the memory components installed by the hydration
  projection (ADR-042 §6.1) on the next domain event. The
  fix is opt-in by key: a domain event's own payload still
  replaces the component keyed by `event.event_type` (the
  existing last-event-wins contract, pinned by
  `test_domain_replaces_components` in
  `tests/unit/test_world.py`); unrelated derived components
  survive. This unblocks the example 05b hydration shim
  end-to-end.
- **Example 05b shim closed (DEBT §2.18):** the projection
  shim in `examples/05b_session_chat_ecs.py` is now
  end-to-end correct. The `SessionChatSystem` reads
  `SessionComponent` from the hydrated view, emits a
  `tool.chat_llm.requested` event on a new user intent,
  and emits two `tool.session_recorder.requested` events
  (append_user + append_assistant) when the chat_llm
  completion lands. 8 unit tests in
  `tests/agents/unit/test_example_05b_shim.py` cover the
  shim installation, the hydration contract (SessionComponent
  is installed on the view), the tool-call overlay accumulation
  contract (request persists across ticks), and the full
  chat round-trip (request → completion → recorder).
- **`@tool_worker` forward-reference resolution (ADR-043 follow-up):**
  the `@tool_worker` decorator's Pydantic schema extraction
  now resolves forward-reference string annotations via
  `importlib.import_module(cls.__module__)` instead of the
  (non-existent) `cls.__globals__`. Without this, classes
  using `from __future__ import annotations` with a
  Pydantic model parameter produced an empty schema
  (`{"title": "Payload"}` instead of `{"$ref": "#/$defs/..."}`).
  Regression test: `test_tool_worker_with_pydantic_model`
  in `tests/unit/tools/test_worker.py`.
- **Role → ECS migration (ADR-039 + ADR-043 + ADR-044 follow-up):**
  new module `src/kntgraph/agents/role_systems/` provides
  the event-driven `WorldSystem` counterparts to the
  legacy `ChatRole` / `PlannerRole` / `SummarizerRole` /
  `PersonalizedRole`:

    - `ChatRoleSystem` — reads `SessionComponent` from
      the `AgentView`, emits `tool.chat_llm.requested`
      with the role's `SYSTEM_PROMPT` and the formatted
      transcript, parses the LLM's response into a
      `ChatReply` and emits `chat.reply.generated`.
    - `PlannerRoleSystem` — reacts to `plan.request`
      events, emits `plan.generated` with a typed
      `Plan` payload.
    - `SummarizerRoleSystem` — reacts to
      `summary.request` events, emits
      `summary.generated` with a typed `Summary`.
    - `PersonalizedRoleSystem` — reacts to
      `personalized.request` events, emits
      `personalized.reply.generated` with the raw text.

    The systems REUSE the legacy role's `SYSTEM_PROMPT`
  and input-formatting helpers so the prompt engineering
  lives in one place; the migration is a thin port from
  the synchronous `await role.reply()` to the
  event-driven `system(world)` cycle. The dispatcher's
  event loop is NOT blocked while the LLM runs. 9 unit
  tests in
  `tests/agents/unit/roles/test_role_systems.py` cover
  the request/completion cycle for all four roles.
  Reference example:
  `examples/05c_session_chat_ecs_roles.py` (the
  canonical migration of `ChatRole` end-to-end,
  including a `SessionRecorderRoleBridge` that persists
  the turn via the `session_recorder` tool).
- **Tier 1 cleanup (post-ADR-045):**

    - `tests/conftest.py` trimmed: removed
      `MockRedis` / `MockPubSub` / `MockPipeline` and
      the 7 derived fixtures (`fake_redis`,
      `fake_redis_pipeline`, `redis_with_pubsub`,
      etc.) that were left over from the pre-ADR-042
      era. ~220 lines deleted. Verified: the kept
      fixtures (`reset_correlation_context`,
      `reset_settings_cache`) cover the only
      autouse requirements of the suite.

    - `src/kntgraph/agents/tools/llm_transport.py`
      removed: the file was a back-compat shim that
      re-exported from
      `src/kntgraph/tools/llm_transport.py` (the
      canonical location). No external callers in the
      repository or in `examples/`. The package
      `__init__.py` now imports from the canonical
      module directly. Docstring in
      `agents/tools/llm.py` updated to point to the
      canonical path.

    - 16 unit tests added in
      `tests/unit/core/test_projection_memory.py`
      covering the `project_memory` projection
      (closes DEBT §2.15 item 3): single-tick and
      multi-tick fold for `SessionComponent` /
      `ProfileComponent` / `ContinuityComponent`,
      multi-agent projection, and base-component
      preservation across ticks. The new tests
      uncovered two latent bugs which were fixed
      in the same change: `project_memory` now
      accepts `base_views=None` (default: empty
      dict — was required), and `_fold_profile` /
      `_fold_continuity` now reuse the base
      component when the incoming batch has no
      event of the corresponding type (matching the
      `_fold_session` behaviour; previously the base
      component was discarded on every tick).

    - `docs/quickstart.md` §4 updated: the first
      user-facing code example now uses
      `LiteLLMToolWorker` + `WorkerManager.invoke(
      "chat_llm", ...)` (the new canonical pattern
      from ADR-043) instead of the deprecated
      `LiteLLMTool` direct call. A note about the
      deprecation and the migration target (v0.9.0)
      is included.

    - CHANGELOG `[0.8.0] ### Known issues` cleared:
      the three stale items (Example 05b WIP,
      synchronous Role LLM calls, TTL-based
      eviction) have all been delivered (DEBT
      §2.18, §2.20, §2.21) and now live in
      `[Unreleased]`. The section is kept as a
      pointer, not a TODO list.
- **Slot GC for the TTL sweeper (ADR-045 follow-up;
  DEBT §2.21):** the `ReactiveDispatcher` now
  closes the memory leak in the tool-call slot. The
  legacy code path had two structural issues that
  prevented the orphan request from being evicted
  in the same tick the sweeper detected it:

    - The `dispatch_once` short-circuit
      (`if not new_events: return 0`) skipped the
      systems pipeline on ticks where the EventLog
      had no new events. The TTL sweeper emits its
      `tool.<name>.failed` events in those very
      ticks (the orphan request was emitted several
      ticks earlier; the current tick has no
      activity on the log).
    - The first overlay pass
      (`_fold_with_filter`) runs BEFORE the systems
      and never sees the `failed` events. The
      completion-driven eviction rule in
      `overlay_tool_calls` only fires when the
      matching completion lands in a next tick's
      batch.

  The fix:

    - **Systems run on every tick.** The
      `dispatch_once` short-circuit is replaced
      with a no-op fold + full systems pipeline;
      the cursor advances only when the EventLog
      has new events.
    - **Post-systems re-fold
      (`_fold_with_systems`).** The
      `overlay_tool_calls` projection is re-applied
      with the system-emitted events as input. The
      `tool.<name>.failed` event joins the slot as
      a completion, and the completion-driven
      eviction rule removes the orphan request in
      the same tick.
    - **Re-fold is opt-in.** `_fold_with_systems`
      short-circuits when `system_events` has no
      `tool.*` event, so a non-tool batch pays zero
      for the second pass (ADR-044 §2.4 "no
      allocation for non-tool batches"
      optimisation preserved).

  6 new unit tests in
  `tests/unit/runner/test_reactive_dispatcher_ttl_gc.py`
  cover: orphan eviction in the same tick, fresh
  request preserved, opt-out path (no sweeper = no
  GC), cheap non-tool batches, no GC when systems
  emit nothing, and router fan-out of the
  TTL-failure event. 1811 unit tests pass (+6 vs
  the 1805 baseline).
- **Tool-call request TTL (ADR-045):** the
  `ToolCallRequest` component has a new
  `expires_at: Optional[datetime]` field (computed at
  materialisation time as
  `requested_at + ttl_seconds`). A new
  `ToolCallTTL` dataclass in
  `core/world/components.py` carries the per-tool
  TTL config (default 5 minutes; per-tool override
  via `per_tool_ttls`). The
  `overlay_tool_calls` projection now threads the
  `ToolCallTTL` and SETS `expires_at` on each new
  request (the overlay remains pure — it does NOT
  enforce the TTL). A new
  `ToolCallTTLSweeperSystem` (in
  `runner/tool_call_ttl_sweeper.py`) is a
  `WorldSystem` that walks the `tool_requests` slot
  once per tick and EMITS `tool.<name>.failed` for
  every stale request (the dedup is in-memory via
  `_emitted_failures`). The
  `ReactiveDispatcher` auto-registers the sweeper
  when the operator passes a `tool_ttls=ToolCallTTL()`
  config (opt-in; default is no TTL enforcement, for
  back-compat with the legacy behaviour). 9 unit
  tests in
  `tests/unit/runner/test_tool_call_ttl_sweeper.py`
  cover the request/completion cycle, dedup,
  multi-agent, empty world, and the legacy bare
  `tool.requested` form. ADR-045 was revised after
  the original draft (inline TTL eviction in the
  overlay) was rejected: the sweeper system
  separates concerns (the overlay stays pure; the
  sweeper handles the I/O) and the failure event is
  observable by downstream systems.
- **Examples 01-07 cleanup (ADR-043 + ADR-039
  follow-up; DEBT §2.17 + §2.20):**

    - `examples/01_llm_basic.py` migrated to
      `LiteLLMToolWorker`: one worker instance +
      `await worker.invoke(system=..., user=...,
      idempotency_key=...)` (the new canonical
      pattern). The call signature is the same; the
      return envelope is now a JSON-serialisable
      `dict` (the same shape the `WorkerManager`
      consumes in the production path; the example
      calls the worker directly without the
      `WorkerManager` infrastructure because the
      example is a one-shot script).
    - `examples/02_llm_with_rate_limit.py` removed:
      the `LiteLLMToolWorker` does not own a
      `rate_limiter` / `cost_budget` (those were
      `LiteLLMTool` Tool-class concerns; the worker
      is a stateless callable that runs in a
      process pool).
    - `examples/03_role_usage.py` removed: the
      concept of a `Role` as a synchronous wrapper
      around `LiteLLMTool` was superseded by the
      ECS path (ADR-039 + ADR-044):
      `ChatRoleSystem` / `PlannerRoleSystem` /
      `SummarizerRoleSystem` /
      `PersonalizedRoleSystem` in
      `src/kntgraph/agents/role_systems/`.
    - `examples/04_reactive_system_with_llm.py`
      removed: the canonical reactive + LLM
      example is `examples/05b_session_chat_ecs.py`
      and `examples/05c_session_chat_ecs_roles.py`.
    - `examples/05_session_chat.py` removed: the
      legacy session chat pattern was the basis
      of the 05b shim (DEBT §2.18 closed). The
      canonical session chat example is 05b/05c.
    - `examples/06_profile_preferences.py` removed:
      the legacy `PersonalizedRole` was ported to
      `PersonalizedRoleSystem` (DEBT §2.20); the
      canonical example is 05c.
    - `examples/07_caching_transport.py` removed:
      the `CachingLLMTransport` decorator is still
      supported (unchanged in
      `agents/tools/cache.py`) but the example
      is no longer a `LiteLLMTool` example; a
      custom-transport snippet in the docs is
      a better place for that pattern.

  2 new unit tests in
  `tests/unit/examples/test_example_01_migration.py`
  cover the source-level migration (no
  `LiteLLMTool` import) and the runtime contract
  (transport called once; `idempotency_key`
  matches the example's stable prefix). 1813 tests
  pass (+2 vs the 1811 baseline).

- **Deprecation removal: `LiteLLMTool`,
  `ToolInvoker`, `kntgraph.agents.roles` (v0.9.0
  breaking change).**

    The deprecated Tool path was removed in
    v0.9.0:

      - **`LiteLLMTool`** (the legacy
        ``Tool``-Protocol wrapper around LiteLLM)
        was REMOVED. The canonical path is
        ``LiteLLMToolWorker``
        (``@tool_worker(name="chat_llm")``,
        ADR-043). The worker runs in the
        ``WorkerManager``'s
        ``ProcessPoolExecutor`; the dispatcher's
        event loop is no longer blocked by the
        LLM call.
      - **`ToolInvoker`** (the legacy
        ``EventLog``-driven orchestrator) was
        REMOVED. The canonical orchestration
        path is the ``WorkerManager`` consuming
        ``tool.<name>.requested`` events from
        a Redis stream; the ``@tool_worker``
        decorator handles the worker-class
        registration, schema extraction, and
        cross-tick correlation via
        ``causation_id`` (= the
        ``request_event_id``).
      - **`kntgraph.agents.roles`** package
        (containing ``ChatRole`` / ``PlannerRole``
        / ``SummarizerRole`` / ``PersonalizedRole``
        / ``SemanticRoutingRole`` /
        ``IntentResolutionSystem`` /
        ``RoleComponent`` / ``IntentComponent``)
        was REMOVED. The canonical
        ECS-shaped replacements live in
        ``src/kntgraph/agents/role_systems/``:
        ``ChatRoleSystem`` / ``PlannerRoleSystem``
        / ``SummarizerRoleSystem`` /
        ``PersonalizedRoleSystem``.
      - **`agents/tools/cache/`** package
        (containing ``CachingLLMTransport`` and
        Redis/in-memory cache adapters) was
        REMOVED. The caching transport was a
        ``LiteLLMTool``-specific decorator; a
        future iteration can add a similar
        transport-agnostic cache adapter if
        needed.
      - **`agents/tools/llm_transport.py`**
        shim was REMOVED. The canonical path
        is ``kntgraph.tools.llm_transport``.

    **Prompt extraction**: the ``SYSTEM_PROMPT``
    constants, the Pydantic output schemas
    (``ChatReply`` / ``Plan`` / ``Summary``), the
    ``format_chat_history`` helper, and the
    ``build_personalized_system_prompt`` helper
    were extracted from the legacy roles into
    ``src/kntgraph/agents/role_systems/_prompts.py``
    so the prompt engineering lives in one place
    and the role systems have a single source of
    truth.

    **CLI template** (``src/kntgraph/cli/templates/dispatcher.py.jinja``)
    was updated: the legacy
    ``IntentResolutionSystem(registry)`` reference
    in the generated ``build_<context>_dispatcher``
    was replaced with an empty ``systems = []``
    placeholder (per-role ``WorldSystem``
    instances are wired by the context's agents).

    **Examples removed** (3):
    ``examples/11_tool_invoker.py``
    (ToolInvoker end-to-end demo),
    ``examples/12_semantic_routing.py``
    (semantic routing + arg extraction demo,
    used the legacy ``ToolInvoker`` +
    ``SemanticRoutingRole``),
    ``examples/13_multi_agent.py`` (multi-agent
    approval flow, used the legacy
    ``IntentResolutionSystem``).

    **Tests removed** (16 files, ~6k lines):
    ``tests/agents/unit/roles/`` (9 files:
    ``test_base``, ``test_chat``,
    ``test_deprecation``, ``test_parsing``,
    ``test_personalized``, ``test_planner``,
    ``test_resolution``, ``test_semantic_router``,
    ``test_summarizer``),
    ``tests/agents/unit/tools/test_llm.py``,
    ``tests/agents/unit/tools/test_llm_settings.py``,
    ``tests/agents/unit/tools/test_cache.py``,
    ``tests/agents/unit/tools/test_redis_cache_adapter.py``,
    ``tests/agents/unit/tools/test_invoker_helpers.py``,
    ``tests/unit/tools/test_invoker*.py`` (3),
    ``tests/integration/tools/test_invoker.py``,
    ``tests/integration/tools/test_litellm_transport.py``.

    **1566 tests pass** (vs the 1813 baseline
    = 247 fewer; net change is the 247 legacy
    tests removed minus the 0 new tests; the
    role_systems and ttl_sweeper tests survive
    and run green).

- **Build cleanup + AGENTS.md scaffold (DEBT
  §2.22).**

    - **`build/` artifact removed.** The 2 MB
      `build/` directory (a stale
      `python -m build` artifact) was deleted
      from the repo. `build/` is already in
      `.gitignore` (line 11); the directory
      was not tracked by git, but the on-disk
      presence was noise. Future builds will
      land in the same path; the gitignore
      entry keeps them out of tracking.
    - **`scratch_replace_redis_url.py`** and
      **`scratch_run_all.py`** removed from
      git tracking (`git rm --cached`; the
      on-disk files remain). Two one-off
      debug helpers that were historically
      versioned but are not part of the
      production code. New scratch scripts
      should live in `scripts/` (or
      `/tmp/opencode/`) so the `__init__.py`
      layout and the gate's test discovery
      stay clean.
    - **`AGENTS.md` created** (at the repo
      root). The conventions document
      referenced by the test docstrings
      (`AGENTS.md §1`, `§2`, `§6`, `§7`,
      `§9`, etc) was missing — the
      conventions lived implicitly in
      `CONTRIBUTING.md` and the tests'
      docstrings, but the single source of
      truth file did not exist. The new
      `AGENTS.md` is the canonical reference:
      type discipline (`Any` / `object`
      exceptions), no-compat-shims (removal-
      target contract), 500-line file
      guideline, typed errors (`Result[T, E]`
      + typed `*Error`), behaviour tests, the
      single CI gate (the 9-step
      `scripts/ci.py`), prose language
      (English), branch policy (AI agents do
      not push or create branches), and the
      env vars + local-services reference.

- **REUSE 3.3 license compliance cleanup (DEBT
  §2.23).**

    - **`reuse` gate added to `scripts/ci.py`.**
      `step_reuse()` was defined in
      `scripts/ci.py` but missing from the
      `ALL_STEPS` dict; the gate was
      effectively a no-op before this
      cleanup. The dict now registers
      `"reuse": step_reuse()` between
      `complexity` and `pyright`; the
      `--only reuse` flag now works in
      isolation for local iteration. The
      `AGENTS.md` and `CONTRIBUTING.md`
      documentation was updated to reflect
      the 9-step gate (the `CONTRIBUTING.md`
      table was out of date — it listed 8
      steps; the new table has 9 with
      `reuse` between `complexity` and
      `pyright`).
    - **Invalid SPDX expression** in
      `scripts/quality_report.py` fixed: the
      `render_markdown` function embedded a
      markdown template string that REUSE
      parsed as an invalid license
      expression (the literal "SPDX-License-
      Identifier: Apache-2.0" with the
      trailing Python comma). Fixed by
      wrapping the template's SPDX header in
      `REUSE-IgnoreStart` / `REUSE-IgnoreEnd`
      comments.
    - **Missing SPDX headers** added to 55
      files: `CHANGELOG.md`, 8 ADRs
      (ADR-038 through ADR-045), 3 docs,
      3 `dev-servers/` files (2
      docker-compose YAML + 1 redis.conf),
      9 `examples/` files (the 2 missing
      examples 18/20 plus 7
      `knt-cli/weather_platform` files
      including a `pyproject.toml`,
      `.env.example`, and `uv.lock`), 6
      `src/kntgraph/cli/` files, 9
      `cli/templates/` Jinja files (using
      `{# ... #}` Jinja comments), 1
      `scripts/export_kntgraph.py`, 1
      `tests/agents/unit/conftest.py`, 7
      `tests/unit/cli/test_*.py`,
      `.gitignore`, the top-level `uv.lock`,
      and the 2 `scratch_*.py` debug
      helpers.
    - **Verification**: 521 / 522 files
      compliant (was 466 / 522); the
      `scripts/ci.py --only reuse` gate
      now passes; the full suite (1566
      tests) is unchanged; `ruff check`
      and `ruff format --check` are clean.

### Changed
- **Traceability Enforcement (ADR-037 / ADR-039):**
  - Enabled explicit `CorrelationContext` propagation in `IntentResolutionSystem` across all success (`tool.<name>.requested`) and failure (`intent.validation_failed`) event paths to guarantee end-to-end auditability.
- **CLI Bounded Context Template:**
  - Updated `knt new context` templates to automatically wire `ToolRegistry` and `IntentResolutionSystem` into the generated dispatcher files.
- **Documentation Updates:**
  - Marked [ADR-006 (Tool-Role Separation)](file:///home/adriano/Projects/kinetgraph/kinetgraph/ADRs/ADR-006-Tool-Role-Separation.md) as **Superseded by ADR-039** to replace tool wrappers with the pure data component model.

### Fixed
- **Tool-call overlay canonical form:** The `overlay_tool_calls`
  projection and the `_has_tool_events` helper now recognise the
  canonical `tool.<name>.<suffix>` form (ADR-036) in addition
  to the legacy bare `tool.<suffix>` form. 3 regression tests
  in `tests/unit/runner/test_reactive_tool_projection.py`.
- **Tool-call overlay multi-tick slot loss (ADR-044):** the
  `overlay_tool_calls` projection now **accumulates** requests
  and completions across ticks rather than rebuilding the
  slot from the current batch only. A request emitted in
  tick N remains visible in the `tool_requests` slot in
  tick N+K; it is **evicted** only when a matching
  `tool_completions` entry lands in a subsequent tick
  (Option B, completion-driven eviction). The
  `_apply_event` helper now preserves the `tool_requests` /
  `tool_completions` slots when the incoming event is a
  tool event (so the `World.with_event` chain between
  ticks no longer drops the slot before the overlay runs).
  The `SolutionExtractorSystem` was updated to iterate
  `completions` (source of truth for "finished") and
  look up the request from the (possibly evicted) slot.
  2 multi-tick acceptance tests in
  `tests/unit/runner/test_reactive_tool_projection.py`
  (request persists across batches, unrelated completion
  doesn't evict it). 1 fix-test in
  `tests/unit/core/test_projection_tool_calls.py`
  (request + completion in the same batch: request is
  preserved for the system to react to).
- **ADR-044 (Tool-call Overlay Accumulation):** full ADR
  with the option analysis (rebuild vs. accumulate vs.
  TTL), the chosen approach (Option B, completion-driven
  eviction), the `_apply_event` preservation rule, the
  multi-tick acceptance tests, and the follow-up
  ADR-045 (TTL-based eviction for orphaned requests).


## [0.10.0] — 2026-07-30

### Removed (Breaking)
- **`_legacy_principal` fallback in `RedisAPIKeyVerifier`
  (ADR-017 §7.3).** The pre-ADR-017 plain-string
  binding format (e.g. `b"tenant-A.agent-1"` stored
  under `knt:api:keys:<sha256>`) is no longer accepted.
  Such bindings are now rejected as
  `AuthError(kind="malformed", message=...)` with a
  remediation hint pointing to
  `scripts/migrate_principals.py --apply`.

  **Migration**: operators with pre-ADR-017 plain-string
  bindings MUST run the migration script before
  upgrading to 0.10.0:

      # Dry-run (prints what would change; safe)
      python scripts/migrate_principals.py

      # Apply (writes the JSON Principal form to Redis)
      python scripts/migrate_principals.py --apply

  The script delegates to `Principal.from_agent_id`
  for the single-tenant derivation (no duplicated
  heuristic). Idempotent; running twice is a no-op.

  **Affected code**:
  - `src/kntgraph/api/_auth/_helpers.py`: `_legacy_principal`
    removed (only `_digest` / `_decode` remain).
  - `src/kntgraph/api/_auth/_verifier.py`: fallback
    replaced by `Err(AuthError("malformed", ...))`.
  - `src/kntgraph/api/auth/__init__.py`: re-export
    removed; `__all__` trimmed.
  - `scripts/migrate_principals.py`: refactored to
    use `Principal.from_agent_id` as the single
    source of truth for tenant derivation.
  - `tests/unit/security/test_rbac.py`: legacy
    helper tests deleted; new
    `test_redis_verifier_rejects_legacy_string`
    documents the new (reject) behaviour.

  **KNT_AUTH_MODE flag**: was never implemented (the
  flag is aspirational per ADR-017 §2.4 / §7.1; no
  operator could depend on it). The wire-format
  detection in `_verifier.py:155-180` is the only
  path that distinguishes JSON from legacy. Closing
  this removal also retires that pretense: from 0.10.0
  onward, "legacy" is unambiguously the wire-format
  fallback (now removed).

### Added
- **Zero Token Architecture support (ADR-049).**
  Two new ECS-shaped systems compose with the
  `ReactiveDispatcher` to short-circuit LLM calls
  when deterministic answers are available.
  - `RuleBasedChatSystem`
    (`src/kntgraph/agents/role_systems/_rule_based.py`):
    matches per-tenant rules (`tenant_id`,
    `persona_pattern`, `message_pattern`, `response`,
    `priority`) against `user.intent` events and emits
    `chat.reply.generated` directly. Wire format is
    identical to `ChatRoleSystem` (the LLM path), so
    downstream consumers cannot tell the difference.
    Rules can be loaded from YAML via
    `register_from_yaml` (sample at
    `examples/_data/zta_rules.yaml`).
  - `SolutionLookupSystem`
    (`src/kntgraph/agents/memory/solution_lookup.py`):
    read-side cache for the Solution tier (ADR-010).
    Walks the world's `tool_requests` slot; on a
    `(tool_name, params_fingerprint)` hit with
    `confidence >= min_confidence` and a tool in the
    allowlist, synthesises a `tool.<name>.completed`
    event with the cached payload. Pluggable via the
    `SolutionStoreLike` Protocol — two shipped
    implementations: `InMemorySolutionStore` (tests
    + example `09b`) and `RedisSolutionStore`
    (production, this release).
  - `RedisSolutionStore`
    (`src/kntgraph/infra/redis/_memory/_solution.py`):
    Hash-backed Redis adapter for the Solution cache.
    One Hash per tool (`knt:solution:<tool_name>`);
    field = `params_fingerprint`; value = JSON
    `CachedSolution`. Built-in TTL knob
    (`Settings.solution_ttl_seconds`). Fail-open on
    Redis errors (the read side degrades to a miss so
    the LLM fallback takes over). Factory:
    `create_solution_storage(...)`. Reaches
    `settings.solution_ttl_seconds` (default `None` =
    no TTL; Solutions are explicitly invalidated by
    the operator).
- **ReactiveDispatcher drain fix (ADR-049 §2.1)**: the
  dispatcher now invokes every registered system on
  every tick when a system has unconsumed
  ``_pending_results`` (the lookup system's contract
  is "the next ``__call__`` returns the queued
  completions from the previous tick's
  ``run_pending_lookups``"). Without this fix the
  synthetic completion never landed in the EventLog
  on idle ticks. Regression test:
  `tests/unit/runner/test_reactive_dispatcher_drain.py`.
- **Role systems refactor**: `_BaseRoleSystem` +
  `_emit_chat_completion` extracted to
  `src/kntgraph/agents/role_systems/_base.py` so the
  rule-based and LLM paths can share the request /
  completion wire format without circular imports.
- **`docs/zta.md`** maps the four ZTA principles to
  kntgraph components and walks the hybrid dispatcher
  pattern.
- **`examples/09b_solution_lookup_zta.py`** is the
  end-to-end reference (in-memory store): rule-based
  hit, two solution cache hits, and one miss. No LLM
  is called.
- **`examples/09c_solution_lookup_zta_redis.py`** is
  the Redis-backed variant. Seeds the
  `RedisSolutionStore` with two Solutions and walks
  the same dispatcher path; surfaces the
  `tool.<name>.completed` events AND the operator-
  side cache audit (`iter_keys` / `read_all`).

### Changed
- **CLI command consistency (ADR-050).** Three
  mechanical improvements to the `knt` CLI:
  - `init` is now a sub-Typer with a `project` sub-
    command (`knt init project <name>`). The
    pre-ADR-050 flat form (`knt init <name>`) is
    removed in this cycle (no deprecation shim —
    see ADR-050 "Deprecation note"). The full
    surface is uniform: every top-level command is
    a namespace (`init project`, `new <artifact>`,
    `keys generate`).
  - `--routing-mode` is a Typer `Enum` (`external` /
    `autonomous` / `collaborate`). The imperative
    `valid_modes` set + hand-written error message
    are gone; Typer auto-lists the valid choices in
    `--help` and rejects unknown values.
  - `_templates.render_template(name, ctx)` helper
    in `src/kntgraph/cli/_templates.py`. Replaces
    7 sites where `Environment(loader=...)` was
    instantiated per command. I/O stays at the
    call site (the helper is pure).

### Removed (Breaking)
- **`knt init <name>` flat form.** The pre-ADR-050
  command shape is removed. Use
  `knt init project <name>` instead. The
  `README.md` and `docs/cli_guide.md` examples are
  updated. Typer prints `No such command 'foo'`
  when the old form is used. The change is the
  deliberate outcome of ADR-050 §"Deprecation note"

### Added (ADR-051, PR 1 + PR 2)
- **Release versioning via git tags + `setuptools_scm`**
  (ADR-051). The project's version is now the
  **git tag** (``vX.Y.Z``, PEP 440). The
  `pyproject.toml::version` field is removed; the
  ``[project]`` table has ``dynamic = ["version"]``
  and the ``[tool.setuptools_scm]`` table writes
  ``src/kntgraph/_version.py`` at install time.
  ``kntgraph.__version__`` is exposed from the
  generated file (with a ``"0.0.0+unknown"``
  fallback for source installs without
  ``setuptools_scm``).
- **CI step `check_version` (10th gate).** Fails
  the build when the installed version is older
  than the latest tag. Run ``uv sync`` to refresh
  after a new tag.
- **CI step `bump_dry_run` (11th gate).** Asserts
  the bump-version logic is sane by computing
  (but not creating) the next major version.
- **``scripts/bump_version.py``**. Reads the
  current tag, computes the next version per
  ``--level {major,minor,patch}``, and creates
  the tag locally with ``git tag -a vX.Y.Z -m
  "Release vX.Y.Z"``. Idempotent (refuses to
  recreate an existing tag). ``--dry-run`` mode
  prints the next version without touching the
  git history.
- **Retroactive tags** for ``v0.7.0``, ``v0.8.0``,
  ``v0.10.0`` so ``git log v0.8.0..v0.10.0`` and
  ``uv sync`` work as expected before the next
  release. The ``0.9.0`` release was never
  documented in ``CHANGELOG.md`` and has no tag.
- **``CONTRIBUTING.md::Release checklist``** is
  the canonical 6-step ritual for cutting a
  release. PyPI publishing remains out of scope
  (ADR-052).
- **``.github/workflows/release.yml`** automates
  the release: ``workflow_dispatch`` with a
  ``level`` input (major / minor / patch); the
  workflow runs ``bump_version.py`` (dry-run
  first as a guard), ``changelog_release.py``
  (moves `[Unreleased]` to a dated section),
  commits, pushes the tag, and opens the GitHub
  Release with the dated section as the body.
  Manual trigger only (no auto-on-PR); the
  operator retains control of the release
  cadence.
- **``scripts/update_version_badge.py``** keeps
  the README version badge in sync with
  ``kntgraph.__version__`` (derived from the
  git tag). The badge is a shields.io image
  with the format
  ``![Version](https://img.shields.io/badge/version-X.Y-Z-blue)``;
  the ``+g<sha>`` and ``.devN`` suffixes that
  ``setuptools_scm`` adds when the working tree
  is past the latest tag are stripped so the
  badge always shows a clean semver triple.

### Fixed
- **``scripts/quality_report.py`` reads the
  version from ``kntgraph.__version__``** (the
  ADR-051 source of truth), not from
  ``pyproject.toml::version`` (which was removed
  in ADR-051 PR 1). The new ``get_version()``
  helper reads the live import; the new
  ``_format_version_for_report()`` strips the
  ``.devN+g<sha>`` suffix so the
  ``docs/quality.md`` header shows a clean
  ``X.Y.Z``. 4 new tests cover the contract.

### Added (ADR-052, draft)
- **ADR-052: PyPI publishing via Trusted
  Publishing (PEP 740).** Drafted (Status:
  Proposed). The ADR covers: package name
  (``kntgraph``, currently unregistered on
  PyPI); first release (no retroactive
  publishing — the next release is the first
  PyPI release); workflow split (the original
  draft had a single ``release.yml`` with a
  ``publish: yes|no`` input; the implementation
  decision was to split into two workflows
  because PyPI's Trusted Publisher binding is
  per-workflow and the two responsibilities have
  different blast radii and re-rodability).
  - ``.github/workflows/release.yml`` cuts the
    tag and opens the GitHub Release
    (unchanged from ADR-051 PR 4).
  - ``.github/workflows/publish.yml`` is the
    new workflow: ``workflow_dispatch`` with a
    ``tag`` input; the operator passes an
    existing tag (``v0.11.0``); the workflow
    builds the wheel from the checked-out tag,
    sanity-checks ``__version__`` against the
    tag, runs ``uv build --wheel``, and uploads
    via ``pypa/gh-action-pypi-publish``. The
    ``pypi`` GitHub Environment (with
    "required reviewers") is the human gate.
  - 13 contract tests in
    ``tests/scripts/test_workflow_split.py``
    enforce the split (``release.yml`` contains
    no PyPI action; ``publish.yml`` contains no
    tag-cut step; the two workflows are
    disjoint).
  (the shim was cut from scope because the
  Typer/sub-Typer interaction does not allow a
  flat command and a sub-Typer to share the same
  name).

## [0.8.0] — 2026-07-14

### Added
- **Memory components (ADR-042):** `SessionComponent`,
  `ProfileComponent`, `ContinuityComponent` in
  `src/kntgraph/core/components/memory.py`. Frozen dataclasses
  installed on the `AgentView` by the hydration projection.
- **Memory hydration projection (ADR-042 §6.1):**
  `src/kntgraph/core/world/projection_memory.py::project_memory`.
  Pure fold of `session.*` / `profile.*` / `continuity.*` events
  into the three components. Multi-tick safe (preserves the
  base component when the current batch has no memory events).
- **Example 05b (`examples/05b_session_chat_ecs.py`):** WIP
  reference implementation of the ADR-042 §6.1 hydration
  pipeline. Runs a reactive system that reads
  `SessionComponent` from the `AgentView` (no Redis I/O in
  the system). The chat round-trip is the canonical pattern;
  the example does not yet persist a full multi-turn chat
  end-to-end (see DEBT.md §2.18 for the open work).
- **`LiteLLMToolWorker` (ADR-043):** New
  `@tool_worker(name="chat_llm")` implementation of the LLM
  bridge. Runs in the `WorkerManager`'s `ProcessPoolExecutor`;
  the dispatcher event loop is not blocked while the LLM
  responds. Returns a JSON-serialisable dict with `text` /
  `model` / `usage` / `finish_reason` / `cost_usd` / `latency_ms`.
  7 unit tests in `tests/agents/unit/tools/test_litellm_worker.py`.
- **ADR-042 (Memory Model Exposure):** Full ADR (sections
  §1-9) covering the Session/Profile/Continuity components,
  the hydration pipeline, the 3-layer tool-calling enforcement,
  the sequence diagram (T0-T2+), and the acceptance checklist.
- **ADR-043 (LiteLLM worker migration):** Migration plan for
  the LLM tool from the legacy `Tool` Protocol to the
  `@tool_worker` pattern. Deprecates `LiteLLMTool` (removal
  target v0.9.0) and `ToolInvoker` (removal target v1.0.0).

### Changed
- **Canonical `tool.<name>.<suffix>` form (ADR-036):** ADRs
  034, 036, 037, 039, 042, 043 all updated. The legacy bare
  `tool.requested` / `tool.completed` / `tool.failed` form is
  still recognised by the projection (back-compat with old
  EventLogs) but is documented as deprecated in the wire
  contract.
- **Deprecation warnings:** `LiteLLMTool` and `ToolInvoker`
  emit `DeprecationWarning` on import (one-shot). Class-level
  `__deprecated__ = True` marker. Removal targets: v0.9.0 and
  v1.0.0 respectively.

### Deprecated
- `LiteLLMTool` (legacy `Tool` Protocol). Use
  `LiteLLMToolWorker` instead. Removal target: v0.9.0.
- `ToolInvoker` (legacy orchestrator). Use `@tool_worker`
  orchestrated by `WorkerManager`. Removal target: v1.0.0.

### Known issues
- None at release. The three items previously listed
  here (Example 05b shim, synchronous Role LLM calls,
  TTL-based eviction) have all been resolved in the
  `[Unreleased]` section above: 05b shim
  (DEBT §2.18 closed), Role → ECS migration
  (DEBT §2.20 closed; `role_systems` module), and
  TTL-based eviction (DEBT §2.21 closed;
  `ToolCallTTLSweeperSystem`).

### Deprecated
- **`kntgraph.agents.roles` package (ADR-041):**
  - The `ChatRole`, `PlannerRole`, `SummarizerRole`, `PersonalizedRole`, and `SemanticRoutingRole` classes are deprecated. They have been superseded by the pure-ECS architecture from [ADR-039](file:///home/adriano/Projects/kinetgraph/kinetgraph/ADRs/ADR-039-Role-rethinking-and-intentions-routing.md) (`RoleComponent` + `IntentResolutionSystem`).
  - Importing `kntgraph.agents.roles` emits a `DeprecationWarning` since v0.8.0. The package will be removed in v1.0.0 (target: 2026 Q4).
  - The new components (`RoleComponent`, `IntentComponent`, `IntentResolutionSystem`) remain importable from the same package through v0.9 to ease the migration.
  - See [ADR-041](file:///home/adriano/Projects/kinetgraph/kinetgraph/ADRs/ADR-041-agents-roles-deprecation.md) for the migration guide and removal schedule.
