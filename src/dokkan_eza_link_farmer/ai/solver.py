"""Algorithmic Constraint Solver for Dokkan AI Teambuilder.

Provides pure deterministic mathematical constraint solving:
- O(1) set operation filter with LeaderSkillSpec (170% and 200%+ boosts, sub-elements)
- Strict 6 distinct cards constraint (unique canonical identity / card.id)
- Same-name penalty for base form (form_index: 0)
- Two-phase survival: >= 2 units with slot1_viable == True in Base Form (Turns 1-3)
- Late-game scaling: transformations (min_turn >= 4) and permanent DEF stacking
- Cyclic type wheel matrix (AGL > STR > PHY > INT > TEQ > AGL)
- Boss gimmick overrides and mission targeting
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

from dokkan_eza_link_farmer.ai.card_heuristics import (
    evaluate_leader_spec_coverage,
    is_covered_by_leader,
    is_slot1_viable,
    resolve_phase_timed_defenses,
)
from dokkan_eza_link_farmer.ai.category_catalog import (
    get_category_id_by_name,
    resolve_category_name,
)
from dokkan_eza_link_farmer.ai.damage_engine import (
    ELEMENT_ADVANTAGE,
    ELEMENT_DISADVANTAGE,
    calculate_damage_taken,
    check_type_matchup,
)
from dokkan_eza_link_farmer.ai.passive_parser import parse_leader_spec
from dokkan_eza_link_farmer.ai.solver_pool import (
    apply_mission_pre_filters,
    deduplicate_pool,
    enrich_leader_specs,
)
from dokkan_eza_link_farmer.ai.solver_scoring import (
    MIN_LEADER_BOOST_PCT,
    MIN_SLOT1_REQUIRED,
    SAME_NAME_BASE_PENALTY,
    CandidateEvaluation,
    SolveEvalCache,
    StageContext,
    build_stage_context,
    estimate_sot_defense,
    evaluate_boss_gimmicks,
    evaluate_card,
    get_base_form_name,
    get_phase_matchup_and_class,
)
from dokkan_eza_link_farmer.ai.synergy import optimize_rotations_for_team
from dokkan_eza_link_farmer.integrations.dokkandb_client import DokkanDBClient

if TYPE_CHECKING:
    from dokkan_eza_link_farmer.ai.boss_models import BossStage
    from dokkan_eza_link_farmer.ai.card_models import DokkanCard


@dataclass(slots=True)
class ConstraintSolverResult:
    """Outcome of algorithmic constraint solving: optimal 6-card team and runner-up shortlist."""

    leader: DokkanCard
    team_cards: list[DokkanCard]
    shortlist: list[CandidateEvaluation]
    base_slot1_count: int
    solver_logs: list[str] = field(default_factory=list)
    mission_batch: Any | None = None


class DokkanConstraintSolver:
    """Deterministic mathematical engine synthesizing optimal 6-card teams under BossStage rules."""

    def __init__(self, dokkandb: DokkanDBClient | None = None) -> None:
        self.dokkandb = dokkandb or DokkanDBClient()

    @staticmethod
    def check_type_matchup(attacker_element: int, defender_element: int) -> int:
        """Determines cyclic type matchup (+1 Advantage, -1 Disadvantage, 0 Neutral)."""
        return check_type_matchup(attacker_element, defender_element)

    @staticmethod
    def calculate_damage_taken(
        enemy_atk: int,
        type_matchup: int = 0,
        has_passive_guard: bool = False,
        dr_pct: float = 0,
        def_stat: float = 0,
        is_super_vs_extreme: bool = True,
        variance: float = 1.0,
    ) -> int:
        """Calculates exact Dokkan Battle incoming damage using the official order of operations."""
        return calculate_damage_taken(
            enemy_atk=enemy_atk,
            type_matchup=type_matchup,
            has_passive_guard=has_passive_guard,
            dr_pct=dr_pct,
            def_stat=def_stat,
            is_super_vs_extreme=is_super_vs_extreme,
            variance=variance,
        )

    @staticmethod
    def estimate_sot_defense(
        card: DokkanCard,
        lead_pct: float = 170.0,
        def_mech: dict[str, Any] | None = None,
    ) -> int:
        """Estimates Start-of-Turn (pre-SA) DEF for a card under a leader skill boost."""
        return estimate_sot_defense(card, lead_pct=lead_pct, def_mech=def_mech)

    @staticmethod
    def get_phase_matchup_and_class(
        unit_elem: int,
        unit_class: str,
        phase: Any,
    ) -> tuple[int, bool]:
        """Returns `(worst_type_matchup, is_super_vs_extreme)` for a given boss phase."""
        return get_phase_matchup_and_class(unit_elem, unit_class, phase)

    @staticmethod
    def resolve_phase_timed_defenses(
        card: DokkanCard,
        def_mech: dict[str, Any],
        phase: Any,
        p_idx: int,
        num_phases: int,
        base_dr: int,
        base_guard: bool,
        base_dodge: int,
        has_enemy_cond: bool,
    ) -> tuple[int, bool, int]:
        """Returns `(phase_dr, phase_guard, phase_dodge)` for timed and enemy-conditional passives."""
        return resolve_phase_timed_defenses(
            card=card,
            def_mech_or_profile=def_mech,
            phase=phase,
            p_idx=p_idx,
            num_phases=num_phases,
            base_dr=base_dr,
            base_guard=base_guard,
            base_dodge=base_dodge,
            has_enemy_cond=has_enemy_cond,
        )

    @staticmethod
    def is_slot1_viable(
        card: DokkanCard,
        boss_stage: Any = None,
        team: list[DokkanCard] | None = None,
    ) -> bool:
        """Determines whether a card is viable as a pre-attack Slot 1 tank in Base Form."""
        return is_slot1_viable(card, boss_stage=boss_stage, team=team)

    def filter_by_leader_skill(
        self,
        candidates: list[DokkanCard],
        leader: DokkanCard,
        min_pct: float = MIN_LEADER_BOOST_PCT,
    ) -> list[tuple[DokkanCard, float]]:
        """O(1) set-based leader skill coverage filter returning `(card, boost_pct)` pairs."""
        eligible: list[tuple[DokkanCard, float]] = []
        if not leader.leader_spec or not leader.leader_spec.main_category_ids:
            for card in candidates:
                is_cov, boost, _ = is_covered_by_leader(card, leader)
                if is_cov and boost >= min_pct:
                    eligible.append((card, boost))
            return eligible

        spec = leader.leader_spec
        allow_sub = min_pct < 170.0
        for card in candidates:
            if not card.category_ids and not allow_sub:
                continue
            is_cov, boost, _ = evaluate_leader_spec_coverage(
                card, spec, allow_sub_elements=allow_sub
            )
            if is_cov and boost >= min_pct:
                eligible.append((card, boost))
        return eligible

    def evaluate_boss_gimmicks(
        self,
        card: DokkanCard,
        boss_stage: BossStage | None,
    ) -> tuple[float, list[str], list[str]]:
        """Evaluates boss phase gimmicks and returns `(score_delta, counters, penalties)`."""
        return evaluate_boss_gimmicks(card, boss_stage)

    def evaluate_card(
        self,
        card: DokkanCard,
        leader: DokkanCard,
        boss_stage: BossStage | None = None,
        selected_team: list[DokkanCard] | None = None,
    ) -> CandidateEvaluation:
        """Computes comprehensive fitness evaluation for a candidate under `leader`."""
        return evaluate_card(card, leader, boss_stage, selected_team=selected_team)

    def get_shortlist(
        self,
        candidate_pool: list[DokkanCard],
        leader: DokkanCard,
        boss_stage: BossStage | None = None,
        exclude_ids: set[int] | None = None,
        top_k: int = 5,
    ) -> list[CandidateEvaluation]:
        """Returns the top K candidate evaluations from `candidate_pool` under `leader`."""
        exclude = set(exclude_ids or set())
        exclude.add(leader.id)
        ctx = build_stage_context(boss_stage)
        eval_cache = SolveEvalCache()
        evaluations = [
            evaluate_card(card, leader, boss_stage, stage_ctx=ctx, eval_cache=eval_cache)
            for card in candidate_pool
            if card.id not in exclude
        ]
        evaluations.sort(key=lambda x: x.score, reverse=True)
        viable = [ev for ev in evaluations if ev.score > -90.0]
        return viable[:top_k] if viable else evaluations[:top_k]

    def _leader_meets_mission_constraints(
        self,
        leader: DokkanCard,
        eligible: list[DokkanCard],
        mission_batch: Any | None,
    ) -> bool:
        if mission_batch is None:
            return True

        req_categories = getattr(mission_batch, "required_categories", [])
        if req_categories:
            all_pool = [leader, *eligible]
            for req_cnt, req_cat in req_categories:
                cat_lower = req_cat.strip().lower()
                matching_cnt = sum(
                    1
                    for card in all_pool
                    if any(c_cat.strip().lower() == cat_lower for c_cat in card.categories)
                )
                if matching_cnt < req_cnt:
                    return False

        if (
            getattr(mission_batch, "requires_all_super", False)
            and (1 if leader.is_super else 0) + sum(1 for o in eligible if o.is_super) < 6
        ):
            return False
        if (
            getattr(mission_batch, "requires_all_extreme", False)
            and (1 if leader.is_extreme else 0) + sum(1 for o in eligible if o.is_extreme) < 6
        ):
            return False
        if getattr(mission_batch, "requires_rainbow", False):
            covered_types = {leader.element % 10} | {o.element % 10 for o in eligible}
            if len(covered_types) < 5:
                return False
        return True

    def _analyze_leader_mission_coverage(
        self,
        card: DokkanCard,
        mission_batch: Any | None,
        category_leaders_by_cat: dict[int, dict[int, dict[str, Any]]],
    ) -> tuple[bool, bool, bool]:
        if not mission_batch:
            return False, False, False
        main_match = extra_match = personal_match = False
        for _req_cnt, req_cat in getattr(mission_batch, "required_categories", []):
            r_lower = req_cat.strip().lower()
            if any(c_cat.strip().lower() == r_lower for c_cat in card.categories):
                personal_match = True
            cid = get_category_id_by_name(req_cat, dokkandb=self.dokkandb)
            if (
                cid is not None
                and cid in category_leaders_by_cat
                and card.id in category_leaders_by_cat[cid]
            ):
                off = category_leaders_by_cat[cid][card.id]
                main_match = main_match or bool(off.get("is_main_leader"))
                extra_match = extra_match or bool(off.get("is_extra_leader"))
            if card.leader_spec:
                for l_cid in card.leader_spec.main_category_ids:
                    if resolve_category_name(l_cid, card, card).strip().lower() == r_lower:
                        main_match = True
                for l_cid in card.leader_spec.extra_category_ids:
                    if resolve_category_name(l_cid, card, card).strip().lower() == r_lower:
                        extra_match = True
        return main_match, extra_match, personal_match

    def _leader_type_bonus(self, card: DokkanCard, ctx: StageContext | None) -> float:
        if ctx is None or not ctx.phases:
            return 0.0
        weighted_sum = total_weight = 0.0
        for idx, ps in enumerate(ctx.phases):
            if ps.is_rainbow:
                continue
            weight = 2.0 if (ps.is_final and ctx.num_phases > 1) else 1.0
            if ps.is_multi_enemy:
                p_matchups = [check_type_matchup(card.element, b_el) for _, b_el, _ in ps.enemies]
                p_matchup = sum(p_matchups) / len(p_matchups) if p_matchups else 0.0
            else:
                p_matchup = float(check_type_matchup(card.element, ps.element))
            weighted_sum += p_matchup * weight
            total_weight += weight
            _ = idx

        type_bonus = (
            max(-10.0, min(10.0, (weighted_sum / total_weight) * 10.0)) if total_weight > 0 else 0.0
        )
        final_ps = ctx.phases[-1]
        if not final_ps.is_rainbow and final_ps.sa_atk >= 3_000_000:
            if final_ps.is_multi_enemy:
                fm = [check_type_matchup(card.element, b_el) for _, b_el, _ in final_ps.enemies]
                final_m = sum(fm) / len(fm) if fm else 0.0
            else:
                final_m = float(check_type_matchup(card.element, final_ps.element))
            if final_m < 0:
                has_mitigation = (
                    card.is_guard_permanent and card.is_guard_unconditional
                ) or card.permanent_damage_reduction_percent >= 60
                type_bonus += -12.0 if has_mitigation else -25.0
            elif final_m > 0:
                type_bonus += 10.0
        return type_bonus

    def _select_best_leader(
        self,
        unique_pool: list[DokkanCard],
        boss_stage: BossStage | None,
        mission_batch: Any | None,
        category_leaders_by_cat: dict[int, dict[int, dict[str, Any]]],
        ctx: StageContext | None,
        eval_cache: SolveEvalCache,
    ) -> tuple[DokkanCard, float]:
        leader_candidates: list[tuple[DokkanCard, float, list[tuple[DokkanCard, float]]]] = []
        for c in unique_pool:
            if (
                not c.leader_spec
                or not c.leader_spec.main_category_ids
                or c.leader_spec.base_boost_pct < 150.0
                or not c.category_ids
                or not bool(set(c.category_ids) & set(c.leader_spec.main_category_ids))
            ):
                continue
            main_cats = set(c.leader_spec.main_category_ids)
            eligible_pairs: list[tuple[DokkanCard, float]] = []
            for o in unique_pool:
                if o.id == c.id or not o.category_ids or not (set(o.category_ids) & main_cats):
                    continue
                boost = is_covered_by_leader(o, c)[1]
                if boost >= MIN_LEADER_BOOST_PCT:
                    eligible_pairs.append((o, boost))
            if len(eligible_pairs) < 5:
                continue
            if not self._leader_meets_mission_constraints(
                c, [o for o, _ in eligible_pairs], mission_batch
            ):
                continue
            max_boost = float(c.leader_spec.base_boost_pct + c.leader_spec.extra_boost_pct)
            leader_candidates.append((c, max_boost, eligible_pairs))

        has_mission_reqs = bool(
            mission_batch is not None and getattr(mission_batch, "required_categories", None)
        )
        all_cov_analysis: dict[int, tuple[bool, bool, bool]] = {}
        max_cov_prio = 0
        if has_mission_reqs:
            for c, _, _ in leader_candidates:
                analysis = self._analyze_leader_mission_coverage(
                    c, mission_batch, category_leaders_by_cat
                )
                all_cov_analysis[c.id] = analysis
                max_cov_prio = max(
                    max_cov_prio, 2 if analysis[0] else (1 if (analysis[1] or analysis[2]) else 0)
                )

        tier_ranges: tuple[tuple[float, float], ...] = (
            (220.0, float("inf")),
            (200.0, 220.0),
            (170.0, 200.0),
            (150.0, 170.0),
        )
        for tier_min, tier_max in tier_ranges:
            tier_cands = [item for item in leader_candidates if tier_min <= item[1] < tier_max]
            if not tier_cands:
                continue

            if has_mission_reqs and max_cov_prio >= 2:
                matched = [it for it in tier_cands if all_cov_analysis[it[0].id][0]]
                if matched:
                    tier_cands = matched
                elif tier_min > 170.0:
                    continue
            elif has_mission_reqs and max_cov_prio == 1:
                matched = [
                    it
                    for it in tier_cands
                    if all_cov_analysis[it[0].id][1] or all_cov_analysis[it[0].id][2]
                ]
                if matched:
                    tier_cands = matched
                elif tier_min > 170.0:
                    continue

            tier_has_spec = has_mission_reqs and any(
                all_cov_analysis[c.id][0] or all_cov_analysis[c.id][1] for c, _, _ in tier_cands
            )
            scored: list[tuple[DokkanCard, float, int]] = []
            for c, max_boost, eligible_pairs in tier_cands:
                count_200 = sum(1 for _, boost in eligible_pairs if boost >= 200.0)
                kit_power = eval_cache.kit_power(c)
                s1_bonus = 15.0 if eval_cache.base_slot1(c, boss_stage) else -15.0
                type_bonus = self._leader_type_bonus(c, ctx)
                boost_200_bonus = (30.0 if count_200 >= 5 else 0.0) + min(count_200, 300) * 0.1

                mission_bonus = 0.0
                cov_prio = 0
                if has_mission_reqs:
                    main_m, extra_m, personal_m = all_cov_analysis[c.id]
                    if tier_has_spec:
                        if main_m:
                            cov_prio, mission_bonus = 2, 60.0
                        elif extra_m:
                            cov_prio, mission_bonus = 1, 30.0
                    elif personal_m:
                        cov_prio, mission_bonus = 1, 30.0

                leader_eval_adj = 0.0
                if boss_stage is not None:
                    leader_ev = evaluate_card(
                        c, c, boss_stage, stage_ctx=ctx, eval_cache=eval_cache
                    )
                    leader_eval_adj = (
                        leader_ev.score * 1.5 - 20.0
                        if leader_ev.score < 0
                        else leader_ev.score * 0.65
                    )

                l_score = (
                    max_boost * 0.2
                    + kit_power * 0.08
                    + s1_bonus
                    + type_bonus
                    + boost_200_bonus
                    + mission_bonus
                    + leader_eval_adj
                    + min(len(eligible_pairs), 20) * 0.5
                )
                scored.append((c, l_score, cov_prio))

            if has_mission_reqs:
                scored.sort(key=lambda item: (item[2], item[1]), reverse=True)
            else:
                scored.sort(key=lambda item: item[1], reverse=True)

            if boss_stage is not None and len(scored) > 1:
                cand_map = {c.id: eligible_pairs for c, _, eligible_pairs in tier_cands}
                top_k = scored[:2]
                reranked: list[tuple[DokkanCard, float, int]] = []
                for c, base_l_score, cov_prio in top_k:
                    l_ev = evaluate_card(c, c, boss_stage, stage_ctx=ctx, eval_cache=eval_cache)
                    pairs = cand_map.get(c.id, [])
                    sub_pool = [o for o, _ in pairs]
                    if has_mission_reqs and mission_batch is not None:
                        req_cats = set(getattr(mission_batch, "required_categories", []) or [])
                        if req_cats:
                            mission_subs = [
                                o for o in sub_pool if set(o.categories or []) & req_cats
                            ]
                            if len(mission_subs) >= 5:
                                sub_pool = mission_subs
                    sub_scored = sorted(
                        (
                            (
                                o,
                                evaluate_card(
                                    o, c, boss_stage, stage_ctx=ctx, eval_cache=eval_cache
                                ).score,
                            )
                            for o in sub_pool
                        ),
                        key=lambda pair: pair[1],
                        reverse=True,
                    )[:5]
                    sub_scores = [s for _, s in sub_scored]
                    neg_penalty = sum(25.0 for s in sub_scores if s < 0)
                    synergy_bonus = 0.0
                    if len(sub_scored) == 5:
                        cand_team = [c, *(o for o, _ in sub_scored)]
                        rots = optimize_rotations_for_team(
                            cand_team,
                            boss_stage=boss_stage,
                            stage_ctx=ctx,
                            eval_cache=eval_cache,
                        )
                        for rp in rots[:2]:
                            n_links = len(rp.shared_links)
                            ki_links = getattr(rp, "ki_from_links", 0)
                            if n_links <= 1:
                                synergy_bonus -= 35.0
                            if ki_links == 0:
                                synergy_bonus -= 20.0
                            if n_links > 1 and ki_links > 0:
                                synergy_bonus += n_links * 4.0 + ki_links * 1.5
                    team_total = 2.0 * l_ev.score + sum(sub_scores) - neg_penalty + synergy_bonus
                    combined = base_l_score * 0.25 + team_total * 0.15
                    reranked.append((c, combined, cov_prio))
                if has_mission_reqs:
                    reranked.sort(key=lambda item: (item[2], item[1]), reverse=True)
                else:
                    reranked.sort(key=lambda item: item[1], reverse=True)
                return reranked[0][0], reranked[0][1]

            return scored[0][0], scored[0][1]

        raise ValueError(
            f"No valid leader found meeting >= {MIN_LEADER_BOOST_PCT}% coverage requirement with >= 5 eligible sub-units."
        )

    def _select_team_cards(
        self,
        leader: DokkanCard,
        covered_cards: list[DokkanCard],
        boss_stage: BossStage | None,
        mission_batch: Any | None,
        ctx: StageContext | None,
        eval_cache: SolveEvalCache,
        logs: list[str],
    ) -> list[DokkanCard]:
        team_cards: list[DokkanCard] = [leader]
        remaining = list(covered_cards)

        while len(team_cards) < 6 and remaining:
            slots_left = 6 - len(team_cards)
            current_s1 = sum(1 for c in team_cards if eval_cache.base_slot1(c, boss_stage))
            s1_deficit = max(0, MIN_SLOT1_REQUIRED - current_s1)
            candidate_subset = remaining

            current_names = {eval_cache.base_name(tc) for tc in team_cards}
            current_canons = {tc.canonical_identity for tc in team_cards}
            non_dup = [
                c
                for c in candidate_subset
                if eval_cache.base_name(c) not in current_names
                and c.canonical_identity not in current_canons
            ]
            if len(non_dup) >= slots_left:
                candidate_subset = non_dup

            if mission_batch is not None:
                for req_count, cat_name in getattr(mission_batch, "required_categories", []):
                    if req_count >= 6:
                        continue
                    c_lower = cat_name.strip().lower()
                    current_cnt = sum(
                        1
                        for tc in team_cards
                        if any(c_cat.strip().lower() == c_lower for c_cat in tc.categories)
                    )
                    deficit = req_count - current_cnt
                    if deficit > 0 and slots_left <= deficit:
                        cat_cands = [
                            c
                            for c in candidate_subset
                            if any(c_cat.strip().lower() == c_lower for c_cat in c.categories)
                        ]
                        if cat_cands:
                            candidate_subset = cat_cands
                            logs.append(
                                f"Enforced slot for mission Category '{cat_name}' (Current: {current_cnt}/{req_count})"
                            )

                if getattr(mission_batch, "requires_rainbow", False):
                    missing_types = {0, 1, 2, 3, 4} - {tc.element % 10 for tc in team_cards}
                    if missing_types and slots_left <= len(missing_types):
                        rb_cands = [
                            c for c in candidate_subset if (c.element % 10) in missing_types
                        ]
                        if rb_cands:
                            candidate_subset = rb_cands
                            logs.append(
                                f"Enforced slot for Rainbow type ({len(missing_types)} missing types)"
                            )

            if slots_left <= s1_deficit:
                s1_pool = [c for c in candidate_subset if eval_cache.base_slot1(c, boss_stage)]
                if s1_pool:
                    candidate_subset = s1_pool
                else:
                    logs.append(
                        f"Warning: Candidate pool lacks sufficient base slot 1 viable units (target: {MIN_SLOT1_REQUIRED})."
                    )

            curr_types = (
                {tc.element % 10 for tc in team_cards}
                if (mission_batch is not None and getattr(mission_batch, "requires_rainbow", False))
                else set()
            )
            scored_cands: list[tuple[DokkanCard, CandidateEvaluation]] = []
            for cand in candidate_subset:
                ev = evaluate_card(
                    cand,
                    leader,
                    boss_stage,
                    selected_team=team_cards,
                    stage_ctx=ctx,
                    eval_cache=eval_cache,
                )
                if s1_deficit > 0 and eval_cache.base_slot1(cand, boss_stage):
                    ev.score += 35.0
                if mission_batch is not None:
                    if curr_types and (cand.element % 10) not in curr_types:
                        ev.score += 15.0
                    for req_count, cat_name in getattr(mission_batch, "required_categories", []):
                        if req_count >= 6:
                            continue
                        c_lower = cat_name.strip().lower()
                        current_cnt = sum(
                            1
                            for tc in team_cards
                            if any(c_cat.strip().lower() == c_lower for c_cat in tc.categories)
                        )
                        if current_cnt < req_count and any(
                            c_cat.strip().lower() == c_lower for c_cat in cand.categories
                        ):
                            ev.score += 20.0
                scored_cands.append((cand, ev))

            scored_cands.sort(key=lambda item: item[1].score, reverse=True)
            best_card, best_ev = scored_cands[0]
            team_cards.append(best_card)
            best_canon = best_card.canonical_identity
            remaining = [
                c for c in remaining if c.id != best_card.id and c.canonical_identity != best_canon
            ]
            logs.append(
                f"Added Slot {len(team_cards)}: {best_card.full_name} (Score: {best_ev.score:.1f}, S1: {best_ev.base_slot1_viable})"
            )

        return team_cards

    def _build_shortlist(
        self,
        leader: DokkanCard,
        team_cards: list[DokkanCard],
        covered_cards: list[DokkanCard],
        boss_stage: BossStage | None,
        ctx: StageContext | None,
        eval_cache: SolveEvalCache,
    ) -> list[CandidateEvaluation]:
        team_canon_ids = {c.canonical_identity for c in team_cards}
        shortlist_evals = [
            evaluate_card(
                cand,
                leader,
                boss_stage,
                selected_team=team_cards,
                stage_ctx=ctx,
                eval_cache=eval_cache,
            )
            for cand in covered_cards
            if cand.canonical_identity not in team_canon_ids
        ]
        shortlist_evals.sort(key=lambda ev: ev.score, reverse=True)

        deduped: list[CandidateEvaluation] = []
        seen_canon: set[int] = set()
        for ev in shortlist_evals:
            canon = ev.card.canonical_identity
            if canon not in seen_canon:
                seen_canon.add(canon)
                deduped.append(ev)

        viable = [ev for ev in deduped if ev.score > -90.0]
        return viable[:5] if viable else deduped[:5]

    def solve(
        self,
        candidate_pool: list[DokkanCard],
        boss_stage: BossStage | None = None,
        forced_leader: DokkanCard | None = None,
        mission_batch: Any | None = None,
    ) -> ConstraintSolverResult:
        """Synthesizes the optimal 6-card team for `boss_stage` and mission constraints."""
        logs: list[str] = []
        unique_pool = apply_mission_pre_filters(
            deduplicate_pool(candidate_pool), mission_batch, logs
        )
        category_leaders_by_cat = enrich_leader_specs(unique_pool, mission_batch, self.dokkandb)

        ctx = build_stage_context(boss_stage)
        eval_cache = SolveEvalCache()

        if forced_leader is None:
            leader, chosen_score = self._select_best_leader(
                unique_pool,
                boss_stage,
                mission_batch,
                category_leaders_by_cat,
                ctx,
                eval_cache,
            )
            logs.append(f"Selected Leader: {leader.full_name} (Score: {chosen_score:.1f})")
        else:
            leader = forced_leader
            if leader.leader_spec is None and leader.leader_skill:
                leader.leader_spec = parse_leader_spec(leader.leader_skill)
            if (
                not leader.leader_spec
                or not leader.leader_spec.main_category_ids
                or leader.leader_spec.base_boost_pct < MIN_LEADER_BOOST_PCT
                or not leader.category_ids
                or not bool(set(leader.category_ids) & set(leader.leader_spec.main_category_ids))
            ):
                raise ValueError(
                    f"Forced leader {leader.full_name} has no valid category leader skill meeting >= {MIN_LEADER_BOOST_PCT}% coverage."
                )
            logs.append(f"Using Forced Leader: {leader.full_name}")

        eligible_subs = [c for c in unique_pool if c.id != leader.id and c.category_ids]
        covered_cards = [
            c for c, _ in self.filter_by_leader_skill(eligible_subs, leader, MIN_LEADER_BOOST_PCT)
        ]
        if len(covered_cards) < 5:
            raise ValueError(
                f"Leader {leader.full_name} cannot form a valid team: only {len(covered_cards)} units meet strict >= {MIN_LEADER_BOOST_PCT}% leader coverage and shared category requirement."
            )

        team_cards = self._select_team_cards(
            leader, covered_cards, boss_stage, mission_batch, ctx, eval_cache, logs
        )
        base_slot1_count = sum(1 for c in team_cards if eval_cache.base_slot1(c, boss_stage))
        if base_slot1_count < MIN_SLOT1_REQUIRED:
            logs.append(
                f"Warning: Final team has {base_slot1_count} base slot 1 viable units (required >= {MIN_SLOT1_REQUIRED})."
            )

        if mission_batch is not None and hasattr(mission_batch, "matches_team"):
            passed, reasons = mission_batch.matches_team(team_cards)
            logs.extend(f"Mission Check: {r}" for r in reasons)
            if not passed:
                raise ValueError(
                    f"Candidate pool cannot satisfy mission constraints under leader {leader.full_name}: {'; '.join(reasons)}"
                )

        shortlist = self._build_shortlist(
            leader, team_cards, covered_cards, boss_stage, ctx, eval_cache
        )
        return ConstraintSolverResult(
            leader=leader,
            team_cards=team_cards,
            shortlist=shortlist,
            base_slot1_count=base_slot1_count,
            solver_logs=logs,
            mission_batch=mission_batch,
        )


__all__ = [
    "ELEMENT_ADVANTAGE",
    "ELEMENT_DISADVANTAGE",
    "MIN_LEADER_BOOST_PCT",
    "MIN_SLOT1_REQUIRED",
    "SAME_NAME_BASE_PENALTY",
    "CandidateEvaluation",
    "ConstraintSolverResult",
    "DokkanConstraintSolver",
    "calculate_damage_taken",
    "check_type_matchup",
    "get_base_form_name",
]
