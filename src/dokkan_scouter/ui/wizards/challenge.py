from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

import questionary
from rich.panel import Panel

from dokkan_scouter.ai.models.boss_models import DIFFICULTY_NAMES
from dokkan_scouter.ui import wizards
from dokkan_scouter.ui.briefing import (
    render_mission_batches,
    render_stage_boss_info,
)

if TYPE_CHECKING:
    from rich.console import Console

    from dokkan_scouter.core.bot_engine import BotEngineProtocol


@dataclass(slots=True)
class _ChallengeArgs:
    show_all: bool
    dry_run: bool
    force_solve: bool
    skip_missions: bool
    explicit_stage: int | None
    explicit_diff: str | int | None
    max_attempts: int | None
    query_args: list[str]
    auto_confirm: bool


@dataclass(slots=True)
class _ChallengeTarget:
    selected_event: dict[str, Any]
    ev_id: int
    ev_name: str
    stage_num: int
    stage_id: int | None
    stage_name: str | None
    difficulty: int


def _parse_challenge_args(args_list: list[str]) -> _ChallengeArgs:
    """Parses declarative CLI flags and positional query arguments for challenge mode."""
    show_all = any(str(a).lower() in ("--all", "--closed", "-a") for a in args_list)
    dry_run = any(str(a).lower() in ("--dry-run", "--dry") for a in args_list)
    force_solve = any(str(a).lower() in ("--force-solve", "--force") for a in args_list)
    skip_missions = any(str(a).lower() == "--no-missions" for a in args_list)
    ignored_standalone = {
        "-y",
        "--yes",
        "--all",
        "--closed",
        "-a",
        "--challenge",
        "-c",
        "--dry-run",
        "--dry",
        "--force-solve",
        "--force",
        "--no-missions",
    }
    raw_query_args = [
        a.split("=", 1)[1] if str(a).lower().startswith(("--challenge=", "-c=")) else a
        for a in args_list
        if str(a).lower() not in ignored_standalone
        and not str(a).lower().startswith(("--challenge=", "-c="))
    ]

    explicit_stage: int | None = None
    explicit_diff: str | int | None = None
    max_attempts: int | None = None
    query_args: list[str] = []
    skip_next = False
    for idx, a in enumerate(raw_query_args):
        if skip_next:
            skip_next = False
            continue
        low_a = str(a).lower()
        if low_a in ("--stage", "-s") and idx + 1 < len(raw_query_args):
            val_str = str(raw_query_args[idx + 1])
            if val_str.isdigit():
                explicit_stage = int(val_str)
                skip_next = True
                continue
        elif low_a.startswith(("--stage=", "-s=")):
            val_str = low_a.split("=", 1)[1]
            if val_str.isdigit():
                explicit_stage = int(val_str)
                continue
        elif low_a == "--max-attempts" and idx + 1 < len(raw_query_args):
            val_str = str(raw_query_args[idx + 1])
            if val_str.isdigit():
                max_attempts = int(val_str)
                skip_next = True
                continue
        elif low_a.startswith("--max-attempts="):
            val_str = low_a.split("=", 1)[1]
            if val_str.isdigit():
                max_attempts = int(val_str)
                continue
        elif low_a in ("--difficulty", "--diff", "-d") and idx + 1 < len(raw_query_args):
            explicit_diff = str(raw_query_args[idx + 1]).lower()
            skip_next = True
            continue
        elif low_a.startswith(("--difficulty=", "--diff=", "-d=")):
            explicit_diff = low_a.split("=", 1)[1].lower()
            continue
        elif low_a in (
            "--super3",
            "--super2",
            "--super",
            "--zhard",
            "--z-hard",
            "--hard",
            "--normal",
        ):
            explicit_diff = low_a.lstrip("-")
            continue
        query_args.append(str(a))

    if explicit_stage is None and len(query_args) >= 2 and str(query_args[-1]).isdigit():
        explicit_stage = int(query_args[-1])
        query_args = query_args[:-1]

    auto_confirm = any(str(a).lower() in ("-y", "--yes") for a in args_list) or bool(query_args)
    return _ChallengeArgs(
        show_all=show_all,
        dry_run=dry_run,
        force_solve=force_solve,
        skip_missions=skip_missions,
        explicit_stage=explicit_stage,
        explicit_diff=explicit_diff,
        max_attempts=max_attempts,
        query_args=query_args,
        auto_confirm=auto_confirm,
    )


