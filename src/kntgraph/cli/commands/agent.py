# SPDX-FileCopyrightText: 2026 kinetgraph
#
# SPDX-License-Identifier: Apache-2.0

"""kntgraph.cli.commands.agent -- validate declarative agents (ADR-093).

Provides ``knt agent validate <target>`` to load JSON or YAML agent
definitions (a single file or a directory representing a fleet), run
the ``AgentContractVerifier`` suite, and optionally emit a Mermaid
choreography diagram (ADR-090).
"""

from __future__ import annotations

import importlib
from pathlib import Path
from typing import Annotated

import typer

from kntgraph.agents import (
    AgentCapabilityRegistry,
    AgentDefinition,
    AgentLoaderError,
    load_agent_json,
    load_agent_yaml,
)
from kntgraph.testing.agent_harness import (
    AgentContractVerifier,
    AgentContractViolation,
)
from kntgraph.testing.concordo_harness import ContractViolation

app = typer.Typer(help="Validate declarative agent definitions (ADR-093).")

_SUPPORTED_SUFFIXES: frozenset[str] = frozenset({".json", ".yaml", ".yml"})


def _fail(message: str) -> typer.Exit:
    """Print an error message to stderr and return a non-zero Typer exit."""
    typer.echo(f"Error: {message}", err=True)
    return typer.Exit(code=1)


def _resolve_registry_candidate(
    registry_spec: str,
    module_name: str,
    attr_name: str,
) -> AgentCapabilityRegistry:
    """Import ``module_name:attr_name`` and validate it as a registry."""
    try:
        module = importlib.import_module(module_name)
    except ImportError as exc:
        raise _fail(f"cannot import registry module '{module_name}': {exc}") from exc
    if not hasattr(module, attr_name):
        raise _fail(f"registry attribute '{attr_name}' not found in '{module_name}'.")
    candidate = getattr(module, attr_name)
    if isinstance(candidate, AgentCapabilityRegistry):
        return candidate
    if callable(candidate):
        built = candidate()
        if isinstance(built, AgentCapabilityRegistry):
            return built
    raise _fail(
        f"'{registry_spec}' must be an AgentCapabilityRegistry "
        "or a zero-argument factory returning one."
    )


def _resolve_registry(registry_spec: str | None) -> AgentCapabilityRegistry:
    """Resolve an optional ``module:attr`` capability registry specification."""
    if registry_spec is None:
        return AgentCapabilityRegistry.default()
    if ":" not in registry_spec:
        raise _fail(f"invalid --registry '{registry_spec}'. Expected 'module:attr'.")
    module_name, attr_name = registry_spec.split(":", 1)
    return _resolve_registry_candidate(registry_spec, module_name, attr_name)


def _collect_agent_files(target: Path) -> list[Path]:
    """Return the sorted list of JSON/YAML agent files for ``target``."""
    if not target.exists():
        raise _fail(f"target path '{target}' does not exist.")
    if target.is_dir():
        files = sorted(
            path
            for path in target.iterdir()
            if path.is_file() and path.suffix.lower() in _SUPPORTED_SUFFIXES
        )
        if not files:
            raise _fail(f"no .json, .yaml, or .yml agent files found in '{target}'.")
        return files
    if target.suffix.lower() not in _SUPPORTED_SUFFIXES:
        raise _fail(
            f"unsupported file extension '{target.suffix}'. "
            "Expected .json, .yaml, or .yml."
        )
    return [target]


def _load_agent_file(
    path: Path,
    registry: AgentCapabilityRegistry,
) -> AgentDefinition:
    """Load one JSON or YAML agent file using the given registry."""
    try:
        if path.suffix.lower() == ".json":
            return load_agent_json(path, registry=registry)
        return load_agent_yaml(path, registry=registry)
    except (AgentLoaderError, ValueError, OSError) as exc:
        raise _fail(f"{path}: {exc}") from exc


def _validate_definitions(
    definitions: list[AgentDefinition],
    *,
    initial_state: str | None,
    external_events: tuple[str, ...] = (),
    strict: bool = False,
) -> None:
    """Run all AgentContractVerifier checks over the loaded definitions."""
    try:
        for definition in definitions:
            AgentContractVerifier.verify_definition(
                definition,
                initial_state=initial_state,
            )
            AgentContractVerifier.verify_runtime_derivation(definition)
            AgentContractVerifier.verify_role_roundtrip(definition)
            AgentContractVerifier.verify_consumption(definition)
        AgentContractVerifier.verify_fleet(
            definitions,
            external_events=external_events,
            strict=strict,
        )
    except (AgentContractViolation, ContractViolation) as exc:
        raise _fail(str(exc)) from exc


def _external_events(option: list[str] | None) -> tuple[str, ...]:
    """The declared external events, as a tuple.

    Args:
        option: The repeatable option's values, if any.

    Returns:
        The declared event types.
    """
    return tuple(option or ())


@app.command()
def validate(
    target: Annotated[
        Path,
        typer.Argument(
            help="Path to a JSON/YAML agent file or a directory of agent files.",
        ),
    ],
    mermaid: Annotated[
        bool,
        typer.Option(
            "--mermaid",
            help="Print the fleet choreography Mermaid diagram (ADR-090).",
        ),
    ] = False,
    initial_state: Annotated[
        str | None,
        typer.Option(
            "--initial-state",
            help="Initial FSM state for reachability verification.",
        ),
    ] = None,
    registry: Annotated[
        str | None,
        typer.Option(
            "--registry",
            help="Optional 'module:attr' providing an AgentCapabilityRegistry.",
        ),
    ] = None,
    external_event: Annotated[
        list[str] | None,
        typer.Option(
            "--external-event",
            help=("An event type produced or consumed outside the fleet (repeatable)."),
        ),
    ] = None,
    strict: Annotated[
        bool,
        typer.Option(
            "--strict",
            help="Require every agent to declare a non-empty interface (ADR-090).",
        ),
    ] = False,
) -> None:
    """Validate one or more declarative agent definitions."""
    resolved_registry = _resolve_registry(registry)
    files = _collect_agent_files(target)
    definitions = [_load_agent_file(path, resolved_registry) for path in files]
    _validate_definitions(
        definitions,
        initial_state=initial_state,
        external_events=_external_events(external_event),
        strict=strict,
    )

    typer.echo(f"Validated {len(definitions)} agent(s).")
    if mermaid:
        typer.echo(AgentContractVerifier.render_fleet_mermaid(definitions))
