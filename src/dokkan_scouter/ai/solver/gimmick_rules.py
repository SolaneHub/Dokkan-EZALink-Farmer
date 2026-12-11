"""Specialist boss gimmick and team/transformation synergy evaluators."""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from dokkan_scouter.ai.combat.card_heuristics import is_slot1_viable
from dokkan_scouter.ai.combat.damage_engine import check_type_matchup
from dokkan_scouter.ai.combat.defense_profile import resolve_exchange_unlock_turn
from dokkan_scouter.ai.parsers.card_mechanics_parser import score_structured_mechanics
from dokkan_scouter.ai.parsers.passive_parser import calculate_team_conditional_defense

if TYPE_CHECKING:
    from dokkan_scouter.ai.models.card_models import DefenseProfile, DokkanCard
    from dokkan_scouter.ai.solver.gimmicks import SolveEvalCache, StageContext


def score_phase_matchups(
    card: DokkanCard,
    prof: DefenseProfile,
    ctx: StageContext,
    card_dr: int,
    card_has_guard: bool,
    counters: list[str],
    penalties: list[str],
) -> float:
    """Scores type advantage/disadvantage across all non-rainbow boss phases."""
    delta = 0.0
    for idx, ps in enumerate(ctx.phases):
        if ps.is_rainbow:
            continue
        has_phase1_guard = (
            idx == 0
            and prof.has_guard
            and prof.guard_turns_limit is not None
            and prof.guard_turns_limit >= 3
            and not prof.has_on_hit_guard
            and not prof.has_slot_2_3_guard
        )
        is_mitigated = card_has_guard or has_phase1_guard or (card_dr >= ps.dr_threshold)
        phase_disadv_applied = phase_adv_applied = False
        for enemy_name, enemy_elem, enemy_type in ps.enemies:
            matchup = check_type_matchup(card.element, enemy_elem)
            if matchup < 0 and not phase_disadv_applied:
                if is_mitigated:
                    if ps.is_final:
                        delta -= 5.0
                        counters.append(
                            f"Type Disadvantage against Final Phase mitigated by Guard/DR ({card_dr}%)"
                            if card_dr >= ps.dr_threshold and not card_has_guard
                            else "Type Disadvantage against Final Phase mitigated by Guard/DR"
                        )
                    else:
                        counters.append(
                            "Type Disadvantage in Phase 1 mitigated by early-turn Guard"
                            if has_phase1_guard and not card_has_guard
                            else f"Type Disadvantage in Phase {ps.phase_num} mitigated by Guard/DR"
                        )
                elif ps.is_final:
                    delta -= 25.0
                    penalties.append(
                        f"Severe Type Disadvantage against Boss Final Phase ({ps.element_name})"
                    )
                else:
                    delta -= 15.0
                    penalties.append(
                        f"Type Disadvantage in Phase {ps.phase_num} (vs {enemy_name} [{enemy_type}]) without Guard/DR"
                    )
                phase_disadv_applied = True
            elif matchup > 0 and not phase_adv_applied:
                if ps.is_final:
                    delta += 5.0
                    counters.append(
                        f"Type Advantage against Boss Final Phase ({ps.element_name}) (+5.0)"
                    )
                else:
                    delta += 3.0
                    counters.append(
                        f"Type Advantage in Phase {ps.phase_num} ({ps.element_name or enemy_type}) (+3.0)"
                    )
                phase_adv_applied = True
    return delta


def score_cancels_dodge(
    prof: DefenseProfile,
    ctx: StageContext,
    penalties: list[str],
) -> None:
    """Records a penalty note when boss cancels dodge against a dodge-capable unit."""
    if ctx.cancels_dodge_any and (
        prof.dodge_chance_percent > 0 or prof.has_dodge or prof.enemy_conditional_dodge > 0
    ):
        effective_dodge = (
            prof.dodge_chance_percent
            if prof.dodge_chance_percent > 0
            else (prof.enemy_conditional_dodge if prof.enemy_conditional_dodge > 0 else 30)
        )
        penalties.append(f"Dodge ({effective_dodge}%) neutralized by Boss (Cancels Dodge)")


