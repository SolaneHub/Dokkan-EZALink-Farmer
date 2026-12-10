from __future__ import annotations

import contextlib
import io
import json
import logging
import os
import re
import secrets
import shutil
import socket
import subprocess
import sys
import threading
import time
from typing import Any, ClassVar, Protocol, runtime_checkable

import cv2
import numpy as np
import segno

from dokkan_eza_link_farmer.core.system_tools import (
    AppPaths,
    ToolLocator,
    atomic_write_json,
    sanitize_process_env,
)

logger = logging.getLogger(__name__)


@runtime_checkable
class ADBProtocol(Protocol):
    """Structural protocol for ADBClient implementations and in-memory test fakes."""

    @property
    def serial(self) -> str | None: ...

    def is_connected(self) -> bool: ...

    def get_screen_size(self, force_refresh: bool = False) -> tuple[int, int]: ...

    def screencap(self) -> np.ndarray: ...

    def tap(self, x: int, y: int, delay_after: float = 0.5) -> None: ...

    def tap_fast(self, x: int, y: int, delay_after: float = 0.0) -> None: ...

    def tap_burst(self, coords: list[tuple[int, int]], interval_ms: int = 60) -> None: ...

    def tap_ratio(self, rx: float, ry: float, delay_after: float = 0.5) -> None: ...

    def swipe(
        self,
        x1: int,
        y1: int,
        x2: int,
        y2: int,
        duration_ms: int = 300,
        delay_after: float = 0.5,
    ) -> None: ...

    def key_back(self) -> None: ...

    def key_home(self) -> None: ...

    def is_app_running(self, package_name: str) -> bool: ...

    def launch_app(self, package_name: str) -> None: ...


