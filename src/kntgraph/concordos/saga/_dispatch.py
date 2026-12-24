# SPDX-FileCopyrightText: 2026 kinetgraph
#
# SPDX-License-Identifier: Apache-2.0
"""
concordos.saga._dispatch -- step dispatch + param enrichment.

Extracted from ``_system.py`` to keep that file under the
500-line guideline (ADR-069 §11.12). The dispatch logic
emits the per-step ``tool.<name>.requested`` (or
``saga.<step>.awaiting_approval`` for human steps) and
enriches the tool params from previous-step results and
the agent's ``ContinuityComponent`` (ADR-069 §9.2 item 2).

Two main functions:

  - ``dispatch_step``: emit the per-step dispatch event.
  - ``enrich_params``: fill the params dict from previous
    step results and continuity state.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import TYPE_CHECKING

from kntgraph.core.components.memory import ContinuityComponent
from kntgraph.core.components.role import RoleComponent, has_tool_access

if TYPE_CHECKING:
    from kntgraph.concordos.base import ViewTrigger
    from kntgraph.concordos.saga._config import SagaStepConfig
    from kntgraph.core._typing import JsonValue
    from kntgraph.core.event.event import Event
    from kntgraph.core.world.view import AgentView


__all__ = ["check_gate2_tool_access", "dispatch_step", "enrich_params"]


# Reuse the canonical ``_SagaSystemLike`` Protocol from
# ``_records.py`` (single source of truth).
from ._records import _SagaSystemLike


def check_gate2_tool_access(
    saga: _SagaSystemLike,
    view: AgentView,
    tool_name: str,
    trigger: ViewTrigger,
    *,
    saga_id: JsonValue,
    extra_data: Mapping[str, JsonValue] | None = None,
) -> Event | None:
    """Enforce Gate 2 (ADR-060 §3.0) before a saga emits a tool request.

    Returns a ``tool.<tool_name>.failed`` event with
    ``error="permission_denied"`` when the agent carries a
    ``RoleComponent`` that does not admit ``tool_name``, or ``None``
    when the request is permitted.
    """
    role = view.components.get(RoleComponent)
    if has_tool_access(role, tool_name):
        return None
    from ._records import emit

    payload: dict[str, JsonValue] = {
        "saga_id": saga_id,
        "tool_name": tool_name,
        "error": "permission_denied",
        "source": "saga_gate2",
    }
    if extra_data:
        payload.update(extra_data)
    return emit(
        saga,
        trigger,
        event_type=f"tool.{tool_name}.failed",
        data=payload,
    )


def dispatch_step(
    saga: _SagaSystemLike,
    view: AgentView,
    step_config: SagaStepConfig,
    trigger: ViewTrigger,
    *,
    saga_id: str | None = None,
    step_results: Mapping[str, JsonValue] | None = None,
    initial_params: Mapping[str, JsonValue] | None = None,
) -> Event:
    """
    Emit ``tool.<name>.requested`` for the step in the
    canonical ADR-036 wire shape (``data={"tool": ...,
    "params": ...}``).

    Human steps (``tool_name is None``) are NOT dispatched
    via ``tool.<name>.requested``. Instead they emit
    ``saga.<step_name>.awaiting_approval`` and the saga
    blocks until a corresponding
    ``saga.<step_name>.approved`` /
    ``saga.<step_name>.rejected`` event arrives
    (ADR-069 §9.2 item 3).
    """
    from ._records import emit

    if step_config.tool_name is None:
        return emit(
            saga,
            trigger,
            event_type=(f"saga.{saga._cfg.name}.{step_config.name}.awaiting_approval"),
            data={"step_name": step_config.name},
        )
    resolved_saga_id = _resolve_saga_id(saga_id, trigger)
    denied = check_gate2_tool_access(
        saga,
        view,
        step_config.tool_name,
        trigger,
        saga_id=resolved_saga_id,
    )
    if denied is not None:
        return denied
    params: dict[str, JsonValue] = {
        "saga_id": resolved_saga_id,
    }
    enrich_params(
        saga,
        view,
        step_config,
        trigger,
        params,
        step_results=step_results,
        initial_params=initial_params,
    )
    from kntgraph.tools.system import build_tool_request_event

    return build_tool_request_event(
        agent_id=trigger.agent_id,
        tool_name=step_config.tool_name,
        params=params,
        causation_id=trigger.event_id,
        correlation=trigger.correlation,
    )


def _resolve_saga_id(saga_id: str | None, trigger: ViewTrigger) -> JsonValue:
    """Return the explicit ``saga_id`` when non-empty, falling back to
    ``trigger.data["saga_id"]``."""
    return saga_id or trigger.data.get("saga_id", "")


def enrich_params(
    saga: _SagaSystemLike,
    view: AgentView,
    step_config: SagaStepConfig,
    trigger: ViewTrigger,
    params: dict[str, JsonValue],
    *,
    step_results: Mapping[str, JsonValue] | None = None,
    initial_params: Mapping[str, JsonValue] | None = None,
) -> None:
    """Enrich the tool params from previous step results,
    trigger/start payloads, domain components, and the
    ``ContinuityComponent`` (ADR-069 §9.2 item 2, ADR-072 §3.4.3).

    Resolution order for each field named in ``enrich_from``:
    1. Previous step results (explicit ``step_results`` from
       the saga state, then ``trigger.data["step_results"]``).
    2. Direct fields in ``trigger.data``.
    3. Direct fields in ``initial_params`` (the preserved
       ``saga.<name>.started`` payload).
    4. JSON-serialisable attributes on ``DomainComponent``
       instances carried by ``view`` (via
       ``collect_domain_components``).
    5. The agent's ``ContinuityComponent`` (``last_tools`` /
       ``last_entities`` / ``last_categories``).
    """
    if step_results is not None:
        _enrich_from_step_results(step_config, step_results, params)
    previous = trigger.data.get("step_results")
    if isinstance(previous, Mapping):
        _enrich_from_step_results(step_config, previous, params)
    _enrich_from_mapping(step_config, trigger.data, params)
    if initial_params is not None:
        _enrich_from_mapping(step_config, initial_params, params)
    _enrich_from_domain_components(step_config, view, params)
    continuity = view.get_component(ContinuityComponent)
    if continuity is not None:
        _enrich_from_continuity(step_config, continuity, params)


def _enrich_from_domain_components(
    step_config: SagaStepConfig,
    view: AgentView,
    params: dict[str, JsonValue],
) -> None:
    """Read JSON-serialisable ``enrich_from`` fields from the agent's
    ``DomainComponent`` instances (same source as ``StepContext``)."""
    from .._context import collect_domain_components

    components = collect_domain_components(view)
    for field in step_config.enrich_from:
        if field in params:
            continue
        for comp in components.values():
            val = getattr(comp, field, None)
            if isinstance(val, (str, int, float, bool, list, dict)):
                params.setdefault(field, val)
                break


def _enrich_from_step_results(
    step_config: SagaStepConfig,
    previous: Mapping[str, JsonValue],
    params: dict[str, JsonValue],
) -> None:
    """Read ``enrich_from`` fields from a ``step_results`` mapping."""
    for field in step_config.enrich_from:
        for prev_result in previous.values():
            if isinstance(prev_result, Mapping) and field in prev_result:
                params.setdefault(field, prev_result[field])


def _enrich_from_mapping(
    step_config: SagaStepConfig,
    source: Mapping[str, JsonValue],
    params: dict[str, JsonValue],
) -> None:
    """Read ``enrich_from`` fields directly from a flat event payload."""
    for field in step_config.enrich_from:
        if field in source:
            params.setdefault(field, source[field])


def _enrich_from_continuity(
    step_config: SagaStepConfig,
    continuity: ContinuityComponent,
    params: dict[str, JsonValue],
) -> None:
    """Read ``enrich_from`` fields from the
    ``ContinuityComponent`` (last_tools / last_entities /
    last_categories) when they did not come from a previous
    step result.
    """
    for field in step_config.enrich_from:
        if field in params:
            continue
        if field in continuity.last_tools:
            params[field] = continuity.last_tools[field]
        elif field in continuity.last_entities:
            params[field] = continuity.last_entities[field]
        elif field in continuity.last_categories:
            params[field] = continuity.last_categories[field]
