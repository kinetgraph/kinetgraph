# SPDX-FileCopyrightText: 2026 kinetgraph
#
# SPDX-License-Identifier: Apache-2.0
"""
concordos.saga._compensation -- compensation flow.

Extracted from ``_system.py`` to keep that file under the
500-line guideline (ADR-069 §11.12). The compensation
logic is self-contained: it emits the
``saga.<name>.compensating`` marker, walks the
``compensate_stack`` in LIFO order, and routes a failed
compensation to the DLQ.

Two entry points:

  - ``begin_compensation`` (called from ``_handle_failure``
    and ``_on_saga_timeout``): emits the compensating
    ``tool.<compensate_tool>.requested`` events.
  - ``is_compensation_failure``: predicate that detects
    when a tool-completion trigger is itself a failed
    compensation (the saga is mid-compensation and the
    compensation tool failed).
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import TYPE_CHECKING

from .._context import build_step_context
from .._gate2 import emit_tool_or_gate2_denied
from ..base import ViewTrigger

if TYPE_CHECKING:
    from kntgraph.concordos.saga._components import SagaProgressComponent
    from kntgraph.core._typing import JsonValue
    from kntgraph.core.event.event import Event
    from kntgraph.core.world.view import AgentView
    from kntgraph.core.world.world import World


__all__ = [
    "begin_compensation",
    "compensated_step",
    "is_compensation_failure",
    "step_result_payload",
]


# Reuse the canonical ``_SagaSystemLike`` Protocol from
# ``_records.py`` (single source of truth). The duplicate
# Protocols that previously lived here and in ``_dispatch.py``
# were inconsistent with the canonical one -- pyright could
# not verify that ``SagaSystem`` matched both shapes.
from ._records import _SagaSystemLike


def begin_compensation(
    saga: _SagaSystemLike,
    world: World,
    view: AgentView,
    progress: SagaProgressComponent,
    trigger: ViewTrigger,
    reason: str,
) -> list[Event]:
    """
    Emit compensation events in LIFO order.

    For each step on the compensate_stack (the steps that
    already produced an external effect and need to be
    rolled back), we check the step's ``compensate_when``
    Specification. A step whose compensation would be a
    no-op (e.g. a timed-out NF-e emission that never
    landed) is skipped -- see ADR-069 §4.8 example.

    Each dispatched compensation tool emits two events
    (ADR-069 §11.10 / §11.18.2): the durable
    ``compensation_started`` marker the fold projection reads
    to rebuild the stack after a crash, and the tool request.

    The ``compensated`` event is emitted by the saga system on
    the matching ``tool.<compensate_tool>.completed``. A
    compensation tool that itself fails routes the agent to
    the DLQ on the next tick (ADR-069 §4.5.1).
    """
    from ._records import emit

    out: list[Event] = [
        emit(
            saga,
            trigger,
            event_type=f"saga.{saga._cfg.name}.compensating",
            data={"reason": reason, "saga_id": progress.saga_id},
        )
    ]
    ctx = build_step_context(
        view, world, saga._now(), progress.step_results, progress.step_states
    )
    # ``compensate_stack`` on ``progress`` is the value AFTER
    # the ``saga.compensating`` event has been folded by the
    # projection -- but we are about to emit that very event,
    # so the projection has not run yet. Fall back to a LIFO
    # derivation from ``step_states`` (the projection folds
    # ``step_completed``/``step_failed`` events, so
    # ``progress.step_states`` is already up to date):
    # reverse the config and include every step that BOTH
    # carries a ``compensate_tool`` AND is in a terminal
    # state (``completed`` or ``failed``). Explicit
    # ``compensate_stack`` values from earlier ticks (or from
    # test fixtures that bypass the projection) are honoured
    # when non-empty; the fallback covers the E2E path where
    # the projection has not yet rebuilt the stack.
    if progress.compensate_stack:
        stack_to_compensate: list[str] = list(progress.compensate_stack)
    else:
        stack_to_compensate = [
            s.name
            for s in reversed(saga._cfg.steps)
            if s.compensate_tool is not None
            and progress.step_states.get(s.name) in ("completed", "failed")
        ]
    for step_name in reversed(stack_to_compensate):
        step_cfg = saga._step_map.get(step_name)
        if step_cfg is None or step_cfg.compensate_tool is None:
            continue
        if (
            step_cfg.compensate_when is not None
            and not step_cfg.compensate_when.is_satisfied_by(ctx)
        ):
            continue
        # Granular per-step "compensation_started" marker
        # (ADR-069 §11.18.2). The fold projection reads this
        # from the EventLog to reconstruct ``compensate_stack``
        # after a process crash.
        out.append(
            emit(
                saga,
                trigger,
                event_type=(f"saga.{saga._cfg.name}.{step_name}.compensation_started"),
                data={
                    "saga_id": progress.saga_id,
                    "step_name": step_name,
                },
            )
        )
        out.append(
            emit_tool_or_gate2_denied(
                view,
                step_cfg.compensate_tool,
                {
                    "saga_id": progress.saga_id,
                    "compensating_step": step_name,
                    **step_result_payload(progress, step_name),
                },
                trigger,
                source="saga_gate2",
            )
        )
    return out


def is_compensation_failure(
    saga: _SagaSystemLike,
    trigger: ViewTrigger,
    progress: SagaProgressComponent,
) -> bool:
    """True when the trigger is a ``tool.<name>.failed`` or
    ``tool.<name>.timed_out`` event for a compensation tool of a step
    on the compensate_stack (i.e. a compensation attempt that itself
    failed; ADR-045 treats a timeout as a failure)."""
    if not trigger.event_type.endswith((".failed", ".timed_out")):
        return False
    for step_name in progress.compensate_stack:
        step_cfg = saga._step_map.get(step_name)
        if step_cfg is None or step_cfg.compensate_tool is None:
            continue
        if trigger.event_type in (
            f"tool.{step_cfg.compensate_tool}.failed",
            f"tool.{step_cfg.compensate_tool}.timed_out",
        ):
            return True
    return False


def compensated_step(
    saga: _SagaSystemLike,
    view: AgentView,
    progress: SagaProgressComponent,
    trigger: ViewTrigger,
) -> str | None:
    """The step whose compensation tool ``trigger`` reports as completed.

    The join prefers the request's ``compensating_step`` param, so two
    steps sharing a compensation tool cannot be confused; a view whose
    ``tool_requests`` slot carries no request for the tool falls back
    to the tool name alone. ``None`` when no pending compensation
    matches.
    """
    for step_name in reversed(progress.compensate_stack):
        step_cfg = saga._step_map.get(step_name)
        if step_cfg is None or step_cfg.compensate_tool is None:
            continue
        if trigger.event_type != f"tool.{step_cfg.compensate_tool}.completed":
            continue
        if _request_targets_step(view, step_cfg.compensate_tool, step_name):
            return step_name
    return None


def _request_targets_step(view: AgentView, tool_name: str, step_name: str) -> bool:
    """True when a request for ``tool_name`` names ``step_name`` as the
    step it compensates. An empty slot falls back to the tool name."""
    requests = [r for r in view.tool_requests.values() if r.tool_name == tool_name]
    if not requests:
        return True
    return any(r.params.get("compensating_step") == step_name for r in requests)


def step_result_payload(
    progress: SagaProgressComponent,
    step_name: str,
) -> dict[str, JsonValue]:
    """Return the step's result payload (a ``dict[str,
    JsonValue]``) for enrichment, or an empty dict when
    the result is not a mapping.
    """
    result = progress.step_results.get(step_name)
    if isinstance(result, Mapping):
        return dict(result)
    return {}
