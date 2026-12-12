"""Pure text and Markdown report formatting utilities for teams, rotations, and stage intelligence."""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING, Any

from dokkan_scouter.ai.combat.card_heuristics import is_slot1_viable
from dokkan_scouter.ai.combat.damage_engine import check_type_matchup
from dokkan_scouter.ai.combat.leader_coverage import is_covered_by_leader
from dokkan_scouter.ai.combat.rotations import optimize_rotations_for_team
from dokkan_scouter.ai.solver.team_builder import TeamBuilder
from dokkan_scouter.core.catalogs.category_catalog import resolve_category_name

if TYPE_CHECKING:
    from dokkan_scouter.ai.models.card_models import DokkanCard

logger = logging.getLogger(__name__)


def _resolve_category_name(cid: int, card: DokkanCard, leader: DokkanCard) -> str:
    """Maps a category ID to a human-readable name via the shared category catalog."""
    return resolve_category_name(cid, card, leader)


def _fmt_stat_m(val: int, fallback: str = "N/A") -> str:
    return f"{val / 1_000_000:.0f}M" if val >= 1_000_000 else (f"{val:,}" if val else fallback)


def _fmt_stat_k(val: int, fallback: str = "N/A") -> str:
    return f"{val / 1_000:.0f}k" if val >= 1_000 else (str(val) if val else fallback)


def _fmt_sa_m(val: int, fallback: str = "N/A") -> str:
    if val >= 1_000_000:
        return f"~{val / 1_000_000:.1f}M"
    return f"~{val:,}" if val else fallback


def _has_stacking_def(c: DokkanCard) -> bool:
    return bool(
        c.has_stacking_def
        or (c.base_form and c.base_form.sa_tags and c.base_form.sa_tags.stacks_def)
    )


def build_rotation_role_map(
    team_cards: list[DokkanCard],
    boss_stage: Any,
    lang: str,
) -> dict[int, str]:
    """Maps card IDs to human-readable rotation roles for a 6-card team."""
    _ = lang
    role_map: dict[int, str] = {}
    if len(team_cards) != 6:
        return role_map
    try:
        rot_a, rot_b, floaters = optimize_rotations_for_team(team_cards, boss_stage=boss_stage)

        def _s2(c: DokkanCard, rot: str) -> str:
            if getattr(c, "is_slot_1_or_3_only", False):
                return f"Slot 2 Suboptimal ({rot})"
            stacks, on_hit = _has_stacking_def(c), getattr(c, "has_on_hit_defense", False)
            if stacks and on_hit:
                return f"Slot 2 Stacker / On-Hit Tank ({rot})"
            if on_hit:
                return f"Slot 2 On-Hit Partner ({rot})"
            return f"Slot 2 Stacker ({rot})" if stacks else f"Slot 2 DPS ({rot})"

        for rot_name, rot in (("Rot A", rot_a), ("Rot B", rot_b)):
            viable = is_slot1_viable(rot.slot1, boss_stage=boss_stage)
            if viable:
                spec = getattr(rot.slot1, "is_slot_1_or_3_only", False) or getattr(
                    rot.slot1, "has_slot_1_buff", False
                )
                role_map[rot.slot1.id] = (
                    f"Slot 1 {'Specialist / ' if spec else ''}Tank ({rot_name})"
                )
            else:
                role_map[rot.slot1.id] = f"Slot 1 (Vulnerable) ({rot_name})"
            role_map[rot.slot2.id] = _s2(rot.slot2, rot_name)

        for fl in floaters:
            has_sup = fl.has_support or bool(
                fl.base_form and fl.base_form.passive_tags and fl.base_form.passive_tags.has_support
            )
            if has_sup:
                role_map[fl.id] = "Floater (Support)"
            elif _has_stacking_def(fl):
                role_map[fl.id] = "Floater (Stacker)"
            elif getattr(fl, "has_slot_3_buff", False) or getattr(fl, "is_slot_1_or_3_only", False):
                role_map[fl.id] = "Floater Specialist (Slot 3)"
            else:
                role_map[fl.id] = "Floater (Slot 3)"
    except (AttributeError, TypeError, ValueError) as exc:
        logger.debug("Role map computation failed: %s", exc)
    return role_map


