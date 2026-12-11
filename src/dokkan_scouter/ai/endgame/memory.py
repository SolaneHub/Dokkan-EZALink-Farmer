"""Episodic Memory and Post-Defeat Decision Tree for Dokkan AI Endgame Runner.

Provides:
- EpisodicMemory with atomic persistence via AppPaths.get_ai_memory_path():
  * Rule 0: Friend Leader (Slot 7) Bad RNG -> InstantRetry with unchanged team.
  * Rule 1: Boss HP < 20% in Final Phase -> InstantRetry (Tactical RNG).
  * Rule 2: 3 consecutive defeats on Turns 1-2 -> Leader Demotion to 2nd best leader in box.
  * Rule 3: Surgical single-card replacement of unit with maximum death_penalty,
    including Orphan Partner link check: if shared links < 3, force replacement with
    >= 4 links or execute a Pair Swap fallback.
"""

from __future__ import annotations

import contextlib
import json
import logging
import os
import tempfile
import time
from pathlib import Path
from typing import TYPE_CHECKING, Any, cast

from dokkan_scouter.ai.combat.card_heuristics import (
    evaluate_kit_power,
    is_covered_by_leader,
    is_slot1_viable,
)
from dokkan_scouter.ai.endgame.telemetry import PostDefeatDecision
from dokkan_scouter.ai.solver.engine import DokkanConstraintSolver
from dokkan_scouter.core.system_tools import AppPaths

if TYPE_CHECKING:
    from dokkan_scouter.ai.endgame.telemetry import CulpritAttribution, TurnSnapshot
    from dokkan_scouter.ai.models.boss_models import BossStage
    from dokkan_scouter.ai.models.card_models import DokkanCard

logger = logging.getLogger(__name__)


