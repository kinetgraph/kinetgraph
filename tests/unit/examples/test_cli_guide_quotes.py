# SPDX-FileCopyrightText: 2026 kinetgraph
#
# SPDX-License-Identifier: Apache-2.0
"""Red tests: the CLI guide must quote the shipped example, not a paraphrase.

A tutorial whose end state is not the artifact teaches a project that does
not exist. Every full file the guide shows carries a ``# src/...`` header
naming the file it quotes, and the quote must equal that file.
"""

from __future__ import annotations

import re
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[3]
GUIDE = PROJECT_ROOT / "docs" / "cli_guide.md"
EXAMPLE_ROOT = PROJECT_ROOT / "examples" / "knt-cli" / "weather_platform"

#: A python block whose first line names the file it quotes in full.
_QUOTED_FILE = re.compile(r"```python\n# (src/[\w./-]+\.py)\n(.*?)```", re.DOTALL)


def _normalise(text: str) -> list[str]:
    """The lines that carry meaning: no SPDX header, no blank lines."""
    lines = [line.rstrip() for line in text.splitlines()]
    # The SPDX header is a comment block at the top of every file; a quote
    # drops it, so the comparison must drop it too.
    while lines and (
        not lines[0].strip() or lines[0].startswith("# SPDX") or lines[0].strip() == "#"
    ):
        lines.pop(0)
    return [line for line in lines if line.strip() and not line.startswith("# SPDX")]


def _quoted_files() -> list[tuple[str, str]]:
    """The guide's full-file quotes, as ``(path, block)`` pairs."""
    return _QUOTED_FILE.findall(GUIDE.read_text(encoding="utf-8"))


def test_the_guide_quotes_the_agent_declaration() -> None:
    """A guide that quotes nothing would pass the fidelity check vacuously."""
    quoted = {path for path, _ in _quoted_files()}

    assert any(path.endswith("agents/weather_agent.py") for path in quoted), (
        f"the guide quotes no agent declaration; quoted paths: {sorted(quoted)}"
    )


def test_every_quoted_file_exists_in_the_shipped_example() -> None:
    """A quote of a file the example lacks teaches a project nobody ships."""
    missing = [
        path for path, _ in _quoted_files() if not (EXAMPLE_ROOT / path).exists()
    ]

    assert not missing, (
        f"the guide quotes files the shipped example does not have: {missing}"
    )


def test_every_quote_matches_the_shipped_file() -> None:
    """The quote and the file must agree, line for line."""
    offenders: list[str] = []
    for path, block in _quoted_files():
        target = EXAMPLE_ROOT / path
        if not target.exists():
            continue
        if _normalise(block) != _normalise(target.read_text(encoding="utf-8")):
            offenders.append(path)

    assert not offenders, (
        f"the guide's quotes differ from the shipped files: {offenders}. A reader "
        f"who follows the tutorial builds something the example does not contain."
    )