def _shared_categories_str(c: DokkanCard, lead: DokkanCard, is_leader: bool) -> str:
    spec = lead.leader_spec
    if spec and (spec.main_category_ids or spec.extra_category_ids):
        if is_leader:
            m_names = [_resolve_category_name(cid, lead, lead) for cid in spec.main_category_ids]
            e_names = [_resolve_category_name(cid, lead, lead) for cid in spec.extra_category_ids]
            m_str = f"Main: [{', '.join(m_names)}]" if m_names else "Main: Nessuna"
            e_str = f"Extra: [{', '.join(e_names)}]" if e_names else "Extra: Nessuna"
            return f"{m_str} | {e_str}"
        m_set, e_set = set(spec.main_category_ids), set(spec.extra_category_ids)
        sh_m = [_resolve_category_name(cid, c, lead) for cid in c.category_ids if cid in m_set]
        sh_e = [_resolve_category_name(cid, c, lead) for cid in c.category_ids if cid in e_set]
        if not sh_m:
            return "Main: Nessuna | Extra: Nessuna"
        e_str = f"Extra: [{', '.join(sh_e)}]" if sh_e else "Extra: Nessuna"
        return f"Main: [{', '.join(sh_m)}] | {e_str}"
    if is_leader:
        return ", ".join(lead.categories[:2]) if lead.categories else "None"
    shared = [cat for cat in c.categories if cat in lead.categories]
    return ", ".join(shared) if shared else "None"


def _defense_tags_str(c: DokkanCard, team_cards: list[DokkanCard], boss_stage: Any) -> str:
    has_guard = c.has_guard or bool(
        c.base_form and c.base_form.passive_tags and c.base_form.passive_tags.has_guard
    )
    g_lim = getattr(c, "guard_turns_limit", None)
    if getattr(c, "is_guard_permanent", False) and getattr(c, "is_guard_unconditional", False):
        guard_lbl = "Guard (Perm)"
    elif getattr(c, "is_guard_permanent", False):
        guard_lbl = "Guard (Cond)"
    elif g_lim:
        guard_lbl = f"Guard ({g_lim}T)"
    else:
        guard_lbl = "Guard" if has_guard else "No Guard"

    team_def = TeamBuilder.get_team_conditional_defense(c, team_cards)
    pt = c.base_form.passive_tags if (c.base_form and c.base_form.passive_tags) else None
    base_dr = max(c.damage_reduction_percent, pt.dr_base_percent if pt else 0)
    dr_pct = max(base_dr, team_def.get("dr", base_dr))
    max_dr = getattr(c, "max_damage_reduction_percent", 0)
    if pt and pt.team_conditional_buffs:
        max_dr = max(
            max_dr,
            pt.dr_base_percent
            + sum(b.dr_percent for b in pt.team_conditional_buffs if b.dr_percent),
        )

    dr_lim = getattr(c, "dr_turns_limit", None)
    if dr_pct > 0:
        if max_dr > dr_pct:
            dr_lbl = f"DR {dr_pct}%~{max_dr}%"
        elif getattr(c, "has_on_hit_dr", False):
            dr_lbl = f"DR {dr_pct}% (On-Hit)"
        elif getattr(c, "is_once_only_dr", False):
            dr_lbl = f"DR {dr_pct}% (1-Hit)"
        elif getattr(c, "has_pre_attack_only_dr", False) and not getattr(
            c, "is_dr_permanent", False
        ):
            ki_req = getattr(c, "pre_attack_dr_ki_req", None)
            dr_lbl = f"DR {dr_pct}% (Pre-Atk{f' {ki_req}+ Ki' if ki_req else ''})"
        elif getattr(c, "permanent_damage_reduction_percent", 0) == dr_pct and getattr(
            c, "is_dr_permanent", False
        ):
            dr_lbl = f"DR {dr_pct}% (Perm)"
        elif dr_lim:
            dr_lbl = f"DR {dr_pct}% ({dr_lim}T)"
        else:
            dr_lbl = f"DR {dr_pct}%"
    else:
        dr_lbl = f"DR fino a {max_dr}%" if max_dr > 0 else "DR 0%"

    dodge_pct, d_lim = c.dodge_chance_percent, getattr(c, "dodge_turns_limit", None)
    cancels_dodge = bool(
        boss_stage
        and any(getattr(p, "cancels_dodge", False) for p in getattr(boss_stage, "phases", []))
    )
    if dodge_pct <= 0:
        dodge_lbl = "Dodge 0%"
    elif cancels_dodge:
        dodge_lbl = f"Dodge {dodge_pct}% [Nullificato]"
    elif d_lim:
        dodge_lbl = f"Dodge {dodge_pct}% ({d_lim}T)"
    else:
        dodge_lbl = f"Dodge {dodge_pct}%"
    return f"{guard_lbl} / {dr_lbl} / {dodge_lbl}"


