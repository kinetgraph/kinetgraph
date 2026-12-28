# SPDX-FileCopyrightText: 2026 kinetgraph
#
# SPDX-License-Identifier: Apache-2.0
"""
Contract & end-to-end tests for SagaSystem tool parameter delivery.

Verifies that:
1. ``SagaSystem`` emits ``tool.<name>.requested`` events in the
   canonical ADR-036 wire shape (``data={"tool": ..., "params": ...}``)
   so ``WorkerManager`` / ``coerce_tool_params`` delivers every
   parameter to the tool's ``invoke(**kwargs)``.
2. Multi-step ``enrich_from`` resolves fields from previous
   ``step_results``, the triggering event, the initial
   ``saga.<name>.started`` payload, and ``ContinuityComponent``,
   while preserving ``saga_id`` across steps.
3. Compensation steps also emit canonical ``data["params"]`` so
   compensation tools receive ``saga_id``, ``compensating_step``,
   and the compensated step's result payload.
"""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime
from typing import Any
from uuid import uuid4

import pytest
from fakeredis.aioredis import FakeRedis

from kntgraph.concordos import ConcordoCatalog
from kntgraph.concordos.saga import (
    SagaConfig,
    SagaProgressComponent,
    SagaStepConfig,
    SagaSystem,
    WorkflowSagaConcordo,
)
from kntgraph.core.event import CorrelationContext, Event, correlation_middleware
from kntgraph.core.result import Err, Ok, Result, ToolError
from kntgraph.core.world.components import ToolCallCompletion, ToolCallRequest
from kntgraph.infra.redis._event_log import RedisEventLogAdapter
from kntgraph.runner.reactive import ReactiveDispatcher
from kntgraph.stream.event_log import EventLog
from kntgraph.testing import AgentViewBuilder, WorldBuilder, run_system
from kntgraph.tools import ToolRouter, WorkerManager, tool_worker
from kntgraph.tools._message_handlers import coerce_tool_params

FIXED_NOW = datetime(2026, 7, 1, 12, 0, 0, tzinfo=UTC)


def _flow() -> CorrelationContext:
    return CorrelationContext.new(correlation_id=uuid4())


def _progress(
    *,
    saga_id: str = "saga-001",
    saga_name: str = "order_flow",
    current_step: str = "",
    direction: str = "forward",
    step_states: dict[str, str] | None = None,
    step_results: dict[str, Any] | None = None,
    compensate_stack: tuple[str, ...] = (),
    initial_params: dict[str, Any] | None = None,
) -> SagaProgressComponent:
    return SagaProgressComponent(
        saga_id=saga_id,
        saga_name=saga_name,
        current_step=current_step,
        direction=direction,
        step_order=("reserve", "charge"),
        step_states=step_states or {},
        step_results=step_results or {},
        compensate_stack=compensate_stack,
        started_at=FIXED_NOW,
        initial_params=initial_params or {},
    )


def _two_step_config() -> SagaConfig:
    return SagaConfig(
        name="order_flow",
        steps=(
            SagaStepConfig(
                name="reserve",
                tool_name="param_reserver",
                compensate_tool="param_releaser",
                enrich_from=("order_id", "amount"),
            ),
            SagaStepConfig(
                name="charge",
                tool_name="param_charger",
                enrich_from=("reservation_id", "order_id", "missing_field"),
            ),
        ),
    )


def _request(event_id: str, tool_name: str) -> ToolCallRequest:
    return ToolCallRequest(
        request_event_id=event_id,
        tool_name=tool_name,
        agent_id="agent-1",
        params={},
        requested_at=FIXED_NOW,
        correlation_id=uuid4(),
        expires_at=FIXED_NOW,
    )


def test_step1_dispatch_uses_canonical_params_envelope() -> None:
    """Step 1 emitted by SagaSystem must be readable by coerce_tool_params
    and carry both saga_id and enrich_from fields from saga.*.started."""
    ctx = _flow()
    view = (
        AgentViewBuilder("agent-1")
        .with_component(_progress())
        .with_trigger(
            "saga.order_flow.started",
            data={"saga_id": "saga-001", "order_id": "ord-42", "amount": 150},
        )
        .build()
    )
    world = WorldBuilder().with_agent(view).build()

    out = run_system(
        SagaSystem(_two_step_config(), now=lambda: FIXED_NOW),
        world,
        correlation=ctx,
    )
    requested = next(e for e in out if e.event_type == "tool.param_reserver.requested")

    assert requested.data["tool"] == "param_reserver"
    params = coerce_tool_params(requested)
    assert params == {
        "saga_id": "saga-001",
        "step_name": "reserve",
        "order_id": "ord-42",
        "amount": 150,
    }


