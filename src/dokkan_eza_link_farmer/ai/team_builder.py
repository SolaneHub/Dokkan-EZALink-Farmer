from __future__ import annotations

import copy
import json
import logging
import os
from typing import TYPE_CHECKING, Any

from dokkan_eza_link_farmer.ai.card_models import (
    DokkanCard,
    RotationPair,
    TeamRecommendation,
)
from dokkan_eza_link_farmer.ai.formatters import (
    format_card_for_strategy,
    format_stage_tactical_briefing,
    format_team_summary_table,
    generate_deterministic_tactical_guide,
)
from dokkan_eza_link_farmer.ai.llm_advisor import (
    FailureReport,
    consult_ollama_advisor,
    is_ai_advisor_enabled,
)
from dokkan_eza_link_farmer.ai.solver import (
    CandidateEvaluation,
    DokkanConstraintSolver,
)
from dokkan_eza_link_farmer.ai.synergy import (
    optimize_rotations_for_team,
    rate_leader_for_batch,
    rate_sub_unit,
    select_best_friend_leader,
)
from dokkan_eza_link_farmer.ai.tactical_dictionary import SLOT_2_3_LOCKED_IDS
from dokkan_eza_link_farmer.integrations.dokkandb_client import DokkanDBClient

if TYPE_CHECKING:
    from dokkan_eza_link_farmer.ai.boss_models import BossStage
    from dokkan_eza_link_farmer.ai.client import DokkanAIClient
    from dokkan_eza_link_farmer.ai.solver import ConstraintSolverResult

logger = logging.getLogger(__name__)


