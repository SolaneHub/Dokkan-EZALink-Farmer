from __future__ import annotations

import socket
import subprocess
from typing import TYPE_CHECKING, Any, Self

from dokkan_scouter.integrations import adb_discovery
from dokkan_scouter.integrations.adb_client import ADBClient

if TYPE_CHECKING:
    import pytest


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


class _FakeSocket:
    """In-memory TCP socket double for emulator/wireless port probing."""

    def __init__(self, open_endpoints: set[tuple[str, int]]) -> None:
        self._open_endpoints = open_endpoints
        self.timeout: float | None = None

    def __enter__(self) -> Self:
        return self

    def __exit__(self, *args: object) -> None:
        _ = args

    def settimeout(self, timeout: float) -> None:
        self.timeout = timeout

    def connect_ex(self, address: tuple[str, int]) -> int:
        return 0 if address in self._open_endpoints else 111


def _no_bonjour(**_kwargs: Any) -> list[str]:
    return []


def _identity_resolve(name: str) -> str:
    return name


class TestADBDevicesParsing:
    """Tests parsing of `adb devices -l` output and serial classification."""

    def test_parse_devices_output_handles_multiple_states_and_malformed_lines(
        self, monkeypatch: pytest.MonkeyPatch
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

        def fake_run(cmd: list[str], **_kwargs: Any) -> subprocess.CompletedProcess[str]:
            return subprocess.CompletedProcess(cmd, 0, stdout=raw, stderr="")

        monkeypatch.setattr(ADBClient, "resolve_executable", staticmethod(_identity_resolve))
        monkeypatch.setattr(subprocess, "run", fake_run)
        devices = ADBClient(adb_path="adb").list_devices()
        assert devices == [
            {"serial": "R5CT123456A", "status": "device", "model": "Pixel_8_Pro"},
            {"serial": "emulator-5554", "status": "device", "model": "sdk_gphone64_arm64"},
            {"serial": "192.168.1.44:37891", "status": "offline", "model": "Unknown"},
            {"serial": "ABCD9999", "status": "unauthorized", "model": "Unknown"},
        ]

    def test_parse_devices_output_empty_or_header_only(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        outputs = iter(["", "List of devices attached\n\n"])

        def fake_run(cmd: list[str], **_kwargs: Any) -> subprocess.CompletedProcess[str]:
            return subprocess.CompletedProcess(cmd, 0, stdout=next(outputs), stderr="")

        monkeypatch.setattr(ADBClient, "resolve_executable", staticmethod(_identity_resolve))
        monkeypatch.setattr(subprocess, "run", fake_run)
        client = ADBClient(adb_path="adb")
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

    def test_probe_and_connect_wireless_via_mdns_and_persists_cache(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(adb_discovery, "browse_macos_bonjour_wireless", _no_bonjour)
        commands: list[list[str]] = []

        def fake_run_cmd(args: list[str], timeout: int = 15) -> str:
            _ = timeout
            commands.append(args)
            if args == ["mdns", "services"]:
                return "phone1\t_adb-tls-connect._tcp\t192.168.1.88:40111\n"
            if args == ["connect", "192.168.1.88:40111"]:
                return "connected to 192.168.1.88:40111"
            return ""

        connected = adb_discovery.probe_and_connect_wireless(fake_run_cmd, device_id="HW123")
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

    def test_probe_and_connect_wireless_falls_back_to_cached_ip_tcp_probe(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(adb_discovery, "browse_macos_bonjour_wireless", _no_bonjour)
        adb_discovery.save_wireless_endpoint("192.168.1.99:45678", device_id="DEV99")

        open_ports = {("192.168.1.99", 45678)}

        def fake_socket(*_args: Any, **_kwargs: Any) -> _FakeSocket:
            return _FakeSocket(open_ports)

        monkeypatch.setattr(socket, "socket", fake_socket)

        def fake_run_cmd(args: list[str], timeout: int = 15) -> str:
            _ = timeout
            if args == ["mdns", "services"]:
                return "List of discovered mdns services\n"
            if args == ["connect", "192.168.1.99:45678"]:
                return "connected to 192.168.1.99:45678"
            return ""

        connected = adb_discovery.probe_and_connect_wireless(fake_run_cmd)
        assert connected == ["192.168.1.99:45678"]

    def test_probe_and_connect_emulators_scans_ports_without_real_network(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        open_ports = {("127.0.0.1", 5555), ("127.0.0.1", 16384)}

        def fake_socket(*_args: Any, **_kwargs: Any) -> _FakeSocket:
            return _FakeSocket(open_ports)

        monkeypatch.setattr(socket, "socket", fake_socket)
        connect_calls: list[str] = []

        def fake_run_cmd(args: list[str], timeout: int = 15) -> str:
            _ = timeout
            if args[0] == "connect":
                connect_calls.append(args[1])
                return f"connected to {args[1]}"
            return ""

        found = adb_discovery.probe_and_connect_emulators(fake_run_cmd, ports=[5555, 5554, 16384])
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
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        spawned: list[_FakeScrcpyProc] = []

        def fake_popen(cmd: list[str], **kwargs: Any) -> _FakeScrcpyProc:
            _ = kwargs
            proc = _FakeScrcpyProc(cmd)
            spawned.append(proc)
            return proc

        monkeypatch.setattr(subprocess, "Popen", fake_popen)

        proc, started = adb_discovery.start_scrcpy(
            None,
            resolve_executable=lambda p: f"/opt/bin/{p}",
            serial="emulator-5554",
            scrcpy_path="scrcpy",
            extra_args=["--max-size", "1024", "--no-audio"],
        )
        assert started is True
        assert proc is spawned[0]
        assert spawned[0].cmd == [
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
        )
        assert started2 is True
        assert proc2 is proc
        assert len(spawned) == 1

        adb_discovery.stop_scrcpy(proc)
        assert spawned[0].terminated is True

    def test_start_scrcpy_without_serial_and_missing_binary_error(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        def fake_popen_missing(cmd: list[str], **kwargs: Any) -> Any:
            _ = (cmd, kwargs)
            raise FileNotFoundError("scrcpy not found")

        monkeypatch.setattr(subprocess, "Popen", fake_popen_missing)
        proc, started = adb_discovery.start_scrcpy(
            None,
            resolve_executable=lambda p: p,
            serial=None,
        )
        assert proc is None
        assert started is False

        # Verify default window title when serial is None
        captured_cmds: list[list[str]] = []

        def fake_popen_ok(cmd: list[str], **kwargs: Any) -> _FakeScrcpyProc:
            _ = kwargs
            captured_cmds.append(cmd)
            return _FakeScrcpyProc(cmd)

        monkeypatch.setattr(subprocess, "Popen", fake_popen_ok)
        proc_ok, started_ok = adb_discovery.start_scrcpy(
            None,
            resolve_executable=lambda p: p,
            serial=None,
        )
        assert started_ok is True
        assert proc_ok is not None
        assert captured_cmds == [["scrcpy", "--window-title", "Dokkan Battle - Default"]]
