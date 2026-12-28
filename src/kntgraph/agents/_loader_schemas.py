# SPDX-FileCopyrightText: 2026 kinetgraph
#
# SPDX-License-Identifier: Apache-2.0
"""agents._loader_schemas -- Strict Pydantic schemas for agent YAML/JSON (ADR-093)."""

from __future__ import annotations

from pydantic import BaseModel, ConfigDict, Field
from pydantic import JsonValue as PydanticJsonValue

from kntgraph.agents._definition import DEFAULT_ROLE_EVENT_TYPE

__all__ = [
    "AgentDefinitionSchema",
    "FSMConfigSchema",
    "FSMTransitionSchema",
    "InterfaceSchema",
    "PersonaSchema",
    "SagaConfigSchema",
    "SagaStepSchema",
]

SpecExprDict = dict[str, PydanticJsonValue]


class _StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


class PersonaSchema(_StrictModel):
    """Persona and Gate 2 capability allow-list."""

    name: str
    allowed_tools: list[str] = Field(default_factory=list)


class InterfaceSchema(_StrictModel):
    """External ports and inter-agent event boundary (ADR-090)."""

    inbound_intents: list[str] = Field(default_factory=list)
    inbound_events: list[str] = Field(default_factory=list)
    outbound_events: list[str] = Field(default_factory=list)
    terminal_events: list[str] = Field(default_factory=list)


class FSMTransitionSchema(_StrictModel):
    """One state transition with an optional symbolic Specification guard."""

    to: str
    guard: SpecExprDict | None = None


class FSMConfigSchema(_StrictModel):
    """Declarative BusinessFSM configuration."""

    component: str
    state_field: str
    transitions: dict[str, dict[str, FSMTransitionSchema]]
    on_entry: dict[str, str] = Field(default_factory=dict)
    terminal: list[str] = Field(default_factory=list)
    version: str = "1.0"


class SagaStepSchema(_StrictModel):
    """One WorkflowSaga step with optional symbolic Specification predicates."""

    name: str
    tool: str | None = None
    compensate_tool: str | None = None
    skip_when: SpecExprDict | None = None
    proceed_when: SpecExprDict | None = None
    compensate_when: SpecExprDict | None = None
    enrich_from: list[str] = Field(default_factory=list)
    timeout_ms: int = 30_000
    approval_timeout_ms: int | None = None


class SagaConfigSchema(_StrictModel):
    """Declarative WorkflowSaga configuration."""

    name: str
    steps: list[SagaStepSchema]
    fail_when: SpecExprDict | None = None
    saga_timeout_ms: int = 300_000
    version: str = "1.0"
    drain_only: bool = False
    draining_versions: list[str] = Field(default_factory=list)
    trigger_event: str | None = None


class AgentDefinitionSchema(_StrictModel):
    """Top-level declarative agent definition file schema (ADR-093)."""

    name: str
    persona: PersonaSchema
    version: str = "1.0"
    role_event_type: str = DEFAULT_ROLE_EVENT_TYPE
    role_projection: str | None = None
    interface: InterfaceSchema = Field(default_factory=InterfaceSchema)
    domain_types: list[str] = Field(default_factory=list)
    fsm: FSMConfigSchema | None = None
    sagas: list[SagaConfigSchema] = Field(default_factory=list)
