from __future__ import annotations

import copy
import json
import logging
import os
from typing import TYPE_CHECKING, Any, cast

from dokkan_eza_link_farmer.ai.catalogs.tactical_dictionary import SLOT_2_3_LOCKED_IDS
from dokkan_eza_link_farmer.ai.combat.rotations import (
    optimize_rotations_for_team,
    select_best_friend_leader,
)
from dokkan_eza_link_farmer.ai.combat.synergy import rate_leader_for_batch, rate_sub_unit
from dokkan_eza_link_farmer.ai.models.card_models import DokkanCard
from dokkan_eza_link_farmer.ai.models.team_models import RotationPair, TeamRecommendation
from dokkan_eza_link_farmer.ai.parsers.passive_parser import calculate_team_conditional_defense
from dokkan_eza_link_farmer.ai.parsers.passive_text_rules import BEFORE_RECEIVING_PATTERNS
from dokkan_eza_link_farmer.ai.solver.engine import (
    CandidateEvaluation,
    DokkanConstraintSolver,
)
from dokkan_eza_link_farmer.integrations.dokkandb.client import DokkanDBClient

if TYPE_CHECKING:
    from dokkan_eza_link_farmer.ai.endgame.telemetry import FailureReport
    from dokkan_eza_link_farmer.ai.models.boss_models import BossStage
    from dokkan_eza_link_farmer.ai.solver.engine import ConstraintSolverResult

logger = logging.getLogger(__name__)


