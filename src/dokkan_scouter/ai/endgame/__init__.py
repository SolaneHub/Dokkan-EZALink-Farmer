"""Dokkan AI Endgame Pure Domain Models, Telemetry & Episodic Memory.

Provides:
- CombatTelemetryTracker & CombatRingBuffer: Pre-KO FIFO frame telemetry and action observation.
- Culprit attribution: Slot 7 immunity, direct attribution, and vulnerability sharing.
- EpisodicMemory: Persistent post-defeat decision tree and tactical retry memory.
"""

from __future__ import annotations

from dokkan_scouter.ai.endgame import memory, telemetry
from dokkan_scouter.ai.endgame.memory import EpisodicMemory
from dokkan_scouter.ai.endgame.telemetry import (
    CombatFrame,
    CombatRingBuffer,
    CombatTelemetryTracker,
    CulpritAttribution,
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
    "EpisodicMemory",
    "FailureReport",
    "PostDefeatDecision",
    "TurnSnapshot",
    "attribute_culprit",
    "create_failure_report",
    "is_debug_telemetry_enabled",
    "memory",
    "set_debug_telemetry",
    "telemetry",
]
