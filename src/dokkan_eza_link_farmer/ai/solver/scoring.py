"""Candidate defensive simulation, boss gimmick scoring, and per-card evaluation engine."""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

from dokkan_eza_link_farmer.ai.combat.card_heuristics import (
    evaluate_kit_power,
    get_effective_potential_percent,
    is_covered_by_leader,
    is_slot1_viable,
)
from dokkan_eza_link_farmer.ai.combat.damage_engine import (
    calculate_damage_taken,
    check_type_matchup,
)
from dokkan_eza_link_farmer.ai.combat.defense_profile import resolve_exchange_unlock_turn
from dokkan_eza_link_farmer.ai.combat.stats_engine import (
    StructuredCardMechanics,
    StructuredDefenseProfile,
    compute_card_mechanics,
    compute_defense_profile,
    compute_multi_form_profiles,
)
from dokkan_eza_link_farmer.ai.parsers.card_mechanics_parser import score_structured_mechanics
from dokkan_eza_link_farmer.ai.parsers.passive_parser import (
    calculate_team_conditional_defense,
    get_defense_profile,
)
from dokkan_eza_link_farmer.ai.solver.damage_sim import (
    simulate_damage_across_phases as _simulate_damage_across_phases,
)
from dokkan_eza_link_farmer.ai.solver.gimmicks import (
    PhaseSnapshot,
    SolveEvalCache,
    StageContext,
    build_stage_context,
    classify_defensive_tier,
    evaluate_boss_gimmicks,
    get_base_form_name,
    get_phase_matchup_and_class,
    resolve_enemy_cond,
)

if TYPE_CHECKING:
    from dokkan_eza_link_farmer.ai.models.boss_models import BossStage
    from dokkan_eza_link_farmer.ai.models.card_models import DefenseProfile, DokkanCard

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
    counter_points: list[str] = field(default_factory=list[str])
    penalty_points: list[str] = field(default_factory=list[str])
    shared_links_with_core: list[str] = field(default_factory=list[str])
    estimated_damage_taken: int | None = None
    guard_type: str = "none"  # "passive_guard", "natural_guard", or "none"
    defensive_tier: str = ""
    worst_phase_index: int | None = None
    est_sot_def: int | None = None
    est_post_sa_def: int | None = None
    estimated_post_sa_damage: int | None = None
    worst_normal_damage: int | None = None
    lead_boost_l: float = 0.0
    lead_boost_f: float = 0.0

    @property
    def reasoning(self) -> str:
        """Synthesizes human-readable strengths or tactical rationale."""
        if self.counter_points:
            return "; ".join(self.counter_points)
        if self.base_slot1_viable:
            return "Slot 1 Tank viable"
        return ", ".join(self.card.categories[:3]) if self.card.categories else ""


def compute_combined_lead_boost(
    card: DokkanCard,
    leader: DokkanCard,
    friend_leader: DokkanCard | None = None,
    *,
    eval_cache: SolveEvalCache | None = None,
) -> tuple[float, float, float]:
    """Return (boost_L, boost_F, avg_lead_pct) for a card under (leader, friend_leader)."""
    eff_friend = friend_leader if friend_leader is not None else leader
    if eval_cache is not None:
        l_key = (id(card), id(leader))
        boost_l_cached = eval_cache.lead_boost_by_pair.get(l_key)
        if boost_l_cached is None:
            c_cats = set(card.category_ids or [])
            l_main: set[int] = (
                set(leader.leader_spec.main_category_ids) if leader.leader_spec else set()
            )
            if c_cats & l_main:
                cov_l, pct_l, _ = is_covered_by_leader(card, leader)
                boost_l_cached = float(pct_l) if cov_l else 0.0
            else:
                boost_l_cached = 0.0
            eval_cache.lead_boost_by_pair[l_key] = boost_l_cached
        boost_l = boost_l_cached
        if eff_friend is leader:
            boost_f = boost_l
        else:
            f_key = (id(card), id(eff_friend))
            boost_f_cached = eval_cache.lead_boost_by_pair.get(f_key)
            if boost_f_cached is None:
                c_cats = set(card.category_ids or [])
                f_main: set[int] = (
                    set(eff_friend.leader_spec.main_category_ids)
                    if eff_friend.leader_spec
                    else set()
                )
                if c_cats & f_main:
                    cov_f, pct_f, _ = is_covered_by_leader(card, eff_friend)
                    boost_f_cached = float(pct_f) if cov_f else 0.0
                else:
                    boost_f_cached = 0.0
                eval_cache.lead_boost_by_pair[f_key] = boost_f_cached
            boost_f = boost_f_cached
        return boost_l, boost_f, (boost_l + boost_f) / 2.0

    c_cats = set(card.category_ids or [])
    l_main: set[int] = set(leader.leader_spec.main_category_ids) if leader.leader_spec else set()
    cov_l, pct_l, _ = is_covered_by_leader(card, leader)
    boost_l = float(pct_l) if (cov_l and (c_cats & l_main)) else 0.0
    if eff_friend is leader:
        boost_f = boost_l
    else:
        f_main: set[int] = (
            set(eff_friend.leader_spec.main_category_ids) if eff_friend.leader_spec else set()
        )
        cov_f, pct_f, _ = is_covered_by_leader(card, eff_friend)
        boost_f = float(pct_f) if (cov_f and (c_cats & f_main)) else 0.0
    return boost_l, boost_f, (boost_l + boost_f) / 2.0


