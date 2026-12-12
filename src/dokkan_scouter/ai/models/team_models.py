"""Solver output models for rotations and team recommendations."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, cast

from dokkan_scouter.ai.models._coerce import (
    safe_float as _safe_float,
)
from dokkan_scouter.ai.models._coerce import (
    safe_str as _safe_str,
)
from dokkan_scouter.ai.models.boss_models import BossStage
from dokkan_scouter.ai.models.card_models import DokkanCard


@dataclass(slots=True)
class RotationPair:
    """A pair of cards locked together in main rotation."""

    slot1: DokkanCard
    slot2: DokkanCard
    shared_links: list[str]
    shared_ki_links: list[str]
    synergy_score: float

    def to_dict(self) -> dict[str, Any]:
        """Serializes RotationPair into a dictionary for JSON persistence."""
        return {
            "slot1": self.slot1.to_dict(),
            "slot2": self.slot2.to_dict(),
            "shared_links": list(self.shared_links),
            "shared_ki_links": list(self.shared_ki_links),
            "synergy_score": self.synergy_score,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any] | Any) -> RotationPair:
        if isinstance(data, RotationPair):
            return data
        if not isinstance(data, dict):
            raise TypeError(f"Expected dict for RotationPair.from_dict, got {type(data)}")
        data = cast("dict[str, Any]", data)

        slot1_raw = data["slot1"]
        slot2_raw = data["slot2"]
        slot1 = slot1_raw if isinstance(slot1_raw, DokkanCard) else DokkanCard.from_dict(slot1_raw)
        slot2 = slot2_raw if isinstance(slot2_raw, DokkanCard) else DokkanCard.from_dict(slot2_raw)

        shared_links = list(data.get("shared_links") or [])
        shared_ki_links = list(data.get("shared_ki_links") or [])
        score = _safe_float(data.get("synergy_score"), 0.0)

        return cls(
            slot1=slot1,
            slot2=slot2,
            shared_links=shared_links,
            shared_ki_links=shared_ki_links,
            synergy_score=score,
        )


@dataclass(slots=True)
class TeamRecommendation:
    """Complete team build suggestion with tactical instructions."""

    leader: DokkanCard
    friend_leader: DokkanCard
    rotation_a: RotationPair
    rotation_b: RotationPair
    floaters: list[DokkanCard]
    all_cards: list[DokkanCard]
    tactical_analysis: str
    recommended_items: list[str] = field(default_factory=list[str])
    turn_plan: list[str] = field(default_factory=list[str])
    ai_reasoning: str | None = None
    target_missions: list[Any] = field(default_factory=list[Any])
    mission_summary: str | None = None
    boss_stage: Any = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "leader": self.leader.to_dict(),
            "friend_leader": self.friend_leader.to_dict(),
            "rotation_a": self.rotation_a.to_dict(),
            "rotation_b": self.rotation_b.to_dict(),
            "floaters": [c.to_dict() for c in self.floaters],
            "all_cards": [c.to_dict() for c in self.all_cards],
            "tactical_analysis": self.tactical_analysis,
            "recommended_items": list(self.recommended_items),
            "turn_plan": list(self.turn_plan),
            "ai_reasoning": self.ai_reasoning,
            "target_missions": self.target_missions,
            "mission_summary": self.mission_summary,
            "boss_stage": (
                self.boss_stage.to_dict()
                if hasattr(self.boss_stage, "to_dict")
                else self.boss_stage
            ),
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any] | Any) -> TeamRecommendation:
        if isinstance(data, cls):
            return data
        if not isinstance(data, dict):
            raise TypeError(f"Expected dict for TeamRecommendation.from_dict, got {type(data)}")
        data = cast("dict[str, Any]", data)
        boss_data = data.get("boss_stage")
        boss_stage = BossStage.from_dict(boss_data) if boss_data else None
        return cls(
            leader=DokkanCard.from_dict(data["leader"]),
            friend_leader=DokkanCard.from_dict(data["friend_leader"]),
            rotation_a=RotationPair.from_dict(data["rotation_a"]),
            rotation_b=RotationPair.from_dict(data["rotation_b"]),
            floaters=[
                DokkanCard.from_dict(c) for c in cast("list[Any]", data.get("floaters") or [])
            ],
            all_cards=[
                DokkanCard.from_dict(c) for c in cast("list[Any]", data.get("all_cards") or [])
            ],
            tactical_analysis=_safe_str(data.get("tactical_analysis"), ""),
            recommended_items=list(data.get("recommended_items") or []),
            turn_plan=list(data.get("turn_plan") or []),
            ai_reasoning=data.get("ai_reasoning"),
            target_missions=list(data.get("target_missions") or []),
            mission_summary=data.get("mission_summary"),
            boss_stage=boss_stage,
        )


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


__all__ = [
    "FailureReport",
    "RotationPair",
    "TeamRecommendation",
]