class TeamBuilder:
    """Deterministic algorithmic constraint solver and rotation optimizer for challenge stages."""

    def __init__(
        self,
        dokkandb: DokkanDBClient | None = None,
        solver: DokkanConstraintSolver | None = None,
        settings_path: str = "config/settings.yaml",
    ) -> None:
        self.dokkandb = dokkandb or DokkanDBClient()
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

        from dokkan_eza_link_farmer.ai.catalogs.support_catalog import get_recommended_support_items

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
        from dokkan_eza_link_farmer.ai.solver.mission_solver import MissionBundler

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
        *,
        strict_category_filter: bool = True,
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
            raw_cats: list[Any] = raw.get("category_ids") or raw.get("categories") or []
            for c in raw_cats:
                if isinstance(c, dict):
                    c_dict = cast("dict[str, Any]", c)
                    if c_dict.get("id") is not None:
                        cats.add(int(c_dict["id"]))
                elif isinstance(c, (int, str)) and str(c).isdigit():
                    cats.add(int(c))
            return cats

        non_excluded = [s for s in all_stubs if (cid := _stub_id(s)) > 0 and cid not in excluded]
        if target_cats and strict_category_filter:
            selected_stubs = [s for s in non_excluded if _stub_cats(s) & target_cats]
        else:
            sorted_stubs = sorted(
                non_excluded,
                key=lambda s: str(s.get("open_at_update") or s.get("open_at") or ""),
                reverse=True,
            )
            cards_dir = os.path.join(dokkandb.cache_dir, "cards")
            reg_lower = region.lower()
            cat_stubs = (
                [s for s in non_excluded if _stub_cats(s) & target_cats] if target_cats else []
            )
            seen_ids = {_stub_id(s) for s in cat_stubs}
            top_stubs = [
                s for s in sorted_stubs[:max_unfiltered_candidates] if _stub_id(s) not in seen_ids
            ]
            seen_ids.update(_stub_id(s) for s in top_stubs)
            cached_extras = [
                s
                for s in sorted_stubs[max_unfiltered_candidates:]
                if os.path.exists(os.path.join(cards_dir, f"card_{_stub_id(s)}_{reg_lower}.json"))
                and _stub_id(s) not in seen_ids
            ]
            selected_stubs = cat_stubs + top_stubs + cached_extras

        if not selected_stubs:
            return []

        import time

        cards_dir = os.path.join(dokkandb.cache_dir, "cards")
        reg_lower = region.lower()
        cached_stubs: list[dict[str, Any]] = []
        uncached_stubs: list[dict[str, Any]] = []
        for stub in selected_stubs:
            cid = _stub_id(stub)
            if os.path.exists(os.path.join(cards_dir, f"card_{cid}_{reg_lower}.json")):
                cached_stubs.append(stub)
            else:
                uncached_stubs.append(stub)

        def _hydrate_sub_forms(merged: dict[str, Any]) -> None:
            name_str = str(merged.get("name") or "")
            pass_str = str(
                merged.get("eza_passive_skill_description")
                or merged.get("passive_skill_description")
                or ""
            )
            has_standby = bool(
                merged.get("standby_skill_name") or merged.get("standby_skill_effect")
            )
            if " + " not in name_str and "reversible" not in pass_str.lower() and not has_standby:
                return
            for raw_tid in cast("list[Any]", merged.get("transformation_ids") or []):
                if str(raw_tid).isdigit() and (tid := int(raw_tid)) > 0:
                    dokkandb.get_card(tid, region=region)
                    dokkandb.get_card_stats_with_hp(tid, region=region)
                    dokkandb.get_card_calculator_passive(tid, region=region)

        def _hydrate_cached(stub: dict[str, Any]) -> DokkanCard | None:
            cid = _stub_id(stub)
            try:
                full = dokkandb.get_card(cid, region=region)
                dokkandb.get_card_stats_with_hp(cid, region=region)
                dokkandb.get_card_calculator_passive(cid, region=region)
                merged = {**stub, **full} if isinstance(full, dict) else stub
                _hydrate_sub_forms(merged)
                return DokkanCard.from_dokkandb(merged)
            except (OSError, ValueError, TypeError, KeyError, AttributeError) as e:
                logger.debug(f"Failed hydrating cached card {cid}: {e}")
                return None

        cards: list[DokkanCard] = []
        hydrated_count = 0
        if cached_stubs:
            with ThreadPoolExecutor(max_workers=4) as pool:
                for card_obj in pool.map(_hydrate_cached, cached_stubs):
                    if card_obj is not None:
                        cards.append(card_obj)
                        hydrated_count += 1

        consecutive_blocked = 0
        blocked_status: int | None = None
        for idx, stub in enumerate(uncached_stubs):
            cid = _stub_id(stub)
            try:
                full = dokkandb.get_card(cid, region=region)
                status = getattr(dokkandb, "last_http_status", None)
                if full is None and status in (403, 429):
                    consecutive_blocked += 1
                    blocked_status = int(status)
                    if consecutive_blocked >= 5:
                        logger.warning(
                            f"Aborting card hydration after {consecutive_blocked} consecutive "
                            f"HTTP {blocked_status} responses from DokkanDB."
                        )
                        break
                    continue
                consecutive_blocked = 0
                if isinstance(full, dict):
                    dokkandb.get_card_stats_with_hp(cid, region=region)
                    dokkandb.get_card_calculator_passive(cid, region=region)
                    merged_full = {**stub, **full}
                    _hydrate_sub_forms(merged_full)
                    cards.append(DokkanCard.from_dokkandb(merged_full))
                    hydrated_count += 1
                else:
                    cards.append(DokkanCard.from_dokkandb(stub))
                if idx + 1 < len(uncached_stubs) and status is not None:
                    time.sleep(0.05)
            except (OSError, ValueError, TypeError, KeyError, AttributeError) as e:
                logger.debug(f"Failed hydrating catalog card {cid}: {e}")

        if blocked_status in (403, 429) and hydrated_count < 6:
            raise RuntimeError(
                f"DokkanDB API blocked card detail requests (HTTP {blocked_status}) and only "
                f"{hydrated_count} hydrated cards are available in local cache ({cards_dir}). "
                f"Wait for rate-limit/WAF cooldown or restore your local card cache."
            )

        all_link_ids: list[int] = sorted(
            {
                int(lid)
                for c in cards
                for lid in (
                    *cast("list[Any]", getattr(c, "link_ids", None) or []),
                    *(
                        tlid
                        for t in (getattr(c, "transformations", None) or ())
                        for tlid in (getattr(t, "link_ids", None) or ())
                    ),
                )
                if int(lid) > 0
            }
        )
        if all_link_ids:
            try:
                dokkandb.get_link_skills_lv10(all_link_ids, region=region)
            except (OSError, ValueError, TypeError, KeyError, AttributeError) as e:
                logger.debug(f"Prefetching link skills failed: {e}")

        return cards

    @staticmethod
    def load_user_box(
        box_path: str | None = None,
        dokkandb: DokkanDBClient | None = None,
    ) -> list[DokkanCard]:
        del dokkandb
        from dokkan_eza_link_farmer.ai.catalogs.syncer import DokkanSyncer
        from dokkan_eza_link_farmer.core.system_tools import (
            AppPaths,
            validate_schema_version,
        )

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

        data = validate_schema_version(data, source=box_path)
        if not isinstance(data.get("cards"), list):
            raise TypeError(f"Corrupted box file {box_path}: 'cards' must be a list.")

        card_dicts: list[Any] = data.get("cards", [])
        syncer = DokkanSyncer()

        cards: list[DokkanCard] = []
        for c in card_dicts:
            if not isinstance(c, dict):
                continue
            c_dict = cast("dict[str, Any]", c)
            try:
                cards.append(DokkanCard.from_dict(c_dict))
            except (ValueError, TypeError, KeyError, AttributeError):
                try:
                    cards.append(syncer.build_dokkan_card(c_dict))
                except (ValueError, TypeError, KeyError, AttributeError) as inner_e:
                    logger.debug(f"Failed parsing card {c_dict.get('id')}: {inner_e}")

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
