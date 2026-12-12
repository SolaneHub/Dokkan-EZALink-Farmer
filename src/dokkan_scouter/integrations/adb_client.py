from __future__ import annotations

import contextlib
import logging
import os
import shutil
import subprocess
import threading
import time
from typing import TYPE_CHECKING, Any, ClassVar, Protocol, cast, runtime_checkable

if TYPE_CHECKING:
    from collections.abc import Callable

import cv2
import numpy as np

from dokkan_scouter.core.system_tools import (
    ToolLocator,
    sanitize_process_env,
)
from dokkan_scouter.integrations import adb_discovery

logger = logging.getLogger(__name__)

_ADB_CMD_ERRORS = (OSError, RuntimeError, TimeoutError, subprocess.SubprocessError)
_SHELL_IO_ERRORS = (OSError, ValueError, subprocess.SubprocessError)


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

    COMMON_EMULATOR_PORTS: ClassVar[list[int]] = adb_discovery.COMMON_EMULATOR_PORTS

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

        which = shutil.which(name)
        return which or name

    def __init__(
        self,
        serial: str | None = None,
        adb_path: str = "adb",
        *,
        run_fn: Callable[..., Any] | None = None,
        popen_fn: Callable[..., Any] | None = None,
        resolve_executable_fn: Callable[[str], str] | None = None,
    ) -> None:
        self._resolve_executable = resolve_executable_fn or self.resolve_executable
        self._run_fn = run_fn
        self._popen_fn = popen_fn
        self.adb_path = self._resolve_executable(adb_path)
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
            res = (self._run_fn or subprocess.run)(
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
                and adb_discovery.is_wireless_serial(self.serial)
                and self._is_device_lost_error(stderr)
                and self._try_reconnect_wireless()
            ):
                return self._run_cmd_impl(args, timeout=timeout, allow_reconnect=False)
            raise RuntimeError(f"ADB command failed ({' '.join(cmd)}): {stderr}") from e
        except subprocess.TimeoutExpired as e:
            raise TimeoutError(f"ADB command timed out ({' '.join(cmd)}) after {timeout}s") from e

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

    def _query_device_id(self) -> str | None:
        """Queries the stable hardware serial (`ro.serialno`) for the active device."""
        if not self.serial:
            return None
        try:
            out = self.run_cmd(["shell", "getprop", "ro.serialno"], timeout=4).strip()
        except _ADB_CMD_ERRORS as e:
            logger.debug(f"Could not query ro.serialno for {self.serial}: {e}")
            return None
        return out or None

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

    @staticmethod
    def parse_mdns_services_output(
        out: str, service_type: str = "_adb-tls-connect._tcp"
    ) -> list[str]:
        return adb_discovery.parse_mdns_services_output(out, service_type=service_type)

    @staticmethod
    def build_wireless_qr_payload(
        service_name: str | None = None, password: str | None = None
    ) -> tuple[str, str, str]:
        return adb_discovery.build_wireless_qr_payload(service_name=service_name, password=password)

    @staticmethod
    def render_qr_terminal(payload: str) -> str:
        return adb_discovery.render_qr_terminal(payload)

    def list_devices(self, discover_wireless: bool = False) -> list[dict[str, Any]]:
        """Lists connected devices with their serial, model, and status."""
        devices = self._parse_devices_output(self.run_cmd(["devices", "-l"]))
        if discover_wireless:
            adb_discovery.cleanup_offline_wireless(self.run_cmd, devices)
            has_wireless = any(
                d["status"] == "device" and adb_discovery.is_wireless_serial(d["serial"])
                for d in devices
            )
            if not has_wireless and self.probe_and_connect_wireless():
                devices = self._parse_devices_output(self.run_cmd(["devices", "-l"]))
        return devices

    def probe_and_connect_wireless(self) -> list[str]:
        """Discovers and connects to paired Android phones on the same Wi-Fi network."""
        return adb_discovery.probe_and_connect_wireless(self.run_cmd, device_id=self.device_id)

    def probe_and_connect_emulators(self) -> list[str]:
        """Probes standard emulator loopback ports on localhost and connects if open."""
        return adb_discovery.probe_and_connect_emulators(self.run_cmd, self.COMMON_EMULATOR_PORTS)

    def discover_pairing_endpoints(self, timeout_s: float = 0.7) -> list[tuple[str, str]]:
        """Discovers active `_adb-tls-pairing._tcp` endpoints as `(instance, ip:port)` pairs."""
        return adb_discovery.discover_pairing_endpoints(self.run_cmd, timeout_s=timeout_s)

    def pair_wireless(self, host_port: str, pairing_code: str) -> str:
        """Pairs with an Android device over Wi-Fi using Wireless Debugging pairing code."""
        out = self.run_cmd(["pair", host_port.strip(), pairing_code.strip()], timeout=15)
        if "successfully paired" not in out.lower():
            raise RuntimeError(f"Wireless pairing failed: {out}")
        self.probe_and_connect_wireless()
        return out

    def pair_wireless_auto(self, pairing_code: str, *, wait_timeout_s: float = 15.0) -> str:
        """Auto-discovers the pairing endpoint via mDNS and pairs using only the 6-digit code."""
        return adb_discovery.pair_wireless_auto(
            self.discover_pairing_endpoints,
            self.pair_wireless,
            pairing_code,
            wait_timeout_s=wait_timeout_s,
        )

    def pair_wireless_qr(
        self,
        service_name: str,
        password: str,
        *,
        timeout_s: float = 60.0,
        poll_interval_s: float = 0.8,
    ) -> str:
        """Waits for the phone to scan the QR code, then pairs and connects automatically."""
        return adb_discovery.pair_wireless_qr(
            self.discover_pairing_endpoints,
            self.pair_wireless,
            service_name,
            password,
            timeout_s=timeout_s,
            poll_interval_s=poll_interval_s,
        )

    def enable_wifi_from_usb(self, port: int = 5555) -> str:
        """Switches a USB-connected phone to ADB over TCP/IP and connects wirelessly."""
        return adb_discovery.enable_wifi_from_usb(self, port=port)

    def connect_device(self, serial: str) -> str:
        """Connects to an explicit serial (auto-running `adb connect` for wireless IP:port targets)."""
        if adb_discovery.is_wireless_serial(serial):
            existing = {d["serial"] for d in self.list_devices() if d["status"] == "device"}
            if serial not in existing:
                res = self.run_cmd(["connect", serial], timeout=5)
                if "connected" not in res.lower():
                    raise RuntimeError(f"Unable to connect to wireless device {serial}: {res}")
        self.serial = serial
        if adb_discovery.is_wireless_serial(serial):
            self.device_id = self._query_device_id() or self.device_id
            adb_discovery.save_wireless_endpoint(serial, device_id=self.device_id)
        self.get_screen_size(force_refresh=True)
        return serial

    def auto_connect(self) -> str:
        """Finds the best available authorized device and connects to it."""
        preferred_serial = self.serial
        devices = self.list_devices(discover_wireless=True)
        authorized = [d for d in devices if d["status"] == "device"]
        if not authorized:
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

        preferred_device_id = self.device_id or (
            adb_discovery.lookup_cached_device_id(preferred_serial) if preferred_serial else None
        )
        chosen = None
        if preferred_serial:
            chosen = next((d for d in authorized if d["serial"] == preferred_serial), None)
        if chosen is None and preferred_device_id:
            chosen = self._match_device_by_id(authorized, preferred_device_id)
        if chosen is None:
            chosen = next(
                (d for d in authorized if not adb_discovery.is_emulator_serial(str(d["serial"]))),
                authorized[0],
            )

        self.serial = str(chosen["serial"])
        if adb_discovery.is_wireless_serial(self.serial):
            self.device_id = self._query_device_id() or preferred_device_id
            adb_discovery.save_wireless_endpoint(self.serial, device_id=self.device_id)
        self.get_screen_size(force_refresh=True)
        return self.serial

    def _match_device_by_id(
        self, authorized: list[dict[str, Any]], target_device_id: str
    ) -> dict[str, Any] | None:
        prev_serial = self.serial
        try:
            for dev in authorized:
                serial = str(dev["serial"])
                if not adb_discovery.is_wireless_serial(serial):
                    continue
                self.serial = serial
                if self._query_device_id() == target_device_id:
                    return dev
        finally:
            self.serial = prev_serial
        return None

    def _try_reconnect_wireless(self) -> bool:
        """Attempts to rediscover and rebind a rebooted/disconnected wireless device."""
        if (
            self._reconnecting
            or not self.serial
            or not adb_discovery.is_wireless_serial(self.serial)
        ):
            return False
        self._reconnecting = True
        old_serial = self.serial
        target_id = self.device_id or adb_discovery.lookup_cached_device_id(old_serial)
        try:
            self._close_shell()
            with contextlib.suppress(*_ADB_CMD_ERRORS):
                self.run_cmd(["disconnect", old_serial], timeout=3)
            self.probe_and_connect_wireless()
            devices = self.list_devices(discover_wireless=False)
            wireless_online = [
                d
                for d in devices
                if d["status"] == "device" and adb_discovery.is_wireless_serial(str(d["serial"]))
            ]
            if not wireless_online:
                return False
            chosen = (
                self._match_device_by_id(wireless_online, target_id) if target_id else None
            ) or wireless_online[0]
            self.serial = str(chosen["serial"])
            self.device_id = self._query_device_id() or target_id
            adb_discovery.save_wireless_endpoint(self.serial, device_id=self.device_id)
            self._screen_size = None
            logger.info(f"Reconnected wireless device {old_serial} -> {self.serial}")
        except _ADB_CMD_ERRORS as e:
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
            proc = cast(
                "subprocess.Popen[Any]",
                (self._popen_fn or subprocess.Popen)(
                    cmd,
                    stdin=subprocess.PIPE,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    text=True,
                    bufsize=1,
                    env=sanitize_process_env(),
                ),
            )
            self._shell_proc = proc
            return proc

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
        except _SHELL_IO_ERRORS as e:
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
        except _SHELL_IO_ERRORS as e:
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
        except _SHELL_IO_ERRORS as e:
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
            proc = (self._run_fn or subprocess.run)(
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
        except (OSError, ValueError, subprocess.SubprocessError, cv2.error) as e:
            logger.debug(f"Fast raw screencap failed, falling back to PNG: {e}")

        # Fallback to standard PNG screencap
        cmd = self._build_cmd(["exec-out", "screencap", "-p"])
        proc = (self._run_fn or subprocess.run)(
            cmd, capture_output=True, env=sanitize_process_env(), check=False
        )
        if proc.returncode != 0 or not proc.stdout:
            stderr = proc.stderr.decode("utf-8", errors="ignore")
            if (
                allow_reconnect
                and self.serial
                and adb_discovery.is_wireless_serial(self.serial)
                and self._is_device_lost_error(stderr)
                and self._try_reconnect_wireless()
            ):
                return self._screencap_impl(allow_reconnect=False)
            raise RuntimeError(f"Screen capture failed: {stderr}")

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
        self._scrcpy_proc, started = adb_discovery.start_scrcpy(
            self._scrcpy_proc,
            resolve_executable=self._resolve_executable,
            serial=self.serial,
            scrcpy_path=scrcpy_path,
            extra_args=extra_args,
            popen_fn=self._popen_fn,
        )
        return started

    def stop_scrcpy(self) -> None:
        """Stops running scrcpy process."""
        adb_discovery.stop_scrcpy(self._scrcpy_proc)
        self._scrcpy_proc = None

    def close(self) -> None:
        """Terminates background persistent shell and screen mirror processes."""
        self._close_shell()
        self.stop_scrcpy()

    def __del__(self) -> None:
        with contextlib.suppress(OSError, RuntimeError, AttributeError, subprocess.SubprocessError):
            self._close_shell()
