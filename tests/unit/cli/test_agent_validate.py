# SPDX-FileCopyrightText: 2026 kinetgraph
# SPDX-License-Identifier: Apache-2.0
"""Unit tests for ``knt agent validate`` (ADR-093 §3)."""

from __future__ import annotations

import json
import sys
from pathlib import Path
from types import ModuleType

import pytest
from typer.testing import CliRunner

from kntgraph.agents import AgentCapabilityRegistry
from kntgraph.cli.main import app

runner = CliRunner()


def _valid_agent(
    name: str,
    *,
    inbound_events: list[str],
    outbound_events: list[str],
    terminal_events: list[str] | None = None,
) -> dict[str, object]:
    """A minimal agent whose declared fact ports are consumed by its saga.

    A request port needs a consumer that can refuse -- a guarded FSM
    transition or a system that declares what it consumes -- and
    neither is expressible in a YAML definition without a registered
    component, so these fixtures declare facts only.
    """
    return {
        "name": name,
        "policy": {"allowed_tools": ["reserve_inventory"]},
        "interface": {
            "inbound_intents": [],
            "inbound_events": inbound_events,
            "outbound_events": outbound_events,
            "terminal_events": terminal_events or [],
        },
        "sagas": [
            {
                "name": f"{name.capitalize()}Saga",
                "trigger_event": inbound_events[0] if inbound_events else None,
                "steps": [{"name": "reserve", "tool": "reserve_inventory"}],
            }
        ],
    }


def test_agent_validate_single_json_file_and_mermaid(tmp_path: Path) -> None:
    """Validates one JSON agent file and renders Mermaid when --mermaid is set."""
    agent_file = tmp_path / "checkout.json"
    agent_file.write_text(
        json.dumps(
            _valid_agent(
                "checkout",
                inbound_events=["order.submitted"],
                outbound_events=["order.done"],
                terminal_events=["order.done"],
            )
        ),
        encoding="utf-8",
    )

    result = runner.invoke(
        app,
        [
            "agent",
            "validate",
            str(agent_file),
            "--mermaid",
            "--external-event",
            "order.submitted",
        ],
    )
    assert result.exit_code == 0, result.output
    assert "Validated 1 agent(s)" in result.output
    assert "flowchart LR" in result.output
    assert "order.done" in result.output


def test_agent_validate_directory_checks_fleet_topology(tmp_path: Path) -> None:
    """Directory validation loads all files and runs fleet choreography checks."""
    (tmp_path / "a_antifraud.json").write_text(
        json.dumps(
            _valid_agent(
                "antifraud",
                inbound_events=["order.submitted"],
                outbound_events=["credit.approved"],
            )
        ),
        encoding="utf-8",
    )
    (tmp_path / "b_billing.json").write_text(
        json.dumps(
            _valid_agent(
                "billing",
                inbound_events=["credit.approved"],
                outbound_events=["invoice.issued"],
                terminal_events=["invoice.issued"],
            )
        ),
        encoding="utf-8",
    )

    result = runner.invoke(
        app,
        [
            "agent",
            "validate",
            str(tmp_path),
            "--external-event",
            "order.submitted",
        ],
    )
    assert result.exit_code == 0, result.output
    assert "Validated 2 agent(s)" in result.output


def test_agent_validate_yaml_file(tmp_path: Path) -> None:
    """YAML agent files are supported alongside JSON."""
    yaml = pytest.importorskip("yaml")
    yaml_file = tmp_path / "checkout.yaml"
    yaml_file.write_text(
        yaml.safe_dump(
            _valid_agent(
                "checkout",
                inbound_events=["order.submitted"],
                outbound_events=["order.done"],
                terminal_events=["order.done"],
            )
        ),
        encoding="utf-8",
    )

    result = runner.invoke(
        app,
        [
            "agent",
            "validate",
            str(yaml_file),
            "--external-event",
            "order.submitted",
        ],
    )
    assert result.exit_code == 0, result.output


def test_agent_validate_fails_on_contract_violation_and_loader_error(
    tmp_path: Path,
) -> None:
    """Missing allowed_tools and schema errors both exit with code 1."""
    broken_contract = tmp_path / "broken_contract.json"
    broken_contract.write_text(
        json.dumps(
            {
                "name": "checkout",
                "policy": {"allowed_tools": []},
                "sagas": [
                    {
                        "name": "Fulfilment",
                        "steps": [{"name": "reserve", "tool": "reserve_inventory"}],
                    }
                ],
            }
        ),
        encoding="utf-8",
    )
    res1 = runner.invoke(app, ["agent", "validate", str(broken_contract)])
    assert res1.exit_code == 1
    assert "reserve_inventory" in res1.output

    bad_schema = tmp_path / "bad_schema.json"
    bad_schema.write_text(json.dumps({"unknown_key": 1}), encoding="utf-8")
    res2 = runner.invoke(app, ["agent", "validate", str(bad_schema)])
    assert res2.exit_code == 1


def test_agent_validate_error_paths(tmp_path: Path) -> None:
    """Missing path, empty dir, unsupported extension, and bad --registry exit 1."""
    missing = runner.invoke(app, ["agent", "validate", str(tmp_path / "nope.json")])
    assert missing.exit_code == 1
    assert runner.invoke(app, ["agent", "validate", str(tmp_path)]).exit_code == 1

    txt = tmp_path / "agent.txt"
    txt.write_text("hello", encoding="utf-8")
    assert runner.invoke(app, ["agent", "validate", str(txt)]).exit_code == 1

    valid = tmp_path / "ok.json"
    valid.write_text(
        json.dumps({"name": "ok", "policy": {"allowed_tools": []}}), encoding="utf-8"
    )
    for bad_spec in (
        "not_a_colon_spec",
        "definitely_missing_module_xyz:REG",
        "kntgraph.agents:NON_EXISTENT_ATTR_XYZ",
    ):
        res_bad_reg = runner.invoke(
            app, ["agent", "validate", str(valid), "--registry", bad_spec]
        )
        assert res_bad_reg.exit_code == 1


def test_agent_validate_with_custom_registry_factory(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """--registry resolves either a registry instance or a zero-arg factory."""
    mod = ModuleType("_test_knt_reg_mod")
    mod.REGISTRY = AgentCapabilityRegistry.default()  # type: ignore[attr-defined]
    mod.build_registry = AgentCapabilityRegistry.default  # type: ignore[attr-defined]
    mod.INVALID = "not-a-registry"  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "_test_knt_reg_mod", mod)

    valid = tmp_path / "ok.json"
    valid.write_text(
        json.dumps({"name": "ok", "policy": {"allowed_tools": []}}), encoding="utf-8"
    )

    r1 = runner.invoke(
        app,
        [
            "agent",
            "validate",
            str(valid),
            "--registry",
            "_test_knt_reg_mod:REGISTRY",
        ],
    )
    assert r1.exit_code == 0, r1.output

    r2 = runner.invoke(
        app,
        [
            "agent",
            "validate",
            str(valid),
            "--registry",
            "_test_knt_reg_mod:build_registry",
        ],
    )
    assert r2.exit_code == 0, r2.output

    r3 = runner.invoke(
        app,
        [
            "agent",
            "validate",
            str(valid),
            "--registry",
            "_test_knt_reg_mod:INVALID",
        ],
    )
    assert r3.exit_code == 1
