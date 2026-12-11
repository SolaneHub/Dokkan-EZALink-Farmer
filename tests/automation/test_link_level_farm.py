from __future__ import annotations

import json
import os
import statistics
import subprocess
import time
from typing import TYPE_CHECKING, Any

import cv2
import numpy as np
import pytest
from tests.harness.fake_adb import FakeADBClient
from tests.harness.fake_clock import VirtualClock
from tests.harness.fake_vision_frames import (
    create_synthetic_difficulty_frame,
    create_synthetic_team_confirm_frame,
    paste_template_on_canvas,
)
from tests.harness.scenario_runner import FakeVision, FastSyntheticFrame

from dokkan_scouter.automation import stamina_meat
from dokkan_scouter.automation import vision as vision_mod
from dokkan_scouter.automation.stamina_meat import (
    AGED_MEAT_STA_VALUES,
    AgedMeatPlanner,
    MeatItemDetection,
    RestoreStaInspection,
    inspect_restore_sta_screen,
)
from dokkan_scouter.automation.tasks.base_task import BaseTask
from dokkan_scouter.automation.tasks.link_level_farm import LinkLevelFarmTask
from dokkan_scouter.automation.tasks.stage_farm import StageFarmTask
from dokkan_scouter.automation.vision import SHARED_OCR_CACHE, Vision
from dokkan_scouter.automation.vision.game_state import GameState, StateDetector
from dokkan_scouter.core.system_tools import AppPaths
from dokkan_scouter.integrations.adb_client import ADBClient

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path


class _FakeShellStdin:
    """In-memory stdin stream for fake persistent ADB shell processes."""

    def __init__(self, *, fail_on_write: bool = False) -> None:
        self.written: list[str] = []
        self.flushed: int = 0
        self.closed: bool = False
        self.fail_on_write: bool = fail_on_write

    def write(self, data: str) -> int:
        if self.fail_on_write:
            raise BrokenPipeError("Pipe broken")
        self.written.append(data)
        return len(data)

    def flush(self) -> None:
        self.flushed += 1

    def close(self) -> None:
        self.closed = True


class _FakeShellProcess:
    """In-memory Popen stub modeling the OS process boundary for ADBClient."""

    def __init__(self, *, fail_on_write: bool = False) -> None:
        self.stdin = _FakeShellStdin(fail_on_write=fail_on_write)
        self.terminated = False

    def poll(self) -> None:
        return None

    def terminate(self) -> None:
        self.terminated = True

    def wait(self, timeout: float | None = None) -> int:
        _ = timeout
        return 0


@pytest.fixture(scope="module")
def shared_vision() -> Vision:
    """Module-scoped Vision instance reusing loaded templates and pyramids."""
    return Vision()


class TestADBPerformance:
    """Verifies low-latency persistent shell operations and fallback mechanisms in ADBClient."""

    def test_tap_fast_and_burst_via_persistent_shell(self, monkeypatch: pytest.MonkeyPatch) -> None:
        client = ADBClient(serial="test_serial_123")
        fake_proc = _FakeShellProcess()

        def fake_popen(*_args: Any, **_kwargs: Any) -> _FakeShellProcess:
            return fake_proc

        monkeypatch.setattr(
            "dokkan_scouter.integrations.adb_client.subprocess.Popen",
            fake_popen,
        )

        # Test fast tap (< 5ms)
        client.tap_fast(500, 1000, delay_after=0.0)
        assert fake_proc.stdin.written[-1] == "input tap 500 1000\n"
        assert fake_proc.stdin.flushed >= 1

        # Test tap burst
        coords = [(100, 200), (300, 400), (500, 600)]
        client.tap_burst(coords, interval_ms=0)
        assert "input tap 100 200\n" in fake_proc.stdin.written
        assert "input tap 300 400\n" in fake_proc.stdin.written
        assert "input tap 500 600\n" in fake_proc.stdin.written

        # Test persistent shell swipe
        client.swipe(100, 200, 300, 400, duration_ms=100, delay_after=0.0)
        assert "input swipe 100 200 300 400 100\n" in fake_proc.stdin.written

    def test_tap_fast_fallback_on_pipe_error(self, monkeypatch: pytest.MonkeyPatch) -> None:
        client = ADBClient(serial="test_serial_123", adb_path="adb")
        broken_proc = _FakeShellProcess(fail_on_write=True)
        run_cmds: list[list[str]] = []

        class _Completed:
            returncode = 0
            stdout = ""
            stderr = ""

        def fake_run(cmd: list[str], **_kwargs: Any) -> _Completed:
            run_cmds.append(cmd)
            return _Completed()

        def fake_popen(*_args: Any, **_kwargs: Any) -> _FakeShellProcess:
            return broken_proc

        monkeypatch.setattr(
            "dokkan_scouter.integrations.adb_client.subprocess.Popen",
            fake_popen,
        )
        monkeypatch.setattr(
            "dokkan_scouter.integrations.adb_client.subprocess.run",
            fake_run,
        )

        client.tap_fast(300, 600, delay_after=0.0)
        assert broken_proc.terminated is True
        assert run_cmds == [
            [client.adb_path, "-s", "test_serial_123", "shell", "input", "tap", "300", "600"]
        ]

    def test_fake_adb_supports_fast_tap_and_burst(self) -> None:
        fake = FakeADBClient()
        fake.tap_fast(150, 250)
        assert len(fake.tap_history) == 1
        assert fake.tap_history[0]["x"] == 150
        assert fake.tap_history[0]["y"] == 250

        fake.tap_burst([(10, 20), (30, 40)], interval_ms=0)
        assert len(fake.tap_history) == 3
        assert fake.tap_history[1]["x"] == 10
        assert fake.tap_history[2]["x"] == 30