def _resolve_quest_difficulty(
    stages_arr: list[dict[str, Any]],
    explicit_diff: str | int | None,
    *,
    allow_prompt: bool,
    console: Console,
) -> tuple[int | None, int] | None:
    """Resolves (stage_id, difficulty) for a quest's stages, prompting when needed."""
    if explicit_diff is not None:
        matched_s = wizards.resolve_stage_by_diff(stages_arr, explicit_diff)
        return (
            matched_s.get("stage_id") if matched_s else None,
            wizards.extract_stage_difficulty(matched_s),
        )
    if len(stages_arr) > 1 and allow_prompt:
        chosen_diff = questionary.select(
            "🛡️ Choose stage difficulty:",
            choices=wizards.build_difficulty_choices(stages_arr),
            use_arrow_keys=True,
            use_jk_keys=False,
        ).ask()
        if not chosen_diff or chosen_diff == "cancel":
            console.print(f"[yellow]{'Operation cancelled.'}[/yellow]")
            return None
        return chosen_diff.get("stage_id"), wizards.extract_stage_difficulty(chosen_diff)
    matched_s = wizards.resolve_stage_by_diff(stages_arr, None)
    return (
        matched_s.get("stage_id") if matched_s else None,
        wizards.extract_stage_difficulty(matched_s),
    )


