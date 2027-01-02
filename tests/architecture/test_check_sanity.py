# SPDX-FileCopyrightText: 2026 kinetgraph
# SPDX-License-Identifier: Apache-2.0
"""Meta-check — every architecture detector is proven non-vacuous.

A check that passes on the repository proves nothing by itself: it
passes equally well when the codebase is compliant and when the
detector is broken. This module feeds synthetic violating trees in
``tmp_path`` to each architecture check and asserts that the detector
actually flags the violation.

Adding a new ``test_*.py`` under ``tests/architecture/`` requires
registering its non-vacuity proof in ``COVERED_CHECKS`` below.
"""

from __future__ import annotations

import ast
import json
from collections import Counter
from pathlib import Path

import pytest

from scripts import design_gate
from tests.architecture import (
    _debt,
    test_adr_examples,
    test_agent_awareness,
    test_changelog,
    test_debt_inventory,
    test_docs_consistency,
    test_harness_parity,
    test_radon_baseline,
    test_task_docs,
)

#: Every architecture check module (other than this meta-check) must
#: be explicitly covered by a synthetic non-vacuity test below.
COVERED_CHECKS: frozenset[str] = frozenset(
    {
        "test_agent_awareness.py",
        "test_adr_examples.py",
        "test_changelog.py",
        "test_debt_inventory.py",
        "test_docs_consistency.py",
        "test_harness_parity.py",
        "test_radon_baseline.py",
        "test_task_docs.py",
    }
)


def test_every_architecture_check_has_a_sanity_proof() -> None:
    """No check module can be added without a non-vacuity test."""
    arch_dir = Path(__file__).resolve().parent
    on_disk = {
        path.name
        for path in arch_dir.glob("test_*.py")
        if path.name != Path(__file__).name
    }
    missing = sorted(on_disk - COVERED_CHECKS)
    stale = sorted(COVERED_CHECKS - on_disk)
    assert not missing and not stale, (
        f"Sanity meta-check drift: missing={missing}, stale={stale}. "
        "Add a synthetic violation test in test_check_sanity.py for every check."
    )


