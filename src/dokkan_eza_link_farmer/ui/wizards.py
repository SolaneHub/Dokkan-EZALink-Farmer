from __future__ import annotations

import contextlib
import logging
import re
from typing import TYPE_CHECKING, Any

import questionary
from rich.panel import Panel

from dokkan_eza_link_farmer.ai.boss_models import (
    DIFFICULTY_NAMES,
    infer_difficulty_from_stage_id,
    parse_difficulty_code,
)
from dokkan_eza_link_farmer.core.i18n import t
from dokkan_eza_link_farmer.ui.briefing import render_linking_partners
from dokkan_eza_link_farmer.ui.wizards_challenge import (
    ai_build_team,
    ai_build_team_for_stage,
    handle_ai_interactive,
    handle_challenge_interactive,
)
from dokkan_eza_link_farmer.ui.wizards_farming import (
    STAGE_NAMES,
    handle_box_scan_interactive,
    handle_eza_interactive,
    handle_link_interactive,
    handle_stage_farm_interactive,
    resolve_link_stage,
)

if TYPE_CHECKING:
    from collections.abc import Generator

    from rich.console import Console

    from dokkan_eza_link_farmer.core.bot_engine import BotEngineProtocol

logger = logging.getLogger(__name__)

__all__ = [
    "STAGE_NAMES",
    "ai_build_team",
    "ai_build_team_for_stage",
    "ai_find_partners",
    "build_boss_stage",
    "build_difficulty_choices",
    "build_event_choices",
    "build_quest_stage_choices",
    "extract_mission_category_ids",
    "extract_mission_category_names",
    "extract_six_team_cards",
    "extract_stage_difficulty",
    "handle_ai_interactive",
    "handle_box_scan_interactive",
    "handle_challenge_interactive",
    "handle_eza_interactive",
    "handle_link_interactive",
    "handle_stage_farm_interactive",
    "manage_ownership_menu",
    "prompt_stage_missions",
    "resolve_link_stage",
    "resolve_stage_by_diff",
    "select_challenge_boss_stage",
    "ui_boundary",
]


@contextlib.contextmanager
def ui_boundary(console: Console, cancel_msg: str | None = None) -> Generator[None, None, None]:
    """Context manager handling user cancellations and terminal errors uniformly."""
    try:
        yield
    except (KeyboardInterrupt, EOFError):
        console.print(f"\n[yellow]{cancel_msg or t('cli.dokkandb.canceled')}[/yellow]")
    except Exception as e:
        console.print(f"[bold red]{t('cli.unexpected_error', error=str(e))}[/bold red]")


def build_event_choices(events: list[dict[str, Any]], limit: int = 50) -> list[Any]:
    """Builds questionary event choices with open/closed/portal indicator tags."""
    choices: list[Any] = []
    for e in events[:limit]:
        clean_t = (e.get("name") or "Unknown").replace("\n", " ").strip()
        status_tag = (
            "🌀 [PORTAL]"
            if e.get("active") == "portal"
            else ("🟢 [OPEN]" if e.get("is_currently_open") else "🔒 [CLOSED]")
        )
        choices.append(
            questionary.Choice(title=f"{status_tag} {clean_t} (ID: {e.get('id')})", value=e)
        )
    choices.append(questionary.Choice(title=t("cli.ai.opt_cancel"), value="cancel"))
    return choices


def extract_stage_difficulty(s: dict[str, Any] | None) -> int:
    """Extracts integer difficulty code from a stage dict (0..5), inferring from stage_id if needed."""
    if not s:
        return 1
    diff = s.get("difficulty")
    if diff is not None:
        try:
            return int(diff)
        except (ValueError, TypeError):
            pass
    inferred = infer_difficulty_from_stage_id(s.get("stage_id"))
    return inferred if inferred is not None else 1