def _select_challenge_stage(
    engine: BotEngineProtocol, console: Console, parsed: _ChallengeArgs
) -> _ChallengeTarget | None:
    """Selects a challenge event, stage, and difficulty via flags or interactive prompts."""
    console.print(f"[dim]{'⏳ Loading Challenge events from DokkanDB...'}[/dim]")
    events = engine.dokkandb.get_challenge_events(active_only=not parsed.show_all)
    if not events:
        console.print(f"[yellow]{'⚠️ No Challenge events found.'}[/yellow]")
        return None

    query = " ".join(str(a) for a in parsed.query_args).strip().lower()
    if query:
        exact = [
            e
            for e in events
            if query == str(e.get("id")) or query == (e.get("name") or "").lower().strip()
        ]
        if exact:
            events = exact
        else:
            filtered = [e for e in events if query in (e.get("name") or "").lower()]
            if filtered:
                events = filtered
            else:
                console.print(f"[yellow]No events matched query '{query}'. Showing all.[/yellow]")

    if len(events) == 1:
        selected_event = events[0]
        clean_t = (selected_event.get("name") or "Unknown").replace("\n", " ").strip()
        console.print(
            f"[bold green]Selected: {clean_t} (ID: {selected_event.get('id')})[/bold green]"
        )
    else:
        selected_event = questionary.select(
            "⚔️ Choose the Challenge event to clear:",
            choices=wizards.build_event_choices(events, limit=100),
            use_arrow_keys=True,
            use_jk_keys=False,
        ).ask()

    if not selected_event or selected_event == "cancel":
        console.print(f"[yellow]{'Operation cancelled.'}[/yellow]")
        return None

    ev_id = int(selected_event.get("id") or 0)
    ev_name = (selected_event.get("name") or "Challenge").replace("\n", " ").strip()
    details = engine.dokkandb.get_event_details(ev_id)
    quests: list[dict[str, Any]] = details.get("quests", []) if details else []
    quests.sort(key=lambda q: int(q.get("quest_id", 0)))

    target_stage_num: int = 1
    target_stage_id: int | None = None
    target_stage_name: str | None = None
    target_diff: int = 1

    if parsed.explicit_stage is not None:
        target_stage_num = parsed.explicit_stage
        matched_quest = next(
            (
                q
                for idx, q in enumerate(quests, 1)
                if idx == parsed.explicit_stage
                or int(str(q.get("quest_id", 0))[-3:]) == parsed.explicit_stage
            ),
            None,
        )
        if matched_quest:
            resolved = _resolve_quest_difficulty(
                matched_quest.get("stages", []),
                parsed.explicit_diff,
                allow_prompt=not parsed.auto_confirm,
                console=console,
            )
            if resolved is None:
                return None
            target_stage_id, target_diff = resolved
            target_stage_name = matched_quest.get("quest_name")
        else:
            target_stage_name = f"Stage {parsed.explicit_stage}"
    elif quests and not parsed.auto_confirm:
        stage_choices = wizards.build_quest_stage_choices(quests, include_all=True)
        chosen_stage_dict = questionary.select(
            "🎯 Choose the Stage to challenge:",
            choices=stage_choices,
            use_arrow_keys=True,
            use_jk_keys=False,
        ).ask()
        if not chosen_stage_dict or chosen_stage_dict == "cancel":
            console.print(f"[yellow]{'Operation cancelled.'}[/yellow]")
            return None
        target_stage_num = chosen_stage_dict.get("stage_num", 1)
        target_stage_name = chosen_stage_dict.get("stage_name")
        if target_stage_num == 0:
            target_stage_id, target_diff = None, 1
        else:
            resolved = _resolve_quest_difficulty(
                chosen_stage_dict.get("stages", []),
                parsed.explicit_diff,
                allow_prompt=True,
                console=console,
            )
            if resolved is None:
                return None
            target_stage_id, target_diff = resolved
    elif quests:
        target_stage_num = 1
        matched_s = wizards.resolve_stage_by_diff(quests[0].get("stages", []), parsed.explicit_diff)
        target_stage_id = matched_s.get("stage_id") if matched_s else None
        target_diff = wizards.extract_stage_difficulty(matched_s)
        target_stage_name = quests[0].get("quest_name")

    return _ChallengeTarget(
        selected_event=selected_event,
        ev_id=ev_id,
        ev_name=ev_name,
        stage_num=target_stage_num,
        stage_id=target_stage_id,
        stage_name=target_stage_name,
        difficulty=target_diff,
    )


def _prepare_challenge_missions(
    engine: BotEngineProtocol,
    console: Console,
    target: _ChallengeTarget,
    parsed: _ChallengeArgs,
) -> tuple[dict[str, Any] | None, list[Any]] | None:
    """Fetches boss intel, bundles stage missions, and optionally prompts for mission targets."""
    from dokkan_scouter.ai.solver.mission_solver import MissionBundler, MissionParser

    boss_info: dict[str, Any] | None = None
    if target.stage_id and target.ev_id:
        boss_info = engine.dokkandb.get_stage_boss_info(target.ev_id, target.stage_id)
        if isinstance(boss_info, dict) and boss_info.get("phases"):
            render_stage_boss_info(
                boss_info,
                target_stage_name=target.stage_name,
                target_stage_num=target.stage_num,
                console=console,
            )

    batches: list[Any] = []
    if not parsed.skip_missions:
        stage_filter = target.stage_num if target.stage_num > 0 else None
        raw_missions = engine.dokkandb.get_challenge_missions(
            target.ev_name,
            stage_num=stage_filter,
            event_id=target.ev_id,
        )
        missions = [MissionParser.parse(m) for m in raw_missions]
        batches = MissionBundler.bundle_missions(missions, target_stage=stage_filter)
        saved = max(0, len(missions) - len(batches))
        render_mission_batches(
            batches,
            ev_name=target.ev_name,
            target_stage_num=target.stage_num,
            saved=saved,
            total_missions=len(missions),
            console=console,
        )
        if not parsed.auto_confirm:
            restricted = [
                m for m in missions if m.applies_to_stage(stage_filter) and m.is_restricted
            ]
            if restricted:
                m_choices = [
                    questionary.Choice(title=f"🎯 {m.display_title}", value=m) for m in restricted
                ]
                selected_missions = questionary.checkbox(
                    "Select stage missions to target (Space to toggle, Enter to confirm/skip):",
                    choices=m_choices,
                    use_arrow_keys=True,
                    use_jk_keys=False,
                ).ask()
                if selected_missions is None:
                    console.print(f"[yellow]{'Operation cancelled.'}[/yellow]")
                    return None
                if selected_missions:
                    batches = MissionBundler.bundle_missions(
                        selected_missions, target_stage=stage_filter
                    )
                    summary_txt = " | ".join(b.summary for b in batches)
                    console.print(
                        Panel.fit(
                            f"[bold green]{f'🎯 Mission Targeting Enabled: {summary_txt}'}[/bold green]\n"
                            f"[dim]{'The AI Solver will strictly constrain team synthesis to satisfy these mission conditions.'}[/dim]",
                            border_style="green",
                        )
                    )

    return boss_info, batches


