from __future__ import annotations

import contextlib
import os
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

import questionary
from rich.panel import Panel

from dokkan_eza_link_farmer.ai.boss_models import DIFFICULTY_NAMES
from dokkan_eza_link_farmer.core.i18n import get_language, t
from dokkan_eza_link_farmer.ui import wizards
from dokkan_eza_link_farmer.ui.briefing import (
    render_ai_stage_synthesis_header,
    render_mission_batches,
    render_stage_boss_info,
    render_team_presentation,
)

if TYPE_CHECKING:
    from collections.abc import Callable

    from rich.console import Console

    from dokkan_eza_link_farmer.core.bot_engine import BotEngineProtocol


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
            t("cli.challenge.select_difficulty"),
            choices=wizards.build_difficulty_choices(stages_arr),
            use_arrow_keys=True,
            use_jk_keys=False,
        ).ask()
        if not chosen_diff or chosen_diff == "cancel":
            console.print(f"[yellow]{t('cli.dokkandb.canceled')}[/yellow]")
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
    console.print(f"[dim]{t('cli.challenge.loading')}[/dim]")
    events = engine.dokkandb.get_challenge_events(active_only=not parsed.show_all)
    if not events:
        console.print(f"[yellow]{t('cli.challenge.no_events')}[/yellow]")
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
            t("cli.challenge.select_event"),
            choices=wizards.build_event_choices(events, limit=100),
            use_arrow_keys=True,
            use_jk_keys=False,
        ).ask()

    if not selected_event or selected_event == "cancel":
        console.print(f"[yellow]{t('cli.dokkandb.canceled')}[/yellow]")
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
            t("cli.challenge.select_stage"),
            choices=stage_choices,
            use_arrow_keys=True,
            use_jk_keys=False,
        ).ask()
        if not chosen_stage_dict or chosen_stage_dict == "cancel":
            console.print(f"[yellow]{t('cli.dokkandb.canceled')}[/yellow]")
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
    from dokkan_eza_link_farmer.ai.mission_solver import MissionBundler, MissionParser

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
                    t("cli.challenge.prompt_missions"),
                    choices=m_choices,
                    use_arrow_keys=True,
                    use_jk_keys=False,
                ).ask()
                if selected_missions is None:
                    console.print(f"[yellow]{t('cli.dokkandb.canceled')}[/yellow]")
                    return None
                if selected_missions:
                    batches = MissionBundler.bundle_missions(
                        selected_missions, target_stage=stage_filter
                    )
                    summary_txt = " | ".join(b.summary for b in batches)
                    console.print(
                        Panel.fit(
                            f"[bold green]{t('cli.challenge.mission_targeting_enabled', summary=summary_txt)}[/bold green]\n"
                            f"[dim]{t('cli.challenge.mission_targeting_hint')}[/dim]",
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
        start = questionary.confirm(t("cli.challenge.start_confirm"), default=True).ask()
        if not start:
            console.print(f"[yellow]{t('cli.dokkandb.canceled')}[/yellow]")
            return

    diff_str = DIFFICULTY_NAMES.get(target.difficulty, f"Diff {target.difficulty}")
    stage_str = (
        f"Stage {target.stage_num}"
        + (f": {target.stage_name}" if target.stage_name else "")
        + f" [{diff_str}]"
    )
    console.print(
        f"[bold green]{t('cli.challenge.starting', name=target.ev_name, stage=stage_str)}[/bold green]"
    )
    if not parsed.dry_run and not engine.adb.is_connected():
        try:
            engine.connect()
        except Exception as e:
            console.print(f"[yellow]{t('cli.scan_box.connect_error', error=e)}[/yellow]")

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


def ai_build_team_for_stage(
    engine: BotEngineProtocol,
    console: Console,
    stage: Any,
    on_render: Callable[..., Any] | None = None,
    prompt_missions: bool = True,
    pool_mode: str | None = None,
) -> None:
    """Solves and optimizes the best team against a specific Challenge BossStage using the AI Teambuilder."""
    with wizards.ui_boundary(console):
        from dokkan_eza_link_farmer.ai.ownership_store import OwnershipStore
        from dokkan_eza_link_farmer.core.system_tools import AppPaths

        render_ai_stage_synthesis_header(stage, console=console)
        mission_batch = (
            wizards.prompt_stage_missions(stage, engine.dokkandb, console)
            if prompt_missions
            else None
        )

        selected_mode = pool_mode
        if selected_mode is None:
            pool_choices = [
                questionary.Choice(
                    title="Lazy Box (DokkanDB) — interactive ownership", value="lazy"
                ),
                questionary.Choice(
                    title="Best-in-Slot (Theoretical — ignore ownership)", value="bis"
                ),
            ]
            if os.path.exists(AppPaths.get_user_box_path()):
                pool_choices.append(
                    questionary.Choice(title="Scanned Box (user_box.json)", value="scanned")
                )
            has_user_box = os.path.exists(AppPaths.get_user_box_path()) or bool(
                getattr(engine.team_builder, "user_box", None)
            )
            if prompt_missions and os.isatty(0):
                selected_mode = questionary.select(
                    "Select candidate pool:", choices=pool_choices, default=pool_choices[0]
                ).ask()
                if not selected_mode:
                    return
            else:
                selected_mode = "scanned" if has_user_box else "lazy"

        if selected_mode == "scanned":
            try:
                candidate_pool = engine.team_builder.load_user_box()
            except (FileNotFoundError, ValueError) as exc:
                console.print(f"[bold red]❌ {exc}[/bold red]")
                return
            shortlist = None
            scanned_friend_pool = candidate_pool
            with contextlib.suppress(Exception):
                catalog_friends = engine.team_builder.load_catalog_pool(
                    engine.dokkandb, category_ids=None
                )
                if catalog_friends:
                    scanned_friend_pool = catalog_friends
            try:
                with console.status(
                    f"[bold cyan]{t('cli.ai.synthesizing_team')}[/bold cyan]", spinner="dots"
                ):
                    rec, shortlist = engine.team_builder.select_best_team_for_boss(
                        candidate_pool=candidate_pool,
                        boss_stage=stage,
                        language=get_language(),
                        mission_batch=mission_batch,
                        friend_pool=scanned_friend_pool,
                    )
            except Exception as e:
                console.print(f"[yellow]{t('cli.ai.solver_fallback', error=str(e))}[/yellow]")
                rec = engine.team_builder.build_team_plan(
                    candidate_pool[:6],
                    language=get_language(),
                    boss_stage=stage,
                )
            (on_render or render_team_presentation)(
                rec,
                title=f"🔄 {t('cli.ai.rotations_for_stage', stage=stage.stage_name)}",
                shortlist=shortlist,
            )
            return

        cat_ids = wizards.extract_mission_category_ids(mission_batch)
        cat_names = wizards.extract_mission_category_names(mission_batch)
        req_cats = getattr(mission_batch, "required_categories", None) or []
        has_partial_cat = any(cnt < 6 for cnt, _ in req_cats)
        store = OwnershipStore()
        max_iterations = 1 if selected_mode == "bis" else 10
        rec = None
        shortlist = None

        try:
            with console.status(
                "[bold cyan]⏳ Loading & hydrating DokkanDB catalog candidates...[/bold cyan]",
                spinner="dots",
            ):
                full_pool = engine.team_builder.load_catalog_pool(
                    engine.dokkandb,
                    category_ids=cat_ids,
                    required_category_names=cat_names,
                    strict_category_filter=not has_partial_cat,
                )
                if len(full_pool) < 6 and (cat_ids or cat_names):
                    full_pool = engine.team_builder.load_catalog_pool(
                        engine.dokkandb, category_ids=None
                    )
        except Exception as exc:
            console.print(f"[bold red]❌ Failed to load catalog pool: {exc}[/bold red]")
            return

        console.print(f"[dim]Loaded {len(full_pool)} playable candidates from DokkanDB.[/dim]")

        for _iteration in range(max_iterations):
            excluded = set() if selected_mode == "bis" else store.excluded_ids
            candidate_pool = [
                c
                for c in full_pool
                if int(getattr(c, "card_id", getattr(c, "id", 0)) or 0) not in excluded
            ]
            if len(candidate_pool) < 6:
                if len(candidate_pool) == 0:
                    console.print(
                        "[bold red]❌ No playable units loaded from catalog for these filters.[/bold red]"
                    )
                elif selected_mode == "bis":
                    console.print(
                        f"[bold red]❌ No valid Best-in-Slot team found for this stage/mission "
                        f"(candidates hydrated: {len(candidate_pool)}).[/bold red]"
                    )
                else:
                    console.print(
                        f"[bold red]❌ No valid team remains after excluding {len(excluded)} "
                        f"missing units (candidates left: {len(candidate_pool)}).[/bold red]"
                    )
                return

            try:
                with console.status(
                    f"[bold cyan]{t('cli.ai.synthesizing_team')}[/bold cyan]", spinner="dots"
                ):
                    rec, shortlist = engine.team_builder.select_best_team_for_boss(
                        candidate_pool=candidate_pool,
                        boss_stage=stage,
                        language=get_language(),
                        mission_batch=mission_batch,
                        excluded_ids=excluded,
                        friend_pool=full_pool,
                    )
            except Exception as e:
                console.print(f"[yellow]{t('cli.ai.solver_fallback', error=str(e))}[/yellow]")
                rec = engine.team_builder.build_team_plan(
                    candidate_pool[:6],
                    language=get_language(),
                    boss_stage=stage,
                )

            if selected_mode == "bis":
                break

            six_cards = wizards.extract_six_team_cards(rec)
            unconfirmed = [c for c in six_cards if not store.is_owned(c.card_id)]
            if not unconfirmed:
                break

            console.print("\n[bold cyan]🆕 New proposed units to confirm:[/bold cyan]")
            choices = []
            for c in unconfirmed:
                rarity = getattr(c, "rarity", "UR")
                elem = getattr(c, "element", "")
                title_str = getattr(c, "title", "")
                label = f"{c.card_id} · {c.name} · {elem} · {rarity} · {title_str}".strip(" ·")
                console.print(f"  • {label}")
                choices.append(questionary.Choice(title=label, value=c.card_id, checked=True))

            selected_owned = questionary.checkbox(
                "Confirm owned units (Space to uncheck units you do NOT own, Enter to confirm)",
                choices=choices,
            ).ask()
            if selected_owned is None:
                return

            owned_set = {int(cid) for cid in selected_owned}
            missing_set = {c.card_id for c in unconfirmed if c.card_id not in owned_set}
            store.mark_owned(owned_set)
            store.mark_missing(missing_set)
            store.save()

            if not missing_set:
                break

        if rec is None:
            console.print(
                "[bold red]❌ Team synthesis failed: no recommendation was generated.[/bold red]"
            )
            return

        (on_render or render_team_presentation)(
            rec,
            title=f"🔄 {t('cli.ai.rotations_for_stage', stage=stage.stage_name)}",
            shortlist=shortlist,
        )


def ai_build_team(
    engine: BotEngineProtocol,
    console: Console,
    query: str = "",
    on_build_for_stage: Callable[..., Any] | None = None,
    on_render: Callable[..., Any] | None = None,
    on_select_stage: Callable[..., Any] | None = None,
    prompt_missions: bool = True,
) -> None:
    """Builds an optimized team and deterministic tactical breakdown."""
    with wizards.ui_boundary(console):
        from dokkan_eza_link_farmer.ai.boss_catalog import resolve_stage_input
        from dokkan_eza_link_farmer.ai.card_models import DokkanCard
        from dokkan_eza_link_farmer.ai.synergy import find_best_partners_for_card

        if not query:
            build_mode = questionary.select(
                t("cli.ai.select_target"),
                choices=[
                    questionary.Choice(t("cli.ai.opt_challenge_target"), value="challenge"),
                    questionary.Choice(t("cli.ai.opt_leader_target"), value="leader"),
                    questionary.Choice(t("cli.ai.opt_cancel"), value="cancel"),
                ],
            ).ask()
            if not build_mode or build_mode == "cancel":
                return

            if build_mode == "challenge":
                select_fn = on_select_stage or (
                    lambda: wizards.select_challenge_boss_stage(engine, console)
                )
                stage = select_fn()
                if stage:
                    if on_build_for_stage is not None:
                        on_build_for_stage(stage)
                    else:
                        ai_build_team_for_stage(
                            engine,
                            console,
                            stage,
                            on_render=on_render,
                            prompt_missions=prompt_missions,
                        )
                return

            query = questionary.text(t("cli.ai.query_prompt")).ask()
            if not query:
                return
        else:
            resolved_stage = None
            with contextlib.suppress(Exception):
                resolved_stage = resolve_stage_input(query.strip(), dokkandb=engine.dokkandb)
            if resolved_stage is not None:
                ai_build_team_for_stage(
                    engine,
                    console,
                    resolved_stage,
                    on_render=on_render,
                    prompt_missions=prompt_missions,
                )
                return

        console.print(f"[dim]{t('cli.ai.searching')}[/dim]")
        cards = engine.dokkandb.search_cards(query, limit=10)
        if not cards:
            console.print(f"[yellow]{t('cli.ai.no_cards_found', query=query)}[/yellow]")
            return

        choices = [
            questionary.Choice(
                title=f"🃏 {c.get('name')} - {c.get('subname', '')} (ID: {c.get('id')})",
                value=c.get("id"),
            )
            for c in cards
        ]
        choices.append(questionary.Choice(title=t("cli.ai.opt_cancel"), value="cancel"))

        leader_id = questionary.select(t("cli.ai.select_leader"), choices=choices).ask()
        if not leader_id or leader_id == "cancel":
            return

        leader_data = engine.dokkandb.get_card(int(leader_id))
        if not leader_data:
            console.print(f"[red]{t('cli.ai.could_not_load_card')}[/red]")
            return

        leader_card = DokkanCard.from_dokkandb(leader_data)
        catalog = engine.dokkandb.get_cards_catalog()
        candidate_pool = [
            DokkanCard.from_dokkandb(raw)
            for raw in catalog[:400]
            if int(raw.get("id") or 0) != leader_card.id
        ]
        top_partners = find_best_partners_for_card(leader_card, candidate_pool, top_k=5)
        sub_units = [p[0] for p in top_partners]
        while len(sub_units) < 5 and candidate_pool:
            sub_units.append(candidate_pool.pop(0))

        team_cards = [leader_card, *sub_units[:5]]
        rec = engine.team_builder.build_team_plan(team_cards, language=get_language())
        (on_render or render_team_presentation)(rec, title=f"🔄 {t('cli.ai.rotations_title')}")


def handle_ai_interactive(
    engine: BotEngineProtocol,
    console: Console,
    args: list[str] | None = None,
    on_partner: Callable[[str], Any] | None = None,
    on_build: Callable[[str], Any] | None = None,
    on_endgame: Callable[..., Any] | None = None,
    on_select_stage: Callable[[], Any] | None = None,
) -> None:
    """Interactive deterministic Team Builder & Endgame runner."""
    with wizards.ui_boundary(console):
        from dokkan_eza_link_farmer.ai.boss_catalog import resolve_stage_input

        args_raw = list(args) if args else []
        filtered = [a for a in args_raw if str(a).lower() not in ("--ai", "--team", "ai", "team")]
        wants_missions = any(str(a).lower() == "--missions" for a in filtered)

        explicit_stage: str | None = None
        positional: list[str] = []
        skip_next = False
        for idx, raw_tok in enumerate(filtered):
            if skip_next:
                skip_next = False
                continue
            tok = str(raw_tok)
            low_tok = tok.lower()
            if low_tok in ("--stage", "-s") and idx + 1 < len(filtered):
                explicit_stage = str(filtered[idx + 1]).strip()
                skip_next = True
            elif low_tok.startswith(("--stage=", "-s=")):
                explicit_stage = tok.split("=", 1)[1].strip()
            elif low_tok in ("-y", "--yes", "--missions"):
                continue
            elif not tok.startswith("-"):
                positional.append(tok)

        known_actions = (
            "partner",
            "link",
            "links",
            "build",
            "team",
            "run",
            "endgame",
            "ai-run",
        )
        sub = positional[0].lower().strip() if positional else ""
        if sub in known_actions:
            action = sub
            remaining = positional[1:]
            query = " ".join(remaining)
        elif explicit_stage is not None:
            action = "build"
            remaining = positional
            query = explicit_stage
        elif positional:
            action = "build"
            remaining = positional
            explicit_stage = positional[0].strip()
            query = " ".join(positional)
        else:
            action = ""
            remaining = []
            query = ""

        if not action:
            choices = [
                questionary.Choice(title=t("cli.ai.opt_build"), value="build"),
                questionary.Choice(title=t("cli.ai.opt_endgame"), value="endgame"),
                questionary.Choice(title=t("cli.ai.opt_partner"), value="partner"),
                questionary.Choice(
                    title="📦 Manage Lazy Box Ownership (ownership.json)", value="ownership"
                ),
                questionary.Choice(title=t("cli.ai.opt_cancel"), value="cancel"),
            ]
            action = questionary.select(t("cli.ai.menu_title"), choices=choices).ask()
            if not action or action == "cancel":
                return

        if action in ("partner", "link", "links"):
            if on_partner is not None:
                on_partner(query)
            else:
                wizards.ai_find_partners(engine, console, query=query)
        elif action in ("build", "team"):
            stage_ref = explicit_stage or (remaining[0].strip() if remaining else None)
            if stage_ref:
                resolved_stage = None
                try:
                    resolved_stage = resolve_stage_input(stage_ref, dokkandb=engine.dokkandb)
                except Exception as exc:
                    if "--stage" in [str(x).lower() for x in filtered] or any(
                        token in stage_ref for token in ("dokkandb.com", "/", ":")
                    ):
                        console.print(
                            f"[bold red]{t('cli.challenge.stage_not_found', stage=stage_ref)} ({exc})[/bold red]"
                        )
                        return

                if resolved_stage is not None:

                    def _render_resolved(rec: Any, **kw: Any) -> None:
                        render_team_presentation(rec, console=console, **kw)

                    ai_build_team_for_stage(
                        engine,
                        console,
                        resolved_stage,
                        on_render=_render_resolved,
                        prompt_missions=wants_missions,
                    )
                    return

            if on_build is not None:
                on_build(query)
            else:
                ai_build_team(
                    engine,
                    console,
                    query=query,
                    on_select_stage=on_select_stage,
                    prompt_missions=wants_missions or not stage_ref,
                )
        elif action == "ownership":
            wizards.manage_ownership_menu(console)
        elif action in ("run", "endgame", "ai-run"):
            stage_target = explicit_stage or (remaining[0] if remaining else None)
            stage = (
                stage_target
                or (
                    on_select_stage
                    or (lambda: wizards.select_challenge_boss_stage(engine, console))
                )()
            )
            if stage and on_endgame:
                on_endgame(stage)
