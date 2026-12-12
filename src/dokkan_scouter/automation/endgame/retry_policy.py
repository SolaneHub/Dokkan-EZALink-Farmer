"""Pure retry policy, post-defeat adaptation, and attempt context helpers for EndgameRunner.

Isolates stateless decision-tree evaluation, culprit-slot resolution, team context
synthesis, and session result formatting from the live orchestration loop in ``runner.py``.
"""

from __future__ import annotations

import json
import logging
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any, Protocol, cast

from dokkan_scouter.ai.models.boss_models import BossPhase, BossStage
from dokkan_scouter.ai.models.card_models import DokkanCard
from dokkan_scouter.ai.models.team_models import RotationPair, TeamRecommendation
from dokkan_scouter.ai.solver.mission_solver import (
    ChallengeMission,
    MissionBatch,
    MissionBundler,
    MissionParser,
)

if TYPE_CHECKING:
    from collections.abc import Callable

    from dokkan_scouter.ai.endgame.telemetry import (
        CombatFrame,
        CombatTelemetryTracker,
        FailureReport,
        PostDefeatDecision,
        TurnSnapshot,
    )
    from dokkan_scouter.ai.solver.engine import DokkanConstraintSolver
    from dokkan_scouter.ai.solver.team_builder import TeamBuilder
    from dokkan_scouter.integrations.dokkandb.client import DokkanDBClient


class BoxSyncerProtocol(Protocol):
    """Minimal protocol for enriching un-enriched user_box.json entries."""

    def sync_box_details(
        self,
        box_file: str | None = None,
        *,
        save_to_file: bool = True,
    ) -> list[DokkanCard]: ...


type StageLoaderFn = Callable[[int | str], BossStage]
type BoxDataLoaderFn = Callable[[str | None], dict[str, Any]]

logger = logging.getLogger(__name__)

_ADAPTIVE_ACTIONS = frozenset({"SurgicalReplace", "SurgicalSwap", "DemoteLeader", "LeaderSwitch"})
_RETRY_ACTIONS = frozenset({"InstantRetry", "instant_retry"})


@dataclass(slots=True, frozen=True)
class DefeatAdaptation:
    """Result of applying a post-defeat decision to the active team."""

    updated_team: list[DokkanCard] | None
    pending_target_slot: int | None
    log_message: str | None


def has_mission_restrictions(mission_batch: Any | None) -> bool:
    """Returns True when the active mission batch imposes team-building constraints."""
    return bool(
        mission_batch
        and (
            getattr(mission_batch, "required_categories", None)
            or getattr(mission_batch, "requires_rainbow", False)
            or getattr(mission_batch, "requires_all_super", False)
            or getattr(mission_batch, "requires_all_extreme", False)
        )
    )


def resolve_cached_winning_team(
    user_box: list[DokkanCard],
    winning_ids: list[int] | None,
) -> list[DokkanCard] | None:
    """Resolves a previously successful 6-card team from the user's current box."""
    if not winning_ids or len(winning_ids) < 6:
        return None
    box_map = {card.id: card for card in user_box}
    if all(cid in box_map for cid in winning_ids[:6]):
        return [box_map[cid] for cid in winning_ids[:6]]
    return None


def load_user_box_cards(
    user_box_path: Path | None,
    dokkandb: DokkanDBClient | None,
    log: Callable[[str], None],
    box_syncer: BoxSyncerProtocol | None = None,
    box_data_loader: BoxDataLoaderFn | None = None,
) -> list[DokkanCard]:
    """Loads cards from schema v3 user_box.json, enriching or falling back to DokkanDB."""
    from dokkan_scouter.core.system_tools import AppPaths

    resolved = str(user_box_path) if user_box_path else AppPaths.get_user_box_path()
    resolved_path: Path | None = Path(resolved) if resolved and Path(resolved).exists() else None

    loaded_cards: list[DokkanCard] = []

    if resolved_path:
        try:
            if box_data_loader is not None:
                content = box_data_loader(str(resolved_path))
            else:
                with open(resolved_path, encoding="utf-8") as f:
                    raw = json.load(f)
                content = cast("dict[str, Any]", raw) if isinstance(raw, dict) else {}
            items = content.get("cards", [])

            needs_enrichment = any(
                isinstance(it, dict)
                and (
                    cast("dict[str, Any]", it).get("leader_spec") is None
                    or cast("dict[str, Any]", it).get("category_ids") is None
                )
                for it in items
            )
            if needs_enrichment and box_syncer is not None:
                log(
                    f"[Step A] Detected un-enriched cards in {resolved_path}. Running automatic Box Enrichment..."
                )
                loaded_cards = box_syncer.sync_box_details(
                    box_file=str(resolved_path),
                    save_to_file=True,
                )
            else:
                for it in items:
                    if not isinstance(it, dict):
                        continue
                    loaded_cards.append(DokkanCard.from_dict(cast("dict[str, Any]", it)))

            log(f"[Step A] Loaded {len(loaded_cards)} cards from user box: {resolved_path}")
        except Exception as exc:
            logger.warning("Error reading user box file %s: %s", resolved_path, exc)

    if len(loaded_cards) < 6:
        log(
            f"[Step A] User box has only {len(loaded_cards)} cards (< 6). Consulting DokkanDB catalog fallback."
        )
        catalog = dokkandb.get_cards_catalog() if dokkandb else []
        for raw_item in catalog[:200]:
            loaded_cards.append(DokkanCard.from_dokkandb(raw_item))

    return loaded_cards


