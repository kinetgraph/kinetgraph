# SPDX-FileCopyrightText: 2026 kinetgraph
# SPDX-License-Identifier: Apache-2.0
"""Red tests for items 3 and 8: the normative surface must match the code.

The guide carries two ``## 6`` sections and a stale copy of the
dataclasses; the CLI guide never mentions ``knt agent validate``;
ADR-093 names a verifier method that does not exist
(``verify_bundle_derivation``), promises a ``param_map`` field that
``SagaStepConfig`` does not have, and its illustrative YAML is the
only agent definition file in the repository.

The test named ``*_illustrative_yaml_loads`` is a guard: green
today, and it turns red the moment the loader and the ADR disagree
-- which is exactly what removing the agent-level ``version`` will
cause until the ADR example is updated.

The last two tests cover the framework's intent concept: ADR-039
still claims its central symbols are implemented, and the
normative surface still presents them as live API, although the
v0.9.0 break removed both.
"""

from __future__ import annotations

import dataclasses
import re
import shlex
from dataclasses import dataclass
from pathlib import Path

import pytest

from kntgraph.agents import (
    AgentCapabilityRegistry,
    load_agent_dict,
    load_agent_yaml,
)
from kntgraph.concordos import Specification, StepContext
from kntgraph.concordos.saga import SagaStepConfig
from kntgraph.core._typing import JsonValue
from kntgraph.core.world import DomainComponent
from kntgraph.testing import AgentContractVerifier

PROJECT_ROOT = Path(__file__).resolve().parents[3]
GUIDE = PROJECT_ROOT / "docs" / "declarative_agent_modelling.md"
CLI_GUIDE = PROJECT_ROOT / "docs" / "cli_guide.md"
ADR_093 = (
    PROJECT_ROOT
    / "ADRs"
    / "ADR-093-Declarative-Agent-Loader-Definition-Implementation-Split.md"
)
ADR_069 = PROJECT_ROOT / "ADRs" / "ADR-069-Agent-Concordo-Foundation.md"
ADR_088 = (
    PROJECT_ROOT / "ADRs" / "ADR-088-Declarative-Agent-Definition-over-Concordos.md"
)
ADR_090 = (
    PROJECT_ROOT / "ADRs" / "ADR-090-Agent-External-Interface-and-Fleet-Topology.md"
)
EXAMPLES_AGENTS = PROJECT_ROOT / "examples" / "agents"

_YAML_BLOCK = re.compile(r"```yaml\n(.*?)```", re.DOTALL)

ADR_039 = PROJECT_ROOT / "ADRs" / "ADR-039-Role-rethinking-and-intentions-routing.md"

#: The symbols ADR-039 introduced and the v0.9.0 break removed.
_REMOVED_INTENT_SYMBOLS = ("IntentComponent", "IntentResolutionSystem")

#: The normative root documents, as ``tests/architecture/_collectors.py`` lists them.
_NORMATIVE_ROOT_DOCS = (
    "README.md",
    "AGENTS.md",
    "CONTRIBUTING.md",
    "GETTING_STARTED.md",
    "REFERENCE.md",
    "ROADMAP.md",
    "SECURITY.md",
)

_SRC_ROOT = PROJECT_ROOT / "src" / "kntgraph"


@dataclass(frozen=True, slots=True)
class OrderComponent(DomainComponent):
    """The component ADR-093's example registers as ``order``."""

    status: str = "draft"
    amount: float = 0.0


@dataclass(frozen=True, slots=True)
class AmountWithinLimit(Specification):
    """The guard ADR-093's example references."""

    min_amount: float
    max_amount: float

    def is_satisfied_by(self, ctx: StepContext) -> bool:
        order = ctx.get_component(OrderComponent)
        return order is not None and self.min_amount <= order.amount <= self.max_amount


@dataclass(frozen=True, slots=True)
class OrderIsFree(Specification):
    """The zero-argument spec ADR-093's example references."""

    def is_satisfied_by(self, ctx: StepContext) -> bool:
        order = ctx.get_component(OrderComponent)
        return order is not None and order.amount == 0.0


def _registry() -> AgentCapabilityRegistry:
    return (
        AgentCapabilityRegistry.default()
        .register_component("order", OrderComponent)
        .register_spec("amount_within_limit", AmountWithinLimit)
        .register_spec("order_is_free", OrderIsFree)
    )


def _src_defines(symbol: str) -> bool:
    """True when ``src/kntgraph`` defines a class or function named ``symbol``."""
    pattern = re.compile(rf"^\s*(?:class|def|async def)\s+{re.escape(symbol)}\b", re.M)
    return any(
        pattern.search(path.read_text(encoding="utf-8"))
        for path in _SRC_ROOT.rglob("*.py")
    )


def _prose(path: Path) -> str:
    """The document's prose as one line: blockquote markers and breaks removed.

    A phrase assertion must survive a paragraph being re-wrapped, so the
    markers and the line breaks are flattened before the comparison.
    """
    lines = [
        line.lstrip("> ").strip()
        for line in path.read_text(encoding="utf-8").splitlines()
    ]
    return re.sub(r"\s+", " ", " ".join(lines))


