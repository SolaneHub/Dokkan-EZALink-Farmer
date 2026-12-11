from __future__ import annotations

import copy
import logging
from typing import TYPE_CHECKING, Any

from dokkan_scouter.ai.catalogs.tactical_dictionary import SLOT_2_3_LOCKED_IDS
from dokkan_scouter.ai.combat.rotations import (
    optimize_rotations_for_team,
    select_best_friend_leader,
)
from dokkan_scouter.ai.combat.synergy import rate_leader_for_batch, rate_sub_unit
from dokkan_scouter.ai.models.team_models import RotationPair, TeamRecommendation
from dokkan_scouter.ai.parsers.passive_parser import calculate_team_conditional_defense
from dokkan_scouter.ai.parsers.passive_text_rules import BEFORE_RECEIVING_PATTERNS
from dokkan_scouter.ai.solver.engine import (
    CandidateEvaluation,
    DokkanConstraintSolver,
)

if TYPE_CHECKING:
    from dokkan_scouter.ai.endgame.telemetry import FailureReport
    from dokkan_scouter.ai.models.boss_models import BossStage
    from dokkan_scouter.ai.models.card_models import DokkanCard
    from dokkan_scouter.ai.solver.engine import ConstraintSolverResult
    from dokkan_scouter.ai.solver.pool import DokkanDBSolverProtocol

logger = logging.getLogger(__name__)


