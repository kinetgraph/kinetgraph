<!--
SPDX-FileCopyrightText: 2026 kinetgraph

SPDX-License-Identifier: Apache-2.0
-->

# TASK-declarative-agent-api-hardening — Harden the declarative agent API

- **BC:** `agents`
- **Feature doc:** [`docs/declarative_agent_modelling.md`](../declarative_agent_modelling.md)
- **Status:** `DONE`
- **Criado:** 2026-12-30
- **Concluído:** 2026-12-31

## Context

An audit of the declarative agent API shipped on 2026-12-24
(ADR-088, ADR-090, ADR-092, ADR-093) found eight defects. The
severe ones are behavioural, not cosmetic: Gate 2 is fail-open
until a `role.assigned` event arrives, two archetype installs
silently overwrite each other's capability policy, the loader
does not enforce the coherence ADR-093 §2.2 promises, and the
YAML path cannot be used on a clean install. The rest is drift:
an inert `version` field, a port contract that is declarative in
one direction only, an FSM graph check that is opt-in, a verifier
coupled to a private saga module, and documentation that no
longer matches the code.

The item 5 audit also evaluated the framework's own concept of
intent. Six meanings coexist; the only formal one — ADR-039's
`IntentComponent` and `IntentResolutionSystem` — was removed in
the v0.9.0 break; the surviving intake path emits
`tool.<name>.requested`, a command to the tool layer that never
reaches the agent's FSM or sagas. The framework's doctrine is
already the right one (ADR-065 §3.2: the adapter is transport,
the framework processes, a refusal is an event), and the runtime
already routes an adapter event into the agent's own systems.
What is missing is the contract, not a capability.

Every defect below has a red test written **before** the fix.
The tests are red on purpose: `scripts/ci.py --only tests` fails
until the phases land.

## Scope

**Included:**

- The eight audited defects, one phase each (F1–F9).
- The port contract (5a–5d): the external boundary, bidirectional
  consumption, request ports with a refusal path, and the
  consumption audit.
- ADR amendments for the decisions that change a recorded
  contract (C1, C2, C5, C6, C10, C11, C12) and the record
  corrections of C14.
- The role becomes a capability policy (F4b): no persona, no
  archetype, no role event; `kntgraph.agents.role_systems` labelled
  not production-ready.

**Out of scope:**

- **The LLM cognitive layer.** No prompt, model, budget or
  tool-schema field lands on `AgentDefinition`. The LLM enters
  as a `@tool_worker` named in `RoleSpec.allowed_tools` and
  driven by saga steps, which is what the current model already
  supports. Prompt assembly stays a separate concern
  (ADR-088 §2.1).
- **A typed intent handler.** Not needed: the agent's own
  systems — an FSM transition, a saga `trigger_event`, an
  `extra_systems` entry — already process a request event and
  may emit inbound and/or outbound events.
- **An `intent` mode on the IntentRouter** (ADR-012) and **the
  classifier's label set** (ADR-013). The port contract depends
  on neither; both are follow-ups.
- **`domain_types` stays inert.** Nothing in the runtime reads it --
  only the verifier does. It is **not** tracked debt: DEBT §2.42, which
  the plan originally cited, closed on 2026-11-05 and its sub-items
  (type-indexed access, a single construction path) shipped. Deciding
  what the runtime should do with the field is its own task.
- **`ConcordoCatalog` fail-fast on duplicate names.** The
  first-wins dedupe stays; `verify_fleet` already rejects a
  duplicate `AgentDefinition.name`.
- **A strict topology mode** requiring every agent to declare a
  non-empty interface. Follow-up, not this task.
- **The LLM cognitive layer.** Unchanged by F4b: `agents/tools/llm.py`
  — the LLM as a `@tool_worker` named in `allowed_tools` — stays the
  supported path and is not labelled.

## Decisions

