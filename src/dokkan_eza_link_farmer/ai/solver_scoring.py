"""Candidate defensive simulation, boss gimmick scoring, and per-card evaluation engine."""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

from dokkan_eza_link_farmer.ai.card_heuristics import (
    evaluate_kit_power,
    get_effective_potential_percent,
    is_covered_by_leader,
    is_slot1_viable,
    resolve_phase_timed_defenses,
)
from dokkan_eza_link_farmer.ai.damage_engine import calculate_damage_taken, check_type_matchup
from dokkan_eza_link_farmer.ai.passive_parser import (
    calculate_team_conditional_defense,
    get_defense_profile,
)
from dokkan_eza_link_farmer.ai.solver_gimmicks import (
    PhaseSnapshot,
    SolveEvalCache,
    StageContext,
    build_stage_context,
    evaluate_boss_gimmicks,
    get_base_form_name,
    get_phase_matchup_and_class,
    resolve_enemy_cond,
)
from dokkan_eza_link_farmer.ai.stats_engine import (
    StructuredDefenseProfile,
    compute_defense_profile,
)

if TYPE_CHECKING:
    from dokkan_eza_link_farmer.ai.boss_models import BossStage
    from dokkan_eza_link_farmer.ai.card_models import DefenseProfile, DokkanCard

SAME_NAME_BASE_PENALTY: float = 25.0
MIN_SLOT1_REQUIRED: int = 2
MIN_LEADER_BOOST_PCT: float = 170.0


@dataclass(slots=True)
class CandidateEvaluation:
    """Detailed score and tactical rationale for a candidate sub unit."""

    card: DokkanCard
    score: float
    lead_boost_pct: float
    base_slot1_viable: bool
    counter_points: list[str] = field(default_factory=list)
    penalty_points: list[str] = field(default_factory=list)
    shared_links_with_core: list[str] = field(default_factory=list)
    estimated_damage_taken: int | None = None
    guard_type: str = "none"  # "passive_guard", "natural_guard", or "none"
    defensive_tier: str = ""
    worst_phase_index: int | None = None
    est_sot_def: int | None = None
    worst_normal_damage: int | None = None

    @property
    def reasoning(self) -> str:
        """Synthesizes human-readable strengths or tactical rationale."""
        if self.counter_points:
            return "; ".join(self.counter_points)
        if self.base_slot1_viable:
            return "Slot 1 Tank viable"
        return ", ".join(self.card.categories[:3]) if self.card.categories else ""


def _try_structured_profile(card: DokkanCard, lead_pct: float) -> StructuredDefenseProfile | None:
    """Best-effort lookup of 55% HiPo / Link Lv.10 structured defense profile."""
    cid = int(getattr(card, "id", 0) or 0)
    if cid <= 0:
        return None
    try:
        prof = compute_defense_profile(cid, lead_pct=lead_pct, cache_only=True)
    except Exception:
        return None
    return prof if prof.base_def_55 > 0 else None


def estimate_sot_defense(
    card: DokkanCard,
    lead_pct: float = 170.0,
    def_mech: dict[str, Any] | None = None,
    prof: DefenseProfile | None = None,
) -> int:
    """Estimates Start-of-Turn (pre-SA) DEF from rarity, EZA/SEZA, HiPo %, lead %, and SOT DEF%."""
    raw_def = int(card.defense or 0)
    if raw_def >= 50_000:
        return raw_def

    if def_mech is None:
        struct_prof = _try_structured_profile(card, lead_pct)
        if struct_prof is not None and struct_prof.pre_attack_def > 0:
            return int(struct_prof.pre_attack_def)

    if raw_def > 0:
        base_def = raw_def
    else:
        eff_pot = get_effective_potential_percent(card)
        is_lr = card.rarity >= 5
        is_eza = bool(card.is_eza or card.has_eza)
        is_seza = bool(card.is_seza)
        if is_lr:
            raw_base = 12_200 if is_seza else (11_800 if is_eza else 11_300)
            hipo_def = (
                int((eff_pot / 55.0) * 2_000)
                if eff_pot <= 55
                else int(2_000 + ((eff_pot - 55.0) / 45.0) * 2_800)
            )
        else:
            raw_base = 9_000 if is_seza else (8_200 if is_eza else 7_200)
            hipo_def = (
                int((eff_pot / 55.0) * 1_800)
                if eff_pot <= 55
                else int(1_800 + ((eff_pot - 55.0) / 45.0) * 2_200)
            )
        base_def = raw_base + hipo_def

    profile = prof if prof is not None else get_defense_profile(card)
    lead_mult = 1.0 + 2.0 * (max(float(lead_pct), 0.0) / 100.0)
    sot_pct = float(def_mech.get("sot_def_pct", 0) or 0) if def_mech else float(profile.sot_def_pct)
    if sot_pct <= 0:
        has_on_hit = bool(
            profile.has_on_hit_defense
            or profile.has_on_hit_def
            or (def_mech is not None and def_mech.get("has_on_hit_def", False))
        )
        sot_pct = 60.0 if has_on_hit else 120.0

    return int(base_def * lead_mult * (1.0 + sot_pct / 100.0))


