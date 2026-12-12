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
from typing import TYPE_CHECKING, Any, cast

from dokkan_scouter.ai.combat.card_heuristics import (
    is_slot1_viable,
    resolve_phase_timed_defenses,
)
from dokkan_scouter.ai.combat.damage_engine import (
    ELEMENT_ADVANTAGE,
    ELEMENT_DISADVANTAGE,
    calculate_damage_taken,
    check_type_matchup,
)
from dokkan_scouter.ai.combat.leader_coverage import (
    evaluate_leader_spec_coverage,
    is_covered_by_leader,
)
from dokkan_scouter.ai.parsers.passive_parser import (
    get_defense_profile,
    parse_leader_spec,
)
from dokkan_scouter.ai.solver.gimmicks import (
    _compress_unit_surplus,
    compute_domain_clash_penalty,
    compute_weakest_link_penalty,
)
from dokkan_scouter.ai.solver.leader_selection import (
    select_best_leader_and_friend,
)
from dokkan_scouter.ai.solver.pool import (
    DokkanDBSolverProtocol,
    apply_mission_pre_filters,
    deduplicate_pool,
    enrich_leader_specs,
)
from dokkan_scouter.ai.solver.scoring import (
    MIN_LEADER_BOOST_PCT,
    MIN_SLOT1_REQUIRED,
    SAME_NAME_BASE_PENALTY,
    CandidateEvaluation,
    SolveEvalCache,
    StageContext,
    build_stage_context,
    compute_combined_lead_boost,
    estimate_sot_defense,
    evaluate_boss_gimmicks,
    evaluate_card,
    get_base_form_name,
    get_phase_matchup_and_class,
    has_sufficient_combined_lead,
)

if TYPE_CHECKING:
    from collections.abc import Sequence

    from dokkan_scouter.ai.combat.stats_engine import DokkanDBStatsProtocol
    from dokkan_scouter.ai.models.boss_models import BossStage
    from dokkan_scouter.ai.models.card_models import DokkanCard


@dataclass(slots=True)
class ConstraintSolverResult:
    """Outcome of algorithmic constraint solving: optimal 6-card team + Friend and shortlist."""

    leader: DokkanCard
    team_cards: list[DokkanCard]
    shortlist: list[CandidateEvaluation]
    base_slot1_count: int
    solver_logs: list[str] = field(default_factory=list[str])
    mission_batch: Any | None = None
    friend_leader: DokkanCard | None = None
    friend_evaluation: CandidateEvaluation | None = None
    sub_evaluations: dict[int, CandidateEvaluation] = field(
        default_factory=dict[int, CandidateEvaluation]
    )

    @property
    def effective_friend_leader(self) -> DokkanCard:
        """Returns the chosen Friend Leader, falling back to a mirror of the own Leader."""
        return self.friend_leader if self.friend_leader is not None else self.leader