class ADBClient:
    """Manages ADB communication, input emulation, and screen capture."""

    @staticmethod
    def resolve_executable(name: str) -> str:
        """Finds executable path using ToolLocator multi-tier engine."""
        if not name:
            return name
        if os.path.isfile(name):
            return os.path.abspath(name)

        lower = os.path.basename(name).lower()
        if "adb" in lower:
            found = ToolLocator.find_adb(name)
            if found:
                return found
        elif "scrcpy" in lower:
            found = ToolLocator.find_scrcpy(name)
            if found:
                return found

        # Fallback to shutil.which
        which = shutil.which(name)
        return which or name

    def __init__(self, serial: str | None = None, adb_path: str = "adb") -> None:
        self.adb_path = self.resolve_executable(adb_path)
        self.serial = serial
        self.device_id: str | None = None
        self._screen_size: tuple[int, int] | None = None
        self._scrcpy_proc: subprocess.Popen[Any] | None = None
        self._frame_buffer: np.ndarray | None = None
        self._frame_lock = threading.Lock()
        self._shell_proc: subprocess.Popen[Any] | None = None
        self._shell_lock = threading.Lock()
        self._reconnecting = False

    def is_connected(self) -> bool:
        """Returns True if a device is currently selected and screen size resolved."""
        return self.serial is not None and self._screen_size is not None

    GLOBAL_ADB_COMMANDS = frozenset(
        {
            "devices",
            "connect",
            "disconnect",
            "pair",
            "mdns",
            "start-server",
            "kill-server",
            "version",
            "help",
        }
    )

    def build_cmd(self, args: list[str]) -> list[str]:
        cmd = [self.adb_path]
        is_global = bool(args and args[0] in self.GLOBAL_ADB_COMMANDS)
        if self.serial and not is_global:
            cmd.extend(["-s", self.serial])
        cmd.extend(args)
        return cmd

    def _build_cmd(self, args: list[str]) -> list[str]:
        return self.build_cmd(args)

    def run_cmd(self, args: list[str], timeout: int = 15) -> str:
        """Executes an adb command and returns stdout."""
        return self._run_cmd_impl(args, timeout=timeout, allow_reconnect=True)

    def _run_cmd_impl(
        self, args: list[str], timeout: int = 15, *, allow_reconnect: bool = True
    ) -> str:
        cmd = self._build_cmd(args)
        is_global = bool(args and args[0] in self.GLOBAL_ADB_COMMANDS)
        try:
            res = subprocess.run(
                cmd,
                capture_output=True,
                text=True,
                timeout=timeout,
                check=True,
                env=sanitize_process_env(),
            )
            return res.stdout.strip()
        except subprocess.CalledProcessError as e:
            stderr = e.stderr.strip()
            if (
                allow_reconnect
                and not is_global
                and self.serial
                and self._is_wireless_serial(self.serial)
                and self._is_device_lost_error(stderr)
                and self._try_reconnect_wireless()
            ):
                return self._run_cmd_impl(args, timeout=timeout, allow_reconnect=False)
            raise RuntimeError(f"ADB command failed ({' '.join(cmd)}): {stderr}") from e
        except subprocess.TimeoutExpired as e:
            raise TimeoutError(f"ADB command timed out ({' '.join(cmd)}) after {timeout}s") from e

    @staticmethod
    def _is_emulator_serial(serial: str) -> bool:
        return serial.startswith(("emulator-", "127.0.0.1:", "localhost:"))

    @classmethod
    def _is_wireless_serial(cls, serial: str) -> bool:
        if cls._is_emulator_serial(serial):
            return False
        return "_adb-tls-connect._tcp" in serial or bool(
            re.match(r"^\d+\.\d+\.\d+\.\d+:\d+$", serial)
        )

    @staticmethod
    def _get_wireless_cache_path() -> str:
        return os.path.join(AppPaths.get_base_dir(), "wireless_devices.json")

    def _load_wireless_cache(self) -> list[dict[str, Any]]:
        path = self._get_wireless_cache_path()
        if not os.path.exists(path):
            return []
        try:
            with open(path, encoding="utf-8") as f:
                data = json.load(f)
            return data if isinstance(data, list) else []
        except Exception:
            return []

    def _save_wireless_endpoint(
        self,
        serial: str,
        ip: str | None = None,
        port: int | None = None,
        device_id: str | None = None,
    ) -> None:
        if not ip:
            m = re.match(r"^(\d+\.\d+\.\d+\.\d+):(\d+)$", serial)
            if m:
                ip = m.group(1)
                port = int(m.group(2))
        if not ip:
            return
        path = self._get_wireless_cache_path()
        entries = self._load_wireless_cache()
        resolved_id = device_id or self.device_id
        updated = [
            e
            for e in entries
            if e.get("ip") != ip and (not resolved_id or e.get("device_id") != resolved_id)
        ]
        updated.insert(
            0,
            {
                "ip": ip,
                "port": port or 5555,
                "serial": serial,
                "device_id": resolved_id,
                "ts": int(time.time()),
            },
        )
        try:
            os.makedirs(os.path.dirname(path), exist_ok=True)
            atomic_write_json(path, updated[:5])
        except Exception as e:
            logger.debug(f"Could not save wireless cache: {e}")

    def _lookup_cached_device_id(self, serial: str) -> str | None:
        for entry in self._load_wireless_cache():
            if entry.get("serial") == serial and isinstance(entry.get("device_id"), str):
                return str(entry["device_id"])
        return None

    def _query_device_id(self) -> str | None:
        """Queries the stable hardware serial (`ro.serialno`) for the active device."""
        if not self.serial:
            return None
        try:
            out = self.run_cmd(["shell", "getprop", "ro.serialno"], timeout=4).strip()
        except Exception as e:
            logger.debug(f"Could not query ro.serialno for {self.serial}: {e}")
            return None
        return out or None

    @staticmethod
    def _is_device_lost_error(msg: str) -> bool:
        lower = msg.lower()
        return any(
            token in lower
            for token in (
                "device offline",
                "not found",
                "no devices/emulators found",
                "protocol fault",
                "closed",
            )
        )

    def _cleanup_offline_wireless(self, devices: list[dict[str, Any]]) -> None:
        """Disconnects stale `offline` wireless entries left after a phone reboot."""
        for dev in devices:
            serial = str(dev.get("serial", ""))
            if dev.get("status") == "offline" and self._is_wireless_serial(serial):
                try:
                    self.run_cmd(["disconnect", serial], timeout=3)
                except Exception as e:
                    logger.debug(f"Failed to disconnect stale wireless {serial}: {e}")

    @staticmethod
    def parse_mdns_services_output(
        out: str, service_type: str = "_adb-tls-connect._tcp"
    ) -> list[str]:
        return ADBClient._parse_mdns_services_output(out, service_type=service_type)

    @staticmethod
    def _parse_mdns_services_entries(
        out: str, service_type: str = "_adb-tls-connect._tcp"
    ) -> list[tuple[str, str]]:
        """Parses `adb mdns services` output into `(instance_name, endpoint)` tuples."""
        entries: list[tuple[str, str]] = []
        seen: set[str] = set()
        for raw_line in out.splitlines():
            line = raw_line.strip()
            if not line or line.lower().startswith("list of "):
                continue
            parts = line.split()
            if len(parts) >= 3 and service_type in parts[1]:
                instance = parts[0].strip()
                endpoint = parts[-1].strip()
                if endpoint and endpoint not in seen:
                    seen.add(endpoint)
                    entries.append((instance, endpoint))
        return entries

    @staticmethod
    def _parse_mdns_services_output(
        out: str, service_type: str = "_adb-tls-connect._tcp"
    ) -> list[str]:
        """Parses `adb mdns services` output into connectable endpoints."""
        return [
            endpoint
            for _, endpoint in ADBClient._parse_mdns_services_entries(
                out, service_type=service_type
            )
        ]

    @staticmethod
    def _browse_macos_bonjour_wireless(
        timeout_s: float = 0.7, service_type: str = "_adb-tls-connect._tcp"
    ) -> list[str]:
        """Discovers Android Wireless Debugging endpoints via macOS Bonjour (`dns-sd`)."""
        if sys.platform != "darwin":
            return []
        instances: list[str] = []
        marker = f"{service_type}."
        try:
            proc = subprocess.Popen(
                ["dns-sd", "-B", service_type, "local."],
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
                text=True,
                env=sanitize_process_env(),
            )
            time.sleep(timeout_s)
            proc.terminate()
            out, _ = proc.communicate(timeout=1.0)
            for line in out.splitlines():
                if " Add " in line and marker in line:
                    inst = line.split(marker)[-1].strip()
                    if inst and inst not in instances:
                        instances.append(inst)
        except Exception as e:
            logger.debug(f"Bonjour browse failed: {e}")
            return []

        endpoints: list[str] = []
        for inst in instances:
            endpoint = ADBClient._lookup_bonjour_instance(inst, service_type=service_type)
            if endpoint and endpoint not in endpoints:
                endpoints.append(endpoint)
        return endpoints

    @staticmethod
    def _lookup_bonjour_instance(
        inst: str, service_type: str = "_adb-tls-connect._tcp"
    ) -> str | None:
        try:
            proc_l = subprocess.Popen(
                ["dns-sd", "-L", inst, service_type, "local."],
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
                text=True,
                env=sanitize_process_env(),
            )
            time.sleep(0.55)
            proc_l.terminate()
            out_l, _ = proc_l.communicate(timeout=1.0)
            m = re.search(r"can be reached at\s+([^\s:]+):(\d+)", out_l)
            if m:
                host = m.group(1).rstrip(".")
                port = int(m.group(2))
                endpoint = f"{host}:{port}"
                return ADBClient._resolve_ipv4_endpoint(host, port, endpoint)
        except Exception as e:
            logger.debug(f"Bonjour lookup failed for {inst}: {e}")
        return None

    @staticmethod
    def _resolve_ipv4_endpoint(host: str, port: int, fallback: str) -> str:
        try:
            infos = socket.getaddrinfo(host, port, socket.AF_INET, socket.SOCK_STREAM)
            if infos:
                return f"{infos[0][4][0]}:{port}"
        except OSError as e:
            logger.debug(f"IPv4 resolution failed for {host}:{port} ({e}); using {fallback}")
        return fallback

    def list_devices(self, discover_wireless: bool = False) -> list[dict[str, Any]]:
        """Lists connected devices with their serial, model, and status."""
        devices = self._parse_devices_output(self.run_cmd(["devices", "-l"]))
        if discover_wireless:
            self._cleanup_offline_wireless(devices)
            has_wireless = any(
                d["status"] == "device" and self._is_wireless_serial(d["serial"]) for d in devices
            )
            if not has_wireless and self.probe_and_connect_wireless():
                devices = self._parse_devices_output(self.run_cmd(["devices", "-l"]))
        return devices

    @staticmethod
    def _parse_devices_output(out: str) -> list[dict[str, Any]]:
        devices: list[dict[str, Any]] = []
        for raw_line in out.splitlines()[1:]:
            line = raw_line.strip()
            if not line:
                continue
            parts = line.split()
            if len(parts) < 2:
                continue
            serial = parts[0]
            status = parts[1]
            model = "Unknown"
            for part in parts[2:]:
                if part.startswith("model:"):
                    model = part.split(":", 1)[1]
            devices.append({"serial": serial, "status": status, "model": model})
        return devices

    COMMON_EMULATOR_PORTS: ClassVar[list[int]] = [
        5555,  # BlueStacks, LDPlayer, default ADB over TCP
        5554,  # Android Studio AVD
        7555,  # MuMu Player 6/X
        16384,  # MuMu Player 12
        62001,  # NoxPlayer
        21503,  # MEmu Play
        5556,  # Multi-instance emulator 2
        5558,  # Multi-instance emulator 3
    ]

    def probe_and_connect_wireless(self) -> list[str]:
        """
        Discovers and connects to paired Android phones on the same Wi-Fi network
        (Wireless Debugging via `adb mdns services`, macOS Bonjour `dns-sd`, and cached IPs).
        """
        connected: list[str] = []
        candidates: list[str] = []

        # 1. Standard cross-platform ADB mDNS discovery
        try:
            mdns_out = self.run_cmd(["mdns", "services"], timeout=3)
            for ep in self._parse_mdns_services_output(mdns_out):
                if ep not in candidates:
                    candidates.append(ep)
        except Exception as e:
            logger.debug(f"adb mdns services unavailable: {e}")

        # 2. macOS Bonjour fallback if ADB's mDNS daemon missed broadcasts
        if not candidates and sys.platform == "darwin":
            for ep in self._browse_macos_bonjour_wireless():
                if ep not in candidates:
                    candidates.append(ep)

        # 3. Attempt connection to mDNS-discovered wireless endpoints
        for ep in candidates:
            if self._try_adb_connect(ep):
                connected.append(ep)
                self._save_wireless_endpoint(ep)

        # 4. Probe cached wireless IPs (e.g. tcpip 5555 or last known port) if still none connected
        if not connected:
            for entry in self._load_wireless_cache():
                ip = entry.get("ip")
                if not ip:
                    continue
                ports_to_try: list[int] = []
                for p in (entry.get("port"), 5555):
                    if isinstance(p, int) and p > 0 and p not in ports_to_try:
                        ports_to_try.append(p)
                for port in ports_to_try:
                    ep = f"{ip}:{port}"
                    if ep not in candidates and self._probe_tcp_and_connect(ip, port, timeout=0.12):
                        connected.append(ep)
                        self._save_wireless_endpoint(ep, ip=ip, port=port)
                        break

        return connected

    def _try_adb_connect(self, endpoint: str, timeout: int = 4) -> bool:
        try:
            res = self.run_cmd(["connect", endpoint], timeout=timeout)
        except Exception as e:
            logger.debug(f"Wireless connect failed for {endpoint}: {e}")
            return False
        return "connected" in res.lower()

    def _probe_tcp_and_connect(self, ip: str, port: int, *, timeout: float) -> bool:
        try:
            with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
                s.settimeout(timeout)
                if s.connect_ex((ip, port)) == 0:
                    return self._try_adb_connect(f"{ip}:{port}", timeout=4)
        except (OSError, subprocess.SubprocessError) as e:
            logger.debug(f"TCP probe/connect failed for {ip}:{port}: {e}")
        return False

    def pair_wireless(self, host_port: str, pairing_code: str) -> str:
        """Pairs with an Android device over Wi-Fi using Wireless Debugging pairing code."""
        out = self.run_cmd(["pair", host_port.strip(), pairing_code.strip()], timeout=15)
        if "successfully paired" not in out.lower():
            raise RuntimeError(f"Wireless pairing failed: {out}")
        self.probe_and_connect_wireless()
        return out

    def discover_pairing_endpoints(self, timeout_s: float = 0.7) -> list[tuple[str, str]]:
        """Discovers active `_adb-tls-pairing._tcp` endpoints as `(instance, ip:port)` pairs."""
        entries: list[tuple[str, str]] = []
        try:
            mdns_out = self.run_cmd(["mdns", "services"], timeout=3)
            entries.extend(
                self._parse_mdns_services_entries(mdns_out, service_type="_adb-tls-pairing._tcp")
            )
        except Exception as e:
            logger.debug(f"adb mdns pairing discovery unavailable: {e}")
        if not entries and sys.platform == "darwin":
            entries.extend(
                ("", ep)
                for ep in self._browse_macos_bonjour_wireless(
                    timeout_s=timeout_s, service_type="_adb-tls-pairing._tcp"
                )
            )
        return entries

    def pair_wireless_auto(self, pairing_code: str, *, wait_timeout_s: float = 15.0) -> str:
        """Auto-discovers the pairing endpoint via mDNS and pairs using only the 6-digit code."""
        code = pairing_code.strip()
        if not code:
            raise ValueError("Pairing code must not be empty.")
        deadline = time.monotonic() + wait_timeout_s
        while True:
            entries = self.discover_pairing_endpoints()
            if entries:
                last_err: Exception | None = None
                for _, endpoint in entries:
                    try:
                        return self.pair_wireless(endpoint, code)
                    except Exception as e:
                        last_err = e
                if last_err is not None:
                    raise last_err
            if time.monotonic() >= deadline:
                raise RuntimeError(
                    "No Wireless Debugging pairing service found on the local network. "
                    "Open 'Pair device with pairing code' on your phone and retry."
                )
            time.sleep(0.8)

    @staticmethod
    def build_wireless_qr_payload(
        service_name: str | None = None, password: str | None = None
    ) -> tuple[str, str, str]:
        """Generates `(service_name, password, qr_payload)` for Android Wireless Debugging QR pairing."""
        svc = service_name or f"ADB_WIFI_{secrets.token_hex(4)}"
        pwd = password or secrets.token_hex(6)
        payload = f"WIFI:T:ADB;S:{svc};P:{pwd};;"
        return svc, pwd, payload

    @staticmethod
    def render_qr_terminal(payload: str) -> str:
        """Renders a compact Unicode block QR code suitable for terminal display."""
        buf = io.StringIO()
        segno.make(payload).terminal(out=buf, compact=True)
        return buf.getvalue()

    def pair_wireless_qr(
        self,
        service_name: str,
        password: str,
        *,
        timeout_s: float = 60.0,
        poll_interval_s: float = 0.8,
    ) -> str:
        """Waits for the phone to scan the QR code, then pairs and connects automatically."""
        deadline = time.monotonic() + timeout_s
        while time.monotonic() < deadline:
            entries = self.discover_pairing_endpoints()
            matched = [ep for inst, ep in entries if service_name in inst] or [
                ep for _, ep in entries
            ]
            for endpoint in matched:
                try:
                    return self.pair_wireless(endpoint, password)
                except Exception as e:
                    logger.debug(f"QR pairing attempt on {endpoint} failed: {e}")
            time.sleep(poll_interval_s)
        raise TimeoutError("Timed out waiting for phone to scan the Wireless Debugging QR code.")

    def enable_wifi_from_usb(self, port: int = 5555) -> str:
        """Switches a USB-connected phone to ADB over TCP/IP and connects wirelessly."""
        devices = self.list_devices(discover_wireless=False)
        usb_dev = next(
            (
                d
                for d in devices
                if d["status"] == "device"
                and not self._is_emulator_serial(str(d["serial"]))
                and not self._is_wireless_serial(str(d["serial"]))
            ),
            None,
        )
        if usb_dev is None:
            raise RuntimeError("No USB Android device detected. Plug in your phone via USB first.")
        usb_serial = str(usb_dev["serial"])
        self.serial = usb_serial
        ip = self._query_usb_wifi_ip()
        if not ip:
            raise RuntimeError(
                "Could not determine phone Wi-Fi IP. Ensure the phone is connected to Wi-Fi."
            )
        self.run_cmd(["tcpip", str(port)], timeout=10)
        endpoint = f"{ip}:{port}"
        last_err: Exception | None = None
        for _ in range(4):
            time.sleep(1.0)
            try:
                return self.connect_device(endpoint)
            except Exception as e:
                last_err = e
        raise RuntimeError(
            f"Enabled tcpip {port} on {usb_serial} but failed to connect to {endpoint}: {last_err}"
        )

    def _query_usb_wifi_ip(self) -> str | None:
        for cmd in (
            ["shell", "ip", "-f", "inet", "addr", "show", "wlan0"],
            ["shell", "ip", "route"],
        ):
            try:
                out = self.run_cmd(cmd, timeout=4)
            except Exception as e:
                logger.debug(f"Wi-Fi IP probe failed for {cmd}: {e}")
                continue
            m = re.search(r"(?:inet|src)\s+(\d+\.\d+\.\d+\.\d+)", out)
            if m and not m.group(1).startswith("127."):
                return m.group(1)
        return None

    def connect_device(self, serial: str) -> str:
        """Connects to an explicit serial (auto-running `adb connect` for wireless IP:port targets)."""
        if self._is_wireless_serial(serial):
            existing = {d["serial"] for d in self.list_devices() if d["status"] == "device"}
            if serial not in existing:
                res = self.run_cmd(["connect", serial], timeout=5)
                if "connected" not in res.lower():
                    raise RuntimeError(f"Unable to connect to wireless device {serial}: {res}")
        self.serial = serial
        if self._is_wireless_serial(serial):
            self.device_id = self._query_device_id() or self.device_id
            self._save_wireless_endpoint(serial, device_id=self.device_id)
        self.get_screen_size(force_refresh=True)
        return serial

    def probe_and_connect_emulators(self) -> list[str]:
        """Probes standard emulator loopback ports on localhost and connects if open."""
        return [
            f"127.0.0.1:{port}"
            for port in self.COMMON_EMULATOR_PORTS
            if self._probe_tcp_and_connect("127.0.0.1", port, timeout=0.04)
        ]

    def auto_connect(self) -> str:
        """
        Finds the best available authorized device and connects to it.
        Automatically discovers Wi-Fi Wireless Debugging phones on the same LAN as well as
        USB devices and local emulators.
        """
        preferred_serial = self.serial
        devices = self.list_devices(discover_wireless=True)
        authorized = [d for d in devices if d["status"] == "device"]
        if not authorized:
            # Probe common local emulator ports (BlueStacks, LDPlayer, MuMu, Nox, AVD)
            self.probe_and_connect_emulators()
            devices = self.list_devices()
            authorized = [d for d in devices if d["status"] == "device"]

        if not authorized:
            if any(d["status"] == "unauthorized" for d in devices):
                raise RuntimeError(
                    "Device found but unauthorized. Please check your phone display and allow USB debugging!"
                )
            raise RuntimeError(
                "No Android device or emulator detected. Connect via USB, enable Wireless Debugging on the same Wi-Fi, or start your emulator with ADB enabled."
            )

        # Selection priority:
        # 1. Explicit preferred serial from config if online
        # 2. Same physical device (matched by ro.serialno) if its IP/port changed after reboot
        # 3. Physical device (USB or Wi-Fi phone on LAN) over localhost emulator
        # 4. First authorized device
        preferred_device_id = self.device_id or (
            self._lookup_cached_device_id(preferred_serial) if preferred_serial else None
        )
        chosen = None
        if preferred_serial:
            chosen = next((d for d in authorized if d["serial"] == preferred_serial), None)
        if chosen is None and preferred_device_id:
            chosen = self._match_device_by_id(authorized, preferred_device_id)
        if chosen is None:
            chosen = next(
                (d for d in authorized if not self._is_emulator_serial(str(d["serial"]))),
                authorized[0],
            )

        self.serial = str(chosen["serial"])
        if self._is_wireless_serial(self.serial):
            self.device_id = self._query_device_id() or preferred_device_id
            self._save_wireless_endpoint(self.serial, device_id=self.device_id)
        self.get_screen_size(force_refresh=True)
        return self.serial

    def _match_device_by_id(
        self, authorized: list[dict[str, Any]], target_device_id: str
    ) -> dict[str, Any] | None:
        prev_serial = self.serial
        try:
            for dev in authorized:
                serial = str(dev["serial"])
                if not self._is_wireless_serial(serial):
                    continue
                self.serial = serial
                if self._query_device_id() == target_device_id:
                    return dev
        finally:
            self.serial = prev_serial
        return None

    def _try_reconnect_wireless(self) -> bool:
        """Attempts to rediscover and rebind a rebooted/disconnected wireless device."""
        if self._reconnecting or not self.serial or not self._is_wireless_serial(self.serial):
            return False
        self._reconnecting = True
        old_serial = self.serial
        target_id = self.device_id or self._lookup_cached_device_id(old_serial)
        try:
            self._close_shell()
            with contextlib.suppress(Exception):
                self.run_cmd(["disconnect", old_serial], timeout=3)
            self.probe_and_connect_wireless()
            devices = self.list_devices(discover_wireless=False)
            wireless_online = [
                d
                for d in devices
                if d["status"] == "device" and self._is_wireless_serial(str(d["serial"]))
            ]
            if not wireless_online:
                return False
            chosen = (
                self._match_device_by_id(wireless_online, target_id) if target_id else None
            ) or wireless_online[0]
            self.serial = str(chosen["serial"])
            self.device_id = self._query_device_id() or target_id
            self._save_wireless_endpoint(self.serial, device_id=self.device_id)
            self._screen_size = None
            logger.info(f"Reconnected wireless device {old_serial} -> {self.serial}")
        except Exception as e:
            logger.debug(f"Wireless reconnect failed for {old_serial}: {e}")
            self.serial = old_serial
            return False
        else:
            return True
        finally:
            self._reconnecting = False

    def get_screen_size(self, force_refresh: bool = False) -> tuple[int, int]:
        """Returns (width, height) of the device screen."""
        if self._screen_size and not force_refresh:
            return self._screen_size
        out = self.run_cmd(["shell", "wm", "size"])
        # Expected output like: "Physical size: 1080x2400"
        for line in out.splitlines():
            if "size:" in line:
                dims = line.split(":")[-1].strip().split("x")
                self._screen_size = (int(dims[0]), int(dims[1]))
                return self._screen_size
        raise RuntimeError(f"Unable to determine screen resolution: {out}")

    def _ensure_shell(self) -> subprocess.Popen[Any]:
        """Ensures a persistent interactive adb shell process is active for sub-5ms input commands."""
        with self._shell_lock:
            if self._shell_proc is not None and self._shell_proc.poll() is None:
                return self._shell_proc

            cmd = self._build_cmd(["shell"])
            self._shell_proc = subprocess.Popen(
                cmd,
                stdin=subprocess.PIPE,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                text=True,
                bufsize=1,
                env=sanitize_process_env(),
            )
            return self._shell_proc

    def _close_shell(self) -> None:
        """Closes the persistent interactive shell process."""
        with self._shell_lock:
            if self._shell_proc is not None:
                try:
                    if self._shell_proc.stdin is not None:
                        self._shell_proc.stdin.close()
                    self._shell_proc.terminate()
                    self._shell_proc.wait(timeout=0.5)
                except (OSError, subprocess.SubprocessError) as e:
                    logger.debug(f"Error closing persistent ADB shell: {e}")
                self._shell_proc = None

    def tap_fast(self, x: int, y: int, delay_after: float = 0.0) -> None:
        """Sends a tap event to coordinates (x, y) via persistent shell (< 5ms)."""
        try:
            proc = self._ensure_shell()
            with self._shell_lock:
                if proc.stdin is not None:
                    proc.stdin.write(f"input tap {int(x)} {int(y)}\n")
                    proc.stdin.flush()
        except Exception as e:
            logger.debug(f"tap_fast via persistent shell failed ({e}), falling back to run_cmd")
            self._close_shell()
            self.run_cmd(["shell", "input", "tap", str(int(x)), str(int(y))])

        if delay_after > 0:
            time.sleep(delay_after)

    def tap_burst(self, coords: list[tuple[int, int]], interval_ms: int = 60) -> None:
        """Executes a rapid sequence of taps to quickly skip animations/popups."""
        if not coords:
            return
        delay_sec = interval_ms / 1000.0 if interval_ms > 0 else 0.0
        try:
            proc = self._ensure_shell()
            with self._shell_lock:
                if proc.stdin is not None:
                    for x, y in coords:
                        proc.stdin.write(f"input tap {int(x)} {int(y)}\n")
                    proc.stdin.flush()
        except Exception as e:
            logger.debug(f"tap_burst fast shell failed ({e}), falling back to sequential tap")
            self._close_shell()
            for x, y in coords:
                self.tap(x, y, delay_after=delay_sec)
            return

        if delay_sec > 0:
            time.sleep(delay_sec)

    def tap(self, x: int, y: int, delay_after: float = 0.5) -> None:
        """Sends a tap event to coordinates (x, y) using persistent shell when available."""
        self.tap_fast(x, y, delay_after=delay_after)

    def tap_ratio(self, rx: float, ry: float, delay_after: float = 0.5) -> None:
        """Taps screen using relative coordinates (0.0 to 1.0)."""
        w, h = self.get_screen_size()
        self.tap(int(w * rx), int(h * ry), delay_after)

    def swipe(
        self, x1: int, y1: int, x2: int, y2: int, duration_ms: int = 300, delay_after: float = 0.5
    ) -> None:
        """Simulates a swipe gesture using persistent shell when available."""
        try:
            proc = self._ensure_shell()
            with self._shell_lock:
                if proc.stdin is not None:
                    proc.stdin.write(
                        f"input swipe {int(x1)} {int(y1)} {int(x2)} {int(y2)} {int(duration_ms)}\n"
                    )
                    proc.stdin.flush()
        except Exception as e:
            logger.debug(f"swipe via persistent shell failed ({e}), falling back to run_cmd")
            self._close_shell()
            self.run_cmd(
                [
                    "shell",
                    "input",
                    "swipe",
                    str(int(x1)),
                    str(int(y1)),
                    str(int(x2)),
                    str(int(y2)),
                    str(duration_ms),
                ]
            )
        total_delay = (duration_ms / 1000.0) if duration_ms > 0 else 0.0
        if delay_after > 0:
            total_delay += delay_after
        if total_delay > 0:
            time.sleep(total_delay)

    def key_back(self) -> None:
        """Presses the Android back button (KEYCODE_BACK = 4)."""
        self.run_cmd(["shell", "input", "keyevent", "4"])

    def key_home(self) -> None:
        """Presses the Android home button (KEYCODE_HOME = 3)."""
        self.run_cmd(["shell", "input", "keyevent", "3"])

    def screencap(self) -> np.ndarray:
        """Captures device screen directly into an OpenCV BGR image without disk I/O."""
        return self._screencap_impl(allow_reconnect=True)

    def _screencap_impl(self, *, allow_reconnect: bool = True) -> np.ndarray:
        # Fast raw screencap (up to 3x faster than PNG compression on mobile CPU)
        try:
            cmd = self._build_cmd(["exec-out", "screencap"])
            proc = subprocess.run(
                cmd, capture_output=True, env=sanitize_process_env(), timeout=8, check=False
            )
            raw = proc.stdout
            if proc.returncode == 0 and len(raw) >= 16:
                w, h, _fmt = np.frombuffer(raw[:12], dtype=np.int32)
                expected_bytes = int(w) * int(h) * 4
                if len(raw) >= 16 + expected_bytes and w > 0 and h > 0:
                    ih, iw = int(h), int(w)
                    img_raw = np.frombuffer(raw[16 : 16 + expected_bytes], dtype=np.uint8).reshape(
                        (ih, iw, 4)
                    )
                    with self._frame_lock:
                        if (
                            self._frame_buffer is None
                            or self._frame_buffer.shape != (ih, iw, 3)
                            or not self._frame_buffer.flags.c_contiguous
                        ):
                            self._frame_buffer = np.empty((ih, iw, 3), dtype=np.uint8)
                        cv2.cvtColor(img_raw, cv2.COLOR_RGBA2BGR, dst=self._frame_buffer)
                        return self._frame_buffer.copy()
        except Exception as e:
            logger.debug(f"Fast raw screencap failed, falling back to PNG: {e}")

        # Fallback to standard PNG screencap
        cmd = self._build_cmd(["exec-out", "screencap", "-p"])
        proc = subprocess.run(cmd, capture_output=True, env=sanitize_process_env(), check=False)
        if proc.returncode != 0 or not proc.stdout:
            stderr = proc.stderr.decode("utf-8", errors="ignore")
            if (
                allow_reconnect
                and self.serial
                and self._is_wireless_serial(self.serial)
                and self._is_device_lost_error(stderr)
                and self._try_reconnect_wireless()
            ):
                return self._screencap_impl(allow_reconnect=False)
            raise RuntimeError(f"Screen capture failed: {stderr}")

        # Decode raw PNG bytes to OpenCV image
        img_array = np.frombuffer(proc.stdout, dtype=np.uint8)
        img = cv2.imdecode(img_array, cv2.IMREAD_COLOR)
        if img is None:
            raise RuntimeError("Decoding screenshot image buffer failed.")
        return img

    def is_app_running(self, package_name: str) -> bool:
        """Checks if package is running in the foreground."""
        out = self.run_cmd(["shell", "dumpsys", "window", "windows"])
        return package_name in out

    def launch_app(self, package_name: str) -> None:
        """Launches the app using monkey or intent."""
        self.run_cmd(
            ["shell", "monkey", "-p", package_name, "-c", "android.intent.category.LAUNCHER", "1"]
        )

    def start_scrcpy(
        self, scrcpy_path: str = "scrcpy", extra_args: list[str] | None = None
    ) -> bool:
        """Starts a scrcpy mirror window in background."""
        if self._scrcpy_proc and self._scrcpy_proc.poll() is None:
            return True  # Already running

        resolved = self.resolve_executable(scrcpy_path)
        cmd = [resolved]
        if self.serial:
            cmd.extend(["-s", self.serial])
        cmd.extend(["--window-title", f"Dokkan Battle - {self.serial or 'Default'}"])
        if extra_args:
            cmd.extend(extra_args)

        try:
            self._scrcpy_proc = subprocess.Popen(
                cmd,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                env=sanitize_process_env(),
            )
        except FileNotFoundError:
            return False
        else:
            return True

    def stop_scrcpy(self) -> None:
        """Stops running scrcpy process."""
        if self._scrcpy_proc and self._scrcpy_proc.poll() is None:
            self._scrcpy_proc.terminate()
            self._scrcpy_proc = None

    def close(self) -> None:
        """Terminates background persistent shell and screen mirror processes."""
        self._close_shell()
        self.stop_scrcpy()

    def __del__(self) -> None:
        with contextlib.suppress(Exception):
            self._close_shell()
