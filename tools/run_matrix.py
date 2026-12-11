"""Cross-OS 4-tier verification matrix orchestrator for Dokkan-Scouter.

Supports four execution granularities:
- fast:    Ruff lint/format, Pyright, fast in-memory tests (SLA < 20.0s)
- pr:      fast + solver benchmark + packaging smoke check (SLA < 25.0s)
- release: pr + CI invariant tests + slow E2E tests (SLA < 60.0s)
- soak:    slow E2E & fuzz/soak tests (no strict SLA)
"""

from __future__ import annotations

import argparse
import os
import shutil
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path

type TierName = str


@dataclass(frozen=True)
class MatrixStep:
    """A single command step in a verification tier."""

    name: str
    command: list[str]
    env_overrides: dict[str, str] | None = None


@dataclass(frozen=True)
class StepResult:
    """Execution result for a single MatrixStep."""

    name: str
    passed: bool
    duration_s: float
    returncode: int


TIER_SLAS: dict[TierName, float | None] = {
    "fast": 20.0,
    "pr": 25.0,
    "release": 60.0,
    "soak": None,
}

CI_TIER_SLAS: dict[TierName, float | None] = {
    "fast": 60.0,
    "pr": 90.0,
    "release": 180.0,
    "soak": None,
}


def get_sla_for_tier(tier: TierName) -> float | None:
    """Return the SLA budget (seconds) for a tier, relaxed on shared CI runners."""
    table = CI_TIER_SLAS if os.environ.get("CI") else TIER_SLAS
    return table[tier]


_THREAD_GUARDS: dict[str, str] = {
    "OMP_NUM_THREADS": "1",
    "OPENBLAS_NUM_THREADS": "1",
    "MKL_NUM_THREADS": "1",
}


def resolve_tool_command(tool: str, *args: str) -> list[str]:
    """Resolve a tool executable from the active venv, PATH, or fallback to `uv run`."""
    if tool == "python" and sys.executable:
        return [sys.executable, *args]

    venv_dir = Path(sys.executable).parent
    candidates = (
        [venv_dir / f"{tool}.exe", venv_dir / tool]
        if sys.platform == "win32"
        else [venv_dir / tool]
    )
    for candidate in candidates:
        if candidate.is_file():
            return [str(candidate), *args]

    which_path = shutil.which(tool)
    if which_path:
        return [which_path, *args]

    return ["uv", "run", tool, *args]


_COMMON_CHECKS: list[MatrixStep] = [
    MatrixStep("Ruff Linting", resolve_tool_command("ruff", "check", ".")),
    MatrixStep("Ruff Formatting", resolve_tool_command("ruff", "format", "--check", ".")),
    MatrixStep("Pyright Type Check", resolve_tool_command("pyright")),
    MatrixStep(
        "Architectural & Version Gates",
        resolve_tool_command(
            "pytest",
            "tests/ci/test_architectural_invariants.py",
            "tests/ci/test_version_parity.py",
            "tests/ci/test_persistence_contracts.py",
            "-q",
        ),
        env_overrides=_THREAD_GUARDS,
    ),
]

_PR_EXTRA_STEPS: list[MatrixStep] = [
    MatrixStep(
        "Solver Benchmark",
        resolve_tool_command("python", "tools/bench_solver.py"),
        env_overrides=_THREAD_GUARDS,
    ),
    MatrixStep(
        "Vision Benchmark",
        resolve_tool_command("python", "tools/bench_vision.py"),
        env_overrides=_THREAD_GUARDS,
    ),
    MatrixStep(
        "Packaging Smoke Check",
        resolve_tool_command("python", "build_exe.py", "--help"),
    ),
]

_RELEASE_EXTRA_STEPS: list[MatrixStep] = [
    MatrixStep(
        "CI Invariant Tests",
        resolve_tool_command(
            "pytest",
            "-m",
            "ci",
            "--ignore=tests/ci/test_architectural_invariants.py",
            "--ignore=tests/ci/test_version_parity.py",
            "--ignore=tests/ci/test_persistence_contracts.py",
            "-v",
        ),
        env_overrides=_THREAD_GUARDS,
    ),
    MatrixStep(
        "Slow E2E Tests",
        resolve_tool_command("pytest", "-m", "slow", "-v"),
        env_overrides=_THREAD_GUARDS,
    ),
]

_SOAK_STEPS: list[MatrixStep] = [
    MatrixStep(
        "Full & Fuzz/Soak Tests",
        resolve_tool_command("pytest", "-o", "addopts=", "-v"),
        env_overrides=_THREAD_GUARDS,
    ),
    MatrixStep(
        "Team Solver Fuzzer",
        resolve_tool_command("python", "tools/fuzz_team_solver.py", "--runs", "50", "--seed", "42"),
        env_overrides=_THREAD_GUARDS,
    ),
    MatrixStep(
        "DokkanDB Offline Fuzzer",
        resolve_tool_command(
            "python", "tools/fuzz_dokkandb_offline.py", "--runs", "50", "--seed", "42"
        ),
        env_overrides=_THREAD_GUARDS,
    ),
    MatrixStep(
        "DokkanDB Mechanics Audit",
        resolve_tool_command("python", "tools/audit_dokkandb_mechanics.py", "--strict"),
        env_overrides=_THREAD_GUARDS,
    ),
]


def _pytest_step(name: str, marker_expr: str) -> MatrixStep:
    """Build a consolidated pytest MatrixStep for a given marker expression."""
    return MatrixStep(
        name,
        resolve_tool_command("pytest", "-m", marker_expr, "-q"),
        env_overrides=_THREAD_GUARDS,
    )