| # | Decision | Rationale | ADR / Skill |
|---|---|---|---|
| C1 | The derived `RoleProjection` materialises `RoleComponent` from `RoleSpec` for in-scope agents when the component is absent | Closes the fail-open window without touching `has_tool_access`, whose permissive default other verticals rely on | ADR-088 amendment |
| C2 | `runtime()` and `install()` require an explicit scope — `agent_id`, `agent_ids`, or `match_persona=True` | An unscoped role projection writes one agent's allow-list onto every agent in the dispatcher; the catalog path needs the same guard | ADR-088 amendment |
| C3 | `load_agent_*` enforces the coherence ADR-093 §2.2 already promises, and wraps parse errors in `AgentLoaderError` | The ADR text is the contract; the verifier stays the test-tier wrapper, the loader is the library gate | ADR-093 (no amendment) |
| C4 | PyYAML becomes a core dependency; the loader imports it at module level | `knt agent validate` accepts `.yaml`, so a default install must be able to read one | — |
| C5 | `AgentDefinition.version` is removed; `FSMConfig.version` and `SagaConfig.version` stay | The field is never read, and `derive_runtime` ignores it, so it promises a coexistence the runtime does not deliver | ADR-092 amendment |
| C6 | `verify_fleet` gains `external_events`; the CLI gains `--external-event`. It applies to facts only — a request never needs a producer | `inbound_events` is the right declaration; the verifier is what wrongly assumes an in-fleet producer. This is ADR-090 §3's own mitigation turned into code | ADR-090 amendment |
| C7 | The initial FSM state is inferred from the `state_field` default on the registered component | That default is where the runtime gets the state from; zero new surface, and `--initial-state` becomes an override | ADR-089 note |
| C8 | The testing tier imports no private framework module | `agent_harness` reaching into `concordos.saga._versioning` makes an internal saga change look like a contract violation | kntgraph-harness |
| C9 | The normative docs and the shipped example are pinned by tests | Prose that nothing checks is what drifted in the first place | migrate_on_touch |
| C10 | An intent port is a **request** and an event port is a **fact**. A request is processed by the agent's own systems, which may emit inbound and/or outbound events. No new runtime capability, no naming convention | The runtime already routes an adapter event into the agent's systems, and ADR-065 §3.2 already makes the adapter pure transport. The framework's existing vocabulary (`user.intent`, `plan.request`) already fits | ADR-090 amendment |
| C11 | A request port needs a consumer that can refuse: a guarded FSM transition, or a system that declares what it consumes. A saga `trigger_event` alone does not qualify | `SagaTriggerSystem` has no guard and no rejection path; a request that cannot be refused is a command | ADR-090 amendment |
| C12 | A type is a request or a fact for a given agent, never both. A system declares what it consumes through `consumed_events`, or through the existing role-system `REQUEST_EVENT_TYPE` | The verifier cannot see inside an opaque system, and ADR-096 already established the duck-typed declaration pattern | ADR-090 amendment |
| C13 | Consumption is auditable in the test tier: `AgentContractVerifier.verify_consumption` requires a caused reaction for every declared port, in some state the agent declares | The causation chain already exists (`fsm.transitioned`, `saga.<name>.started`); silence is the gap | ADR-089 note |
| C14 | Record hygiene: ADR-039's status stops claiming its removed symbols are implemented, and the normative surface stops presenting them as live API | A status line is a claim about the present, not history | migrate_on_touch |
| C15 | `RoleSpec` loses `persona`; the archetype (`match_persona`) and the role event (`role_event_type` and the event path of `RoleProjection`) are removed, so the projection only seeds the declared policy | Nothing authorizes on the persona, nothing in `src/` reads `instructions`, and removing the archetype closes F1's documented residual: every derivation becomes instance-scoped, and therefore seeds | ADR-088 amendment |
| C16 | `RoleComponent` loses `persona` and `instructions`, keeping only `allowed_tools` | Nothing authorizes on them and nothing in `src/` reads `instructions`; the removal is safe because C20 makes the checkpoint restore handle declared removals | ADR-060 amendment |
| C17 | The gate-2 denial payload identifies the agent instead of the persona | `role_persona` is observability, and `agent_id` is already in the event envelope | — |
| C18 | `kntgraph.agents.role_systems` is labelled **not production-ready** and deprecated with a `DeprecationWarning` and a removal target | It predates the declarative model and bypasses the agent's FSM/saga governance. The label applies to the prompt-wrapper path only — `agents/tools/llm.py` stays the supported path | ADR-041 precedent |
| C19 | `kntgraph.agents.role_systems` is deprecated in this phase with a `DeprecationWarning` naming the removal target **v0.22.0**, and the package is removed in that release | The deprecation policy requires one minor cycle of warning before `git rm`; the label applies to the prompt-wrapper path only, since `agents/tools/llm.py` stays the supported path | ADR-041 precedent |
| C20 | `restore_with_defaults` supports **declared removals**: a checkpointed class may declare `__checkpoint_layouts__` (its field-name tuples, oldest first). The routine matches the incoming positional state by length, drops the names that no longer exist, pads the missing ones, and raises when the length is unknown or ambiguous | The pickled state is positional and nameless, so a removal cannot be inferred — it has to be declared, and it must fail loud instead of guessing. Classes that declare nothing keep today's behaviour | ADR-005 amendment |
| C21 | `RoleSpec` becomes `ToolPolicy` and `AgentDefinition.persona` becomes `AgentDefinition.policy`; a definition file's `persona:` block becomes `policy:` carrying only `allowed_tools`. `RoleProjection`, `role_projection_cls` and `register_role_projection` keep their names — they install the policy into the framework's `RoleComponent`, whose ADR-060 vocabulary stays | Every definition breaks anyway, so the rename is nearly free; the framework's gate-2 vocabulary is a separate, recorded decision | ADR-088 amendment |

## Impact analysis

### Item 1 — Gate 2 fail-open and archetype clobbering

- **Change:** `RoleProjection` seeds the declared policy for
  in-scope views that carry no `RoleComponent`; it gains an
  `agent_ids` scope set; `derive_runtime` and `install` refuse
  an unscoped derivation; `verify_role_roundtrip` proves the
  no-event case.
- **Blast radius (in-repo):** `agents/_runtime.py:11` (catalog
  docstring), `agents/_definition.py:333`, `agents/__init__.py`
  docstring, `cli/commands/new.py:279`, `testing/agent_harness.py:149`
  and `:189`, `examples/30_declarative_agent_modelling.py:304`,
  `docs/declarative_agent_modelling.md` §Move 2–3, and about a
  dozen `runtime()` call sites in
  `tests/agents/unit/test_declarative_agent.py`,
  `test_agent_runtime.py:30`, `test_agent_consolidation.py:71`,
  `tests/unit/cli/test_new_agent.py:244`.
- **Behavioural impact:** Gate 2 becomes active for every agent
  that has a declarative definition and no role event. The three
  enforcement points are `concordos/_gate2.py:58`,
  `agents/role_systems/_base.py:170` and
  `agents/memory/solution_lookup.py:535`. A host that today
  relies on the permissive default will start being denied —
  that is the intended fail-closed behaviour, and it is a
  breaking change in production, not only in the API.
- **Breaking:** yes. Unscoped `runtime()` / `install()` raise;
  `test_install_without_principal_or_agent_ids_tracks_nothing`
  and `test_install_without_principal_supports_archetype_and_agent_ids`
  change meaning and must be updated in the same commit.
- **Risk:** seeding writes to `world.storage` on the first tick
  per agent; a fleet that installs archetypes fails at boot
  until it declares scope. Loud is the point.

### Item 2 — The loader does not enforce what ADR-093 promises

- **Change:** `load_agent_dict` rejects referenced tools outside
  `RoleSpec.allowed_tools` (saga steps, compensations, FSM
  `on_entry` tool requests), rejects spec arguments whose type
  does not match the `Specification` dataclass field, and wraps
  JSON/YAML parse errors in `AgentLoaderError`.
- **Blast radius:** `cli/commands/agent.py` (the error text now
  comes from the loader; the existing CLI test asserting
  `reserve_inventory` in the output still holds),
  `tests/agents/unit/test_agent_loader.py` (its fixture is
  coherent, so it keeps passing), every library caller.
