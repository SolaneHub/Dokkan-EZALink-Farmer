from __future__ import annotations

import os
import re
from typing import TYPE_CHECKING, Any, cast

import questionary
from rich.prompt import Prompt

from dokkan_scouter.core.system_tools import AppPaths
from dokkan_scouter.ui import wizards

if TYPE_CHECKING:
    from rich.console import Console

    from dokkan_scouter.core.bot_engine import BotEngineProtocol

STAGE_NAMES = {
    "area_39_3": "Area 39 Stage 3: Great stamina-friendly option (also drops green gems) | 5 fights",
    "area_35_1": "Area 35 Stage 1: Good stamina-friendly option (also drops blue gems) | 4 fights",
}


def resolve_link_stage(val: str) -> tuple[str, str]:
    """Resolves link stage identifier into (target_stage, stage_name)."""
    return _resolve_link_stage(val)


def _resolve_link_stage(val: str) -> tuple[str, str]:
    """Resolves link stage identifier into (target_stage, stage_name)."""
    low = val.lower().strip()
    if low in ("39-3", "39_3", "393", "area_39_3"):
        return "area_39_3", STAGE_NAMES["area_39_3"]
    if low in ("35-1", "35_1", "351", "area_35_1"):
        return "area_35_1", STAGE_NAMES["area_35_1"]
    if low in ("spirit", "spirit_and_time", "event"):
        return "spirit_and_time", "⏳ Chamber of Spirit and Time: High boost daily/event"
    m = re.match(r"^(?:area_)?(\d+)[-_](\d+)$", low)
    if m:
        return f"area_{m.group(1)}_{m.group(2)}", f"Area {m.group(1)} Stage {m.group(2)}"
    return val, f"Stage {val}"


def _ask_target_level(default_lvl: int) -> int | None:
    """Prompts for target EZA climbing level."""
    lvl_str = questionary.text(
        f"🎯 Enter target level (default: {default_lvl}):",
        default=str(default_lvl),
    ).ask()
    if lvl_str is None:
        return None
    return int(lvl_str) if lvl_str.isdigit() else default_lvl


