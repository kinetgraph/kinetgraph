# SPDX-FileCopyrightText: 2026 kinetgraph
# SPDX-License-Identifier: Apache-2.0
#
# /// script
# requires-python = ">=3.12"
# ///
"""
ci — kntgraph quality gates (single source of truth).

Usage:
    uv run scripts/ci.py                   # default gates (fast)
    uv run scripts/ci.py --only <step>     # run one step only
    uv run scripts/ci.py --only integration # opt-in: real Redis/FalkorDB/LLM
    uv run scripts/ci.py --only mutation    # opt-in: mutmut (~tens of minutes)
    uv run scripts/ci.py --only stress      # opt-in: long-running concurrency probes
    uv run scripts/ci.py --baseline        # generate complexity baseline
    uv run scripts/ci.py --update-baseline # regenerate baseline after refactor
    uv run scripts/ci.py --verbose         # show offenders on failure

The default run is the fast pre-commit / pre-merge gate.
It excludes three gates because their runtime cost is
incompatible with a quick loop:

  - ``integration``: needs real Redis + FalkorDB + LLM
    containers; ~minutes.
  - ``mutation``: walks the surviving ``mutmut`` mutants;
    ~tens of minutes.
  - ``stress``: long-running concurrency probes (the
    suite under ``tests/stress/``); ~minutes.

Operators run those three explicitly when they need them --
they are not blocking the canonical gate. The opt-in gate
still owns the test files; the gate is just excluded from
the default flow.

The full set of steps (including the three opt-in gates)
is in ``ALL_STEPS``; ``DEFAULT_STEPS`` is the subset the
canonical run executes. ``--only <name>`` accepts any name
in either set.

Steps (default order — ``DEFAULT_STEPS``):
    syntax       py_compile on src/**/*.py + tests/**/*.py
    design       architectural fitness gate (ADR-089)
    architecture architectural harness checks (tests/architecture/)
    lint         ruff check on src/
    format       ruff format --check (zero diffs required)
    complexity   radon cc/mi hard gates + regression vs .radon-baseline.json
    reuse        REUSE 3.3 license compliance (480+ files)
    pyright      static type check
    tests        pytest unit tests
    reliability  branch coverage on stream + runner + security
    verticals    branch coverage on agents + api + cli + events + knowledge + memory
    bandit       security scan
    audit        pip-audit CVE scan

Opt-in steps (run explicitly via ``--only <name>``):
    integration  framework integration tests (real Redis/FalkorDB/LLM)
    mutation     mutmut against the focused scope
    stress       long-running concurrency probes (no tests today)

The complexity gate (ADR-019):
    CC ≤ 10 (radon grade B) per block — hard fail without baseline
    MI ≥ 20 (radon grade A) per file  — hard fail without baseline
    No regression vs .radon-baseline.json — hard fail with baseline
"""

from __future__ import annotations

import argparse
import json
import shutil
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
BASELINE_PATH = ROOT / ".radon-baseline.json"
PYRIGHT_BASELINE_PATH = ROOT / ".pyright-baseline.json"

KNT_KNITGRAPH_SRC = ROOT / "src" / "kntgraph"
KNT_KNITGRAPH_TESTS = ROOT / "tests"


@dataclass
class Step:
    name: str
    cmd: tuple[str, ...]

    def run(self, *, capture: bool = True) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            " ".join(self.cmd),
            shell=True,
            cwd=ROOT,
            check=False,
            capture_output=capture,
            text=True,
        )


def _resolve(cmd_name: str) -> str:
    """Return the path to an executable, falling back to
    ``uv run`` for project deps. Raises if not found."""
    direct = shutil.which(cmd_name)
    if direct:
        return direct
    return cmd_name  # let uv resolve it


def step_syntax() -> Step:
    files: list[str] = []
    for sub in (KNT_KNITGRAPH_SRC, KNT_KNITGRAPH_TESTS):
        for p in sub.rglob("*.py"):
            files.append(str(p))
    return Step(
        "syntax (py_compile)",
        (
            "uv",
            "run",
            "python",
            "-m",
            "py_compile",
            *files,
        ),
    )


