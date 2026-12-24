<!--
SPDX-FileCopyrightText: 2026 kinetgraph

SPDX-License-Identifier: Apache-2.0
-->

---
name: defect-to-check
description: Policy for turning recurring defects, contract gaps, and architectural bugs into executable checks so the same class of failure cannot silently return. Use when fixing a bug that revealed a missing invariant or contract check. Trigger keywords: defect-to-check, recurring bug, missing invariant, architecture check, non-vacuous, check sanity, regression class.
---

# Defect-to-Check — turn every defect class into an executable check

You are reading this rule because you found a **defect** — a bug, a
contract gap, or a violated architectural invariant that slipped past
the existing suite.

## The policy

> **Fix the defect, then make the whole *class* of defect impossible
> to reintroduce silently.**

A unit test pins one behaviour. An architectural or contract check
pins the **invariant** across the entire codebase.

## The three deliverables

| # | Deliverable | Where | Proof |
|---|---|---|---|
| 1 | **The fix** | `src/kntgraph/` | Red -> Green TDD unit test |
| 2 | **The check** (when the defect is structural or cross-cutting) | `tests/architecture/` or `kntgraph.testing` | Non-vacuity proof in `tests/architecture/test_check_sanity.py` |
| 3 | **Registration** | `.agents/skills/kntgraph-harness/SKILL.md` | `tests/architecture/test_harness_parity.py` passes |

## Rules for a new check

1. **Catch the class, not just the line.** Assert the structural
   invariant (e.g. *"framework modules never name agent-model types"*),
   not one specific file path.
2. **Prove non-vacuity.** Every detector in `tests/architecture/` must
   have a synthetic violation test in
   `tests/architecture/test_check_sanity.py` proving it actually fails
   when the invariant is broken.
3. **Choose the right regime.** Structural contamination is
   `fail-fast`; pre-existing local debt is `conditional` (recorded in
   `.debt-baseline.json`).
4. **Stay lean.** Do not add an architecture check for single-site
   business logic — a behaviour unit test is the right tool there.
