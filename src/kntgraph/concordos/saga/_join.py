# SPDX-FileCopyrightText: 2026 kinetgraph
# SPDX-License-Identifier: Apache-2.0
"""concordos.saga._join -- the step ↔ completion join (ADR-034).

A step's tool request carries the step's own name, so two steps that
share a tool cannot read each other's completion: a forward dispatch
names its step under ``step_name``, a compensation under
``compensating_step``. Both paths resolve the completion through the
one helper here.

A slot whose requests carry no step param -- a view assembled by hand,
or an event written before the param existed -- falls back to the first
request for the tool.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from kntgraph.core.world.components import ToolCallCompletion
    from kntgraph.core.world.view import AgentView

__all__ = ["completion_for_step"]


def completion_for_step(
    view: AgentView,
    *,
    tool_name: str,
    step_param: str,
    step_name: str,
) -> ToolCallCompletion | None:
    """The completion of the request that belongs to ``step_name``.

    Args:
        view: The agent's view; ``tool_requests`` and ``tool_completions``
            are read from it.
        tool_name: The tool the step requested.
        step_param: The params key that names the owning step
            (``step_name`` forward, ``compensating_step`` on rollback).
        step_name: The step whose completion is wanted.

    Returns:
        The step's own completion, or ``None`` when its request is not
        in the slot, when that request has no completion yet, or when
        the slot names another step for the same tool.
    """
    requests = [r for r in view.tool_requests.values() if r.tool_name == tool_name]
    if not requests:
        return None
    named = [r for r in requests if step_param in r.params]
    if not named:
        return view.tool_completions.get(requests[0].request_event_id)
    for request in named:
        if request.params[step_param] == step_name:
            return view.tool_completions.get(request.request_event_id)
    return None