def step_design() -> Step:
    """ADR-089: Architectural fitness functions and boundary enforcement."""
    return Step(
        "design (ADR-089)",
        (
            "uv",
            "run",
            "python",
            "scripts/design_gate.py",
        ),
    )


def step_architecture() -> Step:
    """The architectural harness checks (``tests/architecture/``).

    These assert the invariants that the skills state in prose: a
    plan's Definition of Done is verifiable, the normative surface
    has no broken reference, the inventoried debt does not grow, and
    every check is registered in the harness skill.

    The step runs **before** the unit tests on purpose. The checks
    are filesystem-and-AST only — they import no framework module —
    so they finish in well under a second and fail far earlier than
    a broken unit test would.

    See ``.agents/skills/kntgraph-harness/SKILL.md``.
    """
    return Step(
        "architecture (harness checks)",
        (
            "uv",
            "run",
            "pytest",
            "tests/architecture/",
            "-q",
        ),
    )


def step_lint() -> Step:
    """Lint ``src/`` and ``tests/`` with the project's rule set.

    The rules come from ``pyproject.toml`` → ``[tool.ruff.lint]
    select`` (E, F, W, I, UP, B, A, C4, SIM) — NOT from a
    ``--select`` flag here. Declaring them in one place is what
    keeps an editor's ``ruff check`` and this gate in agreement;
    they drifted apart once, and the gate reported "lint green"
    while the documented rules went unenforced.
    """
    return Step(
        "lint (ruff)",
        (
            "uv",
            "run",
            "ruff",
            "check",
            "src/",
            "tests/",
        ),
    )


def step_format() -> Step:
    return Step(
        "format (ruff format --check)",
        (
            "uv",
            "run",
            "ruff",
            "format",
            "--check",
            "src/",
            "tests/",
            "scripts/",
        ),
    )


def step_reuse() -> Step:
    """REUSE 3.3 license compliance check.

    The ``reuse`` tool is a dev-time install (not a
    runtime dep of the framework). We invoke it
    via ``uv run --with reuse`` to keep the project
    pyproject lean.

    Note: ``reuse lint`` does not honour the
    process cwd unless ``--root`` is given. We pass
    ``--root .`` (the Step already runs in
    ``$ROOT`` = the kntgraph/ root) so the tool
    only scans the kntgraph/ tree, not the parent
    monorepo.

    This step runs **after** the tests step
    (ADR-051 §2.7) so the
    ``tests/scripts/conftest.py`` fixture has
    written ``.license`` sidecars for every
    ``__pycache__/*.pyc`` pytest generated. REUSE
    3.3's SPDX-expression parser cannot match
    ``**/__pycache__/**`` via a glob annotation;
    the sidecar is the project-standard workaround
    (the project deliberately does not run a
    sidecar generator as a pre-step; the test
    fixture is the source of truth).
    """
    return Step(
        "license (REUSE 3.3)",
        (
            "uv",
            "run",
            "--with",
            "reuse",
            "reuse",
            "--root",
            ".",
            "lint",
        ),
    )


def step_pyright() -> Step:
    """Static type check. Reports errors to stdout
    (JSON); the step fails if there are any errors
    in the ``errorCount`` summary.

    The baseline + regression policy lives in the
    monorepo's `scripts/ci.py`; the standalone
    kntgraph gate uses a strict (no baseline) policy
    until the project stabilises. New contributors
    should fix pyright errors before opening a PR.
    """
    return Step(
        "type-check (pyright)",
        (
            "uv",
            "run",
            "pyright",
            "src/kntgraph/",
        ),
    )


def step_tests() -> Step:
    return Step(
        "unit tests (pytest)",
        (
            "uv",
            "run",
            "pytest",
            "tests/unit/",
            "tests/agents/unit/",
            "tests/scripts/",
            "-q",
        ),
    )