class DokkanConstraintSolver:
    """Deterministic mathematical engine synthesizing optimal 6-card teams under BossStage rules."""

    def __init__(self, dokkandb: DokkanDBSolverProtocol | None = None) -> None:
        self.dokkandb = dokkandb

    def _stats_client(self) -> DokkanDBStatsProtocol | None:
        if self.dokkandb is not None and hasattr(self.dokkandb, "get_card_stats_with_hp"):
            return cast("DokkanDBStatsProtocol", self.dokkandb)
        return None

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
        return evaluate_card(
            card,
            leader,
            boss_stage,
            selected_team=selected_team,
            stats_client=self._stats_client(),
        )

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
        eval_cache = SolveEvalCache(stats_client=self._stats_client())
        evaluations = [
            evaluate_card(card, leader, boss_stage, stage_ctx=ctx, eval_cache=eval_cache)
            for card in candidate_pool
            if card.id not in exclude
        ]
        evaluations.sort(key=lambda x: x.score, reverse=True)
        viable = [ev for ev in evaluations if ev.score > -90.0]
        return viable[:top_k] if viable else evaluations[:top_k]

    def _select_team_cards(
        self,
        leader: DokkanCard,
        covered_cards: list[DokkanCard],
        boss_stage: BossStage | None,
        mission_batch: Any | None,
        ctx: StageContext | None,
        eval_cache: SolveEvalCache,
        logs: list[str],
        friend_leader: DokkanCard | None = None,
    ) -> list[DokkanCard]:
        eff_friend = friend_leader if friend_leader is not None else leader
        team_cards: list[DokkanCard] = [leader]
        remaining = list(covered_cards)

        while len(team_cards) < 6 and remaining:
            slots_left = 6 - len(team_cards)
            current_roster = [*team_cards, eff_friend]
            current_s1 = sum(
                1
                for c in current_roster
                if (
                    is_slot1_viable(c, boss_stage, team=current_roster)
                    if get_defense_profile(c).team_conditional_buffs
                    else eval_cache.base_slot1(c, boss_stage)
                )
            )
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
                s1_pool = [
                    c
                    for c in candidate_subset
                    if (
                        is_slot1_viable(c, boss_stage, team=[*current_roster, c])
                        if get_defense_profile(c).team_conditional_buffs
                        else eval_cache.base_slot1(c, boss_stage)
                    )
                ]
                if s1_pool:
                    candidate_subset = s1_pool
                else:
                    logs.append(
                        f"Warning: Candidate pool lacks sufficient base slot 1 viable units (target: {MIN_SLOT1_REQUIRED})."
                    )

            curr_types: set[int] = (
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
                    selected_team=[*team_cards, eff_friend],
                    friend_leader=eff_friend,
                    stage_ctx=ctx,
                    eval_cache=eval_cache,
                )
                cand_s1 = (
                    ev.base_slot1_viable
                    if get_defense_profile(cand).team_conditional_buffs
                    else eval_cache.base_slot1(cand, boss_stage)
                )
                if s1_deficit > 0 and cand_s1:
                    ev.score += 35.0
                max_shared = max(
                    (
                        len(eval_cache.links_set(cand) & eval_cache.links_set(m))
                        for m in team_cards
                        if eval_cache.base_name(m) != eval_cache.base_name(cand)
                    ),
                    default=0,
                )
                is_fragile_sub = ev.score <= -20.0 or (ev.estimated_damage_taken or 0) >= 1_500_000
                if max_shared >= 3 and not is_fragile_sub:
                    ev.score += min(8.0, max_shared * 2.0)
                elif max_shared <= 1:
                    ev.score -= 6.0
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
        friend_pool: Sequence[DokkanCard] | None = None,
    ) -> ConstraintSolverResult:
        """Synthesizes the optimal 6-card owned team + Friend Leader for `boss_stage`."""
        logs: list[str] = []
        raw_deduped = deduplicate_pool(candidate_pool)
        unique_pool = apply_mission_pre_filters(raw_deduped, mission_batch, logs)
        eff_friend_pool = (
            deduplicate_pool(list(friend_pool)) if friend_pool is not None else raw_deduped
        )
        category_leaders_by_cat = enrich_leader_specs(unique_pool, mission_batch, self.dokkandb)
        if friend_pool is not None:
            enrich_leader_specs(eff_friend_pool, None, self.dokkandb)

        ctx = build_stage_context(boss_stage)
        eval_cache = SolveEvalCache(stats_client=self._stats_client())

        if forced_leader is None:
            leader, friend_leader, chosen_score = select_best_leader_and_friend(
                unique_pool,
                eff_friend_pool,
                boss_stage,
                mission_batch,
                category_leaders_by_cat,
                ctx,
                eval_cache,
                dokkandb=self.dokkandb,
            )
            logs.append(
                f"Selected Leader: {leader.full_name} + Friend: {friend_leader.full_name} (Score: {chosen_score:.1f})"
            )
        else:
            leader = forced_leader
            if leader.leader_spec is None and leader.leader_skill:
                leader.leader_spec = parse_leader_spec(leader.leader_skill)
            if (
                not leader.leader_spec
                or not leader.leader_spec.main_category_ids
                or leader.leader_spec.base_boost_pct < 150.0
                or not leader.category_ids
                or not bool(set(leader.category_ids) & set(leader.leader_spec.main_category_ids))
            ):
                raise ValueError(
                    f"Forced leader {leader.full_name} has no valid category leader skill meeting >= 150% coverage."
                )
            friend_leader = leader
            logs.append(f"Using Forced Leader: {leader.full_name}")

        eligible_subs = [c for c in unique_pool if c.id != leader.id and c.category_ids]
        covered_cards = [
            c
            for c in eligible_subs
            if has_sufficient_combined_lead(
                *compute_combined_lead_boost(c, leader, friend_leader, eval_cache=eval_cache)[:2]
            )
        ]
        if len(covered_cards) < 5:
            raise ValueError(
                f"Leader {leader.full_name} + Friend {friend_leader.full_name} cannot form a valid team: only {len(covered_cards)} units meet >= 340% combined coverage (min >= 150%)."
            )

        team_cards = self._select_team_cards(
            leader,
            covered_cards,
            boss_stage,
            mission_batch,
            ctx,
            eval_cache,
            logs,
            friend_leader=friend_leader,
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
        roster_7 = [*team_cards, friend_leader]
        friend_eval = evaluate_card(
            friend_leader,
            leader,
            boss_stage,
            selected_team=roster_7,
            friend_leader=friend_leader,
            stage_ctx=ctx,
            eval_cache=eval_cache,
        )
        sub_evals = {
            c.id: evaluate_card(
                c,
                leader,
                boss_stage,
                selected_team=roster_7,
                friend_leader=friend_leader,
                stage_ctx=ctx,
                eval_cache=eval_cache,
            )
            for c in team_cards[1:]
        }
        return ConstraintSolverResult(
            leader=leader,
            team_cards=team_cards,
            shortlist=shortlist,
            base_slot1_count=base_slot1_count,
            solver_logs=logs,
            mission_batch=mission_batch,
            friend_leader=friend_leader,
            friend_evaluation=friend_eval,
            sub_evaluations=sub_evals,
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
    "_compress_unit_surplus",
    "calculate_damage_taken",
    "check_type_matchup",
    "compute_domain_clash_penalty",
    "compute_weakest_link_penalty",
    "get_base_form_name",
]
