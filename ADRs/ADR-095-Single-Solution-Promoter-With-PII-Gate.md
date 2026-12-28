<!--
SPDX-FileCopyrightText: 2026 kinetgraph

SPDX-License-Identifier: Apache-2.0
-->

# ADR-095: One Solution promoter, with the PII gate inside the system

- **Status:** Accepted
- **Date:** 2026-12-26
- **Author:** kinetgraph architecture team
- **Related to:**
  - [ADR-010](./ADR-010-Memory-Business-Tier.md) — the Solution tier: extract, redact, project.
  - [ADR-034](./ADR-034-ToolCall-ECS-Components.md) — `ToolCallRequest` / `ToolCallCompletion`, the components the extractor reads.
  - [ADR-019](./ADR-019-Redis-Adapter-Typing.md) — the adapter-typing precedent the projector protocol follows.
  - [ADR-077](./ADR-077-Storage-Adapter-Exception-Translation.md) — typed translation at the adapter boundary (the promoter's fail-soft write path).
  - [`kntgraph-deprecation-policy`](../.agents/skills/kntgraph-deprecation-policy/SKILL.md) — §2.2: an exception to the deprecation cycle requires an ADR; §3 records this one.

---

## 1. Context

The vertical published **two** promoters with divergent contracts:

| | `SolutionPromoterSystem` | `SolutionPromoter` |
|---|---|---|
| Shape | `WorldSystem` consuming `solution.candidate_extracted` | adapter draining `SolutionPromotionBus` |
| PII gate | **none** — its docstring said "PII redaction: TODO … for now the promoter writes raw data" | `redact_candidate` |
| Stats | `{upserts, failed}` | `{upserts, pii_blocked, skipped, failed, by_tool}` |
| Wired in `src` / `examples` | `examples/09_knowledge_consolidation.py` | nowhere |

Three consequences followed from the split:

1. **The live path wrote raw PII.** The system handed `params` and `result` straight to the graph pool.
2. **The documented path was broken.** The example passed a `SolutionProjector` as `graph_pool`, but the projector exposes `async upsert(candidate)`, not `upsert_solution(dict)` — the first candidate raised `AttributeError`, which the fail-soft tuple did not catch.
3. **The extractor's contract was unfulfilled.** `SolutionExtractorSystem` documents that "the event data is a flat dict that the promoter consumes to build the full `SolutionCandidate`" — the system never built one.

The gated adapter also carried two defects found while covering it: `redact_candidate` never returned `None`, so the `pii_blocked` bucket was unreachable, and the `Redactor` alias typed the redactor as a sync callable while every call site awaited it.

---

## 2. Decision

**`SolutionPromoterSystem` is the only promoter, and the PII gate lives inside it.**

1. It rebuilds the `SolutionCandidate` from the flat `solution.candidate_extracted` event (`SolutionExtractor.candidate_from_extracted`), with the same fingerprints and tags the extractor computes.
2. It redacts the candidate through `redact_candidate` and writes it through a projector protocol — `async upsert(candidate: SolutionCandidate) -> int` — so `SolutionProjector` satisfies it directly.
3. **The redactor is required.** The promoter never writes unredacted data; a caller that has no redactor has no promoter.
4. **Fail-closed on PII, fail-soft on I/O.** A redactor that raises counts the candidate in `pii_blocked` and writes nothing; a projector that raises counts it in `failed` and the pump continues.
5. `PromoteStats` gains `pii_blocked`; `total` counts every outcome.
6. The system is `async` — both the redactor and the projector are awaitable, and the framework runs async systems in the dispatcher loop.

`SolutionPromoter`, `SolutionPromotionBus` and the adapter's `PromoteStats` are **removed**, with no re-export and no deprecation cycle. The deprecation policy asks for one minor cycle of `DeprecationWarning` before `git rm`, and requires an ADR for an exception: this is that record. The classes were never constructed outside tests, the branch already removes deprecations outright, and keeping a second promoter alive would keep the "which one is real?" question open.

---

## 3. Consequences

**Positive**

- One promoter, one gate, one stats contract. The path the example runs is the path that redacts.
- The projector is usable as-is (`upsert`), so the example no longer needs an adapter that never existed.
- `pii_blocked` is reachable and tested; the raw candidate cannot reach the graph.

**Negative**

- The system's call contract changed: `__call__` is `async`, `graph_pool` became `projector`, and `redactor` is required. Every caller updates in the same change (no runtime detection of the old API).
- A redactor is now mandatory: a deployment that had none must wire one (level 1 is a regex, no external dependency).
- `tests/unit/memory/test_solutions.py` loses its adapter and bus sections.

**Neutral**

- `SolutionCandidate`, `Problem`, `Action`, `Outcome` and the fingerprints stay where they are; only the promoter-side adapter is gone.

---

## 4. Alternatives considered

| Alternative | Why not |
|---|---|
| Keep both promoters | The split is what left the live path without a PII gate and the documented path broken. |
| Keep `GraphPoolLike.upsert_solution(dict)` | The real projector does not implement it; the example would still need an adapter, and the candidate triple would never be built. |
| Optional redactor (`None` = pass-through) | The default would be "write raw PII" — the exact behaviour this ADR removes. |
| Deprecate the adapter for one minor cycle | It was never wired; a deprecation warning on dead public surface is noise. Recorded here as the policy exception. |
