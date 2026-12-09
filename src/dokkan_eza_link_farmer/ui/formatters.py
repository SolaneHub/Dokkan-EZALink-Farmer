"""Terminal formatting and Rich rendering helpers for Dokkan cards and teams."""

from __future__ import annotations

import logging
from typing import Any

from rich.table import Table
from rich.text import Text

from dokkan_eza_link_farmer.core.i18n import get_language
from dokkan_eza_link_farmer.ui.report_formatters import (
    _resolve_category_name,
    build_rotation_role_map,
    format_stage_tactical_briefing,
    format_team_summary_table,
    generate_deterministic_tactical_guide,
)


def element_color(element: int, element_name: str = "") -> str:
    """Returns terminal Rich style color string for element and class."""
    elem_name = (element_name or "").upper()
    if "AGL" in elem_name:
        return "bold cyan"
    if "TEQ" in elem_name:
        return "bold green"
    if "INT" in elem_name:
        return "bold magenta"
    if "STR" in elem_name:
        return "bold red"
    if "PHY" in elem_name:
        return "bold yellow"

    type_colors = {
        0: "bold cyan",  # AGL
        1: "bold green",  # TEQ
        2: "bold magenta",  # INT
        3: "bold red",  # STR
        4: "bold yellow",  # PHY
    }
    return type_colors.get(element % 10, "bold white")


def _card_elem_info(card: Any) -> tuple[int, str]:
    raw_elem = getattr(card, "element", 0)
    elem = raw_elem if isinstance(raw_elem, int) and not isinstance(raw_elem, bool) else 0
    raw_ename = getattr(card, "element_name", "")
    elem_name = raw_ename if isinstance(raw_ename, str) else ""
    return elem, elem_name


def dokkan_colored_name(card: Any) -> str:
    """Returns BBCode/markup-styled colored name for terminal printing."""
    elem, elem_name = _card_elem_info(card)
    type_prefix = f"[{elem_name}] " if elem_name else ""
    raw_full = getattr(card, "full_name", None)
    full_name = raw_full if isinstance(raw_full, str) else str(getattr(card, "name", card))
    clean_name = full_name.replace("[", "(").replace("]", ")")
    color = element_color(elem, elem_name)
    return f"[{color}]{type_prefix}{clean_name}[/{color}]"


def rich_formatted_name(card: Any, include_type: bool = True) -> Text:
    """Returns a rich Text instance styled with the card element color."""
    elem, elem_name = _card_elem_info(card)
    raw_full = getattr(card, "full_name", None)
    full_name = raw_full if isinstance(raw_full, str) else str(getattr(card, "name", card))
    prefix = f"[{elem_name}] " if (include_type and elem_name) else ""
    color = element_color(elem, elem_name)
    return Text(f"{prefix}{full_name}", style=color)


