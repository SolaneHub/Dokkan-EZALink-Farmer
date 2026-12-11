"""Unit tests for tools/run_matrix.py."""

from __future__ import annotations

from typing import TYPE_CHECKING, Self
from unittest.mock import MagicMock, patch

import pytest
from tools.run_matrix import (
    CI_TIER_SLAS,
    TIER_SLAS,
    MatrixStep,
    get_sla_for_tier,
    get_steps_for_tier,
    parse_args,
    resolve_tool_command,
    run_tier,
)

if TYPE_CHECKING:
    from pathlib import Path


@pytest.mark.fast
def test_parse_args_valid_tiers() -> None:
    for tier in ("fast", "pr", "release", "soak"):
        ns = parse_args(["--tier", tier])
        assert ns.tier == tier
        assert ns.strict_sla is False

    ns_strict = parse_args(["--tier", "fast", "--strict-sla"])
    assert ns_strict.strict_sla is True


@pytest.mark.fast
def test_parse_args_invalid_tier_exits() -> None:
    with pytest.raises(SystemExit):
        parse_args(["--tier", "unknown"])


@pytest.mark.fast
def test_tier_step_hierarchy_and_commands() -> None:
    fast_steps = get_steps_for_tier("fast")
    pr_steps = get_steps_for_tier("pr")
    release_steps = get_steps_for_tier("release")
    soak_steps = get_steps_for_tier("soak")

    assert len(fast_steps) == 5
    assert len(pr_steps) == 8
    assert len(release_steps) == 10
    assert len(soak_steps) == 4

    fast_names = [step.name for step in fast_steps]
    assert "Architectural & Version Gates" in fast_names
    assert "Architectural & Version Gates" in [step.name for step in pr_steps]
    assert "Architectural & Version Gates" in [step.name for step in release_steps]

    gates_step = next(step for step in fast_steps if step.name == "Architectural & Version Gates")
    gates_cmd = " ".join(gates_step.command)
    assert "tests/ci/test_persistence_contracts.py" in gates_cmd

    ci_step = next(step for step in release_steps if step.name == "CI Invariant Tests")
    ci_cmd = " ".join(ci_step.command)
    assert "--ignore=tests/ci/test_architectural_invariants.py" in ci_cmd
    assert "--ignore=tests/ci/test_version_parity.py" in ci_cmd
    assert "--ignore=tests/ci/test_persistence_contracts.py" in ci_cmd

    soak_commands = [" ".join(step.command) for step in soak_steps]
    assert any("tools/fuzz_team_solver.py" in cmd for cmd in soak_commands)
    assert any("tools/fuzz_dokkandb_offline.py" in cmd for cmd in soak_commands)
    assert any("tools/audit_dokkandb_mechanics.py" in cmd for cmd in soak_commands)

    for step in release_steps:
        assert "npx" not in step.command
        assert "prettier" not in step.command


@pytest.mark.fast
def test_tier_slas_defined(monkeypatch: pytest.MonkeyPatch) -> None:
    assert TIER_SLAS["fast"] == 20.0
    assert TIER_SLAS["pr"] == 25.0
    assert TIER_SLAS["release"] == 60.0
    assert TIER_SLAS["soak"] is None

    monkeypatch.delenv("CI", raising=False)
    assert get_sla_for_tier("release") == 60.0

    monkeypatch.setenv("CI", "true")
    assert get_sla_for_tier("release") == CI_TIER_SLAS["release"]
    assert CI_TIER_SLAS["release"] == 180.0
    assert CI_TIER_SLAS["soak"] is None


@pytest.mark.fast
def test_resolve_tool_command_venv_posix(tmp_path: Path) -> None:
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    fake_python = bin_dir / "python"
    fake_python.write_text("", encoding="utf-8")
    fake_ruff = bin_dir / "ruff"
    fake_ruff.write_text("", encoding="utf-8")

    with (
        patch("tools.run_matrix.sys.executable", str(fake_python)),
        patch("tools.run_matrix.sys.platform", "darwin"),
    ):
        assert resolve_tool_command("python", "-m", "pytest") == [str(fake_python), "-m", "pytest"]
        assert resolve_tool_command("ruff", "check") == [str(fake_ruff), "check"]


@pytest.mark.fast
def test_resolve_tool_command_venv_windows(tmp_path: Path) -> None:
    scripts_dir = tmp_path / "Scripts"
    scripts_dir.mkdir()
    fake_python = scripts_dir / "python.exe"
    fake_python.write_text("", encoding="utf-8")
    fake_pytest = scripts_dir / "pytest.exe"
    fake_pytest.write_text("", encoding="utf-8")

    with (
        patch("tools.run_matrix.sys.executable", str(fake_python)),
        patch("tools.run_matrix.sys.platform", "win32"),
    ):
        assert resolve_tool_command("pytest", "-m", "fast") == [str(fake_pytest), "-m", "fast"]


