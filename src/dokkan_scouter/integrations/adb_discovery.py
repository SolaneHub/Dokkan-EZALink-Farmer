"""ADB device discovery, wireless pairing/cache, mDNS/Bonjour, and scrcpy launcher."""

from __future__ import annotations

import io
import json
import logging
import os
import re
import secrets
import socket
import subprocess
import sys
import time
from typing import TYPE_CHECKING, Any, Protocol, cast

import segno

from dokkan_scouter.core.system_tools import (
    AppPaths,
    atomic_write_json,
    sanitize_process_env,
)

if TYPE_CHECKING:
    from collections.abc import Callable, Sequence

logger = logging.getLogger(__name__)

COMMON_EMULATOR_PORTS: list[int] = [
    5555,  # BlueStacks, LDPlayer, default ADB over TCP
    5554,  # Android Studio AVD
    7555,  # MuMu Player 6/X
    16384,  # MuMu Player 12
    62001,  # NoxPlayer
    21503,  # MEmu Play
    5556,  # Multi-instance emulator 2
    5558,  # Multi-instance emulator 3
]

_ADB_CMD_ERRORS = (OSError, RuntimeError, TimeoutError, subprocess.SubprocessError)


class _DiscoveryClient(Protocol):
    serial: str | None

    def list_devices(self, discover_wireless: bool = False) -> list[dict[str, Any]]: ...

    def run_cmd(self, args: list[str], timeout: int = 15) -> str: ...

    def connect_device(self, serial: str) -> str: ...


def is_emulator_serial(serial: str) -> bool:
    """Returns True if serial belongs to a local emulator."""
    return serial.startswith(("emulator-", "127.0.0.1:", "localhost:"))


def is_wireless_serial(serial: str) -> bool:
    """Returns True if serial is a non-emulator wireless ADB endpoint."""
    if is_emulator_serial(serial):
        return False
    return "_adb-tls-connect._tcp" in serial or bool(re.match(r"^\d+\.\d+\.\d+\.\d+:\d+$", serial))


def get_wireless_cache_path() -> str:
    """Returns the path to the persisted wireless devices JSON cache."""
    return os.path.join(AppPaths.get_base_dir(), "wireless_devices.json")


def load_wireless_cache() -> list[dict[str, Any]]:
    """Loads cached wireless ADB endpoints from disk."""
    path = get_wireless_cache_path()
    if not os.path.exists(path):
        return []
    try:
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, json.JSONDecodeError, ValueError):
        return []
    return cast("list[dict[str, Any]]", data) if isinstance(data, list) else []


def save_wireless_endpoint(
    serial: str,
    ip: str | None = None,
    port: int | None = None,
    device_id: str | None = None,
) -> None:
    """Persists a recently connected wireless endpoint (up to 5 most recent)."""
    if not ip:
        m = re.match(r"^(\d+\.\d+\.\d+\.\d+):(\d+)$", serial)
        if m:
            ip = m.group(1)
            port = int(m.group(2))
    if not ip:
        return
    path = get_wireless_cache_path()
    entries = load_wireless_cache()
    updated = [
        e
        for e in entries
        if e.get("ip") != ip and (not device_id or e.get("device_id") != device_id)
    ]
    updated.insert(
        0,
        {
            "ip": ip,
            "port": port or 5555,
            "serial": serial,
            "device_id": device_id,
            "ts": int(time.time()),
        },
    )
    try:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        atomic_write_json(path, updated[:5])
    except (OSError, TypeError, ValueError) as e:
        logger.debug(f"Could not save wireless cache: {e}")


def lookup_cached_device_id(serial: str) -> str | None:
    """Looks up the cached hardware `ro.serialno` for a wireless serial."""
    for entry in load_wireless_cache():
        if entry.get("serial") == serial and isinstance(entry.get("device_id"), str):
            return str(entry["device_id"])
    return None


def cleanup_offline_wireless(run_cmd: Callable[..., str], devices: list[dict[str, Any]]) -> None:
    """Disconnects stale `offline` wireless entries left after a phone reboot."""
    for dev in devices:
        serial = str(dev.get("serial", ""))
        if dev.get("status") == "offline" and is_wireless_serial(serial):
            try:
                run_cmd(["disconnect", serial], timeout=3)
            except _ADB_CMD_ERRORS as e:
                logger.debug(f"Failed to disconnect stale wireless {serial}: {e}")


