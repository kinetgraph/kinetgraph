# SPDX-FileCopyrightText: 2026 kinetgraph
# SPDX-License-Identifier: Apache-2.0
"""Natural-flow SUT regression tests for saga trigger and projection isolation.

Exercises real ``ReactiveDispatcher``, ``EventLog`` (FakeRedis),
``SagaTriggerSystem``, ``SagaProjection``, and ``SagaSystem`` with zero
direct ``saga.*.started`` writes.
"""

from __future__ import annotations

from typing import cast

import fakeredis.aioredis
import pytest

from kntgraph.agents import AgentDefinition, RoleSpec
from kntgraph.concordos import Concordo, ConcordoCatalog
from kntgraph.concordos.saga import (
    SagaConfig,
    SagaProgressComponent,
    SagaStepConfig,
    WorkflowSagaConcordo,
)
from kntgraph.core.event import Event
from kntgraph.core.event.correlation import CorrelationContext
from kntgraph.infra.redis import RedisEventLogAdapter
from kntgraph.infra.redis._client import RedisLike
from kntgraph.runner.reactive import ReactiveDispatcher
from kntgraph.security.principal import Principal, PrincipalLevel
from kntgraph.stream.event_log import EventLog


def _make_dispatcher(
    redis: fakeredis.aioredis.FakeRedis,
) -> tuple[EventLog, ReactiveDispatcher]:
    log = EventLog(RedisEventLogAdapter(client=cast(RedisLike, redis)))
    dispatcher = ReactiveDispatcher(log=log, redis=redis, systems=[])
    return log, dispatcher


def _principal(agent_id: str) -> Principal:
    return Principal(
        agent_id=agent_id,
        level=PrincipalLevel.agent,
        tenant_id="tenant-1",
        key_id="key-1",
    )


@pytest.mark.asyncio
async def test_drain_only_v1_does_not_trigger_and_v2_preserves_v1_step_order() -> None:
    """Natural deploy v1 -> (v1 drain_only + v2 active) preserves version isolation."""
    redis = fakeredis.aioredis.FakeRedis(decode_responses=False)

    # Phase 1: v1 is active and starts order-old via trigger_event.
    log_v1, disp_v1 = _make_dispatcher(redis)
    v1_active = WorkflowSagaConcordo(
        config=SagaConfig(
            name="OrderFulfilment",
            version="1.0",
            trigger_event="order.approved",
            steps=(
                SagaStepConfig(name="step_a", tool_name="tool_a"),
                SagaStepConfig(name="step_b", tool_name="tool_b"),
            ),
        )
    )
    ConcordoCatalog(cast(Concordo, v1_active)).install_all(disp_v1)
    disp_v1.track_agent("order-old")

    await log_v1.append(
        Event.create(
            event_type="order.approved",
            agent_id="order-old",
            event_class="domain",
            correlation=CorrelationContext.new(),
            data={"amount": 100.0},
        )
    )
    await disp_v1.dispatch_once()
    await disp_v1.dispatch_once()

    # Phase 2: deploy v1 (drain_only) alongside v2 (active) against same Redis.
    log_v2, disp_v2 = _make_dispatcher(redis)
    v1_drain = WorkflowSagaConcordo(
        config=SagaConfig(
            name="OrderFulfilment",
            version="1.0",
            drain_only=True,
            trigger_event="order.approved",
            steps=(
                SagaStepConfig(name="step_a", tool_name="tool_a"),
                SagaStepConfig(name="step_b", tool_name="tool_b"),
            ),
        )
    )
    v2_active = WorkflowSagaConcordo(
        config=SagaConfig(
            name="OrderFulfilment",
            version="2.0",
            draining_versions=frozenset({"1.0"}),
            trigger_event="order.approved",
            steps=(
                SagaStepConfig(name="step_a", tool_name="tool_a"),
                SagaStepConfig(name="step_c", tool_name="tool_c"),
                SagaStepConfig(name="step_d", tool_name="tool_d"),
            ),
        )
    )
    ConcordoCatalog(cast(Concordo, v1_drain), cast(Concordo, v2_active)).install_all(
        disp_v2
    )
    disp_v2.track_agent("order-old")
    disp_v2.track_agent("order-new")

    await log_v2.append(
        Event.create(
            event_type="order.approved",
            agent_id="order-new",
            event_class="domain",
            correlation=CorrelationContext.new(),
            data={"amount": 200.0},
        )
    )
    await log_v2.append(
        Event.create(
            event_type="tool.tool_a.completed",
            agent_id="order-old",
            event_class="domain",
            correlation=CorrelationContext.new(),
            data={"status": "succeeded", "result": {"ok": True}},
        )
    )
    await disp_v2.dispatch_once()

    # Bug 1a: only v2 starts order-new; drain_only v1 must not trigger.
    new_events, _ = await log_v2.read_after_cursor("order-new", "0-0")
    new_versions = [
        e.data.get("definition_version")
        for e in new_events
        if e.event_type == "saga.OrderFulfilment.started"
    ]
    assert new_versions == ["2.0"]

    # Bug 2: v2 SagaProjection must not overwrite order-old's v1 step_order.
    old_ckpt = await disp_v2._world_store.load("order-old")
    old_view = old_ckpt.world.get_agent("order-old")
    assert old_view is not None
    old_progress = old_view.get_component(SagaProgressComponent)
    assert old_progress is not None
    assert old_progress.definition_version == "1.0"
    assert old_progress.step_order == ("step_a", "step_b")


@pytest.mark.asyncio
async def test_two_sagas_on_same_agent_do_not_hijack_progress_component() -> None:
    """When SagaA triggers on an agent with (SagaA, SagaB), SagaB leaves it intact."""
    redis = fakeredis.aioredis.FakeRedis(decode_responses=False)
    log, dispatcher = _make_dispatcher(redis)
    agent = AgentDefinition(
        name="checkout",
        persona=RoleSpec(persona="checkout", allowed_tools=("tool_a", "tool_b")),
        sagas=(
            SagaConfig(
                name="SagaA",
                trigger_event="order.approved",
                steps=(SagaStepConfig(name="a1", tool_name="tool_a"),),
            ),
            SagaConfig(
                name="SagaB",
                trigger_event="invoice.requested",
                steps=(SagaStepConfig(name="b1", tool_name="tool_b"),),
            ),
        ),
    )
    agent.install(dispatcher, principal=_principal("order-1"))

    await log.append(
        Event.create(
            event_type="order.approved",
            agent_id="order-1",
            event_class="domain",
            correlation=CorrelationContext.new(),
            data={"amount": 100.0},
        )
    )
    await dispatcher.dispatch_once()
    await dispatcher.dispatch_once()

    ckpt = await dispatcher._world_store.load("order-1")
    view = ckpt.world.get_agent("order-1")
    assert view is not None
    progress = view.get_component(SagaProgressComponent)
    assert progress is not None
    assert progress.saga_name == "SagaA"
    assert progress.step_order == ("a1",)
