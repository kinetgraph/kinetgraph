# SPDX-FileCopyrightText: 2026 kinetgraph
#
# SPDX-License-Identifier: Apache-2.0
"""Architecture check — an ADR's example code must compile against the current API.

An ADR is the contract. Its fenced Python blocks are the code a reader copies,
so a block naming a symbol the model removed teaches an agent the loader
rejects. Prose may record a removal; an example may not build one.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

from tests.architecture._collectors import PROJECT_ROOT, relative

ADRS_ROOT = PROJECT_ROOT / "ADRs"

#: Symbols the declarative model removed.
_REMOVED_SYMBOLS = (
    "RoleSpec",
    "AgentBundle",
    "role_event_type",
    "match_persona",
    ".bundle()",
)

_PYTHON_BLOCK = re.compile(r"```python\n(.*?)```", re.DOTALL)


def _adr_files() -> list[Path]:
    """Every ADR in the repository."""
    return sorted(ADRS_ROOT.glob("ADR-*.md"))


@pytest.mark.parametrize("adr", _adr_files(), ids=lambda path: path.name)
def test_adr_example_code_names_no_removed_symbol(adr: Path) -> None:
    """No fenced Python block may build what the model no longer has."""
    offenders: list[str] = []
    for block in _PYTHON_BLOCK.findall(adr.read_text(encoding="utf-8")):
        for line in block.splitlines():
            for symbol in _REMOVED_SYMBOLS:
                if symbol in line:
                    offenders.append(f"{symbol}: {line.strip()[:90]!r}")

    assert not offenders, (
        f"{relative(adr)} has example code naming removed symbols: {offenders}. "
        f"The example a reader copies must build against the API as it is."
    )
