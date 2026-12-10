# SPDX-FileCopyrightText: 2026 kinetgraph
#
# SPDX-License-Identifier: Apache-2.0

"""
Helper for building WorldSystems that request tool executions via the Worker Pattern.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import cast
from uuid import UUID

from kntgraph.core._typing import JsonValue
from kntgraph.core.event import CorrelationContext, Event
from kntgraph.core.event.id_helpers import generate_deterministic_event_id
from kntgraph.core.world.components import ToolCallCompletion, ToolCallRequest
from kntgraph.core.world.view import AgentView


class ToolAwareSystem:
    """
    Mixin/Helper for Systems that need to interact with external tools.
    Provides methods to check tool call state in an AgentView and emit
    ``tool.<name>.requested`` events (the canonical ADR-036 form;
    see ``request_tool``).

    **Gate 2 (ADR-060 §3.0).** A system that emits a tool event
    (``tool.<name>.requested``, or a synthetic
    ``tool.<name>.completed`` / ``tool.<name>.failed``) MUST consult
    the agent's ``RoleComponent`` and call ``has_tool_access`` before
    emitting. When the view carries a ``RoleComponent`` and the tool
    is not in ``allowed_tools``, the emission is blocked (the role
    systems emit ``intent.validation_failed``; the SolutionLookup
    emits ``tool.<name>.failed`` with ``error="permission_denied"``).
    This is the canonical point of validation; every tool-emitting
    system applies it.
    """

    def request_tool(
        self,
        agent_id: str,
        tool_name: str,
        params: Mapping[str, JsonValue],
        causation_id: str | None = None,
        correlation: CorrelationContext | None = None,
        producer_principal_id: str | None = None,
        *,
        idempotency_key: str | None = None,
    ) -> Event:
        """
        Builds a ``tool.<name>.requested`` event (the canonical
        ADR-036 form; the older bare ``tool.requested`` form is
        accepted by the projection for back-compat only). The
        system should return this event in its output list.

        ``correlation`` is required (ADR-037). The
        caller (the system itself) MUST pass a
        ``CorrelationContext`` that propagates the
        flow. Typically, the system holds the
        ``CorrelationContext`` from its entry event
        (e.g. via ``correlation_middleware.continue_from(entry)``)
        and re-uses it for every downstream event.
        For the rare case where the system cannot
        determine the correlation, pass
        ``CorrelationContext.new(correlation_id=uuid4())``
        to start a fresh flow.

        ``producer_principal_id`` (ADR-066 §4.1) is the
        identity of the inbound ``Principal`` that triggered
        the request. A system that reacts to an inbound
        event SHOULD propagate the triggering event's
        ``producer_principal_id`` (via ``view.last_event_principal_id``)
        so the WorkerManager's gate-1 ACL check sees the
        original caller. ``None`` when the request is not
        attributable to a principal (e.g. a system-initiated
        call).

        ``idempotency_key`` (opt-in, default ``None``)
        salts the ``event_id`` hash so retries of the
        same logical request collapse to one event at
        the EventLog (the ``WorkerManager`` stamps
        ``causation_id = idempotency_key`` on the
        ``.failed`` event, so the reactive re-emit can
        pass ``str(failed_event.causation_id)``).
        """
        if correlation is None:
            raise TypeError(
                "ToolAwareSystem.request_tool requires "
                "'correlation' (ADR-037). Pass a "
                "CorrelationContext (e.g. via "
                "correlation_middleware.continue_from(parent) "
                "or CorrelationContext.new(...))."
            )
        return build_tool_request_event(
            agent_id=agent_id,
            tool_name=tool_name,
            params=params,
            correlation=correlation,
            causation_id=causation_id,
            producer_principal_id=producer_principal_id,
            idempotency_key=idempotency_key,
        )

    def get_request(
        self, view: AgentView, request_event_id: str
    ) -> ToolCallRequest | None:
        """
        Finds a ToolCallRequest by its ID in the agent's view.
        """
        return view.tool_requests.get(request_event_id)

    def get_completion(
        self, view: AgentView, request_event_id: str
    ) -> ToolCallCompletion | None:
        """
        Finds a ToolCallCompletion by the request's ID.
        """
        return view.tool_completions.get(request_event_id)

    def has_requested(self, view: AgentView, request_event_id: str) -> bool:
        """
        Check if a specific tool request exists.
        """
        return self.get_request(view, request_event_id) is not None

    def is_pending(self, view: AgentView, request_event_id: str) -> bool:
        """
        Check if a tool request has been made but not yet completed.
        """
        has_req = self.has_requested(view, request_event_id)
        has_comp = self.get_completion(view, request_event_id) is not None
        return has_req and not has_comp


def build_tool_request_event(
    *,
    agent_id: str,
    tool_name: str,
    params: Mapping[str, JsonValue],
    correlation: CorrelationContext | None,
    causation_id: UUID | str | None = None,
    producer_principal_id: str | None = None,
    idempotency_key: str | None = None,
) -> Event:
    """Build a canonical ADR-036 ``tool.<name>.requested`` event
    (``data={"tool": tool_name, "params": dict(params)}``).

    Single producer path shared by ``ToolAwareSystem.request_tool``,
    ``SagaSystem`` (forward and compensation), and ``FSMSystem``.
    """
    payload: dict[str, JsonValue] = {
        "tool": tool_name,
        "params": dict(params),
    }
    eid = _stable_event_id_for_tool_request(
        idempotency_key=idempotency_key,
        causation_id=str(causation_id) if causation_id is not None else None,
        agent_id=agent_id,
        tool_name=tool_name,
        payload=payload,
    )
    return Event.create(
        event_id=eid,
        event_type=f"tool.{tool_name}.requested",
        agent_id=agent_id,
        event_class="domain",
        data=payload,
        causation_id=cast("UUID | None", causation_id),
        correlation=correlation,
        producer_principal_id=producer_principal_id,
    )


def _stable_event_id_for_tool_request(
    *,
    idempotency_key: str | None,
    causation_id: str | None,
    agent_id: str,
    tool_name: str,
    payload: Mapping[str, JsonValue],
) -> UUID | None:
    """Return the explicit ``event_id`` when the caller
    opted in via ``idempotency_key``; ``None`` otherwise
    (the framework's default derivation applies).
    Module-level function so ``request_tool`` stays CC ≤ 2.
    """
    if idempotency_key is None:
        return None
    return generate_deterministic_event_id(
        causation_id=causation_id or "root",
        agent_id=agent_id,
        event_type=f"tool.{tool_name}.requested",
        data=payload,
        idempotency_key=idempotency_key,
    )