def build_quest_stage_choices(quests: list[dict[str, Any]], include_all: bool = False) -> list[Any]:
    """Builds questionary stage choices from event quests with difficulty indicators."""
    choices: list[Any] = []
    for idx, q in enumerate(quests, 1):
        q_name = (q.get("quest_name") or f"Stage {idx}").strip()
        stages_arr = q.get("stages", [])
        diff_names = [
            DIFFICULTY_NAMES.get(extract_stage_difficulty(s), f"D{extract_stage_difficulty(s)}")
            for s in stages_arr
        ]
        diff_summary = f" [{', '.join(diff_names)}]" if diff_names else ""
        sorted_stages = sorted(stages_arr, key=extract_stage_difficulty, reverse=True)
        st_id = sorted_stages[0].get("stage_id") if sorted_stages else None

        id_suffix = f" (ID: {st_id})" if st_id and not diff_summary else ""
        if q_name.lower() == f"stage {idx}".lower():
            title = f"🎯 Stage {idx}{diff_summary}{id_suffix}"
        elif q_name.lower().startswith(f"stage {idx}:"):
            title = f"🎯 {q_name}{diff_summary}{id_suffix}"
        else:
            title = f"🎯 Stage {idx}: {q_name}{diff_summary}{id_suffix}"
        choices.append(
            questionary.Choice(
                title=title,
                value={
                    "stage_num": idx,
                    "stage_id": st_id,
                    "stage_name": q_name,
                    "stages": stages_arr,
                    "quest": q,
                },
            )
        )
    if include_all:
        choices.append(
            questionary.Choice(
                title=t("cli.challenge.all_stages"),
                value={
                    "stage_num": 0,
                    "stage_id": None,
                    "stage_name": "All Stages",
                    "stages": [],
                },
            )
        )
    choices.append(questionary.Choice(title=t("cli.ai.opt_cancel"), value="cancel"))
    return choices


def build_difficulty_choices(stages: list[dict[str, Any]]) -> list[Any]:
    """Builds questionary difficulty choices for a selected quest's stages."""
    sorted_stages = sorted(stages, key=extract_stage_difficulty, reverse=True)
    choices: list[Any] = []
    max_diff = extract_stage_difficulty(sorted_stages[0]) if sorted_stages else 0
    for s in sorted_stages:
        diff_val = extract_stage_difficulty(s)
        diff_label = DIFFICULTY_NAMES.get(diff_val, f"Difficulty {diff_val}")
        act = s.get("act", 0)
        s_id = s.get("stage_id")
        prefix = "🔥 " if diff_val == max_diff else "⚡ "
        sta_str = f" (STA: {act})" if act else ""
        id_str = f" (ID: {s_id})" if s_id else ""
        title = f"{prefix}{diff_label}{sta_str}{id_str}"
        choices.append(questionary.Choice(title=title, value=s))
    choices.append(questionary.Choice(title=t("cli.ai.opt_cancel"), value="cancel"))
    return choices


def resolve_stage_by_diff(stages: list[dict[str, Any]], diff_spec: Any) -> dict[str, Any] | None:
    """Matches a stage by difficulty code/name, defaulting to highest difficulty."""
    if not stages:
        return None
    if diff_spec is None:
        return max(stages, key=extract_stage_difficulty)
    code = parse_difficulty_code(diff_spec)
    if code is not None:
        for s in stages:
            if extract_stage_difficulty(s) == code:
                return s
    diff_str = str(diff_spec).lower()
    for s in stages:
        d_val = extract_stage_difficulty(s)
        d_name = DIFFICULTY_NAMES.get(d_val, "").lower()
        if diff_str in d_name or d_name in diff_str:
            return s
    return max(stages, key=extract_stage_difficulty)


def extract_six_team_cards(rec: Any) -> list[Any]:
    """Extracts the 6 player-owned team cards (excluding Friend) from a TeamRecommendation."""
    raw_cards = getattr(rec, "all_cards", None) or getattr(rec, "team_cards", None) or []
    cards: list[Any] = []
    seen: set[int] = set()
    for c in raw_cards:
        if getattr(c, "is_friend_leader", False):
            continue
        cid = int(getattr(c, "card_id", getattr(c, "id", 0)) or 0)
        if cid and cid not in seen:
            seen.add(cid)
            cards.append(c)
        if len(cards) >= 6:
            break
    return cards


def extract_mission_category_ids(mission_batch: Any) -> list[int] | None:
    """Extracts category IDs from a mission batch if present."""
    if not mission_batch:
        return None
    cat_ids: set[int] = set()
    missions = getattr(mission_batch, "missions", None) or (
        mission_batch if isinstance(mission_batch, list) else [mission_batch]
    )
    for m in missions:
        for cid in getattr(m, "category_ids", []) or []:
            if isinstance(cid, int) or (isinstance(cid, str) and cid.isdigit()):
                cat_ids.add(int(cid))
    return sorted(cat_ids) if cat_ids else None