class TestVisionPyramidDownscaling:
    """Verifies fast pyramid template matching and template alignment."""

    def test_button_friend_refresh_detection_on_screen_before_start(
        self, shared_vision: Vision
    ) -> None:
        vision = shared_vision
        detector = StateDetector(vision)

        img = np.zeros((2400, 1080, 3), dtype=np.uint8)
        paste_template_on_canvas(
            img, "button_start", int(1080 * 0.75), int(2400 * 0.88), vision=vision
        )
        paste_template_on_canvas(
            img, "button_friend_refresh", int(1080 * 0.85), int(2400 * 0.585), vision=vision
        )

        state, meta = detector.detect(img)
        assert state == GameState.TEAM_CONFIRM
        assert "start_button" in meta
        assert "friend_refresh_button" in meta

        # Coordinate check: friend refresh button near X ~ 85%, Y ~ 58.5%
        fx, fy = meta["friend_refresh_button"]
        w, h = meta["screen_width"], meta["screen_height"]
        assert 0.80 <= fx / w <= 0.90
        assert 0.55 <= fy / h <= 0.65

    def test_auto_map_and_battle_state_detector_templates(self) -> None:
        vision = Vision(template_loader=lambda _name: None)
        detector = StateDetector(vision)

        # Map screen auto map button
        canvas_map = np.zeros((2400, 1080, 3), dtype=np.uint8)
        tmpl_map = np.full((60, 60, 3), 180, dtype=np.uint8)
        tmpl_map[10:50, 10:50] = 230
        vision.register_template("btn_auto_map_off", tmpl_map)
        canvas_map[200:260, 80:140] = tmpl_map

        state, meta = detector.detect(canvas_map)
        assert state == GameState.MAP_SCREEN
        assert "auto_map_button" in meta

        # Battle screen auto battle button
        vision2 = Vision(template_loader=lambda _name: None)
        detector2 = StateDetector(vision2)
        canvas_battle = np.zeros((2400, 1080, 3), dtype=np.uint8)
        tmpl_battle = np.full((60, 60, 3), 120, dtype=np.uint8)
        tmpl_battle[10:50, 10:50] = 70
        vision2.register_template("btn_auto_battle_off", tmpl_battle)
        canvas_battle[200:260, 80:140] = tmpl_battle

        state2, meta2 = detector2.detect(canvas_battle)
        assert state2 == GameState.BATTLE_SCREEN
        assert "auto_button" in meta2

    def test_pyramid_find_template_latency_under_35ms(self) -> None:
        screen = np.zeros((2400, 1080, 3), dtype=np.uint8)
        tmpl = np.zeros((80, 80, 3), dtype=np.uint8)
        cv2.circle(tmpl, (40, 40), 30, (200, 200, 50), -1)
        screen[1800:1880, 700:780] = tmpl

        vision = Vision(template_loader=lambda _name: tmpl)

        # Warm up
        _ = vision.find_template(screen, "button_start")

        samples_ms: list[float] = []
        match = None
        for _ in range(5):
            t0 = time.perf_counter()
            match = vision.find_template(screen, "button_start")
            t1 = time.perf_counter()
            samples_ms.append((t1 - t0) * 1000.0)

        median_ms = statistics.median(samples_ms)
        budget_ms = 75.0 if os.environ.get("CI") else 35.0
        assert match is not None
        assert median_ms < budget_ms, (
            f"Pyramid template matching median latency too high: {median_ms:.2f}ms "
            f"(budget {budget_ms:.1f}ms, samples={[round(s, 2) for s in samples_ms]})"
        )


class TestFarmingBoostAndFriendReset:
    """Tests boost depletion handling, friend reset on confirm, and stamina protection."""

    def test_team_confirm_invokes_boost_friend_reset_and_start(self, shared_vision: Vision) -> None:
        fake_adb = FakeADBClient()
        vision = shared_vision
        config = {
            "bot": {"loop_delay": 0.0},
            "farming": {"friend_selection_mode": "reset_on_confirm", "stamina_refill_mode": "none"},
        }

        task = StageFarmTask(
            adb=fake_adb,
            vision=vision,
            config=config,
            runs=1,
            use_boost=True,
        )

        screen = create_synthetic_team_confirm_frame(vision=vision)
        paste_template_on_canvas(screen, "button_friend_refresh", 915, 1405, vision=vision)
        paste_template_on_canvas(screen, "button_boost_off", 700, 1860, vision=vision)
        fake_adb.set_current_frame(screen)
        fake_adb.add_transition(
            int(1080 * 0.75),
            int(2400 * 0.88),
            radius=80,
            callback=lambda _x, _y: task.stop(),
        )

        with VirtualClock():
            task.run()

        assert len(fake_adb.tap_history) == 3
        boost_tap, refresh_tap, start_tap = fake_adb.tap_history
        assert abs(boost_tap["x"] - 700) <= 20
        assert abs(boost_tap["y"] - 1860) <= 20
        assert abs(refresh_tap["x"] - 915) <= 20
        assert abs(refresh_tap["y"] - 1405) <= 20
        assert abs(start_tap["x"] - int(1080 * 0.75)) <= 20
        assert abs(start_tap["y"] - int(2400 * 0.88)) <= 20

    def test_boost_depletion_modal_auto_switches_boost_off(self, shared_vision: Vision) -> None:
        fake_adb = FakeADBClient()
        vision = shared_vision
        config = {"farming": {}}
        task = BaseTask(adb=fake_adb, vision=vision, config=config)
        task.use_boost = True

        screen = np.zeros((2400, 1080, 3), dtype=np.uint8)
        paste_template_on_canvas(screen, "button_boost_off", 700, 1860, vision=vision)
        alert_screen = np.zeros((2400, 1080, 3), dtype=np.uint8)
        paste_template_on_canvas(alert_screen, "button_ok", 540, 1200, vision=vision)
        fake_adb.set_current_frame(screen)
        fake_adb.add_transition(700, 1860, radius=40, next_frame=alert_screen)

        # When tapping boost, an OK dialog appears (charges 0/3)
        task.handle_boost_toggle(screen, 1080, 2400, {"boost_off": (700, 1860)})
        assert task.use_boost is False
        # Verify OK was clicked to dismiss the dialog
        assert any(
            abs(tap["x"] - 540) <= 15 and abs(tap["y"] - 1200) <= 15 for tap in fake_adb.tap_history
        )

    def test_boost_toggle_on_attempt_again_modal_does_not_false_deplete(
        self, shared_vision: Vision
    ) -> None:
        fake_adb = FakeADBClient()
        vision = shared_vision
        config = {"farming": {}}
        task = BaseTask(adb=fake_adb, vision=vision, config=config)
        task.use_boost = True

        modal_screen = np.zeros((2400, 1080, 3), dtype=np.uint8)
        paste_template_on_canvas(modal_screen, "button_ok", 750, 1400, vision=vision)
        paste_template_on_canvas(modal_screen, "button_cancel", 320, 1400, vision=vision)
        fake_adb.set_current_frame(modal_screen)
        # Attempt Again modal has ok_button and cancel_button
        meta = {
            "boost_off": (700, 1860),
            "ok_button": (750, 1400),
            "cancel_button": (320, 1400),
        }

        # Boost is enabled; Attempt Again modal still present with both OK and Cancel
        task.handle_boost_toggle(modal_screen, 1080, 2400, meta)
        # Must NOT set use_boost to False!
        assert task.use_boost is True
        # Must NOT click OK on the Attempt Again modal here (dismiss_results_and_popups will click it)
        assert not any(
            abs(tap["x"] - 750) <= 20 and abs(tap["y"] - 1400) <= 20 for tap in fake_adb.tap_history
        )

    def test_boost_depletion_on_modal_confirm_when_alert_covers_cancel(
        self, shared_vision: Vision
    ) -> None:
        fake_adb = FakeADBClient()
        vision = shared_vision
        config = {"farming": {}}
        task = BaseTask(adb=fake_adb, vision=vision, config=config)
        task.use_boost = True

        alert_screen = np.zeros((2400, 1080, 3), dtype=np.uint8)
        paste_template_on_canvas(alert_screen, "button_ok", 540, 1200, vision=vision)
        fake_adb.set_current_frame(alert_screen)
        meta = {
            "boost_off": (700, 1860),
            "ok_button": (750, 1400),
            "cancel_button": (320, 1400),
        }

        # Alert dialog pops up over modal: OK button present, cancel button absent
        task.handle_boost_toggle(alert_screen, 1080, 2400, meta)
        # Depleted! Must set use_boost to False
        assert task.use_boost is False
        # Must tap alert OK (540, 1200)
        assert any(
            abs(tap["x"] - 540) <= 15 and abs(tap["y"] - 1200) <= 15 for tap in fake_adb.tap_history
        )

    def test_friend_select_first_card_fallback(self, shared_vision: Vision) -> None:
        fake_adb = FakeADBClient()
        vision = FakeVision(fallback=shared_vision)
        config = {"farming": {"friend_selection_mode": "reset_on_confirm"}}
        task = BaseTask(adb=fake_adb, vision=vision, config=config)

        task.handle_friend_select(1080, 2400, {})
        assert len(fake_adb.tap_history) == 1
        assert fake_adb.tap_history[0]["x"] == int(1080 * 0.50)
        assert fake_adb.tap_history[0]["y"] == int(2400 * 0.32)

    def test_stamina_refill_never_uses_dragon_stones(self, shared_vision: Vision) -> None:
        fake_adb = FakeADBClient()
        vision = FakeVision(fallback=shared_vision)

        # Case 1: Refill mode disabled -> Cancel
        config1 = {"farming": {"stamina_refill_mode": "none"}}
        task1 = BaseTask(adb=fake_adb, vision=vision, config=config1)
        res1 = task1.handle_stamina_refill(1080, 2400, {"cancel_button": (324, 1440)})
        assert res1 is False
        assert fake_adb.tap_history[-1]["x"] == 324
        assert fake_adb.tap_history[-1]["y"] == 1440

        # Case 2: Refill mode meat, but no meat available -> Cancel, NEVER Dragon Stones
        config2 = {"farming": {"stamina_refill_mode": "meat"}}
        task2 = BaseTask(adb=fake_adb, vision=vision, config=config2)
        fake_adb.set_current_frame(np.zeros((2400, 1080, 3), dtype=np.uint8))
        res2 = task2.handle_stamina_refill(1080, 2400, {"cancel_button": (324, 1440)})
        assert res2 is False
        assert fake_adb.tap_history[-1]["x"] == 324
        assert fake_adb.tap_history[-1]["y"] == 1440


