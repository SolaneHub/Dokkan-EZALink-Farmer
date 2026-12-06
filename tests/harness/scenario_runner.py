"""Custom Test Harness for simulating and executing end-to-end farming flows.

Runs EZAFarmTask and LinkLevelFarmTask deterministically in-memory using
FakeADBClient, VirtualClock, and synthetic frame sequences without emulators or ADB.
"""

from __future__ import annotations

import contextlib
from typing import TYPE_CHECKING, Any, cast

import numpy as np
from tests.harness.fake_adb import FakeADBClient
from tests.harness.fake_clock import VirtualClock

from dokkan_eza_link_farmer.automation.game_state import GameState
from dokkan_eza_link_farmer.automation.vision import Vision, VisionProtocol

if TYPE_CHECKING:
    from collections.abc import Sequence

    from dokkan_eza_link_farmer.automation.tasks.base_task import BaseTask


class FastSyntheticFrame(np.ndarray):
    """Synthetic in-memory frame holding structured element metadata for zero-latency StateDetector matching."""

    state: GameState | str
    meta_lookup: dict[str, Any]

    def __array_finalize__(self, obj: Any) -> None:
        if obj is None:
            return
        self.state = getattr(obj, "state", GameState.UNKNOWN)
        self.meta_lookup = dict(getattr(obj, "meta_lookup", {}))


