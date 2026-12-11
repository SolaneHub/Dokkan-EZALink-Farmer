"""Combat Telemetry and Credit Assignment for Dokkan AI Teambuilder.

Provides:
- TurnSnapshot & CombatFrame telemetry models.
- CombatRingBuffer maintaining a rolling FIFO buffer of the last 3-4 pre-KO frames.
- Culprit attribution with direct slot detection, friend leader immunity (Slot 7),
  and distributed vulnerability sharing (0.33 each or elemental-weighted).
- CombatTelemetryTracker for live observation and defeat/victory handoff to EpisodicMemory.
"""

from __future__ import annotations

import logging
import os
import time
from collections import deque
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, Protocol

from dokkan_scouter.ai.solver.engine import (
    DokkanConstraintSolver,
)

if TYPE_CHECKING:
    from dokkan_scouter.ai.models.boss_models import BossPhase, BossStage
    from dokkan_scouter.ai.models.card_models import DokkanCard


class EpisodicMemoryProtocol(Protocol):
    """Minimal protocol for episodic post-defeat decision and victory recording."""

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
    ) -> PostDefeatDecision: ...

    def record_victory(
        self,
        stage_id: int,
        team: list[DokkanCard],
        boss_stage: BossStage | None = None,
        turns: int | None = None,
    ) -> None: ...


@dataclass(slots=True)
class FailureReport:
    """Structured report of combat defeat for endgame telemetry."""

    defeat_turn: int = 1
    phase_index: int = 1
    boss_element: int = 0
    boss_hp_percent: float = 100.0
    culprit_card_id: int | None = None
    classification: str = ""
    reason: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "defeat_turn": self.defeat_turn,
            "phase_index": self.phase_index,
            "boss_element": self.boss_element,
            "boss_hp_percent": self.boss_hp_percent,
            "culprit_card_id": self.culprit_card_id,
            "classification": self.classification,
            "reason": self.reason,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any] | None) -> FailureReport:
        if not data:
            return cls()
        return cls(
            defeat_turn=int(data.get("defeat_turn", 1)),
            phase_index=int(data.get("phase_index", 1)),
            boss_element=int(data.get("boss_element", 0)),
            boss_hp_percent=float(data.get("boss_hp_percent", 100.0)),
            culprit_card_id=(
                int(data["culprit_card_id"]) if data.get("culprit_card_id") is not None else None
            ),
            classification=str(data.get("classification", "")),
            reason=str(data.get("reason", "")),
        )


logger = logging.getLogger(__name__)

# Global flag to control extended memory telemetry tracking.
# In standard farming runs (EZA 999, Link Leveling), extended frame recording in CombatTelemetryTracker is frozen.
_TELEMETRY_CONFIG: dict[str, bool] = {"debug": False}


def is_debug_telemetry_enabled() -> bool:
    """Returns True if extended telemetry observation is enabled."""
    return _TELEMETRY_CONFIG["debug"] or (
        os.environ.get("DEBUG_TELEMETRY", "").lower() in ("1", "true", "yes")
    )


def set_debug_telemetry(enabled: bool) -> None:
    """Explicitly enables or disables extended telemetry observation."""
    _TELEMETRY_CONFIG["debug"] = enabled


@dataclass(slots=True)
class TurnSnapshot:
    """Turn-start snapshot capturing combat state before action execution."""

    turn_number: int
    boss_phase_index: int
    boss_element: int
    boss_element_name: str
    boss_hp_percent: float  # 0.0 to 100.0
    player_hp_percent: float  # 0.0 to 100.0
    active_rotation: list[DokkanCard]  # Exactly 3 units (Slot 1, Slot 2, Slot 3)
    active_item: str | None = None
    timestamp: float = field(default_factory=time.time)

    def to_dict(self) -> dict[str, Any]:
        return {
            "turn_number": self.turn_number,
            "boss_phase_index": self.boss_phase_index,
            "boss_element": self.boss_element,
            "boss_element_name": self.boss_element_name,
            "boss_hp_percent": self.boss_hp_percent,
            "player_hp_percent": self.player_hp_percent,
            "active_rotation_ids": [c.id for c in self.active_rotation],
            "active_item": self.active_item,
            "timestamp": self.timestamp,
        }


@dataclass(slots=True)
class CombatFrame:
    """Atomic combat frame recorded during turn execution."""

    frame_id: int
    timestamp: float = field(default_factory=time.time)
    active_slot: int | None = None  # 1, 2, 3 (or 7 for Friend Leader)
    target_card_id: int | None = None
    incoming_damage: int | None = None
    player_hp_after: float = 0.0
    is_lethal: bool = False
    action_type: str = "normal"  # "normal", "super_attack", "aoe"

    def to_dict(self) -> dict[str, Any]:
        return {
            "frame_id": self.frame_id,
            "timestamp": self.timestamp,
            "active_slot": self.active_slot,
            "target_card_id": self.target_card_id,
            "incoming_damage": self.incoming_damage,
            "player_hp_after": self.player_hp_after,
            "is_lethal": self.is_lethal,
            "action_type": self.action_type,
        }