class TestLinkLevelFarmingRevamp:
    """Verifies team preservation, slot_y ratio fix, and animation skipping in link farm."""

    def test_link_farm_preserves_deck_default(self, shared_vision: Vision) -> None:
        fake_adb = FakeADBClient()
        vision = FakeVision(fallback=shared_vision)
        config = {"link_leveling": {}}
        task = LinkLevelFarmTask(adb=fake_adb, vision=vision, config=config)

        # Must be False by default so user's deck is NOT wiped every run
        assert task.rebuild_team_every_run is False

    def test_check_and_swap_rebuilds_team_when_any_slot_missing(
        self, shared_vision: Vision
    ) -> None:
        fake_adb = FakeADBClient()
        vision = FakeVision(fallback=shared_vision)
        config = {
            "link_leveling": {
                "auto_swap_maxed_units": True,
                "protected_slots": [],
            }
        }
        task = LinkLevelFarmTask(adb=fake_adb, vision=vision, config=config)
        task.box_filter_initialized = True

        # TEAM_EDIT frame with slot 2 missing from 'Level Up Possible' box (maxed to Lv. 10)
        frame_missing_slot2 = np.zeros((2400, 1080, 3), dtype=np.uint8).view(FastSyntheticFrame)
        frame_missing_slot2.state = GameState.TEAM_EDIT
        frame_missing_slot2.meta_lookup = {
            "button_confirm_formation": (950, 2112, 0.99),
            "button_deck_remove_all": (982, 720, 0.99),
            **{
                f"badge_team_slot_{slot}": (100 + slot * 120, 500, 0.99) for slot in (1, 3, 4, 5, 6)
            },
        }

        fake_adb.set_current_frame(frame_missing_slot2)
        with VirtualClock():
            swapped = task.check_and_swap_team_via_filter(1080, 2400, {})

        assert swapped is True
        # Observable rebuild taps: Remove All + 6 box cards + Confirm Formation
        taps = [(t["x"], t["y"]) for t in fake_adb.tap_history]
        assert any(abs(x - 982) <= 20 and abs(y - 720) <= 20 for x, y in taps)
        assert any(abs(x - 950) <= 20 and abs(y - 2112) <= 20 for x, y in taps)
        assert len(taps) >= 8

    def test_link_farm_boost_toggle_called_when_boost_is_false(self, shared_vision: Vision) -> None:
        fake_adb = FakeADBClient()
        vision = shared_vision
        config = {"link_leveling": {"rebuild_team_every_run": False}}
        task = LinkLevelFarmTask(
            adb=fake_adb,
            vision=vision,
            config=config,
            use_boost=False,
        )

        # Stage select screen with boost currently ON (no button_boost_off) -> must tap to disable boost
        stage_screen = create_synthetic_difficulty_frame(vision=vision)
        meta = {"diff_super": (540, 960)}
        task.handle_boost_toggle(stage_screen, 1080, 2400, meta)
        assert len(fake_adb.tap_history) == 1
        assert fake_adb.tap_history[0]["x"] == int(1080 * 0.64)
        assert fake_adb.tap_history[0]["y"] == int(2400 * 0.777)

        # When button_boost_off is already present, must NOT tap boost again
        fake_adb.clear_history()
        paste_template_on_canvas(stage_screen, "button_boost_off", 691, 1864, vision=vision)
        task.handle_boost_toggle(stage_screen, 1080, 2400, meta)
        assert fake_adb.tap_history == []

    def test_state_detector_quest_area_list_and_stage_select(self, shared_vision: Vision) -> None:
        allowed = {"button_back_green", "diff_super"}
        vision = Vision(
            template_loader=lambda name: (
                shared_vision.load_template(name) if name in allowed else None
            )
        )
        detector = StateDetector(vision)

        # 1. Quest Area Stage List with green back button at y < 0.88 * h
        canvas_quest = np.zeros((2400, 1080, 3), dtype=np.uint8)
        paste_template_on_canvas(canvas_quest, "button_back_green", 152, 1899, vision=vision)
        st, meta = detector.detect(canvas_quest)
        assert st == GameState.QUEST_SELECT
        assert "back_green_button" in meta

        # 2. Stage select with diff_super
        canvas_stage = np.zeros((2400, 1080, 3), dtype=np.uint8)
        paste_template_on_canvas(canvas_stage, "diff_super", 194, 1389, vision=vision)
        st_stage, meta_stage = detector.detect(canvas_stage)
        assert st_stage == GameState.STAGE_SELECT
        assert "diff_super" in meta_stage