def format_team_summary_table(
    team_cards: list[DokkanCard],
    leader: DokkanCard | None = None,
    boss_stage: Any = None,
    language: str = "en",
) -> str:
    """Renders a plain-text tabular summary for the 6 team slots."""
    if not team_cards:
        return "No team cards provided."

    lead = leader or team_cards[0]
    headers = [
        "Slot",
        "Card ID",
        "Element/Class",
        "Name (Subname)",
        "Leader Boost",
        "Categorie Condivise col Leader",
        "Ruolo",
        "Tag Difensivi",
    ]
    rot_roles = build_rotation_role_map(team_cards, boss_stage, language)
    rows: list[list[str]] = []

    for idx, c in enumerate(team_cards, start=1):
        clean_name = " ".join(c.name.split())
        clean_sub = " ".join(c.subname.split()) if c.subname else ""
        name_str = f"{clean_name} ({clean_sub})" if clean_sub else clean_name
        is_cov, boost_val, _ = is_covered_by_leader(c, lead)
        if idx == 1:
            boost_str = (
                f"{int(boost_val)}% (Lead)"
                if is_cov
                else (
                    f"{lead.leader_spec.base_boost_pct}% (Lead)" if lead.leader_spec else "Leader"
                )
            )
        else:
            boost_str = f"{int(boost_val)}%" if is_cov else "0%"

        if c.id in rot_roles:
            role_str = rot_roles[c.id]
        else:
            is_s1, stacks = (
                is_slot1_viable(c, boss_stage=boss_stage),
                _has_stacking_def(c),
            )
            role_str = (
                "Slot 1 Viable / Stacker"
                if (is_s1 and stacks)
                else ("Slot 1 Viable" if is_s1 else ("Stacker" if stacks else "Floater"))
            )

        rows.append(
            [
                str(idx),
                f"[{c.id}]",
                f"[{c.element_name}]" if c.element_name else f"[{c.element}]",
                name_str,
                boost_str,
                _shared_categories_str(c, lead, idx == 1),
                role_str,
                _defense_tags_str(c, team_cards, boss_stage),
            ]
        )

    widths = [max(len(headers[i]), *(len(r[i]) for r in rows)) for i in range(len(headers))]
    return "\n".join(
        [
            " | ".join(h.ljust(widths[i]) for i, h in enumerate(headers)),
            "-+-".join("-" * widths[i] for i in range(len(headers))),
            *(" | ".join(col.ljust(widths[i]) for i, col in enumerate(row)) for row in rows),
        ]
    )