@pytest.mark.fast
def test_resolve_tool_command_fallbacks(tmp_path: Path) -> None:
    fake_python = tmp_path / "bin" / "python"
    fake_python.parent.mkdir()
    fake_python.write_text("", encoding="utf-8")

    with (
        patch("tools.run_matrix.sys.executable", str(fake_python)),
        patch("tools.run_matrix.shutil.which", return_value="/usr/local/bin/pyright"),
    ):
        assert resolve_tool_command("pyright") == ["/usr/local/bin/pyright"]

    with (
        patch("tools.run_matrix.sys.executable", str(fake_python)),
        patch("tools.run_matrix.shutil.which", return_value=None),
    ):
        assert resolve_tool_command("pyright", "--strict") == ["uv", "run", "pyright", "--strict"]


@pytest.mark.fast
def test_run_tier_strict_sla_enforced(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("CI", raising=False)
    step = MatrixStep("Dummy Step", ["python", "--version"])
    completed = MagicMock(returncode=0, stdout="", stderr="")

    with (
        patch("tools.run_matrix.get_steps_for_tier", return_value=[step]),
        patch("tools.run_matrix.subprocess.run", return_value=completed),
        patch("tools.run_matrix.time.monotonic", side_effect=[0.0, 1.0, 1.5, 25.0]),
    ):
        assert run_tier("fast", strict_sla=True) == 1

    with (
        patch("tools.run_matrix.get_steps_for_tier", return_value=[step]),
        patch("tools.run_matrix.subprocess.run", return_value=completed),
        patch("tools.run_matrix.time.monotonic", side_effect=[0.0, 1.0, 1.5, 2.0]),
    ):
        assert run_tier("fast", strict_sla=True) == 0


@pytest.mark.fast
def test_run_tier_parallel_preserves_order_and_propagates_first_failure(
    capsys: pytest.CaptureFixture[str],
) -> None:
    steps = [
        MatrixStep("Step A", ["python", "-c", "a"]),
        MatrixStep("Step B", ["python", "-c", "b"]),
        MatrixStep("Step C", ["python", "-c", "c"]),
    ]

    def fake_run(cmd: list[str], **_kwargs: object) -> MagicMock:
        if cmd[-1] == "b":
            return MagicMock(returncode=2, stdout="out-b\n", stderr="err-b\n")
        if cmd[-1] == "c":
            return MagicMock(returncode=3, stdout="out-c\n", stderr="")
        return MagicMock(returncode=0, stdout="out-a\n", stderr="")

    with (
        patch("tools.run_matrix.get_steps_for_tier", return_value=steps),
        patch("tools.run_matrix.subprocess.run", side_effect=fake_run),
    ):
        rc = run_tier("fast", strict_sla=False)

    assert rc == 2
    captured = capsys.readouterr()
    pos_a = captured.out.index("Step A")
    pos_b = captured.out.index("Step B")
    pos_c = captured.out.index("Step C")
    assert pos_a < pos_b < pos_c
    assert "err-b" in captured.err


@pytest.mark.fast
def test_run_tier_isolates_benchmarks_sequentially() -> None:
    steps = [
        MatrixStep("Step A", ["python", "-c", "a"]),
        MatrixStep("Solver Benchmark", ["python", "-c", "solver"]),
        MatrixStep("Step B", ["python", "-c", "b"]),
        MatrixStep("Vision Benchmark", ["python", "-c", "vision"]),
    ]
    submitted_to_pool: list[str] = []
    execution_order: list[str] = []

    class FakeExecutor:
        def __init__(self, max_workers: int) -> None:
            self.max_workers = max_workers

        def __enter__(self) -> Self:
            return self

        def __exit__(self, *_args: object) -> None:
            return None

        def submit(self, fn: object, step: MatrixStep) -> MagicMock:
            submitted_to_pool.append(step.name)
            fut = MagicMock()
            assert callable(fn)
            fut.result.return_value = fn(step)
            return fut

    def fake_run(cmd: list[str], **_kwargs: object) -> MagicMock:
        execution_order.append(cmd[-1])
        return MagicMock(returncode=0, stdout="", stderr="")

    with (
        patch("tools.run_matrix.get_steps_for_tier", return_value=steps),
        patch("tools.run_matrix.ThreadPoolExecutor", FakeExecutor),
        patch("tools.run_matrix.subprocess.run", side_effect=fake_run),
    ):
        rc = run_tier("pr", strict_sla=False)

    assert rc == 0
    assert submitted_to_pool == ["Step A", "Step B"]
    assert execution_order == ["a", "b", "solver", "vision"]