def test_step2_advance_enriches_from_step_results_and_started_payload() -> None:
    """Advancing to step 2 preserves progress.saga_id and enriches params
    from step 1's completion result AND the initial started payload, while
    omitting absent enrich_from fields."""
    ctx = _flow()
    req_eid = str(uuid4())
    view = (
        AgentViewBuilder("agent-1")
        .with_component(
            _progress(
                saga_id="saga-001",
                current_step="reserve",
                step_states={"reserve": "in_flight"},
                initial_params={
                    "saga_id": "saga-001",
                    "order_id": "ord-42",
                    "amount": 150,
                },
            )
        )
        .with_tool_request(_request(req_eid, "param_reserver"))
        .with_tool_completion(
            req_eid,
            ToolCallCompletion(
                request_event_id=req_eid,
                status="completed",
                result={"reservation_id": "res-777"},
            ),
        )
        .with_trigger("tool.param_reserver.completed", data={"status": "ok"})
        .build()
    )
    world = WorldBuilder().with_agent(view).build()

    out = run_system(
        SagaSystem(_two_step_config(), now=lambda: FIXED_NOW),
        world,
        correlation=ctx,
    )
    requested = next(e for e in out if e.event_type == "tool.param_charger.requested")

    assert requested.data["tool"] == "param_charger"
    params = coerce_tool_params(requested)
    assert params == {
        "saga_id": "saga-001",
        "step_name": "charge",
        "reservation_id": "res-777",
        "order_id": "ord-42",
    }
    assert "missing_field" not in params


def test_compensation_dispatch_uses_canonical_params_envelope() -> None:
    """Compensation tool requests must nest params under data['params'] so
    WorkerManager delivers saga_id, compensating_step, and step results."""
    ctx = _flow()
    req_eid = str(uuid4())
    view = (
        AgentViewBuilder("agent-1")
        .with_component(
            _progress(
                saga_id="saga-001",
                current_step="charge",
                step_states={"reserve": "completed", "charge": "in_flight"},
                step_results={"reserve": {"reservation_id": "res-777"}},
            )
        )
        .with_tool_request(_request(req_eid, "param_charger"))
        .with_tool_completion(
            req_eid,
            ToolCallCompletion(
                request_event_id=req_eid,
                status="failed",
                error="card_declined",
            ),
        )
        .with_trigger("tool.param_charger.failed", data={"error": "card_declined"})
        .build()
    )
    world = WorldBuilder().with_agent(view).build()

    out = run_system(
        SagaSystem(_two_step_config(), now=lambda: FIXED_NOW),
        world,
        correlation=ctx,
    )
    comp_event = next(e for e in out if e.event_type == "tool.param_releaser.requested")

    assert comp_event.data["tool"] == "param_releaser"
    params = coerce_tool_params(comp_event)
    assert params == {
        "saga_id": "saga-001",
        "compensating_step": "reserve",
        "reservation_id": "res-777",
    }


# ---------------------------------------------------------------------------
# End-to-end test: real ReactiveDispatcher + ToolRouter + WorkerManager
# ---------------------------------------------------------------------------

_CAPTURED_CALLS: dict[str, dict[str, Any]] = {}


@tool_worker(name="param_reserver", max_concurrency=10, retries=0)
class _ParamReserverTool:
    async def invoke(
        self,
        *,
        idempotency_key: str,
        **kwargs: Any,
    ) -> Result[dict, ToolError]:
        _CAPTURED_CALLS["reserve"] = dict(kwargs)
        return Ok({"reservation_id": "res-e2e-99"})


@tool_worker(name="param_charger", max_concurrency=10, retries=0)
class _ParamChargerTool:
    async def invoke(
        self,
        *,
        idempotency_key: str,
        **kwargs: Any,
    ) -> Result[dict, ToolError]:
        _CAPTURED_CALLS["charge"] = dict(kwargs)
        return Err(ToolError("card_declined"))