def _simulate_damage_across_phases(
    card: DokkanCard,
    prof: DefenseProfile,
    ctx: StageContext | None,
    est_sot_def: int,
    base_s1: bool,
    enemy_cond_matched: bool,
) -> tuple[int, int | None, int, bool, int, int, int, int | None, int, bool, int, bool, int]:
    has_passive_txt = bool((card.passive_skill or "").strip())
    if has_passive_txt:
        base_pre_hit_dr = prof.pre_hit_dr
        base_pass_guard = prof.pre_hit_guard or (
            prof.has_guard and prof.is_guard_unconditional and not prof.has_domain_only_guard
        )
    else:
        bt = (
            card.base_form.passive_tags
            if (card.base_form and card.base_form.passive_tags)
            else None
        )
        base_pre_hit_dr = int(
            prof.pre_hit_dr
            or (bt.permanent_dr_percent or bt.dr_base_percent if bt else 0)
            or prof.max_dr
        )
        base_pass_guard = bool(
            prof.pre_hit_guard
            or (prof.has_guard and prof.is_guard_unconditional and not prof.has_domain_only_guard)
            or (bt.has_guard and bt.is_guard_unconditional if bt else False)
        )

    if prof.has_on_hit_guard:
        base_pass_guard = False
    if prof.has_on_hit_dr and prof.pre_hit_dr == 0:
        base_pre_hit_dr = 0
    if prof.has_slot_1_only_guard and not base_s1:
        base_pass_guard = False
    if prof.has_slot_1_only_dr and not base_s1:
        base_pre_hit_dr = 0

    pre_hit_dr = base_pre_hit_dr
    has_pass_guard = base_pass_guard
    if enemy_cond_matched:
        pre_hit_dr = max(pre_hit_dr, prof.enemy_conditional_dr)
        if prof.enemy_conditional_guard:
            has_pass_guard = True

    best_trans = None
    if (
        ctx is not None
        and ctx.num_phases >= 3
        and card.transformations
        and not prof.has_reversible_exchange
    ):
        best_trans = max(
            card.transformations,
            key=lambda t: (
                (1 if t.passive_tags.has_guard else 0) * 100 + t.passive_tags.permanent_dr_percent
            ),
        )
        if 1 < best_trans.min_turn <= 4 and base_s1:
            if best_trans.passive_tags.has_guard:
                has_pass_guard = True
            pre_hit_dr = max(pre_hit_dr, best_trans.passive_tags.permanent_dr_percent)

    worst_sa_dmg = worst_sa_bench = worst_sa_matchup = worst_norm_dmg = final_matchup = 0
    worst_sa_phase: int | None = None
    worst_norm_phase: int | None = None
    worst_sa_guard, worst_sa_dr, worst_norm_dr = has_pass_guard, pre_hit_dr, pre_hit_dr
    masked_nat_vuln = False

    if ctx is not None:
        final_ps = ctx.phases[-1]
        is_final_present = not final_ps.is_rainbow
        final_matchup, _ = get_phase_matchup_and_class(
            card.element, card.card_class, final_ps.phase
        )
        for p_idx, ps in enumerate(ctx.phases):
            active_elem, trans_guard, trans_dr = card.element, False, 0
            if best_trans is not None and p_idx >= 1 and 1 < best_trans.min_turn <= 4 and base_s1:
                trans_guard = bool(best_trans.passive_tags.has_guard)
                trans_dr = int(best_trans.passive_tags.permanent_dr_percent)
                if best_trans.element:
                    active_elem = best_trans.element
                    if ps.is_final and is_final_present:
                        final_matchup, _ = get_phase_matchup_and_class(
                            active_elem, card.card_class, final_ps.phase
                        )

            p_dr, p_guard, p_dodge = resolve_phase_timed_defenses(
                card=card,
                def_mech_or_profile=prof,
                phase=ps.phase,
                p_idx=p_idx,
                num_phases=ctx.num_phases,
                base_dr=max(base_pre_hit_dr, trans_dr),
                base_guard=base_pass_guard or trans_guard,
                base_dodge=prof.dodge_chance_percent,
                has_enemy_cond=prof.has_enemy_conditional_defense,
            )
            p_matchup, p_s_vs_e = get_phase_matchup_and_class(
                active_elem, card.card_class, ps.phase
            )
            if ps.sa_atk > 0:
                p_sa_dmg = calculate_damage_taken(
                    enemy_atk=ps.sa_atk,
                    type_matchup=p_matchup,
                    has_passive_guard=p_guard,
                    dr_pct=p_dr,
                    def_stat=est_sot_def,
                    is_super_vs_extreme=p_s_vs_e,
                )
                if not p_guard and p_matchup <= 0 and p_sa_dmg >= 1_000_000:
                    masked_nat_vuln = True
                if worst_sa_phase is None or p_sa_dmg >= worst_sa_dmg:
                    worst_sa_dmg = p_sa_dmg
                    worst_sa_phase = ps.phase_num
                    worst_sa_bench = ps.sa_atk
                    worst_sa_guard = p_guard
                    worst_sa_dr = p_dr
                    worst_sa_matchup = p_matchup
            if ctx.max_stage_sa >= 1_800_000 and ps.normal_atk > 0 and p_dr <= 55 and p_dodge < 70:
                p_norm_dmg = calculate_damage_taken(
                    enemy_atk=ps.normal_atk,
                    type_matchup=p_matchup,
                    has_passive_guard=p_guard,
                    dr_pct=p_dr,
                    def_stat=est_sot_def,
                    is_super_vs_extreme=p_s_vs_e,
                )
                if p_norm_dmg >= worst_norm_dmg:
                    worst_norm_dmg = p_norm_dmg
                    worst_norm_phase = ps.phase_num
                    worst_norm_dr = p_dr

    return (
        worst_sa_dmg,
        worst_sa_phase,
        worst_sa_bench,
        worst_sa_guard,
        worst_sa_dr,
        worst_sa_matchup,
        worst_norm_dmg,
        worst_norm_phase,
        worst_norm_dr,
        masked_nat_vuln,
        final_matchup,
        has_pass_guard,
        pre_hit_dr,
    )


