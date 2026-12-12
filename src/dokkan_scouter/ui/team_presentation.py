from __future__ import annotations

from typing import Any, cast

from rich import box
from rich.console import Console
from rich.table import Table
from rich.text import Text

from dokkan_scouter.ai.solver.scoring import (
    calculate_team_conditional_defense,
    get_defense_profile,
)
from dokkan_scouter.ui.formatters import (
    element_color,
)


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


def _unit_cell(card: Any, leader: Any, friend: Any, is_friend_slot: bool = False) -> Text:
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


def _kit_badges(card: Any, all_team: list[Any]) -> str:
    if card is None:
        return "-"
    tags: list[str] = []
    base_pt = (
        getattr(card.base_form, "passive_tags", None)
        if hasattr(card, "base_form") and card.base_form is not None
        else None
    )
    team_def = calculate_team_conditional_defense(card, all_team) if all_team else {}
    t_dr = int(team_def.get("dr", 0) or 0)
    t_post_dr = int(team_def.get("post_attack_dr", t_dr) or 0)
    t_guard = bool(team_def.get("guard", False))
    t_dodge = int(team_def.get("dodge", 0) or 0)

    def_prof = getattr(card, "defense_profile", None)
    has_team_gated_guard = bool(
        all_team
        and def_prof is not None
        and getattr(def_prof, "team_conditional_buffs", ())
        and not getattr(def_prof, "is_guard_unconditional", False)
        and not getattr(def_prof, "pre_hit_guard", False)
    )
    if getattr(card, "has_guard", False) and not (has_team_gated_guard and not t_guard):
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
            from dokkan_scouter.ai.combat.stats_engine import compute_defense_profile

            cand_prof = compute_defense_profile(cid, lead_pct=200.0, cache_only=True)
            if cand_prof.base_def_55 > 0:
                struct_prof = cand_prof
        except Exception:
            struct_prof = None

    if struct_prof is not None:
        pre_c = min(100, max(round(struct_prof.pre_hit_dr), t_dr))
        post_c = min(100, max(round(struct_prof.post_attack_dr), t_post_dr))
        if struct_prof.pre_hit_guard or t_guard:
            if "Guard (Cond.)" in tags:
                tags = ["Guard" if x == "Guard (Cond.)" else x for x in tags]
            else:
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
            p_low = (getattr(card, "passive_skill", "") or "").lower()
            dr_tag = (
                "1st-hit"
                if ("before receiving" in p_low or "before being hit" in p_low)
                else "pre-attack"
            )
            tags.append(
                f"DR {post_c}% ({pre_c}% {dr_tag})" if post_c > 0 else f"DR {pre_c}% {dr_tag}"
            )
        elif pre_c > 0:
            tags.append(f"DR {pre_c}%")
        if getattr(card, "has_stacking_def", False):
            tags.append("Stack")
        if struct_prof.dodge_chance > 0 or t_dodge > 0:
            tags.append("Dodge")
        if getattr(card, "has_orb_changing", False):
            tags.append("Orbs")
        if getattr(card, "has_support", False) or int(team_def.get("ally_support_pct", 0) or 0) > 0:
            tags.append("Support")
        return " · ".join(list(dict.fromkeys(tags))[:3]) if tags else "Attacker"

    base_dr = int(getattr(card, "damage_reduction_percent", 0) or 0)
    team_dr = int(team_def.get("dr", base_dr) or 0)
    team_post_dr = int(team_def.get("post_attack_dr", team_dr) or 0)
    max_dr = int(getattr(card, "max_damage_reduction_percent", 0) or 0)
    def_prof = getattr(card, "defense_profile", None)
    post_dr = max(
        int(getattr(def_prof, "post_attack_dr_percent", 0) or 0) if def_prof else 0,
        team_post_dr,
    )
    if post_dr > team_dr:
        pre_c, post_c = min(100, team_dr), min(100, post_dr)
        tags.append(
            f"DR {pre_c}% ({post_c}% post-SA)" if pre_c > 0 else f"DR up to {post_c}% post-SA"
        )
    elif team_dr > post_dr > 0:
        tags.append(f"DR {min(100, post_dr)}% ({min(100, team_dr)}% pre-attack)")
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


