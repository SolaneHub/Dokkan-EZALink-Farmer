from __future__ import annotations

from typing import Any

from rich.console import Console, Group
from rich.panel import Panel
from rich.table import Table
from rich.text import Text

from dokkan_eza_link_farmer.ai.models.boss_models import DIFFICULTY_NAMES
from dokkan_eza_link_farmer.core.i18n import get_language, t
from dokkan_eza_link_farmer.ui.formatters import (
    element_color,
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

    table = Table(show_header=True, header_style="bold magenta", padding=(0, 1), expand=True)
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
        subtitle=f"[dim]Total Phases: {len(phases)} | Difficulty: {diff_val}[/dim]",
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
