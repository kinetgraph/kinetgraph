<!--
SPDX-FileCopyrightText: 2026 kinetgraph

SPDX-License-Identifier: Apache-2.0
-->

# TASK-declarative-examples-and-cli-tutorial — Redesign the declarative examples and the CLI tutorial

- **BC:** `agents`
- **Feature doc:** [`docs/cli_guide.md`](../cli_guide.md)
- **Status:** `DONE`
- **Criado:** 2027-01-01
- **Concluído:** 2027-01-01

## Context

Measuring what `--strict` would cost turned up that the repository's two
declarative teaching artifacts disagree with the code and with each other.

`examples/30_declarative_agent_modelling.py` teaches one agent and says
nothing about ports, so it is the only non-test declaration that owes an
interface under `--strict`. It also reaches into a private module
(`concordos.saga._components`) to build a saga view.

`docs/cli_guide.md` builds a weather platform, but the example it ships
(`examples/knt-cli/weather_platform`) is a partial state of that tutorial:
it has no concordos and no sweep, its component lacks the `status` field
the tutorial's state machine reads, its event module imports
`kntgraph.core.correlation`, which does not exist, and its dispatcher
predates the derived one. The guide's §6 snippet is also behind the agent
template, which now emits `interface=AgentInterface()`, and the template's
own docstring still teaches `persona`.

## Scope

**Included:**

- Example 30 redesigned as a two-agent fleet: a request port that can be
  refused, a fact that crosses the boundary, a consumer that reacts, and
  the fleet verification that holds them together.
- The shipped weather example completed to the tutorial's end state, and
  the guide quoting the shipped files instead of paraphrasing them.
- The guide's validation section rewritten as a walkthrough.
- The agent template's stale prose.

**Out of scope:**

- **The weather platform's runtime behaviour.** The example stays a
  scaffold: the shipped files become the tutorial's end state, but no new
  business logic lands in the system or the tool.
- **Making `--strict` the default.** Unchanged from the previous task.
- **The `knt` commands' own behaviour.** The tutorial is aligned to the
  commands, not the other way round.

## Decisions

| # | Decision | Rationale | ADR / Skill |
|---|---|---|---|
| C1 | Example 30 becomes two agents -- `order-intake` and `order-fulfilment` -- instead of one | The port contract is a relation between agents; a single agent cannot demonstrate a producer, a consumer and a fleet check | ADR-090 |
| C2 | The intake agent's request port is refused by a guarded transition, and no terminal outbound event is invented | A refusal is an event (ADR-065 §3.2); a terminal event nothing emits would be a declaration that lies | ADR-090 |
| C3 | The shipped weather example is completed, and the guide quotes it with a `# src/...` header per full file | A tutorial whose end state is not the artifact teaches a project that does not exist | kntgraph-harness |
| C4 | Long files (the tool and the system) stay excerpts; the short ones the declaration depends on are quoted in full and verified | Fidelity where drift changes what a reader builds, readability where it does not | — |
| C5 | A documented command may declare `# expect: fail`, and the guard asserts it really fails | The walkthrough's first step fails on purpose; a tutorial that cannot show a failure cannot teach the error | kntgraph-testing |

## Phases

| # | Phase | Deliverable | Verified by |
|---|---|---|---|
| F1 | Example 30 as a two-agent fleet | `examples/30_declarative_agent_modelling.py` | `tests/unit/examples/test_example_30_fleet.py` |
| F2 | The weather example completed; the guide quotes it | `examples/knt-cli/weather_platform/**`, `docs/cli_guide.md` | `tests/unit/examples/test_cli_guide_quotes.py`, `tests/unit/cli/test_cli_guide_commands.py` |
| F3 | The validation walkthrough | `docs/cli_guide.md`, the documented-command guard | `tests/agents/unit/test_agent_docs_consistency.py::test_every_documented_validate_command_passes` |
| F4 | The template stops teaching `persona` | `src/kntgraph/cli/templates/agent.py.jinja` | `tests/unit/cli/test_templates.py::test_agent_template_teaches_no_removed_symbol` |

## Definition of Done

- [x] **D1** — Example 30 declares two agents whose ports pass `verify_definition`, `verify_fleet(strict=True)` and `verify_consumption`.
  - check: `uv run pytest tests/unit/examples/test_example_30_fleet.py`
- [x] **D2** — Example 30 imports no private framework module.
  - check: `uv run pytest tests/unit/examples/test_example_30_fleet.py::test_example_30_imports_no_private_framework_module`
- [x] **D3** — Example 30 still imports, runs end to end, and uses the library's declarative model.
  - check: `uv run pytest tests/unit/examples/test_example_30_declarative_agent.py`
- [x] **D4** — The shipped weather agent declares its concordos and its interface, and passes `verify_definition` and `verify_fleet(strict=True)` with its external event declared.
  - check: `uv run pytest tests/unit/examples/test_weather_platform_agent.py`
- [x] **D5** — Every full-file quote in the CLI guide matches the shipped example file it names.
  - check: `uv run pytest tests/unit/examples/test_cli_guide_quotes.py`
- [x] **D6** — Every `knt` command the CLI guide documents runs, in order, in a fresh project.
  - check: `uv run pytest tests/unit/cli/test_cli_guide_commands.py`
- [x] **D7** — The guide's validation walkthrough is documented, and every documented command's outcome matches its marker.
  - check: `uv run pytest tests/agents/unit/test_agent_docs_consistency.py::test_every_documented_validate_command_passes`
- [x] **D8** — The rendered agent template names no removed symbol.
  - check: `uv run pytest tests/unit/cli/test_templates.py::test_agent_template_teaches_no_removed_symbol`
- [x] **D9** — The debt inventory is unchanged, complexity sits at the baseline and pyright is clean.
  - check: `uv run pytest tests/architecture/test_debt_inventory.py`
  - check: `uv run python scripts/ci.py --only complexity`
  - check: `uv run python scripts/ci.py --only pyright`
- [x] **D10** — The full gate passes.
  - check: `uv run python scripts/ci.py`

## Implementation notes

- The example's smoke test stopped pinning one exact import line: the
  example legitimately imports `AgentInterface` as well, and the guard's
  intent -- no local copy of the vocabulary -- is unchanged.
- The quote guard drops the SPDX header block before comparing, because a
  quote omits it; every other line must match.
- The tutorial's saga command changed: it named `resolve_weather`, a tool
  the context never declares, so the agent it produced failed
  verification. The guide now says why a saga may not reach outside the
  context's tools.
- The weather example's event module imported `kntgraph.core.correlation`
  on `main` too; this task fixes it without claiming it.
- The guide grew to six verified quotes. The tool and the system stay
  excerpts, per C4: quoting them would bury the declaration.
- The red tests are the specification. Tests named `*_still_*` are guards:
  green today, and they must stay green.
- The quote-fidelity guard compares a guide block with its file after
  dropping the SPDX header and blank lines, so re-wrapping a paragraph in
  either place fails the guard -- which is the point.
- The command guard skips what a tutorial shows but a test cannot run: the
  installer, `uv sync`, the server start and the `curl` examples.
- The weather example's event module is broken on `main` too
  (`kntgraph.core.correlation` does not exist); this task fixes it without
  claiming it.