def _render_stage_section(console: Console, rec: Any, stage_obj: Any, phases: list[Any]) -> None:
    if stage_obj is None:
        return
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
    console.print(
        f"\n[bold]{ev_name} — {st_name}[/bold] "
        f"[dim]({st_id} · {len(phases)} Phases · Worst SA {_fmt_m(max_sa)})[/dim]"
    )
    if getattr(rec, "mission_summary", None):
        console.print(f"[green]Mission:[/green] {rec.mission_summary}")
    if not phases:
        return
    console.print("\n[bold cyan]STAGE[/bold cyan]")
    t_stage = Table(box=box.SIMPLE, expand=False, padding=(0, 1), header_style="bold dim")
    t_stage.add_column("Phase", style="bold cyan", no_wrap=True)
    t_stage.add_column("Boss", no_wrap=False)
    t_stage.add_column("HP", justify="right", style="green", no_wrap=True)
    t_stage.add_column("ATK / SA", justify="right", style="yellow", no_wrap=True)
    t_stage.add_column("Act", justify="right", no_wrap=True)
    t_stage.add_column("Gimmicks", no_wrap=False)
    for p in phases:
        p_idx = getattr(p, "phase_index", 1)
        bosses: list[Any] = getattr(p, "bosses", None) or []
        b_name = getattr(bosses[0], "name", f"Phase {p_idx}") if bosses else f"Phase {p_idx}"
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
    console.print(t_stage)


def _add_team_unit_row(
    table: Table,
    slot_label: str,
    card: Any,
    stage_obj: Any,
    leader: Any,
    friend: Any,
    eff_friend: Any,
    all_team: list[Any],
    roster_7: list[Any],
    *,
    is_s1_slot: bool = False,
    is_friend_slot: bool = False,
) -> None:
    if card is None:
        return
    from dokkan_scouter.ai.combat.card_heuristics import is_slot1_viable
    from dokkan_scouter.ai.solver.scoring import (
        compute_combined_lead_boost,
        evaluate_card,
    )

    try:
        s1_ok = is_slot1_viable(card, boss_stage=stage_obj, team=roster_7)
    except AttributeError:
        s1_ok = False
    slot_txt = f"[yellow]{slot_label} ![/yellow]" if (is_s1_slot and not s1_ok) else slot_label
    lead_str = "-"
    if leader is not None:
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
    table.add_row(
        slot_txt,
        _clickable_id(card),
        _unit_cell(card, leader, friend, is_friend_slot=is_friend_slot),
        _short_type(card),
        lead_str,
        sc_str,
        sa_str,
        s1_str,
        _kit_badges(card, all_team),
    )


def _render_team_rotations_section(
    console: Console,
    rec: Any,
    stage_obj: Any,
    leader: Any,
    friend: Any,
    eff_friend: Any,
    all_team: list[Any],
    roster_7: list[Any],
) -> None:
    console.print("\n[bold cyan]TEAM & ROTATIONS[/bold cyan]")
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

    rot_a = getattr(rec, "rotation_a", None)
    rot_b = getattr(rec, "rotation_b", None)
    floaters = list(getattr(rec, "floaters", None) or [])
    if rot_a is not None:
        s1_a = getattr(rot_a, "slot1", None)
        s2_a = getattr(rot_a, "slot2", None)
        _add_team_unit_row(
            t_team,
            "A · 1",
            s1_a,
            stage_obj,
            leader,
            friend,
            eff_friend,
            all_team,
            roster_7,
            is_s1_slot=True,
            is_friend_slot=(friend is not None and s1_a is friend),
        )
        _add_team_unit_row(
            t_team,
            "A · 2",
            s2_a,
            stage_obj,
            leader,
            friend,
            eff_friend,
            all_team,
            roster_7,
            is_friend_slot=(friend is not None and s2_a is friend),
        )
    if rot_b is not None:
        t_team.add_section()
        s1_b = getattr(rot_b, "slot1", None)
        s2_b = getattr(rot_b, "slot2", None)
        _add_team_unit_row(
            t_team,
            "B · 1",
            s1_b,
            stage_obj,
            leader,
            friend,
            eff_friend,
            all_team,
            roster_7,
            is_s1_slot=True,
            is_friend_slot=(friend is not None and s1_b is friend),
        )
        _add_team_unit_row(
            t_team,
            "B · 2",
            s2_b,
            stage_obj,
            leader,
            friend,
            eff_friend,
            all_team,
            roster_7,
            is_friend_slot=(friend is not None and s2_b is friend),
        )
    if floaters:
        t_team.add_section()
        for idx, fl in enumerate(floaters, 1):
            _add_team_unit_row(
                t_team,
                f"F · {idx}",
                fl,
                stage_obj,
                leader,
                friend,
                eff_friend,
                all_team,
                roster_7,
                is_friend_slot=(friend is not None and fl is friend),
            )
    console.print(t_team)

    if rot_a is not None:
        la = list(getattr(rot_a, "shared_links", None) or [])
        ka = list(getattr(rot_a, "shared_ki_links", None) or [])
        console.print(f"[dim]Links A[/dim]  {len(la)} links ({len(ka)} Ki) · {', '.join(la[:6])}")
    if rot_b is not None:
        lb = list(getattr(rot_b, "shared_links", None) or [])
        kb = list(getattr(rot_b, "shared_ki_links", None) or [])
        console.print(f"[dim]Links B[/dim]  {len(lb)} links ({len(kb)} Ki) · {', '.join(lb[:6])}")