def _launch_challenge_endgame(
    engine: BotEngineProtocol,
    console: Console,
    target: _ChallengeTarget,
    boss_info: dict[str, Any] | None,
    batches: list[Any],
    parsed: _ChallengeArgs,
) -> None:
    """Confirms start, ensures ADB connection when live, and starts the AI endgame runner."""
    if not parsed.auto_confirm:
        start = questionary.confirm(
            "Start autonomous Challenge run with adaptive retry loop?", default=True
        ).ask()
        if not start:
            console.print(f"[yellow]{'Operation cancelled.'}[/yellow]")
            return

    diff_str = DIFFICULTY_NAMES.get(target.difficulty, f"Diff {target.difficulty}")
    stage_str = (
        f"Stage {target.stage_num}"
        + (f": {target.stage_name}" if target.stage_name else "")
        + f" [{diff_str}]"
    )
    console.print(
        f"[bold green]{f"Starting Challenge Solver on '{target.ev_name}' ({stage_str})..."}[/bold green]"
    )
    if not parsed.dry_run and not engine.adb.is_connected():
        try:
            engine.connect()
        except Exception as e:
            console.print(f"[yellow]{f'Cannot connect to device: {e}'}[/yellow]")

    boss_stage = wizards.build_boss_stage(
        boss_info,
        stage_id=target.stage_id or 0,
        event_id=target.ev_id,
        stage_name=target.stage_name or f"Stage {target.stage_num or 1}",
        event_name=target.ev_name,
        difficulty=target.difficulty,
    )
    engine.start_ai_endgame(
        stage_identifier=boss_stage,
        max_attempts=parsed.max_attempts,
        dry_run=parsed.dry_run,
        force_solve=parsed.force_solve,
        mission_batches=batches or None,
        target_event=target.selected_event,
        stage_num=target.stage_num or 1,
        preferred_difficulty=diff_str.lower(),
        difficulty=target.difficulty,
    )


def handle_challenge_interactive(
    engine: BotEngineProtocol, console: Console, args: list[str] | None = None
) -> None:
    """Interactive Challenge Event selector, Stage selector & Multi-mission Solver."""
    with wizards.ui_boundary(console):
        parsed = _parse_challenge_args(list(args) if args else [])
        target = _select_challenge_stage(engine, console, parsed)
        if target is None:
            return
        prepared = _prepare_challenge_missions(engine, console, target, parsed)
        if prepared is None:
            return
        boss_info, batches = prepared
        _launch_challenge_endgame(engine, console, target, boss_info, batches, parsed)
