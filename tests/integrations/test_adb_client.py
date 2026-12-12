from __future__ import annotations

import subprocess
from typing import TYPE_CHECKING, Any

import cv2
import numpy as np
import pytest
from tests.harness.fake_adb import FakeADBClient

from dokkan_scouter.integrations.adb_client import ADBClient

if TYPE_CHECKING:
    from collections.abc import Callable


class _FakeStdin:
    """In-memory pipe stdin double that records writes and can inject pipe errors."""

    def __init__(self, *, fail_on_write: Exception | None = None) -> None:
        self.writes: list[str] = []
        self.flush_count = 0
        self.closed = False
        self.fail_on_write = fail_on_write

    def write(self, data: str) -> int:
        if self.closed:
            raise ValueError("I/O operation on closed file.")
        if self.fail_on_write is not None:
            raise self.fail_on_write
        self.writes.append(data)
        return len(data)

    def flush(self) -> None:
        if self.closed:
            raise ValueError("I/O operation on closed file.")
        self.flush_count += 1

    def close(self) -> None:
        self.closed = True


class _FakePopen:
    """Minimal subprocess.Popen double for persistent shell and scrcpy processes."""

    def __init__(
        self,
        cmd: list[str],
        *,
        fail_on_write: Exception | None = None,
        returncode: int | None = None,
    ) -> None:
        self.cmd = cmd
        self.stdin = _FakeStdin(fail_on_write=fail_on_write)
        self.returncode = returncode
        self.terminated = False
        self.wait_calls: list[float | None] = []

    def poll(self) -> int | None:
        return self.returncode

    def terminate(self) -> None:
        self.terminated = True
        if self.returncode is None:
            self.returncode = 0

    def wait(self, timeout: float | None = None) -> int:
        self.wait_calls.append(timeout)
        if self.returncode is None:
            self.returncode = 0
        return self.returncode


class _FakeSubprocessRunner:
    """Behavioral subprocess runner double for ADBClient tests."""

    def __init__(self) -> None:
        self.run_cmds: list[list[str]] = []
        self.spawned: list[_FakePopen] = []
        self.run_handler: Callable[[list[str]], subprocess.CompletedProcess[Any]] | None = None
        self.popen_factory: Callable[[list[str]], _FakePopen] | None = None

    def run(self, cmd: list[str], **_kwargs: Any) -> subprocess.CompletedProcess[Any]:
        self.run_cmds.append(cmd)
        if self.run_handler is not None:
            return self.run_handler(cmd)
        return subprocess.CompletedProcess(cmd, 0, stdout="", stderr="")

    def popen(self, cmd: list[str], **_kwargs: Any) -> _FakePopen:
        proc = self.popen_factory(cmd) if self.popen_factory is not None else _FakePopen(cmd)
        self.spawned.append(proc)
        return proc

    def make_client(self, serial: str = "emulator-5554") -> ADBClient:
        return ADBClient(
            serial=serial,
            adb_path="adb",
            run_fn=self.run,
            popen_fn=self.popen,
            resolve_executable_fn=lambda p: p,
        )


@pytest.fixture
def runner() -> _FakeSubprocessRunner:
    return _FakeSubprocessRunner()


class TestADBClientPersistentShell:
    """Tests persistent shell reuse and one-shot fallback for tap/swipe commands."""

    def test_persistent_shell_opened_once_and_reused_across_inputs(
        self, runner: _FakeSubprocessRunner
    ) -> None:
        client = runner.make_client()

        client.tap_fast(120, 340)
        client.tap_burst([(10, 20), (30, 40)], interval_ms=0)
        client.swipe(100, 200, 300, 400, duration_ms=250, delay_after=0.0)

        assert len(runner.spawned) == 1
        assert runner.spawned[0].cmd == ["adb", "-s", "emulator-5554", "shell"]
        assert runner.spawned[0].stdin.writes == [
            "input tap 120 340\n",
            "input tap 10 20\n",
            "input tap 30 40\n",
            "input swipe 100 200 300 400 250\n",
        ]
        assert runner.spawned[0].stdin.flush_count == 3

    def test_tap_burst_empty_coords_is_noop(self, runner: _FakeSubprocessRunner) -> None:
        client = runner.make_client()

        client.tap_burst([])
        assert runner.spawned == []
        assert runner.run_cmds == []

    def test_tap_fast_falls_back_to_oneshot_on_broken_pipe(
        self, runner: _FakeSubprocessRunner
    ) -> None:
        runner.popen_factory = lambda cmd: _FakePopen(
            cmd, fail_on_write=BrokenPipeError("broken") if not runner.spawned else None
        )
        client = runner.make_client()

        client.tap_fast(55, 77)

        assert runner.spawned[0].terminated is True
        assert runner.run_cmds == [
            ["adb", "-s", "emulator-5554", "shell", "input", "tap", "55", "77"]
        ]

        # Next tap_fast respawns a fresh persistent shell rather than reusing the broken one
        client.tap_fast(88, 99)
        assert len(runner.spawned) == 2
        assert runner.spawned[1].stdin.writes == ["input tap 88 99\n"]

    def test_tap_burst_and_swipe_fall_back_on_closed_pipe(
        self, runner: _FakeSubprocessRunner
    ) -> None:
        def _closed_popen(cmd: list[str]) -> _FakePopen:
            proc = _FakePopen(cmd)
            proc.stdin.close()
            return proc

        runner.popen_factory = _closed_popen
        client = runner.make_client()

        client.tap_burst([(1, 2), (3, 4)], interval_ms=50)
        client.swipe(10, 20, 30, 40, duration_ms=150, delay_after=0.1)

        assert runner.run_cmds == [
            ["adb", "-s", "emulator-5554", "shell", "input", "tap", "1", "2"],
            ["adb", "-s", "emulator-5554", "shell", "input", "tap", "3", "4"],
            [
                "adb",
                "-s",
                "emulator-5554",
                "shell",
                "input",
                "swipe",
                "10",
                "20",
                "30",
                "40",
                "150",
            ],
        ]

    def test_exited_shell_is_respawned_on_next_input(self, runner: _FakeSubprocessRunner) -> None:
        client = runner.make_client()

        client.tap_fast(10, 10)
        assert len(runner.spawned) == 1
        runner.spawned[0].returncode = 1

        client.tap_fast(20, 20)
        assert len(runner.spawned) == 2
        assert runner.spawned[1].stdin.writes == ["input tap 20 20\n"]


