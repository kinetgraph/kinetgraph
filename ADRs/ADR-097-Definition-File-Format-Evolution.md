<!--
SPDX-FileCopyrightText: 2026 kinetgraph

SPDX-License-Identifier: Apache-2.0
-->

# ADR-097: The definition-file format only grows

- **Status:** Accepted
- **Date:** 2027-01-01
- **Author:** kinetgraph architecture team
- **Related to:**
  - [ADR-093](./ADR-093-Declarative-Agent-Loader-Definition-Implementation-Split.md) — the loader and the definition-file surface this decision constrains.
  - [ADR-092](./ADR-092-Declarative-Definition-Versioning-and-In-Flight-Replay.md) — the amendment that removed `AgentDefinition.version`, and why a version that nothing reads is a false promise.
  - [`kntgraph-deprecation-policy`](../.agents/skills/kntgraph-deprecation-policy/SKILL.md) — the warning cycle a key follows when it must go away.
  - [`kntgraph-harness`](../.agents/skills/kntgraph-harness/SKILL.md) — a rule lives in a skill **and** in an executable check.

---

## 1. Context

[ADR-093](./ADR-093-Declarative-Agent-Loader-Definition-Implementation-Split.md)
gave `AgentDefinition` a file form: a YAML or JSON document the loader
validates into the frozen dataclass. The format has **no version field**,
and the loader rejects a top-level `version` — the agent-level version was
removed by the [ADR-092](./ADR-092-Declarative-Definition-Versioning-and-In-Flight-Replay.md)
amendment because nothing read it.

The question this ADR answers is what the format promises instead. A
version field would buy three things: discrimination (which revision a file
targets), migration (a tool upgrading an old file), and refusal (a tool
declining a file it cannot read). The third already exists — the schema is
`extra="forbid"`, so an unknown key is an error, not a silent
misinterpretation. The first two only matter if the format is allowed to
break, and the commitment is the opposite: **a definition file written
today must keep loading, with no migration, ever.**

## 2. Decision

**The format is additive-only.**

1. A new key is **optional**, and its default preserves the behaviour a
   file without it had.
2. No key is **removed, renamed or narrowed**. Narrowing counts: a key
   that accepted `int | str` and now accepts `int` breaks a file that
   carried a string.
3. No existing key **changes meaning**. A key that meant one thing and now
   means another is a break with no error to show for it.
4. A key that must go away follows the deprecation policy: a warning
   cycle, then removal — and the file keeps loading for the whole cycle.

**There is no version field.** A version exists to discriminate and to
migrate; this format needs neither, and a field that advertises a migration
path invites the break it would then pay for. The precedent is the removed
`AgentDefinition.version`: a version nothing reads is a false promise.

**The promise is enforced by a corpus, not by a field.** The files under
`tests/agents/definitions/` must load forever, and the check
`tests/agents/unit/test_definition_compat.py` asserts three things: every
corpus file still loads; the corpus uses every key the schema declares; and
an unknown key is refused with the key named. A key that is removed,
renamed or narrowed breaks a corpus file; a key that is added without a
corpus file fails the coverage assertion, which forces the author to write
the file that will guard it.

## 3. Scope and detector

The decision covers the **file** format: the top-level document, the
`policy`, `interface`, `fsm` and `sagas` sections, and the Specification
expressions the loader compiles. It does not cover `FSMConfig.version` or
`SagaConfig.version`, which are the *runtime* versioning of an in-flight
state machine and workflow ([ADR-092](./ADR-092-Declarative-Definition-Versioning-and-In-Flight-Replay.md)),
and it does not cover the Python `AgentDefinition` API, whose compatibility
is the deprecation policy's business.

The detector is the corpus check. It is **fail-fast**: a corpus file that
stops loading, or a schema key no corpus file uses, breaks the gate.

## 4. Consequences

**Positive.** No definition file is ever migrated, and no tool has to
carry a migration table. The format's growth is visible in the corpus: a
new key arrives with a file that exercises it, so the next change has
something to break if it is careless.

**Negative.** The format cannot introduce a breaking revision without a new
decision — which is the point, but it does mean a future "v2 with different
semantics" is an ADR, not a field. The corpus grows with the schema, and a
key added without a file fails the gate.

**Neutral.** A reader older than the file it reads still fails, with the
unknown key named. That is the whole diagnostic the format needs: it cannot
tell "newer file" from "typo", and it should not guess.

## 5. Alternatives considered

- **A `format_version` field.** Rejected. It buys discrimination and
  migration, neither of which this format needs, and it advertises a
  migration path the commitment rules out.
- **A `min_reader` marker.** Rejected for now. The unknown-key error
  already fails closed and names the key; a marker would only help a reader
  distinguish "newer file" from "typo", which is not worth a field in every
  file. Revisit if a reader ever needs that distinction.
- **Versioned directories (`definitions/v1/`, `v2/`).** Rejected. Same
  migration implication, with the extra cost of a directory layout to
  maintain.
- **No corpus, only the policy.** Rejected. A policy nothing checks is
  prose, and prose ages: the removed `AgentDefinition.version` was exactly
  that.
