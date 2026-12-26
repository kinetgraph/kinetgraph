<!--
SPDX-FileCopyrightText: 2026 kinetgraph

SPDX-License-Identifier: Apache-2.0
-->

# ADR-094: Protocol and abstract stubs raise `NotImplementedError`

- **Status:** Accepted
- **Date:** 2026-12-26
- **Author:** kinetgraph architecture team
- **Related to:**
  - [ADR-079](./ADR-079-Frozen-Dataclass-In-Place-Of-TypedDict.md) — the shape primitives (`frozen` dataclass, `Mapping[K, V]`, `JsonValue`); a stub is the absence of a shape, and this ADR decides how that absence is spelled.
  - [ADR-089](./ADR-089-Architecture-Fitness-Harness-for-Model-Driven-Evolution.md) — the harness: a rule lives in a skill **and** in an executable check.
  - [`kntgraph-type-discipline`](../.agents/skills/kntgraph-type-discipline/SKILL.md) — where the typing rules are read.
  - [`kntgraph-harness`](../.agents/skills/kntgraph-harness/SKILL.md) — the regime model (`fail-fast` vs `conditional`) and the *Check inventory*.

---

## 1. Context

A method that declares a contract without implementing it — a `Protocol`
method, an `@abstractmethod` — is written today in one of three shapes:

```python
class Sink(Protocol):
    def write(self, data: str) -> int: ...            # ellipsis
    def flush(self) -> None:                          # docstring only
        """Flush the buffer."""
    def close(self) -> None: pass                     # pass
```

All three are **callable**, and all three return `None`. Nothing in the
type system stops a caller from invoking the base: the mis-wiring is
silent, and it surfaces later as an `AttributeError` on `None` or as a
`None` flowing into a value that was declared non-optional.

Three independent signals say the ellipsis is the wrong spelling here:

1. **Pyright** treats a docstring-only body as an *implemented* body and
   then demands a return on every path (`reportReturnType`). Writing a
   stub that way breaks the type gate, whose baseline is zero errors.
2. **CodeQL** reports the ellipsis body as a statement with no effect.
3. **Precedent inside the repository**: `src/kntgraph/memory/base.py`
   already raises `NotImplementedError` in four abstract methods.

### 1.1 Calibration (2026-12-26)

The detector described in §3 reports **130** sites under
`src/kntgraph`: `infra` 84, `knowledge` 11, `runner` 11, `security` 8,
`core` 7, `resilience` 3, `tools` 3, `agents` 1, `cli` 1, `concordos` 1.
None of them is an `@overload` declaration, so the migration has no
overload semantics to preserve.

---

## 2. Decision

**A stub body raises `NotImplementedError`.**

```python
class Sink(Protocol):
    def write(self, data: str) -> int:
        raise NotImplementedError
```

A stub is a declaration, not an implementation: calling it is a
programming error, and the error must be loud at the call site instead
of silent at the boundary. This is the behaviour typed languages give
for free; the annotation is the contract, and `NotImplementedError` is
its runtime shadow.

A docstring may still precede the `raise`; a `# pragma: no branch` on
the `raise` keeps the branch-coverage gates from reporting the
never-executed body as a partial branch.

---

## 3. Scope and detector

**In scope** — a method whose body is `...`, `pass`, or a docstring
only, when either:

- the method is declared in a class that inherits `Protocol` (directly,
  as `typing.Protocol`, or transitively through another protocol of the
  same module); or
- the method is decorated with `@abstractmethod`.

**Out of scope** (calibration results, not guesses):

- `@overload` declarations — they must not have a body.
- Plain-class methods with an intentionally empty body
  (`tools/executors.py::AsyncInProcFactory.__init__` is a documented
  no-op).
- Classes used structurally without inheriting `Protocol`
  (`core/_typing.py::HTTPExceptionLike`): a nominal class whose methods
  are stubs is a different problem, with a different fix.

The detector is `tests/architecture/_debt.py::_collect_stub_bodies`. It
is AST-based, and a debt's identity is
`(path, "stub-body", "Class.method")` — line numbers shift on unrelated
edits and are navigation only.

---

## 4. Regime: conditional

The rule is enforced in the **conditional** regime, through the debt
inventory:

- the 130 known sites are recorded in `.debt-baseline.json`;
- `tests/architecture/test_debt_inventory.py` fails only on a site the
  baseline does not record — a **new** stub, or a stub in a file that
  was clean;
- the `fix-on-touch` policy drains the inventory: when a file is
  touched, its stubs are corrected in the same pass.

A `fail-fast` rule would have failed the CI on the mere existence of the
130 sites, which the harness forbids: a check that fails on existing
debt trains the team to ignore the CI. The inventory keeps the rule
enforceable from the first commit without a migration campaign.

---

## 5. Consequences

**Positive**

- A caller that reaches a base stub gets `NotImplementedError` at the
  call site instead of `None` flowing downstream.
- Pyright and CodeQL agree with the shape: no `reportReturnType` on a
  stub, no "statement has no effect".
- The rule is executable: a new `...` body in a `Protocol` fails the
  architecture step with the file, the line and the remedy.

**Negative**

- The migration is not free: 130 sites, drained by `fix-on-touch`, not
  by a campaign.
- Any code that *did* call a base stub and relied on the `None` return
  now raises. That is the intended behaviour change; a protocol method
  was never an implementation.
- `raise NotImplementedError` is a statement, so it costs one source
  line per stub; the `radon mi` gate counts it (the gate runs `radon mi`
  without `--multi`, so a docstring costs source lines too).

**Neutral**

- `runtime_checkable` protocols are unaffected: `isinstance` tests the
  presence of the attributes, never their bodies.

---

## 6. Alternatives considered

| Alternative | Why not |
|---|---|
| Keep `...` | Silent `None`; CodeQL flags it; the typed-language semantics the project wants are absent. |
| Docstring-only body | Pyright reads it as an implemented body and demands a return on every path — it breaks the zero-error type gate. |
| `pass` | Same silent `None` as the ellipsis, with no advantage. |
| `fail-fast` from day one | 130 pre-existing sites would make the CI fail on the existence of debt (harness §2). |
| Delete the stubs (no body at all) | Not valid Python for a method that must be callable through the protocol. |
