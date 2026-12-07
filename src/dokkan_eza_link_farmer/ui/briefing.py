from __future__ import annotations

from typing import Any

from rich.console import Console, Group
from rich.panel import Panel
from rich.table import Table
from rich.text import Text

from dokkan_eza_link_farmer.ai.boss_models import DIFFICULTY_NAMES
from dokkan_eza_link_farmer.ai.passive_parser import calculate_team_conditional_defense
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


def render_team_presentation(
    rec: Any,
    console: Console | None = None,
    title: str = "",
    shortlist: list[Any] | None = None,
    card_lookup: Any | None = None,
) -> None:
    """Displays minimal, clean 5-section CLI team presentation."""
    from rich import box

    _ = title
    c = console or Console()

    from dokkan_eza_link_farmer.ai.card_heuristics import is_slot1_viable
    from dokkan_eza_link_farmer.ai.card_models import DokkanCard
    from dokkan_eza_link_farmer.ai.passive_parser import (
        get_defense_profile,
        parse_defense_mechanics,
    )
    from dokkan_eza_link_farmer.ai.solver_scoring import (
        calculate_damage_taken,
        estimate_sot_defense,
        evaluate_card,
    )
    from dokkan_eza_link_farmer.ai.support_catalog import (
        get_recommended_support_items,
        get_recommended_support_memory,
    )

    stage_obj = getattr(rec, "boss_stage", None)
    phases = list(getattr(stage_obj, "phases", None) or []) if stage_obj else []
    all_team = list(getattr(rec, "all_cards", None) or [])
    leader = getattr(rec, "leader", None)
    friend = getattr(rec, "friend_leader", None)
    eff_friend = friend if friend is not None else leader
    roster_7 = [*all_team, eff_friend] if eff_friend is not None else all_team

    def _fmt_m(val: float | None) -> str:
        if not val or val <= 0:
            return "-"
        if val >= 1_000_000:
            return f"~{val / 1_000_000:.2f}M"
        return f"~{int(val) // 1000}k"

    def _short_type(card: Any) -> Text:
        ename = str(getattr(card, "element_name", "") or "")
        parts = ename.split()
        if len(parts) == 2:
            prefix = "S." if parts[0].lower() == "super" else "E."
            short = f"{prefix}{parts[1].upper()}"
        else:
            short = ename or "-"
        col = element_color(int(getattr(card, "element", 0) or 0))
        return Text(short, style=col)

    def _clickable_id(card: Any) -> str:
        cid = int(getattr(card, "id", 0) or 0)
        if cid <= 0:
            return "-"
        return f"[link=https://dokkaninfo.com/cards/{cid}]{cid}[/link]"

    def _format_card_meta_line(card: Any) -> str:
        parts: list[str] = []
        rarity = getattr(card, "rarity", None)
        if rarity == 5:
            parts.append("LR")
        elif rarity == 4:
            parts.append("UR")
        elif rarity == 3:
            parts.append("SSR")
        cost = getattr(card, "cost", None)
        if isinstance(cost, int) and cost > 0:
            parts.append(f"Cost {cost}")
        if getattr(card, "is_seza", False):
            parts.append("SEZA")
        elif getattr(card, "is_eza", False) or getattr(card, "has_eza", False):
            parts.append("EZA")
        sub = str(getattr(card, "subname", "") or getattr(card, "title", "") or "").strip()
        if sub:
            parts.append(sub)
        return " · ".join(parts)

    def _unit_cell(card: Any, is_friend_slot: bool = False) -> Text:
        if card is None:
            return Text("None")
        name = str(getattr(card, "name", "Unknown") or "Unknown").replace("\n", " ").strip()
        col = element_color(int(getattr(card, "element", 0) or 0))
        line1 = Text(name, style=f"bold {col}")
        if (
            is_friend_slot
            or getattr(card, "is_friend_leader", False)
            or (friend is not None and card is friend)
        ):
            line1.append(" [Friend]", style="bold cyan")
        elif (leader is not None and card is leader) or (
            leader is not None
            and getattr(card, "id", None) is not None
            and getattr(card, "id", None) == getattr(leader, "id", None)
        ):
            line1.append(" [Lead]", style="bold green")
        meta = _format_card_meta_line(card)
        if meta:
            return Text.assemble(line1, "\n", Text(meta, style="dim"))
        return line1

    def _kit_badges(card: Any) -> str:
        if card is None:
            return "-"
        tags: list[str] = []
        base_pt = (
            getattr(card.base_form, "passive_tags", None)
            if hasattr(card, "base_form") and card.base_form is not None
            else None
        )
        if getattr(card, "has_guard", False):
            if base_pt is not None and (
                getattr(base_pt, "has_domain_only_guard", False)
                or (
                    not getattr(base_pt, "is_guard_unconditional", True)
                    and not getattr(base_pt, "has_guard", False)
                )
            ):
                tags.append("Guard (Cond.)")
            else:
                tags.append("Guard")
        cid = int(getattr(card, "card_id", getattr(card, "id", 0)) or 0)
        struct_prof = None
        if cid > 0:
            try:
                from dokkan_eza_link_farmer.ai.stats_engine import compute_defense_profile

                cand_prof = compute_defense_profile(cid, lead_pct=200.0, cache_only=True)
                if cand_prof.base_def_55 > 0:
                    struct_prof = cand_prof
            except Exception:
                struct_prof = None

        if struct_prof is not None:
            pre_c = min(100, round(struct_prof.pre_hit_dr))
            post_c = min(100, round(struct_prof.post_attack_dr))
            if struct_prof.pre_hit_guard:
                tags.append("Guard")
            elif struct_prof.post_attack_guard:
                if pre_c > post_c:
                    tags = [t_item for t_item in tags if t_item != "Guard"]
                    tags.append("Guard (post-hit)")
                else:
                    tags.append("Guard")
            if post_c > pre_c:
                tags.append(
                    f"DR {pre_c}% ({post_c}% post-SA)"
                    if pre_c > 0
                    else f"DR up to {post_c}% post-SA"
                )
            elif pre_c > post_c:
                from dokkan_eza_link_farmer.ai.passive_text_rules import BEFORE_RECEIVING_PATTERNS

                p_low = (getattr(card, "passive_skill", "") or "").lower()
                dr_tag = (
                    "1st-hit"
                    if any(p in p_low for p in BEFORE_RECEIVING_PATTERNS)
                    else "pre-attack"
                )
                tags.append(
                    f"DR {post_c}% ({pre_c}% {dr_tag})" if post_c > 0 else f"DR {pre_c}% {dr_tag}"
                )
            elif pre_c > 0:
                tags.append(f"DR {pre_c}%")
            if getattr(card, "has_stacking_def", False):
                tags.append("Stack")
            if struct_prof.dodge_chance > 0:
                tags.append("Dodge")
            if getattr(card, "has_orb_changing", False):
                tags.append("Orbs")
            if getattr(card, "has_support", False):
                tags.append("Support")
            return " · ".join(list(dict.fromkeys(tags))[:3]) if tags else "Attacker"

        team_def = calculate_team_conditional_defense(card, all_team) if all_team else {}
        base_dr = int(getattr(card, "damage_reduction_percent", 0) or 0)
        team_dr = int(team_def.get("dr", base_dr) or 0)
        max_dr = int(getattr(card, "max_damage_reduction_percent", 0) or 0)
        def_prof = getattr(card, "defense_profile", None)
        post_dr = int(getattr(def_prof, "post_attack_dr_percent", 0) or 0) if def_prof else 0
        if post_dr > team_dr:
            pre_c, post_c = min(100, team_dr), min(100, post_dr)
            tags.append(
                f"DR {pre_c}% ({post_c}% post-SA)" if pre_c > 0 else f"DR up to {post_c}% post-SA"
            )
        elif team_dr > 0:
            tc, mc = min(100, team_dr), min(100, max_dr)
            tags.append(f"DR {tc}-{mc}%" if mc > tc else f"DR {tc}%")
        elif max_dr > 0:
            tags.append(f"DR up to {min(100, max_dr)}%")
        elif getattr(card, "has_damage_reduction", False):
            tags.append("DR")
        if getattr(card, "has_stacking_def", False):
            tags.append("Stack")
        if getattr(card, "has_dodge", False):
            tags.append("Dodge")
        if getattr(card, "has_orb_changing", False):
            tags.append("Orbs")
        if getattr(card, "has_support", False):
            tags.append("Support")
        return " · ".join(list(dict.fromkeys(tags))[:3]) if tags else "Attacker"

    # 1. STAGE
    if stage_obj is not None:
        max_sa = max(
            (
                int(getattr(p, "peak_sa_damage", 0) or getattr(p, "estimated_sa_damage", 0) or 0)
                for p in phases
            ),
            default=0,
        )
        ev_name = getattr(stage_obj, "event_name", "Event")
        st_name = getattr(stage_obj, "stage_name", "Stage")
        st_id = getattr(stage_obj, "stage_id", "")
        c.print(
            f"\n[bold]{ev_name} — {st_name}[/bold] "
            f"[dim]({st_id} · {len(phases)} Phases · Worst SA {_fmt_m(max_sa)})[/dim]"
        )
        if getattr(rec, "mission_summary", None):
            c.print(f"[green]Mission:[/green] {rec.mission_summary}")
        if phases:
            c.print("\n[bold cyan]STAGE[/bold cyan]")
            t_stage = Table(box=box.SIMPLE, expand=False, padding=(0, 1), header_style="bold dim")
            t_stage.add_column("Phase", style="bold cyan", no_wrap=True)
            t_stage.add_column("Boss", no_wrap=False)
            t_stage.add_column("HP", justify="right", style="green", no_wrap=True)
            t_stage.add_column("ATK / SA", justify="right", style="yellow", no_wrap=True)
            t_stage.add_column("Act", justify="right", no_wrap=True)
            t_stage.add_column("Gimmicks", no_wrap=False)
            for p in phases:
                p_idx = getattr(p, "phase_index", 1)
                bosses = getattr(p, "bosses", None) or []
                b_name = (
                    getattr(bosses[0], "name", f"Phase {p_idx}") if bosses else f"Phase {p_idx}"
                )
                hp_val = getattr(p, "hp", 0) or (getattr(bosses[0], "hp", 0) if bosses else 0)
                hp_str = f"{hp_val / 1_000_000:.0f}M" if hp_val >= 1_000_000 else "-"
                atk_val = int(getattr(p, "atk", 0) or 0)
                sa_val = int(getattr(p, "estimated_sa_damage", 0) or 0)
                peak_sa_val = int(getattr(p, "peak_sa_damage", 0) or 0)
                sa_display = (
                    f"{_fmt_m(sa_val)}→{_fmt_m(peak_sa_val)}"
                    if peak_sa_val > sa_val > 0
                    else _fmt_m(peak_sa_val or sa_val)
                )
                act_val = getattr(p, "actions_per_turn", 0) or "-"
                gims: list[str] = []
                if getattr(p, "sa_guaranteed_slot0", False):
                    gims.append("[bold red]Slot 0 SA[/bold red]")
                if getattr(p, "locks_slots", False):
                    gims.append("[bold red]Locks Slot[/bold red]")
                if getattr(p, "cancels_dodge", False):
                    gims.append("[bold yellow]Cancels Dodge[/bold yellow]")
                if getattr(p, "has_aoe", False):
                    gims.append("[bold red]AoE[/bold red]")
                if getattr(p, "sa_seals", False):
                    gims.append("[yellow]Seals SA[/yellow]")
                dmg_neg = int(getattr(p, "damage_negation_threshold", 0) or 0)
                if dmg_neg >= 1_000_000:
                    gims.append(f"[yellow]Null <{dmg_neg // 1_000_000}M[/yellow]")
                fixed_dmg = int(getattr(p, "fixed_turn_damage", 0) or 0)
                if fixed_dmg > 0:
                    gims.append(f"[dim]{fixed_dmg // 1000}k/t[/dim]")
                boss_dr = int(getattr(p, "damage_reduction_pct", 0) or 0)
                if boss_dr > 0:
                    gims.append(f"[dim]DR {boss_dr}%[/dim]")
                if getattr(p, "immune_stun", False) and getattr(p, "immune_seal", False):
                    gims.append("[dim]Immune All[/dim]")
                t_stage.add_row(
                    f"F{p_idx}",
                    b_name,
                    hp_str,
                    f"{atk_val // 1000}k / {sa_display}",
                    str(act_val),
                    ", ".join(gims) if gims else "-",
                )
            c.print(t_stage)

    # 2. TEAM & ROTATIONS
    c.print("\n[bold cyan]TEAM & ROTATIONS[/bold cyan]")
    t_team = Table(box=box.SIMPLE, expand=False, padding=(0, 1), header_style="bold dim")
    t_team.add_column("Slot", no_wrap=True)
    t_team.add_column("ID", style="dim cyan", no_wrap=True)
    t_team.add_column("Unit", min_width=34, no_wrap=False)
    t_team.add_column("Type", no_wrap=True)
    t_team.add_column("Lead", justify="right", no_wrap=True)
    t_team.add_column("Score", justify="right", no_wrap=True)
    t_team.add_column("Worst SA", justify="right", no_wrap=True)
    t_team.add_column("S1", justify="center", no_wrap=True)
    t_team.add_column("Kit", no_wrap=False)

    def _add_unit_row(
        slot_label: str, card: Any, is_s1_slot: bool = False, is_friend_slot: bool = False
    ) -> None:
        if card is None:
            return
        try:
            s1_ok = is_slot1_viable(card, boss_stage=stage_obj, team=roster_7)
        except AttributeError:
            s1_ok = False
        slot_txt = f"[yellow]{slot_label} ![/yellow]" if (is_s1_slot and not s1_ok) else slot_label
        lead_str = "-"
        eff_friend = friend if friend is not None else leader
        if leader is not None:
            from dokkan_eza_link_farmer.ai.solver_scoring import compute_combined_lead_boost

            boost_l, boost_f, _ = compute_combined_lead_boost(card, leader, eff_friend)
            if boost_l > 0 or boost_f > 0:
                lead_str = (
                    f"{int(boost_l)}%"
                    if int(boost_l) == int(boost_f)
                    else f"{int(boost_l)}+{int(boost_f)}%"
                )
            elif card is leader or getattr(card, "id", None) == getattr(leader, "id", None):
                ls = getattr(leader, "leader_spec", None)
                lead_str = f"{int(ls.base_boost_pct + ls.extra_boost_pct)}%" if ls else "Lead"
        ev = (
            evaluate_card(card, leader, stage_obj, selected_team=roster_7, friend_leader=eff_friend)
            if (leader is not None and stage_obj is not None)
            else None
        )
        sc_str = f"{ev.score:.1f}" if ev is not None else "-"
        if ev is not None and ev.estimated_damage_taken is not None and ev.worst_phase_index:
            pre_s = _fmt_m(ev.estimated_damage_taken)
            post_dmg = getattr(ev, "estimated_post_sa_damage", None)
            if (
                post_dmg is not None
                and ev.estimated_damage_taken > 0
                and post_dmg < int(ev.estimated_damage_taken * 0.85)
            ):
                sa_str = f"{pre_s}→{_fmt_m(post_dmg)} (F{ev.worst_phase_index})"
            else:
                sa_str = f"{pre_s} (F{ev.worst_phase_index})"
        else:
            sa_str = "-"
        s1_str = "[green]✓[/green]" if s1_ok else "[red]✗[/red]"
        t_team.add_row(
            slot_txt,
            _clickable_id(card),
            _unit_cell(card, is_friend_slot=is_friend_slot),
            _short_type(card),
            lead_str,
            sc_str,
            sa_str,
            s1_str,
            _kit_badges(card),
        )

    rot_a = getattr(rec, "rotation_a", None)
    rot_b = getattr(rec, "rotation_b", None)
    floaters = list(getattr(rec, "floaters", None) or [])
    if rot_a is not None:
        s1_a = getattr(rot_a, "slot1", None)
        s2_a = getattr(rot_a, "slot2", None)
        _add_unit_row(
            "A · 1", s1_a, is_s1_slot=True, is_friend_slot=(friend is not None and s1_a is friend)
        )
        _add_unit_row("A · 2", s2_a, is_friend_slot=(friend is not None and s2_a is friend))
    if rot_b is not None:
        t_team.add_section()
        s1_b = getattr(rot_b, "slot1", None)
        s2_b = getattr(rot_b, "slot2", None)
        _add_unit_row(
            "B · 1", s1_b, is_s1_slot=True, is_friend_slot=(friend is not None and s1_b is friend)
        )
        _add_unit_row("B · 2", s2_b, is_friend_slot=(friend is not None and s2_b is friend))
    if floaters:
        t_team.add_section()
        for idx, fl in enumerate(floaters, 1):
            _add_unit_row(f"F · {idx}", fl, is_friend_slot=(friend is not None and fl is friend))
    c.print(t_team)

    if rot_a is not None:
        la = list(getattr(rot_a, "shared_links", None) or [])
        ka = list(getattr(rot_a, "shared_ki_links", None) or [])
        c.print(f"[dim]Links A[/dim]  {len(la)} links ({len(ka)} Ki) · {', '.join(la[:6])}")
    if rot_b is not None:
        lb = list(getattr(rot_b, "shared_links", None) or [])
        kb = list(getattr(rot_b, "shared_ki_links", None) or [])
        c.print(f"[dim]Links B[/dim]  {len(lb)} links ({len(kb)} Ki) · {', '.join(lb[:6])}")

    # 3. TACTICAL NOTES
    notes: list[tuple[str, str]] = []
    lead_pct = float(getattr(rec, "leader_skill_coverage_pct", 220.0) or 220.0)
    seen_ex: set[int] = set()
    for card_item in all_team:
        cid = int(getattr(card_item, "id", 0) or 0)
        if cid in seen_ex:
            continue
        cname = str(getattr(card_item, "name", "") or "").replace("\n", " ")
        if " + " not in cname:
            continue
        seen_ex.add(cid)
        side_a, side_b = [pt.strip() for pt in cname.split(" + ", 1)]
        from dokkan_eza_link_farmer.ai.defense_profile import resolve_exchange_unlock_turn

        prof_rev = get_defense_profile(card_item)
        unlock_turn = resolve_exchange_unlock_turn(card_item, prof_rev, roster_7)
        unlock_tag = (
            f"T{unlock_turn}+ · Team"
            if unlock_turn == 1 and prof_rev.exchange_unlock_categories
            else f"T{unlock_turn}+"
        )
        transforms = list(getattr(card_item, "transformations", None) or [])
        if transforms and phases:
            target_phase = phases[-1] if len(phases) > 1 else phases[0]
            p_sa = int(getattr(target_phase, "estimated_sa_damage", 0) or 2_500_000)
            prof_a = get_defense_profile(card_item)
            sa_guard = bool(prof_a.pre_hit_guard or prof_a.is_guard_unconditional)
            sa_dr = int(prof_a.pre_hit_dr or 0)
            sa_def = estimate_sot_defense(card_item, lead_pct=lead_pct, prof=prof_a)
            side_a_sa = calculate_damage_taken(p_sa, 0, sa_guard, sa_dr, sa_def)
            form_b = transforms[0]
            pt_b = getattr(form_b, "passive_tags", None)
            pb_text = str(getattr(form_b, "passive_skill_text", "") or "")
            fb_id = int(getattr(form_b, "form_id", 0) or 0)
            if not pb_text.strip() and fb_id > 0 and callable(card_lookup):
                try:
                    raw_b = card_lookup(fb_id)
                    if isinstance(raw_b, dict):
                        pb_text = str(
                            raw_b.get("eza_passive_skill_description")
                            or raw_b.get("passive_skill_description")
                            or ""
                        )
                except Exception:
                    pb_text = ""
            if pb_text.strip():
                cb = DokkanCard(
                    id=fb_id,
                    name=str(getattr(form_b, "form_name", "") or side_b),
                    rarity=int(getattr(card_item, "rarity", 5) or 5),
                    element=int(getattr(form_b, "element", 0) or 0),
                    is_rainbow=bool(getattr(card_item, "is_rainbow", False)),
                    potential_percent=int(getattr(card_item, "potential_percent", 0) or 0),
                    passive_skill=pb_text,
                )
                mb = parse_defense_mechanics(cb)
                sb_guard = bool(
                    mb.get("pre_hit_guard")
                    or mb.get("is_guard_unconditional")
                    or mb.get("has_guard")
                )
                sb_dr = int(mb.get("pre_hit_dr", 0) or 0)
                sb_def = estimate_sot_defense(cb, lead_pct=lead_pct)
            else:
                sb_guard = bool(
                    pt_b
                    and (
                        getattr(pt_b, "pre_hit_guard", False)
                        or getattr(pt_b, "is_guard_unconditional", False)
                        or getattr(pt_b, "has_guard", False)
                    )
                )
                sb_dr = int(getattr(pt_b, "pre_hit_dr_percent", 0) or 0) if pt_b else 0
                sb_def = int(
                    150_000
                    * (1.0 + (int(getattr(pt_b, "sot_def_pct", 0) or 200) if pt_b else 200) / 100.0)
                )
            num_p = len(phases)
            eligible_phases = [
                (p_idx, p)
                for p_idx, p in enumerate(phases)
                if ((p_idx + 1) * 2 if num_p >= 3 else p_idx * 2 + 1) >= unlock_turn
            ]
            switch_phase = eligible_phases[0][1] if eligible_phases else phases[-1]
            switch_pi = getattr(switch_phase, "phase_index", num_p)
            p_sa = int(getattr(switch_phase, "estimated_sa_damage", 0) or 0)
            side_a_sa = calculate_damage_taken(p_sa, 0, sa_guard, sa_dr, sa_def)
            side_b_sa = calculate_damage_taken(p_sa, 0, sb_guard, sb_dr, sb_def)
            if side_b_sa < side_a_sa or (sb_guard and not sa_guard):
                notes.append(
                    (
                        "Switch",
                        f"{side_a} + {side_b} ({unlock_tag}): Start {side_a} → Switch to {side_b} in F{switch_pi} [SA {_fmt_m(side_a_sa)} → {_fmt_m(side_b_sa)}]",
                    )
                )
            else:
                notes.append(
                    (
                        "Switch",
                        f"{side_a} + {side_b} ({unlock_tag}): Keep {side_a} [SA {_fmt_m(side_a_sa)} vs {_fmt_m(side_b_sa)} on {side_b}]",
                    )
                )
        elif any(bool(getattr(p, "cancels_dodge", False)) for p in phases[1:]) and getattr(
            card_item, "has_dodge", False
        ):
            num_p = len(phases)
            eligible_phases = [
                (p_idx, p)
                for p_idx, p in enumerate(phases)
                if ((p_idx + 1) * 2 if num_p >= 3 else p_idx * 2 + 1) >= unlock_turn
            ]
            switch_phase = eligible_phases[0][1] if eligible_phases else phases[-1]
            switch_pi = getattr(switch_phase, "phase_index", num_p)
            notes.append(
                (
                    "Switch",
                    f"{side_a} + {side_b} ({unlock_tag}): Switch to {side_b} in F{switch_pi} [Cancels Dodge]",
                )
            )
        else:
            notes.append(("Switch", f"{side_a} + {side_b} ({unlock_tag}): Keep {side_a}"))

    domain_units = [
        c_item
        for c_item in roster_7
        if (
            getattr(c_item, "passive_skill", None) is not None
            or getattr(c_item, "active_skill_effect", None) is not None
            or getattr(c_item, "defense_profile", None) is not None
        )
        and get_defense_profile(c_item).has_domain
    ]
    if len(domain_units) >= 2:
        notes.append(
            (
                "Domain",
                f"{len(domain_units)} Domain units on roster: an active Domain blocks the second unit's Domain/transformation for its duration",
            )
        )

    items = get_recommended_support_items(boss_stage=stage_obj)
    item_names = {str(it.get("name", "")) for it in items}
    if phases:
        g_parts: list[str] = []
        for p in phases:
            pi = getattr(p, "phase_index", 1)
            if getattr(p, "sa_guaranteed_slot0", False):
                g_parts.append(f"F{pi} Slot 0 SA (boss supers before Slot 1 attacks)")
            if getattr(p, "locks_slots", False):
                if "Ghost Usher" in item_names:
                    g_parts.append(f"F{pi} Locks Slot (keep Ghost Usher ready)")
                elif items:
                    g_parts.append(
                        f"F{pi} Locks Slot (use {items[0]['name']} if a fragile unit is locked in Slot 1)"
                    )
                else:
                    g_parts.append(
                        f"F{pi} Locks Slot (no items — keep defensive units on rotation)"
                    )
            if getattr(p, "cancels_dodge", False):
                g_parts.append(f"F{pi} Cancels Dodge (0% evasion)")
            if getattr(p, "has_aoe", False):
                g_parts.append(f"F{pi} AoE")
            if getattr(p, "sa_seals", False):
                g_parts.append(f"F{pi} SA Seals")
            dmg_neg = int(getattr(p, "damage_negation_threshold", 0) or 0)
            if dmg_neg >= 1_000_000:
                g_parts.append(f"F{pi} Nullifies DMG < {dmg_neg // 1_000_000}M")
        if g_parts:
            notes.append(("Gimmicks", " · ".join(g_parts)))

    if notes:
        c.print("\n[bold cyan]TACTICAL NOTES[/bold cyan]")
        for k, v in notes:
            c.print(f"[bold]{k:<9}[/bold] {v}")

    # 4. LOADOUT
    c.print("\n[bold cyan]LOADOUT[/bold cyan]")
    mem = get_recommended_support_memory(all_team, boss_stage=stage_obj)
    if mem:
        c.print(f"[bold]Memory   [/bold] {mem['name']} ({mem['duration']}) — {mem['effect']}")
    if items:
        item_str = " · ".join(f"{it['name']} ({it['effect']})" for it in items[:4])
        c.print(f"[bold]Items    [/bold] {item_str}")

    # 5. BENCH (TOP 5)
    if shortlist:
        c.print("\n[bold cyan]BENCH (TOP 5)[/bold cyan]")
        t_bench = Table(box=box.SIMPLE, expand=False, padding=(0, 1), header_style="bold dim")
        t_bench.add_column("#", style="dim", justify="right", no_wrap=True)
        t_bench.add_column("ID", style="dim cyan", no_wrap=True)
        t_bench.add_column("Unit", no_wrap=False)
        t_bench.add_column("Type", no_wrap=True)
        t_bench.add_column("Score", justify="right", no_wrap=True)
        t_bench.add_column("Highlights", style="dim", no_wrap=False)
        for idx, cand in enumerate(shortlist[:5], 1):
            cc = getattr(cand, "card", None)
            sc = getattr(cand, "score", 0.0)
            sc_s = f"{sc:.1f}" if isinstance(sc, (int, float)) else str(sc)
            hl = list(getattr(cand, "counter_points", None) or [])[:3]
            hl_s = " · ".join(str(x).split("(")[0].strip() for x in hl) if hl else "-"
            t_bench.add_row(
                str(idx),
                _clickable_id(cc),
                _unit_cell(cc),
                _short_type(cc),
                sc_s,
                hl_s,
            )
        c.print(t_bench)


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