def format_stage_tactical_briefing(boss_stage: Any, language: str = "en") -> str:
    """Formats complete multi-battle stage intelligence, HP, ATK, actions, immunities, and skills."""
    if not boss_stage:
        return ""
    _ = language
    tb, phases = getattr(boss_stage, "total_battles", 1), getattr(boss_stage, "phases", [])
    lines: list[str] = [
        f"**Event**: {boss_stage.event_name} | **Stage**: {boss_stage.stage_name} (ID: {boss_stage.stage_id})",
        f"- **Event Structure**: {tb} Distinct Battle(s) ({len(phases)} Total Phases)",
    ]
    if getattr(boss_stage, "is_multi_battle", False):
        lines.append(
            f"> ⚠️ **CRITICAL GAME MECHANIC (STACKING RESET)**: This stage consists of {tb} separate battles! Permanent ATK & DEF stacking DOES NOT carry over between battles (it resets to 0 at the start of each battle). Entrance Animations re-trigger upon entry in each battle."
        )
    lines.append("\n**Detailed Battles, Phases, Damage & Boss Gimmicks**:")

    for p in phases:
        hp_s, atk_s, sa_s = (
            _fmt_stat_m(getattr(p, "hp", 0)),
            _fmt_stat_k(getattr(p, "atk", 0)),
            _fmt_sa_m(getattr(p, "estimated_sa_damage", 0)),
        )
        act_v, skills = getattr(p, "actions_per_turn", 0), getattr(p, "special_skills", [])
        act_s = f"{act_v} attacks/turn" if act_v else "Standard actions"
        sk_s = ", ".join(skills) if skills else "No special skills detected"
        p_idx, is_new = getattr(p, "phase_index", 1), getattr(p, "is_new_battle", False)
        stack_s = (
            "Stage start (0 stacks)"
            if p_idx == 1
            else (
                "⚠️ NEW BATTLE: DEF stacks reset to 0!"
                if is_new
                else "Stacks carried over from previous phase"
            )
        )
        b_loc = f"Battle {getattr(p, 'battle_index', 1)} - Round {getattr(p, 'round_index', 1)} (Phase {p_idx})"
        elem = getattr(p, "element_name", "")
        if getattr(p, "is_multi_enemy", False):
            bosses = getattr(p, "bosses", [])
            e_cnt = getattr(p, "enemy_count", len(bosses))
            lines.extend(
                [
                    f"- **{b_loc}**: 👥 {e_cnt} Enemies [{elem}]",
                    f"  - **Total HP**: {hp_s} | **Phase Base ATK**: {atk_s} (Estimated Super Attack: {sa_s}) | **Total Actions**: {act_s}",
                    f"  - **Skills & Gimmicks**: {sk_s}",
                    f"  - **Stacking Status**: {stack_s}",
                    "  - **Enemies Present**:",
                    *(
                        f"    - **{b.name}{f' ({b.subname})' if getattr(b, 'subname', None) else ''}** [{b.type_name}]: HP {_fmt_stat_m(b.hp)}, ATK {_fmt_stat_k(b.atk)}"
                        for b in bosses
                    ),
                    f"  - 💡 TACTICAL ADVICE: Phase contains {e_cnt} simultaneous enemies. AoE Super Attack units and unconditional Guard units excel here to wipe out targets quickly!",
                ]
            )
        else:
            b = p.bosses[0] if getattr(p, "bosses", None) else None
            sub = f" ({b.subname})" if b and getattr(b, "subname", None) else ""
            lines.append(
                f"- **{b_loc}**: **{b.name if b else 'Boss'}{sub}** [{elem}]\n"
                f"  - **HP**: {hp_s} | **Normal ATK**: {atk_s} (Estimated Super Attack: {sa_s}) | **Actions**: {act_s}\n"
                f"  - **Skills & Gimmicks**: {sk_s}\n"
                f"  - **Stacking Status**: {stack_s}"
            )
    return "\n".join(lines)


