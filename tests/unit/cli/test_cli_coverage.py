# SPDX-FileCopyrightText: 2026 kinetgraph
#
# SPDX-License-Identifier: Apache-2.0
"""Additional unit tests covering CLI error paths, upgrade, and scanner branches."""

from __future__ import annotations

import os
from pathlib import Path

from typer.testing import CliRunner

from kntgraph.cli._scanner import (
    discover_artifacts,
    discover_context_names,
    discover_package_name,
    scan_context,
)
from kntgraph.cli.main import app

runner = CliRunner()


def _scaffold_project(tmp_path: Path) -> Path:
    """Create a fresh Kinetgraph project with a ``sales`` bounded context."""
    os.chdir(tmp_path)
    assert runner.invoke(app, ["init", "project", "my_app"]).exit_code == 0
    project = tmp_path / "my_app"
    os.chdir(project)
    assert runner.invoke(app, ["new", "context", "sales"]).exit_code == 0
    return project


def test_version_flag_prints_version() -> None:
    """``knt --version`` and ``-V`` print the version and exit 0."""
    for flag in ("--version", "-V"):
        result = runner.invoke(app, [flag])
        assert result.exit_code == 0, result.output
        assert "knt " in result.output


def test_project_root_errors(tmp_path: Path) -> None:
    """Commands exit 1 when ``src/`` is missing or contains no package."""
    current_dir = os.getcwd()
    try:
        os.chdir(tmp_path)
        res_no_src = runner.invoke(app, ["new", "context", "sales"])
        assert res_no_src.exit_code == 1
        assert "Could not find 'src/' directory" in res_no_src.output

        (tmp_path / "src").mkdir()
        (tmp_path / "src" / "__pycache__").mkdir()
        res_empty_src = runner.invoke(app, ["new", "context", "sales"])
        assert res_empty_src.exit_code == 1
        assert "No package found inside 'src/'" in res_empty_src.output
    finally:
        os.chdir(current_dir)


def test_upgrade_commands_cover_empty_missing_skip_and_force(tmp_path: Path) -> None:
    """Covers ``list-templates``, ``check``, ``apply``, and ``apply-all`` branches."""
    current_dir = os.getcwd()
    try:
        os.chdir(tmp_path)
        assert runner.invoke(app, ["upgrade", "list-templates"]).exit_code == 1
        assert runner.invoke(app, ["upgrade", "check"]).exit_code == 1
        assert runner.invoke(app, ["upgrade", "apply-all"]).exit_code == 1

        _scaffold_project(tmp_path)
        assert runner.invoke(app, ["new", "tool", "sales.Pay"]).exit_code == 0
        assert runner.invoke(app, ["new", "agent", "sales.Checkout"]).exit_code == 0

        res_list = runner.invoke(app, ["upgrade", "list-templates"])
        assert res_list.exit_code == 0, res_list.output
        assert "Boilerplate" in res_list.output

        res_unknown = runner.invoke(app, ["upgrade", "apply", "does/not/exist.py"])
        assert res_unknown.exit_code == 1
        assert "not a known boilerplate file" in res_unknown.output

        agent_rel = "src/my_app/contexts/sales/agents/checkout_agent.py"
        agent_path = Path(agent_rel)

        # Clean apply without --force succeeds.
        res_clean = runner.invoke(app, ["upgrade", "apply", agent_rel])
        assert res_clean.exit_code == 0, res_clean.output

        # Modified file refuses apply without --force.
        agent_path.write_text(agent_path.read_text() + "\n# local edit\n")
        res_refused = runner.invoke(app, ["upgrade", "apply", agent_rel])
        assert res_refused.exit_code == 1
        assert "local modifications" in " ".join(res_refused.output.split())

        # apply-all without --force skips the modified file.
        res_skip = runner.invoke(app, ["upgrade", "apply-all"])
        assert res_skip.exit_code == 0, res_skip.output
        assert "1 skipped" in res_skip.output

        # Missing file is reported by check and recreated by apply-all --force.
        dispatcher_path = Path("src/my_app/contexts/sales/dispatcher.py")
        dispatcher_path.unlink()
        res_missing = runner.invoke(app, ["upgrade", "check"])
        assert res_missing.exit_code == 1
        assert "missing" in res_missing.output

        res_force_all = runner.invoke(app, ["upgrade", "apply-all", "--force"])
        assert res_force_all.exit_code == 0, res_force_all.output
        assert "0 skipped" in res_force_all.output
        assert dispatcher_path.is_file()
        assert "# local edit" not in agent_path.read_text()
    finally:
        os.chdir(current_dir)


