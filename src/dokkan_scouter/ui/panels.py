from __future__ import annotations

from typing import Any, cast

from rich.console import Console
from rich.panel import Panel
from rich.table import Table
from rich.text import Text


def render_banner(console: Console | None = None) -> None:
    """Renders stylized welcome banner."""
    c = console or Console()
    banner = Text()
    banner.append(f"{'🔥 DOKKAN EZA & LINK LEVEL FARMER 🔥'}\n", style="bold red")
    banner.append(
        f"{'Extreme Z-Battle (Zeni 999) & Chamber of Spirit and Time (Links) | CLI & Discord'}\n",
        style="yellow",
    )
    banner.append("Type 'help' for available commands.", style="dim")
    c.print(Panel(banner, border_style="red", expand=False))


def render_help(console: Console | None = None) -> None:
    """Renders interactive command table."""
    c = console or Console()
    table = Table(title="Available Commands", border_style="cyan")
    table.add_column("Command", style="bold green")
    table.add_column("Parameters", style="italic")
    table.add_column("Description", style="white")

    table.add_row("devices", "", "List connected Android devices via USB/Wi-Fi")
    table.add_row(
        "connect",
        "[serial]",
        "Connect to device ('connect qr', 'connect pair [code]', 'connect wifi', or [serial])",
    )
    table.add_row("scrcpy", "", "Open scrcpy zero-latency screen mirroring")
    table.add_row("scrcpy-stop", "", "Close scrcpy window")
    table.add_row("inspect", "", "Capture screen and inspect current game state")
    table.add_row("shot", "[file.png]", "Save a game screenshot to disk")
    table.add_row(
        "eza", "[level=999]", "Start EZA Farming (select from DokkanDB or quick auto-farm)"
    )
    table.add_row(
        "link",
        "[runs] [--ur] [--lr] [--boost] [--meat]",
        "Start Link Level farming (interactive stage selection & UR/LR rarity filter)",
    )
    table.add_row(
        "stage / farm",
        "[runs] [--boost] [--meat]",
        "Repeat clear on manually selected stage until stamina runs out",
    )
    table.add_row(
        "challenge",
        "",
        "Autonomous Challenge & Mission Solver (Red Zone, SMB, multi-mission bundling & retry loop)",
    )
    table.add_row(
        "scan-box",
        "[max_cards] [--fresh]",
        "Autonomous OCR Box Scanner (reads in-game box, saves ~/.dokkan-scouter/user_box.json, logs in ~/.dokkan-scouter/box_scan.log)",
    )
    table.add_row(
        "enrich-box",
        "[box_path] [--force]",
        "Enrich user box JSON with category IDs, leader skills, and passive tags from DokkanDB",
    )
    table.add_row(
        "ai-run / endgame",
        "[stage_id]",
        "Autonomous AI Endgame Trial & Error run against Red/Blue Zone (with telemetry & retry)",
    )
    table.add_row(
        "ai / team",
        "[build|partner|status]",
        "AI Team Builder & Tactical Advisor (Qwen 2.5 / DeepSeek-R1)",
    )
    table.add_row(
        "discord", "[setup|run]", "Configure (setup) or start Discord bot remote controller"
    )
    table.add_row("doctor / check", "", "Run diagnostics for scrcpy, adb, OS, and devices")
    table.add_row("status", "", "Show bot summary and running task progress")
    table.add_row("stop", "", "Stop currently running task")
    table.add_row("pause", "", "Pause the running task")
    table.add_row("resume", "", "Resume paused task")
    table.add_row("exit / quit", "", "Exit the application")

    c.print(table)