class FakeVision:
    """In-memory VisionProtocol implementation resolving FastSyntheticFrame metadata with zero OpenCV overhead."""

    def __init__(self, fallback: Vision | None = None) -> None:
        self._fallback_instance = fallback

    @property
    def _fallback(self) -> Vision:
        if self._fallback_instance is None:
            self._fallback_instance = Vision()
        return self._fallback_instance

    def frame_context(self, screen: np.ndarray) -> Any:
        if getattr(screen, "meta_lookup", None) is not None:
            return contextlib.nullcontext(None)
        return self._fallback.frame_context(screen)

    def find_template(
        self,
        screen: np.ndarray,
        template_name: str,
        threshold: float | None = None,
        scales: list[float] | None = None,
    ) -> tuple[int, int, float] | None:
        meta = getattr(screen, "meta_lookup", None)
        if meta is not None:
            return meta.get(template_name)
        return self._fallback.find_template(screen, template_name, threshold, scales)

    def find_ok_button(
        self, screen: np.ndarray, threshold: float = 0.80
    ) -> tuple[int, int, float] | None:
        meta = getattr(screen, "meta_lookup", None)
        if meta is not None:
            return meta.get("button_ok")
        return self._fallback.find_ok_button(screen, threshold)

    def find_attempt_again_button(self, screen: np.ndarray) -> tuple[int, int] | None:
        meta = getattr(screen, "meta_lookup", None)
        if meta is not None:
            return cast("tuple[int, int] | None", meta.get("button_attempt_again"))
        return self._fallback.find_attempt_again_button(screen)

    def find_any_template(
        self,
        screen: np.ndarray,
        template_names: list[str],
        threshold: float | None = None,
    ) -> tuple[str, int, int, float] | None:
        meta = getattr(screen, "meta_lookup", None)
        if meta is not None:
            for name in template_names:
                match = meta.get(name)
                if match is not None:
                    return (name, int(match[0]), int(match[1]), float(match[2]))
            return None
        return self._fallback.find_any_template(screen, template_names, threshold)

    def has_auto_controls(self, screen: np.ndarray) -> bool:
        _ = screen
        return True

    def find_auto_map_off(self, screen: np.ndarray) -> tuple[int, int] | None:
        _ = screen
        return None

    def find_auto_battle_off(self, screen: np.ndarray) -> tuple[int, int] | None:
        _ = screen
        return None

    def _find_xy(self, screen: np.ndarray, template_name: str) -> tuple[int, int] | None:
        match = self.find_template(screen, template_name)
        return (match[0], match[1]) if match is not None else None

    def find_quest_button(self, screen: np.ndarray) -> tuple[int, int] | None:
        return self._find_xy(screen, "button_quest")

    def find_badge_area_39(self, screen: np.ndarray) -> tuple[int, int] | None:
        return self._find_xy(screen, "badge_area_39")

    def find_badge_area_35(self, screen: np.ndarray) -> tuple[int, int] | None:
        return self._find_xy(screen, "badge_area_35")

    def find_stage_area39_3(self, screen: np.ndarray) -> tuple[int, int] | None:
        return self._find_xy(screen, "stage_area39_3")

    def find_stage_area35_1(self, screen: np.ndarray) -> tuple[int, int] | None:
        return self._find_xy(screen, "stage_area35_1")

    def find_chapter_6(self, screen: np.ndarray) -> tuple[int, int] | None:
        return self._find_xy(screen, "chapter_6")

    def is_boost_off(self, screen: np.ndarray) -> tuple[int, int] | None:
        return self._find_xy(screen, "button_boost_off")

    def find_stage_saiyan_training(self, screen: np.ndarray) -> tuple[int, int] | None:
        return self._find_xy(screen, "stage_saiyan_training")

    def find_deck_remove_all(self, screen: np.ndarray) -> tuple[int, int] | None:
        return self._find_xy(screen, "button_deck_remove_all")

    def find_yellow_sort_button(self, screen: np.ndarray) -> tuple[int, int] | None:
        return self._find_xy(screen, "button_sort_yellow")

    def find_auto_map_on(self, screen: np.ndarray) -> tuple[int, int] | None:
        return self._find_xy(screen, "map_auto_on")

    def find_auto_battle_on(self, screen: np.ndarray) -> tuple[int, int] | None:
        return self._find_xy(screen, "button_auto_battle")

    def load_template(self, template_name: str) -> np.ndarray | None:
        return self._fallback.load_template(template_name)

    def load_image(self, path: str) -> np.ndarray | None:
        _ = path
        return None

    def find_all_templates(
        self,
        screen: np.ndarray,
        template_name: str,
        threshold: float = 0.78,
        min_distance: int = 80,
    ) -> list[tuple[int, int, float]]:
        return self._fallback.find_all_templates(screen, template_name, threshold, min_distance)

    def find_banner_on_screen(
        self,
        screen: np.ndarray | None,
        banner_img: np.ndarray | None,
        threshold: float = 0.72,
        scales: list[float] | None = None,
    ) -> tuple[int, int, float] | None:
        return self._fallback.find_banner_on_screen(screen, banner_img, threshold, scales)

    def is_filter_dialog_open(self, screen: np.ndarray) -> bool:
        return self._fallback.is_filter_dialog_open(screen)

    def get_link_level_filter_status(self, screen: np.ndarray) -> dict[str, Any]:
        return self._fallback.get_link_level_filter_status(screen)

    def get_team_slots_in_box(self, screen: np.ndarray) -> list[int]:
        return self._fallback.get_team_slots_in_box(screen)

    def is_filter_released_selected(self, screen: np.ndarray) -> bool:
        return self._fallback.is_filter_released_selected(screen)

    def is_filter_ur_selected(self, screen: np.ndarray) -> bool:
        return self._fallback.is_filter_ur_selected(screen)

    def is_filter_lr_selected(self, screen: np.ndarray) -> bool:
        return self._fallback.is_filter_lr_selected(screen)

    def get_filter_ur_coords(self, screen: np.ndarray) -> tuple[int, int]:
        return self._fallback.get_filter_ur_coords(screen)

    def get_filter_lr_coords(self, screen: np.ndarray) -> tuple[int, int]:
        return self._fallback.get_filter_lr_coords(screen)

    def get_top_box_card_coords(self, screen: np.ndarray, count: int = 6) -> list[tuple[int, int]]:
        return self._fallback.get_top_box_card_coords(screen, count)

    def find_first_unselected_card(self, screen: np.ndarray) -> tuple[int, int]:
        return self._fallback.find_first_unselected_card(screen)

    def __getattr__(self, name: str) -> Any:
        return getattr(self._fallback, name)


assert isinstance(FakeVision(), VisionProtocol)