def test_guide_has_no_duplicated_section_numbers() -> None:
    """Two ``## 6`` sections mean the guide is nobody's source of truth."""
    numbers: list[str] = []
    for line in GUIDE.read_text(encoding="utf-8").splitlines():
        match = re.match(r"^##\s+(\d+)\.", line)
        if match:
            numbers.append(match.group(1))

    duplicates = sorted({number for number in numbers if numbers.count(number) > 1})
    assert not duplicates, f"duplicated section numbers in the guide: {duplicates}"


def test_cli_guide_documents_knt_agent_validate() -> None:
    """The only command that validates a definition must be documented."""
    assert "knt agent validate" in CLI_GUIDE.read_text(encoding="utf-8")


def test_adr_093_names_only_existing_verifier_methods() -> None:
    """An ADR that names a method the verifier lacks is drift, not history."""
    named = set(re.findall(r"\bverify_[a-z_]+\b", ADR_093.read_text(encoding="utf-8")))
    available = {
        name for name in dir(AgentContractVerifier) if name.startswith("verify_")
    }

    unknown = sorted(named - available)
    assert not unknown, f"ADR-093 names verifier methods that do not exist: {unknown}"


def test_adr_093_mentions_param_map_only_when_the_saga_step_has_it() -> None:
    """The YAML surface cannot promise a field ADR-091 has not landed."""
    text = ADR_093.read_text(encoding="utf-8")
    if "param_map" not in text:
        pytest.skip("ADR-093 no longer mentions param_map")

    step_fields = {field.name for field in dataclasses.fields(SagaStepConfig)}
    assert "param_map" in step_fields, (
        "ADR-093 lists param_map in the YAML surface, but SagaStepConfig has "
        "no such field (ADR-091 is still Proposed)"
    )


def test_adr_093_illustrative_yaml_loads() -> None:
    """Guard: the ADR's own example must compile through the loader."""
    yaml = pytest.importorskip("yaml")
    documents: list[dict[str, JsonValue]] = []
    for block in _YAML_BLOCK.findall(ADR_093.read_text(encoding="utf-8")):
        loaded = yaml.safe_load(block)
        if isinstance(loaded, dict) and "policy" in loaded:
            documents.append(loaded)

    assert documents, "ADR-093 no longer carries an illustrative agent definition"
    for document in documents:
        definition = load_agent_dict(document, registry=_registry())
        assert definition.name


def test_examples_agents_directory_ships_a_loadable_yaml_agent() -> None:
    """The loader needs a runnable artefact, and it must need no custom registry."""
    pytest.importorskip("yaml")
    files = sorted(EXAMPLES_AGENTS.glob("*.yaml")) + sorted(
        EXAMPLES_AGENTS.glob("*.yml")
    )

    assert files, (
        "no YAML agent definition under examples/agents/: the declarative "
        "path ships without a single runnable example"
    )
    for path in files:
        definition = load_agent_yaml(path, registry=AgentCapabilityRegistry.default())
        assert definition.name
        AgentContractVerifier.verify_definition(definition)


def test_adr_039_does_not_claim_implemented_for_removed_symbols() -> None:
    """An ADR's status is a claim about the present, not history."""
    text = ADR_039.read_text(encoding="utf-8")
    status = re.search(r"\*\*Status:\*\*\s*(.+)", text)
    assert status is not None, "ADR-039 has no Status line"

    missing = [
        symbol
        for symbol in _REMOVED_INTENT_SYMBOLS
        if symbol in text and not _src_defines(symbol)
    ]
    if not missing:
        pytest.skip("ADR-039 no longer names the removed symbols")

    assert "implemented" not in status.group(1).lower(), (
        f"ADR-039 claims {status.group(1).strip()!r} while these symbols do not "
        f"exist in src/: {missing}"
    )


def test_normative_docs_do_not_present_removed_intent_symbols() -> None:
    """The normative surface must not present a removed symbol as live API."""
    offenders: list[str] = []
    for name in _NORMATIVE_ROOT_DOCS:
        path = PROJECT_ROOT / name
        if not path.exists():
            continue
        text = path.read_text(encoding="utf-8")
        offenders.extend(
            f"{name}: {symbol}" for symbol in _REMOVED_INTENT_SYMBOLS if symbol in text
        )

    assert not offenders, (
        f"normative documents present symbols the v0.9.0 break removed: {offenders}"
    )


def test_adr_088_records_the_domain_surface_enforcement_point() -> None:
    """The declared surface's enforcement point must be recorded, not implied."""
    text = _prose(ADR_088)

    assert "enforced at derivation" in text, (
        "ADR-088 does not say where domain_types is enforced; the declaration "
        "was read by the verifier alone and nothing recorded that"
    )
    assert "read boundary" in text, (
        "ADR-088 does not record that the surface is not a read boundary, so a "
        "future reader cannot tell enforcement from a StepContext restriction"
    )