def step_integration() -> Step:
    """Framework integration tests against real Redis / FalkorDB / LLM.

    Deliberately runs WITHOUT the ``--cov`` flags: integration
    coverage is not part of the reliability gate's measurement
    (the unit suite is the floor for branch coverage and any
    future MC/DC work). The step is opt-in via ``--only
    integration``; the main gate (``uv run scripts/ci.py``)
    still runs only ``step_tests``.

    Requires real infrastructure. With ``KNT_REDIS_FAKE=1`` the
    suite will exit 5 ("no tests ran") and the step is
    tolerated by ``_run_step`` (same pattern as the unit
    suite's exit-5 case for optional-dependency skips).
    """
    return Step(
        "framework integration tests (Redis + FalkorDB + LLM)",
        (
            "uv",
            "run",
            "pytest",
            "tests/integration/test_dlq.py",
            "tests/integration/test_event_log.py",
            "tests/integration/test_reactive_dispatcher.py",
            "tests/integration/test_runner.py",
            "tests/integration/runner/test_system_triggers_e2e.py",
            "tests/integration/runner/test_saga_timeout_e2e.py",
            "-q",
        ),
    )


def step_mutation() -> Step:
    """Mutação testing (ADR-NNN: mutmut 3.x).

    Runs ``mutmut run`` over the focused scope
    (``src/kntgraph/runner/_dlq_writer.py``,
    ``src/kntgraph/runner/_metrics.py``,
    ``src/kntgraph/runner/metrics/prometheus.py``,
    ``src/kntgraph/runner/tool_call_ttl_sweeper.py``,
    ``src/kntgraph/events/dlq/values.py`` -- the 5 files
    touched in the recent audit + TDD work). The
    ``[tool.mutmut] only_mutate`` list in ``pyproject.toml``
    is the source of truth for the scope.

    Like ``step_integration`` and ``step_stress``, this is
    **opt-in via ``--only mutation``** because:
      - the focused scope has ~276 mutants and a full run
        against the entire test suite takes hours (each
        mutant runs the full collection under that mutant's
        diff);
      - the production gate runs the unit + integration
        suites; mutmut is for periodic mutation-driven
        refinement (not a per-PR check).

    The step does NOT fail the gate on surviving mutants.
    Mutmut's job is to highlight tests that do not catch
    behavioural changes -- survivors are diagnostics, not
    failures. The badge output (``mutmut badge``) is the
    actionable artefact; pair with the mutation score
    in the README (or shield badge) for a continuous
    quality signal.

    Tolerance:
      - ``mutmut run`` returns non-zero on surviving
        mutants; the step captures this but does not add
        to the failed list (a long mutmut run can leave
        some ``not checked`` mutants when interrupted; the
        next ``mutmut run`` resumes from cache).
      - The step writes ``mutants/`` to disk (mutmut's
        workdir). The ``mutants/`` directory is in
        ``.gitignore``.
    """
    return Step(
        "mutation (mutmut on the focused scope)",
        (
            "uv",
            "run",
            "python",
            "-m",
            "mutmut",
            "run",
        ),
    )


def step_stress() -> Step:
    """Stress tests for the dispatcher/worker pipeline.

    Runs the ``tests/stress/`` suite, which exercises the
    ``ReactiveDispatcher`` + ``WorkerManager`` under
    concurrent load (5 agents, 3 tools, 5 seconds). Like
    ``step_integration``, this is opt-in via
    ``--only stress``; the main gate does not run stress
    by default because:

      - it requires a real Redis on ``localhost:6379``
        (``fakeredis`` has known bugs in ``xreadgroup`` under
        concurrency);
      - it spawns a ``ProcessPoolExecutor`` and runs for
        ~15 seconds wall clock;
      - the assertions are not flaky-on-purpose but the
        timing-sensitive ones (5-second drain) need a
        non-virtualised CPU.

    The stress suite is also tolerant of an unavailable
    Redis: ``pytest.skip`` is the right exit, not a
    failure. ``_run_step`` already tolerates the
    "no tests ran" exit 5 case.
    """
    return Step(
        "stress tests (Redis + ProcessPoolExecutor)",
        (
            "uv",
            "run",
            "pytest",
            "tests/stress/",
            "-q",
        ),
    )


def step_bandit() -> Step:
    return Step(
        "security (bandit)",
        (
            "uv",
            "run",
            "bandit",
            "-r",
            "src/",
            "-q",
            "--severity-level",
            "medium",
        ),
    )


