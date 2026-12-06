from __future__ import annotations

from typing import Any

from rich.console import Console, Group
from rich.markdown import Markdown
from rich.panel import Panel
from rich.table import Table
from rich.text import Text

from dokkan_eza_link_farmer.ai.boss_models import DIFFICULTY_NAMES
from dokkan_eza_link_farmer.ai.passive_parser import calculate_team_conditional_defense
from dokkan_eza_link_farmer.core.i18n import get_language, t
from dokkan_eza_link_farmer.ui.formatters import (
    element_color,
    render_team_summary_table_rich,
    rich_formatted_name,
)


def render_stage_intel_rich(boss_stage: Any, language: str | None = None) -> Panel:
    """Renders a rich panel of complete stage intelligence: Battles, HP, ATK, Actions, Immunities, and Stacking."""
    lang = language or get_language()
    is_it = lang == "it"
    total_battles = getattr(boss_stage, "total_battles", 1)
    is_multi_battle = getattr(boss_stage, "is_multi_battle", False)
    phases = getattr(boss_stage, "phases", [])

    if is_it:
        battle_word = "Battaglie" if total_battles > 1 else "Battaglia"
        title = (
            f"🎯 Stage Intelligence: {boss_stage.event_name} - "
            f"{boss_stage.stage_name} ({total_battles} {battle_word})"
        )
    else:
        battle_word = "Battles" if total_battles > 1 else "Battle"
        title = (
            f"🎯 Stage Intelligence: {boss_stage.event_name} - "
            f"{boss_stage.stage_name} ({total_battles} {battle_word})"
        )

    table = Table(
        title=title, show_header=True, header_style="bold magenta", padding=(0, 1), expand=True
    )
    table.add_column("Fase" if is_it else "Phase", style="bold cyan", min_width=10, no_wrap=True)
    table.add_column(
        "Boss Nemico" if is_it else "Boss Enemy", style="bold", ratio=3, min_width=14, no_wrap=False
    )
    table.add_column("HP", justify="right", style="green", min_width=5, no_wrap=True)
    table.add_column("ATK / Super", justify="right", style="yellow", min_width=11, no_wrap=False)
    table.add_column("Azioni" if is_it else "Actions", justify="center", min_width=5, no_wrap=True)
    table.add_column(
        "Gimmick & Immunità" if is_it else "Gimmicks & Immunities",
        style="white",
        ratio=3,
        min_width=14,
        no_wrap=False,
    )
    table.add_column("Stacking DEF", justify="center", min_width=8, no_wrap=False)

    for p in phases:
        phase_label = (
            f"B{getattr(p, 'battle_index', 1)} - R{getattr(p, 'round_index', 1)} "
            f"(F{getattr(p, 'phase_index', 1)})"
        )
        elem_name = getattr(p, "element_name", "")
        elem_style = element_color(getattr(p, "element", 0), elem_name)

        if getattr(p, "is_multi_enemy", False):
            e_cnt = getattr(p, "enemy_count", len(getattr(p, "bosses", [])))
            boss_text = Text()
            enemies_label = "Nemici" if is_it else "Enemies"
            boss_text.append(f"👥 {e_cnt} {enemies_label} ({elem_name})\n", style="bold cyan")
            bosses = getattr(p, "bosses", [])
            for idx, b in enumerate(bosses):
                b_style = element_color(getattr(b, "element", 0), getattr(b, "type_name", ""))
                boss_text.append(f"• [{b.type_name}] {b.name}", style=b_style)
                if idx < len(bosses) - 1:
                    boss_text.append("\n")
        else:
            b = p.bosses[0] if getattr(p, "bosses", None) else None
            b_name = b.name if b else "Boss"
            boss_text = Text(f"[{elem_name}] {b_name}", style=elem_style)

        hp_val = getattr(p, "hp", 0)
        atk_val = getattr(p, "atk", 0)
        sa_val = getattr(p, "estimated_sa_damage", 0)
        act_val = getattr(p, "actions_per_turn", 0)
        skills = getattr(p, "special_skills", [])

        hp_str = (
            f"{hp_val / 1_000_000:.0f}M"
            if hp_val >= 1_000_000
            else (f"{hp_val:,}" if hp_val else "-")
        )
        atk_str = f"{atk_val / 1_000:.0f}k / ~{sa_val / 1_000_000:.1f}M" if atk_val else "-"
        act_str = f"{act_val}/t" if act_val else "-"
        gimmicks_str = ", ".join(skills) if skills else ("Nessuna" if is_it else "None")

        p_idx = getattr(p, "phase_index", 1)
        is_new = getattr(p, "is_new_battle", False)
        if p_idx == 1:
            stack_text = Text("Inizio (0)" if is_it else "Start (0)", style="dim")
        elif is_new:
            stack_text = Text("⚠️ Reset a 0!" if is_it else "⚠️ Reset to 0!", style="bold red")
        else:
            stack_text = Text("Mantiene" if is_it else "Keeps", style="bold green")

        table.add_row(
            phase_label,
            boss_text,
            hp_str,
            atk_str,
            act_str,
            gimmicks_str,
            stack_text,
        )

    content: Any
    if is_multi_battle:
        warning_text = (
            "[bold yellow]⚠️ NOTA MULTI-BATTAGLIA:[/bold yellow] "
            "[bold red]Lo Stacking di ATK e DEF si AZZERA all'inizio di ciascuna nuova battaglia "
            "(i buff accumulati NON si trasferiscono tra Battaglia 1, 2 e 3)![/bold red]\n"
            "[dim]Le rotazioni A e B sono coppie d'ancoraggio sinergiche: puoi e devi adattarle "
            "dinamicamente in base ai tipi e agli attacchi di ogni fase.[/dim]\n"
        )
        content = Group(warning_text, table)
    else:
        content = table

    diff_val = getattr(boss_stage, "difficulty_name", getattr(boss_stage, "difficulty", 1))
    return Panel(
        content,
        title=title,
        subtitle=f"[dim]Fasi totali: {len(phases)} | Difficoltà: {diff_val}[/dim]",
        border_style="cyan",
    )