class TestADBClientScreencap:
    """Tests raw and PNG screencap paths including corrupted/empty frames."""

    def test_screencap_fast_raw_rgba_to_bgr(self, runner: _FakeSubprocessRunner) -> None:
        w, h = 4, 3
        header = np.array([w, h, 1], dtype=np.int32).tobytes() + b"\x00\x00\x00\x00"
        rgba = np.zeros((h, w, 4), dtype=np.uint8)
        rgba[..., 0] = 10  # R
        rgba[..., 1] = 20  # G
        rgba[..., 2] = 30  # B
        rgba[..., 3] = 255
        raw_payload = header + rgba.tobytes()

        runner.run_handler = lambda cmd: subprocess.CompletedProcess(
            cmd, 0, stdout=raw_payload, stderr=b""
        )
        client = runner.make_client()

        frame = client.screencap()
        assert runner.run_cmds == [["adb", "-s", "emulator-5554", "exec-out", "screencap"]]
        assert frame.shape == (h, w, 3)
        assert tuple(frame[0, 0]) == (30, 20, 10)

    def test_screencap_falls_back_to_valid_png(self, runner: _FakeSubprocessRunner) -> None:
        expected = np.full((6, 8, 3), 128, dtype=np.uint8)
        expected[1, 2] = [15, 90, 200]
        ok, encoded = cv2.imencode(".png", expected)
        assert ok is True
        png_bytes = encoded.tobytes()

        def _raw_fail_then_png(cmd: list[str]) -> subprocess.CompletedProcess[bytes]:
            if cmd[-1] == "screencap":
                return subprocess.CompletedProcess(cmd, 1, stdout=b"", stderr=b"raw failed")
            return subprocess.CompletedProcess(cmd, 0, stdout=png_bytes, stderr=b"")

        runner.run_handler = _raw_fail_then_png
        client = runner.make_client()

        frame = client.screencap()
        assert len(runner.run_cmds) == 2
        assert runner.run_cmds[1][-2:] == ["screencap", "-p"]
        assert frame.shape == expected.shape
        assert np.array_equal(frame, expected)

    def test_screencap_raises_on_corrupted_png_and_empty_frame(
        self, runner: _FakeSubprocessRunner
    ) -> None:
        client = runner.make_client()

        def _corrupt(cmd: list[str]) -> subprocess.CompletedProcess[bytes]:
            if cmd[-1] == "screencap":
                return subprocess.CompletedProcess(cmd, 0, stdout=b"short", stderr=b"")
            return subprocess.CompletedProcess(cmd, 0, stdout=b"not-a-valid-png", stderr=b"")

        runner.run_handler = _corrupt
        with pytest.raises(RuntimeError, match="Decoding screenshot image buffer failed"):
            client.screencap()

        runner.run_handler = lambda cmd: subprocess.CompletedProcess(
            cmd, 1, stdout=b"", stderr=b"no device"
        )
        with pytest.raises(RuntimeError, match="Screen capture failed: no device"):
            client.screencap()


class TestADBClientLifecycle:
    """Tests clean resource shutdown via close()."""

    def test_close_terminates_shell_and_scrcpy_idempotently(
        self, runner: _FakeSubprocessRunner
    ) -> None:
        client = runner.make_client()

        client.tap_fast(50, 50)
        assert client.start_scrcpy() is True
        assert len(runner.spawned) == 2

        shell_proc, scrcpy_proc = runner.spawned
        client.close()

        assert shell_proc.stdin.closed is True
        assert shell_proc.terminated is True
        assert shell_proc.wait_calls == [0.5]
        assert scrcpy_proc.terminated is True

        # Second close must be a safe no-op, and subsequent calls spawn fresh processes
        client.close()
        client.tap_fast(60, 60)
        assert client.start_scrcpy() is True
        assert len(runner.spawned) == 4

    def test_build_cmd_omits_serial_for_global_commands(
        self, runner: _FakeSubprocessRunner
    ) -> None:
        client = runner.make_client(serial="192.168.1.50:5555")
        assert client.build_cmd(["devices", "-l"]) == ["adb", "devices", "-l"]
        assert client.build_cmd(["shell", "wm", "size"]) == [
            "adb",
            "-s",
            "192.168.1.50:5555",
            "shell",
            "wm",
            "size",
        ]


class TestADBPerformance:
    """Verifies FakeADBClient fast tap and burst recording parity."""

    def test_fake_adb_supports_fast_tap_and_burst(self) -> None:
        fake = FakeADBClient()
        fake.tap_fast(150, 250)
        assert len(fake.tap_history) == 1
        assert fake.tap_history[0]["x"] == 150
        assert fake.tap_history[0]["y"] == 250

        fake.tap_burst([(10, 20), (30, 40)], interval_ms=0)
        assert len(fake.tap_history) == 3
        assert fake.tap_history[1]["x"] == 10
        assert fake.tap_history[2]["x"] == 30
