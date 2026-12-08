"""Plain-text and Markdown formatting utilities for teams, rotations, and stage intelligence."""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING, Any

from dokkan_eza_link_farmer.ai.card_heuristics import is_covered_by_leader, is_slot1_viable
from dokkan_eza_link_farmer.ai.category_catalog import resolve_category_name
from dokkan_eza_link_farmer.ai.damage_engine import check_type_matchup
from dokkan_eza_link_farmer.ai.synergy import optimize_rotations_for_team
from dokkan_eza_link_farmer.ai.team_builder import TeamBuilder

if TYPE_CHECKING:
    from dokkan_eza_link_farmer.ai.card_models import DokkanCard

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


def _build_rotation_role_map(
    team_cards: list[DokkanCard], boss_stage: Any, lang: str
) -> dict[int, str]:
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
                vuln = "Vulnerabile" if lang == "it" else "Vulnerable"
                role_map[rot.slot1.id] = f"Slot 1 ({vuln}) ({rot_name})"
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
    rot_roles = _build_rotation_role_map(team_cards, boss_stage, language)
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


def format_stage_tactical_briefing(boss_stage: Any, language: str = "it") -> str:
    """Formats complete multi-battle stage intelligence, HP, ATK, actions, immunities, and skills."""
    if not boss_stage:
        return ""
    is_it = language == "it"
    tb, phases = getattr(boss_stage, "total_battles", 1), getattr(boss_stage, "phases", [])
    lines: list[str] = [
        f"**{'Evento' if is_it else 'Event'}**: {boss_stage.event_name} | **Stage**: {boss_stage.stage_name} (ID: {boss_stage.stage_id})",
        f"- **Struttura Evento**: {tb} Battagli{'a' if tb == 1 else 'e'} distinte ({len(phases)} Fasi totali)"
        if is_it
        else f"- **Event Structure**: {tb} Distinct Battle(s) ({len(phases)} Total Phases)",
    ]
    if getattr(boss_stage, "is_multi_battle", False):
        lines.append(
            f"> ⚠️ **AVVISO MECCANICA DI GIOCO (RESET STACKING)**: Questo evento è suddiviso in {tb} battaglie separate! Lo stacking permanente di ATK e DEF NON si conserva tra una battaglia e l'altra (si azzera a 0 all'inizio di ogni battaglia). I bonus 'Entrance Animation' si riattivano all'inizio di ciascuna battaglia."
            if is_it
            else f"> ⚠️ **CRITICAL GAME MECHANIC (STACKING RESET)**: This stage consists of {tb} separate battles! Permanent ATK & DEF stacking DOES NOT carry over between battles (it resets to 0 at the start of each battle). Entrance Animations re-trigger upon entry in each battle."
        )
    lines.append(
        "\n**Scheda Dettagliata Battaglie & Fasi Boss**:"
        if is_it
        else "\n**Detailed Battles, Phases, Damage & Boss Gimmicks**:"
    )

    for p in phases:
        hp_s, atk_s, sa_s = (
            _fmt_stat_m(getattr(p, "hp", 0)),
            _fmt_stat_k(getattr(p, "atk", 0)),
            _fmt_sa_m(getattr(p, "estimated_sa_damage", 0)),
        )
        act_v, skills = getattr(p, "actions_per_turn", 0), getattr(p, "special_skills", [])
        act_s = (
            (f"{act_v} attacchi/turno" if act_v else "Attacchi standard")
            if is_it
            else (f"{act_v} attacks/turn" if act_v else "Standard actions")
        )
        sk_s = (
            ", ".join(skills)
            if skills
            else ("Nessuna abilità speciale rilevata" if is_it else "No special skills detected")
        )
        p_idx, is_new = getattr(p, "phase_index", 1), getattr(p, "is_new_battle", False)
        stack_s = (
            (
                "Inizio evento (stacking da 0)"
                if p_idx == 1
                else (
                    "⚠️ NUOVA BATTAGLIA (Stacking azzerato a 0!)"
                    if is_new
                    else "Stacking conservato dalla fase precedente"
                )
            )
            if is_it
            else (
                "Stage start (0 stacks)"
                if p_idx == 1
                else (
                    "⚠️ NEW BATTLE: DEF stacks reset to 0!"
                    if is_new
                    else "Stacks carried over from previous phase"
                )
            )
        )
        b_loc = f"{'Battaglia' if is_it else 'Battle'} {getattr(p, 'battle_index', 1)} - Round {getattr(p, 'round_index', 1)} ({'Fase' if is_it else 'Phase'} {p_idx})"
        elem = getattr(p, "element_name", "")
        if getattr(p, "is_multi_enemy", False):
            bosses = getattr(p, "bosses", [])
            e_cnt = getattr(p, "enemy_count", len(bosses))
            lines.extend(
                [
                    f"- **{b_loc}**: 👥 {e_cnt} {'Nemici' if is_it else 'Enemies'} [{elem}]",
                    f"  - **HP Totali**: {hp_s} | **ATK Base (Fase)**: {atk_s} (Super Attack stimata: {sa_s}) | **Azioni Totali**: {act_s}"
                    if is_it
                    else f"  - **Total HP**: {hp_s} | **Phase Base ATK**: {atk_s} (Estimated Super Attack: {sa_s}) | **Total Actions**: {act_s}",
                    f"  - **{'Abilità & Gimmick' if is_it else 'Skills & Gimmicks'}**: {sk_s}",
                    f"  - **{'Stato Stacking' if is_it else 'Stacking Status'}**: {stack_s}",
                    f"  - **{'Nemici Presenti' if is_it else 'Enemies Present'}**:",
                    *(
                        f"    - **{b.name}{f' ({b.subname})' if getattr(b, 'subname', None) else ''}** [{b.type_name}]: HP {_fmt_stat_m(b.hp)}, ATK {_fmt_stat_k(b.atk)}"
                        for b in bosses
                    ),
                    f"  - 💡 CONSIGLIO TATTICO: La fase contiene {e_cnt} nemici simultanei. Personaggi con Super Attacchi AoE o con Guardia incondizionata eccellono qui per ripulire rapidamente il campo!"
                    if is_it
                    else f"  - 💡 TACTICAL ADVICE: Phase contains {e_cnt} simultaneous enemies. AoE Super Attack units and unconditional Guard units excel here to wipe out targets quickly!",
                ]
            )
        else:
            b = p.bosses[0] if getattr(p, "bosses", None) else None
            sub = f" ({b.subname})" if b and getattr(b, "subname", None) else ""
            lines.append(
                f"- **{b_loc}**: **{b.name if b else 'Boss'}{sub}** [{elem}]\n"
                f"  - **HP**: {hp_s} | **{'ATK Base' if is_it else 'Normal ATK'}**: {atk_s} ({'Super Attack stimata' if is_it else 'Estimated Super Attack'}: {sa_s}) | **{'Azioni' if is_it else 'Actions'}**: {act_s}\n"
                f"  - **{'Abilità & Gimmick' if is_it else 'Skills & Gimmicks'}**: {sk_s}\n"
                f"  - **{'Stato Stacking' if is_it else 'Stacking Status'}**: {stack_s}"
            )
    return "\n".join(lines)