def _build_exchange_switch_note(
    card_item: Any,
    phases: list[Any],
    roster_7: list[Any],
    lead_pct: float,
    card_lookup: Any | None,
) -> tuple[str, str]:
    from dokkan_scouter.ai.models.card_models import DokkanCard
    from dokkan_scouter.ai.models.defense_profile import resolve_exchange_unlock_turn
    from dokkan_scouter.ai.solver.scoring import (
        calculate_damage_taken,
        estimate_sot_defense,
    )

    cname = str(getattr(card_item, "name", "") or "").replace("\n", " ")
    side_a, side_b = [pt.strip() for pt in cname.split(" + ", 1)]
    prof_rev = get_defense_profile(card_item)
    unlock_turn = resolve_exchange_unlock_turn(card_item, prof_rev, roster_7)
    unlock_tag = (
        f"T{unlock_turn}+ · Team"
        if prof_rev.has_team_exchange_condition
        and unlock_turn < (prof_rev.exchange_unlock_turn or 99)
        else f"T{unlock_turn}+"
    )
    transforms = list(getattr(card_item, "transformations", None) or [])
    if transforms and phases:
        num_p = len(phases)
        eligible_phases = [
            (p_idx, p)
            for p_idx, p in enumerate(phases)
            if ((p_idx + 1) * 2 if num_p >= 3 else p_idx * 2 + 1) >= unlock_turn
        ]
        switch_p_idx, switch_phase = (
            eligible_phases[0] if eligible_phases else (num_p - 1, phases[-1])
        )
        switch_pi = getattr(switch_phase, "phase_index", num_p)
        switch_turn_est = (switch_p_idx + 1) * 2 if num_p >= 3 else switch_p_idx * 2 + 1
        p_sa = int(getattr(switch_phase, "estimated_sa_damage", 0) or 0)
        p_cancels_dodge = bool(getattr(switch_phase, "cancels_dodge", False))

        prof_a = get_defense_profile(card_item)
        tdef_a = calculate_team_conditional_defense(card_item, roster_7) if roster_7 else {}
        sa_guard = bool(
            prof_a.pre_hit_guard or prof_a.is_guard_unconditional or tdef_a.get("guard", False)
        )
        if (
            prof_a.guard_turns_limit
            and num_p >= 3
            and switch_turn_est > prof_a.guard_turns_limit
            and not prof_a.is_guard_permanent
        ):
            sa_guard = False
        sa_dr = max(int(prof_a.pre_hit_dr or 0), int(tdef_a.get("dr", 0) or 0))
        from dokkan_scouter.ai.solver.gimmicks import apply_team_def_multiplier

        sa_def = apply_team_def_multiplier(
            estimate_sot_defense(card_item, lead_pct=lead_pct, prof=prof_a), prof_a, tdef_a
        )

        form_b = transforms[0]
        pt_b = getattr(form_b, "passive_tags", None)
        pb_text = str(getattr(form_b, "passive_skill_text", "") or "")
        sb_text = str(getattr(form_b, "super_attack_text", "") or "")
        fb_id = int(getattr(form_b, "form_id", 0) or 0)
        if not pb_text.strip() and fb_id > 0 and callable(card_lookup):
            try:
                raw_b = card_lookup(fb_id)
                if isinstance(raw_b, dict):
                    raw_b_dict = cast("dict[str, Any]", raw_b)
                    pb_text = str(
                        raw_b_dict.get("eza_passive_skill_description")
                        or raw_b_dict.get("passive_skill_description")
                        or ""
                    )
                    raw_s_list: Any = raw_b_dict.get("special_descriptions") or []
                    if isinstance(raw_s_list, list):
                        s_list = cast("list[Any]", raw_s_list)
                        sb_text = " | ".join(str(x) for x in s_list if x)
            except (OSError, ValueError, TypeError, KeyError, AttributeError):
                pb_text = ""
        sb_dodge = 0
        if pb_text.strip():
            cb = DokkanCard(
                id=fb_id,
                name=str(getattr(form_b, "form_name", "") or side_b),
                rarity=int(getattr(card_item, "rarity", 5) or 5),
                element=int(getattr(form_b, "element", 0) or 0),
                categories=list(getattr(card_item, "categories", None) or []),
                is_rainbow=bool(getattr(card_item, "is_rainbow", False)),
                potential_percent=int(getattr(card_item, "potential_percent", 0) or 0),
                passive_skill=pb_text,
                super_attack=sb_text,
            )
            prof_b = get_defense_profile(cb)
            tdef_b = calculate_team_conditional_defense(cb, roster_7) if roster_7 else {}
            sb_guard = bool(
                prof_b.pre_hit_guard
                or prof_b.is_guard_unconditional
                or (
                    prof_b.has_guard
                    and not prof_b.has_orb_conditional_defense
                    and not prof_b.team_conditional_buffs
                    and not prof_b.has_domain_only_guard
                )
                or tdef_b.get("guard", False)
            )
            sb_dr = max(int(prof_b.pre_hit_dr or 0), int(tdef_b.get("dr", 0) or 0))
            sb_def = apply_team_def_multiplier(
                estimate_sot_defense(cb, lead_pct=lead_pct, prof=prof_b), prof_b, tdef_b
            )
            if prof_b.raises_def_on_sa or prof_b.has_stacking_def:
                sb_def = int(sb_def * 1.5)
            sb_dodge = max(int(prof_b.dodge_chance_percent or 0), int(tdef_b.get("dodge", 0) or 0))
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
            sb_dodge = int(getattr(pt_b, "dodge_chance_percent", 0) or 0) if pt_b else 0
        side_a_sa = calculate_damage_taken(p_sa, 0, sa_guard, sa_dr, sa_def)
        side_b_sa = calculate_damage_taken(p_sa, 0, sb_guard, sb_dr, sb_def)
        eff_b_sa = (
            int(side_b_sa * (1.0 - min(0.85, sb_dodge / 100.0)))
            if (sb_dodge >= 50 and not p_cancels_dodge)
            else side_b_sa
        )
        if eff_b_sa < side_a_sa or (sb_guard and not sa_guard):
            return (
                "Switch",
                f"{side_a} + {side_b} ({unlock_tag}): Start {side_a} → Switch to {side_b} in F{switch_pi} [SA {_fmt_m(side_a_sa)} → {_fmt_m(side_b_sa)}]",
            )
        return (
            "Switch",
            f"{side_a} + {side_b} ({unlock_tag}): Keep {side_a} [SA {_fmt_m(side_a_sa)} vs {_fmt_m(side_b_sa)} on {side_b}]",
        )
    if any(bool(getattr(p, "cancels_dodge", False)) for p in phases[1:]) and getattr(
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
        return (
            "Switch",
            f"{side_a} + {side_b} ({unlock_tag}): Switch to {side_b} in F{switch_pi} [Cancels Dodge]",
        )
    return ("Switch", f"{side_a} + {side_b} ({unlock_tag}): Keep {side_a}")


def _render_tactical_notes_and_loadout(
    console: Console,
    rec: Any,
    stage_obj: Any,
    phases: list[Any],
    all_team: list[Any],
    roster_7: list[Any],
    card_lookup: Any | None,
) -> None:
    from dokkan_scouter.ai.catalogs.support_catalog import (
        get_recommended_support_items,
        get_recommended_support_memory,
    )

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
        notes.append(
            _build_exchange_switch_note(card_item, phases, roster_7, lead_pct, card_lookup)
        )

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

    from dokkan_scouter.ai.solver.scoring import evaluate_card

    items = get_recommended_support_items(boss_stage=stage_obj)
    item_names = {str(it.get("name", "")) for it in items}
    leader = getattr(rec, "leader", None)
    friend = getattr(rec, "friend_leader", None)
    eff_friend = friend if friend is not None else leader
    s1_units = [
        getattr(rot, "slot1", None)
        for rot in (getattr(rec, "rotation_a", None), getattr(rec, "rotation_b", None))
        if rot is not None
    ]
    lethal_s1_msgs: list[str] = []
    seen_s1_warn: set[int] = set()
    for s1_u in s1_units:
        if s1_u is None or leader is None or stage_obj is None:
            continue
        uid = int(getattr(s1_u, "id", 0) or 0)
        if uid in seen_s1_warn:
            continue
        seen_s1_warn.add(uid)
        ev_u = evaluate_card(
            s1_u, leader, stage_obj, selected_team=roster_7, friend_leader=eff_friend
        )
        dmg_u = int(getattr(ev_u, "estimated_damage_taken", 0) or 0)
        if dmg_u >= 750_000:
            uname = str(getattr(s1_u, "name", "Slot 1") or "Slot 1").replace("\n", " ").strip()
            lethal_s1_msgs.append(f"{uname} ({_fmt_m(dmg_u)})")
    if lethal_s1_msgs:
        item_hint = (
            "use Whis / Icarus / Ghost Usher on Turn 1"
            if item_names
            else "no items allowed — rely on Dodge / Active / Revive"
        )
        notes.append(
            (
                "Warning",
                f"Slot 1 cannot tank peak SA itemless ({', '.join(lethal_s1_msgs)}): {item_hint}",
            )
        )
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
        console.print("\n[bold cyan]TACTICAL NOTES[/bold cyan]")
        for k, v in notes:
            console.print(f"[bold]{k:<9}[/bold] {v}")

    console.print("\n[bold cyan]LOADOUT[/bold cyan]")
    mem = get_recommended_support_memory(all_team, boss_stage=stage_obj)
    if mem:
        console.print(f"[bold]Memory   [/bold] {mem['name']} ({mem['duration']}) — {mem['effect']}")
    elif stage_obj is not None and getattr(stage_obj, "allow_support_memory", True) is False:
        console.print("[bold]Memory   [/bold] [dim]Disabled (Support Memory not allowed)[/dim]")
    if items:
        item_str = " · ".join(f"{it['name']} ({it['effect']})" for it in items[:4])
        console.print(f"[bold]Items    [/bold] {item_str}")
    elif stage_obj is not None and getattr(stage_obj, "max_item_slots", None) == 0:
        console.print("[bold]Items    [/bold] [dim]Disabled (No-Item stage)[/dim]")


def _render_shortlist_section(
    console: Console,
    shortlist: list[Any],
    leader: Any,
    friend: Any,
) -> None:
    if not shortlist:
        return
    console.print("\n[bold cyan]BENCH (TOP 5)[/bold cyan]")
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
            _unit_cell(cc, leader, friend),
            _short_type(cc),
            sc_s,
            hl_s,
        )
    console.print(t_bench)


def render_team_presentation(
    rec: Any,
    console: Console | None = None,
    title: str = "",
    shortlist: list[Any] | None = None,
    card_lookup: Any | None = None,
) -> None:
    """Displays minimal, clean 5-section CLI team presentation."""
    _ = title
    c = console or Console()

    stage_obj = getattr(rec, "boss_stage", None)
    phases = list(getattr(stage_obj, "phases", None) or []) if stage_obj else []
    all_team = list(getattr(rec, "all_cards", None) or [])
    leader = getattr(rec, "leader", None)
    friend = getattr(rec, "friend_leader", None)
    eff_friend = friend if friend is not None else leader
    roster_7 = [*all_team, eff_friend] if eff_friend is not None else all_team

    _render_stage_section(c, rec, stage_obj, phases)
    _render_team_rotations_section(
        c, rec, stage_obj, leader, friend, eff_friend, all_team, roster_7
    )
    _render_tactical_notes_and_loadout(c, rec, stage_obj, phases, all_team, roster_7, card_lookup)
    if shortlist:
        _render_shortlist_section(c, shortlist, leader, friend)
