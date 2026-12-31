<!--
SPDX-FileCopyrightText: 2026 kinetgraph

SPDX-License-Identifier: Apache-2.0
-->

# TASK-declarative-agent-loose-ends — Close the declarative agent API's loose ends

- **BC:** `agents`
- **Feature doc:** [`docs/declarative_agent_modelling.md`](../declarative_agent_modelling.md)
- **Status:** `DONE`
- **Criado:** 2026-12-31
- **Concluído:** 2026-12-31

## Context

The hardening task closed with three loose ends it named but did not
resolve, plus two follow-ups it deliberately left out. None of them is
inventoried debt: the machine inventory cannot see them, and nothing
in `DEBT.md` tracks them. They are gaps between what a declaration
promises and what the runtime does.

`AgentDefinition.domain_types` is read by the loader and by the
verifier, and by nothing else: `derive_runtime` ignores it, so an
agent can declare a domain surface that excludes the component its own
FSM governs and still install. A definition file cannot declare
systems, so the only refusal path it has for a request port is a
guarded FSM transition -- the CLI guide says so, but the loader
accepts a file that has none and the error only surfaces later, in the
verifier's generic message. `param_map` is promised by no schema, yet
nothing pins that. And two follow-ups stayed open: `ConcordoCatalog`
silently drops a duplicate name, and nothing requires an agent to
declare an interface at all.

Every behavioural change below has a red test written **before** the
fix. The `param_map` test is a guard: the schema already refuses the
key, and the task is to pin that so a future schema change cannot
quietly start accepting it.

## Scope

**Included:**

- The declared domain surface is enforced where the runtime is derived.
- The loader refuses a request port a definition file cannot refuse,
  with the dotted path of the offender.
- The `param_map` rejection is pinned by a test.
- `ConcordoCatalog` fails fast on a duplicate name.
- A strict topology mode: `verify_fleet(strict=True)` and
  `knt agent validate --strict`.
- ADR amendments for the contracts that change (ADR-069, ADR-088,
  ADR-090) and the ADR-093 example that the new loader rule touches.

**Out of scope:**

- **Implementing ADR-091's `param_map`.** The ADR is Proposed and
  `SagaStepConfig` has no such field; this task pins the absence.
- **A read boundary for `domain_types`.** Enforcing the declared
  surface at `ctx.get_component` would add a field to `FSMConfig` and
  `SagaConfig` and change every Concordos call site.
- **Making strict topology the default.** ADR-090 §3 keeps the empty
  interface for backwards compatibility; flipping the default breaks
  every vertical that declares none.
- **The LLM cognitive layer** and **an `intent` mode on the
  IntentRouter** (ADR-012) — unchanged from the hardening task.

## Decisions

| # | Decision | Rationale | ADR / Skill |
|---|---|---|---|
| C1 | `derive_runtime` refuses a declared surface that excludes the FSM's `component_type`; `StepContext` stays a free read | The declaration becomes a library gate instead of a test-tier-only check, which is the pattern the loader already follows; a read boundary would change every Concordos config | ADR-088 amendment |
| C2 | The loader refuses a request port with no guarded transition, with the dotted path of the port | A file cannot declare systems, so a guarded transition is its only refusal path; the schema knows where the port sits, so the error can name it | ADR-093 |
| C3 | `param_map` stays absent; a test pins the rejection and the error names the key | ADR-091 is Proposed and `SagaStepConfig` has no such field | ADR-091 |
| C4 | `ConcordoCatalog` raises `DuplicateConcordoNameError`; the Protocol and the catalog move to `concordos/_catalog.py` | First-wins dedupe hides a real collision; the move keeps `concordos/__init__.py` above its baseline MI, which has no headroom at all | ADR-069 amendment |
| C5 | Strict topology is opt-in: `verify_fleet(..., strict=True)` and `--strict` | The empty interface is ADR-090's own backwards-compatibility mitigation; a default flip is a breaking change | ADR-090 amendment |

## Phases