def render_stage_boss_info(
    boss_info: dict[str, Any],
    target_stage_name: str | None,
    target_stage_num: int,
    console: Console | None = None,
) -> None:
    """Renders stage boss telemetry table with phase info, typing, and immunities."""
    c = console or Console()
    if not boss_info or not boss_info.get("phases"):
        return
    diff_val = boss_info.get("difficulty")
    diff_str = (
        f" | {DIFFICULTY_NAMES.get(diff_val, f'Diff {diff_val}')}" if diff_val is not None else ""
    )
    t_boss = Table(
        title=f"{t('cli.challenge.stage_boss_info_title')} - {target_stage_name} (Stage {target_stage_num}{diff_str})",
        border_style="magenta",
        expand=True,
    )
    t_boss.add_column(
        t("cli.briefing.phase"), style="bold cyan", justify="center", width=12, no_wrap=True
    )
    t_boss.add_column(t("cli.briefing.boss_enemy"), style="bold", ratio=3, no_wrap=False)
    t_boss.add_column(t("cli.briefing.typing"), style="bold yellow", width=15, no_wrap=True)
    t_boss.add_column(t("cli.briefing.mechanics_immunities"), style="dim", ratio=4, no_wrap=False)

    for ph in boss_info.get("phases") or []:
        if not ph:
            continue
        ph_num = ph.get("phase", 1) if isinstance(ph, dict) else 1
        raw_bosses = (ph.get("bosses") if isinstance(ph, dict) else []) or []
        for b in raw_bosses:
            if not b:
                continue
            b_name = (
                b.get("name", t("cli.briefing.unknown_boss")) if isinstance(b, dict) else str(b)
            )
            b_type = (
                b.get("type_name", t("cli.briefing.unknown"))
                if isinstance(b, dict)
                else t("cli.briefing.unknown")
            )
            raw_mechs = (b.get("mechanics") if isinstance(b, dict) else []) or []
            mechs_list = []
            for m in raw_mechs:
                if isinstance(m, dict):
                    m_name = m.get("name")
                    if m_name:
                        mechs_list.append(str(m_name))
                elif isinstance(m, str) and m:
                    mechs_list.append(m)
            mechs = ", ".join(mechs_list) or t("cli.briefing.none")
            t_boss.add_row(t("cli.briefing.phase_num", num=ph_num), str(b_name), str(b_type), mechs)
    c.print(t_boss)