def score_multi_battle_gimmick(
    card: DokkanCard,
    prof: DefenseProfile,
    ctx: StageContext,
    counters: list[str],
    penalties: list[str],
) -> float:
    """Scores Turn-1 reliability vs stacking reset vulnerability in multi-battle stages."""
    if not ctx.is_multi_battle:
        return 0.0
    is_intro_only = (
        prof.guard_turns_limit is not None
        and prof.guard_turns_limit <= 6
        and not prof.is_guard_permanent
    )
    is_slot1_only = prof.has_slot_1_only_guard
    has_guard_reliable = (
        (prof.has_guard and not is_intro_only and not is_slot1_only)
        or (prof.is_guard_permanent and prof.is_guard_unconditional and not is_slot1_only)
        or bool(
            card.base_form
            and card.base_form.passive_tags
            and card.base_form.passive_tags.has_guard
            and card.base_form.passive_tags.is_guard_permanent
            and not card.base_form.passive_tags.has_slot_1_only_guard
        )
    )
    dr_any = max(
        prof.permanent_dr,
        card.base_form.passive_tags.permanent_dr_percent
        if card.base_form and card.base_form.passive_tags
        else (prof.max_dr if not prof.dr_turns_limit or prof.dr_turns_limit > 6 else 0),
    )
    if has_guard_reliable or dr_any >= 45:
        counters.append(
            f"Multi-Battle Reliability: Immediate Turn-1 Guard/DR ({dr_any}%) protects unit across all {ctx.total_battles} separate battles (+15.0)"
        )
        return 15.0
    if prof.has_stacking_def:
        penalties.append(
            f"Stacking Reset Vulnerability: Stage has {ctx.total_battles} separate battles. DEF stacks reset to 0 at each battle start, exposing unit to Turn 1 fatal attacks (-20.0)"
        )
        return -20.0
    return 0.0


def score_long_event_expiration(
    card: DokkanCard,
    prof: DefenseProfile,
    ctx: StageContext,
    counters: list[str],
    penalties: list[str],
) -> float:
    """Scores intro DR/Guard expiration and transformation bridge coverage in long events."""
    if not ctx.is_long_event:
        return 0.0
    delta = 0.0
    has_trans_bridge = any(
        getattr(form, "min_turn", 99) <= (prof.dr_turns_limit or 0) + 1
        for form in (card.transformations or ())
    )
    if (
        prof.dr_turns_limit is not None
        and prof.dr_turns_limit <= 6
        and prof.permanent_dr == 0
        and not has_trans_bridge
    ):
        delta -= 25.0
        penalties.append(
            f"Defensive Expiration: DR ({prof.max_dr}%) expires after {prof.dr_turns_limit} turn(s), leaving unit vulnerable in late game (-25.0)"
        )
    elif prof.dr_turns_limit is not None and prof.dr_turns_limit <= 6 and has_trans_bridge:
        delta += 15.0
        counters.append(
            f"Seamless Transformation Bridge: Intro DR ({prof.max_dr}%) protects unit until Turn {card.transformations[0].min_turn}+ transformation (+15.0)"
        )
    if (
        prof.guard_turns_limit is not None
        and prof.guard_turns_limit <= 6
        and not prof.is_guard_permanent
        and not has_trans_bridge
    ):
        delta -= 25.0
        penalties.append(
            f"Guard Expiration: Guard expires after {prof.guard_turns_limit} turn(s) / intro animation, leaving unit unprotected against late-game bosses (-25.0)"
        )
    return delta


def score_aoe_gimmick(
    prof: DefenseProfile,
    ctx: StageContext,
    has_enemy_cond: bool,
    cond_dr: int,
    cond_guard: bool,
    counters: list[str],
    penalties: list[str],
) -> float:
    """Scores start-of-turn defensive readiness against boss AoE attacks."""
    if not ctx.has_aoe_any:
        return 0.0
    effective_aoe_dr = max(prof.permanent_dr, cond_dr) if has_enemy_cond else prof.max_dr
    has_sot_def = (
        (prof.has_guard and not prof.has_domain_only_guard and not has_enemy_cond)
        or cond_guard
        or effective_aoe_dr >= 40
    )
    if not has_sot_def:
        penalties.append(
            "AoE Vulnerability: lacks start-of-turn Guard/DR against pre-attack Super/AoE"
        )
        return -22.0
    counters.append("Start-of-turn Guard/DR mitigates Boss AoE attacks")
    return 15.0