def test_new_commands_duplicate_and_suffix_paths(tmp_path: Path) -> None:
    """Covers duplicate-file errors and automatic suffixing across ``knt new``."""
    current_dir = os.getcwd()
    try:
        _scaffold_project(tmp_path)

        # Duplicate context exits 1.
        assert runner.invoke(app, ["new", "context", "sales"]).exit_code == 1

        # System without _system suffix, then duplicate.
        assert runner.invoke(app, ["new", "system", "sales.Checkout"]).exit_code == 0
        assert runner.invoke(app, ["new", "system", "sales.Checkout"]).exit_code == 1

        # Component duplicate.
        assert runner.invoke(app, ["new", "component", "sales.Cart"]).exit_code == 0
        assert runner.invoke(app, ["new", "component", "sales.Cart"]).exit_code == 1

        # Event duplicate.
        assert runner.invoke(app, ["new", "event", "sales.Ordered"]).exit_code == 0
        assert runner.invoke(app, ["new", "event", "sales.Ordered"]).exit_code == 1

        # Tool duplicate.
        assert runner.invoke(app, ["new", "tool", "sales.Charge"]).exit_code == 0
        assert runner.invoke(app, ["new", "tool", "sales.Charge"]).exit_code == 1

        # Sweep without _sweep suffix, then duplicate.
        assert runner.invoke(app, ["new", "sweep", "sales.Compact"]).exit_code == 0
        assert runner.invoke(app, ["new", "sweep", "sales.Compact"]).exit_code == 1

        # Agent without _agent suffix, then duplicate.
        assert runner.invoke(app, ["new", "agent", "sales.Billing"]).exit_code == 0
        assert runner.invoke(app, ["new", "agent", "sales.Billing"]).exit_code == 1
    finally:
        os.chdir(current_dir)


def test_concordo_error_and_refresh_branches(tmp_path: Path) -> None:
    """Covers duplicate concordos, bad saga steps, existing stub test, and hints."""
    current_dir = os.getcwd()
    try:
        _scaffold_project(tmp_path)
        assert runner.invoke(app, ["new", "component", "sales.Alpha"]).exit_code == 0
        assert runner.invoke(app, ["new", "component", "sales.Beta"]).exit_code == 0
        assert runner.invoke(app, ["new", "agent", "sales.Checkout"]).exit_code == 0

        # Add FSM targeting the second component so the scan loop iterates >1 item.
        fsm_cmd = ["concordo", "add", "fsm", "sales.BetaFSM", "--component", "Beta"]
        assert runner.invoke(app, fsm_cmd).exit_code == 0
        # Duplicate FSM exits 1.
        assert runner.invoke(app, fsm_cmd).exit_code == 1

        # Remove concordo file but keep stub test -> re-run hits existing-stub branch.
        Path("src/my_app/contexts/sales/concordos/beta_fsm_concordo.py").unlink()
        agent_path = Path("src/my_app/contexts/sales/agents/checkout_agent.py")
        agent_path.write_text(agent_path.read_text() + "\n# hand edited\n")
        res_rerun = runner.invoke(app, fsm_cmd)
        assert res_rerun.exit_code == 0, res_rerun.output
        assert "was edited by hand" in res_rerun.output

        # Saga with invalid step format (plus empty trailing comma) exits 1.
        res_bad = runner.invoke(
            app,
            ["concordo", "new", "saga", "sales.BadFlow", "--steps", "a:b, ,broken"],
        )
        assert res_bad.exit_code == 1
        assert "must be in the form" in res_bad.output

        # Valid saga then duplicate saga exits 1.
        saga_cmd = ["concordo", "new", "saga", "sales.GoodFlow", "--steps", "a:b,"]
        assert runner.invoke(app, saga_cmd).exit_code == 0
        assert runner.invoke(app, saga_cmd).exit_code == 1
    finally:
        os.chdir(current_dir)