def render_mission_batches(
    batches: list[Any],
    ev_name: str,
    target_stage_num: int,
    saved: int,
    total_missions: int,
    console: Console | None = None,
) -> None:
    """Renders bundled challenge mission batches table and savings badge."""
    c = console or Console()
    batches = batches or []
    if target_stage_num > 0:
        c.print(
            f"[bold cyan]{t('cli.challenge.stage_missions_found', stage=target_stage_num, total=total_missions, batches=len(batches))}[/bold cyan]"
        )
    else:
        c.print(
            f"[bold cyan]{t('cli.challenge.missions_found', total=total_missions, batches=len(batches))}[/bold cyan]"
        )

    if saved > 0:
        c.print(f"[bold green]{t('cli.challenge.savings_badge', saved=saved)}[/bold green]")

    t_batches = Table(
        title=t("cli.briefing.mission_batches_title", name=ev_name, stage=target_stage_num),
        border_style="green",
        expand=True,
    )
    t_batches.add_column(t("cli.briefing.col_batch"), style="bold cyan", width=14, no_wrap=True)
    t_batches.add_column(t("cli.briefing.col_requirements"), style="bold", ratio=4, no_wrap=False)
    t_batches.add_column(
        t("cli.briefing.col_missions_cleared"), style="dim", ratio=3, no_wrap=False
    )

    for idx, b in enumerate(batches, 1):
        raw_missions = getattr(b, "missions", []) or []
        m_names = ", ".join(f"#{getattr(m, 'id', m)}" for m in raw_missions) or t(
            "cli.briefing.standard_clear"
        )
        summary = str(getattr(b, "summary", "") or t("cli.briefing.standard_clear"))
        t_batches.add_row(t("cli.briefing.run_batch_num", idx=idx), summary, m_names)

    c.print(t_batches)


def render_endgame_header(
    stage: Any,
    dry_run: bool = False,
    force_solve: bool = False,
    mission_batch: Any | None = None,
    console: Console | None = None,
) -> None:
    """Renders autonomous AI Endgame Runner tactical banner."""
    c = console or Console()
    dry_badge = " [bold magenta][DRY-RUN SIMULATION][/bold magenta]" if dry_run else ""
    force_badge = " [bold red][FORCE-SOLVE][/bold red]" if force_solve else ""
    batch_summary = getattr(mission_batch, "summary", str(mission_batch)) if mission_batch else ""
    mission_line = (
        f"\n[bold yellow]Target Missions:[/bold yellow] [green]{batch_summary}[/green]"
        if batch_summary
        else ""
    )
    event_name = getattr(stage, "event_name", "Challenge Event")
    stage_name = getattr(stage, "stage_name", "Stage")
    stage_id = getattr(stage, "stage_id", "?")
    phases = getattr(stage, "phases", []) or []
    c.print(
        Panel.fit(
            f"[bold cyan]⚔️ Dokkan AI Endgame Autonomous Runner[/bold cyan]{dry_badge}{force_badge}\n"
            f"[bold yellow]Event:[/bold yellow] {event_name}\n"
            f"[bold yellow]Stage:[/bold yellow] {stage_name} (ID: {stage_id}){mission_line}\n"
            f"[bold yellow]Phases:[/bold yellow] {len(phases)} sequential battles\n"
            f"[dim]Adaptive Trial & Error loop with Episodic Memory & Surgical Team Swapping[/dim]",
            border_style="cyan",
        )
    )


