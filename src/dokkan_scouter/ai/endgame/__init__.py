"""Dokkan AI Endgame Pure Domain Models and Telemetry.

Provides:
- CombatTelemetryTracker & CombatRingBuffer: Pre-KO FIFO frame telemetry and action observation.
- Culprit attribution: Slot 7 immunity, direct attribution, and vulnerability sharing.
"""

from __future__ import annotations

from dokkan_scouter.ai.endgame import telemetry
from dokkan_scouter.ai.endgame.telemetry import (
    CombatFrame,
    CombatRingBuffer,
    CombatTelemetryTracker,
    CulpritAttribution,
    EpisodicMemoryProtocol,
    FailureReport,
    PostDefeatDecision,
    TurnSnapshot,
    attribute_culprit,
    create_failure_report,
    is_debug_telemetry_enabled,
    set_debug_telemetry,
)

__all__ = [
    "CombatFrame",
    "CombatRingBuffer",
    "CombatTelemetryTracker",
    "CulpritAttribution",
    "EpisodicMemoryProtocol",
    "FailureReport",
    "PostDefeatDecision",
    "TurnSnapshot",
    "attribute_culprit",
    "create_failure_report",
    "is_debug_telemetry_enabled",
    "set_debug_telemetry",
    "telemetry",
]
