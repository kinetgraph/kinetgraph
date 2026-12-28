# SPDX-FileCopyrightText: 2026 kinetgraph
#
# SPDX-License-Identifier: Apache-2.0
"""agents._loader -- Load AgentDefinition from dict / JSON / YAML (ADR-093).

Compiles validated Pydantic schemas into frozen ``AgentDefinition``
dataclasses by binding symbolic component, specification, and role
projection names against an explicit ``AgentCapabilityRegistry``.
"""

from __future__ import annotations

import json
from collections.abc import Mapping
from functools import reduce
from pathlib import Path

from pydantic import ValidationError

from kntgraph.agents._definition import AgentDefinition, AgentInterface, RoleSpec
from kntgraph.agents._loader_schemas import (
    AgentDefinitionSchema,
    FSMConfigSchema,
    SagaConfigSchema,
    SagaStepSchema,
)
from kntgraph.agents._projection import RoleProjection
from kntgraph.agents._registry import AgentCapabilityRegistry, AgentLoaderError
from kntgraph.concordos import AndSpec, NotSpec, OrSpec, Specification
from kntgraph.concordos.fsm import FSMConfig, FSMTransition
from kntgraph.concordos.saga import SagaConfig, SagaStepConfig
from kntgraph.core._typing import JsonValue

__all__ = ["load_agent_dict", "load_agent_json", "load_agent_yaml"]


def _compile_spec_list(
    raw_items: JsonValue,
    operator: str,
    combinator: type[AndSpec] | type[OrSpec],
    registry: AgentCapabilityRegistry,
    path: str,
) -> Specification:
    if not isinstance(raw_items, list) or not raw_items:
        raise AgentLoaderError(path, f"{operator!r} requires a non-empty list")
    compiled: list[Specification] = []
    for idx, item in enumerate(raw_items):
        if not isinstance(item, Mapping):
            raise AgentLoaderError(
                f"{path}.{operator}[{idx}]", "spec expression must be a mapping"
            )
        compiled.append(_compile_spec(item, registry, path=f"{path}.{operator}[{idx}]"))
    return reduce(combinator, compiled)


def _compile_leaf_spec(
    expr: Mapping[str, JsonValue],
    registry: AgentCapabilityRegistry,
    path: str,
) -> Specification:
    extra = set(expr.keys()) - {"spec", "args"}
    if extra:
        raise AgentLoaderError(path, f"unexpected keys in spec: {sorted(extra)}")
    name = expr["spec"]
    args = expr.get("args")
    if not isinstance(name, str):
        raise AgentLoaderError(path, "'spec' must be a string name")
    if args is not None and not isinstance(args, Mapping):
        raise AgentLoaderError(f"{path}.args", "'args' must be a mapping")
    return registry.resolve_spec(name, args, path=path)


def _compile_spec(
    expr: Mapping[str, JsonValue],
    registry: AgentCapabilityRegistry,
    *,
    path: str,
) -> Specification:
    """Compile a declarative spec expression into a ``Specification``."""
    if "spec" in expr:
        return _compile_leaf_spec(expr, registry, path)
    if len(expr) != 1:
        raise AgentLoaderError(
            path,
            "spec expression must have one operator ('spec', 'all_of', 'any_of', "
            f"'not'); got {sorted(expr.keys())}",
        )
    if "all_of" in expr:
        return _compile_spec_list(expr["all_of"], "all_of", AndSpec, registry, path)
    if "any_of" in expr:
        return _compile_spec_list(expr["any_of"], "any_of", OrSpec, registry, path)
    if "not" in expr:
        inner = expr["not"]
        if not isinstance(inner, Mapping):
            raise AgentLoaderError(f"{path}.not", "'not' operand must be a mapping")
        return NotSpec(_compile_spec(inner, registry, path=f"{path}.not"))
    raise AgentLoaderError(path, f"unknown spec operator: {sorted(expr.keys())}")


def _optional_spec(
    expr: Mapping[str, JsonValue] | None,
    registry: AgentCapabilityRegistry,
    path: str,
) -> Specification | None:
    if expr is None:
        return None
    return _compile_spec(expr, registry, path=path)


def _build_fsm(schema: FSMConfigSchema, registry: AgentCapabilityRegistry) -> FSMConfig:
    comp_cls = registry.resolve_component(schema.component, path="fsm.component")
    transitions: dict[str, dict[str, FSMTransition]] = {}
    for state, events in schema.transitions.items():
        transitions[state] = {
            ev_name: FSMTransition(
                to=tr.to,
                guard=_optional_spec(
                    tr.guard, registry, f"fsm.transitions.{state}.{ev_name}.guard"
                ),
            )
            for ev_name, tr in events.items()
        }
    return FSMConfig(
        component_type=comp_cls,
        state_field=schema.state_field,
        transitions=transitions,
        on_entry=dict(schema.on_entry),
        terminal=frozenset(schema.terminal),
        version=schema.version,
    )


