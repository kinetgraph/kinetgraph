# SPDX-FileCopyrightText: 2026 kinetgraph
# SPDX-License-Identifier: Apache-2.0
"""Unit tests for runtime(now=), WorkerManager tool check, and schema parity."""

from __future__ import annotations

from dataclasses import dataclass, fields
from datetime import UTC, datetime
from typing import cast

import fakeredis.aioredis
import pytest

from kntgraph.agents import AgentDefinition, RoleSpec
from kntgraph.agents._loader_schemas import (
    FSMConfigSchema,
    SagaConfigSchema,
    SagaStepSchema,
)
from kntgraph.concordos.fsm import FSMConfig, FSMTransition
from kntgraph.concordos.saga import SagaConfig, SagaStepConfig
from kntgraph.core.world import DomainComponent
from kntgraph.infra.redis import RedisEventLogAdapter
from kntgraph.infra.redis._client import RedisLike
from kntgraph.stream.event_log import EventLog
from kntgraph.testing import AgentContractVerifier, AgentContractViolation
from kntgraph.tools.acl import default_acl
from kntgraph.tools.executors import AsyncInProcFactory
from kntgraph.tools.manager import WorkerManager
from kntgraph.tools.worker import tool_worker

FIXED_NOW = datetime(2026, 12, 28, 12, 0, tzinfo=UTC)


@dataclass(frozen=True, slots=True)
class _OrderComp(DomainComponent):
    status: str = "draft"


def _sample_definition() -> AgentDefinition:
    return AgentDefinition(
        name="checkout",
        persona=RoleSpec(
            persona="checkout",
            allowed_tools=("reserve_inventory", "release_inventory"),
        ),
        fsm=FSMConfig(
            component_type=_OrderComp,
            state_field="status",
            transitions={"draft": {"order.go": FSMTransition(to="done")}},
            terminal=frozenset({"done"}),
        ),
        sagas=(
            SagaConfig(
                name="Fulfilment",
                steps=(
                    SagaStepConfig(
                        name="reserve",
                        tool_name="reserve_inventory",
                        compensate_tool="release_inventory",
                    ),
                ),
            ),
        ),
        domain_types=(_OrderComp,),
    )


def test_agent_definition_runtime_threads_custom_clock() -> None:
    """AgentDefinition.runtime(now=...) injects the clock into FSM and Saga systems."""
    runtime = _sample_definition().runtime(agent_id="agent-1", now=lambda: FIXED_NOW)

    assert len(runtime.systems) == 3
    for system in runtime.systems:
        now_fn = getattr(system, "_now", None)
        assert callable(now_fn), f"{type(system).__name__} missing _now"
        assert now_fn() == FIXED_NOW


def test_verify_registered_tools_with_collection_and_worker_manager() -> None:
    """verify_registered_tools accepts a tool-name set or a WorkerManager."""
    definition = _sample_definition()

    # Happy path with explicit tool-name collection
    AgentContractVerifier.verify_registered_tools(
        (definition,), {"reserve_inventory", "release_inventory", "extra_tool"}
    )

    # Failure mode with missing tool
    with pytest.raises(AgentContractViolation, match="release_inventory"):
        AgentContractVerifier.verify_registered_tools(
            (definition,), {"reserve_inventory"}
        )

    # Happy path & failure mode with a real WorkerManager
    @tool_worker(name="reserve_inventory", description="Reserve stock")
    class _ReserveTool:
        async def invoke(self, *, idempotency_key: str) -> dict[str, str]:
            return {"status": "ok"}

    @tool_worker(name="release_inventory", description="Release stock")
    class _ReleaseTool:
        async def invoke(self, *, idempotency_key: str) -> dict[str, str]:
            return {"status": "ok"}

    redis = cast(RedisLike, fakeredis.aioredis.FakeRedis())
    event_log = EventLog(RedisEventLogAdapter(client=redis))
    manager = WorkerManager(redis=redis, event_log=event_log)
    manager.register(
        _ReserveTool, acl=default_acl(), executor_factory=AsyncInProcFactory()
    )
    with pytest.raises(AgentContractViolation, match="release_inventory"):
        AgentContractVerifier.verify_registered_tools((definition,), manager)

    manager.register(
        _ReleaseTool, acl=default_acl(), executor_factory=AsyncInProcFactory()
    )
    AgentContractVerifier.verify_registered_tools((definition,), manager)


def test_loader_schemas_stay_in_sync_with_fsm_and_saga_configs() -> None:
    """Every FSMConfig, SagaConfig, and SagaStepConfig field is in loader schemas."""
    fsm_aliases = {"component_type": "component"}
    fsm_expected = {fsm_aliases.get(f.name, f.name) for f in fields(FSMConfig)}
    assert fsm_expected <= set(FSMConfigSchema.model_fields)

    saga_expected = {f.name for f in fields(SagaConfig)}
    assert saga_expected <= set(SagaConfigSchema.model_fields)

    step_aliases = {"tool_name": "tool"}
    step_expected = {step_aliases.get(f.name, f.name) for f in fields(SagaStepConfig)}
    assert step_expected <= set(SagaStepSchema.model_fields)