def score_slot_lock_gimmick(
    card: DokkanCard,
    ctx: StageContext,
    card_dr: int,
    card_has_guard: bool,
    eval_cache: SolveEvalCache | None,
    counters: list[str],
    penalties: list[str],
) -> float:
    """Scores resilience or vulnerability when the boss can lock unit rotation slots."""
    if not ctx.locks_slots_any:
        return 0.0
    is_slot1 = (
        eval_cache.base_slot1(card, ctx.boss_stage)
        if eval_cache is not None
        else is_slot1_viable(card, ctx.boss_stage)
    )
    if is_slot1:
        counters.append(
            "Slot locking immunity: unit is Slot 1 viable even if locked into position 1"
        )
        return 15.0
    if not card_has_guard and card_dr < 40:
        penalties.append(
            "Slot Lock Vulnerability: squishy unit lacks defensive kit if locked into Slot 1"
        )
        return -35.0 if (ctx.is_long_event or ctx.max_boss_sa >= 1_800_000) else -15.0
    if not card_has_guard and card_dr < 60:
        penalties.append(
            "Slot Lock Vulnerability: moderate defensive gap if locked into Slot 1 without permanent guard"
        )
        return -15.0
    return 0.0


def score_multi_enemy_and_rainbow(
    card: DokkanCard,
    prof: DefenseProfile,
    ctx: StageContext,
    counters: list[str],
    penalties: list[str],
) -> float:
    """Scores AoE/debuff specialists in multi-enemy phases and omni-defense in rainbow phases."""
    delta = 0.0
    if ctx.has_multi_enemy and prof.has_aoe:
        delta += 25.0
        counters.append(
            "AoE Specialist: Attacks all enemies simultaneously, highly effective in multi-target stage phases (+25.0)"
        )
    if ctx.has_debuffable_multi_phase and prof.lowers_enemy_atk:
        delta += 15.0
        counters.append(
            "Debuff Specialist: Lowers enemy ATK in multi-enemy phase lacking ATK debuff immunity (+15.0)"
        )
    if ctx.has_rainbow_phase:
        is_omni_guard = (prof.is_guard_unconditional and not prof.has_slot_1_only_guard) or (
            card.base_form is not None
            and card.base_form.passive_tags.is_guard_unconditional
            and not card.base_form.passive_tags.has_slot_1_only_guard
        )
        has_high_dr = prof.max_dr >= 50 or (
            card.base_form is not None and card.base_form.passive_tags.dr_base_percent >= 50
        )
        if is_omni_guard or has_high_dr:
            delta += 15.0
            counters.append(
                "Omni-Guard/High-DR: Neutralizes all 5 enemy typings in multi-target Rainbow phase (+15.0)"
            )
        else:
            delta -= 15.0
            penalties.append(
                "Rainbow Phase Vulnerability: lacks unconditional Guard or high DR (>= 50%) against diverse enemy typings (-15.0)"
            )
    return delta


def score_enemy_conditional_gimmick(
    prof: DefenseProfile,
    has_enemy_cond: bool,
    enemy_cond_matched: bool,
    failing_phases: list[int],
    counters: list[str],
    penalties: list[str],
) -> float:
    """Scores whether enemy-conditional defensive clauses are active across all boss phases."""
    if not has_enemy_cond:
        return 0.0
    req_desc = ", ".join([*prof.enemy_conditional_categories, *prof.enemy_conditional_classes])
    if not enemy_cond_matched:
        penalty_amount = 35.0 * len(failing_phases)
        failing_str = ", ".join(str(p) for p in failing_phases)
        penalties.append(
            f"Conditional Defense Inactive: requires enemy ({req_desc}) missing in Phase(s) {failing_str}. Card loses DR/Guard/Dodge and is extremely vulnerable to oneshots (-{penalty_amount:.1f})"
        )
        return -penalty_amount
    counters.append(
        f"Enemy Condition Satisfied: ({req_desc}) present across all phases, granting full conditional defense (+20.0)"
    )
    return 20.0


