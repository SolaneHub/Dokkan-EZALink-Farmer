#!/usr/bin/env python3
"""Cross-platform test runner supporting dual granularity test execution.

Fast feedback loop (< 3s target):
    python scripts/test_runner.py fast
    (runs 'pytest -m fast -q' with multi-thread contention guards)

Full pre-release matrix:
    python scripts/test_runner.py full
    (runs 'pytest' pre-release matrix)
"""

from __future__ import annotations

import argparse
import os
import shutil
import subprocess
import sys
import time


def get_env_guards() -> dict[str, str]:
    """Return environment with single-thread BLAS/OpenMP guards to prevent contention."""
    env = os.environ.copy()
    env.setdefault("OMP_NUM_THREADS", "1")
    env.setdefault("OPENBLAS_NUM_THREADS", "1")
    env.setdefault("MKL_NUM_THREADS", "1")
    return env


def resolve_executable(tool_name: str) -> list[str]:
    """Resolve the command prefix for running a Python CLI tool."""
    if shutil.which("uv"):
        return ["uv", "run", tool_name]
    return [sys.executable, "-m", tool_name]


def build_pytest_args(mode: str, extra_args: list[str] | None = None) -> list[str]:
    """Build pytest CLI arguments for the requested execution tier."""
    extra = extra_args or []
    if mode == "fast":
        return ["-m", "not slow", "-q", *extra]
    if mode == "slow":
        return ["-m", "slow", "-v", *extra]
    # full: override pyproject addopts (-m 'not slow') so all tests run
    return ["-o", "addopts=", "-v", *extra]


def run_tests(mode: str, extra_args: list[str] | None = None) -> int:
    env = get_env_guards()
    args = build_pytest_args(mode, extra_args)

    if mode == "fast":
        print("[TEST-RUNNER] Running Fast Feedback Test Suite (target < 20s)...")
    elif mode == "slow":
        print("[TEST-RUNNER] Running Slow Pre-Release Test Suite...")
    else:
        print("[TEST-RUNNER] Running Full Test Matrix (pre-release)...")

    cmd = [*resolve_executable("pytest"), *args]

    start_time = time.perf_counter()
    result = subprocess.run(cmd, env=env, check=False)
    elapsed = time.perf_counter() - start_time

    exit_code = result.returncode
    print(f"\n[TEST-RUNNER] Completed in {elapsed:.2f}s (Exit code: {exit_code})")
    if mode == "fast" and elapsed > 20.0:
        print("[TEST-RUNNER] Warning: Fast feedback suite exceeded threshold.")

    return exit_code


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Dokkan-EZALink-Farmer Test Runner (Dual Granularity)"
    )
    parser.add_argument(
        "mode",
        choices=["fast", "slow", "full"],
        nargs="?",
        default="fast",
        help="Test granularity: 'fast' for rapid dev feedback (<10s), 'slow' for slow pre-release matrix, or 'full' for complete test matrix.",
    )
    args, unknown = parser.parse_known_args()
    code = run_tests(args.mode, extra_args=unknown)
    sys.exit(code)


if __name__ == "__main__":
    main()