def handle_eza_interactive(
    engine: BotEngineProtocol, console: Console, args: list[str] | None = None
) -> None:
    """Handles EZA command: declarative flag execution or interactive DokkanDB selection."""
    args = list(args) if args else []
    raw_farming: Any = engine.config.get("farming")
    farming_cfg = cast("dict[str, Any]", raw_farming) if isinstance(raw_farming, dict) else {}
    raw_lvl: Any = farming_cfg.get("eza_target_level", 999)
    default_lvl = raw_lvl if isinstance(raw_lvl, int) else 999

    # 1. Declarative CLI flag priority: zero interaction if target level is provided
    target_lvl: int | None = None
    if any(str(a).lower() in ("--eza", "-e") for a in args) and not any(
        str(a).isdigit() for a in args
    ):
        target_lvl = default_lvl
    for idx, arg in enumerate(args):
        low = str(arg).lower()
        if (
            low in ("--eza", "-e", "--level", "-l")
            and idx + 1 < len(args)
            and str(args[idx + 1]).isdigit()
        ):
            target_lvl = int(args[idx + 1])
            break
        if low.startswith(("--eza=", "--level=")) and (v := low.split("=", 1)[1]).isdigit():
            target_lvl = int(v)
            break
        if low in ("auto", "classic"):
            target_lvl = (
                int(args[idx + 1])
                if idx + 1 < len(args) and str(args[idx + 1]).isdigit()
                else default_lvl
            )
            break
        if str(arg).isdigit():
            target_lvl = int(arg)
            break

    if target_lvl is not None:
        console.print(
            f"[bold green]{f'🔥 Extreme Z-Battle (EZA) farm started up to level {target_lvl}!'}[/bold green]"
        )
        engine.start_eza_farm(target_level=target_lvl)
        return

    # 2. Interactive questionary wizard (only triggered when executed without target arguments)
    with wizards.ui_boundary(console):
        choices = [
            questionary.Choice(
                title="🎯 Select a specific EZA from DokkanDB (Arrow navigation & search)",
                value="select",
            ),
            questionary.Choice(
                title="⚡ Classic Auto-Farm (first available EZA from bottom)", value="auto"
            ),
            questionary.Choice(title="❌ Cancel", value="cancel"),
        ]
        action = questionary.select("🔥 Select EZA Farming mode:", choices=choices).ask()
        if not action or action == "cancel":
            console.print(f"[yellow]{'Operation cancelled.'}[/yellow]")
            return

        if action == "auto":
            lvl = _ask_target_level(default_lvl)
            if lvl is None:
                console.print(f"[yellow]{'Operation cancelled.'}[/yellow]")
                return
            engine.start_eza_farm(target_level=lvl)
            return

        if action == "select":
            console.print(f"[cyan]{'⏳ Fetching events and Z-Battles from DokkanDB...'}[/cyan]")
            events: list[dict[str, Any]] = engine.dokkandb.get_zbattles()
            if not events:
                console.print(
                    f"[red]{f'⚠️ Failed to retrieve data from DokkanDB: {"No events returned"}'}[/red]"
                )
                return

            events.sort(key=lambda x: (not x.get("is_currently_open", False), -int(x.get("id", 0))))
            choices_eza = [
                questionary.Choice(
                    title=f"{'🟢 [OPEN]' if e.get('is_currently_open') else '🔑 [PORTAL]'} {e.get('name', 'Unknown EZA')} (ID: {e.get('id', '?')})",
                    value=e,
                )
                for e in events
            ]
            choices_eza.append(questionary.Choice(title="❌ Cancel", value="cancel"))

            chosen = questionary.select(
                "🔍 Use ↑/↓ arrows to navigate or type to filter EZAs:",
                choices=choices_eza,
                use_search_filter=True,
                use_arrow_keys=True,
                use_jk_keys=False,
            ).ask()
            if not chosen or chosen == "cancel":
                console.print(f"[yellow]{'Operation cancelled.'}[/yellow]")
                return

            lvl = _ask_target_level(default_lvl)
            if lvl is None:
                console.print(f"[yellow]{'Operation cancelled.'}[/yellow]")
                return

            chosen_name = chosen.get("name", "Selected EZA")
            console.print(f"[dim]{f"Downloading banner image for '{chosen_name}'..."}[/dim]")
            banner_path = engine.dokkandb.download_banner(chosen)
            if banner_path:
                chosen["banner_local_path"] = banner_path
                console.print(
                    f"[green]{f'✓ Banner ready ({os.path.basename(banner_path)})'}[/green]"
                )
            else:
                console.print(
                    f"[yellow]{'⚠️ Banner download unavailable, will attempt in-game search.'}[/yellow]"
                )

            console.print(
                f"[bold green]{f'🎯 Selected: {chosen_name} (Target Lv: {lvl})'}[/bold green]"
            )
            engine.start_eza_farm(target_level=lvl, target_eza=chosen)