def render_endgame_result(res: Any, console: Console | None = None) -> None:
    """Renders stage clear or defeat summary card."""
    c = console or Console()
    attempts = getattr(res, "attempts", 1)
    if getattr(res, "success", False):
        c.print(f"\n[bold green]🏆 STAGE CLEARED in {attempts} attempt(s)![/bold green]")
        winning_team = getattr(res, "winning_team", []) or []
        if winning_team:
            winning_cards_str = ", ".join(
                f"[{element_color(getattr(card, 'element', 0) if isinstance(getattr(card, 'element', 0), int) else 0, getattr(card, 'element_name', '') if isinstance(getattr(card, 'element_name', ''), str) else '')}][{getattr(card, 'element_name', '')}] {getattr(card, 'name', '')}[/]"
                for card in winning_team
            )
        else:
            winning_cards_str = "Team N/A"
        c.print(f"[bold]Winning Team:[/bold] {winning_cards_str}")
    else:
        c.print(
            f"\n[bold red]❌ Run finished without clear ({attempts} attempts reached).[/bold red]"
        )


def render_ai_stage_synthesis_header(stage: Any, console: Console | None = None) -> None:
    """Renders stage briefing panel before AI team synthesis."""
    c = console or Console()

    def _fmt_phase(p: Any) -> str:
        if isinstance(p, dict):
            en = str(p.get("element_name") or p.get("type_name") or "Boss")
            el = int(p.get("element") or 0)
        else:
            en = str(getattr(p, "element_name", None) or "Boss")
            el = int(getattr(p, "element", 0) or 0)
        color = element_color(el, en)
        return f"[{color}]{en}[/{color}]" if color != "bold white" else en

    def _get_flag(p: Any, flag: str) -> bool:
        if isinstance(p, dict):
            return bool(p.get(flag))
        return bool(getattr(p, flag, False))

    raw_phases = getattr(stage, "phases", []) or []
    phases_str = " -> ".join(_fmt_phase(p) for p in raw_phases) if raw_phases else "Standard Boss"
    gimmicks = []
    if any(_get_flag(p, "cancels_dodge") for p in raw_phases):
        gimmicks.append("Cancels Dodge")
    if any(_get_flag(p, "has_aoe") for p in raw_phases):
        gimmicks.append("AoE Attack")
    if any(_get_flag(p, "locks_slots") for p in raw_phases):
        gimmicks.append("Locks Slots")
    gimmicks_str = f" [{', '.join(gimmicks)}]" if gimmicks else ""

    total_battles = getattr(stage, "total_battles", 1)
    s_suffix = (
        ("e" if total_battles > 1 else "a")
        if get_language() == "it"
        else ("s" if total_battles != 1 else "")
    )
    battles_str = t("cli.briefing.battles_count", count=total_battles, s=s_suffix)
    stack_warn = t("cli.briefing.stack_warn") if getattr(stage, "is_multi_battle", False) else ""
    phases_text = t("cli.briefing.phases_count", count=len(raw_phases), phases=phases_str)

    ev_name = getattr(stage, "event_name", "Challenge Event")
    st_name = getattr(stage, "stage_name", "Stage")
    st_id = getattr(stage, "stage_id", "?")

    worst_sa = max(
        (
            int(p.get("estimated_sa_damage", 0) or 0)
            if isinstance(p, dict)
            else int(getattr(p, "estimated_sa_damage", 0) or 0)
            for p in raw_phases
        ),
        default=0,
    )
    sa_summary = f" | Worst SA: ~{worst_sa / 1_000_000:.2f}M" if worst_sa > 0 else ""

    c.print(
        Panel.fit(
            f"[bold cyan]{t('cli.briefing.ai_synthesis_for', name=ev_name)}[/bold cyan]\n"
            f"[bold yellow]{t('cli.briefing.stage_label')}[/bold yellow] {st_name} (ID: {st_id})\n"
            f"[bold yellow]{t('cli.briefing.structure_label')}[/bold yellow] {battles_str} ({phases_text}){sa_summary}{gimmicks_str}{stack_warn}\n"
            f"[dim]{t('cli.briefing.consulting_solver')}[/dim]",
            border_style="cyan",
        )
    )


