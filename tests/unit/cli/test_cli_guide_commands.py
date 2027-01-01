# SPDX-FileCopyrightText: 2026 kinetgraph
#
# SPDX-License-Identifier: Apache-2.0
"""Red test: the tutorial's own commands must run, in order, in a fresh project.

The guide tells the reader which ``knt`` invocations to run. A flag that was
renamed, an artifact that no longer exists or an order that no longer works
turns the tutorial into fiction, and nothing else in the gate would notice:
the guide is markdown.
"""

from __future__ import annotations

from pathlib import Path

import pytest
from typer.testing import CliRunner

from kntgraph.cli.main import app

PROJECT_ROOT = Path(__file__).resolve().parents[3]
GUIDE = PROJECT_ROOT / "docs" / "cli_guide.md"

#: Lines the guide shows that a test cannot run.
_SKIPPED = ("knt --version", "uv sync", "pip install", "curl ", "python src/")


def _tutorial_commands() -> list[str]:
    """The guide's CLI invocations, in document order.

    ``knt agent validate`` is excluded: it validates artifacts that live in
    this repository, not in the scaffolded project, and it has its own guard.

    Returns:
        The shell lines that drive the CLI.
    """
    commands: list[str] = []
    for raw in GUIDE.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        if any(line.startswith(skip) for skip in _SKIPPED):
            continue
        if not (line.startswith("uv run knt ") or line.startswith("knt ")):
            continue
        if " agent validate" in line:
            continue
        commands.append(line)
    return commands


def test_the_tutorial_commands_run(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Every ``knt`` invocation the tutorial shows must succeed in a fresh tree."""
    commands = _tutorial_commands()

    assert len(commands) >= 8, (
        f"the guide documents only {len(commands)} commands; the guard would "
        f"pass without checking the tutorial"
    )

    monkeypatch.chdir(tmp_path)
    runner = CliRunner()
    for line in commands:
        args = line.removeprefix("uv run ").split()
        result = runner.invoke(app, args[1:])
        assert result.exit_code == 0, f"`{line}` failed:\n{result.output}"
        if args[1:3] == ["init", "project"]:
            monkeypatch.chdir(tmp_path / args[3])