class TeamBuilder:
    """Deterministic algorithmic constraint solver and rotation optimizer for challenge stages."""

    def __init__(
        self,
        dokkandb: DokkanDBSolverProtocol | None = None,
        solver: DokkanConstraintSolver | None = None,
        settings_path: str = "config/settings.yaml",
    ) -> None:
        self.dokkandb = dokkandb
        self.solver = solver or DokkanConstraintSolver(dokkandb=self.dokkandb)
        self.settings_path = settings_path

    # =========================================================================
    # TEAM RECOMMENDATION & STRATEGY
    # =========================================================================

    @staticmethod
    def get_team_conditional_defense(
        card: DokkanCard, team_cards: list[DokkanCard]
    ) -> dict[str, Any]:
        """Returns team-conditional defensive bonuses for a card within the given roster."""
        return calculate_team_conditional_defense(card, team_cards)

    @staticmethod
    def is_before_receiving_dr(card: DokkanCard) -> bool:
        """Returns True if the card's passive has 'before receiving an attack' DR phrasing."""
        p_low = (getattr(card, "passive_skill", "") or "").lower()
        return any(pat in p_low for pat in BEFORE_RECEIVING_PATTERNS)

    def build_team_plan(
        self,
        cards: list[DokkanCard],
        boss_target: str | None = None,
        language: str = "it",
        friend_leader: DokkanCard | None = None,
        candidate_pool: list[DokkanCard] | None = None,
        boss_stage: Any = None,
    ) -> TeamRecommendation:
        if len(cards) < 6:
            raise ValueError(f"Need 6 cards for team formation, got {len(cards)}")

        leader = cards[0]
        if friend_leader is not None:
            friend = copy.copy(friend_leader)
            friend.is_friend_leader = True
        elif candidate_pool:
            friend = select_best_friend_leader(cards, candidate_pool)
        elif len(cards) >= 7:
            friend = copy.copy(cards[6])
            friend.is_friend_leader = True
        else:
            friend = copy.copy(leader)
            friend.is_friend_leader = True

        combat_team = [*cards[:6], friend]
        rot_a, rot_b, floaters = optimize_rotations_for_team(combat_team, boss_stage=boss_stage)

        # Preventive check on SLOT_2_3_LOCKED_IDS: ensure no slot 2/3 locked card ends up in Slot 1
        if getattr(rot_a.slot1, "id", None) in SLOT_2_3_LOCKED_IDS:
            rot_a = RotationPair(
                slot1=rot_a.slot2,
                slot2=rot_a.slot1,
                shared_links=rot_a.shared_links,
                shared_ki_links=rot_a.shared_ki_links,
                synergy_score=rot_a.synergy_score,
            )
        if getattr(rot_b.slot1, "id", None) in SLOT_2_3_LOCKED_IDS:
            rot_b = RotationPair(
                slot1=rot_b.slot2,
                slot2=rot_b.slot1,
                shared_links=rot_b.shared_links,
                shared_ki_links=rot_b.shared_ki_links,
                synergy_score=rot_b.synergy_score,
            )

        _ = (boss_target, language)
        tactical_summary = (
            f"Rotation A: {rot_a.slot1.name} + {rot_a.slot2.name} | "
            f"Rotation B: {rot_b.slot1.name} + {rot_b.slot2.name} | "
            f"Floaters: {', '.join(f.name for f in floaters)}"
        )

        from dokkan_scouter.ai.catalogs.support_catalog import get_recommended_support_items

        rec_items = [
            str(it["name"])
            for it in get_recommended_support_items(boss_stage=boss_stage)
            if it.get("name")
        ]
        return TeamRecommendation(
            leader=leader,
            friend_leader=friend,
            rotation_a=rot_a,
            rotation_b=rot_b,
            floaters=floaters,
            all_cards=cards[:6],
            tactical_analysis=tactical_summary,
            recommended_items=rec_items,
            ai_reasoning=None,
            boss_stage=boss_stage,
        )

    def build_best_team_for_batch(
        self,
        candidate_pool: list[DokkanCard],
        batch: Any,
        attempt: int = 1,
        boss_target: str | None = None,
        language: str = "it",
    ) -> TeamRecommendation:
        from dokkan_scouter.ai.solver.mission_solver import MissionBundler

        eligible = MissionBundler.filter_cards_for_batch(batch, candidate_pool)
        if len(eligible) < 6:
            eligible = candidate_pool[:]
        if len(eligible) < 6:
            raise ValueError(f"Need at least 6 cards in pool, only {len(eligible)} found.")

        leaders = sorted(
            eligible,
            key=lambda c: rate_leader_for_batch(c, batch),
            reverse=True,
        )
        chosen_leader = leaders[(attempt - 1) % min(len(leaders), 3)]

        remaining = [c for c in eligible if c.id != chosen_leader.id]
        remaining_sorted = sorted(
            remaining,
            key=lambda c: rate_sub_unit(c, chosen_leader),
            reverse=True,
        )

        if attempt > 1 and len(remaining_sorted) > 5:
            shift = (attempt - 1) % (len(remaining_sorted) - 4)
            top_subs = remaining_sorted[shift : shift + 5]
        else:
            top_subs = remaining_sorted[:5]

        chosen_team = [chosen_leader, *top_subs]
        if len(chosen_team) < 6:
            chosen_team = eligible[:6]

        return self.build_team_plan(chosen_team, boss_target=boss_target, language=language)

    # =========================================================================
    # CONSTRAINT SOLVER DELEGATION
    # =========================================================================

    def evaluate_card_against_boss(
        self,
        card: DokkanCard,
        leader: DokkanCard,
        boss_stage: BossStage | None = None,
        selected_team: list[DokkanCard] | None = None,
    ) -> CandidateEvaluation:
        ev = self.solver.evaluate_card(
            card, leader, boss_stage=boss_stage, selected_team=selected_team
        )
        base_s1 = self.solver.is_slot1_viable(card, boss_stage)
        ev.base_slot1_viable = base_s1
        if not base_s1:
            ev.counter_points = [
                cp
                for cp in ev.counter_points
                if "Base Form is Slot 1 viable" not in cp
                and "Slot 1 viable (guaranteed survival" not in cp
            ]

        if ev.lead_boost_pct >= 200.0:
            if "Full 200% Leader Skill coverage" not in ev.counter_points:
                ev.counter_points.append("Full 200% Leader Skill coverage")
        elif ev.lead_boost_pct >= 150.0:
            lead_tag = f"{int(ev.lead_boost_pct)}% Leader Skill coverage"
            if lead_tag not in ev.counter_points:
                ev.counter_points.append(lead_tag)

        return ev

    def get_top_candidates(
        self,
        candidate_pool: list[DokkanCard],
        leader: DokkanCard,
        boss_stage: BossStage | None = None,
        top_k: int = 5,
        exclude_ids: set[int] | None = None,
    ) -> list[CandidateEvaluation]:
        return self.solver.get_shortlist(
            candidate_pool=candidate_pool,
            leader=leader,
            boss_stage=boss_stage,
            exclude_ids=exclude_ids,
            top_k=top_k,
        )

    # =========================================================================
    # OPTIMAL TEAM SYNTHESIS & ORCHESTRATION
    # =========================================================================

    def select_best_team_for_boss(
        self,
        candidate_pool: list[DokkanCard],
        boss_stage: BossStage | None = None,
        forced_leader: DokkanCard | None = None,
        language: str = "it",
        failure_report: FailureReport | None = None,
        mission_batch: Any | None = None,
        excluded_ids: set[int] | None = None,
        friend_pool: list[DokkanCard] | None = None,
    ) -> tuple[TeamRecommendation, list[CandidateEvaluation]]:
        _ = failure_report
        eff_friend_pool = friend_pool if friend_pool is not None else list(candidate_pool)
        if excluded_ids:
            candidate_pool = [c for c in candidate_pool if c.card_id not in excluded_ids]
        if len(candidate_pool) < 6:
            raise ValueError(f"Need at least 6 cards in pool, found {len(candidate_pool)}")

        solver_res: ConstraintSolverResult = self.solver.solve(
            candidate_pool=candidate_pool,
            boss_stage=boss_stage,
            forced_leader=forced_leader,
            mission_batch=mission_batch,
            friend_pool=eff_friend_pool,
        )
        team_cards: list[DokkanCard] = list(solver_res.team_cards)
        shortlist: list[CandidateEvaluation] = list(solver_res.shortlist)

        boss_target_str = boss_stage.stage_name if boss_stage else None
        team_rec = self.build_team_plan(
            team_cards,
            boss_target=boss_target_str,
            language=language,
            friend_leader=solver_res.effective_friend_leader,
            candidate_pool=eff_friend_pool,
            boss_stage=boss_stage,
        )
        if mission_batch is not None:
            team_rec.target_missions = list(getattr(mission_batch, "missions", []))
            team_rec.mission_summary = getattr(mission_batch, "summary", "")
            if getattr(mission_batch, "requires_no_items", False):
                team_rec.recommended_items = []

        logger.info(
            "[TeamBuilder] Optimal Team Selection: leader=%s (%s) | team_ids=%s",
            team_cards[0].name,
            team_cards[0].id,
            [c.id for c in team_cards],
        )

        return team_rec, shortlist

    def build_team(
        self,
        candidate_pool: list[DokkanCard],
        boss_stage: BossStage | None = None,
        forced_leader: DokkanCard | None = None,
        language: str = "it",
        failure_report: FailureReport | None = None,
        mission_batch: Any | None = None,
        friend_pool: list[DokkanCard] | None = None,
    ) -> tuple[TeamRecommendation, list[CandidateEvaluation]]:
        """Synthesizes the optimal team for a challenge stage (contract method)."""
        return self.select_best_team_for_boss(
            candidate_pool=candidate_pool,
            boss_stage=boss_stage,
            forced_leader=forced_leader,
            language=language,
            failure_report=failure_report,
            mission_batch=mission_batch,
            friend_pool=friend_pool,
        )


def build_team(*args: Any, **kwargs: Any) -> tuple[TeamRecommendation, list[CandidateEvaluation]]:
    """Synthesizes the optimal team for a challenge stage (module convenience function)."""
    return TeamBuilder().build_team(*args, **kwargs)


__all__ = [
    "TeamBuilder",
    "build_team",
]