def render_team_summary_table_rich(
    team_cards: list[Any],
    leader: Any | None = None,
    boss_stage: Any = None,
    language: str | None = None,
    friend_leader: Any | None = None,
    rotation_a: Any = None,
    rotation_b: Any = None,
    floaters: list[Any] | None = None,
) -> Table:
    """Renders a compact rich.table.Table for the 6 team cards (+ Friend Leader when provided).

    Columns: Ruolo | ID | Nome | Tipo | Lead% | Score | Worst SA (Fase) | S1
    """
    from dokkan_eza_link_farmer.ai.combat.card_heuristics import (
        is_covered_by_leader,
        is_slot1_viable,
    )
    from dokkan_eza_link_farmer.ai.combat.rotations import optimize_rotations_for_team
    from dokkan_eza_link_farmer.ai.solver.engine import DokkanConstraintSolver

    lang = language or get_language()
    lead = leader or (team_cards[0] if team_cards else None)
    t = Table(
        title="🛡️ Dokkan AI Optimal 6+1 Team Formation"
        if friend_leader is not None
        else "🛡️ Dokkan AI Optimal 6-Card Team Formation",
        border_style="green",
        padding=(0, 1),
        expand=True,
    )
    is_it = lang == "it"
    t.add_column(
        "Ruolo" if is_it else "Role", style="bold cyan", justify="left", ratio=2, min_width=11
    )
    t.add_column("ID", style="dim", justify="right", min_width=7, no_wrap=True)
    t.add_column("Nome" if is_it else "Name", ratio=4, min_width=18, no_wrap=False)
    t.add_column("Tipo" if is_it else "Type", justify="center", min_width=7, no_wrap=False)
    t.add_column("Lead%", justify="right", min_width=5, no_wrap=True)
    t.add_column("Score", justify="right", min_width=5, no_wrap=True)
    t.add_column(
        "Worst SA (Fase)" if is_it else "Worst SA (Phase)",
        justify="right",
        min_width=9,
        no_wrap=False,
    )
    t.add_column("S1", justify="center", min_width=5, no_wrap=True)

    if not team_cards and friend_leader is None:
        return t

    solver = DokkanConstraintSolver()

    def _slot_key(card: Any, is_fr_slot: bool = False) -> tuple[int, bool]:
        cid = int(getattr(card, "id", 0) or 0)
        is_fr = bool(is_fr_slot or getattr(card, "is_friend_leader", False))
        return (cid, is_fr)

    rot_role_by_key: dict[tuple[int, bool], str] = {}
    rot_role_by_obj: dict[int, str] = {}

    rot_a_obj, rot_b_obj, fl_list = rotation_a, rotation_b, floaters
    if (rot_a_obj is None or rot_b_obj is None or fl_list is None) and len(team_cards) == 6:
        try:
            combat_team = (
                [*team_cards, friend_leader] if friend_leader is not None else list(team_cards)
            )
            rot_a_obj, rot_b_obj, fl_list = optimize_rotations_for_team(
                combat_team, boss_stage=boss_stage
            )
        except (AttributeError, TypeError, ValueError, KeyError):
            rot_a_obj = rot_b_obj = fl_list = None

    if rot_a_obj is not None and rot_b_obj is not None and fl_list is not None:
        try:
            for rot_lbl, r_pair in (("Rot A", rot_a_obj), ("Rot B", rot_b_obj)):
                s1 = getattr(r_pair, "slot1", None)
                s2 = getattr(r_pair, "slot2", None)
                if s1 is not None and hasattr(s1, "id"):
                    s1_ok = solver.is_slot1_viable(s1, boss_stage=boss_stage)
                    lbl1 = f"{rot_lbl} S1" if s1_ok else f"{rot_lbl} S1 (!)"
                    rot_role_by_obj[id(s1)] = lbl1
                    rot_role_by_key[_slot_key(s1, bool(s1 is friend_leader))] = lbl1
                if s2 is not None and hasattr(s2, "id"):
                    lbl2 = f"{rot_lbl} S2"
                    rot_role_by_obj[id(s2)] = lbl2
                    rot_role_by_key[_slot_key(s2, bool(s2 is friend_leader))] = lbl2
            fl_seq: list[Any] = list(fl_list)
            for f_idx, fl in enumerate(fl_seq, start=1):
                if fl is not None and hasattr(fl, "id"):
                    lbl_f = f"Floater #{f_idx}"
                    rot_role_by_obj[id(fl)] = lbl_f
                    rot_role_by_key[_slot_key(fl, bool(fl is friend_leader))] = lbl_f
        except (AttributeError, TypeError, ValueError, KeyError) as exc:
            logging.getLogger(__name__).debug("Skipping rotation role mapping: %s", exc)

    slots_entries: list[tuple[Any, bool]] = [(c, False) for c in team_cards]
    if friend_leader is not None:
        slots_entries.append((friend_leader, True))

    has_phases = bool(boss_stage and getattr(boss_stage, "phases", None))

    for idx, (c, is_friend_slot) in enumerate(slots_entries, start=1):
        if c is None or not hasattr(c, "name"):
            continue
        cid_str = str(getattr(c, "id", "-"))
        elem, elem_name = _card_elem_info(c)
        raw_tag = getattr(c, "type_tag", "-")
        type_str = elem_name or (raw_tag if isinstance(raw_tag, str) else "-")
        color = element_color(elem, str(type_str))
        name_str = " ".join(str(c.name).split())

        can_check_cov = (
            lead is not None and hasattr(c, "category_ids") and hasattr(lead, "leader_skill")
        )
        if (idx == 1 or is_friend_slot) and can_check_cov and lead is not None:
            is_cov, boost_val, _ = is_covered_by_leader(c, lead)
            c_spec = getattr(c, "leader_spec", None)
            lead_spec = getattr(lead, "leader_spec", None)
            if not is_cov and c_spec is not None:
                boost_val = float(c_spec.base_boost_pct)
            elif not is_cov and lead_spec is not None:
                boost_val = float(lead_spec.base_boost_pct)
            boost_text = Text(
                f"{int(boost_val)}%" if boost_val > 0 else "Lead",
                style="bold green" if boost_val >= 200 else "bold cyan",
            )
        elif can_check_cov and lead is not None:
            is_cov, boost_val, _ = is_covered_by_leader(c, lead)
            if is_cov:
                boost_text = Text(
                    f"{int(boost_val)}%",
                    style="bold green" if boost_val >= 200 else "cyan",
                )
            else:
                boost_text = Text("0%", style="dim red")
        else:
            boost_text = Text("N/A", style="dim")

        base_role = rot_role_by_obj.get(id(c)) or rot_role_by_key.get(_slot_key(c, is_friend_slot))
        if not base_role:
            try:
                is_s1_tmp = solver.is_slot1_viable(c, boss_stage=boss_stage)
            except (AttributeError, TypeError, ValueError, KeyError):
                is_s1_tmp = False
            base_role = "Slot 1 Tank" if is_s1_tmp else f"Slot #{idx}"

        if idx == 1 and not is_friend_slot:
            role_label = f"{base_role} [Lead]"
        elif is_friend_slot:
            role_label = f"{base_role} [Friend]"
        else:
            role_label = base_role

        if "S1" in role_label or "Slot 1" in role_label:
            role_style = "bold cyan" if "(!)" not in role_label else "bold yellow"
        elif "S2" in role_label or "Slot 2" in role_label:
            role_style = "bold green"
        else:
            role_style = "yellow"
        role_text = Text(role_label, style=role_style)

        ev = None
        if can_check_cov and lead is not None:
            try:
                ev = solver.evaluate_card(c, lead, boss_stage=boss_stage, selected_team=team_cards)
            except (AttributeError, TypeError, ValueError, KeyError):
                ev = None
        try:
            s1_viable = solver.is_slot1_viable(c, boss_stage=boss_stage)
        except (AttributeError, TypeError, ValueError, KeyError):
            s1_viable = is_slot1_viable(c, boss_stage=boss_stage)

        if ev is not None:
            sc_style = "bold cyan" if ev.score >= 100 else ("green" if ev.score >= 60 else "yellow")
            score_text = Text(f"{ev.score:.1f}", style=sc_style)
        else:
            score_text = Text("-", style="dim")

        if has_phases and ev is not None and ev.estimated_damage_taken is not None:
            dmg_val = int(ev.estimated_damage_taken)
            wp_str = f"F{ev.worst_phase_index}" if ev.worst_phase_index else "-"
            if dmg_val <= 0:
                dmg_str = "0"
            elif dmg_val >= 1_000_000:
                dmg_str = f"{dmg_val / 1_000_000:.2f}M"
            elif dmg_val >= 1_000:
                dmg_str = f"{dmg_val // 1_000}k"
            else:
                dmg_str = str(dmg_val)
            sa_style = (
                "green" if dmg_val < 100_000 else ("yellow" if dmg_val < 450_000 else "bold red")
            )
            worst_sa_text = Text(f"{dmg_str} ({wp_str})", style=sa_style)
        else:
            worst_sa_text = Text("-", style="dim")

        s1_text = Text("True", style="bold green") if s1_viable else Text("False", style="dim red")

        t.add_row(
            role_text,
            cid_str,
            Text(name_str, style=color),
            Text(type_str, style=color),
            boost_text,
            score_text,
            worst_sa_text,
            s1_text,
        )

    return t