def extract_mission_category_names(mission_batch: Any) -> list[str] | None:
    """Extracts required category names from a mission batch if present."""
    if not mission_batch:
        return None
    names: list[str] = []
    seen: set[str] = set()

    def _add_name(val: Any) -> None:
        if isinstance(val, tuple) and len(val) >= 2:
            val = val[1]
        s = str(val).strip()
        if s and s.lower() not in seen:
            seen.add(s.lower())
            names.append(s)

    for entry in getattr(mission_batch, "required_categories", []) or []:
        _add_name(entry)

    missions = getattr(mission_batch, "missions", None) or (
        mission_batch if isinstance(mission_batch, list) else [mission_batch]
    )
    for m in missions:
        for attr in ("required_categories", "categories", "category_names", "category"):
            val = getattr(m, attr, None)
            if isinstance(val, (list, tuple, set)):
                for item in val:
                    _add_name(item)
            elif val:
                _add_name(val)
    return names or None


def build_boss_stage(
    boss_info: dict[str, Any] | None,
    *,
    stage_id: int,
    event_id: int,
    stage_name: str,
    event_name: str,
    difficulty: int,
) -> Any:
    """Constructs a BossStage domain model from DokkanDB boss_info or fallback metadata."""
    from dokkan_eza_link_farmer.ai.boss_models import BossStage

    if isinstance(boss_info, dict) and boss_info.get("phases"):
        boss_payload = dict(boss_info)
        boss_payload.setdefault("stage_id", stage_id)
        boss_payload.setdefault("event_id", event_id)
        boss_payload.setdefault("stage_name", stage_name)
        boss_payload.setdefault("event_name", event_name)
        boss_payload["difficulty"] = difficulty
        return BossStage.from_dokkandb(boss_payload)
    return BossStage(
        stage_id=stage_id,
        event_id=event_id,
        stage_name=stage_name,
        event_name=event_name,
        difficulty=difficulty,
        phases=[],
    )


def select_challenge_boss_stage(
    engine: BotEngineProtocol, console: Console, active_only: bool = True
) -> Any:
    """Interactively prompts the user to select an endgame stage from DokkanDB."""
    with ui_boundary(console):
        console.print(f"[dim]{t('cli.challenge.loading')}[/dim]")
        events = engine.dokkandb.get_challenge_events(active_only=active_only)
        if not events:
            console.print(f"[yellow]{t('cli.challenge.no_events')}[/yellow]")
            return None

        selected = questionary.select(
            t("cli.challenge.select_event"),
            choices=build_event_choices(events, limit=50),
            use_arrow_keys=True,
            use_jk_keys=False,
        ).ask()
        if not selected or selected == "cancel":
            return None

        ev_id = int(selected.get("id") or 0)
        ev_name = (selected.get("name") or "Challenge").replace("\n", " ").strip()
        details = engine.dokkandb.get_event_details(ev_id)
        quests = (
            sorted(details.get("quests", []), key=lambda q: int(q.get("quest_id", 0)))
            if details
            else []
        )
        if not quests:
            console.print(
                f"[yellow]{t('cli.challenge.no_stages_found', name=ev_name, id=ev_id)}[/yellow]"
            )
            return None

        chosen_stage = questionary.select(
            t("cli.challenge.select_stage"),
            choices=build_quest_stage_choices(quests),
            use_arrow_keys=True,
            use_jk_keys=False,
        ).ask()
        if not chosen_stage or chosen_stage == "cancel":
            return None

        stages_arr = chosen_stage.get("stages", [])
        target_stage_id = chosen_stage.get("stage_id")
        target_diff = 1
        if len(stages_arr) > 1:
            chosen_diff = questionary.select(
                t("cli.challenge.select_difficulty"),
                choices=build_difficulty_choices(stages_arr),
                use_arrow_keys=True,
                use_jk_keys=False,
            ).ask()
            if not chosen_diff or chosen_diff == "cancel":
                return None
            target_stage_id = chosen_diff.get("stage_id")
            target_diff = extract_stage_difficulty(chosen_diff)
        elif stages_arr:
            target_stage_id = stages_arr[0].get("stage_id")
            target_diff = extract_stage_difficulty(stages_arr[0])

        if not target_stage_id:
            return None

        boss_info = engine.dokkandb.get_stage_boss_info(ev_id, target_stage_id)
        return build_boss_stage(
            boss_info,
            stage_id=target_stage_id,
            event_id=ev_id,
            stage_name=chosen_stage.get("stage_name") or f"Stage {chosen_stage.get('stage_num')}",
            event_name=ev_name,
            difficulty=target_diff,
        )
    return None