class AutomatedScenarioRunner:
    """Configures and runs deterministic in-memory automation flows.

    Uses FakeADBClient and VirtualClock to advance game states based on registered
    scenarios or screen state sequences, testing tasks like EZAFarmTask and LinkLevelFarmTask
    in fractions of a second with zero physical dependencies.
    """

    def __init__(
        self,
        screen_size: tuple[int, int] = (1080, 2400),
        serial: str = "fake_emulator_scenario",
        max_taps: int = 500,
    ) -> None:
        self.screen_size = screen_size
        self.adb = FakeADBClient(screen_size=screen_size, serial=serial, max_taps=max_taps)
        self.clock = VirtualClock()
        self.vision: Any = FakeVision()
        self._state_frames: dict[GameState | str, np.ndarray] = {}
        self._prepare_synthetic_state_frames()
        self._current_task: BaseTask | None = None
        self.status_logs: list[str] = []

    def _create_fast_frame(
        self, state: GameState | str, meta: dict[str, Any]
    ) -> FastSyntheticFrame:
        """Creates a FastSyntheticFrame tagged with state metadata."""
        w, h = self.screen_size
        f = np.zeros((h, w, 3), dtype=np.uint8).view(FastSyntheticFrame)
        f.state = state
        f.meta_lookup = meta
        return f

    def _prepare_synthetic_state_frames(self) -> None:
        """Registers synthetic frames stamped with element metadata for all game states."""
        w, h = self.screen_size

        # HOME_SCREEN
        self._state_frames[GameState.HOME_SCREEN] = self._create_fast_frame(
            GameState.HOME_SCREEN,
            {"nav_start": (int(w * 0.50), int(h * 0.64), 1.0)},
        )

        # MODE_SELECT
        self._state_frames[GameState.MODE_SELECT] = self._create_fast_frame(
            GameState.MODE_SELECT,
            {"button_event": (int(w * 0.50), int(h * 0.32), 1.0)},
        )

        # EVENT_SELECT
        self._state_frames[GameState.EVENT_SELECT] = self._create_fast_frame(
            GameState.EVENT_SELECT,
            {"tab_zbattle_inactive": (int(w * 0.83), int(h * 0.21), 1.0)},
        )

        # Z_BATTLE_LIST
        self._state_frames[GameState.Z_BATTLE_LIST] = self._create_fast_frame(
            GameState.Z_BATTLE_LIST,
            {"tab_zbattle_active": (int(w * 0.83), int(h * 0.21), 1.0)},
        )

        # EZA_SELECT
        self._state_frames[GameState.EZA_SELECT] = self._create_fast_frame(
            GameState.EZA_SELECT,
            {"button_eza_fight": (int(w * 0.50), int(h * 0.75), 1.0)},
        )

        # FRIEND_SELECT
        self._state_frames[GameState.FRIEND_SELECT] = self._create_fast_frame(
            GameState.FRIEND_SELECT,
            {
                "header_select_friend": (int(w * 0.50), int(h * 0.15), 1.0),
                "button_friend_refresh": (int(w * 0.82), int(h * 0.18), 1.0),
            },
        )

        # TEAM_CONFIRM
        self._state_frames[GameState.TEAM_CONFIRM] = self._create_fast_frame(
            GameState.TEAM_CONFIRM,
            {"button_start": (int(w * 0.75), int(h * 0.88), 1.0)},
        )

        # BATTLE_SCREEN
        self._state_frames[GameState.BATTLE_SCREEN] = self._create_fast_frame(
            GameState.BATTLE_SCREEN,
            {"button_auto_battle": (int(w * 0.85), int(h * 0.05), 1.0)},
        )

        # KO_SCREEN
        self._state_frames[GameState.KO_SCREEN] = self._create_fast_frame(
            GameState.KO_SCREEN,
            {"banner_ko": (int(w * 0.50), int(h * 0.50), 1.0)},
        )

        # MAP_SCREEN
        self._state_frames[GameState.MAP_SCREEN] = self._create_fast_frame(
            GameState.MAP_SCREEN,
            {"map_auto_on": (int(w * 0.15), int(h * 0.10), 1.0)},
        )

        # STAMINA_EMPTY
        self._state_frames[GameState.STAMINA_EMPTY] = self._create_fast_frame(
            GameState.STAMINA_EMPTY,
            {
                "popup_stamina_empty": (int(w * 0.50), int(h * 0.40), 1.0),
                "cancel_button": (int(w * 0.50), int(h * 0.785), 1.0),
            },
        )

        # STAGE_SELECT
        self._state_frames[GameState.STAGE_SELECT] = self._create_fast_frame(
            GameState.STAGE_SELECT,
            {"diff_super": (int(w * 0.50), int(h * 0.55), 1.0)},
        )

        # RESULTS_SCREEN
        self._state_frames[GameState.RESULTS_SCREEN] = self._create_fast_frame(
            GameState.RESULTS_SCREEN,
            {"header_clear": (int(w * 0.50), int(h * 0.15), 1.0)},
        )

        # QUEST_SELECT
        self._state_frames[GameState.QUEST_SELECT] = self._create_fast_frame(
            GameState.QUEST_SELECT,
            {"badge_area_39": (int(w * 0.50), int(h * 0.40), 1.0)},
        )

        # RESULTS_ATTEMPT_AGAIN
        self._state_frames["RESULTS_ATTEMPT_AGAIN"] = self._create_fast_frame(
            "RESULTS_ATTEMPT_AGAIN",
            {
                "header_clear": (int(w * 0.50), int(h * 0.15), 1.0),
                "button_attempt_again": (int(w * 0.65), int(h * 0.85)),
            },
        )

        # DIALOG_LIMIT_OK
        self._state_frames["DIALOG_LIMIT_OK"] = self._create_fast_frame(
            "DIALOG_LIMIT_OK",
            {"button_ok": (int(w * 0.50), int(h * 0.55), 1.0)},
        )

    def get_frame_for_state(self, state: GameState | str) -> np.ndarray:
        """Returns a synthetic frame matching the requested GameState or scenario label."""
        if state in self._state_frames:
            return self._state_frames[state].copy()
        w, h = self.screen_size
        return np.zeros((h, w, 3), dtype=np.uint8)

    def set_custom_frame(self, state: GameState | str, frame: np.ndarray) -> None:
        """Allows overriding or registering custom synthetic frames."""
        self._state_frames[state] = frame

    def register_state_sequence(self, sequence: Sequence[GameState | str]) -> None:
        """Registers an ordered sequence of screen states for the task to consume."""
        frames = [self.get_frame_for_state(st) for st in sequence]
        self.adb.queue_frames(frames)

    def set_initial_state(self, state: GameState | str) -> None:
        """Sets the active screen frame immediately."""
        self.adb.set_current_frame(self.get_frame_for_state(state))

    def on_status_handler(self, message: str) -> None:
        """Captures task status log messages."""
        self.status_logs.append(message)

    def create_default_config(self) -> dict[str, Any]:
        """Returns standard bot config for fast in-memory execution."""
        return {
            "bot": {
                "loop_delay": 0.0,
            },
            "farming": {
                "stamina_refill_mode": "none",
                "friend_refresh_coords": [0.82, 0.18],
            },
            "link_leveling": {
                "auto_swap_maxed_units": False,
                "rebuild_team_every_run": False,
                "use_attempt_again": True,
                "preferred_difficulty": "super",
                "target_stage": "event",
            },
        }

    def run_task_until_complete(
        self,
        task: BaseTask,
    ) -> None:
        """Executes the task loop under the VirtualClock harness until stopped or target reached."""
        self._current_task = task
        orig_wait = task.wait_check

        def auto_advance_wait(seconds: float) -> None:
            orig_wait(seconds)
            cur = self.adb.current_frame
            cur_state = getattr(cur, "state", None)
            if cur_state in (GameState.BATTLE_SCREEN, GameState.MAP_SCREEN):
                self.adb.advance_queued_frame()

        task.wait_check = auto_advance_wait
        try:
            with self.clock:
                task.run()
        finally:
            task.wait_check = orig_wait

    def stop_current_task(self) -> None:
        """Signals stop event to the active task."""
        if self._current_task:
            self._current_task.stop()