@dataclass(slots=True)
class CulpritAttribution:
    """Attribution of defeat to a direct culprit or distributed vulnerability."""

    direct_culprit_id: int | None = None
    direct_culprit_slot: int | None = None  # 1, 2, 3, or 7
    is_friend_leader: bool = False
    is_ambiguous: bool = False
    vulnerability_shares: dict[int, float] = field(default_factory=dict[int, float])
    lethal_frame: CombatFrame | None = None
    reason: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "direct_culprit_id": self.direct_culprit_id,
            "direct_culprit_slot": self.direct_culprit_slot,
            "is_friend_leader": self.is_friend_leader,
            "is_ambiguous": self.is_ambiguous,
            "vulnerability_shares": {str(k): v for k, v in self.vulnerability_shares.items()},
            "reason": self.reason,
        }


@dataclass(slots=True)
class PostDefeatDecision:
    """Decision produced by EpisodicMemory post-defeat evaluation."""

    action: str  # "InstantRetry", "DemoteLeader", "SurgicalReplace"
    team: list[DokkanCard] = field(default_factory=list["DokkanCard"])
    replaced_card_ids: list[int] = field(default_factory=list[int])
    new_card_ids: list[int] = field(default_factory=list[int])
    reason: str = ""
    demoted_leader_id: int | None = None
    new_leader_id: int | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "action": self.action,
            "team_card_ids": [c.id for c in self.team],
            "replaced_card_ids": self.replaced_card_ids,
            "new_card_ids": self.new_card_ids,
            "reason": self.reason,
            "demoted_leader_id": self.demoted_leader_id,
            "new_leader_id": self.new_leader_id,
        }


class CombatRingBuffer:
    """Maintains a rolling FIFO window of the last 3-4 frames prior to KO/defeat."""

    def __init__(self, capacity: int = 4) -> None:
        if capacity <= 0:
            raise ValueError(f"CombatRingBuffer capacity must be > 0, got {capacity}")
        self._capacity = capacity
        self._buffer: deque[CombatFrame] = deque(maxlen=capacity)

    @property
    def capacity(self) -> int:
        return self._capacity

    def record_frame(self, frame: CombatFrame) -> None:
        self._buffer.append(frame)

    def get_pre_ko_frames(self) -> list[CombatFrame]:
        return list(self._buffer)

    def clear(self) -> None:
        self._buffer.clear()

    def __len__(self) -> int:
        return len(self._buffer)