class TestAutoControlHardening:
    """Regression tests for Auto Map / Auto Battle detection, cooldowns, and filter speed."""

    def test_desaturated_green_auto_battle_on_not_detected_as_off(
        self, shared_vision: Vision
    ) -> None:
        vision = shared_vision
        on_tmpl = vision.load_template("btn_auto_battle_on")
        off_tmpl = vision.load_template("btn_auto_battle_off")
        if on_tmpl is None or off_tmpl is None:
            pytest.skip("Auto battle templates not available")

        # Desaturate ON button by 45% (simulating flash/overlay)
        gray3 = cv2.cvtColor(cv2.cvtColor(on_tmpl, cv2.COLOR_BGR2GRAY), cv2.COLOR_GRAY2BGR)
        desat_on = cv2.addWeighted(on_tmpl, 0.55, gray3, 0.45, 0)

        from dokkan_scouter.automation.vision import screen_finders

        canvas_on = np.zeros((2400, 1080, 3), dtype=np.uint8)
        canvas_on[2078 : 2078 + on_tmpl.shape[0], 620 : 620 + on_tmpl.shape[1]] = desat_on
        assert screen_finders.find_auto_battle_off(vision, canvas_on) is None
        assert screen_finders.find_auto_battle_on(vision, canvas_on) is not None

        # Genuine grey OFF button must still be detected
        canvas_off = np.zeros((2400, 1080, 3), dtype=np.uint8)
        canvas_off[2078 : 2078 + off_tmpl.shape[0], 620 : 620 + off_tmpl.shape[1]] = off_tmpl
        assert screen_finders.find_auto_battle_off(vision, canvas_off) is not None

    def test_ensure_stage_auto_controls_cooldown_prevents_double_toggle(
        self, shared_vision: Vision
    ) -> None:
        fake_adb = FakeADBClient()
        vision = shared_vision
        task = BaseTask(adb=fake_adb, vision=vision, config={})
        screen = np.zeros((2400, 1080, 3), dtype=np.uint8)
        paste_template_on_canvas(screen, "btn_auto_battle_off", 675, 2108, vision=vision)

        assert task.ensure_stage_auto_controls(screen) is True
        # Immediate second call within cooldown must NOT tap again
        assert task.ensure_stage_auto_controls(screen) is False
        assert len(fake_adb.tap_history) == 1

    def test_check_team_links_uses_only_level_up_possible_and_detects_missing_slot(
        self, shared_vision: Vision
    ) -> None:
        fake_adb = FakeADBClient()
        vision = FakeVision(fallback=shared_vision)
        task = LinkLevelFarmTask(adb=fake_adb, vision=vision, config={})

        frame_all_6 = np.zeros((2400, 1080, 3), dtype=np.uint8).view(FastSyntheticFrame)
        frame_all_6.state = GameState.TEAM_EDIT
        frame_all_6.meta_lookup = {
            "header_link_skill_level": (540, 1105, 0.99),
            "btn_released_selected": (300, 900, 0.99),
            "btn_level_up_possible_unselected": (300, 1200, 0.99),
            "btn_all_at_max_unselected": (700, 1200, 0.99),
            "button_ok": (540, 2232, 0.99),
            **{f"badge_team_slot_{slot}": (100 + slot * 120, 500, 0.99) for slot in range(1, 7)},
        }
        fake_adb.set_current_frame(frame_all_6)

        # First check: sets 'level_up_possible' once (never 'all_at_max'), all 6 slots visible -> none maxed
        with VirtualClock():
            status = task.check_team_links_via_filter(1080, 2400)
        assert all(not v for v in status.values())
        assert task.box_filter_initialized is True
        assert len(fake_adb.swipe_history) == 1
        taps = [(t["x"], t["y"]) for t in fake_adb.tap_history]
        assert (300, 1200) in taps
        assert (700, 1200) not in taps
        assert (540, 2232) in taps

        # Subsequent check (filter already initialized): does NOT reopen filter, detects missing slot 4 as maxed
        fake_adb.clear_history()
        frame_missing_4 = np.zeros((2400, 1080, 3), dtype=np.uint8).view(FastSyntheticFrame)
        frame_missing_4.state = GameState.TEAM_EDIT
        frame_missing_4.meta_lookup = {
            f"badge_team_slot_{slot}": (100 + slot * 120, 500, 0.99) for slot in (1, 2, 3, 5, 6)
        }
        fake_adb.set_current_frame(frame_missing_4)

        status2 = task.check_team_links_via_filter(1080, 2400)
        assert status2[4] is True
        assert all(not status2[s] for s in (1, 2, 3, 5, 6))
        assert fake_adb.tap_history == []
        assert fake_adb.swipe_history == []

    def test_dismiss_results_never_clicks_right_shifted_ok_when_prefer_again(
        self, shared_vision: Vision
    ) -> None:
        fake_adb = FakeADBClient()
        vision = FakeVision(fallback=shared_vision)
        task = BaseTask(adb=fake_adb, vision=vision, config={})
        screen = np.zeros((2400, 1080, 3), dtype=np.uint8)
        meta = {"ok_button": (780, 2050)}  # Right-shifted OK next to Attempt Again

        task.dismiss_results_and_popups(1080, 2400, meta, prefer_again=True, screen=screen)

        assert len(fake_adb.tap_history) == 1
        # Must tap Attempt Again on the left (~302, 2050), NOT OK at (780, 2050)
        assert fake_adb.tap_history[0]["x"] < 400
        assert fake_adb.tap_history[0]["y"] == 2050


def _stub_adb_subprocess(
    monkeypatch: pytest.MonkeyPatch,
    handler: Callable[[list[str], str | None], str],
) -> None:
    """Stubs subprocess.run at the ADB OS boundary, passing (adb_args, serial) to handler."""

    def fake_subprocess_run(cmd: list[str], **_kwargs: object) -> subprocess.CompletedProcess[str]:
        if len(cmd) >= 3 and cmd[1] == "-s":
            serial: str | None = cmd[2]
            args = cmd[3:]
        else:
            serial = None
            args = cmd[1:]
        stdout = handler(args, serial)
        return subprocess.CompletedProcess(cmd, 0, stdout=stdout, stderr="")

    monkeypatch.setattr(subprocess, "run", fake_subprocess_run)


