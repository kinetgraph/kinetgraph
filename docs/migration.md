<!--
SPDX-FileCopyrightText: 2026 kinetgraph

SPDX-License-Identifier: Apache-2.0
-->

# Migration guide — v0.20 → v0.30

The next release is **v0.30.0**. Everything below is a breaking change
since v0.20.4, with what replaced it. The `CHANGELOG.md` `[Unreleased]`
block is the authoritative record; this page is the map.

## The declarative agent model

| Before | Now |
|---|---|
| `RoleSpec` (persona + allow-list) | `ToolPolicy` — `allowed_tools` and nothing else |
| `AgentDefinition.persona` | `AgentDefinition.policy` |
| `role_event_type`, `match_persona` | gone: `RoleProjection` seeds the declared policy onto in-scope views and reads no event |
| `AgentDefinition.version` | version the state machine and the workflows (`fsm.version`, `sagas[].version`); a definition file carrying a top-level `version` is rejected |
| `AgentDefinition.bundle()`, `AgentBundle` | `runtime()` and `AgentRuntime` |
| `runtime()` / `install()` with no scope | pass `agent_id` or `agent_ids`: an unscoped projection would write one agent's policy onto every agent in the dispatcher |
| `domain_types` that excludes the FSM's component | refused at derivation — `derive_runtime` raises |
| a declared port nothing reacts to | `verify_consumption` fails it; a request port needs a consumer that can refuse |
| — | `verify_fleet(..., external_events=..., strict=...)`, and `knt agent validate --external-event / --strict` |

## Tools

| Before | Now |
|---|---|
| `WorkerManager.register(tool_cls)` | `acl` is a required keyword: `default_acl()` for the framework baseline, a stricter `ToolACL` for tenant-scoped tools, or `None` to opt out — which is what omitting it used to mean |
| `PoolDeprecationWarning` | the warning continues under a private category while the internal pool and the auto-promotion remain deprecated |
| `ToolRegistry`, `ToolInvoker` (removed in v0.18) | `WorkerManager` registers, `ToolRouter` routes; see [`migration_tool_registry.md`](migration_tool_registry.md) |

## HTTP API

| Before | Now |
|---|---|
| `GET /agents/{agent_id}/events/{event_id}/status` | `GET /agents/{agent_id}/events?causation_id=<event_id>` (SSE) — see [`sse_subscribe.md`](sse_subscribe.md) |
| `status_url` in the `202 Accepted` body | gone with the endpoint it pointed at |
| `StatusResponse` | gone with the endpoint |

## The definition-file format

There is no version field and no migration: a file written today keeps
loading. A new key is optional and its default preserves behaviour; no key
is removed, renamed, narrowed or given a new meaning (ADR-097). The
corpus under `tests/agents/definitions/` is what holds that promise.

## Deprecated, not removed

- **`kntgraph.agents.role_systems`** — removed in v0.22.0, a target v0.30.0
  passes. The supported path is the LLM as a `@tool_worker` named in
  `ToolPolicy.allowed_tools` and driven by saga steps. Its removal is a
  separate task; see `ROADMAP.md`.