def build_live_team_recommendation(
    current_team: list[DokkanCard],
    last_recommendation: Any | None,
) -> TeamRecommendation | None:
    """Builds or reuses a TeamRecommendation matching the active 6-card team."""
    if not current_team:
        return None
    if isinstance(last_recommendation, TeamRecommendation) and [
        c.id for c in last_recommendation.all_cards
    ] == [c.id for c in current_team]:
        return last_recommendation

    rot_a = (
        RotationPair(
            slot1=current_team[0],
            slot2=current_team[1],
            shared_links=[],
            shared_ki_links=[],
            synergy_score=0.0,
        )
        if len(current_team) >= 2
        else RotationPair(
            slot1=current_team[0],
            slot2=current_team[0],
            shared_links=[],
            shared_ki_links=[],
            synergy_score=0.0,
        )
    )
    rot_b = (
        RotationPair(
            slot1=current_team[2],
            slot2=current_team[3],
            shared_links=[],
            shared_ki_links=[],
            synergy_score=0.0,
        )
        if len(current_team) >= 4
        else rot_a
    )
    floaters = current_team[4:6] if len(current_team) >= 6 else []
    friend_lead = floaters[0] if floaters else current_team[0]
    return TeamRecommendation(
        leader=current_team[0],
        friend_leader=friend_lead,
        rotation_a=rot_a,
        rotation_b=rot_b,
        floaters=floaters,
        all_cards=list(current_team),
        tactical_analysis="Live endgame attempt",
    )


def is_final_boss_phase(stage: BossStage, current_phase_index: int) -> bool:
    """Returns True when telemetry indicates the run reached the final boss phase."""
    return bool(stage.phases and current_phase_index >= len(stage.phases))


def resolve_culprit_slot(
    decision: PostDefeatDecision,
    current_team: list[DokkanCard],
) -> int | None:
    """Determines the 1-based formation slot to target for surgical replacement."""
    culprit_slot = getattr(decision, "culprit_slot", None)
    if culprit_slot is not None:
        return int(culprit_slot)
    if len(decision.replaced_card_ids) == 1:
        replaced_id = decision.replaced_card_ids[0]
        for idx, card in enumerate(current_team):
            if card.id == replaced_id:
                return idx + 1
    return None


def apply_post_defeat_decision(
    decision: PostDefeatDecision,
    current_team: list[DokkanCard],
) -> DefeatAdaptation:
    """Translates a PostDefeatDecision into the next attempt's team and target slot."""
    if decision.action in _ADAPTIVE_ACTIONS and decision.team:
        target_slot = resolve_culprit_slot(decision, current_team)
        adapted_team = list(decision.team)
        return DefeatAdaptation(
            updated_team=adapted_team,
            pending_target_slot=target_slot,
            log_message=(
                f"[Step D] Adapted Team for next attempt: "
                f"{[c.name for c in adapted_team]} (target_slot={target_slot})"
            ),
        )
    if decision.action in _RETRY_ACTIONS:
        return DefeatAdaptation(
            updated_team=None,
            pending_target_slot=None,
            log_message="[Step D] Tactical RNG / Friend Leader defeat: Retrying with unchanged team.",
        )
    return DefeatAdaptation(
        updated_team=None,
        pending_target_slot=None,
        log_message=None,
    )