def get_steps_for_tier(tier: TierName) -> list[MatrixStep]:
    """Return the ordered list of MatrixStep objects for the given tier."""
    if tier == "fast":
        return [*_COMMON_CHECKS, _pytest_step("Fast Logical Tests", "not slow and not ci")]
    if tier == "pr":
        return [
            *_COMMON_CHECKS,
            _pytest_step("Fast Logical Tests", "not slow and not ci"),
            *_PR_EXTRA_STEPS,
        ]
    if tier == "release":
        return [
            *_COMMON_CHECKS,
            _pytest_step("Fast Logical Tests", "not slow and not ci"),
            *_PR_EXTRA_STEPS,
            *_RELEASE_EXTRA_STEPS,
        ]
    if tier == "soak":
        return list(_SOAK_STEPS)
    raise ValueError(f"Unknown tier: {tier!r}. Expected one of: fast, pr, release, soak.")


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    """Parse CLI arguments for the verification matrix runner."""
    parser = argparse.ArgumentParser(
        description="Run Dokkan-Scouter verification matrix at the specified granularity."
    )
    parser.add_argument(
        "--tier",
        required=True,
        choices=["fast", "pr", "release", "soak"],
        help="Verification tier to execute.",
    )
    parser.add_argument(
        "--strict-sla",
        action="store_true",
        help="Fail with non-zero exit code if the tier exceeds its SLA.",
    )
    return parser.parse_args(argv)


def _print_summary(
    tier: TierName,
    results: list[StepResult],
    total_s: float,
    sla_s: float | None,
) -> None:
    """Print a tabular summary of step outcomes, durations, and SLA status."""
    print("\n" + "=" * 72)
    print(f"  VERIFICATION MATRIX SUMMARY — TIER: {tier.upper()}")
    print("=" * 72)
    print(f"  {'Step':<34} {'Status':<10} {'Duration':>10}")
    print("-" * 72)
    for r in results:
        status = "PASS" if r.passed else f"FAIL({r.returncode})"
        print(f"  {r.name:<34} {status:<10} {r.duration_s:>9.2f}s")
    print("-" * 72)
    sla_note = ""
    if sla_s is not None:
        if total_s > sla_s:
            sla_note = f"  [SLA BREACH: {total_s:.2f}s > {sla_s:.1f}s]"
        else:
            sla_note = f"  [SLA OK: <= {sla_s:.1f}s]"
    print(f"  {'TOTAL':<34} {'':<10} {total_s:>9.2f}s{sla_note}")
    print("=" * 72)


def _run_step(step: MatrixStep) -> tuple[StepResult, str, str]:
    """Execute a single MatrixStep and capture its output and duration."""
    env = os.environ.copy()
    if step.env_overrides:
        env.update(step.env_overrides)

    step_start = time.monotonic()
    executable = shutil.which(step.command[0]) or step.command[0]
    proc = subprocess.run(
        [executable, *step.command[1:]],
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    step_elapsed = time.monotonic() - step_start

    result = StepResult(
        name=step.name,
        passed=proc.returncode == 0,
        duration_s=step_elapsed,
        returncode=proc.returncode,
    )
    return result, proc.stdout or "", proc.stderr or ""


BENCHMARK_STEP_NAMES: frozenset[str] = frozenset({"Solver Benchmark", "Vision Benchmark"})


def run_tier(tier: TierName, *, strict_sla: bool = False) -> int:
    """Execute tier steps: non-benchmarks in parallel, CPU-sensitive benchmarks sequentially."""
    steps = get_steps_for_tier(tier)
    sla_s = get_sla_for_tier(tier)
    results: list[StepResult] = []
    total_start = time.monotonic()

    print("=" * 72)
    print(f"  DOKKAN-SCOUTER — MATRIX RUNNER (TIER: {tier.upper()})")
    print("=" * 72)

    parallel_steps = [step for step in steps if step.name not in BENCHMARK_STEP_NAMES]
    benchmark_steps = [step for step in steps if step.name in BENCHMARK_STEP_NAMES]

    executed_pairs: list[tuple[MatrixStep, tuple[StepResult, str, str]]] = []
    if parallel_steps:
        max_workers = min(len(parallel_steps), os.cpu_count() or 4)
        with ThreadPoolExecutor(max_workers=max_workers) as executor:
            futures = [executor.submit(_run_step, step) for step in parallel_steps]
            parallel_executed = [future.result() for future in futures]
        executed_pairs.extend(zip(parallel_steps, parallel_executed, strict=True))

    executed_pairs.extend((step, _run_step(step)) for step in benchmark_steps)

    for step, (result, stdout, stderr) in executed_pairs:
        cmd_str = " ".join(step.command)
        tag = "PASS" if result.passed else f"FAIL({result.returncode})"
        print(f"\n[{tag}] {step.name} ({cmd_str}) [{result.duration_s:.2f}s]")
        if stdout:
            print(stdout, end="" if stdout.endswith("\n") else "\n")
        if stderr:
            print(stderr, file=sys.stderr, end="" if stderr.endswith("\n") else "\n")
        results.append(result)

    total_elapsed = time.monotonic() - total_start
    _print_summary(tier, results, total_elapsed, sla_s)

    for result in results:
        if not result.passed:
            return result.returncode

    if strict_sla and sla_s is not None and total_elapsed > sla_s:
        return 1
    return 0


def main(argv: list[str] | None = None) -> int:
    """CLI entry point."""
    args = parse_args(argv)
    return run_tier(args.tier, strict_sla=args.strict_sla)


if __name__ == "__main__":
    sys.exit(main())
