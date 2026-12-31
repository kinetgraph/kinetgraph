# SPDX-FileCopyrightText: 2026 kinetgraph
#
# SPDX-License-Identifier: Apache-2.0

"""
concordos.saga._timeout_system -- saga-level timeout (ADR-069 §4.6).

``SagaTimeoutSystem`` runs on every dispatcher tick, detects
sagas that have exceeded ``saga_timeout_ms``, and emits
``saga.<name>.timed_out``. The emitted event's ``event_id``
is deterministic (via ``generate_deterministic_event_id``)
so a tick that re-derives the same timeout produces the same
event and is deduped by the EventLog's idempotency check.
"""

from __future__ import annotations

from collections.abc import Mapping
from datetime import datetime, timedelta
from typing import TYPE_CHECKING

from kntgraph.core.cadence import derive_interval_s
from kntgraph.core.clock import injectable_clock
from kntgraph.core.event.correlation import correlation_middleware
from kntgraph.core.event.id_helpers import generate_deterministic_event_id

from ._components import SagaProgressComponent
from ._config import SagaConfig

if TYPE_CHECKING:
    from kntgraph.core._typing import JsonValue
    from kntgraph.core.clock import Clock
    from kntgraph.core.event.event import Event
    from kntgraph.core.world.view import AgentView
    from kntgraph.core.world.world import World

__all__ = ["SagaTimeoutSystem"]


def _seconds_until_next_saga_deadline(
    configs: Mapping[str, SagaConfig],
    now: datetime,
    world: World,
    agent_id: str,
) -> float | None:
    """Seconds until ``agent_id``'s next saga deadline, or ``None``.

    ``None`` means this system enforces no deadline for the agent, so the
    dispatcher can keep it out of the sweep.
    """
    view = world.get_agent(agent_id)
    if view is None:
        return None
    saga = view.get_component(SagaProgressComponent)
    if saga is None or saga.direction != "forward":
        return None
    config = configs.get(saga.saga_name)
    if config is None:
        return None
    return (_next_saga_deadline(config, saga, now) - now).total_seconds()


def _next_saga_deadline(
    config: SagaConfig,
    saga: SagaProgressComponent,
    now: datetime,
) -> datetime:
    """The earliest deadline ``config`` imposes on ``saga``.

    The saga-level timeout plus every human step whose approval is still
    awaited.
    """
    deadlines = [saga.started_at + timedelta(milliseconds=config.saga_timeout_ms)]
    for step_cfg in config.steps:
        awaiting_at = saga.awaiting_approval_at.get(step_cfg.name)
        if awaiting_at is not None and step_cfg.approval_timeout_ms is not None:
            deadlines.append(
                awaiting_at + timedelta(milliseconds=step_cfg.approval_timeout_ms)
            )
    return min(deadlines)


