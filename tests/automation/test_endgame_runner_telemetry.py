"""Tests for TurnSnapshot, CombatRingBuffer, and telemetry freezing."""

from __future__ import annotations

from pathlib import Path

import pytest
from tests.automation._endgame_helpers import make_card

from dokkan_scouter.ai.endgame import CombatRingBuffer
from dokkan_scouter.ai.endgame.telemetry import (
    CombatFrame,
    CombatTelemetryTracker,
    TurnSnapshot,
    is_debug_telemetry_enabled,
    set_debug_telemetry,
)

_BOSS_FIXTURE_PATH = (
    Path(__file__).resolve().parent.parent / "fixtures" / "boss_stages_fixture.json"
)


class TestTurnSnapshot:
    """Tests TurnSnapshot model capturing pre-turn combat telemetry."""

    def test_turn_snapshot_recording(self) -> None:
        c1 = make_card(101, "Goku", element=0)
        c2 = make_card(102, "Vegeta", element=3)
        c3 = make_card(103, "Trunks", element=4)

        snapshot = TurnSnapshot(
            turn_number=3,
            boss_phase_index=2,
            boss_element=3,
            boss_element_name="Extreme STR",
            boss_hp_percent=65.5,
            player_hp_percent=82.0,
            active_rotation=[c1, c2, c3],
            active_item="Whis",
        )

        assert snapshot.turn_number == 3
        assert snapshot.boss_phase_index == 2
        assert snapshot.boss_element == 3
        assert snapshot.boss_element_name == "Extreme STR"
        assert snapshot.boss_hp_percent == 65.5
        assert snapshot.player_hp_percent == 82.0
        assert len(snapshot.active_rotation) == 3
        assert snapshot.active_rotation[0].id == 101
        assert snapshot.active_rotation[1].id == 102
        assert snapshot.active_rotation[2].id == 103
        assert snapshot.active_item == "Whis"
        assert snapshot.timestamp > 0

        data = snapshot.to_dict()
        assert data["turn_number"] == 3
        assert data["active_rotation_ids"] == [101, 102, 103]
        assert data["active_item"] == "Whis"


class TestCombatRingBuffer:
    """Tests the rolling FIFO window of the pre-KO ring buffer."""

    def test_ring_buffer_fifo_capacity(self) -> None:
        ring = CombatRingBuffer(capacity=4)
        assert ring.capacity == 4
        assert len(ring) == 0

        # Push 5 frames to exceed capacity 4
        frames = [
            CombatFrame(frame_id=i, timestamp=float(i), player_hp_after=100.0 - i * 10)
            for i in range(1, 6)
        ]
        for f in frames:
            ring.record_frame(f)

        assert len(ring) == 4
        pre_ko = ring.get_pre_ko_frames()
        assert len(pre_ko) == 4
        # Frame 1 dropped, frames 2..5 preserved in FIFO order
        assert [f.frame_id for f in pre_ko] == [2, 3, 4, 5]

        # Push another frame
        ring.record_frame(CombatFrame(frame_id=6, timestamp=6.0, is_lethal=True))
        assert len(ring) == 4
        assert [f.frame_id for f in ring.get_pre_ko_frames()] == [3, 4, 5, 6]

        ring.clear()
        assert len(ring) == 0

    def test_ring_buffer_ten_frame_fifo_standard(self) -> None:
        """Sanfilippo spec: verifies standard 10-frame FIFO combat ring buffer behavior."""
        ring = CombatRingBuffer(capacity=10)
        assert ring.capacity == 10

        for i in range(1, 15):
            ring.record_frame(
                CombatFrame(
                    frame_id=i,
                    active_slot=(i % 3) + 1,
                    incoming_damage=10000 * i,
                    player_hp_after=max(0.0, 100.0 - i * 5),
                    is_lethal=(i == 14),
                )
            )

        assert len(ring) == 10
        frames = ring.get_pre_ko_frames()
        assert len(frames) == 10
        assert [f.frame_id for f in frames] == list(range(5, 15))
        assert frames[-1].is_lethal is True

    def test_ring_buffer_invalid_capacity(self) -> None:
        with pytest.raises(ValueError, match="capacity must be > 0"):
            CombatRingBuffer(capacity=0)


class TestTelemetryFreezing:
    """Verifies that extended telemetry ring-buffer accumulation is disabled during standard farming."""

    def test_standard_farming_ring_buffer_frozen_by_default(self) -> None:
        """In standard mode without --debug-telemetry, CombatTelemetryTracker skips non-lethal frames."""
        set_debug_telemetry(False)
        assert is_debug_telemetry_enabled() is False

        ring = CombatRingBuffer(capacity=4)
        tracker = CombatTelemetryTracker(ring_buffer=ring)

        frame = tracker.record_action(
            active_slot=1,
            target_card_id=101,
            incoming_damage=50000,
            player_hp_after=80.0,
            is_lethal=False,
        )

        assert frame is not None
        assert len(ring) == 0

        # But lethal frames must always be recorded for post-defeat culprit attribution
        lethal_frame = tracker.record_action(
            active_slot=2,
            target_card_id=102,
            incoming_damage=700000,
            player_hp_after=0.0,
            is_lethal=True,
        )
        assert lethal_frame is not None
        assert len(ring) == 1
        assert ring.get_pre_ko_frames()[0].target_card_id == 102

    def test_debug_telemetry_flag_enables_ring_buffer_accumulation(self) -> None:
        """When --debug-telemetry is set or debug_telemetry=True, ring_buffer records non-lethal frames."""
        try:
            set_debug_telemetry(True)
            assert is_debug_telemetry_enabled() is True

            ring = CombatRingBuffer(capacity=4)
            tracker = CombatTelemetryTracker(ring_buffer=ring)

            frame = tracker.record_action(
                active_slot=2,
                target_card_id=102,
                incoming_damage=700000,
                player_hp_after=50.0,
                is_lethal=False,
            )

            assert frame is not None
            assert len(ring) == 1
            assert ring.get_pre_ko_frames()[0].target_card_id == 102
        finally:
            set_debug_telemetry(False)


# ==============================================================================
# 2. Culprit Attribution & Friend Leader Immunity
# ==============================================================================