def render_doctor(report: dict[str, Any], console: Console | None = None) -> None:
    """Renders comprehensive environment diagnostics."""
    c = console or Console()
    report = report or {}
    os_name = str(report.get("os") or "Unknown OS")
    table = Table(title=f"🩺 Dokkan-Scouter System Diagnostics ({os_name})", border_style="green")
    table.add_column("Component", style="bold")
    table.add_column("Status", style="white")
    table.add_column("Details / Path", style="dim")

    # Python
    python_mode = "Standalone / Bundled" if report.get("is_frozen") else "Source / Dev"
    py_ver = str(report.get("python_version") or "3.x")
    table.add_row(
        "Python",
        f"[green]{'✓ OK'}[/]",
        f"v{py_ver} ({python_mode})",
    )

    # ADB
    adb_info: dict[str, Any] = report.get("adb") or {}
    if adb_info.get("found"):
        adb_str = f"[green]{'✓ Found'}[/] ({adb_info.get('version', '')})"
        table.add_row("ADB", adb_str, str(adb_info.get("path", "")))
    else:
        table.add_row(
            "ADB",
            f"[red]{'✗ Missing'}[/]",
            "No adb binary detected",
        )

    # scrcpy
    scrcpy_info: dict[str, Any] = report.get("scrcpy") or {}
    if scrcpy_info.get("found"):
        scrcpy_str = f"[green]{'✓ Found'}[/] ({scrcpy_info.get('version', '')})"
        table.add_row("scrcpy", scrcpy_str, str(scrcpy_info.get("path", "")))
    else:
        table.add_row(
            "scrcpy",
            f"[yellow]{'⚠ Not Found'}[/]",
            "Video screen mirroring unavailable",
        )

    # Devices
    devs: list[Any] = report.get("devices") or []
    if devs:
        dev_parts: list[str] = []
        for d in devs:
            if isinstance(d, dict):
                d_dict = cast("dict[str, Any]", d)
                dev_parts.append(f"{d_dict.get('serial', '?')} ({d_dict.get('model', '?')})")
            else:
                dev_parts.append(f"{d} (?)")
        dev_str = ", ".join(dev_parts)
        table.add_row(
            "Android Devices",
            f"[green]{f'✓ {len(devs)} connected'}[/]",
            dev_str,
        )
    else:
        table.add_row(
            "Android Devices",
            f"[yellow]{'0 detected'}[/]",
            "Connect your phone with USB Debugging enabled",
        )

    c.print(table)

    # Installation hints if tools are missing
    adb_found = bool(adb_info.get("found"))
    scrcpy_found = bool(scrcpy_info.get("found"))
    if not scrcpy_found or not adb_found:
        h: dict[str, Any] = report.get("install_help") or {}
        help_panel = Text()
        help_panel.append(
            f"\n{f'💡 How to install missing tools on {os_name}:'}\n", style="bold yellow"
        )
        if not scrcpy_found and not adb_found:
            help_panel.append("  Run from terminal: ", style="dim")
            help_panel.append(f"{h.get('all', '')}\n", style="bold green")
        elif not scrcpy_found:
            help_panel.append("  Run from terminal: ", style="dim")
            help_panel.append(f"{h.get('scrcpy', '')}\n", style="bold green")
        elif not adb_found:
            help_panel.append("  Run from terminal: ", style="dim")
            help_panel.append(f"{h.get('adb', '')}\n", style="bold green")
        if h.get("note"):
            help_panel.append(f"{f'  Note: {h.get("note")}'}\n", style="italic")
        c.print(Panel(help_panel, border_style="yellow", expand=False))


def render_status(info: dict[str, Any], console: Console | None = None) -> None:
    """Renders status summary card."""
    c = console or Console()
    info = info or {}
    table = Table(title="Bot Status", border_style="blue")
    table.add_column("Device", style="bold")
    table.add_column("Value", style="yellow")

    device_val = info.get("device_serial") or "Not connected"
    running_val = "Yes" if info.get("task_running") else "No"

    table.add_row("Device", str(device_val))
    table.add_row("Task Running", running_val)
    task_type = info.get("task_type") or "None"
    table.add_row("Task Type", str(task_type))
    runs_target_val = info.get("runs_target")
    target_display = (
        str(runs_target_val) if runs_target_val is not None and runs_target_val > 0 else "∞"
    )
    runs_comp = info.get("runs_completed")
    runs_comp_val = runs_comp if runs_comp is not None else 0
    table.add_row("Completed Runs", f"{runs_comp_val} / {target_display}")
    screen_state = info.get("current_state") or "IDLE"
    table.add_row("Screen State", str(screen_state))

    c.print(table)


def render_ai_status(conf: Any, is_up: bool, console: Console | None = None) -> None:
    """Displays AI backend connection status and model details."""
    c = console or Console()
    table = Table(title="AI Connection Status", border_style="cyan")
    table.add_column("Property", style="bold")
    table.add_column("Value")

    base_url = getattr(conf, "base_url", "http://localhost:11434")
    model_family = getattr(conf, "model_family", None)
    if model_family is not None and hasattr(model_family, "value"):
        family_str = str(model_family.value).upper()
    else:
        family_str = str(model_family or "LLAMA").upper()
    model_name = getattr(conf, "model_name", "llama3.2:3b")
    provider = getattr(conf, "provider", "ollama")

    status_str = (
        f"[bold green]{'ONLINE ✓'}[/]"
        if is_up
        else f"[bold red]{f'OFFLINE ✗ (Ensure Ollama or LM Studio is active at {base_url})'}[/]"
    )
    table.add_row("Status", status_str)
    table.add_row("Model Family", family_str)
    table.add_row("Model Name", str(model_name))
    table.add_row("Provider / Endpoint", f"{provider} ({base_url})")

    c.print(table)
    if not is_up:
        c.print(
            f"[dim yellow]{f'Hint: To run locally via Ollama, open terminal and type: ollama run {model_name}'}[/dim yellow]\n"
        )


def render_devices_table(devices: list[Any], console: Console | None = None) -> None:
    """Renders connected Android devices table."""
    c = console or Console()
    if not devices:
        c.print(f"[red]{'No Android devices detected by ADB.'}[/]")
    else:
        t_dev = Table(title="Detected Devices", border_style="green")
        t_dev.add_column("Serial", style="bold")
        t_dev.add_column("Status")
        t_dev.add_column("Model")
        for d in devices:
            if isinstance(d, dict):
                d_dict = cast("dict[str, Any]", d)
                serial = str(d_dict.get("serial", "N/A"))
                status = str(d_dict.get("status", "unknown"))
                model = str(d_dict.get("model", "N/A"))
            else:
                serial = str(d)
                status = "unknown"
                model = "N/A"
            t_dev.add_row(serial, status, model)
        c.print(t_dev)