class TeamBuilder:
    """Combines high-speed algorithmic constraint solving with local Ollama AI

    (DeepSeek-R1 / Qwen) tactical reasoning for Red Zone & Blue Zone challenge stages.
    """

    def __init__(
        self,
        dokkandb: DokkanDBClient | None = None,
        ai_client: DokkanAIClient | None = None,
        solver: DokkanConstraintSolver | None = None,
        settings_path: str = "config/settings.yaml",
    ) -> None:
        self.dokkandb = dokkandb or DokkanDBClient()
        self.ai_client = ai_client
        self.solver = solver or DokkanConstraintSolver(dokkandb=self.dokkandb)
        self.settings_path = settings_path

    # =========================================================================
    # TEAM RECOMMENDATION & STRATEGY
    # =========================================================================

    def build_team_plan(
        self,
        cards: list[DokkanCard],
        boss_target: str | None = None,
        language: str = "it",
        generate_tactics: bool = False,
        friend_leader: DokkanCard | None = None,
        candidate_pool: list[DokkanCard] | None = None,
        boss_stage: Any = None,
        ai_client: DokkanAIClient | None = None,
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

        def _label_card(c: DokkanCard) -> str:
            badge = (
                " [Friend Leader]"
                if (c is friend or getattr(c, "is_friend_leader", False))
                else (" [Leader]" if c is leader else "")
            )
            return f"{format_card_for_strategy(c)}{badge}"

        is_it = language == "it"
        summary_lines = [
            (
                f"- Leader Skill attiva: {leader.full_name} ({leader.leader_skill})"
                if is_it
                else f"- Active Leader Skill: {leader.full_name} ({leader.leader_skill})"
            ),
            (
                f"- Rotazione A: Slot 1 [{_label_card(rot_a.slot1)}] + Slot 2 [{_label_card(rot_a.slot2)}] (Link: {', '.join(rot_a.shared_links)})"
                if is_it
                else f"- Rotation A: Slot 1 [{_label_card(rot_a.slot1)}] + Slot 2 [{_label_card(rot_a.slot2)}] (Links: {', '.join(rot_a.shared_links)})"
            ),
            (
                f"- Rotazione B: Slot 1 [{_label_card(rot_b.slot1)}] + Slot 2 [{_label_card(rot_b.slot2)}] (Link: {', '.join(rot_b.shared_links)})"
                if is_it
                else f"- Rotation B: Slot 1 [{_label_card(rot_b.slot1)}] + Slot 2 [{_label_card(rot_b.slot2)}] (Links: {', '.join(rot_b.shared_links)})"
            ),
            f"- Floaters (Slot 3): {', '.join(_label_card(f) for f in floaters)}",
        ]
        summary_text = "\n".join(summary_lines)

        tactical_guide = ""
        ai_reasoning: str | None = None
        active_client = ai_client or self.ai_client

        if generate_tactics and active_client and active_client.is_available():
            try:
                tactical_guide, ai_reasoning = active_client.analyze_team_strategy(
                    team_summary=summary_text,
                    boss_info=boss_target,
                    language=language,
                )
            except Exception as e:
                logger.warning(f"AI strategy generation skipped due to error: {e}")

        if not tactical_guide:
            tactical_guide = generate_deterministic_tactical_guide(
                rot_a=rot_a,
                rot_b=rot_b,
                floaters=floaters,
                leader=leader,
                friend=friend,
                boss_stage=boss_stage,
                language=language,
            )

        return TeamRecommendation(
            leader=leader,
            friend_leader=friend,
            rotation_a=rot_a,
            rotation_b=rot_b,
            floaters=floaters,
            all_cards=cards[:6],
            tactical_analysis=tactical_guide,
            recommended_items=["Whis", "Ghost Usher", "Princess Snake"],
            ai_reasoning=ai_reasoning,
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
        from dokkan_eza_link_farmer.ai.mission_solver import MissionBundler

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
        ai_client: DokkanAIClient | None = None,
        use_ai_advisor: bool | None = False,
        generate_tactics: bool = False,
        mission_batch: Any | None = None,
        excluded_ids: set[int] | None = None,
    ) -> tuple[TeamRecommendation, list[CandidateEvaluation]]:
        if excluded_ids:
            candidate_pool = [c for c in candidate_pool if c.card_id not in excluded_ids]
        if len(candidate_pool) < 6:
            raise ValueError(f"Need at least 6 cards in pool, found {len(candidate_pool)}")

        solver_res: ConstraintSolverResult = self.solver.solve(
            candidate_pool=candidate_pool,
            boss_stage=boss_stage,
            forced_leader=forced_leader,
            mission_batch=mission_batch,
        )
        team_cards: list[DokkanCard] = list(solver_res.team_cards)
        shortlist: list[CandidateEvaluation] = list(solver_res.shortlist)
        advisor_reason: str | None = None

        client = ai_client or self.ai_client
        should_consult = False
        if use_ai_advisor is not None:
            should_consult = use_ai_advisor
        elif (
            client
            and hasattr(client, "config")
            and client.config
            and getattr(client.config, "enabled", False)
        ) or is_ai_advisor_enabled(self.ai_client, self.settings_path):
            should_consult = True

        if should_consult and boss_stage is not None and len(team_cards) >= 6:
            current_5 = team_cards[:5]
            leader = team_cards[0]

            cand1_ev = self.evaluate_card_against_boss(
                team_cards[5], leader, boss_stage=boss_stage, selected_team=current_5
            )
            raw_eval_candidates = [cand1_ev]
            for ev in shortlist:
                if len(raw_eval_candidates) >= 5:
                    break
                if ev.card.id != cand1_ev.card.id:
                    raw_eval_candidates.append(ev)

            eval_candidates = raw_eval_candidates
            if mission_batch is not None:
                required_categories = getattr(mission_batch, "required_categories", [])
                for req_count, cat_name in required_categories:
                    cat_lower = cat_name.strip().lower()
                    current_count = sum(
                        1
                        for tc in current_5
                        if any(c_cat.strip().lower() == cat_lower for c_cat in tc.categories)
                    )
                    deficit = req_count - current_count
                    if deficit > 0:
                        filtered = [
                            ev
                            for ev in eval_candidates
                            if any(
                                c_cat.strip().lower() == cat_lower for c_cat in ev.card.categories
                            )
                        ]
                        if filtered:
                            eval_candidates = filtered
                        logger.info(
                            f"[TeamBuilder] Mission deficit for '{cat_name}' (needed: {req_count}, current_5: {current_count}). "
                            f"Filtered candidates to {len(eval_candidates)} matching cards."
                        )

            chosen_card, reason = consult_ollama_advisor(
                top_candidates=eval_candidates,
                current_team=current_5,
                boss_stage=boss_stage,
                ai_client=client,
                failure_report=failure_report,
                mission_batch=mission_batch,
                settings_path=self.settings_path,
            )
            advisor_reason = reason
            team_cards[5] = chosen_card

            active_ids = {c.id for c in team_cards}
            shortlist = [ev for ev in eval_candidates if ev.card.id not in active_ids]
            for ev in solver_res.shortlist:
                if len(shortlist) >= 5:
                    break
                if ev.card.id not in active_ids and not any(
                    s.card.id == ev.card.id for s in shortlist
                ):
                    shortlist.append(ev)

        boss_target_str = (
            format_stage_tactical_briefing(boss_stage, language=language) if boss_stage else None
        )
        team_rec = self.build_team_plan(
            team_cards,
            boss_target=boss_target_str,
            language=language,
            generate_tactics=generate_tactics,
            candidate_pool=candidate_pool,
            boss_stage=boss_stage,
            ai_client=client,
        )
        if mission_batch is not None:
            team_rec.target_missions = list(getattr(mission_batch, "missions", []))
            team_rec.mission_summary = getattr(mission_batch, "summary", "")
            if getattr(mission_batch, "requires_no_items", False):
                team_rec.recommended_items = []

        if advisor_reason:
            team_rec.ai_reasoning = advisor_reason

        table_str = format_team_summary_table(team_cards)
        logger.info(f"\n[TeamBuilder] Optimal Team Selection:\n{table_str}\n")

        return team_rec, shortlist

    def build_team(
        self,
        candidate_pool: list[DokkanCard],
        boss_stage: BossStage | None = None,
        forced_leader: DokkanCard | None = None,
        language: str = "it",
        failure_report: FailureReport | None = None,
        ai_client: DokkanAIClient | None = None,
        use_ai_advisor: bool | None = False,
        generate_tactics: bool = False,
        mission_batch: Any | None = None,
    ) -> tuple[TeamRecommendation, list[CandidateEvaluation]]:
        """Synthesizes the optimal team for a challenge stage (contract method)."""
        return self.select_best_team_for_boss(
            candidate_pool=candidate_pool,
            boss_stage=boss_stage,
            forced_leader=forced_leader,
            language=language,
            failure_report=failure_report,
            ai_client=ai_client,
            use_ai_advisor=use_ai_advisor,
            generate_tactics=generate_tactics,
            mission_batch=mission_batch,
        )

    # =========================================================================
    # USER BOX LOADER HELPER
    # =========================================================================

    @staticmethod
    def load_catalog_pool(
        dokkandb: DokkanDBClient,
        category_ids: list[int] | set[int] | None = None,
        required_category_names: list[str] | None = None,
        excluded_ids: set[int] | None = None,
        max_unfiltered_candidates: int = 180,
        region: str = "glb",
    ) -> list[DokkanCard]:
        """Pre-filters playable catalog stubs and selectively hydrates them with local cache."""
        from concurrent.futures import ThreadPoolExecutor

        target_cats: set[int] = {int(c) for c in (category_ids or [])}
        if required_category_names:
            target_cats.update(
                dokkandb.resolve_category_ids(required_category_names, region=region)
            )

        all_stubs = dokkandb.get_playable_catalog(category_ids=None, region=region)
        excluded = excluded_ids or set()

        def _stub_id(raw: dict[str, Any]) -> int:
            try:
                return int(raw.get("id") or raw.get("card_id") or 0)
            except (TypeError, ValueError):
                return 0

        def _stub_cats(raw: dict[str, Any]) -> set[int]:
            cats: set[int] = set()
            for c in raw.get("category_ids") or raw.get("categories") or []:
                if isinstance(c, dict) and c.get("id") is not None:
                    cats.add(int(c["id"]))
                elif isinstance(c, (int, str)) and str(c).isdigit():
                    cats.add(int(c))
            return cats

        non_excluded = [s for s in all_stubs if (cid := _stub_id(s)) > 0 and cid not in excluded]
        if target_cats:
            selected_stubs = [s for s in non_excluded if _stub_cats(s) & target_cats]
        else:
            sorted_stubs = sorted(
                non_excluded,
                key=lambda s: str(s.get("open_at_update") or s.get("open_at") or ""),
                reverse=True,
            )
            cards_dir = os.path.join(dokkandb.cache_dir, "cards")
            reg_lower = region.lower()
            top_stubs = sorted_stubs[:max_unfiltered_candidates]
            top_ids = {_stub_id(s) for s in top_stubs}
            cached_extras = [
                s
                for s in sorted_stubs[max_unfiltered_candidates:]
                if os.path.exists(os.path.join(cards_dir, f"card_{_stub_id(s)}_{reg_lower}.json"))
                and _stub_id(s) not in top_ids
            ]
            selected_stubs = top_stubs + cached_extras

        if not selected_stubs:
            return []

        def _hydrate_one(stub: dict[str, Any]) -> DokkanCard | None:
            cid = _stub_id(stub)
            try:
                full = dokkandb.get_card(cid, region=region)
                dokkandb.get_card_stats_with_hp(cid, region=region)
                dokkandb.get_card_calculator_passive(cid, region=region)
                merged = {**stub, **full} if isinstance(full, dict) else stub
                return DokkanCard.from_dokkandb(merged)
            except Exception as e:
                logger.debug(f"Failed hydrating catalog card {cid}: {e}")
                return None

        with ThreadPoolExecutor(max_workers=8) as pool:
            cards = [c for c in pool.map(_hydrate_one, selected_stubs) if c is not None]

        all_link_ids = sorted(
            {
                int(lid)
                for c in cards
                for lid in (getattr(c, "link_ids", None) or [])
                if int(lid) > 0
            }
        )
        if all_link_ids:
            try:
                dokkandb.get_link_skills_lv10(all_link_ids, region=region)
            except Exception as e:
                logger.debug(f"Prefetching link skills failed: {e}")

        return cards

    @staticmethod
    def load_user_box(
        box_path: str | None = None,
        dokkandb: DokkanDBClient | None = None,
    ) -> list[DokkanCard]:
        del dokkandb
        from dokkan_eza_link_farmer.ai.syncer import DokkanSyncer
        from dokkan_eza_link_farmer.core.system_tools import AppPaths

        box_path = box_path or AppPaths.get_user_box_path()
        if not os.path.exists(box_path):
            raise FileNotFoundError(
                f"Box file {box_path} not found. Run a box scan first or check your box path."
            )

        with open(box_path, encoding="utf-8") as f:
            try:
                data = json.load(f)
            except json.JSONDecodeError as exc:
                raise ValueError(f"Corrupted JSON in box file {box_path}: {exc}") from exc

        if not isinstance(data, dict):
            raise TypeError(
                f"Corrupted box file {box_path}: expected JSON object, got {type(data).__name__}."
            )
        if data.get("schema_version") != 3:
            raise ValueError(
                f"Unsupported box schema in {box_path}: "
                f"expected schema_version == 3, got {data.get('schema_version')!r}."
            )
        if not isinstance(data.get("cards"), list):
            raise TypeError(f"Corrupted box file {box_path}: 'cards' must be a list.")

        card_dicts = data.get("cards", [])
        syncer = DokkanSyncer()

        cards: list[DokkanCard] = []
        for c in card_dicts:
            if not isinstance(c, dict):
                continue
            try:
                cards.append(DokkanCard.from_dict(c))
            except Exception:
                try:
                    cards.append(syncer.build_dokkan_card(c))
                except Exception as inner_e:
                    logger.debug(f"Failed parsing card {c.get('id')}: {inner_e}")

        if not cards:
            raise ValueError(
                f"Box file {box_path} contains 0 valid cards. Run a box scan or check the file."
            )

        logger.info(f"Loaded {len(cards)} cards from {box_path}")
        return cards


def build_team(*args: Any, **kwargs: Any) -> tuple[TeamRecommendation, list[CandidateEvaluation]]:
    """Synthesizes the optimal team for a challenge stage (module convenience function)."""
    return TeamBuilder().build_team(*args, **kwargs)


__all__ = [
    "TeamBuilder",
    "build_team",
]