def test_scanner_discovery_and_ast_edge_cases(tmp_path: Path) -> None:
    """Covers path discovery fallbacks and AST scanner edge-case nodes."""
    current_dir = os.getcwd()
    try:
        os.chdir(tmp_path)
        assert discover_package_name() is None
        assert discover_context_names() == []
        assert discover_artifacts("sales") == {}

        (tmp_path / "src").mkdir()
        assert discover_package_name() is None
        assert discover_context_names() == []

        (tmp_path / "src" / "my_app").mkdir()
        assert discover_package_name() == "my_app"
        assert discover_context_names() == []

        base = tmp_path / "src" / "my_app" / "contexts" / "sales"
        for sub in ("tools", "components", "concordos", "agents", "sweeps", "events"):
            (base / sub).mkdir(parents=True)

        # Tools: bare @tool_worker, unrelated decorator, non-class stmt.
        (base / "tools" / "mixed.py").write_text(
            "X = 1\n@other\nclass Ignored: pass\n@tool_worker\nclass BareTool: pass\n",
            encoding="utf-8",
        )
        # Components: broken file, non-class, non-DomainComponent, dotted base.
        (base / "components" / "broken.py").write_text("class (\n", encoding="utf-8")
        (base / "components" / "mixed.py").write_text(
            "X = 1\nclass Plain: pass\nclass DottedComp(world.DomainComponent): pass\n",
            encoding="utf-8",
        )
        # Concordos: broken file, non-assign, non-call, unknown call, multi-target.
        (base / "concordos" / "broken.py").write_text("def (\n", encoding="utf-8")
        (base / "concordos" / "mixed.py").write_text(
            "def fn(): pass\n"
            "A = 1\n"
            "B = OtherCall()\n"
            "C, D = BusinessFSMConcordo(cfg)\n"
            "MySaga = WorkflowSagaConcordo(cfg)\n",
            encoding="utf-8",
        )
        # Agents: broken file, non-assign, unrelated assign, nameless AgentDefinition.
        (base / "agents" / "broken.py").write_text("if (\n", encoding="utf-8")
        (base / "agents" / "nameless.py").write_text(
            "def fn(): pass\nOTHER = 1\nAGENT = AgentDefinition()\n",
            encoding="utf-8",
        )
        # Sweeps: broken file, non-func, private, varargs, 2-arg, valid 1-arg.
        (base / "sweeps" / "broken.py").write_text("def (\n", encoding="utf-8")
        (base / "sweeps" / "mixed.py").write_text(
            "X = 1\n"
            "def _private(w): return []\n"
            "def with_varargs(*args): return []\n"
            "def two_args(a, b): return []\n"
            "def real_sweep(world): return []\n",
            encoding="utf-8",
        )
        (base / "events" / "order_created.py").write_text("X = 1\n", encoding="utf-8")

        assert discover_context_names() == ["sales"]
        artifacts = discover_artifacts("sales")
        assert "mixed" in artifacts["tools"]
        assert "order_created" in artifacts["events"]

        inv = scan_context("my_app", "sales")
        assert [t.tool_name for t in inv.tools] == ["bare_tool"]
        assert [c.class_name for c in inv.components] == ["DottedComp"]
        assert [s.class_name for s in inv.sagas()] == ["MySaga"]
        assert [a.agent_name for a in inv.agents] == ["nameless"]
        assert [s.function_name for s in inv.sweeps] == ["real_sweep"]
    finally:
        os.chdir(current_dir)