def evaluate_defeat_and_adapt(
    telemetry_tracker: CombatTelemetryTracker,
    stage: BossStage,
    current_team: list[DokkanCard],
    user_box: list[DokkanCard],
    solver: DokkanConstraintSolver,
) -> tuple[FailureReport, PostDefeatDecision, DefeatAdaptation]:
    """Evaluates a defeat via the telemetry tracker and computes the team adaptation."""
    is_final = is_final_boss_phase(stage, telemetry_tracker.current_phase_index)
    _attrib, report, decision = telemetry_tracker.handle_defeat(
        stage_id=stage.stage_id,
        current_team=current_team,
        user_box=user_box,
        friend_leader=None,
        boss_stage=stage,
        solver=solver,
        is_final_phase=is_final,
    )
    adaptation = apply_post_defeat_decision(decision, current_team)
    return report, decision, adaptation


def resolve_target_stage(
    stage_or_id: BossStage | int | str | None,
    boss_stage: BossStage | None,
    stage_loader: StageLoaderFn | None = None,
) -> BossStage:
    """Resolves the target BossStage from an explicit argument, configured stage, or default."""
    if isinstance(stage_or_id, BossStage):
        return stage_or_id
    if stage_or_id is not None:
        if stage_loader is None:
            raise ValueError(
                f"Cannot resolve stage '{stage_or_id}' without an injected stage_loader."
            )
        return stage_loader(stage_or_id)
    if boss_stage is not None:
        return boss_stage
    if stage_loader is None:
        raise ValueError("Cannot resolve default stage without an injected stage_loader.")
    return stage_loader(10101)  # Default: Red Zone Broly