def test_adr_069_records_the_catalog_fail_fast() -> None:
    """The catalog's duplicate-name contract must match the code."""
    text = _prose(ADR_069)

    assert "DuplicateConcordoNameError" in text, (
        "ADR-069 does not name the error the catalog raises on a duplicate name"
    )
    assert "dedupes by name" not in text, (
        "ADR-069 still presents the catalog as a bag that dedupes by name"
    )


def test_adr_090_records_the_strict_topology_mode() -> None:
    """The strict mode must be recorded where the empty interface is justified."""
    text = _prose(ADR_090)

    assert "strict=True" in text, (
        "ADR-090 does not record verify_fleet(strict=True); the empty interface "
        "stays opt-in and nothing says how to require a declared one"
    )


def test_cli_guide_documents_the_strict_flag() -> None:
    """A flag the command accepts must be in the guide that documents it."""
    assert "--strict" in _prose(CLI_GUIDE)


#: A documented ``knt agent validate`` invocation, up to the end of the line.
_DOCUMENTED_VALIDATE = re.compile(r"knt agent validate [^\n`|]+")

#: The marker a documented command carries when it must fail.
_EXPECT_FAIL = "expect: fail"

#: The options that consume the argument after them.
_VALUE_OPTIONS = frozenset({"--external-event", "--registry", "--initial-state"})


def _documented_validate_commands() -> list[tuple[list[str], bool]]:
    """Every documented invocation whose target exists, with its expectation.

    The example files and the CLI guide show commands a reader is meant to
    run. A command whose target is a placeholder (``<path>``) or a directory
    this repository does not carry is documentation of a shape, not of this
    tree, so it is skipped.

    A walkthrough may document a command that fails on purpose -- that is how
    it teaches the error. The line then carries ``# expect: fail``, and the
    guard asserts the command really fails instead of passing.

    Returns:
        ``(args, expect_failure)`` pairs; ``args`` starts with ``knt``.
    """
    texts = [
        path.read_text(encoding="utf-8")
        for path in sorted(EXAMPLES_AGENTS.glob("*.yaml"))
    ]
    texts.append(CLI_GUIDE.read_text(encoding="utf-8"))

    commands: list[tuple[list[str], bool]] = []
    for text in texts:
        for line in text.splitlines():
            for match in _DOCUMENTED_VALIDATE.findall(line):
                command, _, comment = match.partition("#")
                args = shlex.split(command)
                rest = args[3:]
                index = 0
                target: str | None = None
                while index < len(rest):
                    arg = rest[index]
                    if arg in _VALUE_OPTIONS:
                        index += 2
                        continue
                    if not arg.startswith("-"):
                        target = arg
                        break
                    index += 1
                if target is not None and (PROJECT_ROOT / target).exists():
                    commands.append((args, _EXPECT_FAIL in comment))
    return commands


def test_every_documented_validate_command_passes(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A command the example or the guide documents must do what it says.

    The shipped example documents ``knt agent validate`` on itself, and the
    guide repeats it. A command marked ``# expect: fail`` must fail: the
    walkthrough teaches the error by showing it.
    """
    pytest.importorskip("typer")
    from typer.testing import CliRunner

    from kntgraph.cli.main import app

    commands = _documented_validate_commands()
    assert commands, (
        "no documented `knt agent validate` command targets a path in this "
        "repository -- the guard would pass without checking anything"
    )

    monkeypatch.chdir(PROJECT_ROOT)
    runner = CliRunner()
    for args, expect_failure in commands:
        result = runner.invoke(app, args[1:])
        rendered = " ".join(args)
        if expect_failure:
            assert result.exit_code != 0, (
                f"`{rendered}` is documented as failing but passed:\n{result.output}"
            )
        else:
            assert result.exit_code == 0, (
                f"the documented command `{rendered}` fails:\n{result.output}"
            )


#: Symbols the declarative model removed. None may survive in ``src/``.
_REMOVED_MODEL_SYMBOLS = (
    "RoleSpec",
    "AgentBundle",
    "role_event_type",
    "match_persona",
    ".bundle()",
)


def test_no_source_names_a_removed_model_symbol() -> None:
    """A removed symbol must not survive in the docstrings that teach it."""
    offenders = [
        f"{path.relative_to(PROJECT_ROOT).as_posix()}: {symbol}"
        for path in sorted(_SRC_ROOT.rglob("*.py"))
        if "__pycache__" not in path.parts
        for symbol in _REMOVED_MODEL_SYMBOLS
        if symbol in path.read_text(encoding="utf-8")
    ]

    assert not offenders, (
        f"src/ still names removed model symbols: {offenders}. A docstring that "
        f"teaches one teaches an API that no longer imports."
    )


def test_the_agents_package_docstring_teaches_the_policy() -> None:
    """The package docstring must show the model that exists."""
    text = (PROJECT_ROOT / "src" / "kntgraph" / "agents" / "__init__.py").read_text(
        encoding="utf-8"
    )

    assert "ToolPolicy" in text
    assert "persona=RoleSpec" not in text, (
        "the package docstring still builds an agent with the removed "
        "persona=RoleSpec(...)"
    )