@tool_worker(name="param_releaser", max_concurrency=10, retries=0)
class _ParamReleaserTool:
    async def invoke(
        self,
        *,
        idempotency_key: str,
        **kwargs: Any,
    ) -> Result[dict, ToolError]:
        _CAPTURED_CALLS["release"] = dict(kwargs)
        return Ok({"released": True})


@pytest.mark.asyncio
async def test_e2e_saga_delivers_params_to_forward_and_compensation_tools() -> None:
    """Real WorkerManager invokes each tool with the exact parameters
    dispatched by SagaSystem across step 1, step 2, and compensation."""
    _CAPTURED_CALLS.clear()
    redis = FakeRedis(decode_responses=False)
    event_log = EventLog(RedisEventLogAdapter(client=redis))
    tool_router = ToolRouter(redis)

    concordo = WorkflowSagaConcordo(_two_step_config())
    dispatcher = ReactiveDispatcher(
        log=event_log,
        systems=[],
        projections=[],
        redis=redis,
        tool_router=tool_router,
        poll_interval=0.01,
        rediscovery_interval_seconds=0.1,
        heartbeat_interval_seconds=0.0,
    )
    ConcordoCatalog(concordo).install_all(dispatcher)

    worker_manager = WorkerManager(
        redis=redis,
        event_log=event_log,
        reaper_interval=5.0,
        reaper_idle_time=15.0,
    )
    from kntgraph.tools.executors import AsyncInProcFactory

    worker_manager.register(
        _ParamReserverTool, acl=None, executor_factory=AsyncInProcFactory()
    )
    worker_manager.register(
        _ParamChargerTool, acl=None, executor_factory=AsyncInProcFactory()
    )
    worker_manager.register(
        _ParamReleaserTool, acl=None, executor_factory=AsyncInProcFactory()
    )

    agent_id = "agent-saga-params-e2e"
    correlation_middleware.start(metadata={"test": "saga_tool_params"})
    corr = correlation_middleware.current()
    principal = "tenant-a.agent-1"

    await event_log.append(
        Event.create(
            event_type="agent.spawned",
            agent_id=agent_id,
            event_class="lifecycle",
            correlation=corr,
            data={"role": "saga_agent"},
            producer_principal_id=principal,
        )
    )
    await event_log.append(
        Event.create(
            event_type="saga.order_flow.started",
            agent_id=agent_id,
            event_class="domain",
            correlation=corr,
            data={"saga_id": "saga-e2e-1", "order_id": "ord-99", "amount": 250},
            producer_principal_id=principal,
        )
    )

    dispatcher.track_agent(agent_id)
    correlation_middleware.clear()

    await dispatcher.start()
    await worker_manager.start()

    try:
        for _ in range(120):
            if "release" in _CAPTURED_CALLS:
                break
            await asyncio.sleep(0.05)
    finally:
        await dispatcher.stop()
        await worker_manager.stop()

    assert _CAPTURED_CALLS.get("reserve") == {
        "saga_id": "saga-e2e-1",
        "step_name": "reserve",
        "order_id": "ord-99",
        "amount": 250,
    }
    assert _CAPTURED_CALLS.get("charge") == {
        "saga_id": "saga-e2e-1",
        "step_name": "charge",
        "reservation_id": "res-e2e-99",
        "order_id": "ord-99",
    }
    assert _CAPTURED_CALLS.get("release") == {
        "saga_id": "saga-e2e-1",
        "compensating_step": "reserve",
        "reservation_id": "res-e2e-99",
    }


