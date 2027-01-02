<!--
SPDX-FileCopyrightText: 2026 kinetgraph
SPDX-License-Identifier: Apache-2.0
-->

# kntgraph — Documentation

Public documentation for the `kntgraph` framework
and the `agents` sub-module.

The docs in this directory are the **canonical,
curated, and translated to English** reference.
Historical context lives in the
[`ADRs/`](https://github.com/kinetgraph/kntgraph/tree/main/ADRs)
directory (some are still in PT-BR — kept as
historical records).

## Getting started

- [Migration v0.20 → v0.30](migration.md) — every
  breaking change since v0.20.4 and what replaced it.
- [Quick Start](quickstart.md) — 5-minute
  installation and "hello world" example.
- [Architecture](architecture.md) — overview of
  the three pillars (ECS, event sourcing,
  resilience) and how the pieces fit together.

## Concepts

- [Event Sourcing](event_sourcing.md) — the
  `EventLog` and the `World.fold` algorithm.
- [ECS](ecs.md) — pure-ECS agent model with
  `World`, `AgentView`, and `WorldSystem`.
- [Dual Lifecycle](architecture.md#dual-lifecycle)
  — operational vs. domain events.
- [Querying the World](query.md) — efficient
  queries over agent state.
- [Resilience](resilience.md) — circuit breaker,
  retry, bulkhead, timeout, fallback.
- [Security](security/) — event signing, API
  keys, RBAC, ACL.
- [Checkpoints](checkpoints.md) — durable commit
  points in the `ReactiveDispatcher`.
- [Redis connection lifecycle](redis_connection_lifecycle.md)
  — one pool per process, who owns it, how to size it, and
  how to close it.

## Capabilities

- [Tools](tools.md) — the `Tool` Protocol,
  `WorkerManager` registration, idempotency.
- [SSE Subscribe](sse_subscribe.md) — the
  `GET /agents/{agent_id}/events` endpoint that
  replaced the legacy long-poll status endpoint,
  removed in v0.30 (ADR-065 §3.1).
- [Routing](routing.md) — the extraction contracts
  (intent, arguments, entities) and where they are used.
- [Solution tier (ADR-010)](consolidation.md) —
  tool-call re-use, PII gate, man-in-the-loop
  review.
- [GraphRAG](graphrag.md) — FalkorDB projection,
  `GraphRAGRetriever`, top-k by cosine distance.
- [Embeddings](embedding.md) — Hash, Ollama
  (`paraphrase-multilingual`), vector index
  dimension.
- [Dead Letter Queue](dead_letter_queue.md) —
  failure replay path.
- [Zero Token Architecture (ZTA)](zta.md) —
  `RuleBasedChatSystem` + `SolutionLookupSystem`
  (ADR-049): software handlers before LLM, read-side
  cache, hybrid dispatcher stack.
- [BusinessFSM](business_fsm.md) — the pure state
  machine Concordo (ADR-071): guards, on-entry
  events, terminal states.
- [WorkflowSaga](workflow_saga.md) — the tool-call
  orchestration Concordo (ADR-072): steps,
  enrichment, compensation, timeouts.
- [Specification Pattern](specification_pattern.md) —
  composable business rules (ADR-069 §2): fluent
  composition (`and_`, `or_`, `not_`), guards, and conditions.
- [Declarative Agent Modelling](declarative_agent_modelling.md) —
  how to model an agentic application: one declaration
  derives the runtime, and the same rule works in both
  execution cycles (ADR-088).

## Release process

- [PyPI publishing runbook](pypi_publishing_runbook.md) —
  operator-side setup (PyPI Trusted Publisher,
  GitHub `pypi` Environment) + per-release
  `gh workflow run` flow (ADR-052).

## Architecture decisions

The full list of ADRs is in the
[`ADRs/`](https://github.com/kinetgraph/kntgraph/tree/main/ADRs)
directory. The most important ones for new
contributors:

- [ADR-001: Arquitetura](../ADRs/ADR-001-Arquitetura.md) —
  the three pillars (ECS / event sourcing /
  resilience).
- [ADR-002: Replay canônico](../ADRs/ADR-002-Replay-Puro.md) —
  `World` as a pure function of events.
- [ADR-019: Epílogo — Typed Adapters](../ADRs/ADR-019-Epilogo-Typed-Adapters.md) —
  the adapter pattern (Protocol + facade + impl)
  used throughout the codebase.
- [ADR-036: Open-Source — Rename to `kntgraph`](../ADRs/ADR-036-Open-Source-KntGraph.md) —
  the rename from `fmh_*` to `kntgraph`.