def render_team_presentation(
    rec: Any,
    console: Console | None = None,
    title: str = "",
    shortlist: list[Any] | None = None,
) -> None:
    """Displays rich team representation with Dokkan typing colors for all cards."""
    c = console or Console()

    from dokkan_eza_link_farmer.ai.support_catalog import (
        get_recommended_support_items,
        get_recommended_support_memory,
    )

    # 0. Complete Stage Intelligence (Battles, HP, ATK, Actions, Immunities, Stacking Status)
    stage_obj = getattr(rec, "boss_stage", None)
    if stage_obj and getattr(stage_obj, "phases", None):
        c.print(render_stage_intel_rich(stage_obj))

    # 0.1. Mission Completion Banner if targeted
    if getattr(rec, "mission_summary", None):
        c.print(
            Panel(
                f"[bold green]{t('cli.briefing.solved_for_missions', summary=rec.mission_summary)}[/bold green]\n"
                f"[bold cyan]{t('cli.briefing.all_members_comply')}[/bold cyan]",
                border_style="green",
                expand=True,
            )
        )

    # 1. 6+1 Team Summary Table with Dokkan Colors
    c.print(
        render_team_summary_table_rich(
            rec.all_cards,
            rec.leader,
            boss_stage=getattr(rec, "boss_stage", None),
            friend_leader=getattr(rec, "friend_leader", None) if rec.all_cards else None,
            rotation_a=getattr(rec, "rotation_a", None),
            rotation_b=getattr(rec, "rotation_b", None),
            floaters=getattr(rec, "floaters", None),
        )
    )

    # 2. Rotations Breakdown Table with Dokkan Colors (7 combat units: Rot A, Rot B, Floaters)
    def _render_card_name(card_obj: Any) -> Any:
        if card_obj is None:
            return "None"
        if isinstance(getattr(card_obj, "element_name", None), str) or (
            isinstance(getattr(card_obj, "element", None), int)
            and not isinstance(getattr(card_obj, "element", None), bool)
        ):
            return rich_formatted_name(card_obj)
        return str(getattr(card_obj, "name", card_obj))

    def _get_card_badge(card: Any, leader: Any, friend: Any, is_floater: bool = False) -> Any:
        base = _render_card_name(card)
        loc_label = t("cli.briefing.floater") if is_floater else t("cli.briefing.rotation")
        # 1. Distinguish between Friend Leader and Player Leader even if card.id == friend.id
        if getattr(card, "is_friend_leader", False) or (friend is not None and card is friend):
            badge = Text(t("cli.briefing.friend_badge", loc=loc_label), style="bold cyan")
            return Text.assemble(base, badge)
        if (leader is not None and card is leader) or (
            leader is not None
            and getattr(card, "id", None) is not None
            and getattr(card, "id", None) == getattr(leader, "id", None)
        ):
            badge = Text(t("cli.briefing.leader_badge", loc=loc_label), style="bold green")
            return Text.assemble(base, badge)
        return base

    def _get_card_tactical_role(
        card: Any, is_slot1: bool = False, team: list[Any] | None = None
    ) -> str:
        if card is None:
            return (
                t("cli.briefing.role_solid_defense")
                if is_slot1
                else t("cli.briefing.role_attacker")
            )
        tags = []
        if getattr(card, "has_guard", False):
            tags.append(t("cli.briefing.tag_guard"))

        # Evaluate dynamic team-conditional DR
        team_def = calculate_team_conditional_defense(card, team) if team else {}

        base_dr = getattr(card, "damage_reduction_percent", 0)
        team_dr = team_def.get("dr", base_dr)

        # Calculate max potential DR with full conditions/orbs
        max_dr = getattr(card, "max_damage_reduction_percent", 0)
        if (
            hasattr(card, "base_form")
            and card.base_form
            and hasattr(card.base_form, "passive_tags")
        ):
            pt = card.base_form.passive_tags
            if pt.team_conditional_buffs:
                cond_sum = pt.dr_base_percent + sum(
                    b.dr_percent for b in pt.team_conditional_buffs if b.dr_percent
                )
                max_dr = max(max_dr, cond_sum)

        if team_dr > 0:
            if max_dr > team_dr:
                tags.append(t("cli.briefing.tag_dr_range", min=team_dr, max=max_dr))
            else:
                tags.append(t("cli.briefing.tag_dr", val=team_dr))
        elif max_dr > 0:
            tags.append(t("cli.briefing.tag_dr_up_to", val=max_dr))
        elif getattr(card, "has_damage_reduction", False):
            tags.append("DR")
        if getattr(card, "has_target_taunt", False):
            tags.append(t("cli.briefing.tag_taunt"))
        if getattr(card, "has_stacking_def", False):
            tags.append(t("cli.briefing.tag_stack_def"))
        if getattr(card, "has_dodge", False):
            tags.append(t("cli.briefing.tag_dodge"))
        if getattr(card, "has_active_skill", False):
            tags.append(t("cli.briefing.tag_active"))
        if getattr(card, "has_standby", False):
            tags.append(t("cli.briefing.tag_standby"))
        if getattr(card, "has_support", False):
            tags.append(t("cli.briefing.tag_support"))
        if getattr(card, "has_orb_changing", False):
            tags.append(t("cli.briefing.tag_orbs"))

        if not tags:
            return (
                t("cli.briefing.role_solid_defense")
                if is_slot1
                else t("cli.briefing.role_attacker")
            )
        return " | ".join(tags[:3])

    t_team = Table(
        title=title or f"🔄 {t('cli.ai.rotations_title')}",
        title_style="bold yellow",
        border_style="bright_blue",
        header_style="bold cyan",
        expand=True,
    )
    t_team.add_column(
        t("cli.briefing.col_rotation"),
        style="bold cyan",
        justify="center",
        width=14,
        no_wrap=True,
    )
    t_team.add_column(t("cli.briefing.col_position"), justify="center", width=16, no_wrap=True)
    t_team.add_column(t("cli.briefing.col_character"), ratio=5, no_wrap=False)
    t_team.add_column(t("cli.briefing.col_tactical_role"), style="green", ratio=3, no_wrap=False)
    t_team.add_column(t("cli.briefing.col_link_synergy"), style="dim", ratio=3, no_wrap=False)

    all_team = getattr(rec, "all_cards", None)

    # Rotazione A
    rot_a_ki = list(getattr(rec.rotation_a, "shared_ki_links", []) or [])
    rot_a_links = list(getattr(rec.rotation_a, "shared_links", []) or [])
    t_team.add_row(
        t("cli.briefing.rotation_a"),
        f"[bold red]{t('cli.briefing.slot1_tank')}[/bold red]",
        _get_card_badge(rec.rotation_a.slot1, rec.leader, rec.friend_leader, is_floater=False),
        _get_card_tactical_role(rec.rotation_a.slot1, is_slot1=True, team=all_team),
        f"🔗 {', '.join(rot_a_links[:4])} (⚡ {len(rot_a_ki)} Ki)"
        if rot_a_links
        else t("cli.briefing.main_defender"),
    )
    t_team.add_row(
        "",
        f"[bold yellow]{t('cli.briefing.slot2_dps')}[/bold yellow]",
        _get_card_badge(rec.rotation_a.slot2, rec.leader, rec.friend_leader, is_floater=False),
        _get_card_tactical_role(rec.rotation_a.slot2, is_slot1=False, team=all_team),
        f"link={len(rot_a_links)}, Ki={len(rot_a_ki)}, syn={rec.rotation_a.synergy_score:.1f}",
    )

    t_team.add_section()

    # Rotazione B
    rot_b_ki = list(getattr(rec.rotation_b, "shared_ki_links", []) or [])
    rot_b_links = list(getattr(rec.rotation_b, "shared_links", []) or [])
    t_team.add_row(
        t("cli.briefing.rotation_b"),
        f"[bold red]{t('cli.briefing.slot1_tank')}[/bold red]",
        _get_card_badge(rec.rotation_b.slot1, rec.leader, rec.friend_leader, is_floater=False),
        _get_card_tactical_role(rec.rotation_b.slot1, is_slot1=True, team=all_team),
        f"🔗 {', '.join(rot_b_links[:4])} (⚡ {len(rot_b_ki)} Ki)"
        if rot_b_links
        else t("cli.briefing.main_defender"),
    )
    t_team.add_row(
        "",
        f"[bold yellow]{t('cli.briefing.slot2_dps')}[/bold yellow]",
        _get_card_badge(rec.rotation_b.slot2, rec.leader, rec.friend_leader, is_floater=False),
        _get_card_tactical_role(rec.rotation_b.slot2, is_slot1=False, team=all_team),
        f"link={len(rot_b_links)}, Ki={len(rot_b_ki)}, syn={rec.rotation_b.synergy_score:.1f}",
    )

    t_team.add_section()

    # Floaters (Slot 3)
    for idx, fl in enumerate(rec.floaters, 1):
        t_team.add_row(
            t("cli.briefing.floaters") if idx == 1 else "",
            f"[dim]Slot 3 (#{idx})[/dim]",
            _get_card_badge(fl, rec.leader, rec.friend_leader, is_floater=True),
            _get_card_tactical_role(fl, is_slot1=False, team=all_team),
            t("cli.briefing.floater_note"),
        )

    c.print(t_team)

    # Support Items & Support Memory Tables
    items = get_recommended_support_items(max_items=4)
    if items:
        t_items = Table(
            title=t("cli.briefing.support_items_title"),
            title_style="bold green",
            border_style="green",
            expand=True,
        )
        t_items.add_column(
            t("cli.briefing.col_priority"),
            justify="center",
            style="bold yellow",
            width=10,
            no_wrap=True,
        )
        t_items.add_column(t("cli.briefing.col_item"), style="bold white", width=18, no_wrap=False)
        t_items.add_column(
            t("cli.briefing.col_tactical_effect"), style="cyan", ratio=4, no_wrap=False
        )
        t_items.add_column(
            t("cli.briefing.col_recommended_usage"), style="dim", ratio=4, no_wrap=False
        )
        for it in items:
            t_items.add_row(
                f"#{it.get('rank', 1)}",
                str(it.get("name", "")),
                str(it.get("effect", "")),
                str(it.get("usage", "")),
            )
        c.print(t_items)

    mem = get_recommended_support_memory(rec.all_cards)
    if mem:
        t_mem = Table(
            title=t("cli.briefing.support_memory_title"),
            title_style="bold magenta",
            border_style="magenta",
            expand=True,
        )
        t_mem.add_column(
            t("cli.briefing.col_memory_name"), style="bold white", width=22, no_wrap=False
        )
        t_mem.add_column(
            t("cli.briefing.col_duration"),
            justify="center",
            style="bold cyan",
            width=12,
            no_wrap=True,
        )
        t_mem.add_column(
            t("cli.briefing.col_tactical_effect"), style="yellow", ratio=4, no_wrap=False
        )
        t_mem.add_column(
            t("cli.briefing.col_condition_category"), style="dim", ratio=4, no_wrap=False
        )
        t_mem.add_row(
            str(mem.get("name", "")),
            str(mem.get("duration", "")),
            str(mem.get("effect", "")),
            str(mem.get("condition", "")),
        )
        c.print(t_mem)

    # 3. Top-5 Substitutes Shortlist with Dokkan Colors
    if shortlist:
        t_short = Table(
            title=t("cli.briefing.shortlist_title"),
            border_style="cyan",
            expand=True,
        )
        t_short.add_column(
            t("cli.briefing.col_rank"),
            style="bold cyan",
            justify="center",
            width=8,
            no_wrap=True,
        )
        t_short.add_column(t("cli.briefing.col_candidate"), ratio=5, no_wrap=False)
        t_short.add_column(
            t("cli.briefing.col_score"),
            justify="right",
            style="yellow",
            width=10,
            no_wrap=True,
        )
        t_short.add_column(t("cli.briefing.col_key_strengths"), style="dim", ratio=5, no_wrap=False)
        for idx, cand in enumerate(shortlist[:5], 1):
            reason_str = getattr(cand, "reasoning", "")
            if not reason_str and getattr(cand, "counter_points", None):
                reason_str = "; ".join(cand.counter_points)
            cand_card = getattr(cand, "card", None)
            if not reason_str and cand_card and getattr(cand_card, "categories", None):
                reason_str = ", ".join(cand_card.categories[:3])
            c_name = _render_card_name(cand_card) if cand_card is not None else str(cand_card)
            score_val = getattr(cand, "score", 0.0)
            score_str = (
                f"{score_val:.1f}" if isinstance(score_val, (int, float)) else str(score_val)
            )
            t_short.add_row(
                f"#{idx}",
                c_name,
                score_str,
                reason_str or t("cli.briefing.synergy_pick"),
            )
        c.print(t_short)

    if rec.ai_reasoning:
        c.print(
            Panel(
                f"[italic dim cyan]{rec.ai_reasoning}[/italic dim cyan]",
                title=f"🧠 {t('cli.ai.reasoning_title')}",
                border_style="magenta",
                expand=True,
            )
        )

    if rec.tactical_analysis:
        c.print(
            Panel(
                Markdown(rec.tactical_analysis),
                title=f"⚔️ {t('cli.ai.tactical_title')}",
                border_style="yellow",
                expand=True,
            )
        )