- **Breaking:** a definition that loads today and is incoherent
  now raises — that is the defect. Parse errors change type from
  `json.JSONDecodeError` / `yaml.YAMLError` to
  `AgentLoaderError`; a missing path keeps `FileNotFoundError`.
- **Risk:** spec argument typing needs dataclass introspection.
  A `Specification` that is not a dataclass cannot be
  introspected, so type validation is skipped for it — documented,
  not silently pretended.

### Item 3 — The YAML path is not usable end to end

- **Change:** `pyproject.toml` gains `pyyaml`; the loader's lazy
  import (and its uncovered `ImportError` branch,
  `_loader.py:252-257`) goes; the CLI needs no new `except`
  because parse errors are typed (item 2);
  `examples/agents/order_fulfilment.yaml` and a
  `docs/cli_guide.md` section land.
- **Blast radius:** the dependency tree — `uv.lock` and the
  `audit` step re-resolve, and `pip-audit`'s surface grows by
  PyYAML.
- **Breaking:** no.
- **Risk:** a hard dependency for hosts that only use the Python
  path. The alternative, a `[yaml]` extra, keeps
  `knt agent validate` broken on a default install, which is the
  defect being fixed.

### Item 4 — `AgentDefinition.version` is inert

- **Change:** the field leaves the dataclass and the Pydantic
  schema; a top-level `version` key in YAML/JSON becomes
  invalid, with a message pointing at the FSM and saga versions.
- **Blast radius:** `tests/unit/concordos/test_definition_versioning.py:67`
  and `:69-83` (they assert `agent.version` and the blank-version
  rejection on the agent),
  `tests/agents/unit/test_agent_loader.py` (`"version": "1.2"`
  plus `definition.version == "1.2"`),
  `tests/unit/cli/test_agent_validate.py::_valid_agent`
  (`"version": "1.0"`), ADR-093 §2.3's example, ADR-092 §2.1.
- **Breaking:** yes, for Python callers passing `version=` and
  for definition files carrying a top-level `version`.
- **Why remove instead of wiring it:** the drain problem is
  already solved where the in-flight state lives — `SagaConfig`
  pins `definition_version` at start and drains side by side.
  The one agent-level use case, keeping a v1 tool policy alive
  for in-flight sagas, needs coexistence machinery that does not
  exist and interacts with item 1. Re-adding the field later is
  additive; keeping it now keeps a promise the runtime does not
  keep.
- **Risk:** the silent drop of a duplicate name in
  `ConcordoCatalog` is unchanged — `verify_fleet` already
  rejects it.

### Item 5a — the fleet verifier assumes every producer is in the fleet

- **Change:** `verify_fleet(definitions, *, external_events=...)`
  treats a declared external event as legitimately crossing the
  fleet boundary in either direction; the CLI gains a repeatable
  `--external-event`. Requests are exempt: an intent port never
  needs a producer.
- **Blast radius:** `cli/commands/agent.py:128`,
  `tests/agents/unit/test_agent_interface_topology.py` and
  `test_agent_contract_verifier.py` (defaults keep today's
  behaviour).
- **Breaking:** no, additive.
- **Why the model does not change:** `inbound_events` is the
  right declaration — ADR-090 says the interface declares *what*
  crosses the boundary, never *how*. The defect is the
  verifier's rule, not the model. What the verifier cannot do
  without host input is tell a typo from a legitimately external
  event.
- **Risk:** an event name the host declares external is never
  producer-checked. That is the host's declaration; the
  alternative today is inventing a phantom producer agent.

### Item 5b — a declared port may have no consumer

- **Change:** `verify_local_interface` gains the reverse
  direction — every declared port must have a consumer. A
  consumer is an FSM transition, a saga `trigger_event`, or a
  system exposing `consumed_events` / `REQUEST_EVENT_TYPE`.
- **Blast radius:** `testing/_agent_interface_check.py`,
  `cli/commands/agent.py:122`, and every fixture that declares a
  port nothing consumes. In-repo offenders:
  `tests/agents/unit/test_agent_loader.py::_full_agent_dict`
  declares `credit.approved` with no consumer;
  `tests/unit/cli/test_agent_validate.py::_valid_agent` (the
  `billing` case) declares `credit.approved` with no consumer.
- **Breaking:** yes — those fixtures must gain a consumer or
  drop the port.
- **Known limit:** the local check still sees only what a system
  declares. Events emitted by a tool are invisible to it, and an
  empty `AgentInterface()` still opts out of every check.
- **Risk:** an `extra_systems` that consumes without declaring
  turns a green definition red. The remedy is one attribute.

### Item 5c — a request port may be unrefusable

- **Change:** a request port needs a consumer that can refuse —
  a guarded FSM transition, or a declaring system. A type cannot
  be both a request and a fact for the same agent.
- **Blast radius:** `_full_agent_dict` declares `order.submitted`
  and `order.cancelled` as intents with unguarded transitions, so
  it must gain guards or move them to `inbound_events`;
  `_valid_agent` declares `order.submitted` as an intent with no
  consumer at all.
- **Breaking:** yes.
- **Risk:** the rule pushes modelling — if the agent cannot
  refuse it, it is a fact. A host that genuinely always accepts
  must declare the port as a fact, which is the honest
  description.

### Item 5d — consumption is declared, not proven

- **Change:** a new `AgentContractVerifier.verify_consumption`
  runs the derived systems against a view triggered by each
  declared port, in each state the agent declares, and requires
  at least one emitted event whose `causation_id` is the
  trigger. A refusal counts as a reaction; silence does not. The
  CLI calls it.
- **Blast radius:** additive — `cli/commands/agent.py` gains one
  call, and `knt agent validate` starts failing definitions whose
  ports never react.
- **Breaking:** no new failure mode for definitions that already
  satisfy 5b and 5c, but a definition whose port only reacts in
  a state the audit does not reach must declare that state.
- **Risk:** the audit runs the real systems, so a definition with
  an expensive system validates slower. It is a test-tier tool,
  so that is acceptable.

### Item 6 — The FSM graph check is opt-in