def test_agent_awareness_catches_framework_and_dispatcher_leaks(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """test_agent_awareness catches framework and dispatcher agent leaks."""
    core_file = tmp_path / "core" / "leak.py"
    core_file.parent.mkdir(parents=True)
    core_file.write_text(
        "from kntgraph.agents import AgentDefinition\n",
        encoding="utf-8",
    )
    runner_file = tmp_path / "runner" / "leak.py"
    runner_file.parent.mkdir(parents=True)
    runner_file.write_text(
        "from kntgraph.core.components.role import RoleComponent\n",
        encoding="utf-8",
    )

    monkeypatch.setattr(test_agent_awareness, "SRC_ROOT", tmp_path)
    with pytest.raises(AssertionError, match="AgentDefinition"):
        test_agent_awareness.test_the_framework_does_not_name_the_agent_model()
    with pytest.raises(AssertionError, match="RoleComponent"):
        test_agent_awareness.test_the_dispatcher_does_not_read_the_role_component()


def test_docs_consistency_catches_broken_normative_link(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """test_docs_consistency fails on a broken relative Markdown link."""
    doc = tmp_path / "AGENTS.md"
    doc.write_text("See [missing](./does_not_exist.md).\n", encoding="utf-8")

    monkeypatch.setattr(
        test_docs_consistency, "normative_markdown_files", lambda: [doc]
    )
    with pytest.raises(AssertionError, match="does_not_exist.md"):
        test_docs_consistency.test_normative_links_resolve()


def test_task_docs_catches_done_plan_with_unchecked_item(
    tmp_path: Path,
) -> None:
    """test_task_docs fails when a DONE plan still has an unchecked DoD item."""
    plan = tmp_path / "broken_plan.md"
    plan.write_text(
        "# Plan\n\n"
        "- **Status:** DONE\n\n"
        "## Definition of Done\n\n"
        "- [ ] **D1** — Still pending\n"
        "  - check: `pytest tests/unit/`\n",
        encoding="utf-8",
    )

    with pytest.raises(AssertionError, match="broken_plan.md"):
        test_task_docs.test_done_status_requires_all_items_checked(plan)


def test_harness_parity_catches_unregistered_check(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """test_harness_parity fails when a check file is missing from the skill."""
    arch_dir = tmp_path / "tests" / "architecture"
    arch_dir.mkdir(parents=True)
    (arch_dir / "test_unregistered.py").write_text("", encoding="utf-8")

    skill = tmp_path / ".agents" / "skills" / "kntgraph-harness" / "SKILL.md"
    skill.parent.mkdir(parents=True)
    skill.write_text("| Check | Rule | Regime |\n", encoding="utf-8")

    monkeypatch.setattr(test_harness_parity, "PROJECT_ROOT", tmp_path)
    monkeypatch.setattr(test_harness_parity, "ARCHITECTURE_DIR", arch_dir)
    monkeypatch.setattr(test_harness_parity, "HARNESS_SKILL", skill)
    with pytest.raises(AssertionError, match="test_unregistered.py"):
        test_harness_parity.test_every_check_is_registered_in_the_skill()


def test_debt_inventory_catches_new_bare_object_in_framework(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """test_debt_inventory fails when a framework file introduces bare object."""
    core_file = tmp_path / "core" / "bad_type.py"
    core_file.parent.mkdir(parents=True)
    core_file.write_text("def f(x: object) -> None:\n    pass\n", encoding="utf-8")

    monkeypatch.setattr(_debt, "PROJECT_ROOT", tmp_path)
    monkeypatch.setattr(_debt, "SRC_ROOT", tmp_path)
    monkeypatch.setattr(_debt, "DOCS_ROOT", tmp_path / "docs")
    monkeypatch.setattr(_debt, "ADRS_ROOT", tmp_path / "ADRs")
    monkeypatch.setattr(test_debt_inventory, "load_baseline", lambda: Counter())
    with pytest.raises(AssertionError, match="bare-object"):
        test_debt_inventory.test_debt_inventory_does_not_regress()


def test_debt_inventory_catches_a_new_ellipsis_stub(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """test_debt_inventory fails when a Protocol method keeps an ``...`` body."""
    core_file = tmp_path / "core" / "stub.py"
    core_file.parent.mkdir(parents=True)
    core_file.write_text(
        "from typing import Protocol\n\n\n"
        "class Sink(Protocol):\n"
        "    def write(self, data: str) -> int: ...\n",
        encoding="utf-8",
    )

    monkeypatch.setattr(_debt, "PROJECT_ROOT", tmp_path)
    monkeypatch.setattr(_debt, "SRC_ROOT", tmp_path)
    monkeypatch.setattr(_debt, "DOCS_ROOT", tmp_path / "docs")
    monkeypatch.setattr(_debt, "ADRS_ROOT", tmp_path / "ADRs")
    monkeypatch.setattr(test_debt_inventory, "load_baseline", lambda: Counter())
    with pytest.raises(AssertionError, match="stub-body"):
        test_debt_inventory.test_debt_inventory_does_not_regress()


def test_design_gate_catches_framework_importing_vertical(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """scripts/design_gate.py catches KNT-BOUND-001 (framework -> vertical)."""
    src_dir = tmp_path / "src" / "kntgraph"
    bad_file = src_dir / "core" / "bad_import.py"
    bad_file.parent.mkdir(parents=True)
    source = "from kntgraph.agents import AgentDefinition\n"
    bad_file.write_text(source, encoding="utf-8")

    monkeypatch.setattr(design_gate, "SRC_DIR", src_dir)
    violations = design_gate.check_ast(
        bad_file,
        ast.parse(source, filename=str(bad_file)),
        "src/kntgraph/core/bad_import.py",
    )
    assert any(v.rule_id == "KNT-BOUND-001" for v in violations)


def test_changelog_catches_a_repeated_section_heading(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """test_changelog fails when [Unreleased] repeats a section heading."""
    changelog = tmp_path / "CHANGELOG.md"
    changelog.write_text(
        "## [Unreleased]\n\n### Removed\n- a\n\n### Added\n- b\n\n"
        "### Removed\n- c\n\n## [0.1.0]\n",
        encoding="utf-8",
    )

    monkeypatch.setattr(test_changelog, "CHANGELOG", changelog)
    with pytest.raises(AssertionError, match="Removed"):
        test_changelog.test_unreleased_has_one_section_per_kind()


def test_changelog_catches_a_removed_symbol_under_added(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """test_changelog fails when an Added entry names a removed symbol."""
    changelog = tmp_path / "CHANGELOG.md"
    changelog.write_text(
        "## [Unreleased]\n\n### Added\n- every tool in `RoleSpec.allowed_tools`\n\n"
        "## [0.1.0]\n",
        encoding="utf-8",
    )

    monkeypatch.setattr(test_changelog, "CHANGELOG", changelog)
    with pytest.raises(AssertionError, match="RoleSpec"):
        test_changelog.test_added_entries_name_no_removed_symbol()


def test_adr_examples_catches_a_removed_symbol_in_a_block(tmp_path: Path) -> None:
    """test_adr_examples fails when an ADR's example builds a removed symbol."""
    adr = tmp_path / "ADR-999-Synthetic.md"
    adr.write_text("```python\npolicy = RoleSpec(persona='x')\n```\n", encoding="utf-8")

    with pytest.raises(AssertionError, match="RoleSpec"):
        test_adr_examples.test_adr_example_code_names_no_removed_symbol(adr)


def test_radon_baseline_catches_an_orphan_key(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """test_radon_baseline fails when a key names a symbol that is gone."""
    (tmp_path / "mod.py").write_text(
        "def kept() -> None:\n    pass\n", encoding="utf-8"
    )
    baseline = tmp_path / ".radon-baseline.json"
    baseline.write_text(
        json.dumps({"cc": {"mod.py:function:gone": {"complexity": 3}}, "mi": {}}),
        encoding="utf-8",
    )

    monkeypatch.setattr(test_radon_baseline, "PROJECT_ROOT", tmp_path)
    monkeypatch.setattr(test_radon_baseline, "BASELINE", baseline)
    with pytest.raises(AssertionError, match="gone"):
        test_radon_baseline.test_radon_baseline_has_no_orphan_key()