def handle_link_interactive(
    engine: BotEngineProtocol, console: Console, args: list[str] | None = None
) -> None:
    """Handles Link Leveling command: declarative flag execution or interactive wizard."""
    args = list(args) if args else []
    runs: int | None = None
    use_boost: bool | None = None
    use_meat: bool | None = None
    filter_ur = False
    filter_lr = False
    target_stage: str | None = None
    stage_name: str | None = None
    skip_wizard = False

    skip_next = False
    for idx, arg in enumerate(args):
        if skip_next:
            skip_next = False
            continue
        low = str(arg).lower()
        if low in ("--link", "link"):
            skip_wizard = True
        elif low in ("--ur", "-ur", "ur"):
            filter_ur = True
        elif low in ("--lr", "-lr", "lr"):
            filter_lr = True
        elif low in ("boost", "--boost", "-b"):
            use_boost = True
        elif low in ("noboost", "no-boost", "--no-boost", "-nb"):
            use_boost = False
        elif low in ("meat", "--meat"):
            use_meat = True
        elif low in ("nomeat", "no-meat", "--no-meat"):
            use_meat = False
        elif low in ("--runs", "-r") and idx + 1 < len(args) and str(args[idx + 1]).isdigit():
            runs, skip_next = int(args[idx + 1]), True
        elif low.startswith("--runs=") and (v := low.split("=", 1)[1]).isdigit():
            runs = int(v)
        elif low in ("--stage", "-s") and idx + 1 < len(args):
            target_stage, stage_name = _resolve_link_stage(str(args[idx + 1]))
            skip_wizard, skip_next = True, True
        elif low.startswith("--stage="):
            target_stage, stage_name = _resolve_link_stage(low.split("=", 1)[1])
            skip_wizard = True
        elif str(arg).isdigit() and int(arg) > 0:
            runs = int(arg)
        elif not low.startswith("-"):
            target_stage, stage_name = _resolve_link_stage(low)
            skip_wizard = True

    # Open interactive menu whenever stage wasn't explicitly specified (e.g. `link --boost --meat`)
    if not skip_wizard:
        with wizards.ui_boundary(console):
            stage_choices = [
                questionary.Choice(title=STAGE_NAMES["area_39_3"], value="area_39_3"),
                questionary.Choice(title=STAGE_NAMES["area_35_1"], value="area_35_1"),
                questionary.Choice(
                    title="⏳ Chamber of Spirit and Time: High boost daily/event",
                    value="spirit_and_time",
                ),
                questionary.Choice(title="❌ Cancel", value="cancel"),
            ]
            selected_stage = questionary.select(
                "⚡ Select Link Level Stage to Farm:", choices=stage_choices
            ).ask()
            if not selected_stage or selected_stage == "cancel":
                console.print(f"[yellow]{'Operation cancelled.'}[/yellow]")
                return

            target_stage = str(selected_stage)
            stage_name = STAGE_NAMES.get(
                target_stage, "⏳ Chamber of Spirit and Time: High boost daily/event"
            )

            if runs is None:
                runs_str = questionary.text(
                    "🔢 Enter number of runs (leave empty for unlimited / until stamina runs out):",
                    default="",
                ).ask()
                if runs_str is None:
                    console.print(f"[yellow]{'Operation cancelled.'}[/yellow]")
                    return
                if runs_str.isdigit():
                    runs = int(runs_str)

            if not filter_ur and not filter_lr:
                rarity_choices = [
                    questionary.Choice(title="💎 UR (Ultra Rare)", value="ur"),
                    questionary.Choice(title="👑 LR (Legendary Rare)", value="lr"),
                ]
                selected_rarities = questionary.checkbox(
                    "🏷️ Select card rarities to farm (press Space to select, Enter to confirm):",
                    choices=rarity_choices,
                ).ask()
                if selected_rarities is None:
                    console.print(f"[yellow]{'Operation cancelled.'}[/yellow]")
                    return
                filter_ur = "ur" in selected_rarities
                filter_lr = "lr" in selected_rarities
        if not target_stage:
            return

    if not target_stage:
        target_stage, stage_name = "area_39_3", STAGE_NAMES["area_39_3"]

    boost_label = (
        "Boost: ON"
        if use_boost is True
        else ("Boost: OFF" if use_boost is False else "Boost: From config")
    )
    runs_display = f"{runs} runs" if runs is not None else "Until stamina depleted (Unlimited)"
    rarity_tags = [r for r, cond in [("UR", filter_ur), ("LR", filter_lr)] if cond]
    rarity_label = " + ".join(rarity_tags) if rarity_tags else "All Rarities (default)"

    meat_suffix = (
        " | Meat: ON" if use_meat is True else (" | Meat: OFF" if use_meat is False else "")
    )
    console.print(f"[bold green]{f'Selected Stage: {stage_name}'}[/bold green]")
    console.print(
        f"[dim]{f'Runs: {runs_display} | {boost_label} | Rarity: {rarity_label}'}{meat_suffix}[/dim]"
    )

    spirit_event = None
    if target_stage == "spirit_and_time":
        console.print(f"[cyan]{'⏳ Fetching events and Z-Battles from DokkanDB...'}[/cyan]")
        spirit_event = engine.dokkandb.get_chamber_of_spirit_and_time()
        if spirit_event:
            status_text = "🟢 [OPEN]" if spirit_event.get("is_currently_open") else "🟡 [ROTATING]"
            console.print(
                f"[bold green]{f'⚡ [Link Level] Event: {spirit_event.get("name", stage_name)} {status_text}'}[/bold green]"
            )

    link_kwargs: dict[str, Any] = {
        "runs": runs,
        "target_event": spirit_event,
        "use_boost": use_boost,
        "filter_ur": filter_ur,
        "filter_lr": filter_lr,
        "target_stage": target_stage,
        "stage_name": stage_name,
    }
    if use_meat is not None:
        link_kwargs["use_meat"] = use_meat
    engine.start_link_level_farm(**link_kwargs)


