# SPDX-FileCopyrightText: 2026 kinetgraph
#
# SPDX-License-Identifier: Apache-2.0
"""Architecture check — the radon baseline must describe the code that exists.

The complexity gate iterates the *current* blocks and looks each one up in the
baseline, so a key for a symbol that no longer exists is ignored in silence --
and a file that has no key at all is never compared. Both rot the gate without
failing it.
"""

from __future__ import annotations

import ast
import json
from pathlib import Path

from tests.architecture._collectors import PROJECT_ROOT

BASELINE = PROJECT_ROOT / ".radon-baseline.json"


def _symbols_in(path: Path) -> set[str]:
    """Every class, function and method name the module defines.

    Args:
        path: The module to read.

    Returns:
        The names, at any nesting depth.
    """
    tree = ast.parse(path.read_text(encoding="utf-8"))
    return {
        node.name
        for node in ast.walk(tree)
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef))
    }


def test_radon_baseline_has_no_orphan_key() -> None:
    """Every baseline key must still point at a symbol that exists."""
    data = json.loads(BASELINE.read_text(encoding="utf-8"))
    orphans: list[str] = []

    for key in data.get("cc", {}):
        parts = key.split(":")
        if len(parts) != 3:
            orphans.append(f"{key} (unreadable key)")
            continue
        path_part, _kind, symbol = parts
        module = PROJECT_ROOT / path_part
        if not module.exists():
            orphans.append(f"{key} (module gone)")
            continue
        if symbol not in _symbols_in(module):
            orphans.append(key)

    for key in data.get("mi", {}):
        if not (PROJECT_ROOT / key).exists():
            orphans.append(f"{key} (module gone)")

    assert not orphans, (
        f"the radon baseline records {len(orphans)} key(s) that no longer "
        f"exist: {sorted(orphans)[:8]}. The gate ignores them, so the baseline "
        f"stops describing the code it is supposed to hold to a floor."
    )