- **Change:** `verify_definition` infers the initial state from
  the `state_field` default on `fsm.component_type`, so
  reachability and dead-end detection run by default;
  `--initial-state` becomes an override; a component whose
  `state_field` has no default raises instead of skipping.
- **Blast radius:** `cli/commands/agent.py:122`,
  `testing/agent_harness.py:136`,
  `tests/agents/unit/test_agent_contract_verifier.py` and
  `test_agent_interface_topology.py` (calls without
  `initial_state`), every definition `knt agent validate` sees.
- **Breaking:** yes, for definitions with an unreachable state,
  a dead end, or a component with no default for `state_field`.
  That is the intended fail-fast, and it may surface real
  defects in existing definitions.
- **Risk:** noisy first run. The remedy is fixing the graph, not
  loosening the check.

### Item 7 — The verifier is coupled to a private saga module

- **Change:** `_expected_systems` and `_expected_projections`
  derive from the definition's concordos instead of arithmetic;
  the `concordos.saga._versioning` import goes;
  `verify_runtime_derivation` takes an explicit scope (item 1).
- **Blast radius:** `testing/agent_harness.py:74-104` and
  `:146-180`, `cli/commands/agent.py:126`, the tests that call
  `verify_runtime_derivation`.
- **Breaking:** signature change on a testing-tier API.
- **Risk:** low. The current formula happens to match
  `WorkflowSagaConcordo.systems`, which is why the coupling is
  invisible until a saga changes.

### Item 8 — Documentation and record drift

- **Change:** `docs/declarative_agent_modelling.md` (two `## 6`
  sections, a stale copy of the dataclasses, "serialisable in
  principle", a three-bullet §5), `docs/cli_guide.md` (no
  `knt agent validate`), ADR-093 (`verify_bundle_derivation`,
  the `param_map` row, the top-level `version` in the example,
  the decorator-helper claim), ADR-039 (a status line claiming
  symbols that no longer exist), `REFERENCE.md` (the same symbols
  as live API).
- **Blast radius:** Markdown only — the gate does not compile it
  — plus the tests that pin it. `docs/` is the reference tree, so
  its residual drift is corrected under migrate-on-touch and
  inventoried by `scripts/debt.py`, not enforced here.
- **Risk:** none.

### Fase F4b — a role vira política de capacidade

- **Change:** `RoleSpec` loses `persona`; `match_persona`,
  `role_event_type` and the event path of `RoleProjection` are
  removed, so the projection only seeds the declared allow-list onto
  in-scope views; the gate-2 denial payload identifies the agent;
  `kntgraph.agents.role_systems` is deprecated and labelled not
  production-ready.