def _build_saga_step(
    step: SagaStepSchema,
    registry: AgentCapabilityRegistry,
    path: str,
) -> SagaStepConfig:
    return SagaStepConfig(
        name=step.name,
        tool_name=step.tool,
        compensate_tool=step.compensate_tool,
        skip_when=_optional_spec(step.skip_when, registry, f"{path}.skip_when"),
        proceed_when=_optional_spec(
            step.proceed_when, registry, f"{path}.proceed_when"
        ),
        compensate_when=_optional_spec(
            step.compensate_when, registry, f"{path}.compensate_when"
        ),
        enrich_from=tuple(step.enrich_from),
        timeout_ms=step.timeout_ms,
        approval_timeout_ms=step.approval_timeout_ms,
    )


def _build_saga(
    schema: SagaConfigSchema,
    registry: AgentCapabilityRegistry,
    idx: int,
) -> SagaConfig:
    base = f"sagas[{idx}]"
    steps = tuple(
        _build_saga_step(step, registry, f"{base}.steps[{s_idx}]")
        for s_idx, step in enumerate(schema.steps)
    )
    return SagaConfig(
        name=schema.name,
        steps=steps,
        fail_when=_optional_spec(schema.fail_when, registry, f"{base}.fail_when"),
        saga_timeout_ms=schema.saga_timeout_ms,
        version=schema.version,
        drain_only=schema.drain_only,
        draining_versions=frozenset(schema.draining_versions),
        trigger_event=schema.trigger_event,
    )


def load_agent_dict(
    data: Mapping[str, JsonValue],
    *,
    registry: AgentCapabilityRegistry,
) -> AgentDefinition:
    """Validate a raw mapping and build a frozen ``AgentDefinition`` (ADR-093)."""
    try:
        schema = AgentDefinitionSchema.model_validate(data)
    except ValidationError as exc:
        raise AgentLoaderError("<root>", str(exc)) from exc

    domain_types = tuple(
        registry.resolve_component(name, path=f"domain_types[{idx}]")
        for idx, name in enumerate(schema.domain_types)
    )
    role_proj_cls: type[RoleProjection] = (
        registry.resolve_role_projection(schema.role_projection, path="role_projection")
        if schema.role_projection is not None
        else RoleProjection
    )
    fsm_cfg = _build_fsm(schema.fsm, registry) if schema.fsm is not None else None
    sagas = tuple(
        _build_saga(saga, registry, idx) for idx, saga in enumerate(schema.sagas)
    )
    try:
        return AgentDefinition(
            name=schema.name,
            version=schema.version,
            persona=RoleSpec(
                persona=schema.persona.name,
                allowed_tools=tuple(schema.persona.allowed_tools),
            ),
            role_event_type=schema.role_event_type,
            fsm=fsm_cfg,
            sagas=sagas,
            domain_types=domain_types,
            role_projection_cls=role_proj_cls,
            interface=AgentInterface(
                inbound_intents=tuple(schema.interface.inbound_intents),
                inbound_events=tuple(schema.interface.inbound_events),
                outbound_events=tuple(schema.interface.outbound_events),
                terminal_events=tuple(schema.interface.terminal_events),
            ),
        )
    except ValueError as exc:
        raise AgentLoaderError("<root>", str(exc)) from exc


def load_agent_json(
    path: str | Path,
    *,
    registry: AgentCapabilityRegistry,
) -> AgentDefinition:
    """Read a JSON file and load it as an ``AgentDefinition``."""
    file_path = Path(path)
    if not file_path.exists():
        raise FileNotFoundError(f"agent definition file not found: {file_path}")
    raw = json.loads(file_path.read_text(encoding="utf-8"))
    if not isinstance(raw, dict):
        raise AgentLoaderError(
            "<root>", f"top-level JSON must be an object, got {type(raw).__name__}"
        )
    return load_agent_dict(raw, registry=registry)


def load_agent_yaml(
    path: str | Path,
    *,
    registry: AgentCapabilityRegistry,
) -> AgentDefinition:
    """Read a YAML file and load it as an ``AgentDefinition``."""
    file_path = Path(path)
    if not file_path.exists():
        raise FileNotFoundError(f"agent definition file not found: {file_path}")
    try:
        import yaml
    except ImportError as exc:
        raise ImportError(
            "PyYAML is required for YAML agent loading; "
            "install via `pip install pyyaml`"
        ) from exc
    raw = yaml.safe_load(file_path.read_text(encoding="utf-8"))
    if not isinstance(raw, dict):
        raise AgentLoaderError(
            "<root>", f"top-level YAML must be a mapping, got {type(raw).__name__}"
        )
    return load_agent_dict(raw, registry=registry)