def prompt_stage_missions(stage: Any, dokkandb: Any, console: Console) -> Any | None:
    """Interactively prompts the user via checkbox to target specific stage missions."""
    try:
        from dokkan_eza_link_farmer.ai.mission_solver import MissionBundler, MissionParser

        ev_id = getattr(stage, "event_id", 0)
        st_id = getattr(stage, "stage_id", 0)
        st_name = getattr(stage, "stage_name", "")

        if not ev_id and st_id and len(str(st_id)) >= 8:
            with contextlib.suppress(ValueError):
                ev_id = int(str(st_id)[:4])
        if not ev_id:
            return None

        stage_num: int | None = None
        if str(st_id).startswith(str(ev_id)) and len(str(st_id)) > len(str(ev_id)) + 1:
            with contextlib.suppress(ValueError):
                stage_num = int(str(st_id)[len(str(ev_id)) : -1])
        if stage_num is None and (m := re.search(r"Stage\s*(\d+)", st_name, re.IGNORECASE)):
            stage_num = int(m.group(1))

        try:
            with console.status(f"[dim]{t('cli.challenge.fetching_missions')}[/dim]"):
                raw_missions = dokkandb.get_event_missions(ev_id)
        except Exception:
            return None

        if not raw_missions:
            return None

        parsed_missions = [MissionParser.parse(m) for m in raw_missions]
        restricted = [
            m for m in parsed_missions if m.applies_to_stage(stage_num) and m.is_restricted
        ]
        if not restricted:
            return None

        choices = [questionary.Choice(title=f"🎯 {m.display_title}", value=m) for m in restricted]
        selected = questionary.checkbox(
            t("cli.challenge.prompt_missions"),
            choices=choices,
            use_arrow_keys=True,
            use_jk_keys=False,
        ).ask()
        if not selected:
            return None

        batch = MissionBundler.create_batch_from_selection(selected)
        console.print(
            Panel.fit(
                f"[bold green]{t('cli.challenge.mission_targeting_enabled', summary=batch.summary)}[/bold green]\n"
                f"[dim]{t('cli.challenge.mission_targeting_hint')}[/dim]",
                border_style="green",
            )
        )
    except (KeyboardInterrupt, EOFError):
        return None
    except Exception as e:
        logger.debug(f"Unexpected error in prompt_stage_missions: {e}")
        return None
    else:
        return batch


def ai_find_partners(engine: BotEngineProtocol, console: Console, query: str = "") -> None:
    """Finds top linking partners for a card using DokkanDB and synergy scoring."""
    with ui_boundary(console):
        from dokkan_eza_link_farmer.ai.card_models import DokkanCard
        from dokkan_eza_link_farmer.ai.synergy import find_best_partners_for_card

        if not query:
            query = questionary.text(t("cli.ai.query_prompt")).ask()
            if not query:
                return

        console.print(f"[dim]{t('cli.ai.searching')}[/dim]")
        cards = engine.dokkandb.search_cards(query, limit=12)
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

        chosen_id = questionary.select(t("cli.ai.select_leader"), choices=choices).ask()
        if not chosen_id or chosen_id == "cancel":
            return

        card_data = engine.dokkandb.get_card(int(chosen_id))
        if not card_data:
            console.print(f"[red]{t('cli.ai.could_not_load_card')}[/red]")
            return

        target_card = DokkanCard.from_dokkandb(card_data)
        catalog = engine.dokkandb.get_cards_catalog()
        candidate_pool = [
            DokkanCard.from_dokkandb(raw)
            for raw in catalog[:300]
            if int(raw.get("id") or 0) != target_card.id
        ]
        partners = find_best_partners_for_card(target_card, candidate_pool, top_k=7)
        render_linking_partners(target_card, partners, console=console)


def manage_ownership_menu(console: Console) -> None:
    """Interactive menu to inspect or reset ~/.dokkan-farmer/ownership.json."""
    from dokkan_eza_link_farmer.ai.ownership_store import OwnershipStore

    store = OwnershipStore()
    console.print(
        f"\n[bold cyan]📦 Lazy Box Ownership[/bold cyan] "
        f"(owned: [green]{len(store.owned_ids)}[/green], "
        f"missing: [yellow]{len(store.excluded_ids)}[/yellow])"
    )
    choice = questionary.select(
        "Manage ownership.json:",
        choices=[
            questionary.Choice(title="Reset missing units only", value="reset_missing"),
            questionary.Choice(title="Reset all (owned + missing)", value="reset_all"),
            questionary.Choice(title="Back", value="back"),
        ],
    ).ask()
    if choice == "reset_missing":
        store.reset_missing()
        store.save()
        console.print("[green]✅ Cleared missing units in ownership.json.[/green]")
    elif choice == "reset_all":
        store.reset_all()
        store.save()
        console.print("[green]✅ Reset ownership.json.[/green]")