def step_check_version() -> Step:
    """ADR-051: assert the installed
    ``kntgraph.__version__`` is at or past the
    latest git tag.

    The script fails when the install is older
    than the latest tag (the "stale install"
    case). The script accepts the ``devN+g<sha>``
    form as "in sync" (the working tree is
    correctly ahead of the tag, and the suffix
    proves the install was rebuilt after the
    commits).

    Runs after the Python environment is set up
    (so ``_version.py`` exists) and before the
    test step (so a drift does not cause a
    misleading test failure).

    See ``scripts/check_version.py``.
    """
    return Step(
        "check_version (ADR-051)",
        (
            "uv",
            "run",
            "python",
            "scripts/check_version.py",
        ),
    )


def step_bump_dry_run() -> Step:
    """ADR-051: assert the bump-version logic is
    sane by computing (but not creating) the
    next major tag.

    The script prints the current and next
    versions and exits 0 without touching the
    git history. CI's only job is to assert
    ``current: X.Y.Z`` and ``next:    A.B.C`` are
    well-formed; a deeper assertion is the
    unit test suite (``tests/scripts/test_bump_version.py``).

    Runs after ``check_version`` so the version
    is known to be in sync with the tag (the
    bump reads the same tag).
    """
    return Step(
        "bump-dry-run (ADR-051)",
        (
            "uv",
            "run",
            "python",
            "scripts/bump_version.py",
            "--level",
            "major",
            "--dry-run",
        ),
    )


def step_audit() -> Step:
    """Run ``pip-audit`` against the resolved dep
    tree. Uses ``uv export`` to materialise a
    ``requirements.txt`` (without workspace members)
    and then ``pip-audit --strict`` to fail on any
    known CVE in the pinned versions.
    """
    return Step(
        "audit (pip-audit)",
        (
            "bash",
            "-c",
            (
                "set -e; "
                "uv export --format requirements-txt --no-hashes "
                "--no-emit-workspace > /tmp/kntgraph-reqs.txt; "
                "uv run pip-audit --strict -r /tmp/kntgraph-reqs.txt "
                "--vulnerability-service osv"
            ),
        ),
    )


def _run_radon_cc() -> dict[str, Any]:
    result = subprocess.run(
        (
            "uv",
            "run",
            "radon",
            "cc",
            str(KNT_KNITGRAPH_SRC),
            "-s",
            "-a",
            "-j",
        ),
        cwd=ROOT,
        check=False,
        capture_output=True,
        text=True,
    )
    if result.returncode not in (0, 1):
        print(result.stderr, file=sys.stderr)
        raise RuntimeError(f"radon cc failed: exit {result.returncode}")
    return json.loads(result.stdout or "{}")


def _run_radon_mi() -> dict[str, Any]:
    result = subprocess.run(
        (
            "uv",
            "run",
            "radon",
            "mi",
            str(KNT_KNITGRAPH_SRC),
            "-s",
            "-j",
        ),
        cwd=ROOT,
        check=False,
        capture_output=True,
        text=True,
    )
    if result.returncode not in (0, 1):
        raise RuntimeError(f"radon mi failed: exit {result.returncode}")
    return json.loads(result.stdout or "{}")


def _relpath(filepath: str) -> str:
    """Make ``filepath`` relative to ``ROOT`` so the baseline
    is portable across machines (developer laptop vs CI
    runner with a different absolute checkout path).

    Falls back to the original path when it is not under
    ``ROOT`` (e.g. third-party radon output that landed
    outside the repo). The fallback keeps the snapshot
    usable without crashing the gate.
    """
    try:
        return str(Path(filepath).resolve().relative_to(ROOT))
    except ValueError:
        return filepath


def _cc_snapshot(cc_data: dict[str, Any]) -> dict[str, dict[str, Any]]:
    flat: dict[str, dict[str, Any]] = {}
    for filepath, blocks in cc_data.items():
        rel = _relpath(filepath)
        for block in blocks:
            key = f"{rel}:{block['type']}:{block['name']}"
            flat[key] = {
                "complexity": block["complexity"],
                "rank": block["rank"],
                "lineno": block["lineno"],
            }
    return flat


def _mi_snapshot(mi_data: dict[str, Any]) -> dict[str, dict[str, Any]]:
    return {
        _relpath(filepath): {"mi": float(info["mi"]), "rank": info["rank"]}
        for filepath, info in mi_data.items()
    }