class EpisodicMemory:
    """
    Episodic memory tracking stage attempts, defeats, culprit death penalties,
    consecutive early defeat streaks, and executing the 3-tier post-defeat decision tree.
    Persisted atomically in AppPaths.get_ai_memory_path().
    """

    def __init__(self, cache_path: str | Path | None = None, ephemeral: bool = False) -> None:
        self.cache_path = (
            Path(cache_path) if cache_path is not None else Path(AppPaths.get_ai_memory_path())
        )
        self.ephemeral = ephemeral
        self._data: dict[str, Any] = {
            "updated_at": "",
            "stages": {},
        }
        self.load()

    def load(self) -> dict[str, Any]:
        """Loads episodic memory from cache_path if it exists."""
        if not self.cache_path.exists():
            self._data = {
                "updated_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
                "stages": {},
            }
            return self._data
        try:
            with open(self.cache_path, encoding="utf-8") as f:
                content = json.load(f)
        except (OSError, json.JSONDecodeError) as e:
            logger.warning(
                "Failed to load episodic memory from %s (%s); backing up and resetting.",
                self.cache_path,
                e,
            )
            with contextlib.suppress(OSError):
                self.cache_path.replace(
                    self.cache_path.with_suffix(f"{self.cache_path.suffix}.bak")
                )
            self._data = {
                "updated_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
                "stages": {},
            }
            return self._data

        if not isinstance(content, dict):
            logger.warning(
                "Invalid episodic memory in %s (expected JSON object, got %s); backing up and resetting.",
                self.cache_path,
                type(content).__name__,
            )
            with contextlib.suppress(OSError):
                self.cache_path.replace(
                    self.cache_path.with_suffix(f"{self.cache_path.suffix}.bak")
                )
            self._data = {
                "updated_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
                "stages": {},
            }
            return self._data

        validated = cast("dict[str, Any]", content)
        if isinstance(validated.get("stages"), dict):
            self._data = validated
        else:
            logger.warning(
                "Invalid episodic memory stages payload in %s; resetting to empty state.",
                self.cache_path,
            )
            self._data = {
                "updated_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
                "stages": {},
            }
        return self._data

    def save(self) -> None:
        """Atomically saves memory cache to JSON file (no-op if ephemeral)."""
        if self.ephemeral:
            return
        self._data["updated_at"] = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
        self.cache_path.parent.mkdir(parents=True, exist_ok=True)
        temp_file = None
        try:
            with tempfile.NamedTemporaryFile(
                mode="w",
                encoding="utf-8",
                dir=self.cache_path.parent,
                delete=False,
                suffix=".tmp",
            ) as tf:
                temp_file = tf.name
                json.dump(self._data, tf, indent=2)
            os.replace(temp_file, self.cache_path)
        except Exception:
            logger.exception("Failed to atomically write episodic memory")
            if temp_file and os.path.exists(temp_file):
                with contextlib.suppress(OSError):
                    os.remove(temp_file)
            raise

    def get_stage_data(self, stage_id: int) -> dict[str, Any]:
        """Returns the dictionary for a specific stage, initializing if absent."""
        s_id = str(stage_id)
        if s_id not in self._data.setdefault("stages", {}):
            self._data["stages"][s_id] = {
                "stage_id": stage_id,
                "event_name": "",
                "stage_name": "",
                "attempts": 0,
                "defeats": 0,
                "consecutive_early_defeats": 0,
                "current_leader_id": None,
                "card_death_penalties": {},
                "history": [],
            }
        return self._data["stages"][s_id]

    def get_death_penalties(self, stage_id: int) -> dict[int, float]:
        """Returns card death penalties mapping {card_id: float}."""
        stage_data = self.get_stage_data(stage_id)
        raw = stage_data.get("card_death_penalties", {})
        return {int(k): float(v) for k, v in raw.items()}

    def get_consecutive_early_defeats(self, stage_id: int) -> int:
        """Returns count of consecutive defeats on Turns 1-2."""
        stage_data = self.get_stage_data(stage_id)
        return int(stage_data.get("consecutive_early_defeats", 0))

    def record_defeat(
        self,
        stage_id: int,
        snapshot: TurnSnapshot,
        attribution: CulpritAttribution,
        decision: PostDefeatDecision,
        boss_stage: BossStage | None = None,
    ) -> None:
        """Records defeat in history and updates attempts/defeats stats."""
        stage_data = self.get_stage_data(stage_id)
        stage_data["attempts"] = stage_data.get("attempts", 0) + 1
        stage_data["defeats"] = stage_data.get("defeats", 0) + 1
        if boss_stage:
            stage_data["event_name"] = boss_stage.event_name
            stage_data["stage_name"] = boss_stage.stage_name

        history_entry = {
            "attempt": stage_data["attempts"],
            "turn": snapshot.turn_number,
            "phase": snapshot.boss_phase_index,
            "boss_hp_percent": snapshot.boss_hp_percent,
            "culprit_card_id": attribution.direct_culprit_id,
            "is_friend_leader": attribution.is_friend_leader,
            "decision": decision.action,
            "reason": decision.reason,
        }
        stage_data.setdefault("history", []).append(history_entry)
        self.save()

    def record_victory(
        self,
        stage_id: int,
        team: list[DokkanCard],
        boss_stage: BossStage | None = None,
        turns: int | None = None,
    ) -> None:
        """Records winning team and stage clear telemetry in episodic memory."""
        stage_data = self.get_stage_data(stage_id)
        stage_data["attempts"] = stage_data.get("attempts", 0) + 1
        stage_data["victories"] = stage_data.get("victories", 0) + 1
        stage_data["cleared"] = True
        stage_data["consecutive_early_defeats"] = 0
        stage_data["winning_team"] = [c.id for c in team]
        stage_data["winning_team_details"] = [
            {"id": c.id, "name": c.name, "element": c.element} for c in team
        ]
        if boss_stage:
            stage_data["event_name"] = boss_stage.event_name
            stage_data["stage_name"] = boss_stage.stage_name

        history_entry = {
            "attempt": stage_data["attempts"],
            "result": "Victory",
            "turns": turns,
            "team": [c.id for c in team],
            "timestamp": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        }
        stage_data.setdefault("history", []).append(history_entry)
        self.save()

    def get_winning_team(self, stage_id: int) -> list[int] | None:
        """Returns the list of winning card IDs if previously cleared."""
        stage_data = self.get_stage_data(stage_id)
        return stage_data.get("winning_team")

    def _find_second_best_leader(
        self,
        user_box: list[DokkanCard],
        current_leader: DokkanCard,
        solver: DokkanConstraintSolver | None = None,
        boss_stage: BossStage | None = None,
    ) -> DokkanCard | None:
        """Finds the 2nd best leader in user_box excluding the demoted current_leader."""
        eligible_leaders = [c for c in user_box if c.id != current_leader.id]
        if not eligible_leaders:
            return None

        scored_leaders: list[tuple[DokkanCard, float]] = []
        for c in eligible_leaders:
            l_score = 0.0
            if c.leader_spec:
                l_score += c.leader_spec.base_boost_pct * 0.2 + c.leader_spec.extra_boost_pct * 0.1
            elif "200%" in c.leader_skill:
                l_score += 40.0
            elif "170%" in c.leader_skill:
                l_score += 34.0
            elif "150%" in c.leader_skill:
                l_score += 20.0

            kit_power, _ = evaluate_kit_power(c)
            l_score += kit_power * 0.1

            if (solver and solver.is_slot1_viable(c)) or is_slot1_viable(c):
                l_score += 10.0

            # Consideration for boss stage matchup if stage is known
            if boss_stage and boss_stage.phases:
                final_elem = boss_stage.phases[-1].element
                l_score += DokkanConstraintSolver.check_type_matchup(c.element, final_elem) * 5.0

            # Count box coverage
            cov_count = 0
            for o in user_box:
                if o.id != c.id:
                    is_cov, boost, _ = is_covered_by_leader(o, c)
                    if is_cov and boost >= 150.0:
                        cov_count += 1
            l_score += min(cov_count, 5) * 5.0
            scored_leaders.append((c, l_score))

        scored_leaders.sort(key=lambda item: item[1], reverse=True)
        return scored_leaders[0][0] if scored_leaders else None

    def _decide_leader_demotion(
        self,
        stage_data: dict[str, Any],
        current_team: list[DokkanCard],
        user_box: list[DokkanCard],
        solver: DokkanConstraintSolver | None,
        boss_stage: BossStage | None,
    ) -> PostDefeatDecision:
        """Rule 2: 3 consecutive defeats on Turns 1-2 -> Leader Demotion."""
        current_leader = current_team[0]
        stage_data["consecutive_early_defeats"] = 0
        second_leader = self._find_second_best_leader(user_box, current_leader, solver, boss_stage)

        new_team: list[DokkanCard] = []
        if solver and second_leader:
            try:
                res = solver.solve(user_box, boss_stage=boss_stage, forced_leader=second_leader)
                new_team = res.team_cards
            except (ValueError, TypeError, KeyError, RuntimeError, LookupError) as e:
                logger.warning("Solver failed during leader demotion: %s", e)
                new_team = [second_leader] + [
                    c for c in current_team if c.id not in (current_leader.id, second_leader.id)
                ]
        elif second_leader:
            new_team = [second_leader] + [
                c for c in current_team if c.id not in (current_leader.id, second_leader.id)
            ]
        else:
            new_team = list(current_team)

        if len(new_team) < 6:
            for c in user_box:
                if c.id not in {x.id for x in new_team}:
                    new_team.append(c)
                    if len(new_team) == 6:
                        break

        stage_data["current_leader_id"] = second_leader.id if second_leader else current_leader.id
        return PostDefeatDecision(
            action="DemoteLeader",
            team=new_team,
            replaced_card_ids=[current_leader.id],
            new_card_ids=[second_leader.id] if second_leader else [],
            demoted_leader_id=current_leader.id,
            new_leader_id=second_leader.id if second_leader else None,
            reason=f"3 consecutive early defeats on Turns 1-2: Demoted leader {current_leader.name} -> switched to {second_leader.name if second_leader else 'Unknown'}",
        )

    def _resolve_culprit_and_partner(
        self,
        stage_data: dict[str, Any],
        snapshot: TurnSnapshot,
        attribution: CulpritAttribution,
        current_team: list[DokkanCard],
    ) -> tuple[DokkanCard, bool, DokkanCard | None]:
        """Updates death penalties and resolves (culprit, is_floater, partner)."""
        penalties = stage_data.setdefault("card_death_penalties", {})
        for card_id, share in attribution.vulnerability_shares.items():
            s_cid = str(card_id)
            penalties[s_cid] = round(penalties.get(s_cid, 0.0) + share, 2)

        culprit_candidate: DokkanCard | None = None
        max_pen = -1.0
        for c in current_team:
            pen = float(penalties.get(str(c.id), penalties.get(c.id, 0.0)))
            if pen > max_pen:
                max_pen = pen
                culprit_candidate = c

        if max_pen <= 0.0 and attribution.direct_culprit_id is not None:
            for c in current_team:
                if c.id == attribution.direct_culprit_id:
                    culprit_candidate = c
                    break

        culprit = culprit_candidate or current_team[-1]
        is_floater = False
        partner: DokkanCard | None = None

        if snapshot.active_rotation and len(snapshot.active_rotation) >= 3:
            if culprit.id == snapshot.active_rotation[2].id:
                is_floater = True
            elif culprit.id == snapshot.active_rotation[0].id:
                partner = snapshot.active_rotation[1]
            elif culprit.id == snapshot.active_rotation[1].id:
                partner = snapshot.active_rotation[0]

        if not is_floater and partner is None:
            best_partner = None
            best_links = 0
            for c in current_team:
                if c.id != culprit.id:
                    shared = len(set(c.links) & set(culprit.links))
                    if shared > best_links:
                        best_links = shared
                        best_partner = c
            if best_links >= 3:
                partner = best_partner
            else:
                is_floater = True

        return (culprit, is_floater, partner)

    def _get_surgical_candidates(
        self,
        current_team: list[DokkanCard],
        user_box: list[DokkanCard],
        solver: DokkanConstraintSolver | None,
    ) -> list[DokkanCard]:
        """Returns eligible replacement candidates (>= 170% lead boost, fallback to available_box)."""
        leader = current_team[0]
        available_box = [c for c in user_box if c.id not in {x.id for x in current_team}]

        def get_boost(card: DokkanCard) -> float:
            if solver:
                filtered = solver.filter_by_leader_skill([card], leader, min_pct=170.0)
                if filtered:
                    return filtered[0][1]
            is_cov, boost, _ = is_covered_by_leader(card, leader)
            return boost if is_cov else 0.0

        main_lead_cats: set[int] = (
            set(leader.leader_spec.main_category_ids)
            if leader.leader_spec and leader.leader_spec.main_category_ids
            else set()
        )
        candidates_170 = [
            c
            for c in available_box
            if get_boost(c) >= 170.0
            and (not main_lead_cats or bool(set(c.category_ids) & main_lead_cats))
        ]
        if not candidates_170 and available_box:
            candidates_170 = available_box
        return candidates_170

    def _decide_core_rotation_replacement(
        self,
        culprit: DokkanCard,
        partner: DokkanCard,
        candidates_170: list[DokkanCard],
        current_team: list[DokkanCard],
        snapshot: TurnSnapshot,
    ) -> PostDefeatDecision | None:
        """Case 3B: Core Rotation replacement with Orphan Partner Link Check (< 3 links)."""
        top_general_sub = (
            max(candidates_170, key=lambda c: evaluate_kit_power(c)[0]) if candidates_170 else None
        )
        shared_with_general = (
            len(set(top_general_sub.links) & set(partner.links)) if top_general_sub else 0
        )
        if shared_with_general >= 3:
            return None

        # Strategy 3b-1: Search for replacement card sharing >= 4 links with partner
        qualifying_subs = [c for c in candidates_170 if len(set(c.links) & set(partner.links)) >= 4]
        if qualifying_subs:
            qualifying_subs.sort(
                key=lambda c: (
                    DokkanConstraintSolver.check_type_matchup(c.element, snapshot.boss_element),
                    c.damage_reduction_percent,
                    evaluate_kit_power(c)[0],
                ),
                reverse=True,
            )
            chosen_sub = qualifying_subs[0]
            new_team = [chosen_sub if c.id == culprit.id else c for c in current_team]
            return PostDefeatDecision(
                action="SurgicalReplace",
                team=new_team,
                replaced_card_ids=[culprit.id],
                new_card_ids=[chosen_sub.id],
                reason=(
                    f"Orphan link check: partner {partner.name} had < 3 links with sub; "
                    f"forced replacement {chosen_sub.name} sharing "
                    f"{len(set(chosen_sub.links) & set(partner.links))} links."
                ),
            )

        # Strategy 3b-2: Pair Swap Fallback (replace BOTH culprit and partner)
        candidate_pairs: list[tuple[DokkanCard, DokkanCard, float]] = []
        remaining_team_ids = {c.id for c in current_team if c.id not in (culprit.id, partner.id)}
        pair_pool = [c for c in candidates_170 if c.id not in remaining_team_ids]

        for i in range(len(pair_pool)):
            for j in range(i + 1, len(pair_pool)):
                u1 = pair_pool[i]
                u2 = pair_pool[j]
                shared_l = len(set(u1.links) & set(u2.links))
                if shared_l >= 4:
                    synergy = shared_l * 5.0 + evaluate_kit_power(u1)[0] + evaluate_kit_power(u2)[0]
                    candidate_pairs.append((u1, u2, synergy))

        if not candidate_pairs:
            return None

        candidate_pairs.sort(key=lambda item: item[2], reverse=True)
        u1, u2, _ = candidate_pairs[0]
        new_team: list[DokkanCard] = []
        for c in current_team:
            if c.id == culprit.id:
                new_team.append(u1)
            elif c.id == partner.id:
                new_team.append(u2)
            else:
                new_team.append(c)

        return PostDefeatDecision(
            action="SurgicalReplace",
            team=new_team,
            replaced_card_ids=[culprit.id, partner.id],
            new_card_ids=[u1.id, u2.id],
            reason=(
                f"Orphan link check fallback: no single sub with >= 4 links for {partner.name}; "
                f"executed Pair Swap with {u1.name} & {u2.name}."
            ),
        )

    def _decide_floater_replacement(
        self,
        culprit: DokkanCard,
        candidates_170: list[DokkanCard],
        current_team: list[DokkanCard],
        snapshot: TurnSnapshot,
    ) -> PostDefeatDecision:
        """Case 3A: Floater replacement (or core rotation with no link deficiency)."""

        def floater_defense_score(c: DokkanCard) -> float:
            score = 0.0
            matchup = DokkanConstraintSolver.check_type_matchup(c.element, snapshot.boss_element)
            if matchup > 0:
                score += 30.0
            elif matchup < 0 and not c.has_guard and c.damage_reduction_percent < 60:
                score -= 30.0

            if c.has_guard:
                score += 25.0
            if c.damage_reduction_percent >= 60:
                score += 25.0
            elif c.damage_reduction_percent >= 40:
                score += 15.0

            kit, _ = evaluate_kit_power(c)
            score += kit * 0.2
            return score

        candidates_170.sort(key=floater_defense_score, reverse=True)
        chosen_sub = candidates_170[0] if candidates_170 else culprit
        new_team = [chosen_sub if c.id == culprit.id else c for c in current_team]
        return PostDefeatDecision(
            action="SurgicalReplace",
            team=new_team,
            replaced_card_ids=[culprit.id],
            new_card_ids=[chosen_sub.id] if chosen_sub.id != culprit.id else [],
            reason=f"Surgically replaced floater {culprit.name} with {chosen_sub.name} (>= 170% lead boost, defensive viability).",
        )

    def evaluate_post_defeat(
        self,
        stage_id: int,
        snapshot: TurnSnapshot,
        attribution: CulpritAttribution,
        current_team: list[DokkanCard],
        user_box: list[DokkanCard],
        solver: DokkanConstraintSolver | None = None,
        boss_stage: BossStage | None = None,
        is_final_phase: bool | None = None,
    ) -> PostDefeatDecision:
        """
        Executes the 3-tier post-defeat decision tree in strict hierarchy:
        1. Friend Leader (Slot 7) Bad RNG -> InstantRetry with unchanged team.
        2. Final Phase & Boss HP < 20% -> InstantRetry (Tactical RNG).
        3. 3 consecutive Turn 1-2 defeats -> Demote Leader & switch to 2nd best leader.
        4. Surgical Single-Card Replacement of unit with max death penalty:
           - Floater replacement with >= 170% lead boost, type advantage, or Guard/DR >= 60%.
           - Core Rotation replacement with Orphan Partner link check (<3 links):
             * Strategy 3b-1: Substitute sharing >= 4 links with partner.
             * Strategy 3b-2: Pair Swap of both culprit & partner with pre-linked pair.
        """
        stage_data = self.get_stage_data(stage_id)

        # Rule 0: Friend Leader Immunity (Slot 7)
        if attribution.is_friend_leader or attribution.direct_culprit_slot == 7:
            decision = PostDefeatDecision(
                action="InstantRetry",
                team=list(current_team),
                replaced_card_ids=[],
                new_card_ids=[],
                reason="Defeat attributed to Friend Leader (Slot 7) — classified as Bad RNG",
            )
            self.record_defeat(stage_id, snapshot, attribution, decision, boss_stage=boss_stage)
            return decision

        # Rule 1: Final Phase & Boss HP < 20%
        if is_final_phase is not None:
            final_phase_flag = is_final_phase
        elif boss_stage and boss_stage.phases:
            final_phase_flag = snapshot.boss_phase_index >= len(boss_stage.phases)
        else:
            final_phase_flag = True

        if final_phase_flag and snapshot.boss_hp_percent < 20.0:
            if snapshot.turn_number > 2:
                stage_data["consecutive_early_defeats"] = 0
            decision = PostDefeatDecision(
                action="InstantRetry",
                team=list(current_team),
                replaced_card_ids=[],
                new_card_ids=[],
                reason=f"Final Phase Boss HP < 20% ({snapshot.boss_hp_percent:.1f}%) — classified as Tactical RNG",
            )
            self.record_defeat(stage_id, snapshot, attribution, decision, boss_stage=boss_stage)
            return decision

        # Early defeat counter tracking
        if snapshot.turn_number <= 2:
            stage_data["consecutive_early_defeats"] = (
                stage_data.get("consecutive_early_defeats", 0) + 1
            )
        else:
            stage_data["consecutive_early_defeats"] = 0

        # Rule 2: 3 consecutive defeats on Turns 1-2 -> Leader Demotion
        if stage_data.get("consecutive_early_defeats", 0) >= 3:
            decision = self._decide_leader_demotion(
                stage_data, current_team, user_box, solver, boss_stage
            )
            self.record_defeat(stage_id, snapshot, attribution, decision, boss_stage=boss_stage)
            return decision

        # Rule 3: Surgical Replacement of Card with Maximum death_penalty
        culprit, is_floater, partner = self._resolve_culprit_and_partner(
            stage_data, snapshot, attribution, current_team
        )
        candidates_170 = self._get_surgical_candidates(current_team, user_box, solver)

        if not is_floater and partner is not None:
            core_decision = self._decide_core_rotation_replacement(
                culprit, partner, candidates_170, current_team, snapshot
            )
            if core_decision is not None:
                self.record_defeat(
                    stage_id, snapshot, attribution, core_decision, boss_stage=boss_stage
                )
                return core_decision

        decision = self._decide_floater_replacement(culprit, candidates_170, current_team, snapshot)
        self.record_defeat(stage_id, snapshot, attribution, decision, boss_stage=boss_stage)
        return decision


__all__ = ["EpisodicMemory"]
