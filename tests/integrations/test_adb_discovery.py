from __future__ import annotations

import subprocess
from typing import TYPE_CHECKING, Any

import pytest

from dokkan_scouter.core.system_tools import AppPaths
from dokkan_scouter.integrations import adb_discovery
from dokkan_scouter.integrations.adb_client import ADBClient

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path


class _FakeScrcpyProc:
    """Minimal Popen double for scrcpy lifecycle tests."""

    def __init__(self, cmd: list[str], *, returncode: int | None = None) -> None:
        self.cmd = cmd
        self.returncode = returncode
        self.terminated = False

    def poll(self) -> int | None:
        return self.returncode

    def terminate(self) -> None:
        self.terminated = True
        if self.returncode is None:
            self.returncode = 0


class _FakeADBRunner:
    """Behavioral subprocess runner double for ADB discovery tests."""

    def __init__(self) -> None:
        self.run_cmds: list[list[str]] = []
        self.popen_procs: list[_FakeScrcpyProc] = []
        self.run_handler: Callable[[list[str]], subprocess.CompletedProcess[str]] | None = None
        self.popen_handler: Callable[[list[str]], _FakeScrcpyProc] | None = None

    def set_run_outputs(self, *outputs: str) -> None:
        it = iter(outputs)
        self.run_handler = lambda cmd: subprocess.CompletedProcess(
            cmd, 0, stdout=next(it), stderr=""
        )

    def set_popen_error(self, exc: Exception) -> None:
        def _raise(cmd: list[str]) -> _FakeScrcpyProc:
            _ = cmd
            raise exc

        self.popen_handler = _raise

    def run(self, cmd: list[str], **_kwargs: Any) -> subprocess.CompletedProcess[str]:
        self.run_cmds.append(cmd)
        if self.run_handler is not None:
            return self.run_handler(cmd)
        return subprocess.CompletedProcess(cmd, 0, stdout="", stderr="")

    def popen(self, cmd: list[str], **_kwargs: Any) -> _FakeScrcpyProc:
        if self.popen_handler is not None:
            return self.popen_handler(cmd)
        proc = _FakeScrcpyProc(cmd)
        self.popen_procs.append(proc)
        return proc

    def make_client(self, serial: str | None = None) -> ADBClient:
        return ADBClient(
            serial=serial,
            adb_path="adb",
            run_fn=self.run,
            popen_fn=self.popen,
            resolve_executable_fn=lambda p: p,
        )


@pytest.fixture
def adb_runner() -> _FakeADBRunner:
    return _FakeADBRunner()


@pytest.fixture(autouse=True)
def isolated_app_dir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.setattr(AppPaths, "get_base_dir", lambda: str(tmp_path))
    return tmp_path


class TestADBDevicesParsing:
    """Tests parsing of `adb devices -l` output and serial classification."""

    def test_parse_devices_output_handles_multiple_states_and_malformed_lines(
        self, adb_runner: _FakeADBRunner
    ) -> None:
        raw = (
            "List of devices attached\n"
            "\n"
            "R5CT123456A            device usb:1-1 product:husky model:Pixel_8_Pro device:husky\n"
            "emulator-5554          device product:sdk_gphone64_arm64 model:sdk_gphone64_arm64\n"
            "192.168.1.44:37891     offline transport_id:4\n"
            "ABCD9999               unauthorized\n"
            "single_token_garbage\n"
        )
        adb_runner.set_run_outputs(raw)
        devices = adb_runner.make_client().list_devices()
        assert devices == [
            {"serial": "R5CT123456A", "status": "device", "model": "Pixel_8_Pro"},
            {"serial": "emulator-5554", "status": "device", "model": "sdk_gphone64_arm64"},
            {"serial": "192.168.1.44:37891", "status": "offline", "model": "Unknown"},
            {"serial": "ABCD9999", "status": "unauthorized", "model": "Unknown"},
        ]
        assert adb_runner.run_cmds == [["adb", "devices", "-l"]]

    def test_parse_devices_output_empty_or_header_only(self, adb_runner: _FakeADBRunner) -> None:
        adb_runner.set_run_outputs("", "List of devices attached\n\n")
        client = adb_runner.make_client()
        assert client.list_devices() == []
        assert client.list_devices() == []

    def test_serial_classification_helpers(self) -> None:
        assert adb_discovery.is_emulator_serial("emulator-5554") is True
        assert adb_discovery.is_emulator_serial("127.0.0.1:5555") is True
        assert adb_discovery.is_emulator_serial("localhost:7555") is True
        assert adb_discovery.is_emulator_serial("192.168.1.20:5555") is False

        assert adb_discovery.is_wireless_serial("192.168.1.20:38123") is True
        assert adb_discovery.is_wireless_serial("adb-XYZ._adb-tls-connect._tcp") is True
        assert adb_discovery.is_wireless_serial("127.0.0.1:5555") is False
        assert adb_discovery.is_wireless_serial("R5CT123456A") is False