class TestADBWirelessDiscovery:
    """Verifies automatic Wi-Fi Wireless Debugging discovery without USB."""

    @pytest.fixture
    def isolated_app_dir(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
        monkeypatch.setattr(AppPaths, "get_base_dir", lambda: str(tmp_path))
        return tmp_path

    def test_build_cmd_skips_serial_for_global_commands(self) -> None:
        client = ADBClient(serial="192.168.1.169:5555", adb_path="adb")
        adb = client.adb_path
        assert client.build_cmd(["devices", "-l"]) == [adb, "devices", "-l"]
        assert client.build_cmd(["connect", "192.168.1.169:46879"]) == [
            adb,
            "connect",
            "192.168.1.169:46879",
        ]
        assert client.build_cmd(["mdns", "services"]) == [adb, "mdns", "services"]
        assert client.build_cmd(["shell", "wm", "size"]) == [
            adb,
            "-s",
            "192.168.1.169:5555",
            "shell",
            "wm",
            "size",
        ]

    def test_parse_mdns_services_output(self) -> None:
        raw = (
            "List of discovered mdns services\n"
            "adb-RZCTB0ETG9L-M36txo\t_adb-tls-connect._tcp.\t192.168.1.169:46879\n"
            "adb-OTHER-123\t_adb-tls-pairing._tcp.\t192.168.1.169:33055\n"
        )
        assert ADBClient.parse_mdns_services_output(raw) == ["192.168.1.169:46879"]

    def test_auto_connect_discovers_wifi_phone_and_prefers_over_emulator(
        self, isolated_app_dir: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        _ = isolated_app_dir
        client = ADBClient(adb_path="adb")
        mdns_out = "adb-RZCTB0ETG9L-M36txo\t_adb-tls-connect._tcp.\t192.168.1.169:46879\n"
        connected_wifi = False

        def handle(args: list[str], _serial: str | None) -> str:
            nonlocal connected_wifi
            if args == ["devices", "-l"]:
                if not connected_wifi:
                    return (
                        "List of devices attached\n"
                        "127.0.0.1:5555 device product:sdk model:Emulator\n"
                    )
                return (
                    "List of devices attached\n"
                    "127.0.0.1:5555 device product:sdk model:Emulator\n"
                    "192.168.1.169:46879 device product:a53x model:SM_A536B\n"
                )
            if args == ["mdns", "services"]:
                return mdns_out
            if args == ["connect", "192.168.1.169:46879"]:
                connected_wifi = True
                return "connected to 192.168.1.169:46879"
            if args == ["shell", "wm", "size"]:
                return "Physical size: 1080x2400"
            return ""

        _stub_adb_subprocess(monkeypatch, handle)
        serial = client.auto_connect()
        assert serial == "192.168.1.169:46879"
        assert client.get_screen_size() == (1080, 2400)

    def test_pair_wireless_pairs_and_connects(
        self, isolated_app_dir: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        _ = isolated_app_dir
        client = ADBClient(adb_path="adb")
        seen_cmds: list[list[str]] = []

        def handle(args: list[str], _serial: str | None) -> str:
            seen_cmds.append(args)
            if args == ["pair", "192.168.1.169:33055", "599596"]:
                return "Successfully paired to 192.168.1.169:33055"
            if args == ["mdns", "services"]:
                return "adb-RZCTB0ETG9L-M36txo\t_adb-tls-connect._tcp.\t192.168.1.169:46879\n"
            if args == ["connect", "192.168.1.169:46879"]:
                return "connected to 192.168.1.169:46879"
            return ""

        _stub_adb_subprocess(monkeypatch, handle)
        out = client.pair_wireless("192.168.1.169:33055", "599596")
        assert "Successfully paired" in out
        assert ["pair", "192.168.1.169:33055", "599596"] in seen_cmds
        assert ["connect", "192.168.1.169:46879"] in seen_cmds

    def test_auto_connect_matches_rebooted_phone_by_device_id_when_ip_port_changes(
        self, isolated_app_dir: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        cache_path = isolated_app_dir / "wireless_devices.json"
        cache_path.write_text(
            json.dumps(
                [
                    {
                        "ip": "192.168.1.169",
                        "port": 46879,
                        "serial": "192.168.1.169:46879",
                        "device_id": "RZCTB0ETG9L",
                        "ts": 1000,
                    }
                ]
            ),
            encoding="utf-8",
        )

        client = ADBClient(serial="192.168.1.169:46879", adb_path="adb")

        def handle(args: list[str], serial: str | None) -> str:
            if args == ["devices", "-l"]:
                return (
                    "List of devices attached\n"
                    "192.168.1.201:39001 device product:other model:Pixel\n"
                    "192.168.1.205:41234 device product:a53x model:SM_A536B\n"
                )
            if args == ["shell", "getprop", "ro.serialno"]:
                return "OTHER123" if serial == "192.168.1.201:39001" else "RZCTB0ETG9L"
            if args == ["shell", "wm", "size"]:
                return "Physical size: 1080x2400"
            return ""

        _stub_adb_subprocess(monkeypatch, handle)
        chosen = client.auto_connect()
        assert chosen == "192.168.1.205:41234"
        assert client.device_id == "RZCTB0ETG9L"
        cache = json.loads(cache_path.read_text(encoding="utf-8"))
        assert len(cache) == 1
        assert cache[0]["ip"] == "192.168.1.205"
        assert cache[0]["port"] == 41234
        assert cache[0]["device_id"] == "RZCTB0ETG9L"

    def test_list_devices_disconnects_stale_offline_wireless(
        self, isolated_app_dir: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        _ = isolated_app_dir
        client = ADBClient(adb_path="adb")
        disconnected: list[str] = []
        reconnected = False

        def handle(args: list[str], _serial: str | None) -> str:
            nonlocal reconnected
            if args == ["devices", "-l"]:
                if not reconnected:
                    return "List of devices attached\n192.168.1.169:46879 offline transport_id:1\n"
                return (
                    "List of devices attached\n"
                    "192.168.1.169:49999 device product:a53x model:SM_A536B\n"
                )
            if args[0] == "disconnect":
                disconnected.append(args[1])
                return f"disconnected {args[1]}"
            if args == ["mdns", "services"]:
                return "adb-RZCTB0ETG9L-M36txo\t_adb-tls-connect._tcp.\t192.168.1.169:49999\n"
            if args == ["connect", "192.168.1.169:49999"]:
                reconnected = True
                return "connected to 192.168.1.169:49999"
            return ""

        _stub_adb_subprocess(monkeypatch, handle)
        devices = client.list_devices(discover_wireless=True)
        assert disconnected == ["192.168.1.169:46879"]
        assert [d["serial"] for d in devices] == ["192.168.1.169:49999"]

    def test_run_cmd_hot_reconnects_when_wireless_device_reboots(
        self, isolated_app_dir: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        _ = isolated_app_dir
        client = ADBClient(serial="192.168.1.169:46879", adb_path="adb")
        client.device_id = "RZCTB0ETG9L"
        reconnected = False

        def handle(args: list[str], serial: str | None) -> str:
            nonlocal reconnected
            if serial == "192.168.1.169:46879":
                raise subprocess.CalledProcessError(
                    1, ["adb", "-s", serial, *args], stderr=f"error: device '{serial}' not found"
                )
            if args == ["disconnect", "192.168.1.169:46879"]:
                return "disconnected\n"
            if args == ["mdns", "services"]:
                return "adb-RZCTB0ETG9L-M36txo\t_adb-tls-connect._tcp.\t192.168.1.169:49999\n"
            if args == ["connect", "192.168.1.169:49999"]:
                reconnected = True
                return "connected to 192.168.1.169:49999\n"
            if args == ["devices", "-l"]:
                return (
                    "List of devices attached\n"
                    "192.168.1.169:49999 device product:a53x model:SM_A536B\n"
                    if reconnected
                    else "List of devices attached\n"
                )
            if serial == "192.168.1.169:49999":
                if args[-2:] == ["getprop", "ro.serialno"]:
                    return "RZCTB0ETG9L\n"
                if args[-2:] == ["wm", "size"]:
                    return "Physical size: 1080x2400\n"
            return ""

        _stub_adb_subprocess(monkeypatch, handle)
        out = client.run_cmd(["shell", "wm", "size"])
        assert out == "Physical size: 1080x2400"
        assert client.serial == "192.168.1.169:49999"

    def test_pair_wireless_auto_and_qr_discovery(
        self, isolated_app_dir: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        _ = isolated_app_dir
        svc, pwd, payload = ADBClient.build_wireless_qr_payload("ADB_WIFI_test123", "secretpw")
        assert payload == "WIFI:T:ADB;S:ADB_WIFI_test123;P:secretpw;;"
        assert len(ADBClient.render_qr_terminal(payload).splitlines()) > 5

        client = ADBClient(adb_path="adb")
        seen_pairs: list[tuple[str, str]] = []

        def handle(args: list[str], _serial: str | None) -> str:
            if args == ["mdns", "services"]:
                return (
                    "adb-RZCTB0ETG9L-123\t_adb-tls-pairing._tcp.\t192.168.1.169:33055\n"
                    "ADB_WIFI_test123\t_adb-tls-pairing._tcp.\t192.168.1.169:37777\n"
                )
            if args[0] == "pair":
                seen_pairs.append((args[1], args[2]))
                return f"Successfully paired to {args[1]}"
            return ""

        _stub_adb_subprocess(monkeypatch, handle)
        out_auto = client.pair_wireless_auto("599596")
        assert "Successfully paired" in out_auto

        out_qr = client.pair_wireless_qr(svc, pwd, timeout_s=2.0, poll_interval_s=0.05)
        assert "Successfully paired" in out_qr
        assert seen_pairs == [
            ("192.168.1.169:33055", "599596"),
            ("192.168.1.169:37777", "secretpw"),
        ]

    def test_enable_wifi_from_usb(
        self, isolated_app_dir: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        _ = isolated_app_dir
        client = ADBClient(adb_path="adb")
        wifi_connected = False

        def handle(args: list[str], _serial: str | None) -> str:
            nonlocal wifi_connected
            if args == ["devices", "-l"]:
                base = "List of devices attached\nRZCTB0ETG9L device product:a53x model:SM_A536B\n"
                if wifi_connected:
                    base += "192.168.1.169:5555 device product:a53x model:SM_A536B\n"
                return base
            if args == ["shell", "ip", "-f", "inet", "addr", "show", "wlan0"]:
                return "26: wlan0: <BROADCAST,MULTICAST,UP>\n    inet 192.168.1.169/24 brd 192.168.1.255 scope global wlan0\n"
            if args == ["tcpip", "5555"]:
                return "restarting in TCP mode port: 5555"
            if args == ["connect", "192.168.1.169:5555"]:
                wifi_connected = True
                return "connected to 192.168.1.169:5555"
            if args == ["shell", "getprop", "ro.serialno"]:
                return "RZCTB0ETG9L"
            if args == ["shell", "wm", "size"]:
                return "Physical size: 1080x2400"
            return ""

        _stub_adb_subprocess(monkeypatch, handle)
        with VirtualClock():
            serial = client.enable_wifi_from_usb()
        assert serial == "192.168.1.169:5555"
        assert client.serial == "192.168.1.169:5555"


class TestHomogeneousAgedMeatRefill:
    """Verifies balanced/homogeneous S (20), M (60), L (100) Aged Meat consumption and meat flag."""

    def test_equal_stocks_rotate_homogeneously_without_draining_l_or_m(self) -> None:
        planner = AgedMeatPlanner()
        counts = {"S": 5, "M": 5, "L": 5}
        seq: list[str] = []
        for _ in range(9):
            sz = planner.choose_next_size(counts)
            assert sz is not None
            seq.append(sz)
            counts[sz] -= 1
            planner.record_usage(sz)

        # Must rotate uniformly S -> M -> L -> S -> M -> L -> S -> M -> L
        assert seq == ["S", "M", "L", "S", "M", "L", "S", "M", "L"]
        assert counts == {"S": 2, "M": 2, "L": 2}

    def test_unequal_stocks_equalize_from_highest_inventory_first(self) -> None:
        planner = AgedMeatPlanner()
        counts = {"S": 10, "M": 7, "L": 4}
        seq: list[str] = []
        for _ in range(9):
            sz = planner.choose_next_size(counts)
            assert sz is not None
            seq.append(sz)
            counts[sz] -= 1
            planner.record_usage(sz)

        # L must remain untouched until S and M drop down to 4
        assert counts["L"] == 4
        assert counts == {"S": 4, "M": 4, "L": 4}

    def test_final_run_small_needed_sta_prefers_s_to_avoid_waste(self) -> None:
        planner = AgedMeatPlanner()
        counts = {"S": 5, "M": 10, "L": 10}
        assert planner.choose_next_size(counts, needed_sta=15, runs_remaining=1) == "S"

    def test_plan_accumulates_needed_sta_homogeneously(self) -> None:
        planner = AgedMeatPlanner()
        counts = {"S": 8, "M": 8, "L": 8}
        plan = planner.choose_refill_plan(counts, needed_sta=27)
        total_sta = sum(AGED_MEAT_STA_VALUES[s] for s in plan)
        assert total_sta >= 27
        assert plan == ["S", "M"]

    def test_ocr_inspection_ignores_dragon_stone_and_parses_meat_counts(
        self, shared_vision: Vision
    ) -> None:
        vision = shared_vision
        screen = np.full((2400, 1080, 3), 20, dtype=np.uint8)
        paste_template_on_canvas(screen, "button_ok", 720, 1650, vision=vision)
        fake_ocr_results = [
            ([[100, 600], [500, 600], [500, 640], [100, 640]], "Dragon Stone"),
            ([[700, 600], [850, 600], [850, 640], [700, 640]], "x608"),
            ([[100, 900], [500, 900], [500, 940], [100, 940]], "Aged Meat (S)"),
            ([[550, 900], [680, 900], [680, 940], [550, 940]], "x12"),
            ([[820, 900], [880, 900], [880, 940], [820, 940]], "+"),
            ([[100, 1100], [500, 1100], [500, 1140], [100, 1140]], "Aged Meat (M)"),
            ([[550, 1100], [680, 1100], [680, 1140], [550, 1140]], "x8"),
            ([[820, 1100], [880, 1100], [880, 1140], [820, 1140]], "+"),
            ([[100, 1300], [500, 1300], [500, 1340], [100, 1340]], "Aged Meat (L)"),
            ([[550, 1300], [680, 1300], [680, 1340], [550, 1340]], "x3"),
            ([[820, 1300], [880, 1300], [880, 1340], [820, 1340]], "+"),
        ]

        def _fake_ocr(_img: Any) -> tuple[list[Any], None]:
            return (fake_ocr_results, None)

        insp = inspect_restore_sta_screen(screen, vision, ocr=_fake_ocr)
        assert insp.counts == {"S": 12, "M": 8, "L": 3}
        assert insp.items["S"].tap_coords == (850, 920)
        assert insp.items["M"].tap_coords == (850, 1120)
        assert insp.items["L"].tap_coords == (850, 1320)

    def test_use_meat_flag_overrides_config_and_selects_highest_stock_meat(
        self, shared_vision: Vision, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        fake_adb = FakeADBClient()
        vision = shared_vision
        # Even though config has stamina_refill_mode='none', use_meat=True enables meat refill
        config = {"farming": {"stamina_refill_mode": "none"}}
        task = StageFarmTask(adb=fake_adb, vision=vision, config=config, use_meat=True)
        assert task.get_stamina_refill_mode() == "meat"

        fake_ocr_results = [
            ([[100, 900], [500, 900], [500, 940], [100, 940]], "Aged Meat (S)"),
            ([[550, 900], [680, 900], [680, 940], [550, 940]], "x20"),
            ([[820, 900], [880, 900], [880, 940], [820, 940]], "+"),
            ([[100, 1100], [500, 1100], [500, 1140], [100, 1140]], "Aged Meat (M)"),
            ([[550, 1100], [680, 1100], [680, 1140], [550, 1140]], "x5"),
            ([[820, 1100], [880, 1100], [880, 1140], [820, 1140]], "+"),
            ([[100, 1300], [500, 1300], [500, 1340], [100, 1340]], "Aged Meat (L)"),
            ([[550, 1300], [680, 1300], [680, 1340], [550, 1340]], "x2"),
            ([[820, 1300], [880, 1300], [880, 1340], [820, 1340]], "+"),
        ]

        def _fake_ocr(_img: Any) -> tuple[list[Any], None]:
            return (fake_ocr_results, None)

        non_blank = np.full((2400, 1080, 3), 25, dtype=np.uint8)
        paste_template_on_canvas(non_blank, "button_ok", 720, 1650, vision=vision)
        fake_adb.set_current_frame(non_blank)
        monkeypatch.setitem(SHARED_OCR_CACHE, "instance", _fake_ocr)

        ok = task.handle_stamina_refill(1080, 2400, {"cancel_button": (324, 1440)})
        assert ok is True
        # Must tap S (+ button at 850, 920) then OK (near 720, 1650)
        assert fake_adb.tap_history[0]["x"] == 850
        assert fake_adb.tap_history[0]["y"] == 920
        assert abs(fake_adb.tap_history[1]["x"] - 720) <= 15
        assert abs(fake_adb.tap_history[1]["y"] - 1650) <= 15
        assert task.meat_planner.session_used == {"S": 1, "M": 0, "L": 0}

    def test_zero_overflow_never_exceeds_max_sta(self) -> None:
        planner = AgedMeatPlanner()
        counts = {"S": 10, "M": 10, "L": 10}
        # Headroom = 42 (380/422): L (100) and M (60) would exceed 422 -> ONLY S allowed
        assert planner.choose_next_size(counts, current_sta=380, max_sta=422) == "S"
        assert (
            AgedMeatPlanner.compute_safe_quantity("S", current_sta=380, max_sta=422, needed_sta=40)
            == 2
        )
        assert AgedMeatPlanner.compute_safe_quantity("M", current_sta=380, max_sta=422) == 0

        # Headroom = 12 (410/422): even S (20) would exceed 422 -> must return None (no extra)
        assert planner.choose_next_size(counts, current_sta=410, max_sta=422) is None
        assert AgedMeatPlanner.compute_safe_quantity("S", current_sta=410, max_sta=422) == 0

    def test_real_3screen_flow_switches_from_l_to_s_and_clamps_quantity_under_max_sta(
        self, shared_vision: Vision, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        fake_adb = FakeADBClient()
        vision = shared_vision
        task = BaseTask(adb=fake_adb, vision=vision, config={}, use_meat=True)
        task.last_sta_required = 54  # e.g. Boosted Area 39-3

        # Simulate Screen 1 (choice) -> Screen 2 (5x L = 523/422!) -> Change -> Screen 3 (S=225, M=143, L=68) -> Screen 2 (5x S = 123/422) -> 3x minus -> Screen 2 (2x S = 63/422) -> OK -> Screen 4 (confirm_use 63/422) -> OK -> Screen 5 (restored) -> OK
        seq = iter(
            [
                RestoreStaInspection(
                    modal_kind="choice",
                    generic_meat_button=(847, 1381),
                    cancel_button=(538, 1770),
                    current_sta=23,
                    max_sta=422,
                ),
                RestoreStaInspection(
                    modal_kind="confirm_item",
                    selected_size="L",
                    qty_to_use=5,
                    current_sta=23,
                    max_sta=422,
                    after_sta=523,
                    change_button=(845, 1026),
                    minus_button=(329, 1275),
                    plus_button=(751, 1274),
                    ok_button=(778, 1582),
                    cancel_button=(303, 1575),
                ),
                RestoreStaInspection(
                    modal_kind="select_item",
                    items={
                        "S": MeatItemDetection(size="S", tap_coords=(215, 1055), owned_count=225),
                        "M": MeatItemDetection(size="M", tap_coords=(430, 1055), owned_count=143),
                        "L": MeatItemDetection(size="L", tap_coords=(634, 1056), owned_count=68),
                    },
                    back_button=(153, 1692),
                ),
                RestoreStaInspection(
                    modal_kind="confirm_item",
                    selected_size="S",
                    qty_to_use=5,
                    current_sta=23,
                    max_sta=422,
                    after_sta=123,
                    change_button=(845, 1026),
                    minus_button=(329, 1275),
                    plus_button=(751, 1274),
                    ok_button=(778, 1582),
                    cancel_button=(303, 1575),
                ),
                RestoreStaInspection(
                    modal_kind="confirm_item",
                    selected_size="S",
                    qty_to_use=2,
                    current_sta=23,
                    max_sta=422,
                    after_sta=63,
                    change_button=(845, 1026),
                    minus_button=(329, 1275),
                    plus_button=(751, 1274),
                    ok_button=(778, 1582),
                    cancel_button=(303, 1575),
                ),
                RestoreStaInspection(
                    modal_kind="confirm_use",
                    after_sta=63,
                    max_sta=422,
                    ok_button=(776, 1457),
                    cancel_button=(302, 1450),
                ),
                RestoreStaInspection(
                    modal_kind="restored",
                    ok_button=(542, 1335),
                ),
            ]
        )

        select_item_frame = np.zeros((2400, 1080, 3), dtype=np.uint8)
        paste_template_on_canvas(
            select_item_frame, "header_select_sta_item", 550, 765, vision=vision
        )
        blank_frame = np.zeros((2400, 1080, 3), dtype=np.uint8)
        fake_adb.set_current_frame(blank_frame)
        fake_adb.add_transition(845, 1026, radius=40, next_frame=select_item_frame)
        fake_adb.add_transition(153, 1692, radius=40, next_frame=blank_frame)

        def _next_inspection(*_args: Any, **_kwargs: Any) -> RestoreStaInspection:
            return next(seq)

        monkeypatch.setattr(
            "dokkan_scouter.automation.tasks.base_task.inspect_restore_sta_screen",
            _next_inspection,
        )

        with VirtualClock():
            ok = task.handle_stamina_refill(1080, 2400, {"cancel_button": (538, 1770)})

        assert ok is True
        taps = [(t["x"], t["y"]) for t in fake_adb.tap_history]
        # Screen 1 Select Item -> Change -> S icon -> modal '<<<' confirm -> 3x minus -> Item OK -> Confirm Use OK -> Restored OK
        assert taps == [
            (847, 1381),
            (845, 1026),
            (215, 1055),
            (153, 1692),
            (329, 1275),
            (329, 1275),
            (329, 1275),
            (778, 1582),
            (776, 1457),
            (542, 1335),
        ]
        assert task.meat_planner.session_used == {"S": 2, "M": 0, "L": 0}

    def test_crop_ocr_reads_missing_qty_and_distinguishes_confirm_use_and_restored(
        self, shared_vision: Vision
    ) -> None:
        from dokkan_scouter.automation.stamina_meat import inspect_restore_sta_screen

        vision = shared_vision
        # Simulate non-zero Confirm Item frame where full-screen OCR skips middle digit '7',
        # so the zoomed box crop OCR recovers '7' cleanly.
        screen = np.full((2400, 1080, 3), 25, dtype=np.uint8)

        def fake_ocr(img: np.ndarray) -> tuple[list[Any], None]:
            # Crop region has height < 150px
            if img.shape[0] < 150:
                return ([([[10, 10], [40, 10], [40, 40], [10, 40]], "7", 0.99)], None)
            return (
                [
                    ([[450, 750], [650, 750], [650, 790], [450, 790]], "Restore STA", 0.99),
                    ([[350, 890], [520, 890], [520, 920], [350, 920]], "Aged Meat (M)", 0.99),
                    ([[400, 1010], [470, 1010], [470, 1040], [400, 1040]], "Owned", 0.99),
                    ([[590, 1010], [650, 1010], [650, 1040], [590, 1040]], "143", 0.99),
                    ([[800, 1010], [890, 1010], [890, 1040], [800, 1040]], "Change", 0.99),
                    ([[460, 1180], [620, 1180], [620, 1205], [460, 1205]], "Item(s) to Use", 0.99),
                    ([[810, 1405], [900, 1405], [900, 1435], [810, 1435]], "442/422", 0.99),
                ],
                None,
            )

        insp_confirm = inspect_restore_sta_screen(screen, vision, ocr=fake_ocr)
        assert insp_confirm.modal_kind == "confirm_item"
        assert insp_confirm.selected_size == "M"
        assert insp_confirm.qty_to_use == 7
        assert insp_confirm.after_sta == 442
        assert insp_confirm.max_sta == 422

        def fake_ocr_confirm_use(_img: np.ndarray) -> tuple[list[Any], None]:
            return (
                [
                    ([[450, 890], [650, 890], [650, 920], [450, 920]], "Restore STA", 0.99),
                    (
                        [[360, 1005], [720, 1005], [720, 1030], [360, 1030]],
                        "Use item(s) to restore STA?",
                        0.99,
                    ),
                    ([[840, 1210], [910, 1210], [910, 1240], [840, 1240]], "63/422", 0.99),
                ],
                None,
            )

        insp_use = inspect_restore_sta_screen(screen, vision, ocr=fake_ocr_confirm_use)
        assert insp_use.modal_kind == "confirm_use"
        assert insp_use.after_sta == 63
        assert insp_use.max_sta == 422
        assert insp_use.change_button is None

        def fake_ocr_restored(_img: np.ndarray) -> tuple[list[Any], None]:
            return (
                [
                    ([[450, 1030], [650, 1030], [650, 1060], [450, 1060]], "Restore STA", 0.99),
                    (
                        [[410, 1165], [670, 1165], [670, 1190], [410, 1190]],
                        "STA has been restored.",
                        0.99,
                    ),
                ],
                None,
            )

        insp_done = inspect_restore_sta_screen(screen, vision, ocr=fake_ocr_restored)
        assert insp_done.modal_kind == "restored"
        assert insp_done.ok_button == (540, int(2400 * 0.556))

    def test_record_stage_sta_avoids_double_boost_and_refreshes_please_confirm(
        self, shared_vision: Vision, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        fake_adb = FakeADBClient()
        vision = shared_vision
        task = BaseTask(adb=fake_adb, vision=vision, config={}, use_meat=True)
        task.use_boost = True
        screen = np.full((2400, 1080, 3), 25, dtype=np.uint8)

        def _ocr_54(_s: Any) -> tuple[list[Any], None]:
            return ([(None, "STA 54", 0.99)], None)

        def _ocr_27(_s: Any) -> tuple[list[Any], None]:
            return ([(None, "STA 27", 0.99)], None)

        # Case 1: Boost already ON (no button_boost_off on screen), banner already shows 54 -> must NOT double to 108
        monkeypatch.setitem(SHARED_OCR_CACHE, "instance", _ocr_54)
        task.record_stage_sta_from_row(screen, 800, 1080, 2400)
        assert task.last_sta_required == 54

        # Case 2: Boost OFF on screen (button_boost_off visible), banner shows 27 -> doubles to 54
        screen_boost_off = np.full((2400, 1080, 3), 25, dtype=np.uint8)
        paste_template_on_canvas(screen_boost_off, "button_boost_off", 700, 1850, vision=vision)
        monkeypatch.setitem(SHARED_OCR_CACHE, "instance", _ocr_27)
        task.record_stage_sta_from_row(screen_boost_off, 800, 1080, 2400)
        assert task.last_sta_required == 54

        # Case 3: Attempt Again modal dismiss refreshes screencap after toggling Boost ON before parsing STA Required
        before_screen = np.zeros((2400, 1080, 3), dtype=np.uint8)
        after_screen = np.full((2400, 1080, 3), 25, dtype=np.uint8)
        fake_adb.set_current_frame(before_screen)
        fake_adb.add_transition(685, 1310, radius=40, next_frame=after_screen)
        seen_pixels: list[int] = []

        def fake_confirm_ocr(sc: np.ndarray) -> tuple[list[Any], None]:
            seen_pixels.append(int(sc[0, 0, 0]))
            return (
                [
                    ([[100, 900], [400, 900], [400, 940], [100, 940]], "STA Required 54", 0.99),
                    ([[100, 1000], [300, 1000], [300, 1040], [100, 1040]], "22/422", 0.99),
                ],
                None,
            )

        monkeypatch.setitem(SHARED_OCR_CACHE, "instance", fake_confirm_ocr)
        task.dismiss_results_and_popups(
            1080,
            2400,
            {"ok_button": (776, 1671), "cancel_button": (304, 1672), "boost_off": (685, 1310)},
            screen=before_screen,
        )

        assert seen_pixels == [25]
        assert task.last_sta_required == 54
        assert task.last_sta_current == 22
        assert task.last_sta_max == 422

    def test_battle_and_map_do_not_tap_when_auto_controls_active(self) -> None:
        fake_adb = FakeADBClient()
        vision = FakeVision()
        task = BaseTask(adb=fake_adb, vision=vision, config={})
        screen = np.zeros((2400, 1080, 3), dtype=np.uint8).view(FastSyntheticFrame)
        screen.meta_lookup = {
            "btn_auto_battle_on": (675, 2108, 0.99),
            "btn_auto_map_on": (110, 230, 0.99),
        }

        task.handle_battle(1080, 2400, {}, screen=screen)
        task.handle_map(1080, 2400, {}, screen=screen)

        assert fake_adb.tap_history == []

    def test_state_detector_expected_states_fast_path(self) -> None:
        calls: list[str] = []

        class _TrackingVision(Vision):
            def find_template(
                self,
                screen: np.ndarray,
                template_name: str,
                threshold: float | None = None,
                scales: list[float] | None = None,
            ) -> tuple[int, int, float] | None:
                calls.append(template_name)
                return super().find_template(
                    screen, template_name, threshold=threshold, scales=scales
                )

        vision = _TrackingVision()
        detector = StateDetector(vision)
        canvas = np.zeros((2400, 1080, 3), dtype=np.uint8)
        tmpl_map = np.full((60, 60, 3), 180, dtype=np.uint8)
        tmpl_map[10:50, 10:50] = 230
        vision.register_template("btn_auto_map_off", tmpl_map)
        canvas[200:260, 80:140] = tmpl_map

        state, meta = detector.detect(
            canvas, expected_states=(GameState.MAP_SCREEN,), prev_state=GameState.BATTLE_SCREEN
        )

        assert state == GameState.MAP_SCREEN
        assert "auto_map_button" in meta
        # Critical popups + MAP_SCREEN only; skips STAGE_SELECT / TEAM_CONFIRM / etc.
        assert "button_start" not in calls
        assert "diff_super" not in calls

    def test_shared_ocr_single_instance_and_dokkandb_cache_fallback(
        self,
        monkeypatch: pytest.MonkeyPatch,
        tmp_path: Path,
        mock_dokkandb_requests: None,
    ) -> None:
        _ = mock_dokkandb_requests
        import requests

        from dokkan_scouter.automation.tasks import box_scanner
        from dokkan_scouter.integrations.dokkandb.client import DokkanDBClient

        assert box_scanner.get_shared_ocr is vision_mod.get_shared_ocr
        assert box_scanner.SHARED_OCR_CACHE is vision_mod.SHARED_OCR_CACHE
        monkeypatch.setitem(SHARED_OCR_CACHE, "instance", "sentinel_ocr")
        assert stamina_meat.get_ocr_engine() == "sentinel_ocr"

        client = DokkanDBClient(cache_dir=str(tmp_path))
        events = client.get_link_level_events(region="glb")
        assert len(events) >= 2
        assert any("chamber of spirit and time" in (ev.get("name") or "").lower() for ev in events)
        assert any("turtle school" in (ev.get("name") or "").lower() for ev in events)

        from unittest.mock import patch

        with patch("requests.get", side_effect=requests.RequestException("simulated offline")):
            assert client.get_events(region="glb")
            assert client.get_events(region="glb", force_refresh=True)
