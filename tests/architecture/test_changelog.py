# SPDX-FileCopyrightText: 2026 kinetgraph
#
# SPDX-License-Identifier: Apache-2.0
"""Architecture check — the CHANGELOG's ``[Unreleased]`` block must be a record.

A changelog that repeats a section heading, or that describes the current API
with a symbol the model no longer has, is not a record of what happened: it is
a draft nobody can migrate from.
"""

from __future__ import annotations

import re

from tests.architecture._collectors import PROJECT_ROOT

CHANGELOG = PROJECT_ROOT / "CHANGELOG.md"

#: The block that describes what has not shipped yet.
_UNRELEASED = re.compile(r"^## \[Unreleased\]$(.*?)^## \[", re.MULTILINE | re.DOTALL)

#: Symbols the declarative model removed. An ``Added`` entry describes the API
#: as it is, so naming one of them teaches a lie. ``Changed`` and ``Removed``
#: may name them: that is what those sections record.
_REMOVED_SYMBOLS = (
    "RoleSpec",
    "AgentBundle",
    "role_event_type",
    "match_persona",
    ".bundle()",
)


def _unreleased() -> str:
    """The ``[Unreleased]`` block's body.

    Returns:
        The text between the ``[Unreleased]`` heading and the next version.
    """
    match = _UNRELEASED.search(CHANGELOG.read_text(encoding="utf-8"))
    assert match is not None, "CHANGELOG.md has no [Unreleased] block"
    return match.group(1)


def _section(block: str, heading: str) -> str:
    """The body of one ``### `` section of the block.

    Args:
        block: The ``[Unreleased]`` body.
        heading: The section heading, without the hashes.

    Returns:
        The section's text, or an empty string when it is absent.
    """
    pattern = re.compile(
        rf"^### {re.escape(heading)}$(.*?)(?=^### |\Z)", re.MULTILINE | re.DOTALL
    )
    match = pattern.search(block)
    return match.group(1) if match else ""


def test_unreleased_has_one_section_per_kind() -> None:
    """Two ``### Removed`` headings under one version is a draft, not a record."""
    headings = re.findall(r"^### (.+)$", _unreleased(), re.MULTILINE)

    duplicates = sorted(
        {heading for heading in headings if headings.count(heading) > 1}
    )
    assert not duplicates, (
        f"[Unreleased] repeats section headings: {duplicates}. A reader scanning "
        f"for removals finds the first and misses the second."
    )


def test_added_entries_name_no_removed_symbol() -> None:
    """An ``Added`` entry describes the API as it is now."""
    offenders: list[str] = []
    for line in _section(_unreleased(), "Added").splitlines():
        for symbol in _REMOVED_SYMBOLS:
            if symbol in line:
                offenders.append(f"{symbol}: {line.strip()[:90]!r}")

    assert not offenders, (
        f"[Unreleased] ### Added names symbols the model removed: {offenders}. "
        f"Renamed or deleted symbols belong under ### Changed or ### Removed."
    )


def test_unreleased_does_not_claim_the_removed_agent_version() -> None:
    """The agent-level ``version`` is gone; no entry may scaffold it back."""
    block = _unreleased()

    assert 'version="1.0"' not in block, (
        '[Unreleased] claims the agent template scaffolds version="1.0", but '
        "AgentDefinition has no version field and the loader rejects a "
        "top-level one."
    )