def has_sufficient_combined_lead(boost_l: float, boost_f: float) -> bool:
    """Return True iff min(boost_L, boost_F) >= 150% and (boost_L + boost_F) >= 340%."""
    return min(boost_l, boost_f) >= 150.0 and (boost_l + boost_f) >= 340.0


def _try_structured_profile(card: DokkanCard, lead_pct: float) -> StructuredDefenseProfile | None:
    """Best-effort lookup of 55% HiPo / Link Lv.10 structured defense profile."""
    cid = int(getattr(card, "id", 0) or 0)
    if cid <= 0:
        return None
    try:
        prof = compute_defense_profile(cid, lead_pct=lead_pct, cache_only=True)
    except (OSError, ValueError, TypeError, KeyError, AttributeError):
        return None
    return prof if prof.base_def_55 > 0 else None


def _try_card_mechanics(card: DokkanCard) -> StructuredCardMechanics | None:
    """Best-effort lookup of cached structured Active Skill, Domain, Standby, and transform IDs."""
    cid = int(getattr(card, "id", 0) or 0)
    if cid <= 0:
        return None
    try:
        return compute_card_mechanics(cid, cache_only=True)
    except (OSError, ValueError, TypeError, KeyError, AttributeError):
        return None


def _try_multi_form_profiles(
    card: DokkanCard,
    lead_pct: float,
    card_mech: StructuredCardMechanics | None,
) -> dict[int, StructuredDefenseProfile]:
    """Best-effort lookup of 55% profiles for all transformed/standby/exchange forms."""
    cid = int(getattr(card, "id", 0) or 0)
    if cid <= 0:
        return {}
    tids = [int(t.form_id) for t in (card.transformations or ()) if int(t.form_id or 0) > 0]
    if not tids and card_mech is not None:
        tids = list(card_mech.transformation_ids)
    if not tids:
        return {}
    try:
        return compute_multi_form_profiles(
            cid, lead_pct=lead_pct, transformation_ids=tids, cache_only=True
        )
    except (OSError, ValueError, TypeError, KeyError, AttributeError):
        return {}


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
        est_post_sa_def=ev.est_post_sa_def,
        estimated_post_sa_damage=ev.estimated_post_sa_damage,
        worst_normal_damage=ev.worst_normal_damage,
        lead_boost_l=ev.lead_boost_l,
        lead_boost_f=ev.lead_boost_f,
    )