def generate_deterministic_tactical_guide(
    rot_a: Any,
    rot_b: Any,
    floaters: list[DokkanCard],
    leader: DokkanCard,
    friend: DokkanCard,
    boss_stage: Any = None,
    language: str = "en",
) -> str:
    """Generates the clean algorithmic tactical guide adhering to standard rotation structure."""
    _ = language

    def _nb(c: DokkanCard) -> str:
        b = (
            " [Friend Leader]"
            if (c is friend or getattr(c, "is_friend_leader", False))
            else (" [Leader]" if c is leader else "")
        )
        return f"{c.name}{b}"

    def _s2_desc(c: DokkanCard, links_cnt: int) -> str:
        stacks, on_hit = _has_stacking_def(c), getattr(c, "has_on_hit_defense", False)
        if stacks and on_hit:
            return f"in Slot 2 attacks first with Super Attack (triggering post-super DEF boost and stacking DEF), then safely absorbs subsequent attacks to build on-hit buffs ({links_cnt} active links)"
        if stacks:
            return f"in Slot 2 launches Super Attack to stack DEF turn after turn and maximize damage ({links_cnt} active links)"
        if on_hit:
            return f"in Slot 2 attacks first to leverage post-super buffs, then safely takes hits to trigger on-hit abilities ({links_cnt} active links)"
        return f"in Slot 2 activates {links_cnt} links and drives the offensive phase"

    all_units = [rot_a.slot1, rot_a.slot2, rot_b.slot1, rot_b.slot2, *floaters]
    dedup_units: list[DokkanCard] = []
    seen_ids: set[int] = set()
    for u in all_units:
        uid = getattr(u, "id", id(u))
        if uid not in seen_ids:
            seen_ids.add(uid)
            dedup_units.append(u)

    sections: list[str] = []
    if on_hit := [c for c in (rot_a.slot1, rot_b.slot1) if getattr(c, "has_on_hit_defense", False)]:
        hdr = "### ⚠️ Critical Survival Alerts (On-Hit Defense)"
        rows = [
            f"- ⚠️ **{_nb(c)}**: activates part of defenses/DR ONLY after taking hits. Be cautious if the enemy attacks with a Super Attack before this unit is prepared (oneshot risk); protect with Whis or swap with Slot 2 if the first hit is lethal."
            for c in on_hit
        ]
        sections.append(hdr + "\n" + "\n".join(rows))

    if boss_stage:
        cond_rows: list[str] = []
        for u in dedup_units:
            if getattr(u, "has_enemy_conditional_defense", False):
                ok, failing = u.check_enemy_conditions_match_all_phases(boss_stage)
                if not ok:
                    cats, f_str = (
                        ", ".join(getattr(u, "enemy_conditional_categories", [])),
                        ", ".join(str(p) for p in failing),
                    )
                    cond_rows.append(
                        f"- 🛑 **{_nb(u)}**: damage reduction/guard requires enemies of category ({cats}). In Phase {f_str} the boss does not belong to this category: unit loses all defense (0% DR) and faces immediate oneshot!"
                    )
        if cond_rows:
            hdr = "### 🛑 Critical Enemy Category Alert (Oneshot Risk)"
            sections.append(hdr + "\n" + "\n".join(cond_rows))

    if s1_fl := [
        f
        for f in floaters
        if getattr(f, "has_slot_1_only_guard", False) or getattr(f, "has_slot_1_only_dr", False)
    ]:
        hdr = "### 🛑 Critical Floater with Slot 1 Mechanics Alert (Absolute Oneshot Risk)"
        rows = [
            f"- 🛑 **{_nb(fl)}**: guard or damage reduction activates ONLY as the 1st attacker of the turn ('As the 1st attacker in a turn'). Placed in **Slot 3 (Floater)**, guard/DR is COMPLETELY DISABLED (0% guard, 0% DR)! Unit will take full damage and risks an instant oneshot!"
            for fl in s1_fl
        ]
        sections.append(hdr + "\n" + "\n".join(rows))

    if pre_atk := [
        u
        for u in dedup_units
        if getattr(u, "has_pre_attack_only_dr", False) and not getattr(u, "is_dr_permanent", False)
    ]:
        hdr = "### 🛑 Critical Pre-Attack Defense Alert (0% DR Post-Attack)"
        rows = []
        for u in pre_atk:
            ki_req = getattr(u, "pre_attack_dr_ki_req", None)
            ki_txt = f" with {ki_req}+ Ki" if ki_req else ""
            rows.append(
                f"- 🛑 **{_nb(u)}**: damage reduction ({u.damage_reduction_percent}%) activates ONLY before attacking{ki_txt}. After attacking, reduction CEASES (0% DR)! Subsequent enemy attacks (post-attack) will deal full lethal damage!"
            )
        sections.append(hdr + "\n" + "\n".join(rows))

    if boss_stage and getattr(boss_stage, "phases", None):
        phases_list = list(boss_stage.phases)
        g_lines: list[str] = []
        if lp := [str(p.phase_index) for p in phases_list if getattr(p, "locks_slots", False)]:
            p_s = ", ".join(lp)
            g_lines.append(
                f"- 🔒 **Coercion / Slot Lock (Phases {p_s})**: boss can lock a Floater/Slot 2 into Slot 1 — keep Ghost Usher ready or avoid fragile pre-SA units in locked turns."
            )
        if dp := [str(p.phase_index) for p in phases_list if getattr(p, "cancels_dodge", False)]:
            p_s = ", ".join(dp)
            g_lines.append(
                f"- 🚫 **Cancels Dodge (Phases {p_s})**: evasion is nullified (0%) — rely solely on Guard, DR, and raw DEF in those phases."
            )
        if ap := [str(p.phase_index) for p in phases_list if getattr(p, "has_aoe", False)]:
            p_s = ", ".join(ap)
            g_lines.append(
                f"- 💥 **AoE Attacks (Phases {p_s})**: Slot 2 and Floaters can be hit BEFORE attacking — cover post-SA defenders with Whis when exposed."
            )
        if getattr(boss_stage, "is_multi_battle", False):
            tb = getattr(boss_stage, "total_battles", 1)
            g_lines.append(
                f"- 🔁 **Multi-Battle ({tb} Battles)**: permanent ATK/DEF stacks reset to 0 at the start of each battle."
            )

        for u in dedup_units:
            g_l, d_l = getattr(u, "guard_turns_limit", None), getattr(u, "dr_turns_limit", None)
            g_exp = bool(g_l and 0 < int(g_l) <= 7 and not getattr(u, "is_guard_permanent", False))
            d_exp = bool(d_l and 0 < int(d_l) <= 7 and not getattr(u, "is_dr_permanent", False))
            if g_exp or d_exp:
                exp_lbl = " / ".join(
                    [*([f"Guard ({g_l}T)"] if g_exp else []), *([f"DR ({d_l}T)"] if d_exp else [])]
                )
                g_lines.append(
                    f"- ⏳ **{_nb(u)}**: temporary {exp_lbl} expires in longer fights — push fast clears or cover exposed turns with Whis."
                )

        floater_ids = {getattr(fl, "id", id(fl)) for fl in floaters}
        for u in dedup_units:
            is_fl = getattr(u, "id", id(u)) in floater_ids
            if not is_fl and (
                getattr(u, "has_guard", False) or getattr(u, "damage_reduction_percent", 0) >= 50
            ):
                continue
            weak: list[str] = []
            for p in phases_list:
                if (
                    getattr(p, "element", 0)
                    and getattr(u, "element", 0)
                    and check_type_matchup(p.element, u.element) == 1
                    and (
                        is_fl
                        or getattr(p, "estimated_sa_damage", 0) >= 800_000
                        or getattr(p, "has_aoe", False)
                    )
                ):
                    sa_m = getattr(p, "estimated_sa_damage", 0) / 1_000_000
                    sa_tag = f", SA ~{sa_m:.1f}M" if sa_m > 0 else ""
                    weak.append(f"F{p.phase_index} [{p.element_name}{sa_tag}]")
            if weak:
                r_tag = "Floater" if is_fl else "Unit"
                wp_s = ", ".join(weak[:3])
                g_lines.append(
                    f"- 🔻 **{_nb(u)} [{r_tag}]**: type disadvantage vs {wp_s} — avoid exposing to Super without Whis."
                )

        if g_lines:
            hdr = "### 🎯 Boss Gimmicks, Defense Timers & Matchups"
            sections.append(hdr + "\n" + "\n".join(g_lines))

    def _s1_desc(viable: bool) -> str:
        return (
            "in Slot 1 as primary defender (absorbs pre-attack hits)"
            if viable
            else "in Slot 1 (⚠️ not a true Slot 1 tank against this boss: high pre-attack oneshot risk, protect with Whis or swap if attacks precede SA)"
        )

    def _rot_meta(rot: Any, viable: bool) -> str:
        links, ki = (
            list(getattr(rot, "shared_links", []) or []),
            list(getattr(rot, "shared_ki_links", []) or []),
        )
        syn = float(getattr(rot, "synergy_score", 0.0) or 0.0)
        return f"[Anchor S1={'True' if viable else 'False'} | {len(links)} link ({len(ki)} Ki): {', '.join(links[:4]) or '-'} | syn={syn:.1f}]"

    ra_ok = is_slot1_viable(rot_a.slot1, boss_stage=boss_stage)
    rb_ok = is_slot1_viable(rot_b.slot1, boss_stage=boss_stage)
    warn_suffix = ("\n\n" + "\n\n".join(sections)) if sections else ""
    fl_str = ", ".join(_nb(f) for f in floaters)
    return (
        f"### 🛡️ Deterministic Tactical Plan - Rotations\n"
        f"- **Rotation A**: {_rot_meta(rot_a, ra_ok)} Keep **{_nb(rot_a.slot1)}** {_s1_desc(ra_ok)}. **{_nb(rot_a.slot2)}** {_s2_desc(rot_a.slot2, len(rot_a.shared_links))}.\n"
        f"- **Rotation B**: {_rot_meta(rot_b, rb_ok)} Keep **{_nb(rot_b.slot1)}** {_s1_desc(rb_ok)}. **{_nb(rot_b.slot2)}** {_s2_desc(rot_b.slot2, len(rot_b.shared_links))}.\n"
        f"- **Floaters (Slot 3)**: Rotate **{fl_str}** in Slot 3 for Ki support, orb changing, and rotation defense.\n\n"
        f"### 💊 Support Items Usage\n"
        f"- **Whis**: Activate on dangerous turns or against enemy Super Attack to reduce damage by 40% for 2 turns.\n"
        f"- **Ghost Usher**: Use if Slot 3 floater takes too many hits or to skip a critical boss phase.\n"
        f"- **Princess Snake**: Use to recover 55% HP and gain 30% damage reduction in emergencies.{warn_suffix}"
    )


__all__ = [
    "_resolve_category_name",
    "build_rotation_role_map",
    "format_stage_tactical_briefing",
    "format_team_summary_table",
    "generate_deterministic_tactical_guide",
]