def parse_mdns_services_entries(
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


def parse_mdns_services_output(out: str, service_type: str = "_adb-tls-connect._tcp") -> list[str]:
    """Parses `adb mdns services` output into connectable endpoints."""
    return [endpoint for _, endpoint in parse_mdns_services_entries(out, service_type=service_type)]


def resolve_ipv4_endpoint(host: str, port: int, fallback: str) -> str:
    """Resolves a hostname to an IPv4 `ip:port` endpoint, returning fallback on failure."""
    try:
        infos = socket.getaddrinfo(host, port, socket.AF_INET, socket.SOCK_STREAM)
        if infos:
            return f"{infos[0][4][0]}:{port}"
    except OSError as e:
        logger.debug(f"IPv4 resolution failed for {host}:{port} ({e}); using {fallback}")
    return fallback


def lookup_bonjour_instance(inst: str, service_type: str = "_adb-tls-connect._tcp") -> str | None:
    """Resolves a single macOS Bonjour instance via `dns-sd -L`."""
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
            return resolve_ipv4_endpoint(host, port, endpoint)
    except (OSError, ValueError, subprocess.SubprocessError) as e:
        logger.debug(f"Bonjour lookup failed for {inst}: {e}")
    return None


def browse_macos_bonjour_wireless(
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
    except (OSError, subprocess.SubprocessError) as e:
        logger.debug(f"Bonjour browse failed: {e}")
        return []

    endpoints: list[str] = []
    for inst in instances:
        endpoint = lookup_bonjour_instance(inst, service_type=service_type)
        if endpoint and endpoint not in endpoints:
            endpoints.append(endpoint)
    return endpoints


def try_adb_connect(run_cmd: Callable[..., str], endpoint: str, timeout: int = 4) -> bool:
    """Attempts `adb connect <endpoint>` and returns True if connected."""
    try:
        res = run_cmd(["connect", endpoint], timeout=timeout)
    except _ADB_CMD_ERRORS as e:
        logger.debug(f"Wireless connect failed for {endpoint}: {e}")
        return False
    return "connected" in res.lower()


def _default_tcp_probe(ip: str, port: int, timeout: float) -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.settimeout(timeout)
        return s.connect_ex((ip, port)) == 0


def probe_tcp_and_connect(
    run_cmd: Callable[..., str],
    ip: str,
    port: int,
    *,
    timeout: float,
    tcp_probe: Callable[[str, int, float], bool] | None = None,
) -> bool:
    """Probes TCP reachability before invoking `adb connect`."""
    probe_fn = tcp_probe or _default_tcp_probe
    try:
        if probe_fn(ip, port, timeout):
            return try_adb_connect(run_cmd, f"{ip}:{port}", timeout=4)
    except (OSError, subprocess.SubprocessError) as e:
        logger.debug(f"TCP probe/connect failed for {ip}:{port}: {e}")
    return False


def probe_and_connect_wireless(
    run_cmd: Callable[..., str],
    *,
    device_id: str | None = None,
    tcp_probe: Callable[[str, int, float], bool] | None = None,
    bonjour_fn: Callable[[], list[str]] | None = None,
) -> list[str]:
    """Discovers and connects to paired Android phones on the same Wi-Fi network."""
    connected: list[str] = []
    candidates: list[str] = []

    # 1. Standard cross-platform ADB mDNS discovery
    try:
        mdns_out = run_cmd(["mdns", "services"], timeout=3)
        for ep in parse_mdns_services_output(mdns_out):
            if ep not in candidates:
                candidates.append(ep)
    except _ADB_CMD_ERRORS as e:
        logger.debug(f"adb mdns services unavailable: {e}")

    # 2. macOS Bonjour fallback if ADB's mDNS daemon missed broadcasts
    if not candidates and sys.platform == "darwin":
        discover_bonjour = bonjour_fn or browse_macos_bonjour_wireless
        for ep in discover_bonjour():
            if ep not in candidates:
                candidates.append(ep)

    # 3. Attempt connection to mDNS-discovered wireless endpoints
    for ep in candidates:
        if try_adb_connect(run_cmd, ep):
            connected.append(ep)
            save_wireless_endpoint(ep, device_id=device_id)

    # 4. Probe cached wireless IPs (e.g. tcpip 5555 or last known port) if still none connected
    if not connected:
        for entry in load_wireless_cache():
            ip = entry.get("ip")
            if not ip:
                continue
            ports_to_try: list[int] = []
            for p in (entry.get("port"), 5555):
                if isinstance(p, int) and p > 0 and p not in ports_to_try:
                    ports_to_try.append(p)
            for port in ports_to_try:
                ep = f"{ip}:{port}"
                if ep not in candidates and probe_tcp_and_connect(
                    run_cmd, ip, port, timeout=0.12, tcp_probe=tcp_probe
                ):
                    connected.append(ep)
                    save_wireless_endpoint(ep, ip=ip, port=port, device_id=device_id)
                    break

    return connected


def probe_and_connect_emulators(
    run_cmd: Callable[..., str],
    ports: Sequence[int] = COMMON_EMULATOR_PORTS,
    *,
    tcp_probe: Callable[[str, int, float], bool] | None = None,
) -> list[str]:
    """Probes standard emulator loopback ports on localhost and connects if open."""
    return [
        f"127.0.0.1:{port}"
        for port in ports
        if probe_tcp_and_connect(run_cmd, "127.0.0.1", port, timeout=0.04, tcp_probe=tcp_probe)
    ]


def discover_pairing_endpoints(
    run_cmd: Callable[..., str], timeout_s: float = 0.7
) -> list[tuple[str, str]]:
    """Discovers active `_adb-tls-pairing._tcp` endpoints as `(instance, ip:port)` pairs."""
    entries: list[tuple[str, str]] = []
    try:
        mdns_out = run_cmd(["mdns", "services"], timeout=3)
        entries.extend(parse_mdns_services_entries(mdns_out, service_type="_adb-tls-pairing._tcp"))
    except _ADB_CMD_ERRORS as e:
        logger.debug(f"adb mdns pairing discovery unavailable: {e}")
    if not entries and sys.platform == "darwin":
        entries.extend(
            ("", ep)
            for ep in browse_macos_bonjour_wireless(
                timeout_s=timeout_s, service_type="_adb-tls-pairing._tcp"
            )
        )
    return entries


def pair_wireless_auto(
    discover_fn: Callable[[], list[tuple[str, str]]],
    pair_fn: Callable[[str, str], str],
    pairing_code: str,
    *,
    wait_timeout_s: float = 15.0,
) -> str:
    """Auto-discovers the pairing endpoint via mDNS and pairs using only the 6-digit code."""
    code = pairing_code.strip()
    if not code:
        raise ValueError("Pairing code must not be empty.")
    deadline = time.monotonic() + wait_timeout_s
    while True:
        entries = discover_fn()
        if entries:
            last_err: Exception | None = None
            for _, endpoint in entries:
                try:
                    return pair_fn(endpoint, code)
                except _ADB_CMD_ERRORS as e:
                    last_err = e
            if last_err is not None:
                raise last_err
        if time.monotonic() >= deadline:
            raise RuntimeError(
                "No Wireless Debugging pairing service found on the local network. "
                "Open 'Pair device with pairing code' on your phone and retry."
            )
        time.sleep(0.8)


def build_wireless_qr_payload(
    service_name: str | None = None, password: str | None = None
) -> tuple[str, str, str]:
    """Generates `(service_name, password, qr_payload)` for Android Wireless Debugging QR pairing."""
    svc = service_name or f"ADB_WIFI_{secrets.token_hex(4)}"
    pwd = password or secrets.token_hex(6)
    payload = f"WIFI:T:ADB;S:{svc};P:{pwd};;"
    return svc, pwd, payload


def render_qr_terminal(payload: str) -> str:
    """Renders a compact Unicode block QR code suitable for terminal display."""
    buf = io.StringIO()
    segno.make(payload).terminal(out=buf, compact=True)
    return buf.getvalue()


def pair_wireless_qr(
    discover_fn: Callable[[], list[tuple[str, str]]],
    pair_fn: Callable[[str, str], str],
    service_name: str,
    password: str,
    *,
    timeout_s: float = 60.0,
    poll_interval_s: float = 0.8,
) -> str:
    """Waits for the phone to scan the QR code, then pairs and connects automatically."""
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        entries = discover_fn()
        matched = [ep for inst, ep in entries if service_name in inst] or [ep for _, ep in entries]
        for endpoint in matched:
            try:
                return pair_fn(endpoint, password)
            except _ADB_CMD_ERRORS as e:
                logger.debug(f"QR pairing attempt on {endpoint} failed: {e}")
        time.sleep(poll_interval_s)
    raise TimeoutError("Timed out waiting for phone to scan the Wireless Debugging QR code.")


def query_usb_wifi_ip(run_cmd: Callable[..., str]) -> str | None:
    """Queries the phone's Wi-Fi IPv4 address over an active USB ADB connection."""
    for cmd in (
        ["shell", "ip", "-f", "inet", "addr", "show", "wlan0"],
        ["shell", "ip", "route"],
    ):
        try:
            out = run_cmd(cmd, timeout=4)
        except _ADB_CMD_ERRORS as e:
            logger.debug(f"Wi-Fi IP probe failed for {cmd}: {e}")
            continue
        m = re.search(r"(?:inet|src)\s+(\d+\.\d+\.\d+\.\d+)", out)
        if m and not m.group(1).startswith("127."):
            return m.group(1)
    return None


def enable_wifi_from_usb(client: _DiscoveryClient, port: int = 5555) -> str:
    """Switches a USB-connected phone to ADB over TCP/IP and connects wirelessly."""
    devices = client.list_devices(discover_wireless=False)
    usb_dev = next(
        (
            d
            for d in devices
            if d["status"] == "device"
            and not is_emulator_serial(str(d["serial"]))
            and not is_wireless_serial(str(d["serial"]))
        ),
        None,
    )
    if usb_dev is None:
        raise RuntimeError("No USB Android device detected. Plug in your phone via USB first.")
    usb_serial = str(usb_dev["serial"])
    client.serial = usb_serial
    ip = query_usb_wifi_ip(client.run_cmd)
    if not ip:
        raise RuntimeError(
            "Could not determine phone Wi-Fi IP. Ensure the phone is connected to Wi-Fi."
        )
    client.run_cmd(["tcpip", str(port)], timeout=10)
    endpoint = f"{ip}:{port}"
    last_err: Exception | None = None
    for _ in range(4):
        time.sleep(1.0)
        try:
            return client.connect_device(endpoint)
        except _ADB_CMD_ERRORS as e:
            last_err = e
    raise RuntimeError(
        f"Enabled tcpip {port} on {usb_serial} but failed to connect to {endpoint}: {last_err}"
    )


def start_scrcpy(
    current_proc: subprocess.Popen[Any] | None,
    *,
    resolve_executable: Callable[[str], str],
    serial: str | None,
    scrcpy_path: str = "scrcpy",
    extra_args: list[str] | None = None,
    popen_fn: Callable[..., Any] | None = None,
) -> tuple[subprocess.Popen[Any] | None, bool]:
    """Starts a scrcpy mirror window in background, returning `(proc, started)`."""
    if current_proc and current_proc.poll() is None:
        return current_proc, True

    resolved = resolve_executable(scrcpy_path)
    cmd = [resolved]
    if serial:
        cmd.extend(["-s", serial])
    cmd.extend(["--window-title", f"Dokkan Battle - {serial or 'Default'}"])
    if extra_args:
        cmd.extend(extra_args)

    spawn: Callable[..., Any] = popen_fn or subprocess.Popen
    try:
        proc = cast(
            "subprocess.Popen[Any]",
            spawn(
                cmd,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                env=sanitize_process_env(),
            ),
        )
    except FileNotFoundError:
        return None, False
    return proc, True


def stop_scrcpy(proc: subprocess.Popen[Any] | None) -> None:
    """Stops a running scrcpy process if active."""
    if proc and proc.poll() is None:
        proc.terminate()