def attribute_culprit(
    ring_buffer: CombatRingBuffer,
    snapshot: TurnSnapshot,
    friend_leader: DokkanCard | None = None,
    boss_phase: BossPhase | None = None,
) -> CulpritAttribution:
    """
    Identifies direct culprit from lethal frame slot or distributes vulnerability shares.
    - Slot 7 (Friend Leader): triggers Friend Leader immunity (0 penalty, Bad RNG).
    - Slot 1, 2, 3: direct attribution to unit in that slot with 1.0 death penalty.
    - Ambiguous / AoE: equal distribution (0.33 each) or elemental disadvantage weighted (0.60 / 0.20).
    """
    frames = ring_buffer.get_pre_ko_frames()

    # Search for lethal frame: explicit is_lethal, or HP dropped to <= 0, or last frame in buffer
    lethal_frame: CombatFrame | None = None
    for f in reversed(frames):
        if f.is_lethal:
            lethal_frame = f
            break
    if lethal_frame is None:
        for f in reversed(frames):
            if f.player_hp_after <= 0.0:
                lethal_frame = f
                break
    if lethal_frame is None and frames:
        lethal_frame = frames[-1]

    # Check for AoE attack or missing slot -> Ambiguous attribution
    is_aoe = lethal_frame is not None and lethal_frame.action_type.lower() == "aoe"
    has_isolated_slot = lethal_frame is not None and lethal_frame.active_slot in (1, 2, 3, 7)

    if lethal_frame is not None and has_isolated_slot and not is_aoe:
        slot = lethal_frame.active_slot
        if slot == 7:
            # Friend Leader immunity: Slot 7
            friend_id = friend_leader.id if friend_leader else (lethal_frame.target_card_id or 7)
            return CulpritAttribution(
                direct_culprit_id=friend_id,
                direct_culprit_slot=7,
                is_friend_leader=True,
                is_ambiguous=False,
                vulnerability_shares={},  # 0 penalty to player cards
                lethal_frame=lethal_frame,
                reason="Defeat attributed to Friend Leader (Slot 7) — classified as Bad RNG",
            )
        if slot in (1, 2, 3):
            # Direct attribution to player rotation unit
            culprit_card: DokkanCard | None = None
            if len(snapshot.active_rotation) >= slot:
                culprit_card = snapshot.active_rotation[slot - 1]
            culprit_id = lethal_frame.target_card_id or (culprit_card.id if culprit_card else None)

            shares: dict[int, float] = {}
            if culprit_id is not None:
                shares[culprit_id] = 1.0

            card_name = culprit_card.name if culprit_card else f"Slot {slot}"
            return CulpritAttribution(
                direct_culprit_id=culprit_id,
                direct_culprit_slot=slot,
                is_friend_leader=False,
                is_ambiguous=False,
                vulnerability_shares=shares,
                lethal_frame=lethal_frame,
                reason=f"Lethal hit sustained by Slot {slot} ({card_name})",
            )

    # Ambiguous or AoE defeat: distribute vulnerability across active rotation
    if not snapshot.active_rotation:
        return CulpritAttribution(
            direct_culprit_id=None,
            direct_culprit_slot=None,
            is_friend_leader=False,
            is_ambiguous=True,
            vulnerability_shares={},
            lethal_frame=lethal_frame,
            reason="Ambiguous defeat with empty active rotation",
        )

    boss_elem = boss_phase.element if boss_phase else snapshot.boss_element

    # Check for elemental disadvantage weighting refinement
    disadvantaged_units: list[DokkanCard] = []
    for c in snapshot.active_rotation:
        matchup = DokkanConstraintSolver.check_type_matchup(c.element, boss_elem)
        if matchup < 0:
            has_guard = c.has_guard or (
                c.base_form is not None and c.base_form.passive_tags.has_guard
            )
            dr = c.damage_reduction_percent
            if c.base_form is not None and c.base_form.passive_tags.dr_base_percent > dr:
                dr = c.base_form.passive_tags.dr_base_percent
            if not has_guard and dr < 60:
                disadvantaged_units.append(c)

    shares = {}
    rot_len = len(snapshot.active_rotation)
    if len(disadvantaged_units) == 1 and rot_len == 3:
        # Weight unshielded type disadvantaged unit at 0.60, others at 0.20
        disadv_id = disadvantaged_units[0].id
        for c in snapshot.active_rotation:
            shares[c.id] = 0.60 if c.id == disadv_id else 0.20
    else:
        # Standard equal sharing: exactly 0.33 each for 3 units
        equal_share = round(1.0 / rot_len, 2)
        for c in snapshot.active_rotation:
            shares[c.id] = equal_share

    return CulpritAttribution(
        direct_culprit_id=None,
        direct_culprit_slot=None,
        is_friend_leader=False,
        is_ambiguous=True,
        vulnerability_shares=shares,
        lethal_frame=lethal_frame,
        reason="Ambiguous / AoE damage: vulnerability shared across active rotation",
    )


def create_failure_report(
    snapshot: TurnSnapshot,
    attribution: CulpritAttribution,
    decision: PostDefeatDecision,
) -> FailureReport:
    """Builds a FailureReport based on combat telemetry and episodic decision."""
    if attribution.is_friend_leader:
        classification = "Bad RNG"
    elif decision.action == "InstantRetry":
        classification = "Tactical RNG"
    elif decision.action == "DemoteLeader":
        classification = "Early Loss"
    else:
        classification = "Card Vulnerability"

    return FailureReport(
        defeat_turn=snapshot.turn_number,
        phase_index=snapshot.boss_phase_index,
        boss_element=snapshot.boss_element,
        boss_hp_percent=snapshot.boss_hp_percent,
        culprit_card_id=attribution.direct_culprit_id,
        classification=classification,
        reason=decision.reason or attribution.reason,
    )


