from __future__ import annotations

from typing import TYPE_CHECKING, Any

from dokkan_scouter.automation.tasks.base_task import BaseTask
from dokkan_scouter.automation.vision.game_state import GameState
from dokkan_scouter.core.i18n import t

if TYPE_CHECKING:
    from collections.abc import Callable

    import numpy as np

    from dokkan_scouter.automation.vision import VisionProtocol
    from dokkan_scouter.integrations.adb_client import ADBProtocol


class StageFarmTask(BaseTask):
    """
    Automates repeated clearing of a manually selected stage until stamina runs out:
    - User selects stage manually in Dokkan Battle.
    - Bot takes over from current screen (Stage Select, Friend Select, Team Confirm, Map, Battle, Results).
    - Automatically assigns friend supporter.
    - Confirms team and enters stage.
    - Automates Map traversal and 2x Auto-Battle.
    - Smoothly dismisses rewards and uses 'Attempt Again' to restart immediately.
    - Automatically stops cleanly when stamina is depleted (STAMINA_EMPTY).
    - Supports optional max runs target and optional boost toggle.
    """

    def __init__(
        self,
        adb: ADBProtocol,
        vision: VisionProtocol,
        config: dict[str, Any],
        runs: int | None = None,
        use_boost: bool | None = None,
        use_meat: bool | None = None,
        preferred_difficulty: str | None = None,
        on_status: Callable[[str], None] | None = None,
        on_run_complete: Callable[[int, int], None] | None = None,
    ) -> None:
        super().__init__(adb, vision, config, on_status, on_run_complete, use_meat=use_meat)
        self.runs_target: int | None = runs if (runs is not None and runs > 0) else None
        self.use_boost: bool | None = use_boost
        self.preferred_difficulty: str | None = (
            preferred_difficulty.lower() if preferred_difficulty else None
        )
        self.stamina_depleted = False

    def handle_boost_toggle(self, screen: np.ndarray, w: int, h: int, meta: dict[str, Any]) -> None:
        """Controls the Boost feature according to self.use_boost flag and handles 0/3 depletion."""
        super().handle_boost_toggle(screen, w, h, meta)

    def handle_stage_selection(
        self, screen: np.ndarray, w: int, h: int, meta: dict[str, Any]
    ) -> None:
        """Selects difficulty or stage card on the Stage Select screen."""
        self.handle_boost_toggle(screen, w, h, meta)

        # 1. Preferred difficulty if explicitly requested
        if self.preferred_difficulty:
            pref_key = f"diff_{self.preferred_difficulty}"
            if pref_key in meta:
                self._record_stage_sta_from_row(screen, meta[pref_key][1], w, h)
                self.log(t("tasks.stage_farm.select_diff", diff=self.preferred_difficulty.upper()))
                self.adb.tap(*meta[pref_key], delay_after=0.6)
                return

        # 2. Check available difficulty templates in hierarchy
        if "diff_super2" in meta:
            self._record_stage_sta_from_row(screen, meta["diff_super2"][1], w, h)
            self.log(t("tasks.stage_farm.select_diff", diff="SUPER2"))
            self.adb.tap(*meta["diff_super2"], delay_after=0.6)
            return

        if "diff_super" in meta:
            self._record_stage_sta_from_row(screen, meta["diff_super"][1], w, h)
            self.log(t("tasks.stage_farm.select_diff", diff="SUPER"))
            self.adb.tap(*meta["diff_super"], delay_after=0.6)
            return

        if "diff_z_hard" in meta:
            self._record_stage_sta_from_row(screen, meta["diff_z_hard"][1], w, h)
            self.log(t("tasks.stage_farm.select_diff", diff="Z-HARD"))
            self.adb.tap(*meta["diff_z_hard"], delay_after=0.6)
            return

        if "stage_saiyan_training" in meta:
            self.log(t("tasks.link.select_saiyan_training"))
            self.adb.tap(*meta["stage_saiyan_training"], delay_after=0.6)
            return

        if "stage_area39_3" in meta:
            self.adb.tap(int(w * 0.50), meta["stage_area39_3"][1], delay_after=0.6)
            return

        if "stage_area35_1" in meta:
            self.adb.tap(int(w * 0.50), meta["stage_area35_1"][1], delay_after=0.6)
            return

        # 3. Fallback: tap center (~50% X, ~55% Y) where Dokkan stage/difficulty cards are located
        self.log(t("tasks.stage_farm.tap_stage_card"))
        self.adb.tap(int(w * 0.50), int(h * 0.55), delay_after=0.6)

    def run(self) -> None:
        """Main Stage Auto-Clear loop."""
        self.is_running = True
        self.runs_completed = 0
        self.stamina_depleted = False

        runs_display = (
            str(self.runs_target) if self.runs_target is not None else t("cli.stage.runs_unlimited")
        )
        boost_display = (
            "ON" if self.use_boost is True else ("OFF" if self.use_boost is False else "AUTO")
        )
        diff_display = (
            self.preferred_difficulty.upper()
            if self.preferred_difficulty
            else t("cli.stage.diff_auto")
        )

        self.log(
            t(
                "tasks.stage_farm.started",
                runs=runs_display,
                boost=boost_display,
                diff=diff_display,
            )
        )

        unknown_counter = 0
        in_run = False
        battle_seen = False
        loop_delay = self.config.get("bot", {}).get("loop_delay", 0.4)

        while not self._stop_event.is_set() and (
            self.runs_target is None or self.runs_completed < self.runs_target
        ):
            self._pause_event.wait()

            try:
                screen: Any = self.adb.screencap()
                if screen is None or not hasattr(screen, "shape") or len(screen.shape) < 2:
                    self.wait_check(0.5)
                    continue
            except Exception as e:
                self.log(t("tasks.stage.screencap_error", error=str(e)))
                self.wait_check(0.5)
                continue

            h, w = screen.shape[:2]
            state, meta = self.detector.detect(
                screen,
                expected_states=(
                    GameState.BATTLE_SCREEN,
                    GameState.MAP_SCREEN,
                    GameState.RESULTS_SCREEN,
                    GameState.TEAM_CONFIRM,
                    GameState.STAGE_SELECT,
                    GameState.FRIEND_SELECT,
                    GameState.KO_SCREEN,
                ),
                prev_state=self.current_state,
            )
            self.current_state = state

            # Check for character box full safety
            if self.vision.find_template(screen, "popup_box_full"):
                self.log(t("tasks.eza.box_full"))
                self.stop()
                break

            # 1. Stamina Empty (Refill with Aged Meat if meat mode enabled, otherwise stop cleanly)
            if state == GameState.STAMINA_EMPTY:
                unknown_counter = 0
                if self.get_stamina_refill_mode() == "meat":
                    if self.handle_stamina_refill(w, h, meta):
                        self.wait_check(0.6)
                        continue
                elif "cancel_button" in meta:
                    self.adb.tap(*meta["cancel_button"], delay_after=1.5)
                else:
                    self.adb.tap(int(w * 0.50), int(h * 0.785), delay_after=1.5)

                self.stamina_depleted = True
                self.log(t("tasks.stage_farm.stamina_depleted"))
                self.stop()
                break

            # 2. Stage & Difficulty Selection
            if state == GameState.STAGE_SELECT:
                unknown_counter = 0
                if in_run and battle_seen:
                    self.runs_completed += 1
                    in_run = False
                    battle_seen = False
                    tot_display = self.runs_target if self.runs_target is not None else "∞"
                    self.log(
                        t(
                            "tasks.stage_farm.run_completed",
                            curr=self.runs_completed,
                            tot=tot_display,
                        )
                    )
                    self.on_run_complete(
                        self.runs_completed, self.runs_target if self.runs_target is not None else 0
                    )

                if self.runs_target is not None and self.runs_completed >= self.runs_target:
                    self.log(t("tasks.stage_farm.runs_target_reached", curr=self.runs_completed))
                    self.stop()
                    break

                self.handle_stage_selection(screen, w, h, meta)
                self.wait_check(0.5)

            # 3. Friend Selection
            elif state == GameState.FRIEND_SELECT:
                unknown_counter = 0
                if in_run and battle_seen:
                    self.runs_completed += 1
                    in_run = False
                    battle_seen = False
                    tot_display = self.runs_target if self.runs_target is not None else "∞"
                    self.log(
                        t(
                            "tasks.stage_farm.run_completed",
                            curr=self.runs_completed,
                            tot=tot_display,
                        )
                    )
                    self.on_run_complete(
                        self.runs_completed, self.runs_target if self.runs_target is not None else 0
                    )

                if self.runs_target is not None and self.runs_completed >= self.runs_target:
                    self.log(t("tasks.stage_farm.runs_target_reached", curr=self.runs_completed))
                    self.stop()
                    break

                self.handle_friend_select(w, h, meta)
                self.wait_check(0.5)

            # 4. Team Confirmation Screen
            elif state == GameState.TEAM_CONFIRM:
                unknown_counter = 0
                self.handle_boost_toggle(screen, w, h, meta)
                self.handle_team_confirm_friend_reset(w, h, meta, screen=screen)
                self.tap_start_team(w, h, meta)
                in_run = True
                battle_seen = False
                self.wait_check(0.5)

            # 5. Map Screen
            elif state == GameState.MAP_SCREEN:
                unknown_counter = 0
                in_run = True
                battle_seen = True
                self.handle_map(w, h, meta, screen=screen)
                self.wait_check(0.5)

            # 6. Battle Screen
            elif state == GameState.BATTLE_SCREEN:
                unknown_counter = 0
                in_run = True
                battle_seen = True
                self.handle_battle(w, h, meta, screen=screen)
                self.wait_check(0.5)

            # 7. KO Screen
            elif state == GameState.KO_SCREEN:
                unknown_counter = 0
                battle_seen = True
                self.adb.tap(int(w * 0.50), int(h * 0.50), delay_after=0.4)

            # 8. Results Screen & Rewards
            elif state == GameState.RESULTS_SCREEN:
                unknown_counter = 0
                if in_run and battle_seen:
                    self.runs_completed += 1
                    in_run = False
                    battle_seen = False
                    tot_display = self.runs_target if self.runs_target is not None else "∞"
                    self.log(
                        t(
                            "tasks.stage_farm.run_completed",
                            curr=self.runs_completed,
                            tot=tot_display,
                        )
                    )
                    self.on_run_complete(
                        self.runs_completed, self.runs_target if self.runs_target is not None else 0
                    )

                    if self.runs_target is not None and self.runs_completed >= self.runs_target:
                        self.log(
                            t("tasks.stage_farm.runs_target_reached", curr=self.runs_completed)
                        )
                        self.dismiss_results_and_popups(
                            w, h, meta, prefer_again=False, screen=screen
                        )
                        self.stop()
                        break

                prefer_again = self.runs_target is None or self.runs_completed < self.runs_target
                self.dismiss_results_and_popups(
                    w, h, meta, prefer_again=prefer_again, screen=screen
                )
                self.wait_check(0.5)

            # 9. Friend Request Popup
            elif state == GameState.FRIEND_REQUEST:
                unknown_counter = 0
                self.dismiss_results_and_popups(w, h, meta, prefer_again=False, screen=screen)
                if in_run and battle_seen:
                    self.runs_completed += 1
                    in_run = False
                    battle_seen = False
                    tot_display = self.runs_target if self.runs_target is not None else "∞"
                    self.log(
                        t(
                            "tasks.stage_farm.run_completed",
                            curr=self.runs_completed,
                            tot=tot_display,
                        )
                    )
                    self.on_run_complete(
                        self.runs_completed, self.runs_target if self.runs_target is not None else 0
                    )
                self.wait_check(0.5)

            # 10. Game Over Screen
            elif state == GameState.GAME_OVER:
                self.log(t("tasks.stage_farm.game_over"))
                if "cancel_button" in meta:
                    self.adb.tap(*meta["cancel_button"], delay_after=1.5)
                else:
                    self.adb.tap(int(w * 0.35), int(h * 0.60), delay_after=1.5)
                self.stop()
                break

            # 11. Home Screen notice
            elif state == GameState.HOME_SCREEN:
                self.log(t("tasks.stage_farm.home_screen_notice"))
                self.wait_check(2.0)

            # 12. Modal dialogs or unknown screens
            else:
                unknown_counter += 1
                if "ok_button" in meta:
                    self.log(
                        t("tasks.base.ok_clicked", x=meta["ok_button"][0], y=meta["ok_button"][1])
                    )
                    self.adb.tap(*meta["ok_button"], delay_after=1.5)
                elif "close_button" in meta:
                    self.log(
                        t(
                            "tasks.base.close_clicked",
                            x=meta["close_button"][0],
                            y=meta["close_button"][1],
                        )
                    )
                    self.adb.tap(*meta["close_button"], delay_after=1.5)
                elif "cancel_button" in meta:
                    self.adb.tap(*meta["cancel_button"], delay_after=1.5)
                elif in_run:
                    # Do not tap blindly during in-run transitions/animations; Auto Map & Auto Battle handle progression
                    pass
                elif unknown_counter % 5 == 0:
                    self.log(t("tasks.stage_farm.waiting_action", cycles=unknown_counter))
                    self.adb.tap(int(w * 0.50), int(h * 0.50), delay_after=0.8)

            self.wait_check(loop_delay)

        self.is_running = False
        self.log(t("tasks.stage_farm.farming_finished", curr=self.runs_completed))