class SagaTimeoutSystem:
    """
    C-02: WorkflowSaga — WorldSystem for saga-level timeout.

    Runs on every dispatcher tick. Detects sagas that have
    exceeded ``saga_timeout_ms`` and emits
    ``saga.<name>.timed_out``.

    **Determinism.** The emitted event's ``event_id`` is
    computed by ``generate_deterministic_event_id`` from
    ``(causation_id="root", agent_id, event_type, data)``. The
    data envelope includes the saga's ``started_at`` ISO
    string — so a tick that re-derives the same timeout
    produces the same ``event_id`` and is deduped by the
    EventLog's idempotency check.

    Individual step timeouts are handled by ADR-045 (Tool Call
    TTL) and do not need to be checked here.
    """

    __slots__ = ("_configs", "_now")

    def __init__(
        self,
        configs: Mapping[str, SagaConfig],
        *,
        now: Clock | None = None,
    ) -> None:
        self._configs = configs
        self._now = injectable_clock(now)

    @property
    def interval_s(self) -> float:
        """How often the dispatcher has to invoke this system (ADR-096 §2.4).

        Derived from the smallest deadline the system enforces -- the
        saga-level timeout and every human step's approval timeout -- so
        the cadence follows the declared times instead of a constant.
        """
        deadlines_s: list[float] = []
        for config in self._configs.values():
            deadlines_s.append(config.saga_timeout_ms / 1000)
            deadlines_s.extend(
                step.approval_timeout_ms / 1000
                for step in config.steps
                if step.approval_timeout_ms is not None
            )
        return derive_interval_s(deadlines_s)

    def seconds_until_next_deadline(self, world: World, agent_id: str) -> float | None:
        """Seconds until this agent's next saga deadline (ADR-096 §5).

        ``None`` when the agent has no forward saga this system enforces a
        deadline for -- the dispatcher then keeps the agent out of the
        sweep instead of loading its World to find out.
        """
        return _seconds_until_next_saga_deadline(
            self._configs, self._now(), world, agent_id
        )

    def __call__(self, world: World) -> list[Event]:
        now = self._now()
        out: list[Event] = []
        for _agent_id, view in world.query_agents(SagaProgressComponent):
            saga = view.get_component(SagaProgressComponent)
            if saga is None or saga.direction != "forward":
                continue
            config = self._configs.get(saga.saga_name)
            if config is None:
                continue
            # Saga-level deadline.
            elapsed_ms = (now - saga.started_at).total_seconds() * 1000
            if elapsed_ms > config.saga_timeout_ms:
                out.append(self._saga_timeout_event(view, saga, config, elapsed_ms))
                continue
            # Per-step approval timeout for human steps (ADR-069
            # §9.2 item 3). A human step that stays
            # ``awaiting_approval`` past its ``approval_timeout_ms``
            # emits ``saga.<name>.<step>.approval_timed_out``.
            out.extend(self._approval_timeout_events(view, saga, config, now))
        return out

    def _saga_timeout_event(
        self,
        view: AgentView,
        saga: SagaProgressComponent,
        config: SagaConfig,
        elapsed_ms: float,
    ) -> Event:
        """Build the saga-level ``saga.<name>.timed_out`` event."""
        data: dict[str, JsonValue] = {
            "saga_id": saga.saga_id,
            "elapsed_ms": elapsed_ms,
            "stuck_at_step": saga.current_step,
            "timeout_ms": config.saga_timeout_ms,
        }
        event_type = f"saga.{saga.saga_name}.timed_out"
        eid = generate_deterministic_event_id(
            causation_id="root",
            event_type=event_type,
            data=data,
            agent_id=view.agent_id,
        )
        correlation = correlation_middleware.current()
        from kntgraph.core.event.event import Event

        return Event.create(
            event_id=eid,
            agent_id=view.agent_id,
            event_type=event_type,
            event_class="domain",
            data=data,
            correlation=correlation,
        )

    def _approval_timeout_events(
        self,
        view: AgentView,
        saga: SagaProgressComponent,
        config: SagaConfig,
        now: datetime,
    ) -> list[Event]:
        """Build the per-step approval-timeout events for human
        steps that exceeded their ``approval_timeout_ms``."""
        out: list[Event] = []
        for step_cfg in config.steps:
            if step_cfg.tool_name is not None:
                continue
            if step_cfg.approval_timeout_ms is None:
                continue
            awaiting_at = saga.awaiting_approval_at.get(step_cfg.name)
            if awaiting_at is None:
                continue
            step_elapsed_ms = (now - awaiting_at).total_seconds() * 1000
            if step_elapsed_ms <= step_cfg.approval_timeout_ms:
                continue
            data: dict[str, JsonValue] = {
                "saga_id": saga.saga_id,
                "step_name": step_cfg.name,
                "elapsed_ms": step_elapsed_ms,
                "timeout_ms": step_cfg.approval_timeout_ms,
            }
            event_type = f"saga.{saga.saga_name}.{step_cfg.name}.approval_timed_out"
            eid = generate_deterministic_event_id(
                causation_id="root",
                event_type=event_type,
                data=data,
                agent_id=view.agent_id,
            )
            correlation = correlation_middleware.current()
            from kntgraph.core.event.event import Event

            out.append(
                Event.create(
                    event_id=eid,
                    agent_id=view.agent_id,
                    event_type=event_type,
                    event_class="domain",
                    data=data,
                    correlation=correlation,
                )
            )
        return out
