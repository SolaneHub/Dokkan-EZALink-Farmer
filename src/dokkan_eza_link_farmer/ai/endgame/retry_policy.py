"""Pure post-defeat retry policy and team-adaptation helpers for EndgameRunner.

All functions and data models in this module are 100% pure (zero ADB/Vision/automation
imports) so they can be unit-tested directly in memory without hardware mocks.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import StrEnum
from typing import TYPE_CHECKING, Any, cast

from dokkan_eza_link_farmer.ai.boss_models import DIFFICULTY_NAMES, BossStage
from dokkan_eza_link_farmer.ai.team_models import RotationPair, TeamRecommendation

if TYPE_CHECKING:
    from dokkan_eza_link_farmer.ai.card_models import DokkanCard
    from dokkan_eza_link_farmer.ai.endgame.telemetry import FailureReport, PostDefeatDecision


class EndgameStageOutcome(StrEnum):
    """Outcome of a single combat run."""

    VICTORY = "victory"
    DEFEAT = "defeat"
    ABORTED = "aborted"


class EndgameRunnerState(StrEnum):
    """Internal state machine states for EndgameRunner."""

    IDLE = "IDLE"
    STEP_A_INIT = "STEP_A_INIT"
    STEP_B_FORMATION = "STEP_B_FORMATION"
    STEP_C_START = "STEP_C_START"
    STEP_C_OBSERVE = "STEP_C_OBSERVE"
    STEP_D_OUTCOME = "STEP_D_OUTCOME"
    COMPLETED = "COMPLETED"
    MAX_ATTEMPTS_REACHED = "MAX_ATTEMPTS_REACHED"
    STOPPED = "STOPPED"


@dataclass(slots=True)
class EndgameResult:
    """Summary result of an autonomous EndgameRunner session."""

    success: bool
    attempts: int
    winning_team: list[DokkanCard] = field(default_factory=list["DokkanCard"])
    stage: BossStage | None = None
    decisions: list[PostDefeatDecision] = field(default_factory=list["PostDefeatDecision"])
    failure_reports: list[FailureReport] = field(default_factory=list["FailureReport"])
    message: str = ""
    cleared_batches: int = 0
    total_batches: int = 0
    cleared_missions: int = 0

    def to_dict(self) -> dict[str, Any]:
        return {
            "success": self.success,
            "attempts": self.attempts,
            "winning_team_ids": [c.id for c in self.winning_team],
            "stage_id": self.stage.stage_id if self.stage else None,
            "stage_name": self.stage.stage_name if self.stage else "",
            "decisions": [d.to_dict() for d in self.decisions],
            "failure_reports": [r.to_dict() for r in self.failure_reports],
            "message": self.message,
            "cleared_batches": self.cleared_batches,
            "total_batches": self.total_batches,
            "cleared_missions": self.cleared_missions,
        }


@dataclass(slots=True)
class PostDefeatAdaptation:
    """Pure outcome of applying a PostDefeatDecision to the active team."""

    adapted_team: list[DokkanCard]
    pending_target_slot: int | None
    team_changed: bool
    log_message: str | None = None


_ADAPTIVE_ACTIONS = frozenset({"SurgicalReplace", "SurgicalSwap", "DemoteLeader", "LeaderSwitch"})
_RETRY_ACTIONS = frozenset({"InstantRetry", "instant_retry"})


def is_final_boss_phase(stage: BossStage, current_phase_index: int) -> bool:
    """Return True when telemetry indicates the defeat happened on the final boss phase."""
    return bool(stage.phases) and current_phase_index >= len(stage.phases)


def resolve_culprit_slot(
    current_team: list[DokkanCard], decision: PostDefeatDecision
) -> int | None:
    """Resolve the 1-based slot index to surgically replace, if a single culprit is targeted."""
    culprit_slot: int | None = getattr(decision, "culprit_slot", None)
    if culprit_slot is None and len(decision.replaced_card_ids) == 1:
        replaced_id = decision.replaced_card_ids[0]
        for idx, card in enumerate(current_team):
            if card.id == replaced_id:
                return idx + 1
    return culprit_slot


def apply_post_defeat_decision(
    current_team: list[DokkanCard],
    decision: PostDefeatDecision,
) -> PostDefeatAdaptation:
    """Apply a PostDefeatDecision to current_team without side effects."""
    if decision.action in _ADAPTIVE_ACTIONS and decision.team:
        target_slot = resolve_culprit_slot(current_team, decision)
        adapted = list(decision.team)
        roster_str = ", ".join(f"[{c.id}] {c.name}" for c in adapted)
        return PostDefeatAdaptation(
            adapted_team=adapted,
            pending_target_slot=target_slot,
            team_changed=True,
            log_message=(
                f"[Step D] Adapted Team for next attempt: {roster_str} (target_slot={target_slot})"
            ),
        )
    if decision.action in _RETRY_ACTIONS:
        return PostDefeatAdaptation(
            adapted_team=list(current_team),
            pending_target_slot=None,
            team_changed=False,
            log_message=(
                "[Step D] Tactical RNG / Friend Leader defeat: Retrying with unchanged team."
            ),
        )
    return PostDefeatAdaptation(
        adapted_team=list(current_team),
        pending_target_slot=None,
        team_changed=False,
        log_message=None,
    )


def has_mission_restrictions(mission_batch: Any | None) -> bool:
    """Return True if mission_batch imposes category, rainbow, or class constraints."""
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
    """Resolve a 6-card cached winning team from user_box if all IDs are present."""
    if not winning_ids or len(winning_ids) < 6:
        return None
    box_map = {c.id: c for c in user_box}
    if not all(cid in box_map for cid in winning_ids[:6]):
        return None
    return [box_map[cid] for cid in winning_ids[:6]]


def resolve_mission_event_context(
    target_event: dict[str, Any],
    target_stage: BossStage | None,
    stage_num: int | None,
) -> tuple[str, int, int | None]:
    """Resolve event name, event ID, and 1-based stage number for mission lookup."""
    ev_name = target_event.get("name", "") or (target_stage.event_name if target_stage else "")
    ev_id = int(target_event.get("id") or (target_stage.event_id if target_stage else 0) or 0)
    resolved_stage = stage_num
    if resolved_stage is None and target_stage and target_stage.stage_id:
        resolved_stage = ((int(target_stage.stage_id) // 10) % 1000) or 1
    return ev_name, ev_id, resolved_stage


def needs_box_enrichment(items: list[Any]) -> bool:
    """Return True if any raw box entry is missing leader_spec or category_ids."""
    return any(
        isinstance(it, dict)
        and (
            cast("dict[str, Any]", it).get("leader_spec") is None
            or cast("dict[str, Any]", it).get("category_ids") is None
        )
        for it in items
    )


def resolve_preferred_difficulty_key(
    preferred_difficulty: str | None,
    difficulty: int | None,
) -> str:
    """Resolve normalized template suffix (e.g. 'super3', 'z_hard', 'hard')."""
    pref_diff = (preferred_difficulty or "").lower().strip().replace("-", "_")
    if not pref_diff and difficulty is not None:
        pref_diff = DIFFICULTY_NAMES.get(difficulty, "").lower().replace("-", "_")
    return pref_diff


def resolve_batches_to_run(
    *,
    mission_batches: list[Any] | None,
    mission_batch: Any | None,
    auto_bundle_missions: bool,
    bundled: list[Any] | None = None,
    empty_batch_factory: Any = None,
) -> list[Any]:
    """Resolve the ordered list of mission batches to execute for a runner session."""
    if mission_batches:
        return list(mission_batches)
    if mission_batch is not None:
        return [mission_batch]
    if auto_bundle_missions:
        if bundled:
            return list(bundled)
        return [empty_batch_factory()] if empty_batch_factory is not None else [None]
    return [None]


def select_difficulty_fallback_order(pref_diff: str) -> tuple[str, ...]:
    """Return ordered difficulty template keys to probe on STAGE_SELECT."""
    keys: list[str] = []
    if pref_diff:
        keys.append(f"diff_{pref_diff}")
    if pref_diff in ("", "super2", "super3"):
        keys.append("diff_super2")
    keys.extend(("diff_super", "diff_z_hard"))
    return tuple(dict.fromkeys(keys))


def build_live_team_recommendation(
    current_team: list[DokkanCard],
    last_recommendation: Any | None,
) -> TeamRecommendation | None:
    """Return cached TeamRecommendation if it matches current_team, else synthesize a fallback."""
    if not current_team:
        return None
    if isinstance(last_recommendation, TeamRecommendation) and [
        c.id for c in last_recommendation.all_cards
    ] == [c.id for c in current_team]:
        return last_recommendation

    rot_a = RotationPair(
        slot1=current_team[0],
        slot2=current_team[1] if len(current_team) >= 2 else current_team[0],
        shared_links=[],
        shared_ki_links=[],
        synergy_score=0.0,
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


def build_endgame_result(
    *,
    success: bool,
    attempts: int,
    winning_team: list[DokkanCard],
    stage: BossStage,
    decisions: list[PostDefeatDecision],
    failure_reports: list[FailureReport],
    cleared_batches: int,
    total_batches: int,
    cleared_missions: int,
) -> EndgameResult:
    """Construct the final EndgameResult with a standardized summary message."""
    if success:
        if total_batches > 1:
            msg = (
                f"Cleared all {cleared_batches}/{total_batches} mission batches "
                f"({cleared_missions} missions) in {attempts} attempt(s)!"
            )
        else:
            msg = f"Stage {stage.stage_name} cleared in {attempts} attempt(s)!"
    else:
        msg = (
            f"Failed to clear stage after {attempts} attempts."
            if total_batches == 1
            else f"Cleared {cleared_batches}/{total_batches} batches after {attempts} attempts."
        )
    return EndgameResult(
        success=success,
        attempts=attempts,
        winning_team=winning_team,
        stage=stage,
        decisions=decisions,
        failure_reports=failure_reports,
        message=msg,
        cleared_batches=cleared_batches,
        total_batches=total_batches,
        cleared_missions=cleared_missions,
    )


__all__ = [
    "EndgameResult",
    "EndgameRunnerState",
    "EndgameStageOutcome",
    "PostDefeatAdaptation",
    "apply_post_defeat_decision",
    "build_endgame_result",
    "build_live_team_recommendation",
    "has_mission_restrictions",
    "is_final_boss_phase",
    "needs_box_enrichment",
    "resolve_batches_to_run",
    "resolve_cached_winning_team",
    "resolve_culprit_slot",
    "resolve_mission_event_context",
    "resolve_preferred_difficulty_key",
    "select_difficulty_fallback_order",
]