class TestEmulatorAndMDNSDiscovery:
    """Tests mDNS parsing, wireless probing, and emulator port auto-discovery."""

    def test_parse_mdns_services_entries_filters_service_type_and_deduplicates(self) -> None:
        mdns_out = (
            "List of discovered mdns services\n"
            "adb-R5CT-123\t_adb-tls-connect._tcp\t192.168.1.50:41234\n"
            "adb-R5CT-dup\t_adb-tls-connect._tcp\t192.168.1.50:41234\n"
            "studio-pair\t_adb-tls-pairing._tcp\t192.168.1.50:39999\n"
            "other\t_http._tcp\t192.168.1.50:80\n"
        )
        connect_eps = adb_discovery.parse_mdns_services_output(mdns_out)
        assert connect_eps == ["192.168.1.50:41234"]

        pairing_entries = adb_discovery.parse_mdns_services_entries(
            mdns_out, service_type="_adb-tls-pairing._tcp"
        )
        assert pairing_entries == [("studio-pair", "192.168.1.50:39999")]

    def test_probe_and_connect_wireless_via_mdns_and_persists_cache(self) -> None:
        commands: list[list[str]] = []

        def fake_run_cmd(args: list[str], timeout: int = 15) -> str:
            _ = timeout
            commands.append(args)
            if args == ["mdns", "services"]:
                return "phone1\t_adb-tls-connect._tcp\t192.168.1.88:40111\n"
            if args == ["connect", "192.168.1.88:40111"]:
                return "connected to 192.168.1.88:40111"
            return ""

        connected = adb_discovery.probe_and_connect_wireless(
            fake_run_cmd, device_id="HW123", bonjour_fn=list
        )
        assert connected == ["192.168.1.88:40111"]
        assert commands == [
            ["mdns", "services"],
            ["connect", "192.168.1.88:40111"],
        ]
        cached = adb_discovery.load_wireless_cache()
        assert len(cached) == 1
        assert cached[0]["ip"] == "192.168.1.88"
        assert cached[0]["port"] == 40111
        assert cached[0]["device_id"] == "HW123"

    def test_probe_and_connect_wireless_falls_back_to_cached_ip_tcp_probe(self) -> None:
        adb_discovery.save_wireless_endpoint("192.168.1.99:45678", device_id="DEV99")
        open_ports = {("192.168.1.99", 45678)}

        def fake_run_cmd(args: list[str], timeout: int = 15) -> str:
            _ = timeout
            if args == ["mdns", "services"]:
                return "List of discovered mdns services\n"
            if args == ["connect", "192.168.1.99:45678"]:
                return "connected to 192.168.1.99:45678"
            return ""

        connected = adb_discovery.probe_and_connect_wireless(
            fake_run_cmd,
            tcp_probe=lambda ip, port, _timeout: (ip, port) in open_ports,
            bonjour_fn=list,
        )
        assert connected == ["192.168.1.99:45678"]

    def test_probe_and_connect_emulators_scans_ports_without_real_network(self) -> None:
        open_ports = {("127.0.0.1", 5555), ("127.0.0.1", 16384)}
        connect_calls: list[str] = []

        def fake_run_cmd(args: list[str], timeout: int = 15) -> str:
            _ = timeout
            if args[0] == "connect":
                connect_calls.append(args[1])
                return f"connected to {args[1]}"
            return ""

        found = adb_discovery.probe_and_connect_emulators(
            fake_run_cmd,
            ports=[5555, 5554, 16384],
            tcp_probe=lambda ip, port, _timeout: (ip, port) in open_ports,
        )
        assert found == ["127.0.0.1:5555", "127.0.0.1:16384"]
        assert connect_calls == ["127.0.0.1:5555", "127.0.0.1:16384"]


