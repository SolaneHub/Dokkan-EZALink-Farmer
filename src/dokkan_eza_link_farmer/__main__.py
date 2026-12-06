from __future__ import annotations

import argparse
import contextlib
import importlib.util
import io
import sys
import time
from typing import Any

if sys.platform == "win32":
    with contextlib.suppress(Exception):
        if isinstance(sys.stdout, io.TextIOWrapper):
            sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        if isinstance(sys.stderr, io.TextIOWrapper):
            sys.stderr.reconfigure(encoding="utf-8", errors="replace")

from dokkan_eza_link_farmer import __version__
from dokkan_eza_link_farmer.core.bot_engine import BotEngine
from dokkan_eza_link_farmer.core.i18n import set_language, t
from dokkan_eza_link_farmer.core.system_tools import AppPaths, SingleInstanceMutex
from dokkan_eza_link_farmer.core.updater import check_for_updates
from dokkan_eza_link_farmer.ui.cli import TerminalCLI


def main() -> None:
    parser = argparse.ArgumentParser(
        prog="dokkan-farmer",
        description="Dokkan-EZALink-Farmer: Automated EZA Climbing & Link Level Grinder (CLI & Discord)",
    )
    parser.add_argument(
        "--lang",
        "-l",
        type=str,
        choices=["en", "it"],
        default=None,
        help="Set interface language ('en' for English, 'it' for Italian)",
    )
    parser.add_argument("--discord", action="store_true", help="Launch Discord Bot interface")
    parser.add_argument(
        "--debug-telemetry",
        action="store_true",
        default=False,
        help="Enable extended memory telemetry tracking (disabled by default in farming)",
    )
    parser.add_argument(
        "--scrcpy", action="store_true", help="Launch scrcpy zero-latency screen mirroring"
    )
    parser.add_argument(
        "--doctor",
        action="store_true",
        help="Run full environment diagnostics (scrcpy, adb, OS, devices)",
    )
    parser.add_argument(
        "--devices", action="store_true", help="List connected Android devices and exit"
    )
    parser.add_argument(
        "--check-updates",
        action="store_true",
        help="Check official GitHub Releases for newer version",
    )
    parser.add_argument(
        "--eza",
        type=int,
        nargs="?",
        const=999,
        help="Directly start EZA continuous climbing up to specified level (default: 999)",
    )
    parser.add_argument(
        "--link",
        type=str,
        nargs="?",
        const="",
        default=None,
        help="Directly start Link Level farming (optional: stage or runs, default: until stamina depleted)",
    )
    parser.add_argument(
        "--stage",
        "-s",
        type=str,
        nargs="?",
        const="",
        default=None,
        help="Specify stage for farming, or target stage for AI Endgame run (e.g. 10101, rz_broly)",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        default=False,
        help="Run AI Endgame loop or tasks in dry-run mode (simulation without live device taps)",
    )
    parser.add_argument(
        "--force-solve",
        action="store_true",
        default=False,
        help="Ignore cached winning teams and force re-running the teambuilder solver",
    )
    parser.add_argument(
        "--enrich-box",
        action="store_true",
        default=False,
        help="Enrich character box JSON with category IDs, leader skills, and passives from DokkanDB",
    )
    parser.add_argument(
        "--max-attempts",
        type=int,
        default=None,
        help="Maximum retry attempts for AI Endgame runner (default: 10 from settings.yaml)",
    )
    parser.add_argument(
        "--boost",
        dest="boost",
        action="store_true",
        default=None,
        help="Enable Boost for Link Level farming",
    )
    parser.add_argument(
        "--no-boost",
        dest="boost",
        action="store_false",
        help="Disable Boost for Link Level farming",
    )
    parser.add_argument(
        "--meat",
        dest="meat",
        action="store_true",
        default=None,
        help="Enable balanced Aged Meat (S/M/L) stamina refill",
    )
    parser.add_argument(
        "--no-meat",
        dest="meat",
        action="store_false",
        help="Disable Aged Meat stamina refill (stop when stamina runs out)",
    )
    parser.add_argument(
        "--challenge",
        type=str,
        nargs="?",
        const="",
        default=None,
        help="Directly start autonomous Challenge & Mission solver (Red Zone, SMB)",
    )
    parser.add_argument(
        "--ai",
        type=str,
        nargs="?",
        const="",
        default=None,
        help="Open AI Team Builder & Tactical Advisor",
    )
    parser.add_argument(
        "--team",
        type=str,
        nargs="?",
        const="",
        default=None,
        help="Run deterministic Team Builder for a DokkanDB stage URL, event/stage, alias, or interactive selector",
    )
    parser.add_argument(
        "--with-llm",
        "--ai-tactics",
        dest="with_llm",
        action="store_true",
        default=False,
        help="Opt-in to local Ollama LLM advisor and tactical generation (default: 100%% deterministic)",
    )
    parser.add_argument(
        "--yes",
        "-y",
        dest="auto_confirm",
        action="store_true",
        default=False,
        help="Skip interactive confirmation and mission selection prompts",
    )
    parser.add_argument(
        "--ai-run",
        dest="ai_run",
        type=str,
        nargs="?",
        const="",
        default=None,
        help="Directly start autonomous AI Endgame Trial & Error run (e.g. --ai-run --stage 10101)",
    )
    parser.add_argument(
        "--scan-box",
        action="store_true",
        help=f"Directly start autonomous Character Box scanner to build {AppPaths.get_user_box_path()}",
    )
    parser.add_argument(
        "--fresh",
        "--clean",
        "--reset",
        "-f",
        action="store_true",
        dest="fresh_scan",
        help="Discard existing box database and perform a fresh scan from scratch",
    )
    parser.add_argument(
        "--log-file",
        type=str,
        default=None,
        help=f"Optional debug log file destination (defaults to {AppPaths.get_box_scan_log_path()} for box scans)",
    )
    parser.add_argument(
        "subcommand",
        nargs="?",
        default=None,
        help="Optional subcommand: 'enrich-box', 'ai-run', 'scan-box', 'challenge', 'ai', 'team', 'eza', 'link', 'stage', 'doctor', 'devices'",
    )
    parser.add_argument(
        "subcommand_args",
        nargs="*",
        default=[],
        help="Arguments for the subcommand",
    )
    parser.add_argument(
        "--config", type=str, default="config/settings.yaml", help="Path to YAML configuration file"
    )
    parser.add_argument(
        "--version", "-v", action="version", version=f"Dokkan-EZALink-Farmer v{__version__}"
    )

    args = parser.parse_args()

    # CLI flag takes precedence over configuration
    if args.lang:
        set_language(args.lang)

    if args.check_updates:
        print(f"Current version: v{__version__}")
        print("Checking GitHub Releases...")
        update = check_for_updates(__version__)
        if update:
            print(f"✨ New release available: {update['tag']}!")
            print(f"Download page: {update['html_url']}")
        else:
            print("✓ You are running the latest version.")
        return

    engine = BotEngine(config_path=args.config)
    if args.lang:
        set_language(args.lang)

    if args.doctor:
        cli = TerminalCLI(engine)
        cli.print_doctor()
        return

    if args.devices:
        devices = engine.list_devices()
        print("Detected Android devices:")
        for d in devices:
            print(f" - {d['serial']} ({d['status']}) [{d['model']}]")
        return

    if getattr(args, "debug_telemetry", False):
        from dokkan_eza_link_farmer.ai.endgame.telemetry import set_debug_telemetry

        set_debug_telemetry(True)

    # Acquire single-instance mutex for active game automation / interface runs
    mutex = SingleInstanceMutex()
    if not mutex.acquire():
        print("[Warning] Another instance of Dokkan-EZALink-Farmer appears to be running.")
        print("Continuing with existing process mutex...")

    try:
        if args.discord:
            if importlib.util.find_spec("discord") is None:
                print(t("cli.discord.dependency_missing"))
                sys.exit(1)

            print("[Startup] Discord Bot mode selected...")
            try:
                engine.connect()
            except Exception as e:
                print(f"[Warning] Device connection: {e}")
            from dokkan_eza_link_farmer.integrations.discord_bot import run_discord_bot

            run_discord_bot(engine)
            return

        if args.scrcpy:
            try:
                engine.connect()
                engine.start_scrcpy()
                print("Press CTRL+C to close scrcpy...")
                while True:
                    time.sleep(1)
            except KeyboardInterrupt:
                engine.stop_scrcpy()
            return

        # Direct task execution flags (EZA or Link Level)
        if args.eza is not None:
            engine.connect()
            cli = TerminalCLI(engine)
            cli.handle_eza_interactive([str(args.eza)])
            if engine.is_task_running():
                cli.monitor_task()
            return

        if args.link is not None:
            engine.connect()
            cli = TerminalCLI(engine)
            link_args: list[str] = []
            link_val = str(args.link).strip()
            if link_val and link_val != "-1":
                link_args.append(link_val)
            if args.stage:
                link_args.extend(["--stage", str(args.stage).strip()])
            if args.boost is True:
                link_args.append("--boost")
            elif args.boost is False:
                link_args.append("--no-boost")
            if args.meat is True:
                link_args.append("--meat")
            elif args.meat is False:
                link_args.append("--no-meat")
            cli.handle_link_interactive(link_args or ["39-3"])
            if engine.is_task_running():
                cli.monitor_task()
            return

        cmd = (args.subcommand or "").lower()
        if cmd in ("enrich-box", "enrich_box", "enrich") or args.enrich_box:
            cli = TerminalCLI(engine)
            cli.handle_enrich_box(args.subcommand_args)
            return

        if cmd in ("ai-run", "ai_run", "endgame", "ai-endgame") or args.ai_run is not None:
            stage_target = None
            if args.stage and str(args.stage).strip():
                stage_target = str(args.stage).strip()
            elif args.ai_run and str(args.ai_run).strip():
                stage_target = str(args.ai_run).strip()
            elif args.subcommand_args:
                for idx, a in enumerate(args.subcommand_args):
                    if a in ("--stage", "-s") and idx + 1 < len(args.subcommand_args):
                        stage_target = args.subcommand_args[idx + 1]
                        break
                    if not a.startswith("-") and stage_target is None:
                        stage_target = a

            # If not specified, stage_target remains None so handle_ai_endgame_run()
            # can open interactive DokkanDB Challenge event selection

            is_dry = bool(args.dry_run or ("--dry-run" in (args.subcommand_args or [])))
            is_force = bool(
                args.force_solve
                or ("--force-solve" in (args.subcommand_args or []))
                or ("--force" in (args.subcommand_args or []))
            )
            is_with_llm = bool(
                getattr(args, "with_llm", False)
                or any(
                    a in (args.subcommand_args or [])
                    for a in ("--with-llm", "--ai-tactics", "--llm")
                )
            )
            if not is_dry:
                try:
                    engine.connect()
                except Exception as e:
                    print(f"[Warning] Device connection: {e}")

            cli = TerminalCLI(engine)
            if getattr(args, "auto_confirm", False):
                cli.cli_args = ["-y"]
            kwargs: dict[str, Any] = {
                "dry_run": is_dry,
                "max_attempts": args.max_attempts,
            }
            if is_force:
                kwargs["force_solve"] = True
            if is_with_llm:
                kwargs["use_ai_advisor"] = True
                kwargs["generate_tactics"] = True
            cli.handle_ai_endgame_run(
                stage_target,
                **kwargs,
            )
            return

        if cmd in ("challenge", "redzone", "smb") or args.challenge is not None:
            is_dry = bool(args.dry_run or ("--dry-run" in (args.subcommand_args or [])))
            if not is_dry:
                try:
                    engine.connect()
                except Exception as e:
                    print(f"[Warning] Device connection: {e}")
            cli = TerminalCLI(engine)
            sub_args = (
                list(args.subcommand_args)
                if args.subcommand_args
                else ([args.challenge] if args.challenge else [])
            )
            if (
                args.stage
                and "--stage" not in sub_args
                and not any(a.startswith("--stage=") for a in sub_args)
            ):
                sub_args.extend(["--stage", str(args.stage).strip()])
            if getattr(args, "with_llm", False) and not any(
                a in sub_args for a in ("--with-llm", "--ai-tactics", "--llm")
            ):
                sub_args.append("--with-llm")
            if is_dry and "--dry-run" not in sub_args:
                sub_args.append("--dry-run")
            if getattr(args, "force_solve", False) and not any(
                a in sub_args for a in ("--force-solve", "--force")
            ):
                sub_args.append("--force-solve")
            if args.max_attempts is not None and not any(
                a == "--max-attempts" or a.startswith("--max-attempts=") for a in sub_args
            ):
                sub_args.extend(["--max-attempts", str(args.max_attempts)])
            if (
                (
                    any(not a.startswith("-") for a in sub_args)
                    or getattr(args, "auto_confirm", False)
                )
                and "-y" not in sub_args
                and "--yes" not in sub_args
            ):
                sub_args.append("-y")
            cli.handle_challenge_interactive(sub_args)
            if engine.is_task_running():
                cli.monitor_task()
            return

        if cmd in ("scan-box", "box-scan", "scan") or args.scan_box:
            try:
                engine.connect()
            except Exception as e:
                print(f"[Warning] Device connection: {e}")
            cli = TerminalCLI(engine)
            scan_args = list(args.subcommand_args) if args.subcommand_args else ["--scan-box"]
            if getattr(args, "fresh_scan", False) and not any(
                f in scan_args for f in ("--fresh", "--clean", "--reset", "--from-scratch", "-f")
            ):
                scan_args.append("--fresh")
            cli.handle_box_scan_interactive(scan_args, log_file=args.log_file)
            if engine.is_task_running():
                cli.monitor_task()
            return

        if cmd in ("ai", "team") or args.ai is not None or getattr(args, "team", None) is not None:
            cli = TerminalCLI(engine)
            raw_ai_val = args.ai if args.ai is not None else getattr(args, "team", None)
            sub_args = (
                list(args.subcommand_args)
                if args.subcommand_args
                else ([raw_ai_val] if raw_ai_val else [])
            )
            if (
                args.stage
                and "--stage" not in sub_args
                and not any(a.startswith(("--stage=", "-s=")) for a in sub_args)
            ):
                sub_args.extend(["--stage", str(args.stage).strip()])
            if getattr(args, "with_llm", False) and not any(
                a in sub_args for a in ("--with-llm", "--ai-tactics", "--llm")
            ):
                sub_args.append("--with-llm")
            if getattr(args, "auto_confirm", False) and not any(
                a in sub_args for a in ("-y", "--yes")
            ):
                sub_args.append("-y")
            cli.handle_ai_interactive(sub_args)
            return

        if args.stage is not None and cmd not in (
            "ai-run",
            "ai_run",
            "endgame",
            "ai-endgame",
            "challenge",
            "redzone",
            "smb",
            "ai",
            "team",
        ):
            engine.connect()
            cli = TerminalCLI(engine)
            stage_args = [str(args.stage).strip()]
            if args.boost is True:
                stage_args.append("--boost")
            elif args.boost is False:
                stage_args.append("--no-boost")
            if args.meat is True:
                stage_args.append("--meat")
            elif args.meat is False:
                stage_args.append("--no-meat")
            cli.handle_stage_farm_interactive(stage_args)
            if engine.is_task_running():
                cli.monitor_task()
            return

        if cmd == "eza":
            try:
                engine.connect()
            except Exception as e:
                print(f"[Warning] Device connection: {e}")
            cli = TerminalCLI(engine)
            cli.handle_eza_interactive(args.subcommand_args)
            if engine.is_task_running():
                cli.monitor_task()
            return

        if cmd == "link":
            try:
                engine.connect()
            except Exception as e:
                print(f"[Warning] Device connection: {e}")
            cli = TerminalCLI(engine)
            cli.handle_link_interactive(args.subcommand_args)
            if engine.is_task_running():
                cli.monitor_task()
            return

        if cmd in ("stage", "farm", "repeat", "clear", "farm-stage"):
            try:
                engine.connect()
            except Exception as e:
                print(f"[Warning] Device connection: {e}")
            cli = TerminalCLI(engine)
            sub_args = list(args.subcommand_args)
            if args.boost is not None and not any(
                a in sub_args for a in ("--boost", "-b", "--no-boost", "-nb")
            ):
                sub_args.append("--boost" if args.boost else "--no-boost")
            if args.meat is not None and not any(
                a in sub_args for a in ("--meat", "meat", "--no-meat", "no-meat")
            ):
                sub_args.append("--meat" if args.meat else "--no-meat")
            cli.handle_stage_farm_interactive(sub_args)
            if engine.is_task_running():
                cli.monitor_task()
            return

        # Default: Interactive Terminal CLI
        cli = TerminalCLI(engine)
        cli.run()
    finally:
        mutex.release()


if __name__ == "__main__":
    main()
