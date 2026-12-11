"""Candidate defensive simulation, boss gimmick scoring, and per-card evaluation engine."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

from dokkan_scouter.ai.combat.card_heuristics import (
    get_effective_potential_percent,
    is_covered_by_leader,
    is_slot1_viable,
)
from dokkan_scouter.ai.combat.damage_engine import calculate_damage_taken
from dokkan_scouter.ai.combat.defense_profile import resolve_exchange_unlock_turn
from dokkan_scouter.ai.parsers.passive_parser import (
    calculate_team_conditional_defense,
    get_defense_profile,
)
from dokkan_scouter.ai.solver.damage_sim import (
    simulate_damage_across_phases as _simulate_damage_across_phases,
)
from dokkan_scouter.ai.solver.gimmicks import (
    PhaseSnapshot,
    SolveEvalCache,
    StageContext,
    apply_team_def_multiplier,
    build_stage_context,
    evaluate_boss_gimmicks,
    get_base_form_name,
    get_phase_matchup_and_class,
    resolve_enemy_cond,
    score_card_structured_mechanics,
)
from dokkan_scouter.ai.solver.scoring_profiles import (
    score_phase_simulation_outcomes,
    score_slot_and_kit_components,
    try_card_mechanics,
    try_multi_form_profiles,
    try_structured_profile,
)

if TYPE_CHECKING:
    from dokkan_scouter.ai.models.boss_models import BossStage
    from dokkan_scouter.ai.models.card_models import DefenseProfile, DokkanCard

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
        struct_prof = try_structured_profile(card, lead_pct)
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
        selected_team
        and (
            prof.team_conditional_buffs
            or prof.has_team_exchange_condition
            or prof.has_reversible_exchange
            or card.unit_super_attacks
        )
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
        selected_team
        and (
            prof.team_conditional_buffs
            or prof.has_team_exchange_condition
            or prof.has_reversible_exchange
            or card.unit_super_attacks
        )
    ):
        base_s1 = eval_cache.base_slot1(card, boss_stage)
    else:
        base_s1 = is_slot1_viable(
            card,
            boss_stage,
            team=selected_team,
            team_def_override=team_def if selected_team else {},
        )

    score = score_slot_and_kit_components(
        card,
        prof,
        lead_pct,
        base_s1,
        team_def,
        selected_team,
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

    struct_prof = try_structured_profile(card, lead_pct)
    card_mech = try_card_mechanics(card)
    form_profiles = try_multi_form_profiles(card, lead_pct, card_mech)
    score += score_card_structured_mechanics(
        card,
        prof,
        lead_cls,
        selected_team,
        card_mech,
        form_profiles,
        ctx,
        counter_points,
        penalty_points,
        try_card_mechanics,
    )

    if eval_cache is not None and (id(card), lead_pct) in eval_cache.sot_def_by_key:
        base_est_sot_def = eval_cache.sot_def_by_key[(id(card), lead_pct)]
    else:
        base_est_sot_def = (
            int(struct_prof.pre_attack_def)
            if (struct_prof is not None and struct_prof.pre_attack_def > 0)
            else estimate_sot_defense(card, lead_pct=lead_pct, prof=prof)
        )
        if eval_cache is not None:
            eval_cache.sot_def_by_key[(id(card), lead_pct)] = base_est_sot_def
    base_est_post_sa_def = (
        int(struct_prof.post_attack_def)
        if (struct_prof is not None and struct_prof.post_attack_def > 0)
        else int(
            base_est_sot_def * (1.5 if (prof.raises_def_on_sa or prof.has_stacking_def) else 1.0)
        )
    )
    est_sot_def = apply_team_def_multiplier(base_est_sot_def, prof, team_def)
    est_post_sa_def = apply_team_def_multiplier(base_est_post_sa_def, prof, team_def)

    enemy_matched = (
        resolve_enemy_cond(card, prof, ctx, eval_cache)[0]
        if (ctx is not None and prof.has_enemy_conditional_defense)
        else False
    )
    team_dr = int(team_def.get("dr", 0) or 0) if team_def else 0
    team_post_dr = int(team_def.get("post_attack_dr", team_dr) or 0) if team_def else 0
    team_def_bonus = int(team_def.get("def_pct_bonus", 0) or 0) if team_def else 0
    team_guard = bool(team_def.get("guard", False)) if team_def else False
    team_dodge = int(team_def.get("dodge", 0) or 0) if team_def else 0
    sim_cache_key = (
        hash((id(card), lead_pct, team_dr, team_post_dr, team_def_bonus, team_guard, team_dodge)),
        lead_pct,
    )
    has_team_rev_cond = bool(
        (prof.has_team_exchange_condition or prof.has_reversible_exchange) and selected_team
    )
    exchange_unlocked_t1 = (
        resolve_exchange_unlock_turn(card, prof, selected_team) < (prof.exchange_unlock_turn or 99)
        if has_team_rev_cond
        else False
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

    sim_delta, base_s1, guard_type, def_tier = score_phase_simulation_outcomes(
        prof,
        ctx,
        est_sot_def,
        base_s1,
        enemy_matched,
        struct_prof,
        team_dr,
        team_post_dr,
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
    "try_card_mechanics",
    "try_multi_form_profiles",
    "try_structured_profile",
]
