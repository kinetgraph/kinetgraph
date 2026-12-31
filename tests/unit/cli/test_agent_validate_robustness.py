# SPDX-FileCopyrightText: 2026 kinetgraph
# SPDX-License-Identifier: Apache-2.0
"""Red tests for item 3: ``knt agent validate`` must not leak raw exceptions.

A malformed YAML file reaches ``yaml.safe_load`` uncaught, so the CLI
exits with a third-party ``ParserError`` instead of its own error
line. The CLI also has no way to declare an event that crosses the
fleet boundary, which is item 5's host-side half.

The test named ``*_still_*`` is a guard: green today, and it must
stay green after the fix.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from typer.testing import CliRunner

from kntgraph.cli.main import app

runner = CliRunner()


def _billing_agent() -> dict[str, object]:
    """An agent that consumes an event produced outside the fleet."""
    return {
        "name": "billing",
        "policy": {"allowed_tools": ["issue_invoice"]},
        "interface": {
            "inbound_events": ["credit.approved"],
            "outbound_events": ["invoice.issued"],
            "terminal_events": ["invoice.issued"],
        },
        # The saga trigger is what consumes the declared fact port.
        "sagas": [
            {
                "name": "Billing",
                "trigger_event": "credit.approved",
                "steps": [{"name": "issue", "tool": "issue_invoice"}],
            }
        ],
    }


def test_agent_validate_reports_malformed_yaml_without_a_traceback(
    tmp_path: Path,
) -> None:
    """A parse error must be a CLI error line, not a raw exception."""
    yaml = pytest.importorskip("yaml")
    broken = tmp_path / "broken.yaml"
    broken.write_text("name: x\npolicy:\n  allowed_tools: [\n", encoding="utf-8")

    result = runner.invoke(app, ["agent", "validate", str(broken)])

    assert result.exit_code == 1
    assert "Error:" in result.output
    assert not isinstance(result.exception, yaml.YAMLError), (
        "a third-party parse error escaped the CLI boundary"
    )


def test_agent_validate_accepts_declared_external_events(tmp_path: Path) -> None:
    """The host must be able to declare an event produced outside the fleet."""
    agent_file = tmp_path / "billing.json"
    agent_file.write_text(json.dumps(_billing_agent()), encoding="utf-8")

    result = runner.invoke(
        app,
        ["agent", "validate", str(agent_file), "--external-event", "credit.approved"],
    )

    assert result.exit_code == 0, result.output
    assert "Validated 1 agent(s)" in result.output


def test_agent_validate_still_fails_on_an_undeclared_inbound_event(
    tmp_path: Path,
) -> None:
    """Guard: without a declaration, the missing producer is still a defect."""
    agent_file = tmp_path / "billing.json"
    agent_file.write_text(json.dumps(_billing_agent()), encoding="utf-8")

    result = runner.invoke(app, ["agent", "validate", str(agent_file)])

    assert result.exit_code == 1
    assert "credit.approved" in result.output


def test_agent_validate_strict_rejects_an_undeclared_interface(
    tmp_path: Path,
) -> None:
    """``--strict`` must fail a fleet whose agent declares no port at all."""
    silent = {"name": "silent", "policy": {"allowed_tools": []}}
    agent_file = tmp_path / "silent.json"
    agent_file.write_text(json.dumps(silent), encoding="utf-8")

    result = runner.invoke(app, ["agent", "validate", str(agent_file), "--strict"])

    assert result.exit_code == 1
    assert "silent" in result.output


def test_agent_validate_strict_accepts_a_declared_fleet(tmp_path: Path) -> None:
    """A fleet whose agents declare their ports passes ``--strict``."""
    agent_file = tmp_path / "billing.json"
    agent_file.write_text(json.dumps(_billing_agent()), encoding="utf-8")

    result = runner.invoke(
        app,
        [
            "agent",
            "validate",
            str(agent_file),
            "--strict",
            "--external-event",
            "credit.approved",
        ],
    )

    assert result.exit_code == 0, result.output
    assert "Validated 1 agent(s)" in result.output