def _apply_leader_deltas(
    ev: CandidateEvaluation,
    card: DokkanCard,
    leader: DokkanCard,
    boost_l: float,
    boost_f: float,
    eval_cache: SolveEvalCache | None,
) -> CandidateEvaluation:
    """Applies leader-specific class synergy and shared-link deltas onto a base evaluation."""
    delta = 0.0
    if leader.base_form and leader.base_form.passive_tags:
        for lb in leader.base_form.passive_tags.team_conditional_buffs:
            if not lb.req_class:
                continue
            if lb.req_class == "Extreme" and card.is_extreme:
                delta += 15.0
                ev.counter_points.append(
                    f"Leader Synergy: Extreme Class ally activates {leader.name}'s defensive kit (+15.0)"
                )
                break
            if lb.req_class == "Super" and card.is_super:
                delta += 15.0
                ev.counter_points.append(
                    f"Leader Synergy: Super Class ally activates {leader.name}'s defensive kit (+15.0)"
                )
                break

    cand_base = eval_cache.base_name(card) if eval_cache else get_base_form_name(card)
    lead_base = eval_cache.base_name(leader) if eval_cache else get_base_form_name(leader)
    if card.id != leader.id and cand_base != lead_base:
        c_links = eval_cache.links_set(card) if eval_cache else set(card.links)
        l_links = eval_cache.links_set(leader) if eval_cache else set(leader.links)
        shared_links = sorted(c_links & l_links)
        delta += float(len(shared_links))
    else:
        shared_links = []

    ev.shared_links_with_core = shared_links
    ev.lead_boost_l = boost_l
    ev.lead_boost_f = boost_f
    ev.score = round(ev.score + delta, 2)
    return ev


def _score_slot_and_kit_components(
    card: DokkanCard,
    prof: Any,
    lead_pct: float,
    base_s1: bool,
    team_def: dict[str, Any],
    boss_stage: BossStage | None,
    ctx: StageContext | None,
    eval_cache: SolveEvalCache | None,
    counter_points: list[str],
    penalty_points: list[str],
) -> float:
    """Scores leader boost, slot restrictions, orb/kit/stacking, gimmicks, and transformations."""
    score = 0.0
    if lead_pct >= 200.0:
        score += 32.0
        counter_points.append(f"Full 200% Leader Boost ({lead_pct}%)")
    elif lead_pct >= 170.0:
        score += 24.0
        counter_points.append(f"170% Base Leader Boost ({lead_pct}%)")
    elif lead_pct >= 150.0:
        score += 12.0
        counter_points.append(f"150% Sub-Leader Boost ({lead_pct}%)")

    bypasses_orbs = bool(team_def.get("bypasses_orb_requirement", False))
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

    return score


def _score_structured_mechanics_component(
    card: DokkanCard,
    prof: Any,
    lead_cls: str,
    selected_team: list[DokkanCard] | None,
    card_mech: Any,
    form_profiles: dict[int, Any],
    counter_points: list[str],
    penalty_points: list[str],
) -> float:
    """Scores structured active/domain/standby mechanics when available."""
    if card_mech is None:
        return 0.0
    has_act = bool((card.active_skill_name or card.active_skill_effect or "").strip())
    has_stb = bool((card.standby_skill_name or card.standby_skill_effect or "").strip())
    has_dom = bool(prof.has_domain or has_act)
    has_dom_conflict = bool(
        has_dom
        and card_mech.domain is not None
        and selected_team
        and any(
            m.id != card.id
            and (m.has_domain or ((mm := _try_card_mechanics(m)) and mm.domain is not None))
            for m in selected_team
        )
    )
    st_prof = (
        form_profiles.get(card_mech.standby.standby_form_id)
        if (has_stb and card_mech.standby)
        else None
    )
    m_delta, m_counters, m_penalties = score_structured_mechanics(
        active=card_mech.active if has_act else None,
        domain=card_mech.domain if has_dom else None,
        standby=card_mech.standby if has_stb else None,
        leader_class=lead_cls,
        standby_dr=st_prof.pre_hit_dr if st_prof is not None else 0.0,
        standby_guard=st_prof.pre_hit_guard if st_prof is not None else False,
        has_team_domain_conflict=has_dom_conflict,
    )
    counter_points.extend(m_counters)
    penalty_points.extend(m_penalties)
    return m_delta


