# SPDX-FileCopyrightText: 2026 kinetgraph
# SPDX-License-Identifier: Apache-2.0
"""Red test for item 7: the testing tier must not reach into framework internals.

``kntgraph.testing.agent_harness`` imports
``kntgraph.concordos.saga._versioning.has_active_trigger`` to
compute how many systems a saga contributes. That private import
makes an internal saga change look like an agent contract
violation, and the arithmetic it feeds duplicates knowledge the
concordos already expose.

The rule is narrow: the testing tier may use its own private
modules, never another package's.
"""

from __future__ import annotations

import ast
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[3]
HARNESS = PROJECT_ROOT / "src" / "kntgraph" / "testing" / "agent_harness.py"

_OWN_PACKAGE = "kntgraph.testing"


def _imported_modules(path: Path) -> set[str]:
    """Every absolute module the file imports, aliases expanded."""
    tree = ast.parse(path.read_text(encoding="utf-8"))
    modules: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            modules.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
            modules.add(node.module)
            modules.update(f"{node.module}.{alias.name}" for alias in node.names)
    return modules


def _private_foreign_modules(modules: set[str]) -> list[str]:
    """The imported modules that are private to a package other than testing."""
    offenders: list[str] = []
    for module in sorted(modules):
        if not module.startswith("kntgraph."):
            continue
        if module == _OWN_PACKAGE or module.startswith(f"{_OWN_PACKAGE}."):
            continue
        parts = module.split(".")[1:]
        if any(part.startswith("_") for part in parts):
            offenders.append(module)
    return offenders


def test_agent_harness_imports_no_private_framework_module() -> None:
    """A private import turns an internal change into a false contract break."""
    offenders = _private_foreign_modules(_imported_modules(HARNESS))

    assert not offenders, (
        f"{HARNESS.name} imports private modules of other packages: {offenders}. "
        "Derive the expected runtime surface from the definition's concordos "
        "instead of reaching into framework internals."
    )
