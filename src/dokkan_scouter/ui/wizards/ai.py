from __future__ import annotations

import contextlib
import os
from typing import TYPE_CHECKING, Any

import questionary

from dokkan_scouter.ui import wizards
from dokkan_scouter.ui.briefing import render_ai_stage_synthesis_header
from dokkan_scouter.ui.team_presentation import render_team_presentation

if TYPE_CHECKING:
    from collections.abc import Callable

    from rich.console import Console

    from dokkan_scouter.core.bot_engine import BotEngineProtocol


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
        from dokkan_scouter.core.storage.ownership_store import OwnershipStore
        from dokkan_scouter.core.system_tools import AppPaths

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
                candidate_pool = engine.load_user_box()
            except (FileNotFoundError, ValueError) as exc:
                console.print(f"[bold red]❌ {exc}[/bold red]")
                return
            shortlist = None
            scanned_friend_pool = candidate_pool
            with contextlib.suppress(Exception):
                catalog_friends = engine.load_catalog_pool(engine.dokkandb, category_ids=None)
                if catalog_friends:
                    scanned_friend_pool = catalog_friends
            try:
                with console.status(
                    f"[bold cyan]{'Synthesizing optimal team with AI Solver & Advisor...'}[/bold cyan]",
                    spinner="dots",
                ):
                    rec, shortlist = engine.team_builder.select_best_team_for_boss(
                        candidate_pool=candidate_pool,
                        boss_stage=stage,
                        mission_batch=mission_batch,
                        friend_pool=scanned_friend_pool,
                    )
            except Exception as e:
                console.print(
                    f"[yellow]{f'Algorithmic solver notice: {e!s}. Building best synergy plan...'}[/yellow]"
                )
                rec = engine.team_builder.build_team_plan(
                    candidate_pool[:6],
                    boss_stage=stage,
                )
            (on_render or render_team_presentation)(
                rec,
                title=f"🔄 {f'AI Recommended Tactical Rotations for {stage.stage_name}'}",
                shortlist=shortlist,
            )
            return

        cat_ids = wizards.extract_mission_category_ids(mission_batch)
        cat_names = wizards.extract_mission_category_names(mission_batch)
        req_cats: list[Any] = getattr(mission_batch, "required_categories", None) or []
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
                full_pool = engine.load_catalog_pool(
                    engine.dokkandb,
                    category_ids=cat_ids,
                    required_category_names=cat_names,
                    strict_category_filter=not has_partial_cat,
                )
                if len(full_pool) < 6 and (cat_ids or cat_names):
                    full_pool = engine.load_catalog_pool(engine.dokkandb, category_ids=None)
        except Exception as exc:
            console.print(f"[bold red]❌ Failed to load catalog pool: {exc}[/bold red]")
            return

        console.print(f"[dim]Loaded {len(full_pool)} playable candidates from DokkanDB.[/dim]")

        for _iteration in range(max_iterations):
            excluded: set[int] = set() if selected_mode == "bis" else store.excluded_ids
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
                    f"[bold cyan]{'Synthesizing optimal team with AI Solver & Advisor...'}[/bold cyan]",
                    spinner="dots",
                ):
                    rec, shortlist = engine.team_builder.select_best_team_for_boss(
                        candidate_pool=candidate_pool,
                        boss_stage=stage,
                        mission_batch=mission_batch,
                        excluded_ids=excluded,
                        friend_pool=full_pool,
                    )
            except Exception as e:
                console.print(
                    f"[yellow]{f'Algorithmic solver notice: {e!s}. Building best synergy plan...'}[/yellow]"
                )
                rec = engine.team_builder.build_team_plan(
                    candidate_pool[:6],
                    boss_stage=stage,
                )

            if selected_mode == "bis":
                break

            six_cards = wizards.extract_six_team_cards(rec)
            unconfirmed = [c for c in six_cards if not store.is_owned(c.card_id)]
            if not unconfirmed:
                break

            console.print("\n[bold cyan]🆕 New proposed units to confirm:[/bold cyan]")
            choices: list[questionary.Choice] = []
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
            title=f"🔄 {f'AI Recommended Tactical Rotations for {stage.stage_name}'}",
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
        from dokkan_scouter.ai.combat.rotations import find_best_partners_for_card
        from dokkan_scouter.ai.models.card_models import DokkanCard
        from dokkan_scouter.core.catalogs.boss_catalog import resolve_stage_input

        if not query:
            build_mode = questionary.select(
                "🎯 Select Team Building Target:",
                choices=[
                    questionary.Choice(
                        "🎯 Build & Optimize Team for a Challenge Event (DokkanDB)",
                        value="challenge",
                    ),
                    questionary.Choice(
                        "👤 Build Team around a Specific Leader Character", value="leader"
                    ),
                    questionary.Choice("❌ Cancel", value="cancel"),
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

            query = questionary.text(
                "Enter character name to search (e.g., Gohan, Goku, Broly):"
            ).ask()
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

        console.print(f"[dim]{'Searching cards in DokkanDB...'}[/dim]")
        cards = engine.dokkandb.search_cards(query, limit=10)
        if not cards:
            console.print(f"[yellow]{f"No cards found matching query '{query}'."}[/yellow]")
            return

        choices = [
            questionary.Choice(
                title=f"🃏 {c.get('name')} - {c.get('subname', '')} (ID: {c.get('id')})",
                value=c.get("id"),
            )
            for c in cards
        ]
        choices.append(questionary.Choice(title="❌ Cancel", value="cancel"))

        leader_id = questionary.select("👤 Select Leader Card:", choices=choices).ask()
        if not leader_id or leader_id == "cancel":
            return

        leader_data = engine.dokkandb.get_card(int(leader_id))
        if not leader_data:
            console.print(f"[red]{'Could not load card details.'}[/red]")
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
        rec = engine.team_builder.build_team_plan(team_cards)
        (on_render or render_team_presentation)(
            rec, title=f"🔄 {'AI Recommended Tactical Rotations'}"
        )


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
        from dokkan_scouter.core.catalogs.boss_catalog import resolve_stage_input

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
                questionary.Choice(
                    title="🧠 Build Team & Tactical Analysis (DokkanDB + AI)", value="build"
                ),
                questionary.Choice(
                    title="⚔️ Run AI Endgame Loop (Red Zone / SMB / Challenge)", value="endgame"
                ),
                questionary.Choice(
                    title="🔗 Find Best Linking Partners for a Card", value="partner"
                ),
                questionary.Choice(
                    title="📦 Manage Lazy Box Ownership (ownership.json)", value="ownership"
                ),
                questionary.Choice(title="❌ Cancel", value="cancel"),
            ]
            action = questionary.select(
                "🤖 Dokkan Battle AI Team Builder & Advisor", choices=choices
            ).ask()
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
                            f"[bold red]{f"Stage '{stage_ref}' not found in catalog or DokkanDB."} ({exc})[/bold red]"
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