def format_damage_short(val: float | None) -> str:
    """Formats a damage or stat value concisely (~1.25M or ~450k)."""
    if not val or val <= 0:
        return "-"
    if val >= 1_000_000:
        return f"~{val / 1_000_000:.2f}M"
    return f"~{int(val) // 1000}k"


def format_short_type(card: Any) -> Text:
    """Formats card typing as compact styled Text (e.g. S.STR, E.AGL)."""
    ename = str(getattr(card, "element_name", "") or "")
    parts = ename.split()
    if len(parts) == 2:
        prefix = "S." if parts[0].lower() == "super" else "E."
        short = f"{prefix}{parts[1].upper()}"
    else:
        short = ename or "-"
    col = element_color(int(getattr(card, "element", 0) or 0))
    return Text(short, style=col)


def format_clickable_card_id(card: Any) -> str:
    """Formats a card ID as a Rich clickable dokkaninfo link."""
    cid = int(getattr(card, "id", 0) or 0)
    if cid <= 0:
        return "-"
    return f"[link=https://dokkaninfo.com/cards/{cid}]{cid}[/link]"


def format_card_meta_line(card: Any) -> str:
    """Formats rarity, cost, EZA/SEZA status, and subname into a metadata line."""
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


def format_unit_cell(
    card: Any,
    leader: Any | None = None,
    friend: Any | None = None,
    is_friend_slot: bool = False,
) -> Text:
    """Formats a card's name, Lead/Friend badge, and dim metadata line for Rich tables."""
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
    meta = format_card_meta_line(card)
    if meta:
        return Text.assemble(line1, "\n", Text(meta, style="dim"))
    return line1


def format_kit_badges(card: Any, all_team: list[Any]) -> str:
    """Formats up to 3 concise defensive/utility kit badges for a card."""
    from dokkan_eza_link_farmer.ai.solver.team_builder import TeamBuilder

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
            from dokkan_eza_link_farmer.ai.combat.stats_engine import compute_defense_profile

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
                f"DR {pre_c}% ({post_c}% post-SA)" if pre_c > 0 else f"DR up to {post_c}% post-SA"
            )
        elif pre_c > post_c:
            dr_tag = "1st-hit" if TeamBuilder.is_before_receiving_dr(card) else "pre-attack"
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

    team_def = TeamBuilder.get_team_conditional_defense(card, all_team) if all_team else {}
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


__all__ = [
    "_resolve_category_name",
    "build_rotation_role_map",
    "dokkan_colored_name",
    "element_color",
    "format_card_meta_line",
    "format_clickable_card_id",
    "format_damage_short",
    "format_kit_badges",
    "format_short_type",
    "format_stage_tactical_briefing",
    "format_team_summary_table",
    "format_unit_cell",
    "generate_deterministic_tactical_guide",
    "render_team_summary_table_rich",
    "rich_formatted_name",
]