def cmd_baseline() -> int:
    print(">>> Generating radon baseline...")
    cc = _run_radon_cc()
    mi = _run_radon_mi()
    snapshot = {
        "cc": _cc_snapshot(cc),
        "mi": _mi_snapshot(mi),
    }
    BASELINE_PATH.write_text(json.dumps(snapshot, indent=2, sort_keys=True))
    cc_offenders = sum(1 for v in snapshot["cc"].values() if v["complexity"] > 10)
    mi_offenders = sum(1 for v in snapshot["mi"].values() if v["mi"] < 20)
    print(f"Baseline written: {BASELINE_PATH}")
    print(f"  Tracked: {len(snapshot['cc'])} CC blocks, {len(snapshot['mi'])} files")
    print(f"  CC offenders: {cc_offenders}, MI offenders: {mi_offenders}")
    return 0


def gate_complexity(verbose: bool = False) -> bool:
    """Radon CC + MI gate with regression detection.

    Policy:
      - Without a baseline: hard fail on CC > 10 or MI < 20.
      - With a baseline: hard fail only on regression
        (CC up, MI down). Pre-existing offenders are
        tolerated under the "baseline + regression"
        policy (AGENTS.md §11.3).
    """
    print("\n>>> complexity (radon cc/mi)")
    cc = _run_radon_cc()
    mi = _run_radon_mi()
    cc_snap = _cc_snapshot(cc)
    mi_snap = _mi_snapshot(mi)

    offenders_cc = {k: v for k, v in cc_snap.items() if v["complexity"] > 10}
    offenders_mi = {k: v for k, v in mi_snap.items() if v["mi"] < 20}

    has_baseline = BASELINE_PATH.exists()
    regressions: list[str] = []

    if has_baseline:
        baseline = json.loads(BASELINE_PATH.read_text())
        base_cc = baseline.get("cc", {})
        base_mi = baseline.get("mi", {})

        # CC regression: any block that grew, OR a
        # NEW block that landed above the threshold.
        # The previous implementation only flagged
        # ``cur > base`` for keys present in the
        # baseline; blocks added by a new refactor
        # silently passed the gate even when they
        # were over CC=10. The fix is explicit: a
        # block with no baseline entry and CC > 10
        # is a regression (the operator introduced
        # new debt without updating the baseline).
        # A block with no baseline entry and CC <= 10
        # is fine (a new function under the ceiling
        # does not need to be added to the baseline).
        for key, cur in cc_snap.items():
            base = base_cc.get(key)
            if base is None:
                if cur["complexity"] > 10:
                    regressions.append(
                        f"CC new offender: {key} = {cur['complexity']} "
                        f"(no baseline entry; CC > 10 requires a "
                        f"refactor before merging)"
                    )
                continue
            if cur["complexity"] > base["complexity"]:
                regressions.append(
                    f"CC grew for {key}: {base['complexity']} -> {cur['complexity']}"
                )

        # MI regression: any file that dropped.
        for key, cur in mi_snap.items():
            base = base_mi.get(key)
            if base and cur["mi"] < base["mi"]:
                regressions.append(f"MI down {key}: {base['mi']} -> {cur['mi']}")

    print(
        f"CC offenders: {len(offenders_cc)} "
        f"(baseline: {len(offenders_cc) if not has_baseline else 'see .radon-baseline.json'}, "
        f"delta: {'n/a' if not has_baseline else len(regressions)})"
    )

    if not has_baseline:
        if offenders_cc or offenders_mi:
            print(
                f"  Hard fail: {len(offenders_cc)} CC > 10, "
                f"{len(offenders_mi)} MI < 20. "
                f"Run `uv run scripts/ci.py --update-baseline` "
                f"to freeze the current state."
            )
            if verbose:
                for k, v in list(offenders_cc.items())[:10]:
                    print(f"    CC {v['complexity']:>3} {k}")
                for k, v in list(offenders_mi.items())[:10]:
                    print(f"    MI {v['mi']:>5.1f} {k}")
        else:
            print("  All CC ≤ 10 and MI ≥ 20 — clean.")
        return not (offenders_cc or offenders_mi)

    if regressions:
        print(f"\nRegression gate failed: {len(regressions)} occurrence(s)")
        for r in regressions:
            print(f"  {r}")
        return False
    return True