def score_card_structured_mechanics(
    card: DokkanCard,
    prof: Any,
    lead_cls: str,
    selected_team: list[DokkanCard] | None,
    card_mech: Any,
    form_profiles: dict[int, Any],
    ctx: StageContext | None,
    counter_points: list[str],
    penalty_points: list[str],
    mech_lookup: Any,
) -> float:
    """Scores structured active/domain/standby/finish/unit-SA/EX-SA mechanics when available."""
    unit_sas = card.unit_super_attacks or (card_mech.unit_super_attacks if card_mech else ())
    ex_sa = card.ex_super_attack or (card_mech.ex_super_attack if card_mech else None)
    if card_mech is None and not unit_sas and ex_sa is None:
        return 0.0
    has_act = bool((card.active_skill_name or card.active_skill_effect or "").strip())
    has_stb = bool((card.standby_skill_name or card.standby_skill_effect or "").strip())
    has_dom = bool(prof.has_domain or has_act)
    has_dom_conflict = bool(
        has_dom
        and card_mech is not None
        and card_mech.domain is not None
        and selected_team
        and any(
            m.id != card.id and (m.has_domain or ((mm := mech_lookup(m)) and mm.domain is not None))
            for m in selected_team
        )
    )
    st_obj = card_mech.standby if (card_mech and has_stb) else None
    st_prof = form_profiles.get(st_obj.standby_form_id) if st_obj else None
    m_delta, m_counters, m_penalties = score_structured_mechanics(
        active=card_mech.active if (card_mech and has_act) else None,
        domain=card_mech.domain if (card_mech and has_dom) else None,
        standby=st_obj,
        leader_class=lead_cls,
        standby_dr=st_prof.pre_hit_dr if st_prof is not None else 0.0,
        standby_guard=st_prof.pre_hit_guard if st_prof is not None else False,
        has_team_domain_conflict=has_dom_conflict,
        unit_super_attacks=unit_sas,
        ex_super_attack=ex_sa,
        self_card=card,
        selected_team=selected_team,
        base_stacks_def=bool(prof.has_stacking_def),
        has_multi_enemy_phase=bool(ctx and any(ps.is_multi_enemy for ps in ctx.phases)),
    )
    counter_points.extend(m_counters)
    penalty_points.extend(m_penalties)
    return m_delta


@dataclass(frozen=True, slots=True)
class _FormTeamProxy:
    """Lightweight duck-typed card proxy for evaluating a sub-form's team-conditional passive."""

    id: int
    element: int
    categories: tuple[str, ...]
    passive_skill: str
    super_attack: str = ""
    active_skill_effect: str = ""


def evaluate_form_team_defense(
    form: Any,
    base_card: Any,
    selected_team: Any,
) -> dict[str, Any]:
    """Evaluates calculate_team_conditional_defense for a transformed/exchange CardForm."""
    p_txt = str(getattr(form, "passive_skill_text", "") or "").strip()
    if not p_txt or not selected_team:
        return {}
    proxy = _FormTeamProxy(
        id=int(getattr(form, "form_id", 0) or getattr(base_card, "id", 0) or 0),
        element=int(getattr(form, "element", 0) or getattr(base_card, "element", 0) or 0),
        categories=tuple(getattr(base_card, "categories", None) or ()),
        passive_skill=p_txt,
        super_attack=str(getattr(form, "super_attack_text", "") or ""),
    )
    return calculate_team_conditional_defense(proxy, list(selected_team))