class CombatTelemetryTracker:
    """Live observation tracker maintaining a rolling FIFO ring-buffer and turn snapshots."""

    def __init__(
        self,
        ring_buffer: CombatRingBuffer | None = None,
        episodic_memory: EpisodicMemoryProtocol | None = None,
        capacity: int = 4,
        debug_telemetry: bool | None = None,
    ) -> None:
        self.ring_buffer = (
            ring_buffer if ring_buffer is not None else CombatRingBuffer(capacity=capacity)
        )
        self.episodic_memory: EpisodicMemoryProtocol | None = episodic_memory
        self.current_turn: int = 1
        self.current_phase_index: int = 1
        self.last_snapshot: TurnSnapshot | None = None
        self._debug_telemetry = (
            debug_telemetry if debug_telemetry is not None else is_debug_telemetry_enabled()
        )

    def start_turn(
        self,
        turn_number: int,
        boss_phase_index: int,
        boss_element: int,
        boss_element_name: str,
        boss_hp_percent: float,
        player_hp_percent: float,
        active_rotation: list[DokkanCard],
        active_item: str | None = None,
    ) -> TurnSnapshot:
        """Records turn-start snapshot before combat execution."""
        self.current_turn = turn_number
        self.current_phase_index = boss_phase_index
        self.last_snapshot = TurnSnapshot(
            turn_number=turn_number,
            boss_phase_index=boss_phase_index,
            boss_element=boss_element,
            boss_element_name=boss_element_name,
            boss_hp_percent=boss_hp_percent,
            player_hp_percent=player_hp_percent,
            active_rotation=active_rotation,
            active_item=active_item,
        )
        return self.last_snapshot

    def record_frame(self, frame: CombatFrame) -> None:
        """Records an atomic combat frame into the rolling FIFO ring buffer."""
        self.ring_buffer.record_frame(frame)

    def record_action(
        self,
        active_slot: int | None = None,
        target_card_id: int | None = None,
        incoming_damage: int | None = None,
        player_hp_after: float = 0.0,
        is_lethal: bool = False,
        action_type: str = "normal",
    ) -> CombatFrame:
        """Constructs and appends a CombatFrame to the rolling ring buffer."""
        frame = CombatFrame(
            frame_id=len(self.ring_buffer) + 1,
            active_slot=active_slot,
            target_card_id=target_card_id,
            incoming_damage=incoming_damage,
            player_hp_after=player_hp_after,
            is_lethal=is_lethal,
            action_type=action_type,
        )
        # In standard mode, skip adding non-lethal observation frames if debug telemetry is disabled
        if self._debug_telemetry or is_debug_telemetry_enabled() or is_lethal:
            self.record_frame(frame)
        return frame

    def handle_defeat(
        self,
        stage_id: int,
        current_team: list[DokkanCard],
        user_box: list[DokkanCard],
        friend_leader: DokkanCard | None = None,
        boss_stage: BossStage | None = None,
        solver: DokkanConstraintSolver | None = None,
        is_final_phase: bool | None = None,
    ) -> tuple[CulpritAttribution, FailureReport, PostDefeatDecision]:
        """Processes defeat: attributes culprit, runs decision tree, records in memory."""
        snapshot = self.last_snapshot or TurnSnapshot(
            turn_number=self.current_turn,
            boss_phase_index=self.current_phase_index,
            boss_element=boss_stage.phases[-1].element if boss_stage and boss_stage.phases else 0,
            boss_element_name=(
                boss_stage.phases[-1].element_name if boss_stage and boss_stage.phases else ""
            ),
            boss_hp_percent=100.0,
            player_hp_percent=0.0,
            active_rotation=current_team[:3] if len(current_team) >= 3 else [],
        )

        boss_phase = None
        if boss_stage and 1 <= snapshot.boss_phase_index <= len(boss_stage.phases):
            boss_phase = boss_stage.phases[snapshot.boss_phase_index - 1]

        attribution = attribute_culprit(
            self.ring_buffer,
            snapshot,
            friend_leader=friend_leader,
            boss_phase=boss_phase,
        )
        if self.episodic_memory is None:
            raise RuntimeError(
                "CombatTelemetryTracker.handle_defeat requires an injected episodic_memory instance."
            )
        decision = self.episodic_memory.evaluate_post_defeat(
            stage_id=stage_id,
            snapshot=snapshot,
            attribution=attribution,
            current_team=current_team,
            user_box=user_box,
            solver=solver,
            boss_stage=boss_stage,
            is_final_phase=is_final_phase,
        )
        report = create_failure_report(snapshot, attribution, decision)
        return attribution, report, decision

    def handle_victory(
        self,
        stage_id: int,
        winning_team: list[DokkanCard],
        boss_stage: BossStage | None = None,
        turns: int | None = None,
    ) -> None:
        """Processes stage clear and stores winning team in episodic memory."""
        if self.episodic_memory is None:
            raise RuntimeError(
                "CombatTelemetryTracker.handle_victory requires an injected episodic_memory instance."
            )
        self.episodic_memory.record_victory(
            stage_id=stage_id,
            team=winning_team,
            boss_stage=boss_stage,
            turns=turns or self.current_turn,
        )


__all__ = [
    "CombatFrame",
    "CombatRingBuffer",
    "CombatTelemetryTracker",
    "CulpritAttribution",
    "FailureReport",
    "PostDefeatDecision",
    "TurnSnapshot",
    "attribute_culprit",
    "create_failure_report",
    "is_debug_telemetry_enabled",
    "set_debug_telemetry",
]