def render_linking_partners(
    target_card: Any,
    partners: list[tuple[Any, float, list[str]]],
    console: Console | None = None,
) -> None:
    """Renders table of top linking partners for a card."""
    c = console or Console()
    full_name = getattr(target_card, "full_name", None) or getattr(
        target_card, "name", str(target_card)
    )
    table = Table(
        title=t("cli.briefing.partners_title", name=full_name),
        border_style="green",
        expand=True,
    )
    table.add_column(t("cli.briefing.col_rank"), style="bold cyan", width=8, no_wrap=True)
    table.add_column(t("cli.briefing.col_partner_card"), ratio=4, no_wrap=False)
    table.add_column(
        t("cli.briefing.col_synergy"), justify="right", style="yellow", width=10, no_wrap=True
    )
    table.add_column(t("cli.briefing.col_shared_links"), style="dim", ratio=4, no_wrap=False)

    for idx, (p_card, score, shared) in enumerate(partners, 1):
        p_name = (
            rich_formatted_name(p_card)
            if (
                isinstance(getattr(p_card, "element_name", None), str)
                or (
                    isinstance(getattr(p_card, "element", None), int)
                    and not isinstance(getattr(p_card, "element", None), bool)
                )
            )
            else str(getattr(p_card, "name", p_card))
        )
        table.add_row(
            f"#{idx}",
            p_name,
            f"{score:.1f}",
            ", ".join(shared),
        )

    c.print(table)