def score_team_and_transformation_synergy(
    card: Any,
    prof: Any,
    team_def: dict[str, Any],
    selected_team: Any,
    ctx: StageContext | None,
    counter_points: list[str],
) -> float:
    """Scores team-unlocked orb/Ki/AA/Support extras and transformations / Reversible Exchange forms."""
    delta = 0.0
    if team_def:
        ki_orb = int(team_def.get("ki_with_orb_bonus", 0) or 0)
        if ki_orb >= 3:
            ki_pts = round(min(6.0, ki_orb * 0.55), 1)
            delta += ki_pts
            counter_points.append(
                f"Orb Ki Burst: +{ki_orb} Ki with >=1 Ki Sphere obtained guarantees 18-24 Ki threshold (+{ki_pts})"
            )
        if team_def.get("grants_additional_sa", False):
            delta += 4.0
            counter_points.append(
                "Team/Orb Milestone: unlocks guaranteed Additional Super Attack (+4.0)"
            )
        sup_pct = int(team_def.get("ally_support_pct", 0) or 0)
        if sup_pct >= 20:
            sup_pts = round(min(8.0, sup_pct * 0.16), 1)
            delta += sup_pts
            counter_points.append(
                f"Team/Orb Support Milestone: unlocks +{sup_pct}% allies' ATK & DEF support (+{sup_pts})"
            )

    if not card.transformations:
        return delta

    rev_unlock_turn = (
        resolve_exchange_unlock_turn(card, prof, selected_team)
        if prof.has_reversible_exchange
        else 99
    )
    for form in card.transformations:
        pt = form.passive_tags
        f_tdef = (
            evaluate_form_team_defense(form, card, selected_team)
            if (selected_team and (pt.team_conditional_buffs or prof.has_reversible_exchange))
            else {}
        )
        eff_guard = bool(
            f_tdef.get("guard", False)
            or pt.pre_hit_guard
            or pt.is_guard_unconditional
            or (pt.has_guard and not pt.has_orb_conditional_guard and not pt.team_conditional_buffs)
        )
        eff_dr = max(int(pt.dr_base_percent), int(f_tdef.get("dr", 0) or 0))
        eff_dodge = max(int(pt.dodge_chance_percent), int(f_tdef.get("dodge", 0) or 0))
        eff_sup = int(f_tdef.get("ally_support_pct", 0) or 0)
        eff_ki_orb = int(f_tdef.get("ki_with_orb_bonus", 0) or 0)
        eff_turn = rev_unlock_turn if prof.has_reversible_exchange else int(form.min_turn)

        if prof.has_reversible_exchange and f_tdef and (eff_dr >= 40 or eff_dodge >= 70):
            r_score = (10.0 if eff_guard else 0.0) + (12.0 if eff_dr >= 40 else 0.0)
            if eff_dodge >= 70:
                r_score += 8.0
            if eff_sup >= 20:
                r_score += min(8.0, eff_sup * 0.15)
            if eff_ki_orb >= 3:
                r_score += min(4.0, eff_ki_orb * 0.4)
            weight = 0.75 if eff_turn <= 1 else (0.55 if eff_turn <= 3 else 0.45)
            pts = round(r_score * weight, 1)
            delta += pts
            counter_points.append(
                f"Reversible Exchange '{form.form_name}' (Turn {eff_turn}+) activates team kit ({eff_dr}% DR"
                f"{', Guard' if eff_guard else ''}"
                f"{f', {eff_dodge}% Dodge' if eff_dodge >= 50 else ''}"
                f"{f', +{eff_sup}% Support' if eff_sup >= 20 else ''}) (+{pts} pts)"
            )
            continue

        if form.min_turn >= 4:
            t_score = 0.0
            if eff_guard:
                t_score += 10.0
            if eff_dr >= 40:
                t_score += 10.0
            if pt.has_revive or pt.has_taunt:
                t_score += 12.0
            if form.sa_tags.stacks_def:
                t_score += 8.0
            if ctx is not None:
                target_phases = ctx.phases[1:] if ctx.num_phases >= 3 else ctx.phases
                if any(
                    not ps.is_rainbow and check_type_matchup(form.element, ps.element) > 0
                    for ps in target_phases
                ):
                    t_score += 12.0
            delta += t_score * 0.5
            counter_points.append(
                f"Transformation '{form.form_name}' (Turn {form.min_turn}+) adds late-game power (+{t_score * 0.5:.1f} pts)"
            )
        elif form.min_turn > 1:
            t_score = (6.0 if eff_guard else 0.0) + (6.0 if eff_dr >= 40 else 0.0)
            if ctx is not None:
                target_phases = ctx.phases[:2] if ctx.num_phases >= 2 else ctx.phases
                if any(
                    not ps.is_rainbow and check_type_matchup(form.element, ps.element) > 0
                    for ps in target_phases
                ):
                    t_score += 8.0
            delta += t_score * 0.3
    return delta


__all__ = [
    "evaluate_form_team_defense",
    "score_aoe_gimmick",
    "score_cancels_dodge",
    "score_card_structured_mechanics",
    "score_enemy_conditional_gimmick",
    "score_long_event_expiration",
    "score_multi_battle_gimmick",
    "score_multi_enemy_and_rainbow",
    "score_phase_matchups",
    "score_slot_lock_gimmick",
    "score_team_and_transformation_synergy",
]
