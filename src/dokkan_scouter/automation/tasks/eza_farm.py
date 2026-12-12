from __future__ import annotations

from typing import TYPE_CHECKING, Any

import numpy as np

from dokkan_scouter.automation.tasks.base_task import BaseTask
from dokkan_scouter.automation.vision.game_state import GameState

if TYPE_CHECKING:
    from collections.abc import Callable

    from dokkan_scouter.automation.vision import VisionProtocol
    from dokkan_scouter.integrations.adb_client import ADBProtocol


class EZAFarmTask(BaseTask):
    """
    Automates Extreme Z-Battle (EZA) progression up to Level 999:
    - Automatically navigates to Z-Battle event list from Home/Events
    - Scrolls to the bottom and targets the first EZA below Level 999
    - Automatically challenges consecutive levels (Lv. 1 -> Lv. 999)
    - Auto selects friend leader via refresh button
    - Auto battles boss with 2x speed
    - Smoothly advances through results: taps to skip animations and presses OK
    - Detects level completions and tracks Platinum Hercule Statues (1.5M Zeni each)
    - Stops safely if defeated (Game Over) or if character box is full
    """

    def __init__(
        self,
        adb: ADBProtocol,
        vision: VisionProtocol,
        config: dict[str, Any],
        target_level: int = 999,
        target_eza: dict[str, Any] | None = None,
        on_status: Callable[[str], None] | None = None,
        on_run_complete: Callable[[int, int], None] | None = None,
    ) -> None:
        super().__init__(adb, vision, config, on_status, on_run_complete)
        self.target_level = target_level
        self.target_eza = target_eza
        self.target_eza_selected = False
        self.platinum_statues_earned = 0
        self._target_banner_img: np.ndarray | None = None
        if self.target_eza and self.target_eza.get("banner_local_path"):
            self._target_banner_img = self.vision.load_image(self.target_eza["banner_local_path"])

    def _record_victory(self) -> None:
        """Records cleared stage and calculates estimated Zeni earnings."""
        self.runs_completed += 1
        self.platinum_statues_earned += 1
        est_zeni = self.platinum_statues_earned * 1.5
        self.log(
            f"🏆 EZA stage cleared! [Total: {self.runs_completed} | Platinum Statues: +{self.platinum_statues_earned} (~{f'{est_zeni:.1f}'}M Zeni)]"
        )
        self.on_run_complete(self.runs_completed, self.target_level)

    def scroll_to_bottom(self, max_flings: int = 15) -> None:
        """Fling-scrolls rapidly until reaching the very bottom of the Z-Battle list."""
        self.log("Scrolling to bottom of EZA list...")
        prev_screen = None
        for _ in range(max_flings):
            if self._stop_event.is_set():
                break

            screen = self.adb.screencap()
            h, w = screen.shape[:2]

            # Fast check: if tag_lv_999 is already visible in lower screen, we are at the bottom
            tag_bottom = self.vision.find_template(screen, "tag_lv_999")
            if tag_bottom and tag_bottom[1] > int(h * 0.70):
                self.log("Reached bottom of EZA list.")
                break

            # Fast fling swipe upwards
            self.adb.swipe(
                int(w * 0.50), int(h * 0.73), int(w * 0.50), int(h * 0.27), duration_ms=150
            )
            self.wait_check(0.45)

            curr_screen = self.adb.screencap()
            if prev_screen is not None:
                r_y1, r_y2 = int(h * 0.25), int(h * 0.75)
                r_x1, r_x2 = int(w * 0.05), int(w * 0.95)
                diff = float(
                    np.mean(
                        np.abs(
                            prev_screen[r_y1:r_y2, r_x1:r_x2].astype(float)
                            - curr_screen[r_y1:r_y2, r_x1:r_x2].astype(float)
                        )
                    )
                )
                if diff < 8.0:
                    self.log("Reached bottom of EZA list.")
                    break
            prev_screen = curr_screen

    def find_and_select_target_eza(self) -> bool:
        """
        Starting from the bottom of the list, scans banners upwards.
        Finds the first EZA banner that is not Lv 999, and taps it.
        If all visible banners are 999, scrolls up slightly and re-scans.
        Returns True if a target was tapped, False otherwise.
        """
        template_999 = self.vision.load_template("num_999")
        if template_999 is None:
            self.log("⚠️ Template num_999 not found! Unable to verify level 999.")
            return False

        max_scroll_ups = 10
        for _attempt in range(max_scroll_ups):
            if self._stop_event.is_set():
                return False

            screen = self.adb.screencap()
            h, w = screen.shape[:2]

            # Find all banner badge centers on current screen
            badges = self.vision.find_all_templates(
                screen, "tag_next_lv", threshold=0.78, min_distance=80
            )
            if not badges:
                self.log("No EZA banner found with tag_next_lv, retrying...")
                self.wait_check(1.0)
                continue

            # Sort badges from bottom to top (descending Y)
            badges.sort(key=lambda b: b[1], reverse=True)
            self.log(f"🔍 Found {len(badges)} EZA banners on screen (scanning bottom to top)...")

            for idx, (cx, cy, _conf) in enumerate(badges):
                # Crop number area to the right of 'NEXT >> Lv.'
                num_crop = screen[
                    max(0, cy - 50) : min(h, cy + 50), max(0, cx + 20) : min(w, cx + 240)
                ]
                match_score = getattr(self.vision, "match_template_score", None)
                score = match_score(num_crop, template_999) if callable(match_score) else 0.0
                is_999 = isinstance(score, int | float) and score >= 0.85

                if is_999:
                    self.log(f"  ⏭️ Banner {idx + 1} (Y={cy}): Already at Lv. 999. Skipping.")
                else:
                    self.log(f"🎯 FOUND FIRST INCOMPLETE EZA (< 999)! (Y={cy})")
                    tap_x = int(w * 0.50)
                    tap_y = max(int(h * 0.25), cy - 80)
                    self.log(f"👆 Selecting EZA (tap at {tap_x}, {tap_y})...")
                    self.adb.tap(tap_x, tap_y, delay_after=2.5)
                    return True

            # If all banners on screen are 999, scroll up to reveal preceding ones
            self.log("All visible EZA banners are 999. Scrolling upwards...")
            self.adb.swipe(
                int(w * 0.50), int(h * 0.35), int(w * 0.50), int(h * 0.70), duration_ms=300
            )
            self.wait_check(1.0)

        self.log("⚠️ No incomplete EZA (< 999) found in list.")
        return False

    def find_and_select_specific_eza(self, max_scrolls: int = 20) -> bool:
        """
        Scans the Z-Battle list for the specific banner matching self.target_eza.
        Scrolls down through the list if not initially found.
        Taps the banner when located.
        """
        if self._target_banner_img is None:
            return False

        target_name = (self.target_eza.get("name") if self.target_eza else None) or "Target EZA"
        self.log(f"🔍 Searching for banner '{target_name}' in Z-Battle list...")

        prev_screen = None
        for _attempt in range(max_scrolls):
            if self._stop_event.is_set():
                return False

            screen = self.adb.screencap()
            h, w = screen.shape[:2]

            # Check if target banner is visible on screen
            match = self.vision.find_banner_on_screen(
                screen, self._target_banner_img, threshold=0.72
            )
            if match:
                _cx, cy, conf = match
                self.log(f"🎯 Found banner for '{target_name}' (conf: {f'{conf:.2f}'})! Opening...")
                # Tap safely within the banner vertical bounds
                tap_x = int(w * 0.50)
                tap_y = max(int(h * 0.20), min(int(h * 0.80), cy))
                self.adb.tap(tap_x, tap_y, delay_after=2.5)
                return True

            # Check if bottom or end of list is reached (screen stopped changing)
            if prev_screen is not None:
                r_y1, r_y2 = int(h * 0.25), int(h * 0.75)
                r_x1, r_x2 = int(w * 0.05), int(w * 0.95)
                diff = float(
                    np.mean(
                        np.abs(
                            prev_screen[r_y1:r_y2, r_x1:r_x2].astype(float)
                            - screen[r_y1:r_y2, r_x1:r_x2].astype(float)
                        )
                    )
                )
                if diff < 6.0:
                    self.log(f"⚠️ Banner for '{target_name}' not found in Z-Battle list.")
                    return False

            prev_screen = screen
            # Smooth drag-scroll downwards (swipe up) to show next banners
            self.adb.swipe(
                int(w * 0.50), int(h * 0.70), int(w * 0.50), int(h * 0.38), duration_ms=400
            )
            self.wait_check(1.0)

        self.log(f"⚠️ Banner for '{target_name}' not found in Z-Battle list.")
        return False

    def run(self) -> None:
        """Main EZA loop."""
        self.is_running = True
        self.runs_completed = 0
        self.platinum_statues_earned = 0
        self.log(f"🔥 Extreme Z-Battle (EZA) farm started up to level {self.target_level}!")

        unknown_counter = 0
        in_battle = False
        loop_delay = self.config.get("bot", {}).get("loop_delay", 1.2)

        # Universal entry navigation: ensure we reach Z_BATTLE_LIST if target_eza is specified
        if self.target_eza and not self.target_eza_selected:
            try:
                initial_screen = self.adb.screencap()
                initial_state, _ = self.detector.detect(initial_screen)
                if initial_state != GameState.Z_BATTLE_LIST:
                    self.log("🌐 Navigating to Z-Battle event list...")
                    if not self.navigate_to_zbattle_list():
                        self.log("⚠️ Could not reach Z-Battle list. Retrying in loop...")
            except Exception as e:
                self.log(f"Navigation check error: {e}")

        while not self._stop_event.is_set():
            self._pause_event.wait()

            try:
                screen = self.adb.screencap()
            except Exception as e:
                self.log(f"⚠️ Screencap error: {e!s}")
                self.wait_check(2.0)
                continue

            h, w = screen.shape[:2]
            state, meta = self.detector.detect(
                screen,
                expected_states=(
                    GameState.BATTLE_SCREEN,
                    GameState.RESULTS_SCREEN,
                    GameState.EZA_SELECT,
                    GameState.TEAM_CONFIRM,
                    GameState.FRIEND_SELECT,
                    GameState.KO_SCREEN,
                ),
                prev_state=self.current_state,
            )
            self.current_state = state

            # 1. EZA Level Select Screen (Challenge Button / Next Level)
            if state == GameState.EZA_SELECT:
                unknown_counter = 0
                if in_battle:
                    in_battle = False
                    self._record_victory()
                    if self.runs_completed >= self.target_level:
                        self.log(
                            f"🎉 REACHED TARGET LEVEL {self.target_level}! EZA climb completed!"
                        )
                        self.stop()
                        break

                # If a specific target EZA was requested and hasn't been selected yet,
                # navigate to Z_BATTLE_LIST to avoid farming whatever random EZA is currently open
                if self.target_eza and not self.target_eza_selected:
                    self.log(
                        "🔄 Current EZA screen is not the selected target. Navigating to Z-Battle list..."
                    )
                    self.navigate_to_zbattle_list()
                    continue

                if "eza_button" in meta:
                    x, y = meta["eza_button"]
                else:
                    # Challenge / Next Level button coordinate in EZA screen (~50% X, ~69% Y)
                    x, y = int(w * 0.50), int(h * 0.69)
                self.log(f"Starting next EZA level (tap at {x}, {y})...")
                self.adb.tap(x, y, delay_after=2.0)

            # 2. Friend Supporter Selection
            elif state == GameState.FRIEND_SELECT:
                unknown_counter = 0
                if in_battle:
                    in_battle = False
                    self._record_victory()
                    if self.runs_completed >= self.target_level:
                        self.log(
                            f"🎉 REACHED TARGET LEVEL {self.target_level}! EZA climb completed!"
                        )
                        self.stop()
                        break

                self.handle_friend_select(w, h, meta)
                self.wait_check(2.0)

            # 3. Team Confirmation Screen
            elif state == GameState.TEAM_CONFIRM:
                unknown_counter = 0
                self.tap_start_team(w, h, meta)
                in_battle = True
                self.wait_check(2.5)

            # 4. Boss Battle Active
            elif state == GameState.BATTLE_SCREEN:
                unknown_counter = 0
                in_battle = True
                self.handle_battle(w, h, meta)
                self.wait_check(1.5)

            # 5. K.O. Screen
            elif state == GameState.KO_SCREEN:
                unknown_counter = 0
                self.log("💥 Boss defeated! Advancing past K.O...")
                self.adb.tap(int(w * 0.50), int(h * 0.50), delay_after=0.5)
                self.adb.tap(int(w * 0.50), int(h * 0.85), delay_after=1.0)

            # 6. Results / Clear / Rewards Screen: PRESS OK!
            elif state == GameState.RESULTS_SCREEN:
                unknown_counter = 0
                self.log("Results screen: pressed OK...")
                self.adb.tap(int(w * 0.50), int(h * 0.50), delay_after=0.3)
                if "ok_button" in meta:
                    self.adb.tap(*meta["ok_button"], delay_after=1.5)
                else:
                    self.adb.tap(int(w * 0.50), int(h * 0.85), delay_after=1.5)
                self.wait_check(1.0)

            # 7. Friend Request Popup
            elif state == GameState.FRIEND_REQUEST:
                unknown_counter = 0
                self.dismiss_results_and_popups(w, h, meta)
                self.wait_check(1.5)

            # 8. Game Over Safety Check
            elif state == GameState.GAME_OVER:
                self.log("⚠️ EZA defeat! Boss is too strong for current team.")
                self.log(
                    "Battle defeated. Cancelling continuation (no Dragon Stones used). Stopping bot."
                )
                self.adb.tap(int(w * 0.35), int(h * 0.60), delay_after=1.0)
                self.stop()
                break

            # 9. Box Full Detection
            elif self.vision.find_template(screen, "popup_box_full"):
                self.log("📦 Character Box full! Sell or train Hercule statues and restart.")
                self.stop()
                break

            # 10. Title Screen (Touch Screen to Start)
            elif state == GameState.TITLE_SCREEN:
                unknown_counter = 0
                self.log("Start screen detected: tapping to enter...")
                if "touch_start" in meta:
                    self.adb.tap(*meta["touch_start"], delay_after=3.0)
                else:
                    self.adb.tap(int(w * 0.50), int(h * 0.70), delay_after=3.0)

            # 11. Home Screen -> Enter Event Selection via START
            elif state == GameState.HOME_SCREEN:
                unknown_counter = 0
                self.log("🏠 Home screen detected. Tapping START to go to Events...")
                if "start_button" in meta:
                    self.adb.tap(*meta["start_button"], delay_after=2.0)
                else:
                    self.adb.tap(int(w * 0.50), int(h * 0.64), delay_after=2.0)

            # 12. Mode Select Menu -> Tap Event
            elif state == GameState.MODE_SELECT:
                unknown_counter = 0
                self.log("📋 Mode menu detected. Tapping 'Event'...")
                if "event_button" in meta:
                    self.adb.tap(*meta["event_button"], delay_after=2.5)
                else:
                    self.adb.tap(int(w * 0.50), int(h * 0.32), delay_after=2.5)

            # 13. Events Screen -> Tap Z-Battle Tab
            elif state == GameState.EVENT_SELECT:
                unknown_counter = 0
                self.log("📑 Events screen detected. Selecting 'Z-Battle' tab...")
                if "zbattle_tab" in meta:
                    self.adb.tap(*meta["zbattle_tab"], delay_after=2.0)
                else:
                    self.adb.tap(int(w * 0.83), int(h * 0.21), delay_after=2.0)

            # 14. Z-Battle Event List Screen -> Select specific EZA or bottom non-999
            elif state == GameState.Z_BATTLE_LIST:
                unknown_counter = 0
                self.log("📋 Z-Battle list detected. Searching for first EZA < 999...")
                if self.target_eza and self._target_banner_img is not None:
                    selected = self.find_and_select_specific_eza()
                    if selected:
                        self.target_eza_selected = True
                    else:
                        target_name = self.target_eza.get("name", "Target EZA")
                        self.log(
                            f"⚠️ Event '{target_name}' is not currently available in the active Z-Battle list (it may be in the Portal of Memories). Stopping bot safely."
                        )
                        self.stop()
                        break
                else:
                    self.scroll_to_bottom()
                    selected = self.find_and_select_target_eza()
                    if selected:
                        self.target_eza_selected = True
                    else:
                        self.log("No EZA banner found with tag_next_lv, retrying...")
                self.wait_check(2.0)

            # 15. Unknown / Post-Battle Transition Screen
            else:
                unknown_counter += 1
                if "ok_button" in meta:
                    self.log(f"OK button detected ({meta['ok_button']!s}). Confirming...")
                    self.adb.tap(int(w * 0.50), int(h * 0.50), delay_after=0.2)
                    self.adb.tap(*meta["ok_button"], delay_after=1.2)
                elif "close_button" in meta:
                    self.log(f"Close button detected ({meta['close_button']!s}). Closing...")
                    self.adb.tap(*meta["close_button"], delay_after=1.2)
                elif "cancel_button" in meta:
                    self.adb.tap(*meta["cancel_button"], delay_after=1.2)
                elif in_battle:
                    self.log(
                        f"Post-battle advance (cycle {unknown_counter}): tapping center & OK..."
                    )
                    self.adb.tap(int(w * 0.50), int(h * 0.50), delay_after=0.4)
                    self.adb.tap(int(w * 0.50), int(h * 0.85), delay_after=0.8)
                elif unknown_counter >= 3 and not in_battle:
                    self.log(
                        f"Unknown screen for {unknown_counter} cycles. Tapping HOME to reset navigation..."
                    )
                    home_x = int(w * 0.095)
                    home_y = int(h * 0.854)
                    self.adb.tap(home_x, home_y, delay_after=2.0)
                    unknown_counter = 0
                elif unknown_counter % 2 == 0:
                    self.log(
                        f"Waiting for EZA screen ({unknown_counter} cycles). Tapping to advance..."
                    )
                    self.adb.tap(int(w * 0.50), int(h * 0.50), delay_after=0.3)
                    self.adb.tap(int(w * 0.50), int(h * 0.85), delay_after=0.5)

            self.wait_check(loop_delay)

        self.is_running = False
        tot_zeni = self.platinum_statues_earned * 1.5
        self.log(
            f"🏁 EZA session finished: {self.runs_completed} stages cleared. Estimated Zeni: ~{f'{tot_zeni:.1f}'}M."
        )