# ---------------------------------------------------------------------------
# Step orchestration
# ---------------------------------------------------------------------------


ALL_STEPS: dict[str, Step] = {
    "syntax": step_syntax(),
    "design": step_design(),
    "architecture": step_architecture(),
    "lint": step_lint(),
    "format": step_format(),
    "complexity": Step(
        "complexity (radon cc/mi)", ("_inline_gate_complexity_",)
    ),  # placeholder
    "pyright": Step("type-check (pyright)", ("_inline_gate_pyright_",)),  # placeholder
    "check_version": step_check_version(),
    "bump_dry_run": step_bump_dry_run(),
    "tests": step_tests(),
    "integration": step_integration(),
    "stress": step_stress(),
    "mutation": step_mutation(),
    "reliability": Step(
        "reliability (branch coverage on stream + runner + security)",
        ("_inline_gate_reliability_",),
    ),  # placeholder
    "verticals": Step(
        "verticals (branch coverage on agents + api + cli + events + knowledge + memory)",
        ("_inline_gate_verticals_",),
    ),  # placeholder
    # REUSE runs **after** tests so the
    # ``tests/scripts/conftest.py`` fixture has had
    # a chance to write ``.license`` sidecars for
    # the ``__pycache__/*.pyc`` files pytest
    # generates. (REUSE 3.3's SPDX-expression
    # parser cannot match ``**/__pycache__/**`` via
    # a glob annotation; the sidecar is the
    # project-standard workaround.)
    "reuse": step_reuse(),
    "bandit": step_bandit(),
    "audit": step_audit(),
}


# Steps that run by default (``uv run scripts/ci.py`` with
# no flags). Two gates are **opt-in** because their runtime
# cost is incompatible with a fast pre-commit / pre-merge
# gate:
#
#   - ``integration``: needs real Redis + FalkorDB + LLM
#     containers (run via ``docker compose up``); ~minutes.
#   - ``mutation``: runs ``mutmut`` against a focused scope
#     and walks the surviving mutants; ~tens of minutes.
#
# Operators run these two separately:
#
#   uv run scripts/ci.py --only integration
#   uv run scripts/ci.py --only mutation
#
# ``--only`` accepts any name in ``ALL_STEPS``; the
# distinction is purely about the **default** run.
DEFAULT_STEPS: tuple[str, ...] = tuple(
    name for name in ALL_STEPS if name not in ("integration", "mutation", "stress")
)


def _run_step(step: Step, failed: list[str], *, capture: bool = True) -> str:
    """Run a step. Any non-zero exit adds the step to
    the failed list — there is no best-effort mode.
    When ``capture=True`` (default), the step's
    stdout/stderr are suppressed on success and
    printed on failure. When ``capture=False``, all
    output is streamed live.

    The ``tests`` step has one exception: ``pytest``
    returns exit code 5 ("no tests ran") when a
    ``collect_ignore_glob`` skip filter excluded
    every test in a directory. The skip is a known
    case (the optional-dependency test directory
    pattern: e.g. ``tests/unit/cli`` is skipped when
    the ``[cli]`` extra is not installed). Without
    the tolerance, a missing optional dep would
    fail the gate even though the skip is by design.
    """
    r = step.run(capture=capture)
    if r.returncode == 0:
        return r.stdout or ""
    # Tolerated skip: ``pytest`` exit 5 + "no tests
    # ran" in the output. The check is on the
    # combined output (stdout + stderr) so a CI run
    # with ``--capture=no`` (which mixes them) does
    # not bypass the gate.
    if (
        step.name == "unit tests (pytest)"
        and r.returncode == 5
        and "no tests ran" in (r.stdout or "") + (r.stderr or "")
    ):
        print(
            "  >>> tolerated: pytest exit 5 ('no tests ran') — "
            "the suite is empty because the optional-dependency "
            "conftest skip fired. Re-run with `uv sync --extra cli` "
            "to enable the CLI tests."
        )
        return r.stdout or ""
    # The stress step is opt-in and tolerant of an
    # unavailable Redis: the conftest ``pytest.skip``s
    # every test in that case, so the suite reports
    # "no tests ran" and exits 5. Same pattern as the
    # unit suite above.
    if (
        step.name == "stress tests (Redis + ProcessPoolExecutor)"
        and r.returncode == 5
        and "no tests ran" in (r.stdout or "") + (r.stderr or "")
    ):
        print(
            "  >>> tolerated: pytest exit 5 ('no tests ran') — "
            "Redis is not reachable on localhost:6379. "
            "The stress suite is skipped on this environment."
        )
        return r.stdout or ""

    # The mutation step is diagnostic, not a pass/fail
    # gate. mutmut returns non-zero when there are
    # surviving mutants (or not-checked mutants from an
    # interrupted previous run). We log the summary so
    # the operator can act on it, but we do NOT add to the
    # failed list -- a run that shows new survivors is
    # actionable information, not a release blocker. To
    # turn survivors into failures once the team commits
    # to keeping the mutation score at or near 100%, gate
    # here on ``r.returncode != 0``.
    if step.name == "mutation (mutmut on the focused scope)":
        summary = (r.stdout or "")[-2000:] + (r.stderr or "")[-2000:]
        print(
            "  >>> tolerated: mutmut returned "
            f"exit code {r.returncode}. Inspect with "
            "`uv run python -m mutmut results` and "
            "`uv run python -m mutmut browse`. Tail of "
            f"output:\n{summary}"
        )
        return r.stdout or ""

    failed.append(step.name)
    if r.stdout:
        print(r.stdout)
    if r.stderr:
        print(r.stderr, file=sys.stderr)
    return r.stdout or ""