def _score_phase_simulation_outcomes(
    prof: Any,
    ctx: StageContext | None,
    est_sot_def: int,
    base_s1: bool,
    enemy_matched: bool,
    struct_prof: Any,
    team_dr: int,
    team_guard: bool,
    team_dodge: int,
    cached_sim: tuple[Any, ...],
    counter_points: list[str],
    penalty_points: list[str],
) -> tuple[float, bool, str, str]:
    """Converts phase simulation results into score delta, slot-1 status, guard type, and tier."""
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
        _sim_post_sa_dmg,
        pre_sa_worst_dmg,
    ) = cached_sim

    score = 0.0
    if base_s1 and worst_sa_bench >= 1_800_000 and pre_sa_worst_dmg >= 800_000:
        base_s1 = False
        score -= 28.0
        penalty_points.append(
            f"Slot 1 Downgrade: lethal pre-SA damage ({pre_sa_worst_dmg:,} >= 800k) (-28.0)"
        )

    if enemy_matched and prof.enemy_conditional_guard:
        has_pass_guard = True
    dodge_pct = prof.dodge_chance_percent
    post_attack_dr = prof.post_attack_dr_percent
    if struct_prof is not None:
        pre_hit_dr = max(round(struct_prof.pre_hit_dr), team_dr)
        post_attack_dr = max(round(struct_prof.post_attack_dr), team_dr)
        dodge_pct = max(round(struct_prof.dodge_chance), team_dodge)
        has_pass_guard = bool(struct_prof.pre_hit_guard) or team_guard
        incremental_post_dr = max(0, post_attack_dr - pre_hit_dr)
        if pre_hit_dr >= 30:
            score += min(18.0, (pre_hit_dr - 25) * 0.35)
        if incremental_post_dr >= 20:
            score += min(16.0, incremental_post_dr * 0.35)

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
        if struct_prof is not None and struct_prof.post_attack_def > 0:
            floater_def = int(struct_prof.post_attack_def)
            base_floater_dr = max(worst_norm_dr, round(struct_prof.post_attack_dr), post_attack_dr)
            floater_dr = min(80, base_floater_dr + (15 if prof.has_orb_conditional_defense else 0))
        else:
            sa_mult = 2.0 if (prof.raises_def_on_sa or prof.has_stacking_def) else 1.25
            floater_def = int(est_sot_def * sa_mult)
            base_floater_dr = max(worst_norm_dr, post_attack_dr)
            floater_dr = min(80, base_floater_dr + (15 if prof.has_orb_conditional_defense else 0))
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
        ctx is not None
        and ctx.cancels_dodge_any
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
        ctx is not None
        and ctx.cancels_dodge_any
        and pre_hit_dr < 30
        and post_attack_dr < 40
        and not has_pass_guard
        and dodge_pct >= 50
    ):
        score -= 35.0
        penalty_points.append(
            "Cancels Dodge Exposure: dodge-reliant unit with <30% pre-DR & <40% post-DR (-35.0)"
        )

    def_tier = classify_defensive_tier(
        has_pass_guard=has_pass_guard,
        pre_hit_dr=pre_hit_dr,
        post_attack_dr=post_attack_dr,
        dodge_pct=dodge_pct,
    )
    return score, base_s1, guard_type, def_tier