def resolve_stage_num(stage_num: int | None, target_stage: BossStage | None) -> int | None:
    """Derives the 1-based stage number from explicit config or BossStage.stage_id."""
    if stage_num is not None:
        return stage_num
    if target_stage and target_stage.stage_id:
        return ((int(target_stage.stage_id) // 10) % 1000) or 1
    return None


def build_final_result_message(
    *,
    all_cleared: bool,
    stage_name: str,
    cleared_batches: int,
    total_batches: int,
    cleared_missions: int,
    attempts: int,
) -> str:
    """Formats the final session summary message for EndgameResult."""
    if all_cleared:
        if total_batches > 1:
            return (
                f"Cleared all {cleared_batches}/{total_batches} mission batches "
                f"({cleared_missions} missions) in {attempts} attempt(s)!"
            )
        return f"Stage {stage_name} cleared in {attempts} attempt(s)!"
    if total_batches == 1:
        return f"Failed to clear stage after {attempts} attempts."
    return f"Cleared {cleared_batches}/{total_batches} batches after {attempts} attempts."


def record_simulator_telemetry(
    telemetry_tracker: CombatTelemetryTracker,
    snapshot: TurnSnapshot | None,
    frames: list[CombatFrame] | None,
) -> list[CombatFrame]:
    """Records simulator turn snapshot and combat frames into the telemetry tracker."""
    if snapshot is not None:
        telemetry_tracker.last_snapshot = snapshot
        telemetry_tracker.current_turn = snapshot.turn_number
        telemetry_tracker.current_phase_index = snapshot.boss_phase_index
    if frames:
        telemetry_tracker.ring_buffer.clear()
        for frame in frames:
            telemetry_tracker.record_frame(frame)
    return frames or []


def record_stage_snapshot(
    telemetry_tracker: CombatTelemetryTracker,
    stage: BossStage,
    current_team: list[DokkanCard],
    *,
    turn_number: int,
    success: bool,
) -> TurnSnapshot:
    """Records a terminal turn snapshot for dry-run or live combat completion."""
    last_phase = stage.phases[-1] if stage.phases else BossPhase()
    return telemetry_tracker.start_turn(
        turn_number=turn_number,
        boss_phase_index=len(stage.phases) or 1,
        boss_element=last_phase.element,
        boss_element_name=last_phase.element_name,
        boss_hp_percent=0.0 if success else 50.0,
        player_hp_percent=100.0 if success else 0.0,
        active_rotation=current_team[:3],
    )


def record_victory_and_log(
    telemetry_tracker: CombatTelemetryTracker,
    stage: BossStage,
    current_team: list[DokkanCard],
    *,
    dry_run: bool,
    enable_telemetry: bool,
    log: Callable[[str], None],
) -> None:
    """Records a stage clear in telemetry and emits the standard victory logs."""
    log(f"\n🎉 [Step D] STAGE CLEARED! Victory confirmed against {stage.stage_name}!")
    if telemetry_tracker.episodic_memory is not None:
        telemetry_tracker.handle_victory(
            stage_id=stage.stage_id,
            winning_team=current_team,
            boss_stage=stage,
        )
    if dry_run or not enable_telemetry:
        log("[Step D] Telemetry disabled or dry-run; skipped saving Winning Team to disk.")
    else:
        log(f"[Step D] Registered Winning Team in ai_memory.json: {[c.name for c in current_team]}")
    log(f"[Step D] Final Winning Team IDs: {[c.id for c in current_team]}")


def resolve_mission_batches(
    mission_batches: list[MissionBatch] | None,
    mission_batch: Any | None,
    *,
    auto_bundle_missions: bool,
    load_bundled: Callable[[], list[MissionBatch]],
) -> list[MissionBatch | None]:
    """Resolves the ordered list of mission batches to execute for the session."""
    if mission_batches:
        return list(mission_batches)
    if mission_batch is not None:
        return [mission_batch]
    if auto_bundle_missions:
        bundled = load_bundled()
        return list(bundled) if bundled else [MissionBatch(missions=[])]
    return [None]


def mark_batch_cleared(
    batch: MissionBatch | None,
    batch_idx: int,
    total_batches: int,
    log: Callable[[str], None],
) -> int:
    """Marks missions in a cleared batch as completed and returns the cleared mission count."""
    if batch is None:
        return 0
    for mission in batch.missions:
        mission.is_completed = True
    if batch.missions:
        log(
            f"✓ Batch {batch_idx}/{total_batches} CLEARED! "
            f"{len(batch.missions)} mission(s) completed."
        )
    return len(batch.missions)


def fetch_and_bundle_missions(
    dokkandb: DokkanDBClient,
    target_event: dict[str, Any],
    target_stage: BossStage | None,
    stage_num: int | None,
) -> tuple[list[ChallengeMission], list[MissionBatch]]:
    """Loads challenge missions from DokkanDB, parses them, and bundles them for the stage."""
    ev_name = target_event.get("name", "") or (target_stage.event_name if target_stage else "")
    ev_id = int(target_event.get("id") or (target_stage.event_id if target_stage else 0) or 0)
    resolved_stage_num = resolve_stage_num(stage_num, target_stage)
    raw_missions = dokkandb.get_challenge_missions(
        ev_name, stage_num=resolved_stage_num, event_id=ev_id
    )
    missions = [MissionParser.parse(m) for m in raw_missions]
    batches = MissionBundler.bundle_missions(
        missions,
        target_stage=resolved_stage_num if resolved_stage_num and resolved_stage_num > 0 else None,
    )
    return missions, batches


def simulate_dry_run_attempt(
    telemetry_tracker: CombatTelemetryTracker,
    stage: BossStage,
    current_team: list[DokkanCard],
    attempt_num: int,
    log: Callable[[str], None],
) -> TurnSnapshot:
    """Simulates a dry-run battle attempt and records a victory turn snapshot."""
    log(f"[Step C] Simulating live combat in Dry-Run mode (attempt {attempt_num})...")
    log("  1. Selecting Friend Leader (checking button_friend_refresh.png)...")
    log("  2. Tapping button_start.png...")
    log("  3. Verifying Auto-Battle is ON (btn_auto_battle_on.png)...")
    log("  4. Running observation telemetry ring buffer...")
    return record_stage_snapshot(
        telemetry_tracker,
        stage,
        current_team,
        turn_number=3,
        success=True,
    )


def synthesize_initial_team(
    team_builder: TeamBuilder,
    user_box: list[DokkanCard],
    stage: BossStage,
    mission_batch: Any | None,
    *,
    has_restrictions: bool,
    log: Callable[[str], None],
) -> tuple[TeamRecommendation, list[DokkanCard]]:
    """Synthesizes the initial 6-card team via TeamBuilder and logs the tactical summary."""
    if has_restrictions and mission_batch is not None:
        summary_str = getattr(mission_batch, "summary", "")
        log(f"[Step A] Synthesizing mission-tailored 6-card team ({summary_str})...")
    else:
        log("[Step A] Synthesizing optimal 6-card team with TeamBuilder & Solver...")

    rec, _shortlist = team_builder.select_best_team_for_boss(
        candidate_pool=user_box,
        boss_stage=stage,
        mission_batch=mission_batch,
    )
    team = list(rec.all_cards)
    log(
        f"[Step A] Generated Team: Leader={team[0].name} | "
        f"Rotations=({rec.rotation_a.slot1.name} & {rec.rotation_a.slot2.name} / "
        f"{rec.rotation_b.slot1.name} & {rec.rotation_b.slot2.name})"
    )
    if rec.tactical_analysis:
        log(f"[Step A] Tactical Summary: {rec.tactical_analysis}")
    return rec, team