def test_fsm_on_entry_tool_request_uses_canonical_params_envelope() -> None:
    """FSMSystem._entry_event must nest state under data['params'] when
    on_entry targets a tool.<name>.requested event, while keeping flat
    data={'state': ...} for regular domain events."""
    from dataclasses import dataclass

    from kntgraph.concordos.fsm import FSMConfig, FSMSystem, FSMTransition
    from kntgraph.core.world.component import DomainComponent

    @dataclass(frozen=True, slots=True)
    class _OrderState(DomainComponent):
        status: str

    cfg = FSMConfig(
        component_type=_OrderState,
        state_field="status",
        transitions={
            "draft": {"order.submit": FSMTransition(to="payment_pending")},
            "payment_pending": {"payment.ok": FSMTransition(to="notified")},
        },
        on_entry={
            "payment_pending": "tool.payment_processor.requested",
            "notified": "order.notified",
        },
        terminal=frozenset({"notified"}),
    )
    ctx = _flow()
    view_tool = (
        AgentViewBuilder("agent-fsm-1")
        .with_component(_OrderState(status="draft"))
        .with_trigger("order.submit")
        .build()
    )
    out_tool = run_system(
        FSMSystem(cfg, now=lambda: FIXED_NOW),
        WorldBuilder().with_agent(view_tool).build(),
        correlation=ctx,
    )
    req = next(
        e for e in out_tool if e.event_type == "tool.payment_processor.requested"
    )
    assert req.data["tool"] == "payment_processor"
    assert coerce_tool_params(req) == {"state": "payment_pending"}

    view_domain = (
        AgentViewBuilder("agent-fsm-1")
        .with_component(_OrderState(status="payment_pending"))
        .with_trigger("payment.ok")
        .build()
    )
    out_domain = run_system(
        FSMSystem(cfg, now=lambda: FIXED_NOW),
        WorldBuilder().with_agent(view_domain).build(),
        correlation=ctx,
    )
    notified = next(e for e in out_domain if e.event_type == "order.notified")
    assert notified.data == {"state": "notified"}


def test_agent_view_builder_with_trigger_replaces_prior_string_keys() -> None:
    """AgentViewBuilder.with_trigger mirrors project_default by dropping
    prior non-derived string keys while keeping typed ECS components."""
    view = (
        AgentViewBuilder("agent-1")
        .with_component(_progress())
        .with_trigger("saga.order_flow.started", data={"order_id": "ord-1"})
        .with_trigger("tool.param_reserver.completed", data={"status": "ok"})
        .build()
    )
    assert "saga.order_flow.started" not in view.components
    assert view.components["tool.param_reserver.completed"] == {"status": "ok"}
    assert view.get_component(SagaProgressComponent) is not None


def test_build_tool_request_event_canonical_shape() -> None:
    """build_tool_request_event produces the canonical ADR-036 wire shape."""
    from kntgraph.tools import build_tool_request_event

    event = build_tool_request_event(
        agent_id="agent-1",
        tool_name="invoice_api",
        params={"order_id": "ord-1", "amount": 99},
        correlation=_flow(),
    )
    assert event.event_type == "tool.invoice_api.requested"
    assert event.data == {
        "tool": "invoice_api",
        "params": {"order_id": "ord-1", "amount": 99},
    }
    assert coerce_tool_params(event) == {"order_id": "ord-1", "amount": 99}


def test_saga_enriches_from_domain_component_and_skips_non_json_fields() -> None:
    """SagaSystem resolves enrich_from fields from DomainComponent attributes
    (same source as StepContext), skips non-JSON fields like datetime, and
    keeps step_results/trigger priority over DomainComponent."""
    from dataclasses import dataclass

    from kntgraph.core.world.component import DomainComponent

    @dataclass(frozen=True, slots=True)
    class _CustomerContext(DomainComponent):
        customer_tier: str
        order_id: str
        created_at: datetime

    cfg = SagaConfig(
        name="domain_enrich_flow",
        steps=(
            SagaStepConfig(
                name="emit",
                tool_name="domain_tool",
                enrich_from=("customer_tier", "order_id", "created_at"),
            ),
        ),
    )
    view = (
        AgentViewBuilder("agent-1")
        .with_component(
            SagaProgressComponent(
                saga_id="saga-dom-1",
                saga_name="domain_enrich_flow",
                current_step="",
                direction="forward",
                step_order=("emit",),
                step_states={},
                step_results={},
                compensate_stack=(),
                started_at=FIXED_NOW,
            )
        )
        .with_component(
            _CustomerContext(
                customer_tier="vip",
                order_id="from-domain",
                created_at=FIXED_NOW,
            )
        )
        .with_trigger(
            "saga.domain_enrich_flow.started",
            data={"saga_id": "saga-dom-1", "order_id": "from-trigger"},
        )
        .build()
    )
    out = run_system(
        SagaSystem(cfg, now=lambda: FIXED_NOW),
        WorldBuilder().with_agent(view).build(),
        correlation=_flow(),
    )
    req = next(e for e in out if e.event_type == "tool.domain_tool.requested")
    params = coerce_tool_params(req)
    assert params == {
        "saga_id": "saga-dom-1",
        "step_name": "emit",
        "customer_tier": "vip",
        "order_id": "from-trigger",
    }
    assert "created_at" not in params