def _try_cached_or_ineligible_evaluation(
    card: DokkanCard,
    leader: DokkanCard,
    eff_friend: DokkanCard,
    prof: Any,
    boss_stage: BossStage | None,
    selected_team: list[DokkanCard] | None,
    ctx: StageContext | None,
    eval_cache: SolveEvalCache | None,
    boost_l: float,
    boost_f: float,
    lead_pct: float,
    core_key: tuple[int, float, str],
) -> CandidateEvaluation | None:
    """Returns a cached or leader-ineligible CandidateEvaluation if evaluation can short-circuit."""
    if eval_cache is not None and not (
        selected_team and (prof.team_conditional_buffs or prof.exchange_unlock_categories)
    ):
        pair_key = (id(card), id(leader), lead_pct)
        cached_base: CandidateEvaluation | None = eval_cache.base_eval_by_pair.get(pair_key)
        if cached_base is None and selected_team:
            cached_base = evaluate_card(
                card,
                leader,
                boss_stage,
                selected_team=None,
                friend_leader=eff_friend,
                stage_ctx=ctx,
                eval_cache=eval_cache,
            )
        if cached_base is not None:
            cloned = _clone_evaluation(cached_base)
            cloned.lead_boost_l = boost_l
            cloned.lead_boost_f = boost_f
            if selected_team and has_sufficient_combined_lead(
                cloned.lead_boost_l or cloned.lead_boost_pct,
                cloned.lead_boost_f or cloned.lead_boost_pct,
            ):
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
        or not eff_friend.leader_spec
        or not eff_friend.leader_spec.main_category_ids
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

    if not has_sufficient_combined_lead(boost_l, boost_f):
        s1_fail = (
            eval_cache.base_slot1(card, boss_stage)
            if eval_cache
            else is_slot1_viable(card, boss_stage)
        )
        reason = (
            "Zero shared categories with Leader main categories"
            if boost_l == 0.0 and boost_f == 0.0
            else f"Insufficient Leader Coverage ({int(boost_l)}+{int(boost_f)}% < 340% or < 150% min)"
        )
        return CandidateEvaluation(
            card=card,
            score=-1000.0,
            lead_boost_pct=lead_pct,
            base_slot1_viable=s1_fail,
            penalty_points=[reason],
            lead_boost_l=boost_l,
            lead_boost_f=boost_f,
        )

    if eval_cache is not None and not selected_team:
        cached_core: CandidateEvaluation | None = eval_cache.base_eval_by_lead.get(core_key)
        if cached_core is not None:
            result = _apply_leader_deltas(
                _clone_evaluation(cached_core), card, leader, boost_l, boost_f, eval_cache
            )
            eval_cache.base_eval_by_pair[(id(card), id(leader), lead_pct)] = _clone_evaluation(
                result
            )
            return result
    return None


