# SPDX-FileCopyrightText: 2026 kinetgraph
# SPDX-License-Identifier: Apache-2.0
"""Red test for item 3: the YAML loader's dependency must be declared.

``load_agent_yaml`` imports PyYAML, and ``knt agent validate``
accepts ``.yaml`` files, so a default install must be able to read
one. Today PyYAML is in neither ``dependencies`` nor any extra, and
the loader raises ``ImportError`` at call time.
"""

from __future__ import annotations

import re
import tomllib
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[2]
PYPROJECT = PROJECT_ROOT / "pyproject.toml"

_REQUIREMENT_NAME = re.compile(r"[A-Za-z0-9._-]+")


def _requirement_name(requirement: str) -> str:
    """The normalised distribution name of a requirement string."""
    match = _REQUIREMENT_NAME.match(requirement.strip())
    return match.group(0).lower() if match else ""


def _core_dependencies() -> set[str]:
    data = tomllib.loads(PYPROJECT.read_text(encoding="utf-8"))
    return {
        _requirement_name(requirement)
        for requirement in data["project"].get("dependencies", [])
    }


def test_pyyaml_is_a_declared_dependency() -> None:
    """PyYAML must be a core dependency, not an undeclared import."""
    declared = _core_dependencies()

    assert "pyyaml" in declared, (
        "load_agent_yaml imports PyYAML and `knt agent validate` accepts "
        f".yaml files, but it is not declared in [project].dependencies "
        f"(found: {sorted(declared)})"
    )