| # | Phase | Deliverable | Verified by |
|---|---|---|---|
| F1 | The declared domain surface is enforced at derivation | `agents/_domain_surface.py`, `agents/_runtime.py`, ADR-088 | `tests/agents/unit/test_agent_domain_surface.py` |
| F2 | The loader refuses an unrefusable request port; the tool-coherence error names `policy` | `agents/_loader.py`, ADR-093 example | `tests/agents/unit/test_agent_loader_request_ports.py` |
| F3 | The `param_map` rejection is pinned | test only | `tests/agents/unit/test_agent_loader_request_ports.py::test_param_map_is_refused_and_named` |
| F4 | The catalog fails fast on a duplicate name | `concordos/_catalog.py`, `concordos/__init__.py`, ADR-069 | `tests/unit/concordos/test_catalog.py` |
| F5 | Strict topology mode | `testing/agent_harness.py`, `cli/commands/agent.py`, ADR-090, CLI guide | `tests/agents/unit/test_agent_strict_topology.py` |

## Definition of Done

- [x] **D1** — `runtime()` refuses a declared domain surface that excludes the component its FSM governs; an empty surface and a matching surface still derive.
  - check: `uv run pytest tests/agents/unit/test_agent_domain_surface.py`
- [x] **D2** — ADR-088 records that the surface is enforced at derivation and is not a read boundary.
  - check: `uv run pytest tests/agents/unit/test_agent_docs_consistency.py::test_adr_088_records_the_domain_surface_enforcement_point`
- [x] **D3** — A definition file declaring a request port with no guarded transition fails at load time with the dotted path of the port; a guarded one loads.
  - check: `uv run pytest tests/agents/unit/test_agent_loader_request_ports.py`
- [x] **D4** — The loader's tool-coherence error names `policy.allowed_tools`, not the removed `persona`.
  - check: `uv run pytest tests/agents/unit/test_agent_loader_request_ports.py::test_tool_coherence_error_names_the_policy_field`
- [x] **D5** — A definition file carrying `param_map` is refused and the error names the key.
  - check: `uv run pytest tests/agents/unit/test_agent_loader_request_ports.py::test_param_map_is_refused_and_named`
- [x] **D6** — `ConcordoCatalog` raises on a duplicate name; distinct names still install.
  - check: `uv run pytest tests/unit/concordos/test_catalog.py`
- [x] **D7** — `verify_fleet(strict=True)` rejects an agent that declares no interface; the default mode stays permissive.
  - check: `uv run pytest tests/agents/unit/test_agent_strict_topology.py`
- [x] **D8** — `knt agent validate --strict` fails a fleet that declares no interface and accepts a declared one.
  - check: `uv run pytest tests/unit/cli/test_agent_validate_robustness.py`
- [x] **D9** — ADR-069 and ADR-090 record the amended contracts, and the CLI guide documents `--strict`.
  - check: `uv run pytest tests/agents/unit/test_agent_docs_consistency.py`
- [x] **D10** — The debt inventory is unchanged: no new entry of any kind.
  - check: `uv run pytest tests/architecture/test_debt_inventory.py`
- [x] **D11** — Complexity sits at the original baseline and pyright is clean.
  - check: `uv run python scripts/ci.py --only complexity`
  - check: `uv run python scripts/ci.py --only pyright`
- [x] **D12** — The full gate passes.
  - check: `uv run python scripts/ci.py`

## Implementation notes

- The complexity gate compares against `.radon-baseline.json`, and a
  baseline update may only ever reduce debt. Two files this task
  touches have almost no headroom: `concordos/__init__.py` sits
  exactly at its baseline MI, and `testing/_agent_interface_check.py`
  has 1.22 of slack. New behaviour goes into new private modules, and
  every touched file is measured before the next full run.
- `docs/tasks/*.md` is scanned for broken relative links by the debt
  inventory, so every link in this plan resolves.
- The complexity gate has no tolerance, and two edits this task made
  tripped it: shortening a docstring by one line in `cli/_scanner.py`
  lowered its MI by 0.015, and a single `if strict:` grew
  `verify_fleet`'s cyclomatic complexity from 3 to 4. Both were
  resolved in the code -- the docstring kept its three lines, the
  branch moved behind a `required` flag on a new helper -- and the
  baseline was never touched.
- F3 needed no code. The schema already refuses `param_map`; the test
  written in the red-tests commit pins it.
- Moving the Protocol and the catalog into `concordos/_catalog.py`
  raised `concordos/__init__.py` from exactly its baseline MI to 100,
  which is what made the fail-fast change affordable there.
- The red tests are the specification: each one fails today for the
  reason its module docstring states, and passes when its phase lands.
  Tests named `*_still_*` are guards -- green today, and they must stay
  green.