def handle_stage_farm_interactive(
    engine: BotEngineProtocol, console: Console, args: list[str] | None = None
) -> None:
    """Handles stage auto-clearing command: repeats stage until stamina depleted or runs reached."""
    args = list(args) if args else []
    runs: int | None = None
    use_boost: bool | None = None
    use_meat: bool | None = None
    preferred_diff: str | None = None

    skip_next = False
    for idx, arg in enumerate(args):
        if skip_next:
            skip_next = False
            continue
        low = str(arg).lower()
        if low in ("boost", "--boost", "-b"):
            use_boost = True
        elif low in ("noboost", "no-boost", "--no-boost", "-nb"):
            use_boost = False
        elif low in ("meat", "--meat"):
            use_meat = True
        elif low in ("nomeat", "no-meat", "--no-meat"):
            use_meat = False
        elif low in ("super", "--super"):
            preferred_diff = "super"
        elif low in ("super2", "--super2"):
            preferred_diff = "super2"
        elif low in ("z-hard", "zhard", "--zhard", "--z-hard"):
            preferred_diff = "z_hard"
        elif low.startswith("--diff="):
            preferred_diff = low.split("=", 1)[1].replace("-", "_")
        elif (
            low in ("--stage", "-s", "--runs", "-r")
            and idx + 1 < len(args)
            and (v := str(args[idx + 1])).isdigit()
            and int(v) > 0
        ):
            runs, skip_next = int(v), True
        elif (
            low.startswith(("--stage=", "--runs="))
            and (v := low.split("=", 1)[1]).isdigit()
            and int(v) > 0
        ):
            runs = int(v)
        elif str(arg).isdigit() and int(arg) > 0:
            runs = int(arg)

    runs_display = f"{runs} runs" if runs is not None else "until stamina is depleted"
    boost_label = "ON" if use_boost is True else ("OFF" if use_boost is False else "unchanged")
    diff_label = preferred_diff.upper() if preferred_diff else "Auto"

    console.print(
        f"[bold green]{f'Stage Auto-Clear | Runs: {runs_display} | Boost: {boost_label} | Difficulty: {diff_label}'}[/bold green]"
    )
    console.print(
        f"[dim cyan]{'Tip: Navigate to your desired stage in-game (Difficulty Select, Friend Select, or Team Confirm).'}[/dim cyan]"
    )

    stage_kwargs: dict[str, Any] = {
        "runs": runs,
        "use_boost": use_boost,
        "preferred_difficulty": preferred_diff,
    }
    if use_meat is not None:
        stage_kwargs["use_meat"] = use_meat
    engine.start_stage_farm(**stage_kwargs)