def generate_deterministic_tactical_guide(
    rot_a: Any,
    rot_b: Any,
    floaters: list[DokkanCard],
    leader: DokkanCard,
    friend: DokkanCard,
    boss_stage: Any = None,
    language: str = "it",
) -> str:
    """Generates the clean algorithmic tactical guide adhering to standard rotation structure."""
    is_it = language == "it"

    def _nb(c: DokkanCard) -> str:
        b = (
            " [Friend Leader]"
            if (c is friend or getattr(c, "is_friend_leader", False))
            else (" [Leader]" if c is leader else "")
        )
        return f"{c.name}{b}"

    def _s2_desc(c: DokkanCard, links_cnt: int) -> str:
        stacks, on_hit = _has_stacking_def(c), getattr(c, "has_on_hit_defense", False)
        if is_it:
            if stacks and on_hit:
                return f"in Slot 2 attacca prima con Super Attack (attivando il boost DEF post-super e accumulando stack difensivi), assorbendo poi in sicurezza i colpi successivi per caricare i bonus on-hit ({links_cnt} link attivi)"
            if stacks:
                return f"in Slot 2 lancia la Super Attack per accumulare DEF (stacking) turno dopo turno e massimizzare i danni ({links_cnt} link attivi)"
            if on_hit:
                return f"in Slot 2 attacca per prima sfruttando i bonus post-super, per poi assorbire i colpi in sicurezza e attivare le abilità on-hit ({links_cnt} link attivi)"
            return f"in Slot 2 attiva {links_cnt} link e guida la fase offensiva"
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
        hdr = (
            "### ⚠️ Avvisi Critici di Sopravvivenza (Difesa On-Hit)"
            if is_it
            else "### ⚠️ Critical Survival Alerts (On-Hit Defense)"
        )
        rows = [
            f"- ⚠️ **{_nb(c)}**: attiva parte delle sue difese o riduzione SOLO dopo aver ricevuto colpi. Fai molta attenzione se il nemico attacca con una Super Attack prima che l'unità sia pronta (rischio oneshot); proteggila con Whis o invertila con Slot 2 se il primo colpo è letale."
            if is_it
            else f"- ⚠️ **{_nb(c)}**: activates part of defenses/DR ONLY after taking hits. Be cautious if the enemy attacks with a Super Attack before this unit is prepared (oneshot risk); protect with Whis or swap with Slot 2 if the first hit is lethal."
            for c in on_hit
        ]
        sections.append(hdr + "\n" + "\n".join(rows))

    if boss_stage:
        cond_rows = []
        for u in dedup_units:
            if getattr(u, "has_enemy_conditional_defense", False):
                ok, failing = u.check_enemy_conditions_match_all_phases(boss_stage)
                if not ok:
                    cats, f_str = (
                        ", ".join(getattr(u, "enemy_conditional_categories", [])),
                        ", ".join(str(p) for p in failing),
                    )
                    cond_rows.append(
                        f"- 🛑 **{_nb(u)}**: La sua riduzione del danno/guardia richiede nemici di categoria ({cats}). Nelle Fasi {f_str} il boss non appartiene a tale categoria: la carta perde ogni difesa (0% DR) ed è soggetta a oneshot immediato!"
                        if is_it
                        else f"- 🛑 **{_nb(u)}**: damage reduction/guard requires enemies of category ({cats}). In Phase {f_str} the boss does not belong to this category: unit loses all defense (0% DR) and faces immediate oneshot!"
                    )
        if cond_rows:
            hdr = (
                "### 🛑 Allerta Critica Categoria Nemica (Rischio Oneshot)"
                if is_it
                else "### 🛑 Critical Enemy Category Alert (Oneshot Risk)"
            )
            sections.append(hdr + "\n" + "\n".join(cond_rows))

    if s1_fl := [
        f
        for f in floaters
        if getattr(f, "has_slot_1_only_guard", False) or getattr(f, "has_slot_1_only_dr", False)
    ]:
        hdr = (
            "### 🛑 Allerta Critica Floater con Meccanica Slot 1 (Rischio Oneshot Assoluto)"
            if is_it
            else "### 🛑 Critical Floater with Slot 1 Mechanics Alert (Absolute Oneshot Risk)"
        )
        rows = [
            f"- 🛑 **{_nb(fl)}**: La sua guardia o riduzione del danno si attiva SOLO come 1° attaccante del turno ('As the 1st attacker in a turn'). Essendo in **Slot 3 (Floater)**, la guardia/DR è COMPLETAMENTE DISATTIVATA (0% guardia, 0% DR)! Subirà danno pieno e rischia il oneshot istantaneo se riceve attacchi in Slot 3!"
            if is_it
            else f"- 🛑 **{_nb(fl)}**: guard or damage reduction activates ONLY as the 1st attacker of the turn ('As the 1st attacker in a turn'). Placed in **Slot 3 (Floater)**, guard/DR is COMPLETELY DISABLED (0% guard, 0% DR)! Unit will take full damage and risks an instant oneshot!"
            for fl in s1_fl
        ]
        sections.append(hdr + "\n" + "\n".join(rows))

    if pre_atk := [
        u
        for u in dedup_units
        if getattr(u, "has_pre_attack_only_dr", False) and not getattr(u, "is_dr_permanent", False)
    ]:
        hdr = (
            "### 🛑 Allerta Critica Difesa Pre-Attacco (0% DR Post-Attacco)"
            if is_it
            else "### 🛑 Critical Pre-Attack Defense Alert (0% DR Post-Attack)"
        )
        rows = []
        for u in pre_atk:
            ki_req = getattr(u, "pre_attack_dr_ki_req", None)
            ki_txt = (f" con {ki_req}+ Ki" if is_it else f" with {ki_req}+ Ki") if ki_req else ""
            rows.append(
                f"- 🛑 **{_nb(u)}**: La sua riduzione danno ({u.damage_reduction_percent}%) si attiva SOLO prima di attaccare{ki_txt}. Dopo aver lanciato l'attacco, la riduzione CESSA (0% DR)! Attacchi nemici successivi (post-attacco) infliggeranno danno pieno e letale!"
                if is_it
                else f"- 🛑 **{_nb(u)}**: damage reduction ({u.damage_reduction_percent}%) activates ONLY before attacking{ki_txt}. After attacking, reduction CEASES (0% DR)! Subsequent enemy attacks (post-attack) will deal full lethal damage!"
            )
        sections.append(hdr + "\n" + "\n".join(rows))

    if boss_stage and getattr(boss_stage, "phases", None):
        phases_list = list(boss_stage.phases)
        g_lines: list[str] = []
        if lp := [str(p.phase_index) for p in phases_list if getattr(p, "locks_slots", False)]:
            p_s = ", ".join(lp)
            g_lines.append(
                f"- 🔒 **Coercion / Lock Slot (Fasi {p_s})**: il boss può bloccare un Floater/Slot 2 in Slot 1 — tieni pronto Ghost Usher o Sensu/Item e assicurati che l'unità bloccata possa incassare pre-attacco."
                if is_it
                else f"- 🔒 **Coercion / Slot Lock (Phases {p_s})**: boss can lock a Floater/Slot 2 into Slot 1 — keep Ghost Usher ready or avoid fragile pre-SA units in locked turns."
            )
        if dp := [str(p.phase_index) for p in phases_list if getattr(p, "cancels_dodge", False)]:
            p_s = ", ".join(dp)
            g_lines.append(
                f"- 🚫 **Nullifica Evasione (Fasi {p_s})**: la Dodge è disabilitata (0%) — nelle fasi indicate contano solo Guardia, DR e DEF pura."
                if is_it
                else f"- 🚫 **Cancels Dodge (Phases {p_s})**: evasion is nullified (0%) — rely solely on Guard, DR, and raw DEF in those phases."
            )
        if ap := [str(p.phase_index) for p in phases_list if getattr(p, "has_aoe", False)]:
            p_s = ", ".join(ap)
            g_lines.append(
                f"- 💥 **Attacchi AoE (Fasi {p_s})**: Slot 2 e Floater possono subire danni PRIMA di attaccare — proteggi i post-super difensori con Whis se scoperti."
                if is_it
                else f"- 💥 **AoE Attacks (Phases {p_s})**: Slot 2 and Floaters can be hit BEFORE attacking — cover post-SA defenders with Whis when exposed."
            )
        if getattr(boss_stage, "is_multi_battle", False):
            tb = getattr(boss_stage, "total_battles", 1)
            g_lines.append(
                f"- 🔁 **Multi-Battaglia ({tb} Battaglie)**: gli stack permanenti di ATK/DEF si azzerano ad ogni nuova battaglia."
                if is_it
                else f"- 🔁 **Multi-Battle ({tb} Battles)**: permanent ATK/DEF stacks reset to 0 at the start of each battle."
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
                    f"- ⏳ **{_nb(u)}**: {exp_lbl} temporanea — scade nei turni avanzati; accelera la chiusura o copri i turni scoperti con Whis."
                    if is_it
                    else f"- ⏳ **{_nb(u)}**: temporary {exp_lbl} expires in longer fights — push fast clears or cover exposed turns with Whis."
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
                r_tag = "Floater" if is_fl else ("Unità" if is_it else "Unit")
                wp_s = ", ".join(weak[:3])
                g_lines.append(
                    f"- 🔻 **{_nb(u)} [{r_tag}]**: svantaggio di tipo vs {wp_s} — evita di esporla alla Super senza Whis."
                    if is_it
                    else f"- 🔻 **{_nb(u)} [{r_tag}]**: type disadvantage vs {wp_s} — avoid exposing to Super without Whis."
                )

        if g_lines:
            hdr = (
                "### 🎯 Gimmick Boss, Scadenze Difese & Matchup"
                if is_it
                else "### 🎯 Boss Gimmicks, Defense Timers & Matchups"
            )
            sections.append(hdr + "\n" + "\n".join(g_lines))

    def _s1_desc(viable: bool) -> str:
        if is_it:
            return (
                "in Slot 1 come difensore primario (assorbe i colpi pre-attacco)"
                if viable
                else "in Slot 1 (⚠️ non è un vero tank per questo boss: alto rischio di oneshot pre-attacco, proteggilo con Whis o invertilo se ci sono colpi pre-SA)"
            )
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
    if is_it:
        return (
            f"### 🛡️ Piano Tattico Deterministico - Rotazioni\n"
            f"- **Rotazione A**: {_rot_meta(rot_a, ra_ok)} Mantieni **{_nb(rot_a.slot1)}** {_s1_desc(ra_ok)}. **{_nb(rot_a.slot2)}** {_s2_desc(rot_a.slot2, len(rot_a.shared_links))}.\n"
            f"- **Rotazione B**: {_rot_meta(rot_b, rb_ok)} Mantieni **{_nb(rot_b.slot1)}** {_s1_desc(rb_ok)}. **{_nb(rot_b.slot2)}** {_s2_desc(rot_b.slot2, len(rot_b.shared_links))}.\n"
            f"- **Floaters (Slot 3)**: Fai ruotare **{fl_str}** in Slot 3 per Ki support, gestione orbi e rotazione difensiva.\n\n"
            f"### 💊 Gestione Oggetti di Supporto\n"
            f"- **Whis**: Attivalo nei turni ad alto rischio o contro la Super Attack nemica per ridurre il danno del 40% per 2 turni.\n"
            f"- **Ghost Usher**: Usalo se il floater in Slot 3 subisce troppi attacchi o per saltare un turno critico del boss.\n"
            f"- **Princess Snake**: Usalo per recuperare il 55% di HP e ottenere il 30% di riduzione danno nei turni di emergenza.{warn_suffix}"
        )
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


def render_stage_summary_table(phases: list[Any]) -> Any:
    """Builds a compact Rich Table summarizing boss phases, HP, ATK/SA, actions, and gimmicks."""
    from rich import box
    from rich.table import Table

    from dokkan_eza_link_farmer.ui.formatters import format_damage_short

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
        b_name = getattr(bosses[0], "name", f"Phase {p_idx}") if bosses else f"Phase {p_idx}"
        hp_val = getattr(p, "hp", 0) or (getattr(bosses[0], "hp", 0) if bosses else 0)
        hp_str = f"{hp_val / 1_000_000:.0f}M" if hp_val >= 1_000_000 else "-"
        atk_val = int(getattr(p, "atk", 0) or 0)
        sa_val = int(getattr(p, "estimated_sa_damage", 0) or 0)
        peak_sa_val = int(getattr(p, "peak_sa_damage", 0) or 0)
        sa_display = (
            f"{format_damage_short(sa_val)}→{format_damage_short(peak_sa_val)}"
            if peak_sa_val > sa_val > 0
            else format_damage_short(peak_sa_val or sa_val)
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
    return t_stage


__all__ = [
    "_resolve_category_name",
    "format_stage_tactical_briefing",
    "format_team_summary_table",
    "generate_deterministic_tactical_guide",
    "render_stage_summary_table",
]