def _clone_evaluation(ev: CandidateEvaluation) -> CandidateEvaluation:
    """Returns a shallow copy of a cached CandidateEvaluation safe for caller mutation."""
    return CandidateEvaluation(
        card=ev.card,
        score=ev.score,
        lead_boost_pct=ev.lead_boost_pct,
        base_slot1_viable=ev.base_slot1_viable,
        counter_points=list(ev.counter_points),
        penalty_points=list(ev.penalty_points),
        shared_links_with_core=list(ev.shared_links_with_core),
        estimated_damage_taken=ev.estimated_damage_taken,
        guard_type=ev.guard_type,
        defensive_tier=ev.defensive_tier,
        worst_phase_index=ev.worst_phase_index,
        est_sot_def=ev.est_sot_def,
        worst_normal_damage=ev.worst_normal_damage,
    )


def evaluate_card(
    card: DokkanCard,
    leader: DokkanCard,
    boss_stage: BossStage | None = None,
    selected_team: list[DokkanCard] | None = None,
    *,
    stage_ctx: StageContext | None = None,
    eval_cache: SolveEvalCache | None = None,
) -> CandidateEvaluation:
    """Computes full mathematical fitness score for a candidate sub-unit under a leader."""
    prof = get_defense_profile(card)
    ctx = stage_ctx if stage_ctx is not None else build_stage_context(boss_stage)

    if eval_cache is not None and not (selected_team and prof.team_conditional_buffs):
        pair_key = (id(card), id(leader))
        cached_base: CandidateEvaluation | None = eval_cache.base_eval_by_pair.get(pair_key)
        if cached_base is None and selected_team:
            cached_base = evaluate_card(
                card,
                leader,
                boss_stage,
                selected_team=None,
                stage_ctx=ctx,
                eval_cache=eval_cache,
            )
        if cached_base is not None:
            cloned = _clone_evaluation(cached_base)
            if selected_team and cloned.lead_boost_pct >= MIN_LEADER_BOOST_PCT:
                cand_base = eval_cache.base_name(card)
                for member in selected_team:
                    if member.id != card.id and cand_base == eval_cache.base_name(member):
                        cloned.score = round(cloned.score - SAME_NAME_BASE_PENALTY, 2)
                        cloned.penalty_points.append(
                            f"Same-Name Base Form Penalty: shares base form '{cand_base}' with {member.name}"
                        )
                        break
            return cloned

    if (
        not leader.leader_spec
        or not leader.leader_spec.main_category_ids
        or leader.leader_spec.base_boost_pct < MIN_LEADER_BOOST_PCT
        or not card.category_ids
    ):
        s1_fail = (
            eval_cache.base_slot1(card, boss_stage)
            if eval_cache
            else is_slot1_viable(card, boss_stage)
        )
        return CandidateEvaluation(
            card=card,
            score=-1000.0,
            lead_boost_pct=0.0,
            base_slot1_viable=s1_fail,
            penalty_points=["Insufficient Leader Coverage (< 170% or un-enriched leader/card)"],
        )

    main_cats = set(leader.leader_spec.main_category_ids)
    if not bool(set(card.category_ids) & main_cats):
        s1_fail = (
            eval_cache.base_slot1(card, boss_stage)
            if eval_cache
            else is_slot1_viable(card, boss_stage)
        )
        return CandidateEvaluation(
            card=card,
            score=-1000.0,
            lead_boost_pct=0.0,
            base_slot1_viable=s1_fail,
            penalty_points=["Zero shared categories with Leader main categories"],
        )

    is_cov, lead_pct, _ = is_covered_by_leader(card, leader)
    if not is_cov or lead_pct < MIN_LEADER_BOOST_PCT:
        s1_fail = (
            eval_cache.base_slot1(card, boss_stage)
            if eval_cache
            else is_slot1_viable(card, boss_stage)
        )
        return CandidateEvaluation(
            card=card,
            score=-1000.0,
            lead_boost_pct=lead_pct,
            base_slot1_viable=s1_fail,
            penalty_points=[
                f"Insufficient Leader Coverage ({lead_pct}% < {MIN_LEADER_BOOST_PCT}%)"
            ],
        )

    score = 0.0
    counter_points: list[str] = []
    penalty_points: list[str] = []

    if lead_pct >= 200.0:
        score += 32.0
        counter_points.append(f"Full 200% Leader Boost ({lead_pct}%)")
    elif lead_pct >= 170.0:
        score += 24.0
        counter_points.append(f"170% Base Leader Boost ({lead_pct}%)")
    elif lead_pct >= 150.0:
        score += 12.0
        counter_points.append(f"150% Sub-Leader Boost ({lead_pct}%)")

    team_def: dict[str, Any] = (
        calculate_team_conditional_defense(card, selected_team)
        if (selected_team and prof.team_conditional_buffs)
        else {}
    )
    bypasses_orbs = bool(team_def.get("bypasses_orb_requirement", False))

    if eval_cache is not None and not (selected_team and prof.team_conditional_buffs):
        base_s1 = eval_cache.base_slot1(card, boss_stage)
    else:
        base_s1 = is_slot1_viable(
            card,
            boss_stage,
            team=selected_team,
            team_def_override=team_def if selected_team else {},
        )

    if base_s1:
        score += 28.0
        counter_points.append("Base Form is Slot 1 viable (guaranteed survival Turns 1-3)")
    elif prof.has_on_hit_defense:
        penalty_points.append(
            "On-hit defense (guard/DR/DEF requires receiving attacks first) - Vulnerable to Turn 1 Super Attack in Slot 1 (must be placed in Slot 2)"
        )
        counter_points.append(
            "Optimal Slot 2 Partner: launches Super Attack first (triggering post-SA DEF / stacks), then safely absorbs incoming hits for on-hit build-up"
        )
        score += 8.0

    if prof.has_slot_1_only_guard or prof.has_slot_1_only_dr:
        score -= 10.0
        penalty_points.append(
            "Slot-1 Restricted Defense: Guard/DR activates exclusively as 1st attacker in a turn; defense is completely disabled (0% guard / 0% DR) in Slot 2 or Slot 3 (-10.0)"
        )
    if prof.has_slot_2_3_guard:
        penalty_points.append(
            "Slot 2/3 Restricted Guard: Guard activates exclusively as 2nd or 3rd attacker in a turn; DO NOT PLACE IN SLOT 1 (Fatal Slot 1 Trap)"
        )
        counter_points.append(
            "Slot 2 Anchor Specialist: Guaranteed Guard when attacking 2nd/3rd, safely protected from pre-attack Slot 1 Super Attacks"
        )
    if prof.has_pre_attack_only_dr:
        pre_at_dr = prof.pre_attack_dr or 50
        ki_req = prof.pre_attack_ki_req
        score -= 20.0
        ki_note = f" (requires {ki_req}+ Ki)" if ki_req else ""
        penalty_points.append(
            f"Pre-Attack Only DR: Damage reduction ({pre_at_dr}%){ki_note} ceases immediately after attacking (0% DR post-attack). Highly vulnerable to post-attack boss hits (-20.0)"
        )
        if ki_req and ki_req >= 18:
            score -= 10.0
            penalty_points.append(
                f"Ki-Restricted Pre-Attack Defense: Requires {ki_req}+ Ki before attack to activate DR (-10.0)"
            )

    if (
        prof.has_orb_conditional_defense
        and not bypasses_orbs
        and not prof.pre_hit_guard
        and prof.pre_hit_dr < 50
    ):
        penalty_points.append(
            "Ki Sphere Conditional Defense: DR/Guard/Dodge requires Ki Spheres; INACTIVE pre-attack in Slot 1 before collecting spheres (Slot 2/3 recommended)"
        )
        counter_points.append(
            "Slot 2/3 Specialist: Collects Ki Spheres before taking hits to activate orb-conditional DR/Guard/Dodge"
        )
    elif bypasses_orbs:
        counter_points.append(
            f"Team Composition Milestone: Full defensive kit activated via {team_def.get('dr', 0)}% DR + Guard (no Ki Spheres required!)"
        )
        score += 15.0

    if prof.has_rainbow_orb_changing:
        counter_points.append(
            "Rainbow Ki Sphere Changer: Provides consistent rainbow orbs, activating orb-conditional passives and Ki synergy across the team (+6.0)"
        )
        score += 6.0
    elif prof.has_orb_changing:
        counter_points.append(
            "Ki Sphere Changer: Improves Ki consistency and orb access for team members (+3.0)"
        )
        score += 3.0

    if leader.base_form and leader.base_form.passive_tags:
        for lb in leader.base_form.passive_tags.team_conditional_buffs:
            if not lb.req_class:
                continue
            if lb.req_class == "Extreme" and card.is_extreme:
                score += 15.0
                counter_points.append(
                    f"Leader Synergy: Extreme Class ally activates {leader.name}'s defensive kit (+15.0)"
                )
                break
            if lb.req_class == "Super" and card.is_super:
                score += 15.0
                counter_points.append(
                    f"Leader Synergy: Super Class ally activates {leader.name}'s defensive kit (+15.0)"
                )
                break

    kit_power = (
        eval_cache.kit_power(card) if eval_cache is not None else evaluate_kit_power(card, True)[0]
    )
    score += kit_power * 0.4

    if prof.has_stacking_def or (card.base_form and card.base_form.sa_tags.stacks_def):
        score += 10.0
        counter_points.append(
            "Permanent DEF stacking on Super Attack provides late-game defense scaling"
        )
        if prof.has_on_hit_defense:
            score += 5.0
            counter_points.append(
                "Synergistic Slot 2 Stacker: Post-Super DEF stacking massively amplifies on-hit damage reduction/defense in Slot 2"
            )

    gimmick_delta, g_counters, g_penalties = evaluate_boss_gimmicks(
        card, boss_stage, stage_ctx=ctx, eval_cache=eval_cache
    )
    score += gimmick_delta
    counter_points.extend(g_counters)
    penalty_points.extend(g_penalties)

    if card.transformations:
        for form in card.transformations:
            if form.min_turn >= 4:
                t_score = 0.0
                pt = form.passive_tags
                if pt.has_guard:
                    t_score += 10.0
                if pt.dr_base_percent >= 40:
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
                score += t_score * 0.5
                counter_points.append(
                    f"Transformation '{form.form_name}' (Turn {form.min_turn}+) adds late-game power (+{t_score * 0.5:.1f} pts)"
                )
            elif form.min_turn > 1:
                t_score = (6.0 if form.passive_tags.has_guard else 0.0) + (
                    6.0 if form.passive_tags.dr_base_percent >= 40 else 0.0
                )
                if ctx is not None:
                    target_phases = ctx.phases[:2] if ctx.num_phases >= 2 else ctx.phases
                    if any(
                        not ps.is_rainbow and check_type_matchup(form.element, ps.element) > 0
                        for ps in target_phases
                    ):
                        t_score += 8.0
                score += t_score * 0.3

    cand_base = eval_cache.base_name(card) if eval_cache else get_base_form_name(card)
    if selected_team:
        for member in selected_team:
            if member.id != card.id:
                m_base = eval_cache.base_name(member) if eval_cache else get_base_form_name(member)
                if cand_base == m_base:
                    score -= SAME_NAME_BASE_PENALTY
                    penalty_points.append(
                        f"Same-Name Base Form Penalty: shares base form '{cand_base}' with {member.name}"
                    )
                    break

    lead_base = eval_cache.base_name(leader) if eval_cache else get_base_form_name(leader)
    if card.id != leader.id and cand_base != lead_base:
        c_links = eval_cache.links_set(card) if eval_cache else set(card.links)
        l_links = eval_cache.links_set(leader) if eval_cache else set(leader.links)
        shared_links = sorted(c_links & l_links)
        score += float(len(shared_links))
    else:
        shared_links = []

    if eval_cache is not None and (id(card), lead_pct) in eval_cache.sot_def_by_key:
        est_sot_def = eval_cache.sot_def_by_key[(id(card), lead_pct)]
    else:
        est_sot_def = estimate_sot_defense(card, lead_pct=lead_pct, prof=prof)
        if eval_cache is not None:
            eval_cache.sot_def_by_key[(id(card), lead_pct)] = est_sot_def

    enemy_matched = (
        resolve_enemy_cond(card, prof, ctx, eval_cache)[0]
        if (ctx is not None and prof.has_enemy_conditional_defense)
        else False
    )
    sim_cache_key = (id(card), lead_pct)
    cached_sim = eval_cache.phase_sim_by_key.get(sim_cache_key) if eval_cache is not None else None
    if cached_sim is None:
        cached_sim = _simulate_damage_across_phases(
            card, prof, ctx, est_sot_def, base_s1, enemy_matched
        )
        if eval_cache is not None:
            eval_cache.phase_sim_by_key[sim_cache_key] = cached_sim
    (
        sim_sa_dmg,
        worst_sa_phase,
        worst_sa_bench,
        worst_sa_guard,
        worst_sa_dr,
        worst_sa_matchup,
        worst_norm_dmg,
        worst_norm_phase,
        worst_norm_dr,
        masked_nat_vuln,
        final_matchup,
        has_pass_guard,
        pre_hit_dr,
    ) = cached_sim

    if enemy_matched and prof.enemy_conditional_guard:
        has_pass_guard = True
    struct_prof = _try_structured_profile(card, lead_pct)
    dodge_pct = prof.dodge_chance_percent
    post_attack_dr = prof.post_attack_dr_percent
    if struct_prof is not None:
        pre_hit_dr = round(struct_prof.pre_hit_dr)
        post_attack_dr = round(struct_prof.post_attack_dr)
        dodge_pct = round(struct_prof.dodge_chance)
        has_pass_guard = bool(struct_prof.pre_hit_guard)
        if pre_hit_dr >= 30:
            score += (pre_hit_dr - 20) * 0.4
        if post_attack_dr >= 40:
            score += (post_attack_dr - 30) * 0.25
        if post_attack_dr >= 50:
            score += 35.0

    if enemy_matched:
        pre_hit_dr = max(pre_hit_dr, prof.enemy_conditional_dr)

    if has_pass_guard:
        guard_type = "passive_guard"
    elif final_matchup > 0 and not masked_nat_vuln:
        guard_type = "natural_guard"
    else:
        guard_type = "none"

    phase_tag = f" [Phase {worst_sa_phase}]" if worst_sa_phase is not None else ""
    if worst_sa_bench > 0:
        if sim_sa_dmg >= 1_000_000:
            log_extra = 22.0 * math.log10(max(1.0, sim_sa_dmg / 1_000_000.0))
            ratio_extra = (
                20.0 * min(1.0, sim_sa_dmg / max(worst_sa_bench, 1))
                if worst_sa_bench >= 3_000_000
                else 0.0
            )
            sa_penalty = min(90.0, 40.0 + log_extra + ratio_extra)
            score -= sa_penalty
            penalty_points.append(
                f"Lethal SA Vulnerability: Takes simulated {sim_sa_dmg:,} damage from boss Super Attack{phase_tag} (instant oneshot / wipes total team HP) (-{sa_penalty:.1f})"
            )
            if (
                (worst_sa_guard or worst_sa_matchup > 0)
                and worst_sa_dr < 30
                and sim_sa_dmg >= 2_000_000
            ):
                naked_pen = 15.0 * (1.0 - (worst_sa_dr / 30.0))
                score -= naked_pen
                penalty_points.append(
                    f"Naked Guard Multi-Million Vulnerability: Guard with {worst_sa_dr}% DR still takes lethal {sim_sa_dmg:,} SA{phase_tag} (-{naked_pen:.1f})"
                )
        elif sim_sa_dmg >= 700_000:
            score -= 20.0
            penalty_points.append(
                f"Severe SA Vulnerability: Takes simulated {sim_sa_dmg:,} damage from boss Super Attack{phase_tag} (exceeds typical ~650k-700k team HP pool) (-20.0)"
            )
        elif sim_sa_dmg <= 250_000:
            score += 15.0
            counter_points.append(
                f"Defensive Wall: Takes only simulated {sim_sa_dmg:,} damage from boss Super Attack{phase_tag} (+15.0)"
            )

    if worst_norm_dmg >= 500_000 and worst_norm_phase is not None:
        # Evaluate floater survivability post-SA and after collecting orbs in Slot 2/3
        sa_mult = 2.0 if (prof.raises_def_on_sa or prof.has_stacking_def) else 1.25
        floater_def = int(est_sot_def * sa_mult)
        floater_dr = min(80, worst_norm_dr + (15 if prof.has_orb_conditional_defense else 0))
        raw_norm_pre_def = worst_norm_dmg + est_sot_def
        raw_atk_est = int(raw_norm_pre_def / max(0.2, 1.0 - worst_norm_dr / 100.0))
        floater_norm_dmg = max(0, int(raw_atk_est * (1.0 - floater_dr / 100.0)) - floater_def)
        if floater_norm_dmg >= 500_000:
            score -= 35.0
            penalty_points.append(
                f"Lethal Normal Attack Vulnerability: Naked {worst_norm_dr}% DR without Guard takes simulated {floater_norm_dmg:,} damage per normal hit in Phase {worst_norm_phase} from endgame boss (lethal even as floater) (-35.0)"
            )
    elif (
        has_pass_guard
        and worst_norm_dr < 30
        and worst_norm_dmg >= 180_000
        and worst_norm_phase is not None
    ):
        heavy_pen = 30.0 if (prof.has_on_hit_defense and est_sot_def < 180_000) else 20.0
        score -= heavy_pen
        penalty_points.append(
            f"Heavy Normal Vulnerability: Naked Guard ({worst_norm_dr}% DR) takes {worst_norm_dmg:,} per normal pre-SA in Phase {worst_norm_phase} (-{heavy_pen:.1f})"
        )

    if (
        boss_stage is not None
        and any(getattr(p, "cancels_dodge", False) for p in boss_stage.phases)
        and (prof.dodge_chance_percent > 0 or prof.enemy_conditional_dodge > 0)
        and est_sot_def < 160_000
        and pre_hit_dr == 0
        and post_attack_dr < 40
        and not has_pass_guard
        and sim_sa_dmg >= 2_000_000
    ):
        score -= 35.0
        penalty_points.append(
            "Low-DEF Dodge-Reliant Glass Cannon: neutralized dodge exposes <160k DEF to >=2M SA (-35.0)"
        )
    elif (
        stage_ctx is not None
        and stage_ctx.cancels_dodge_any
        and pre_hit_dr < 30
        and post_attack_dr < 40
        and not has_pass_guard
        and dodge_pct >= 50
    ):
        score -= 35.0
        penalty_points.append(
            "Cancels Dodge Exposure: dodge-reliant unit with <30% pre-DR & <40% post-DR (-35.0)"
        )

    if has_pass_guard and pre_hit_dr >= 30:
        def_tier = f"God Tank (Passive Guard + {pre_hit_dr}% DR)"
    elif pre_hit_dr >= 50:
        def_tier = f"Heavy DR Tank ({pre_hit_dr}% DR)"
    elif has_pass_guard:
        def_tier = "Naked Guard Tank (Guard without DR)"
    elif post_attack_dr >= 50:
        def_tier = f"Post-SA DR Tank ({post_attack_dr}% post-SA DR)"
    elif dodge_pct >= 70:
        def_tier = f"High Dodge Specialist ({dodge_pct}%)"
    else:
        def_tier = "Standard / Offensive Unit"

    result = CandidateEvaluation(
        card=card,
        score=round(score, 2),
        lead_boost_pct=lead_pct,
        base_slot1_viable=base_s1,
        counter_points=counter_points,
        penalty_points=penalty_points,
        shared_links_with_core=shared_links,
        estimated_damage_taken=sim_sa_dmg,
        guard_type=guard_type,
        defensive_tier=def_tier,
        worst_phase_index=worst_sa_phase,
        est_sot_def=est_sot_def,
        worst_normal_damage=worst_norm_dmg if worst_norm_dmg > 0 else None,
    )
    if eval_cache is not None and not selected_team:
        eval_cache.base_eval_by_pair[(id(card), id(leader))] = _clone_evaluation(result)
    return result


__all__ = [
    "MIN_LEADER_BOOST_PCT",
    "MIN_SLOT1_REQUIRED",
    "SAME_NAME_BASE_PENALTY",
    "CandidateEvaluation",
    "PhaseSnapshot",
    "SolveEvalCache",
    "StageContext",
    "build_stage_context",
    "estimate_sot_defense",
    "evaluate_boss_gimmicks",
    "evaluate_card",
    "get_base_form_name",
    "get_phase_matchup_and_class",
]
