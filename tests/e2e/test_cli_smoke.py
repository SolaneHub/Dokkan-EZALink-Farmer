"""Subprocess E2E smoke tests for the dokkan_scouter CLI entrypoint."""

from __future__ import annotations

import os
import subprocess
import sys
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from pathlib import Path


def _isolated_env(tmp_path: Path) -> dict[str, str]:
    """Return subprocess environment isolated from the real user home directory."""
    env = os.environ.copy()
    home_str = str(tmp_path)
    env["HOME"] = home_str
    env["USERPROFILE"] = home_str
    env["APPDATA"] = home_str
    env["LOCALAPPDATA"] = home_str
    env["XDG_CONFIG_HOME"] = home_str
    env["XDG_DATA_HOME"] = home_str
    return env


def _run_cli(args: list[str], tmp_path: Path) -> subprocess.CompletedProcess[str]:
    """Run ``python -m dokkan_scouter`` in an isolated subprocess."""
    return subprocess.run(
        [sys.executable, "-m", "dokkan_scouter", *args],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        env=_isolated_env(tmp_path),
        timeout=15,
        check=False,
    )


class TestCLISmoke:
    """Subprocess smoke tests covering help, corrupt config recovery, and argparse errors."""

    def test_help_prints_primary_flags_and_exits_zero(self, tmp_path: Path) -> None:
        proc = _run_cli(["--help"], tmp_path)
        assert proc.returncode == 0
        for flag in ("--eza", "--link", "--stage", "--scan-box", "--challenge"):
            assert flag in proc.stdout

    def test_corrupt_config_with_doctor_creates_backup_without_traceback(
        self, tmp_path: Path
    ) -> None:
        corrupt_cfg = tmp_path / "corrupt.yaml"
        corrupt_cfg.write_text(":::\n  [unclosed\n", encoding="utf-8")

        proc = _run_cli(["--config", str(corrupt_cfg), "--doctor"], tmp_path)

        assert proc.returncode == 0
        assert "Traceback (most recent call last)" not in proc.stderr
        assert "Traceback (most recent call last)" not in proc.stdout
        backup_cfg = tmp_path / "corrupt.yaml.bak"
        assert backup_cfg.exists()
        assert not corrupt_cfg.exists()

    def test_invalid_cli_arg_fails_with_clean_argparse_message(self, tmp_path: Path) -> None:
        proc = _run_cli(["--eza", "notanumber"], tmp_path)
        assert proc.returncode != 0
        assert "Traceback (most recent call last)" not in proc.stderr
        assert "invalid int value" in proc.stderr.lower()

    def test_devices_flag_exits_cleanly_without_traceback(self, tmp_path: Path) -> None:
        proc = _run_cli(["--devices"], tmp_path)
        assert proc.returncode == 0
        assert "Traceback (most recent call last)" not in proc.stderr
        assert "Traceback (most recent call last)" not in proc.stdout