def gate_pyright() -> bool:
    """Pyright type-check gate with regression detection.

    Mirrors ``gate_complexity``:
      - Without a baseline: hard fail on any error.
      - With a baseline: hard fail only on regression
        (new errors vs the baseline). Pre-existing
        debt is tolerated until a refactor lowers it.

    Generate the baseline with
    ``uv run scripts/ci.py --update-pyright-baseline``.
    """
    print("\n>>> type-check (pyright)")
    result = subprocess.run(
        (
            "uv",
            "run",
            "pyright",
            "src/kntgraph/",
            "--outputjson",
        ),
        cwd=ROOT,
        check=False,
        capture_output=True,
        text=True,
    )
    try:
        data = json.loads(result.stdout or "{}")
    except json.JSONDecodeError as e:
        raise RuntimeError(f"pyright output not valid JSON: {e}") from e

    by_rule, _by_file = _pyright_snapshot(data)
    total = sum(by_rule.values())
    has_baseline = PYRIGHT_BASELINE_PATH.exists()

    if not has_baseline:
        print(
            f"\nNo pyright baseline found — {total} errors. "
            f"Run `uv run scripts/ci.py --update-pyright-baseline` "
            f"to freeze the current state."
        )
        return total == 0

    baseline = json.loads(PYRIGHT_BASELINE_PATH.read_text())
    baseline_total = baseline["total_errors"]
    delta = total - baseline_total

    print(f"\nPyright errors: {total} (baseline: {baseline_total}, delta: {delta:+d})")
    if delta > 0:
        for rule in sorted(set(by_rule) | set(baseline["by_rule"])):
            cur = by_rule.get(rule, 0)
            prev = baseline["by_rule"].get(rule, 0)
            if cur != prev:
                print(f"  {rule}: {prev} -> {cur} ({cur - prev:+d})")
        print(f"\nRegression: {delta} new error(s). Fix before lowering the baseline.")
        return False
    return True


def _pyright_snapshot(
    data: dict[str, Any],
) -> tuple[dict[str, int], dict[str, list[dict[str, Any]]]]:
    diag = [
        d for d in data.get("generalDiagnostics", []) if d.get("severity") == "error"
    ]
    by_rule: dict[str, int] = {}
    by_file: dict[str, list[dict[str, Any]]] = {}
    for d in diag:
        rule = d.get("rule", "unknown")
        fp = d.get("file", "")
        if str(ROOT) + "/" in fp:
            fp = fp.split(str(ROOT) + "/", 1)[1]
        by_rule[rule] = by_rule.get(rule, 0) + 1
        by_file.setdefault(fp, []).append(
            {
                "line": d["range"]["start"]["line"],
                "col": d["range"]["start"]["character"],
                "rule": rule,
                "message": d.get("message", "")[:200],
            }
        )
    return by_rule, by_file


