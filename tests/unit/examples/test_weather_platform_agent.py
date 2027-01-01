# SPDX-FileCopyrightText: 2026 kinetgraph
#
# SPDX-License-Identifier: Apache-2.0
"""Guard: the shipped weather agent example must import and declare a policy.

``examples/knt-cli/weather_platform`` is a generated vertical that ships
with the repository. Nothing in the gate imported its agent module, so
when the declarative model dropped ``RoleSpec`` and the role event, the
example kept importing a symbol that no longer exists -- and the full
gate stayed green.
"""

from __future__ import annotations

import importlib
from pathlib import Path

import pytest

from kntgraph.agents import AgentDefinition
from kntgraph.testing import AgentContractVerifier

PROJECT_ROOT = Path(__file__).resolve().parents[3]
_EXAMPLE_SRC = PROJECT_ROOT / "examples" / "knt-cli" / "weather_platform" / "src"
_MODULE = "weather_platform.contexts.weather.agents.weather_agent"


def _weather_agent_module(monkeypatch: pytest.MonkeyPatch) -> object:
    """Import the example's agent module with its ``src/`` on the path.

    Args:
        monkeypatch: The fixture that reverts the path afterwards.

    Returns:
        The imported module.
    """
    monkeypatch.syspath_prepend(str(_EXAMPLE_SRC))
    return importlib.import_module(_MODULE)


def test_the_weather_agent_example_imports(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The module must import: it names the framework's current API."""
    module = _weather_agent_module(monkeypatch)

    assert hasattr(module, "WEATHER_AGENT")


def test_the_weather_agent_declares_a_policy_the_verifier_accepts(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The declared agent must be a definition the contract verifier accepts."""
    module = _weather_agent_module(monkeypatch)
    agent = module.WEATHER_AGENT

    assert isinstance(agent, AgentDefinition)
    assert agent.policy.allowed_tools == ("open_meteo_api",)
    AgentContractVerifier.verify_definition(agent)


def test_the_weather_agent_declares_a_strict_clean_interface(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The declaration must name its ports, so the fleet check is not vacuous.

    The event the agent reacts to is produced outside the fleet -- by the
    gateway -- so it is declared external, exactly as the walkthrough teaches.
    """
    module = _weather_agent_module(monkeypatch)
    agent = module.WEATHER_AGENT

    AgentContractVerifier.verify_fleet(
        (agent,), external_events=("weather.requested",), strict=True
    )
