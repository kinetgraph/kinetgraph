<!--
SPDX-FileCopyrightText: 2026 kinetgraph

SPDX-License-Identifier: Apache-2.0
-->

# TASK-solution-promoter-single-path — One promoter, with the PII gate inside the system

- **BC:** `agents.memory` (Solution tier)
- **Feature doc:** [`ADRs/ADR-095-Single-Solution-Promoter-With-PII-Gate.md`](../../ADRs/ADR-095-Single-Solution-Promoter-With-PII-Gate.md)
- **Status:** `DONE`
- **Criado:** 2026-12-26
- **Concluído:** 2026-12-26

## Context

The vertical published two promoters. `SolutionPromoterSystem` — the one
the example wires — had no PII gate and wrote `params` / `result` raw to
the graph, and its write protocol (`upsert_solution(dict)`) was not
implemented by the real `SolutionProjector`, so the documented path
raised `AttributeError`. `SolutionPromoter` — the only class with a
redaction gate — was constructed nowhere outside tests, and carried a
dead `pii_blocked` branch and a `Redactor` alias that typed the redactor
as sync while every call site awaited it.

## Scope

**Included:**

- `SolutionPromoterSystem` rebuilds the candidate, redacts it
  (fail-closed) and writes it through a projector protocol.
- Removal of `SolutionPromoter`, `SolutionPromotionBus` and the
  adapter's `PromoteStats`, with no re-export.
- The example, the vertical exports and the framework docstrings that
  named the adapter.

**Out of scope:**

- The projector's Cypher and resilience wiring (unchanged).
- The review-queue publisher (`SolutionReviewPublisherSystem`).
- Any change to the extractor's emitted event shape.

## Decisions

| # | Decision | Rationale | ADR / Skill |
|---|---|---|---|
| D1 | The system is the only promoter; the gate lives inside it | The wired path must be the redacting path | [ADR-095](../../ADRs/ADR-095-Single-Solution-Promoter-With-PII-Gate.md) |
| D2 | The redactor is required (no pass-through) | The default must not be "write raw PII" | [ADR-095](../../ADRs/ADR-095-Single-Solution-Promoter-With-PII-Gate.md) §2.3 |
| D3 | The adapter is removed without a deprecation cycle | Never wired outside tests; the policy's exception requires an ADR, which is 095 | [`kntgraph-deprecation-policy`](../../.agents/skills/kntgraph-deprecation-policy/SKILL.md) §2.2 |

## Phases

| # | Phase | Deliverable | Verified by |
|---|---|---|---|
| F1 | The gate inside the system | `solution_promoter.py`, `_promoter_helpers.py`, `SolutionExtractor.candidate_from_extracted` | `tests/agents/unit/memory/test_promoter_fail_closed.py` |
| F2 | Removal of the adapter surface | `_promoter.py`, `_bus.py`, `_values.PromoteStats`, both `__init__` exports | `tests/agents/unit/memory/test_solution_promoter.py::test_the_adapter_surface_is_gone` |
| F3 | Call sites | `examples/09_knowledge_consolidation.py`, `tools/descriptors.py`, `tools/protocol.py`, `tests/unit/tools/test_import_graph.py` | `tests/unit/tools/test_import_graph.py` |

## Definition of Done

- [x] **D1** — A redactor that fails blocks the candidate: nothing is written and the candidate is counted as `pii_blocked`
  - check: `uv run pytest tests/agents/unit/memory/test_promoter_fail_closed.py`
- [x] **D2** — The system redacts and writes through the projector, reporting each outcome in its stats
  - check: `uv run pytest tests/agents/unit/memory/test_solution_promoter.py`
- [x] **D3** — The adapter, the bus and the adapter stats are gone, with no re-export
  - check: `uv run pytest tests/agents/unit/memory/test_solution_promoter.py::test_the_adapter_surface_is_gone`
- [x] **D4** — The framework-tier file that covered the adapter no longer imports it and still passes
  - check: `uv run pytest tests/unit/memory/test_solutions.py`
- [x] **D5** — The single CI gate passes
  - check: `uv run python scripts/ci.py`

## Implementation notes

- The write protocol changed from `GraphPoolLike.upsert_solution(dict) -> int`
  (sync) to `SolutionProjectorLike.upsert(candidate) -> int` (async), so the
  real `SolutionProjector` satisfies it without an adapter.
- `SolutionExtractor.candidate_from_extracted` rebuilds the triple from the
  flat event; it reuses the extractor's fingerprints and its async tag
  extraction, so the promoter does not duplicate the candidate shape.
- `tests/agents/unit/memory/test_promoter_redaction_paths.py` was removed: its
  two tests moved to `test_promoter_fail_closed.py` (redaction coercion) and
  to `tests/unit/knowledge/test_solution_projector.py` (the projector's
  timeout guard).
- The verticals baseline did **not** need a re-freeze: the gate measures
  86.03% against the frozen 86.02%, and `agents/` rose to 99.59% (486/488)
  because the deleted adapter took three uncovered branches with it. The
  phantom arcs the one-line `...` stubs contributed (ADR-094) were offset by
  the branches this change added, all covered.
- The radon baseline **was** re-frozen: the promoter's rewrite moved its
  maintainability index from 76.8 to 72.9 and `__call__` was flattened to
  CC 3. Every other block is at or below its previous value.