def evaluate_card(
    card: DokkanCard,
    leader: DokkanCard,
    boss_stage: BossStage | None = None,
    selected_team: list[DokkanCard] | None = None,
    *,
    friend_leader: DokkanCard | None = None,
    stage_ctx: StageContext | None = None,
    eval_cache: SolveEvalCache | None = None,
) -> CandidateEvaluation:
    """Computes full mathematical fitness score for a candidate sub-unit under (leader, friend)."""
    eff_friend = friend_leader if friend_leader is not None else leader
    prof = get_defense_profile(card)
    ctx = stage_ctx if stage_ctx is not None else build_stage_context(boss_stage)

    boost_l, boost_f, lead_pct = compute_combined_lead_boost(
        card, leader, eff_friend, eval_cache=eval_cache
    )
    lead_cls = "Super" if leader.is_super else ("Extreme" if leader.is_extreme else "")
    core_key = (id(card), lead_pct, lead_cls)
    early = _try_cached_or_ineligible_evaluation(
        card,
        leader,
        eff_friend,
        prof,
        boss_stage,
        selected_team,
        ctx,
        eval_cache,
        boost_l,
        boost_f,
        lead_pct,
        core_key,
    )
    if early is not None:
        return early

    counter_points: list[str] = []
    penalty_points: list[str] = []
    team_def: dict[str, Any] = (
        calculate_team_conditional_defense(card, selected_team)
        if (selected_team and prof.team_conditional_buffs)
        else {}
    )
    if eval_cache is not None and not (
        selected_team and (prof.team_conditional_buffs or prof.exchange_unlock_categories)
    ):
        base_s1 = eval_cache.base_slot1(card, boss_stage)
    else:
        base_s1 = is_slot1_viable(
            card,
            boss_stage,
            team=selected_team,
            team_def_override=team_def if selected_team else {},
        )

    score = _score_slot_and_kit_components(
        card,
        prof,
        lead_pct,
        base_s1,
        team_def,
        boss_stage,
        ctx,
        eval_cache,
        counter_points,
        penalty_points,
    )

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

    struct_prof = _try_structured_profile(card, lead_pct)
    card_mech = _try_card_mechanics(card)
    form_profiles = _try_multi_form_profiles(card, lead_pct, card_mech)
    score += _score_structured_mechanics_component(
        card,
        prof,
        lead_cls,
        selected_team,
        card_mech,
        form_profiles,
        counter_points,
        penalty_points,
    )

    if eval_cache is not None and (id(card), lead_pct) in eval_cache.sot_def_by_key:
        est_sot_def = eval_cache.sot_def_by_key[(id(card), lead_pct)]
    else:
        est_sot_def = (
            int(struct_prof.pre_attack_def)
            if (struct_prof is not None and struct_prof.pre_attack_def > 0)
            else estimate_sot_defense(card, lead_pct=lead_pct, prof=prof)
        )
        if eval_cache is not None:
            eval_cache.sot_def_by_key[(id(card), lead_pct)] = est_sot_def
    est_post_sa_def = (
        int(struct_prof.post_attack_def)
        if (struct_prof is not None and struct_prof.post_attack_def > 0)
        else int(est_sot_def * (1.5 if (prof.raises_def_on_sa or prof.has_stacking_def) else 1.0))
    )

    enemy_matched = (
        resolve_enemy_cond(card, prof, ctx, eval_cache)[0]
        if (ctx is not None and prof.has_enemy_conditional_defense)
        else False
    )
    team_dr = int(team_def.get("dr", 0) or 0) if team_def else 0
    team_guard = bool(team_def.get("guard", False)) if team_def else False
    team_dodge = int(team_def.get("dodge", 0) or 0) if team_def else 0
    sim_cache_key = (hash((id(card), lead_pct, team_dr, team_guard, team_dodge)), lead_pct)
    has_team_rev_cond = bool(prof.exchange_unlock_categories and selected_team)
    exchange_unlocked_t1 = (
        resolve_exchange_unlock_turn(card, prof, selected_team) == 1 if has_team_rev_cond else False
    )
    cached_sim = (
        eval_cache.phase_sim_by_key.get(sim_cache_key)
        if (eval_cache is not None and not exchange_unlocked_t1)
        else None
    )
    if cached_sim is None:
        cached_sim = _simulate_damage_across_phases(
            card,
            prof,
            ctx,
            est_sot_def,
            base_s1,
            enemy_matched,
            struct_prof=struct_prof,
            form_profiles=form_profiles,
            card_mech=card_mech,
            team_def=team_def,
            selected_team=selected_team,
        )
        if eval_cache is not None and not exchange_unlocked_t1:
            eval_cache.phase_sim_by_key[sim_cache_key] = cached_sim

    sim_delta, base_s1, guard_type, def_tier = _score_phase_simulation_outcomes(
        prof,
        ctx,
        est_sot_def,
        base_s1,
        enemy_matched,
        struct_prof,
        team_dr,
        team_guard,
        team_dodge,
        cached_sim,
        counter_points,
        penalty_points,
    )
    score += sim_delta

    core_result = CandidateEvaluation(
        card=card,
        score=score,
        lead_boost_pct=lead_pct,
        base_slot1_viable=base_s1,
        counter_points=counter_points,
        penalty_points=penalty_points,
        shared_links_with_core=[],
        estimated_damage_taken=cached_sim[0],
        guard_type=guard_type,
        defensive_tier=def_tier,
        worst_phase_index=cached_sim[1],
        est_sot_def=est_sot_def,
        est_post_sa_def=est_post_sa_def,
        estimated_post_sa_damage=cached_sim[13],
        worst_normal_damage=cached_sim[6] if cached_sim[6] > 0 else None,
        lead_boost_l=boost_l,
        lead_boost_f=boost_f,
    )
    if eval_cache is not None and not selected_team:
        eval_cache.base_eval_by_lead[core_key] = _clone_evaluation(core_result)
    result = _apply_leader_deltas(core_result, card, leader, boost_l, boost_f, eval_cache)
    if eval_cache is not None and not selected_team:
        eval_cache.base_eval_by_pair[(id(card), id(leader), lead_pct)] = _clone_evaluation(result)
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
    "calculate_damage_taken",
    "compute_combined_lead_boost",
    "estimate_sot_defense",
    "evaluate_boss_gimmicks",
    "evaluate_card",
    "get_base_form_name",
    "get_phase_matchup_and_class",
    "has_sufficient_combined_lead",
]