- **Blast radius (in-repo):** `agents/_definition.py` (`RoleSpec`,
  `AgentDefinition.role_event_type`), `agents/_projection.py` (the
  whole event path and the persona branch), `agents/_runtime.py`,
  `agents/_loader.py` and `_loader_schemas.py` (`PersonaSchema`),
  `testing/agent_harness.py` (`verify_role_roundtrip`'s event path),
  `agents/role_systems/_base.py` (the denial payload),
  `cli/templates/agent.py.jinja` and `cli/_derive.py`,
  `examples/30`, `examples/05b`, `examples/05c`, `examples/09b`,
  `examples/09c`, `examples/knt-cli/weather_platform`,
  `docs/declarative_agent_modelling.md`, `docs/cli_guide.md`,
  `docs/zta.md`, `README.md`, `REFERENCE.md`, ADR-088, ADR-060 and
  ADR-039.
- **Security impact:** F1's residual disappears. With no archetype,
  every derivation is instance-scoped and seeds, so there is no
  window in which gate 2 is permissive for a declarative agent.
- **Data compatibility:** `RoleComponent` loses two fields, so the
  restore path must map an old positional state by name. C20 adds
  declared layout history to `restore_with_defaults`: match by
  length, drop the removed names, pad the missing ones, raise when
  the length is unknown or ambiguous. `RoleComponent` declares
  `(persona, instructions)`, `(persona, instructions, allowed_tools)`
  and the current `(allowed_tools,)` — lengths 2, 3 and 1, so no
  ambiguity. Eight classes install the routine and only this one
  declares layouts; the other seven keep today's behaviour.
- **Breaking:** yes — every definition loses `RoleSpec.persona` and
  `role_event_type`, and a YAML definition's `persona.name` becomes
  invalid.
- **Risk:** `role_systems` is a public subpackage; deprecating it
  needs a removal target and one minor cycle, or an ADR exception.
  Its consumers are five test files, three examples and three
  documents — no framework module imports it.
- **Deprecation mechanics:** the project turns a `kntgraph`
  `DeprecationWarning` into an error (`filterwarnings` in
  `pyproject.toml`), so the test modules that import `role_systems`
  at module level need an explicit filter in the same change —
  otherwise the warning turns them red.
- **Rename:** `RoleSpec` → `ToolPolicy` and
  `AgentDefinition.persona` → `policy` touch every definition, the
  loader schema, the CLI template, `docs/declarative_agent_modelling.md`,
  `docs/cli_guide.md`, `README.md`, `REFERENCE.md` and ADR-088.
  `examples/agents/order_fulfilment.yaml` changes its `persona:`
  block to `policy:`.

## Phases

| # | Phase | Deliverable | Verified by |
|---|---|---|---|
| F1 | Policy: seed the declared role and require a scope | `agents/_projection.py`, `agents/_runtime.py`, `agents/_definition.py`, `testing/agent_harness.py` | `tests/agents/unit/test_agent_policy_scope.py` |
| F2 | Loader coherence and typed parse errors | `agents/_loader.py`, `agents/_registry.py` | `tests/agents/unit/test_agent_loader_coherence.py` |
| F3 | YAML packaging, CLI and shipped example | `pyproject.toml`, `agents/_loader.py`, `cli/commands/agent.py`, `examples/agents/`, `docs/cli_guide.md` | `tests/unit/cli/test_agent_validate_robustness.py`, `tests/unit/test_packaging_declarations.py` |
| F4 | Remove the inert agent version | `agents/_definition.py`, `agents/_loader_schemas.py`, ADR-092 | `tests/agents/unit/test_agent_version_field.py` |
| F4b | The role becomes a capability policy: no persona, no archetype, no role event; `role_systems` deprecated; declared removals in the checkpoint restore | `agents/_definition.py`, `agents/_projection.py`, `agents/_runtime.py`, `agents/_loader*.py`, `testing/agent_harness.py`, `agents/role_systems/`, `core/world/component.py`, `core/components/role.py`, docs, ADRs | `tests/agents/unit/test_agent_policy_model.py`, `tests/unit/test_checkpoint_removal.py` |
| F5a | External events in the fleet verifier | `testing/agent_harness.py`, `cli/commands/agent.py`, ADR-090 | `tests/agents/unit/test_agent_interface_external.py` |
| F5b | Bidirectional port contract | `testing/_agent_interface_check.py` | `tests/agents/unit/test_agent_port_contract.py` |
| F5c | Request ports and the refusal path | `testing/_agent_interface_check.py`, ADR-090 | `tests/agents/unit/test_agent_port_contract.py` |
| F5d | Consumption audit | `testing/agent_harness.py`, `cli/commands/agent.py` | `tests/agents/unit/test_agent_consumption_audit.py` |
| F6 | Initial FSM state inferred from the component | `testing/agent_harness.py` | `tests/agents/unit/test_agent_fsm_initial_state.py` |
| F7 | Decouple the verifier from saga internals | `testing/agent_harness.py` | `tests/agents/unit/test_agent_verifier_coupling.py` |
| F8 | Documentation, ADR amendments and record hygiene | `docs/`, `ADRs/`, `REFERENCE.md` | `tests/agents/unit/test_agent_docs_consistency.py` |
| F9 | The single gate | — | `scripts/ci.py` |

F1 lands first: it changes the `verify_runtime_derivation`
signature that F6 and F7 also touch. F5b precedes F5c because the
refusal rule reads the consumer set F5b builds.

## Definition of Done

- [x] **D1** — The derived role projection enforces the declared
  tool policy on an in-scope agent view, and the contract verifier
  proves a projection that fails to seed is a violation
  - check: `uv run pytest tests/agents/unit/test_agent_policy_scope.py::test_role_projection_seeds_the_policy_on_an_in_scope_view`
  - check: `uv run pytest tests/agents/unit/test_agent_policy_scope.py::test_verifier_proves_the_seeded_policy`
- [x] **D2** — Deriving or installing a runtime without an
  explicit scope is refused, and a principal plus extra agent ids
  stays scoped to those ids
  - check: `uv run pytest tests/agents/unit/test_agent_policy_scope.py::test_runtime_requires_an_explicit_scope`
  - check: `uv run pytest tests/agents/unit/test_agent_policy_scope.py::test_install_without_scope_is_refused`
  - check: `uv run pytest tests/agents/unit/test_agent_policy_scope.py::test_install_with_principal_and_agent_ids_stays_scoped`
- [x] **D3** — The loader rejects a referenced tool outside
  `allowed_tools`, a mistyped spec argument, and wraps a
  malformed YAML or JSON document in `AgentLoaderError`
  - check: `uv run pytest tests/agents/unit/test_agent_loader_coherence.py::test_loader_rejects_a_saga_tool_outside_allowed_tools`
  - check: `uv run pytest tests/agents/unit/test_agent_loader_coherence.py::test_loader_rejects_a_compensation_tool_outside_allowed_tools`
  - check: `uv run pytest tests/agents/unit/test_agent_loader_coherence.py::test_loader_rejects_an_fsm_on_entry_tool_outside_allowed_tools`
  - check: `uv run pytest tests/agents/unit/test_agent_loader_coherence.py::test_loader_rejects_spec_arguments_of_the_wrong_type`
  - check: `uv run pytest tests/agents/unit/test_agent_loader_coherence.py::test_loader_wraps_malformed_yaml_in_agent_loader_error`
  - check: `uv run pytest tests/agents/unit/test_agent_loader_coherence.py::test_loader_wraps_malformed_json_in_agent_loader_error`
- [x] **D4** — `knt agent validate` reports a malformed YAML file
  as a clean error and accepts a declared external event
  - check: `uv run pytest tests/unit/cli/test_agent_validate_robustness.py::test_agent_validate_reports_malformed_yaml_without_a_traceback`
  - check: `uv run pytest tests/unit/cli/test_agent_validate_robustness.py::test_agent_validate_accepts_declared_external_events`
- [x] **D5** — PyYAML is a declared dependency of the project
  - check: `uv run pytest tests/unit/test_packaging_declarations.py::test_pyyaml_is_a_declared_dependency`
- [x] **D6** — `AgentDefinition` and the loader schema no longer
  carry a version, while the FSM and saga versions remain
  - check: `uv run pytest tests/agents/unit/test_agent_version_field.py::test_agent_definition_has_no_version_field`
  - check: `uv run pytest tests/agents/unit/test_agent_version_field.py::test_loader_rejects_a_top_level_version_key`
  - check: `uv run pytest tests/agents/unit/test_agent_version_field.py::test_fsm_and_saga_configs_keep_their_own_version`
- [x] **D7** — `verify_fleet` accepts a host-declared external
  producer and consumer, and still rejects an undeclared event
  - check: `uv run pytest tests/agents/unit/test_agent_interface_external.py::test_verify_fleet_accepts_an_external_producer`
  - check: `uv run pytest tests/agents/unit/test_agent_interface_external.py::test_verify_fleet_accepts_an_external_consumer`
  - check: `uv run pytest tests/agents/unit/test_agent_interface_external.py::test_verify_fleet_still_rejects_an_undeclared_event`
- [x] **D8** — `verify_definition` detects an unreachable state
  and a dead end without an explicit initial state, and refuses a
  component whose state field has no default
  - check: `uv run pytest tests/agents/unit/test_agent_fsm_initial_state.py::test_verify_definition_detects_an_unreachable_state_without_the_flag`
  - check: `uv run pytest tests/agents/unit/test_agent_fsm_initial_state.py::test_verify_definition_detects_a_dead_end_without_the_flag`
  - check: `uv run pytest tests/agents/unit/test_agent_fsm_initial_state.py::test_verify_definition_refuses_a_component_without_a_state_default`
- [x] **D9** — The testing tier imports no private framework
  module
  - check: `uv run pytest tests/agents/unit/test_agent_verifier_coupling.py::test_agent_harness_imports_no_private_framework_module`
- [x] **D10** — The guide, the CLI guide, ADR-093 and the
  shipped example match the implementation
  - check: `uv run pytest tests/agents/unit/test_agent_docs_consistency.py::test_guide_has_no_duplicated_section_numbers`
  - check: `uv run pytest tests/agents/unit/test_agent_docs_consistency.py::test_cli_guide_documents_knt_agent_validate`
  - check: `uv run pytest tests/agents/unit/test_agent_docs_consistency.py::test_adr_093_names_only_existing_verifier_methods`
  - check: `uv run pytest tests/agents/unit/test_agent_docs_consistency.py::test_adr_093_mentions_param_map_only_when_the_saga_step_has_it`
  - check: `uv run pytest tests/agents/unit/test_agent_docs_consistency.py::test_adr_093_illustrative_yaml_loads`
  - check: `uv run pytest tests/agents/unit/test_agent_docs_consistency.py::test_examples_agents_directory_ships_a_loadable_yaml_agent`
- [x] **D11** — The single CI gate passes
  - check: `uv run python scripts/ci.py`
- [x] **D12** — A declared port with no consumer is rejected, and
  a system that declares what it consumes satisfies the port
  - check: `uv run pytest tests/agents/unit/test_agent_port_contract.py::test_a_declared_event_port_without_a_consumer_is_rejected`
  - check: `uv run pytest tests/agents/unit/test_agent_port_contract.py::test_a_custom_system_without_a_declaration_does_not_count_as_a_consumer`
  - check: `uv run pytest tests/agents/unit/test_agent_port_contract.py::test_a_custom_system_declaring_consumed_events_counts_as_a_consumer`
  - check: `uv run pytest tests/agents/unit/test_agent_port_contract.py::test_a_role_system_request_event_type_counts_as_a_consumer`
- [x] **D13** — A request port needs a refusal path, and a type
  cannot be both a request and a fact for the same agent
  - check: `uv run pytest tests/agents/unit/test_agent_port_contract.py::test_a_request_port_without_a_consumer_is_rejected`
  - check: `uv run pytest tests/agents/unit/test_agent_port_contract.py::test_a_request_port_consumed_only_by_a_saga_trigger_is_rejected`
  - check: `uv run pytest tests/agents/unit/test_agent_port_contract.py::test_a_request_port_consumed_by_an_unguarded_transition_is_rejected`
  - check: `uv run pytest tests/agents/unit/test_agent_port_contract.py::test_a_type_declared_as_both_request_and_fact_is_rejected`
  - check: `uv run pytest tests/agents/unit/test_agent_port_contract.py::test_a_request_port_consumed_by_a_guarded_transition_is_accepted`
  - check: `uv run pytest tests/agents/unit/test_agent_port_contract.py::test_a_fact_port_consumed_by_an_unguarded_transition_is_accepted`
- [x] **D14** — Consumption is auditable: a declared port the
  derived systems never react to fails `verify_consumption`
  - check: `uv run pytest tests/agents/unit/test_agent_consumption_audit.py::test_verify_consumption_rejects_a_port_nothing_reacts_to`
  - check: `uv run pytest tests/agents/unit/test_agent_consumption_audit.py::test_the_derived_systems_react_to_a_declared_port`
- [x] **D15** — The record stops claiming removed intent symbols
  are live: ADR-039's status and the normative surface
  - check: `uv run pytest tests/agents/unit/test_agent_docs_consistency.py::test_adr_039_does_not_claim_implemented_for_removed_symbols`
  - check: `uv run pytest tests/agents/unit/test_agent_docs_consistency.py::test_normative_docs_do_not_present_removed_intent_symbols`
- [x] **D16** — The declaration is a tool policy: `ToolPolicy`
  carries only `allowed_tools`, `AgentDefinition` declares `policy`
  and no `role_event_type`, and the loader accepts `policy` while
  rejecting `persona` and `role_event_type`
  - check: `uv run pytest tests/agents/unit/test_agent_policy_model.py::test_the_policy_spec_is_named_tool_policy`
  - check: `uv run pytest tests/agents/unit/test_agent_policy_model.py::test_the_policy_carries_only_the_allow_list`
  - check: `uv run pytest tests/agents/unit/test_agent_policy_model.py::test_the_definition_has_no_role_event_type`
  - check: `uv run pytest tests/agents/unit/test_agent_policy_model.py::test_the_loader_schema_rejects_a_persona_block`
  - check: `uv run pytest tests/agents/unit/test_agent_policy_model.py::test_the_loader_schema_rejects_a_role_event_type`
  - check: `uv run pytest tests/agents/unit/test_agent_policy_model.py::test_the_loader_schema_accepts_a_policy_block`
- [x] **D17** — There is no archetype and no role event: the
  derivation refuses `match_persona`, and the projection seeds the
  policy without reading any event
  - check: `uv run pytest tests/agents/unit/test_agent_policy_model.py::test_the_derivation_rejects_the_removed_archetype_keyword`
  - check: `uv run pytest tests/agents/unit/test_agent_policy_model.py::test_the_projection_seeds_the_policy_without_reading_any_event`
  - check: `uv run pytest tests/agents/unit/test_agent_policy_model.py::test_gate_two_honours_the_seeded_policy`
- [x] **D18** — `RoleComponent` carries only the allow-list, and an
  old checkpoint restores into it by declared layout
  - check: `uv run pytest tests/unit/test_checkpoint_removal.py::test_role_component_carries_only_the_allow_list`
  - check: `uv run pytest tests/unit/test_checkpoint_removal.py::test_role_component_declares_its_layout_history`
  - check: `uv run pytest tests/unit/test_checkpoint_removal.py::test_an_old_state_drops_the_removed_fields`
  - check: `uv run pytest tests/unit/test_checkpoint_removal.py::test_an_old_two_field_state_pads_the_allow_list`
  - check: `uv run pytest tests/unit/test_checkpoint_removal.py::test_the_current_state_round_trips`
- [x] **D19** — The restore routine refuses an unknown or ambiguous
  state length, and a class that declares no layouts keeps positional
  padding
  - check: `uv run pytest tests/unit/test_checkpoint_removal.py::test_an_unknown_state_length_is_refused`
  - check: `uv run pytest tests/unit/test_checkpoint_removal.py::test_an_ambiguous_layout_set_is_refused`
  - check: `uv run pytest tests/unit/test_checkpoint_removal.py::test_a_class_without_layouts_keeps_positional_padding`
- [x] **D20** — Importing `kntgraph.agents.role_systems` emits a
  `DeprecationWarning` naming the removal target
  - check: `uv run pytest tests/agents/unit/test_agent_policy_model.py::test_importing_the_role_systems_package_warns`

## Implementation notes

- **F1 landed.** `RoleProjection` seeds the declared policy only
  when it is instance-scoped (`agent_id` / `agent_ids`). A persona
  archetype cannot seed — the runtime persona exists only in the
  event — so its policy activates on the role event; that window is
  the documented residual of the permissive default, pinned by
  `test_a_persona_archetype_does_not_seed_before_the_role_event`.
  `derive_runtime`, `runtime()` and `install()` refuse an unscoped
  derivation, and `install` scopes to the union of the principal and
  `agent_ids` (the previous code dropped the scope when both were
  passed). `RoleProjection` gained `agent_ids` and a derived `scope`
  property; `agent_id` stays for the single-id case.
- **F1 verifier surface.** `verify_runtime_derivation` gained
  `agent_id: str = "contract-agent"`, so existing call sites keep
  working; `verify_role_roundtrip` now also proves the seeded policy
  before any role event.
- **F1 call sites updated in the same change:** `examples/30`,
  `tests/agents/unit/test_declarative_agent.py` (twelve `runtime()`
  calls; the two install tests were rewritten),
  `test_agent_runtime.py`, `test_agent_consolidation.py`,
  `tests/unit/cli/test_new_agent.py`, the `cli/commands/new.py`
  docstring, the `agent.py.jinja` docstring, `README.md` and
  `docs/declarative_agent_modelling.md` §Move 2 and §4. ADR-088's
  amendment stays in F8.
- **F2 landed.** `load_agent_dict` walks the schema for the three
  reference kinds — a saga forward step, a saga compensation and an
  FSM `on_entry` tool request — and rejects an unallowed tool with
  the dotted path of the reference (`sagas[0].steps[1].tool`,
  `fsm.on_entry.approved`). The definition-level
  `missing_allowed_tools()` derivation stays the test tier's check.
  `resolve_spec` validates each argument against the declared field
  annotation: JSON scalars, optionals, lists, tuples and
  string-keyed mappings; a container annotation without parameters
  and an annotation it cannot read constrain nothing. Resolution is
  **per field**, so one unresolvable annotation — `StepResultEquals.value`
  is typed `JsonValue`, imported under `TYPE_CHECKING` — does not
  disable the check for the Specification's other fields. Parse
  errors are typed: `json.JSONDecodeError` and `yaml.YAMLError`
  become `AgentLoaderError`, while a missing path stays
  `FileNotFoundError`.
- **F2 coverage.** `tests/agents/unit/test_agent_spec_arg_types.py`
  (32 tests) pins the matcher's contract, including the built-in
  specs; `agents/_registry.py` is at 100% branch coverage, and
  `_loader.py` at 99% with only the PyYAML `ImportError` branch
  uncovered — F3 deletes it. F2 also turned
  `test_agent_validate_reports_malformed_yaml_without_a_traceback`
  green: the CLI needed no new `except`, so half of D4 landed early.
- **F3 landed.** `pyyaml>=6.0.3` is a core dependency and `uv.lock`
  records it; `load_agent_yaml` imports `yaml` at module level, so
  the lazy import and its uncovered `ImportError` branch are gone
  (`agents/_loader.py` is at 100% branch coverage).
  `examples/agents/order_fulfilment.yaml` ships a definition that
  loads with `AgentCapabilityRegistry.default()` — its only
  Specification is a built-in — and the test asserts it also passes
  `AgentContractVerifier.verify_definition`, so the example cannot
  rot. `docs/cli_guide.md` documents `knt agent validate`, its
  options and what the verifier suite checks. The CLI itself needed
  no change: F2's typed parse errors already made the malformed-YAML
  case a clean error, which is why half of D4 landed in F2.
- **F4 landed.** `AgentDefinition.version` and
  `AgentDefinitionSchema.version` are gone, and `load_agent_dict`
  rejects a top-level `version` key with a message pointing at
  `fsm.version` / `sagas[].version` — a definition file cannot
  silently carry a field the model no longer has. `FSMConfig.version`
  and `SagaConfig.version` are untouched, so the pin-at-start and
  drain machinery is unchanged. Call sites moved in the same change:
  the `agent.py.jinja` template (a generated declaration no longer
  emits `version=`), the loader tests, the CLI validate fixture, the
  template tests, and `tests/unit/concordos/test_definition_versioning.py`
  (its agent assertions moved out). ADR-092 carries a dated
  amendment, ADR-093's example and responsibility table no longer show
  the agent-level version, and the guide's dataclass copy dropped the
  field.
- **F4b step 2 landed (the role becomes a policy).** `RoleSpec` is
  `ToolPolicy`, `AgentDefinition.persona` is `policy`, and
  `role_event_type`, `match_persona` and the projection's event path
  are gone: every derivation names its agents, and the projection
  seeds the declared policy. `RoleComponent` lost `persona` and
  `instructions`, which the declared layouts make safe for old
  checkpoints; the gate-2 denial identifies the agent through the
  event envelope. ADR-088, ADR-060 and ADR-005 carry dated
  amendments.
- **F4b step 3 landed (the deprecation).**
  `kntgraph.agents.role_systems` emits a `DeprecationWarning` on
  import, naming **v0.22.0** as the removal target and pointing at the
  supported path -- the LLM as a `@tool_worker` named in
  `ToolPolicy.allowed_tools`. The warning uses `stacklevel=2`, so it
  points at the importer; a module-level `pytestmark` cannot silence a
  warning raised while a module is imported, so the modules that
  exercise the package carry no filter and
  `test_importing_the_role_systems_package_warns` pins the message.
- **Why C20 is opt-in.** `restore_with_defaults` is durability code
  and eight classes install it as their `__setstate__`. A wrong
  layout declaration would map values silently, so the routine must
  refuse an unknown or ambiguous length, and every declared layout
  needs a round-trip test.
- **F4b step 1 landed (checkpoint layouts).** The routine matches a
  pickled state to a declared layout by length, drops the names that
  no longer exist, pads the missing ones, and refuses an unknown or
  ambiguous length. `RoleComponent` declares its two historical
  layouts while it still carries three fields; the field removal and
  the third layout land with the model change, which is why D18 stays
  open.
- **F5a landed (external events).** `verify_fleet` takes
  `external_events`, and `knt agent validate` exposes the repeatable
  `--external-event`. A fact port may now be produced or consumed by
  a host adapter outside the fleet, which is ADR-090 §3's own
  mitigation turned into code; a request port never needs a producer.
- **F5b landed (bidirectional consumption).** Every declared inbound
  port must have a consumer: an FSM transition, a saga
  ``trigger_event``, or a system that declares what it consumes --
  ``consumed_events`` or the role-system ``REQUEST_EVENT_TYPE``, read
  duck-typed per ADR-096. A port nothing consumes is a dead
  declaration: the event lands in the log and the agent silently does
  nothing. The fixtures that declared dead ports moved in the same
  change (`_full_agent_dict`, `_valid_agent`).
- **F5c landed (request ports and the refusal path).** A declared
  `inbound_intents` entry must have a consumer that can refuse: a
  guarded FSM transition, or a system that declares the port. A saga
  trigger cannot refuse -- `SagaTriggerSystem` has no guard and no
  rejection path -- so a request routed only to a saga is a command,
  not a request. A type declared as both a request and a fact is
  refused as well. Consequence for YAML: a request port needs an FSM
  whose transition carries a guard, hence a registered component.
- **F5d landed (the consumption audit).**
  `AgentContractVerifier.verify_consumption` runs the derived systems
  against a view triggered by each declared port, in each state the
  agent declares, and requires an emitted event whose `causation_id`
  is the trigger. A refusal counts; silence does not. A component
  whose fields have no defaults cannot be audited, and the audit says
  so instead of guessing. `knt agent validate` calls it.
- **F6 landed (the inferred initial state).** `verify_definition`
  always verifies the FSM graph: without an explicit
  `initial_state` it infers the state from the component's default
  for the FSM's `state_field`. A component that is not a dataclass,
  declares no such field, or gives it no usable default is a
  violation, not a skipped check. No existing definition changed:
  every declared graph was already reachable and dead-end free.
- **F7 landed (the verifier decoupled).** The expected runtime surface
  is counted from the Concordos the definition declares, not from
  arithmetic over saga internals: the `concordos.saga._versioning`
  import is gone, and a change in what a saga installs no longer looks
  like an agent contract violation. The count stays independent of how
  `derive_runtime` aggregates, so a runtime that dropped a Concordo's
  system is still caught. The coupling check also caught F5d's own
  `kntgraph.agents._runtime` import, which now goes through the
  package's public surface.
- **F8 landed (docs and record hygiene).** The guide's duplicated
  `## 6` is renumbered; ADR-093 no longer names
  `verify_bundle_derivation` (it is `verify_runtime_derivation`), no
  longer promises `param_map` -- ADR-091 is Proposed and
  `SagaStepConfig` has no such field -- and no longer promises
  decorator helpers that do not exist; ADR-039's status stops claiming
  its removed symbols are implemented; `REFERENCE.md` no longer
  presents them as live API and points at `RoleComponent` in core.
- The red tests are the specification. Each one fails today for
  the reason the audit states, and passes when its phase lands.
  Guard tests (green today) pin behaviour the fix must not
  break; they are named in the same files and marked in their
  docstrings.
- F1 changes `verify_runtime_derivation`'s signature, so F6 and
  F7 must be rebased on it. F5b precedes F5c: the refusal rule
  reads the consumer set F5b builds.
- The framework's intent vocabulary already exists in the role
  systems — `user.intent`, `plan.request`, `summary.request`,
  `personalized.request`, each declared by a system through
  `REQUEST_EVENT_TYPE`. No naming convention is enforced by the
  port contract: the port declares whatever event type the
  adapter emits. `intent.<name>` is a recommendation, not a rule.
- A request that reaches the agent is processed by the agent's own
  systems and may emit inbound and/or outbound events. There is no
  "internal event" category: an event the agent emits and also
  consumes is simply not required to appear in `outbound_events`,
  and no producer is required for it in the fleet.
- The adapter contract is one event per request. `domain_phase` is
  the last domain event of the fold, so several requests appended
  in one batch hide all but the last from systems that read it.
- The LLM stays a tool. When it lands, it will be named in
  `RoleSpec.allowed_tools` and driven by saga steps, which means
  item 1's fail-closed Gate 2 is what keeps an LLM tool from
  being callable outside the agent's declared objective — the
  policy is the only place that scope is expressed today.
- Follow-ups deliberately left out: an `intent` mode on the
  IntentRouter (ADR-012), the classifier's label set coming from
  the declared ports (ADR-013), a strict topology mode,
  `ConcordoCatalog` failing fast on a duplicate name, and what
  the runtime should do with `domain_types`.
- **The gate.** The full gate failed twice after the phases landed and
  passed on the fourth run. The fixes were three commits: the blocks
  the complexity gate flagged were split (`686b65f`), the radon
  baseline was refreshed (`14dd9f5`, `86c9d91`) -- the practice DEBT
  §5.3 and §2.40 already record -- and the matcher's annotations were
  named (`2e24243`). Every fix was verified against `complexity`,
  `architecture` and `pyright` before the next full run.
