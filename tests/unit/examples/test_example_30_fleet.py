# SPDX-FileCopyrightText: 2026 kinetgraph
#
# SPDX-License-Identifier: Apache-2.0
"""Red tests: example 30 must declare a fleet, not a lone agent (ADR-090).

The example teaches the declarative model with a single agent, so it says
nothing about ports -- and it is the only non-test declaration that owes an
interface under ``--strict``. It also builds its saga view through a private
module, the coupling the verifier's own rule forbids in the testing tier.
"""

from __future__ import annotations

import ast
import importlib.util
import sys
from pathlib import Path

from kntgraph.agents import AgentDefinition
from kntgraph.testing import AgentContractVerifier

PROJECT_ROOT = Path(__file__).resolve().parents[3]
EXAMPLE = PROJECT_ROOT / "examples" / "30_declarative_agent_modelling.py"
_NAME = "30_declarative_agent_modelling"


def _load_module() -> object:
    """The example loaded as a module: examples are scripts, not a package.

    Returns:
        The imported module.
    """
    spec = importlib.util.spec_from_file_location(_NAME, EXAMPLE)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[_NAME] = module
    spec.loader.exec_module(module)
    return module


def _declared_agents(module: object) -> list[AgentDefinition]:
    """Every ``AgentDefinition`` the example declares at module level."""
    return [
        value for value in vars(module).values() if isinstance(value, AgentDefinition)
    ]


def test_example_30_declares_a_strict_clean_fleet() -> None:
    """Two agents, both verifiable, and a fleet that passes strict mode."""
    agents = _declared_agents(_load_module())

    assert len(agents) == 2, (
        f"the example declares {len(agents)} agent(s); the port contract is a "
        f"relation between agents, so the example needs a producer and a consumer"
    )
    assert len({agent.name for agent in agents}) == 2
    for agent in agents:
        AgentContractVerifier.verify_definition(agent)
        AgentContractVerifier.verify_consumption(agent)
    AgentContractVerifier.verify_fleet(agents, strict=True)


def test_example_30_imports_no_private_framework_module() -> None:
    """An example that reaches into a private module breaks on the next rename."""
    tree = ast.parse(EXAMPLE.read_text(encoding="utf-8"))
    offenders: list[str] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom) and node.module:
            parts = node.module.split(".")
            if parts[0] == "kntgraph" and any(p.startswith("_") for p in parts[1:]):
                offenders.append(node.module)
        elif isinstance(node, ast.Import):
            for alias in node.names:
                parts = alias.name.split(".")
                if parts[0] == "kntgraph" and any(p.startswith("_") for p in parts[1:]):
                    offenders.append(alias.name)

    assert not offenders, (
        f"the example imports private framework modules: {offenders}. A private "
        f"module is internal to its package; the public path is the package."
    )