def handle_box_scan_interactive(
    engine: BotEngineProtocol,
    console: Console,
    args: list[str] | None = None,
    log_file: str | None = None,
) -> None:
    """Interactive OCR Character Box Scanner to autonomously build user_box.json."""
    with wizards.ui_boundary(console, cancel_msg="Box scan cancelled."):
        console.print(f"\n[bold cyan]{'📦 Autonomous Character Box Scanner (OCR)'}[/bold cyan]")
        console.print(
            f"[dim]{'Scans your owned in-game cards, recognizes names & titles, and creates user_box.json.'}[/dim]\n"
        )

        if not engine.adb.is_connected():
            console.print(
                f"[yellow]{'Device not connected. Attempting auto-connection...'}[/yellow]"
            )
            try:
                serial = engine.connect()
                console.print(f"[green]{f'✓ Connected to {serial}!'}[/green]")
            except Exception as e:
                console.print(f"[bold red]{f'Cannot connect to device: {e}'}[/bold red]")
                return

        max_cards: int | None = None
        custom_log: str | None = log_file
        fresh_scan: bool = False
        args_list = list(args) if args else []
        skip_next = False
        has_direct_flags = False
        for idx, a in enumerate(args_list):
            if skip_next:
                skip_next = False
                continue
            low = str(a).lower()
            if low in ("--scan-box", "--scan", "--box-scan", "scan-box", "box-scan", "scan"):
                has_direct_flags = True
            elif low in ("--fresh", "--clean", "--reset", "--from-scratch", "-f"):
                fresh_scan = True
                has_direct_flags = True
            elif low in ("--log-file", "--log", "-lf") and idx + 1 < len(args_list):
                custom_log = str(args_list[idx + 1])
                skip_next = True
                has_direct_flags = True
            elif str(a).startswith("--log-file="):
                custom_log = str(a).split("=", 1)[1]
                has_direct_flags = True
            elif str(a).isdigit():
                max_cards = int(a)
                has_direct_flags = True

        from dokkan_scouter.core.storage import get_user_box_card_ids

        existing_ids = get_user_box_card_ids()
        if existing_ids:
            if fresh_scan:
                console.print(
                    f"[yellow]⚡ {'Fresh scan mode: existing box database will be reset and rescanned from scratch.'}[/yellow]\n"
                )
            else:
                console.print(
                    f"[green]{f'Found existing box database with {len(existing_ids)} cards indexed.'}[/green]\n"
                )

        if max_cards is None and not has_direct_flags and not args_list:
            choices = [
                questionary.Choice("🚀 Full Box Scan (All owned UR/LR characters)", value=0),
                questionary.Choice("⚡ Quick Scan (First 50 cards)", value=50),
                questionary.Choice("🎯 Custom Card Limit", value=-1),
                questionary.Choice("❌ Cancel", value="cancel"),
            ]
            mode = questionary.select("📦 Select Box Scan scope:", choices=choices).ask()
            if mode is None or mode == "cancel":
                console.print(f"[yellow]{'Box scan cancelled.'}[/yellow]")
                return
            if mode == -1:
                lim_str = Prompt.ask("Enter maximum cards to scan", default="100").strip()
                max_cards = int(lim_str) if lim_str.isdigit() else 100
            elif mode > 0:
                max_cards = mode
        elif max_cards is None:
            max_cards = 0

        target_log = custom_log if custom_log is not None else AppPaths.get_box_scan_log_path()
        limit_text = f"up to {max_cards} cards" if max_cards else "all cards"
        console.print(
            f"[bold green]{f'Starting autonomous box scanner ({limit_text})...'}[/bold green]"
        )
        console.print(f"[dim]{f'Debug log saved to: {target_log}'}[/dim]\n")

        engine.start_box_scanner(
            output_file=AppPaths.get_user_box_path(),
            max_cards_to_scan=max_cards,
            log_file=target_log,
            fresh_scan=fresh_scan,
        )
