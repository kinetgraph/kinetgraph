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

import yaml
from pydantic import ValidationError

from kntgraph.agents._definition import AgentDefinition, AgentInterface, ToolPolicy
from kntgraph.agents._loader_schemas import (
    AgentDefinitionSchema,
    FSMConfigSchema,
    SagaConfigSchema,
    SagaStepSchema,
)
from kntgraph.agents._projection import RoleProjection
from kntgraph.agents._registry import AgentCapabilityRegistry, AgentLoaderError
from kntgraph.concordos import AndSpec, NotSpec, OrSpec, Specification
from kntgraph.concordos.fsm import FSMConfig, FSMTransition, tool_name_from_entry_event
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


def _assert_policy_coherence(schema: AgentDefinitionSchema) -> None:
    """Reject a referenced tool the policy's allow-list does not admit.

    ADR-093 §2.2 promises that a tool missing from ``allowed_tools``
    fails fast at load time with a dotted error path. The schema knows
    *where* each reference sits, so the path comes from it. The three
    reference kinds are the ones ``AgentDefinition.referenced_tools``
    derives -- a saga forward step, a saga compensation, and an FSM
    ``on_entry`` tool request -- and ``AgentContractVerifier`` still
    checks the definition-level derivation in the test tier.

    Args:
        schema: The validated definition file.

    Raises:
        AgentLoaderError: When a referenced tool is not allowed, with
            the dotted path of the reference.
    """
    allowed = frozenset(schema.policy.allowed_tools)
    for saga_idx, saga in enumerate(schema.sagas):
        for step_idx, step in enumerate(saga.steps):
            base = f"sagas[{saga_idx}].steps[{step_idx}]"
            references = (
                ("tool", step.tool),
                ("compensate_tool", step.compensate_tool),
            )
            for field_name, tool in references:
                if tool is not None and tool not in allowed:
                    raise AgentLoaderError(
                        f"{base}.{field_name}",
                        f"tool {tool!r} is not declared in policy.allowed_tools",
                    )
    if schema.fsm is not None:
        for state, entry_type in sorted(schema.fsm.on_entry.items()):
            tool = tool_name_from_entry_event(entry_type)
            if tool is not None and tool not in allowed:
                raise AgentLoaderError(
                    f"fsm.on_entry.{state}",
                    f"tool {tool!r} is not declared in policy.allowed_tools",
                )


def _assert_request_ports_refusable(schema: AgentDefinitionSchema) -> None:
    """Reject a request port this definition file cannot refuse.

    A request is a solicitation: the agent must be able to say no. A
    guarded FSM transition refuses through ``fsm.transition_rejected``,
    and a saga trigger cannot refuse at all. A definition file cannot
    declare systems, so a guarded transition is the only refusal path
    it has.

    Args:
        schema: The validated definition file.

    Raises:
        AgentLoaderError: When a declared request port has no guarded
            transition, with the dotted path of the port.
    """
    guarded: set[str] = set()
    if schema.fsm is not None:
        for state_map in schema.fsm.transitions.values():
            for event_type, transition in state_map.items():
                if transition.guard is not None:
                    guarded.add(event_type)
    for idx, port in enumerate(schema.interface.inbound_intents):
        if port not in guarded:
            raise AgentLoaderError(
                f"interface.inbound_intents[{idx}]",
                f"request port {port!r} has no guarded FSM transition: a "
                f"definition file cannot declare systems, so a transition guard "
                f"is the only way it can refuse a request (ADR-090)",
            )


def _reject_agent_version(data: Mapping[str, JsonValue]) -> None:
    """Refuse a top-level ``version`` key: the model has none.

    Args:
        data: The raw definition mapping.

    Raises:
        AgentLoaderError: When the key is present.
    """
    if "version" in data:
        raise AgentLoaderError(
            "<root>",
            "an agent definition carries no version: version the state machine "
            "and the workflows instead (fsm.version, sagas[].version)",
        )


def load_agent_dict(
    data: Mapping[str, JsonValue],
    *,
    registry: AgentCapabilityRegistry,
) -> AgentDefinition:
    """Validate a raw mapping and build a frozen ``AgentDefinition`` (ADR-093).

    Raises:
        AgentLoaderError: When the mapping is not a valid definition,
            names a capability the registry does not hold, references
            a tool the role does not allow, or carries a key the
            definition no longer has.
    """
    _reject_agent_version(data)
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
        definition = AgentDefinition(
            name=schema.name,
            policy=ToolPolicy(allowed_tools=tuple(schema.policy.allowed_tools)),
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

    _assert_policy_coherence(schema)
    _assert_request_ports_refusable(schema)
    return definition


def _parse_json(text: str) -> JsonValue:
    """Parse a JSON document, or raise the loader's typed error.

    Args:
        text: The document's text.

    Returns:
        The parsed document.

    Raises:
        AgentLoaderError: When the document is not valid JSON.
    """
    try:
        return json.loads(text)
    except json.JSONDecodeError as exc:
        raise AgentLoaderError("<root>", f"invalid JSON: {exc}") from exc


def load_agent_json(
    path: str | Path,
    *,
    registry: AgentCapabilityRegistry,
) -> AgentDefinition:
    """Read a JSON file and load it as an ``AgentDefinition``.

    Raises:
        FileNotFoundError: When the path does not exist.
        AgentLoaderError: When the document is not valid JSON, is not
            an object, or does not compile into a definition.
    """
    file_path = Path(path)
    if not file_path.exists():
        raise FileNotFoundError(f"agent definition file not found: {file_path}")
    raw = _parse_json(file_path.read_text(encoding="utf-8"))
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
    """Read a YAML file and load it as an ``AgentDefinition``.

    Raises:
        FileNotFoundError: When the path does not exist.
        AgentLoaderError: When the document is not valid YAML, is not
            a mapping, or does not compile into a definition.
    """
    file_path = Path(path)
    if not file_path.exists():
        raise FileNotFoundError(f"agent definition file not found: {file_path}")
    text = file_path.read_text(encoding="utf-8")
    try:
        raw = yaml.safe_load(text)
    except yaml.YAMLError as exc:
        raise AgentLoaderError("<root>", f"invalid YAML: {exc}") from exc
    if not isinstance(raw, dict):
        raise AgentLoaderError(
            "<root>", f"top-level YAML must be a mapping, got {type(raw).__name__}"
        )
    return load_agent_dict(raw, registry=registry)