class TestWirelessQRPayload:
    """Tests wireless pairing QR payload construction and segno terminal rendering."""

    def test_build_wireless_qr_payload_explicit_and_generated(self) -> None:
        svc, pwd, payload = adb_discovery.build_wireless_qr_payload("MySvc", "Secret123")
        assert (svc, pwd) == ("MySvc", "Secret123")
        assert payload == "WIFI:T:ADB;S:MySvc;P:Secret123;;"

        gen_svc, gen_pwd, gen_payload = adb_discovery.build_wireless_qr_payload()
        assert gen_svc.startswith("ADB_WIFI_")
        assert len(gen_pwd) == 12
        assert gen_payload == f"WIFI:T:ADB;S:{gen_svc};P:{gen_pwd};;"

    def test_render_qr_terminal_uses_segno_unicode_blocks(self) -> None:
        _, _, payload = adb_discovery.build_wireless_qr_payload("ADB_TEST", "pass1234")
        rendered = adb_discovery.render_qr_terminal(payload)
        assert isinstance(rendered, str)
        assert len(rendered.splitlines()) > 5
        assert any(ch in rendered for ch in ("█", "▀", "▄"))


class TestScrcpyLauncher:
    """Tests scrcpy command building, process reuse, missing binary, and stop."""

    def test_start_scrcpy_builds_command_with_serial_and_extra_args(
        self, adb_runner: _FakeADBRunner
    ) -> None:
        proc, started = adb_discovery.start_scrcpy(
            None,
            resolve_executable=lambda p: f"/opt/bin/{p}",
            serial="emulator-5554",
            scrcpy_path="scrcpy",
            extra_args=["--max-size", "1024", "--no-audio"],
            popen_fn=adb_runner.popen,
        )
        assert started is True
        assert proc is adb_runner.popen_procs[0]
        assert adb_runner.popen_procs[0].cmd == [
            "/opt/bin/scrcpy",
            "-s",
            "emulator-5554",
            "--window-title",
            "Dokkan Battle - emulator-5554",
            "--max-size",
            "1024",
            "--no-audio",
        ]

        # Reusing running process does not spawn a second Popen
        proc2, started2 = adb_discovery.start_scrcpy(
            proc,
            resolve_executable=lambda p: p,
            serial="emulator-5554",
            popen_fn=adb_runner.popen,
        )
        assert started2 is True
        assert proc2 is proc
        assert len(adb_runner.popen_procs) == 1

        adb_discovery.stop_scrcpy(proc)
        assert adb_runner.popen_procs[0].terminated is True

    def test_start_scrcpy_without_serial_and_missing_binary_error(
        self, adb_runner: _FakeADBRunner
    ) -> None:
        adb_runner.set_popen_error(FileNotFoundError("scrcpy not found"))
        proc, started = adb_discovery.start_scrcpy(
            None,
            resolve_executable=lambda p: p,
            serial=None,
            popen_fn=adb_runner.popen,
        )
        assert proc is None
        assert started is False

        # Verify default window title when serial is None
        fresh_runner = _FakeADBRunner()
        proc_ok, started_ok = adb_discovery.start_scrcpy(
            None,
            resolve_executable=lambda p: p,
            serial=None,
            popen_fn=fresh_runner.popen,
        )
        assert started_ok is True
        assert proc_ok is not None
        assert [p.cmd for p in fresh_runner.popen_procs] == [
            ["scrcpy", "--window-title", "Dokkan Battle - Default"]
        ]