def gate_reliability() -> bool:
    """Branch-coverage gate on the safety-critical paths.

    Delegates to ``scripts/reliability_gate.py`` which owns the
    baseline compare logic. The subprocess contract:

        exit 0 — pass
        exit 1 — regression vs ``.reliability-baseline.json``
        exit 2 — hard fail (no baseline and < 100% coverage)
        exit 3 — no target tests ran (tolerated, like the
                 ``tests`` step's pytest-exit-5 case)
    """
    print("\n>>> reliability (branch coverage)")
    r = subprocess.run(
        ("uv", "run", "python", "scripts/reliability_gate.py"),
        cwd=ROOT,
        check=False,
    )
    if r.returncode == 3:
        print("  >>> tolerated: no target tests ran; gate is advisory.")
        return True
    return r.returncode == 0


def gate_verticals() -> bool:
    """Branch-coverage gate on the vertical packages.

    Parallel to ``gate_reliability``: same subprocess contract
    (exit 0/1/2/3), different scope (verticals, not framework
    safety-critical paths), different baseline file
    (``.verticals-baseline.json``). A failure here is a
    domain-quality signal belonging to the vertical owner,
    not a framework MC/DC signal.
    """
    print("\n>>> verticals (branch coverage)")
    r = subprocess.run(
        ("uv", "run", "python", "scripts/verticals_gate.py"),
        cwd=ROOT,
        check=False,
    )
    if r.returncode == 3:
        print("  >>> tolerated: no target tests ran; gate is advisory.")
        return True
    return r.returncode == 0


def main() -> int:
    parser = argparse.ArgumentParser(description="kntgraph quality gates")
    parser.add_argument(
        "--baseline", action="store_true", help="Generate complexity baseline"
    )
    parser.add_argument(
        "--update-baseline",
        action="store_true",
        help="Update complexity baseline after intentional refactor",
    )
    parser.add_argument(
        "--update-pyright-baseline",
        action="store_true",
        help="Update pyright baseline (run scripts/update_pyright_baseline.py)",
    )
    parser.add_argument(
        "--update-reliability-baseline",
        action="store_true",
        help="Regenerate .reliability-baseline.json (branch coverage snapshot)",
    )
    parser.add_argument(
        "--update-verticals-baseline",
        action="store_true",
        help="Regenerate .verticals-baseline.json (branch coverage snapshot)",
    )
    parser.add_argument(
        "--only",
        choices=list(ALL_STEPS.keys()),
        help="Run one step only (skips all others)",
    )
    parser.add_argument(
        "--verbose",
        action="store_true",
        help="Stream each step's output live (default: silent on success)",
    )
    args = parser.parse_args()

    if args.update_pyright_baseline:
        return subprocess.call(
            ["uv", "run", "python", "scripts/update_pyright_baseline.py"],
            cwd=ROOT,
        )
    if args.update_reliability_baseline:
        return subprocess.call(
            ["uv", "run", "python", "scripts/reliability_gate.py", "--update"],
            cwd=ROOT,
        )
    if args.update_verticals_baseline:
        return subprocess.call(
            ["uv", "run", "python", "scripts/verticals_gate.py", "--update"],
            cwd=ROOT,
        )
    if args.baseline or args.update_baseline:
        return cmd_baseline()

    selected = [args.only] if args.only else list(DEFAULT_STEPS)
    failed: list[str] = []
    capture = not args.verbose

    for name in selected:
        if name == "complexity":
            print(f"\n>>> {name}")
            if not gate_complexity(verbose=args.verbose):
                failed.append("complexity")
            continue
        if name == "pyright":
            if not gate_pyright():
                failed.append("pyright")
            continue
        if name == "reliability":
            if not gate_reliability():
                failed.append("reliability")
            continue
        if name == "verticals":
            if not gate_verticals():
                failed.append("verticals")
            continue
        print(f"\n>>> {name}")
        step = ALL_STEPS[name]
        _run_step(step, failed, capture=capture)

    print()
    if failed:
        print(f"FAILED: {', '.join(failed)}")
        return 1
    print("All gates passed")
    return 0


if __name__ == "__main__":
    sys.exit(main())
