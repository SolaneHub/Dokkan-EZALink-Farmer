from __future__ import annotations

from typing import TYPE_CHECKING, Any

import numpy as np

from dokkan_scouter.automation.tasks import link_level_deck as _deck
from dokkan_scouter.automation.tasks.base_task import BaseTask
from dokkan_scouter.automation.vision import VisionProtocol
from dokkan_scouter.automation.vision import screen_finders as sf
from dokkan_scouter.automation.vision.game_state import GameState
from dokkan_scouter.integrations.dokkandb.client import DokkanDBClient

if TYPE_CHECKING:
    from collections.abc import Callable

    from dokkan_scouter.integrations.adb_client import ADBProtocol


class LinkLevelFarmTask(BaseTask):
    """
    Automates Link Level farming with DokkanDB event integration:
    - Automatically discovers and targets rotating link level events
      (specifically 'Ultimate Leveling Up! Chamber of Spirit and Time' / Stanza dello Spirito e del Tempo).
    - Navigates from Home/Event screen to the Bonus tab.
    - Locates the event banner via DokkanDB template matching and enters it.
    - Selects Stage and Difficulty (SUPER / Z-HARD).
    - Auto-assigns friends and manages stamina refills.
    - Inspects team on pre-stage screen and automatically swaps units whose links
      are MAX (Lv. 10) using modern Dokkan UI (6-slot horizontal layout).
    - Fully automates Map traversal and 2x speed Auto-Battle.
    - Dismisses rewards, rank ups, and Link Level Up popups.
    - Detects when limited attempts (e.g. 10 attempts or daily limit) are reached and finishes cleanly.
    """

    def __init__(
        self,
        adb: ADBProtocol,
        vision: VisionProtocol,
        config: dict[str, Any],
        runs: int | None = None,
        target_event: dict[str, Any] | None = None,
        dokkandb: DokkanDBClient | None = None,
        use_boost: bool | None = None,
        use_meat: bool | None = None,
        filter_ur: bool = False,
        filter_lr: bool = False,
        target_stage: str | None = None,
        stage_name: str | None = None,
        on_status: Callable[[str], None] | None = None,
        on_run_complete: Callable[[int, int], None] | None = None,
    ) -> None:
        super().__init__(adb, vision, config, on_status, on_run_complete, use_meat=use_meat)
        self.runs_target: int | None = runs if (runs is not None and runs > 0) else None
        self.dokkandb = dokkandb or DokkanDBClient()
        self.target_event = target_event

        ll_cfg = self.config.get("link_leveling", {})
        self.auto_swap = ll_cfg.get("auto_swap_maxed_units", True)
        self.protected_slots: list[int] = ll_cfg.get("protected_slots", [])
        self.preferred_difficulty: str = ll_cfg.get("preferred_difficulty", "super").lower()

        if target_stage:
            self.target_stage: str = target_stage.lower()
        else:
            self.target_stage = ll_cfg.get("target_stage", "area_39_3").lower()

        self.stage_name: str = stage_name or (
            "Area 39 Stage 3: Great stamina-friendly option (also drops green gems) | 5 fights"
            if self.target_stage == "area_39_3"
            else (
                "Area 35 Stage 1: Good stamina-friendly option (also drops blue gems) | 4 fights"
                if self.target_stage == "area_35_1"
                else (
                    self.target_event.get("name", "Chamber of Spirit and Time")
                    if self.target_event
                    else "Chamber of Spirit and Time"
                )
            )
        )
        self.filter_ur: bool = bool(filter_ur or ll_cfg.get("filter_ur", False))
        self.filter_lr: bool = bool(filter_lr or ll_cfg.get("filter_lr", False))

        # Retrieve Chamber of Spirit and Time from DokkanDB if targeting spirit and not explicitly passed
        if not self.target_event and self.target_stage in (
            "spirit",
            "spirit_and_time",
            "saiyan_training",
        ):
            self.target_event = self.dokkandb.get_chamber_of_spirit_and_time()

        self._target_banner_img: np.ndarray | None = None
        if self.target_event and self.target_event.get("banner_local_path"):
            self._target_banner_img = self.vision.load_image(self.target_event["banner_local_path"])
        self.use_boost: bool = (
            use_boost if use_boost is not None else bool(ll_cfg.get("use_boost", False))
        )
        self.rebuild_team_every_run: bool = bool(ll_cfg.get("rebuild_team_every_run", False))
        self.ensure_filter_every_run: bool = ll_cfg.get("ensure_filter_every_run", False)
        self.use_attempt_again: bool = bool(ll_cfg.get("use_attempt_again", True))

        # Modern UI box & team formation coordinates
        self.box_card_coords = ll_cfg.get("box_first_slot_coords", [0.18, 0.28])
        self.box_confirm_coords = ll_cfg.get(
            "box_confirm_coords", [0.88, 0.88]
        )  # Red Confirm button

        # State tracking
        self.event_banner_selected = False
        self.attempts_exhausted = False
        self.box_filter_initialized = False
        self._needs_team_link_check = True
        self._team_prepared_for_run = False

    def navigate_to_event_banner(
        self, _screen: np.ndarray, w: int, h: int, meta: dict[str, Any]
    ) -> bool:
        """
        Navigates to the event banner in the Event List (Bonus tab):
        1. Switches to Bonus tab if on Event Select screen.
        2. Searches for target event banner on screen.
        3. Scrolls downwards if not immediately found.
        4. Taps banner when located.
        """
        if self._target_banner_img is None:
            # If no cached banner, fallback to tapping first event under Bonus
            self.log("Event banner not cached: using default event coordinates...")
            self.adb.tap(int(w * 0.50), int(h * 0.58), delay_after=2.5)
            self.event_banner_selected = True
            return True

        target_name = (
            self.target_event.get("name") if self.target_event else None
        ) or "Chamber of Spirit and Time"
        self.log(f"Searching for event banner '{target_name}' in Bonus tab...")

        # Ensure Bonus tab is active (Category 4 events are in Bonus tab)
        if "bonus_tab" in meta:
            bx, by = meta["bonus_tab"]
            self.adb.tap(bx, by, delay_after=1.2)
        else:
            # Fallback Bonus tab coordinate: Tab 2 of 5 at top (~X: 0.29, Y: 0.213)
            self.adb.tap(int(w * 0.29), int(h * 0.213), delay_after=1.2)

        # Scan and scroll for banner
        max_scrolls = 8
        prev_screen = None

        for _attempt in range(max_scrolls):
            if self._stop_event.is_set():
                return False

            curr_screen = self.adb.screencap()
            match = self.vision.find_banner_on_screen(
                curr_screen, self._target_banner_img, threshold=0.72
            )
            if match:
                _cx, cy, conf = match
                self.log(f"🎯 Found event banner '{target_name}' (confidence {f'{conf:.2f}'})!")
                tap_x = int(w * 0.50)
                tap_y = max(int(h * 0.25), min(int(h * 0.78), cy))
                self.adb.tap(tap_x, tap_y, delay_after=2.5)
                self.event_banner_selected = True
                return True

            # Scroll down to reveal more events
            self.log("Scrolling through events list...")
            self.adb.swipe(
                int(w * 0.50), int(h * 0.65), int(w * 0.50), int(h * 0.35), duration_ms=250
            )
            self.wait_check(0.8)

            if prev_screen is not None:
                diff = float(np.mean(np.abs(prev_screen.astype(float) - curr_screen.astype(float))))
                if diff < 4.0:
                    self.log("Reached end of events list.")
                    break
            prev_screen = curr_screen

        return False

    def handle_boost_toggle(self, screen: np.ndarray, w: int, h: int, meta: dict[str, Any]) -> None:
        """Controls the Boost feature according to self.use_boost flag and handles 0/3 depletion."""
        super().handle_boost_toggle(screen, w, h, meta)

    def handle_quest_navigation(
        self, screen: np.ndarray, w: int, h: int, meta: dict[str, Any]
    ) -> bool:
        """
        Navigates through Dokkan Quest Story hierarchy to reach the target stage:
        1. If on Difficulty Screen (diff_super or diff_z_hard present):
           Delegates to handle_stage_selection.
        2. If on Target Stage List (stage_area39_3 or stage_area35_1 visible):
           Taps the target stage card to open the difficulty screen.
        3. If on Area Stages List but stage 1 is not scrolled down yet (for Area 35):
           Swipes up to reveal stage 1.
        4. If on Chapter 6 Area List:
           - For Area 39: taps Area 39 badge / card.
           - For Area 35: scrolls down if needed, then taps Area 35 badge / card.
        5. If on Chapter Carousel (text_chapter_6 visible):
           - Centers Chapter 6 if below center, then taps center to enter Chapter 6.
        6. If stuck in wrong chapter (e.g. Chapter 7) with green back button:
           - Taps green back button (<<<) to return to Chapter Carousel.
        """
        # 1. If on difficulty selection screen
        if "diff_super" in meta or "diff_z_hard" in meta:
            self.handle_stage_selection(screen, w, h, meta)
            return True

        # 2. Target stage card is directly visible
        if self.target_stage == "area_39_3":
            s39_3 = meta.get("stage_area39_3") or sf.find_stage_area39_3(self.vision, screen)
            if s39_3:
                self.log(f"🎯 Selecting target stage '{'Area 39 Stage 3'}'...")
                self.adb.tap(int(w * 0.50), s39_3[1], delay_after=2.0)
                return True
        elif self.target_stage == "area_35_1":
            s35_1 = meta.get("stage_area35_1") or sf.find_stage_area35_1(self.vision, screen)
            if s35_1:
                self.log(f"🎯 Selecting target stage '{'Area 35 Stage 1'}'...")
                self.adb.tap(int(w * 0.50), s35_1[1], delay_after=2.0)
                return True

        # 3. Area badge is visible
        if self.target_stage == "area_39_3":
            b39 = meta.get("badge_area_39") or sf.find_badge_area_39(self.vision, screen)
            if b39:
                self.log(f"🗺️ Selecting Quest Area {'39'}...")
                self.adb.tap(int(w * 0.50), b39[1], delay_after=2.0)
                return True
        elif self.target_stage == "area_35_1":
            b35 = meta.get("badge_area_35") or sf.find_badge_area_35(self.vision, screen)
            if b35:
                self.log(f"🗺️ Selecting Quest Area {'35'}...")
                self.adb.tap(int(w * 0.50), b35[1], delay_after=2.0)
                return True

        # 4. Check if we are inside Chapter 6 Area List (badge_area_39 visible or header Chapter 6 at Y < 0.48 H)
        b39_any = meta.get("badge_area_39") or sf.find_badge_area_39(self.vision, screen)
        c6 = meta.get("chapter_6") or sf.find_chapter_6(self.vision, screen)
        is_inside_ch6 = b39_any is not None or (c6 is not None and c6[1] < int(h * 0.48))

        if is_inside_ch6 and self.target_stage == "area_35_1":
            # In Chapter 6 area list, Area 35 is further down: scroll inside scrollable region to reveal Area 35
            for _ in range(2):
                self.log("📜 Scrolling Quest areas to locate Area 35...")
                self.adb.swipe(
                    int(w * 0.50), int(h * 0.65), int(w * 0.50), int(h * 0.45), duration_ms=250
                )
                self.wait_check(1.0)
                curr = self.adb.screencap()
                b35 = sf.find_badge_area_35(self.vision, curr)
                if b35:
                    self.log(f"🗺️ Selecting Quest Area {'35'}...")
                    self.adb.tap(int(w * 0.50), b35[1], delay_after=2.0)
                    return True
            return True

        # 5. Chapter 6 is detected on the Carousel
        if c6 and not is_inside_ch6:
            # If Chapter 6 is below center in carousel (Y > 55% H)
            if c6[1] > int(h * 0.55):
                self.log("🔄 Centering Chapter 6 in Chapter Carousel...")
                self.adb.swipe(
                    int(w * 0.50), int(h * 0.67), int(w * 0.50), int(h * 0.40), duration_ms=250
                )
                self.wait_check(1.0)
            self.log("🚪 Entering Chapter 6...")
            self.adb.tap(int(w * 0.50), int(h * 0.50), delay_after=2.0)
            return True

        # 6. If inside stage list or wrong screen with green back button:
        back_btn = meta.get("back_green_button") or self.vision.find_template(
            screen, "button_back_green"
        )
        if back_btn and back_btn[1] < int(h * 0.88):
            # If targeting Area 35 Stage 1, we might be inside Area 35 stage list where Stage 1 is at the bottom!
            if self.target_stage == "area_35_1":
                for _ in range(3):
                    self.log("📜 Scrolling stage list to locate target stage...")
                    self.adb.swipe(
                        int(w * 0.50), int(h * 0.70), int(w * 0.50), int(h * 0.32), duration_ms=250
                    )
                    self.wait_check(1.0)
                    curr = self.adb.screencap()
                    s35_1 = sf.find_stage_area35_1(self.vision, curr)
                    if s35_1:
                        self.log(f"🎯 Selecting target stage '{'Area 35 Stage 1'}'...")
                        self.adb.tap(int(w * 0.50), s35_1[1], delay_after=2.0)
                        return True

            # If not in target stage list, tap green back button to navigate backwards
            self.log("🔙 Tapping back button to navigate to Chapter Carousel...")
            self.adb.tap(back_btn[0], back_btn[1], delay_after=2.0)
            return True

        return False

    def handle_stage_selection(
        self, screen: np.ndarray, w: int, h: int, meta: dict[str, Any]
    ) -> None:
        """
        Handles stage difficulty selection (SUPER) and stage selection (Saiyan Training, Area 39-3, Area 35-1)
        with integrated Boost flag verification.
        """
        # 1. If on difficulty selection screen (SUPER / Z-HARD buttons present)
        if "diff_super" in meta or "diff_z_hard" in meta:
            # Control Boost feature according to user flag
            self.handle_boost_toggle(screen, w, h, meta)

            if "diff_super" in meta and self.preferred_difficulty == "super":
                sx, sy = meta["diff_super"]
                self._record_stage_sta_from_row(screen, sy, w, h)
                self.log("Selecting SUPER difficulty (40 STA)...")
                self.adb.tap(sx, sy, delay_after=2.0)
                return

            if "diff_z_hard" in meta and self.preferred_difficulty == "z_hard":
                zx, zy = meta["diff_z_hard"]
                self._record_stage_sta_from_row(screen, zy, w, h)
                self.log("Selecting Z-HARD difficulty (25 STA)...")
                self.adb.tap(zx, zy, delay_after=2.0)
                return

            if "diff_super" in meta:
                sx, sy = meta["diff_super"]
                self.log("Selecting SUPER difficulty (40 STA)...")
                self.adb.tap(sx, sy, delay_after=2.0)
                return

            if "diff_z_hard" in meta:
                zx, zy = meta["diff_z_hard"]
                self.log("Selecting Z-HARD difficulty (25 STA)...")
                self.adb.tap(zx, zy, delay_after=2.0)
                return

        # 2. If targeting specific stage in Stage List
        if self.target_stage == "area_39_3":
            s39_3 = meta.get("stage_area39_3") or sf.find_stage_area39_3(self.vision, screen)
            if s39_3:
                self.log(f"🎯 Selecting target stage '{'Area 39 Stage 3'}'...")
                self.adb.tap(int(w * 0.50), s39_3[1], delay_after=2.0)
                return
            self.handle_quest_navigation(screen, w, h, meta)
            return

        if self.target_stage == "area_35_1":
            s35_1 = meta.get("stage_area35_1") or sf.find_stage_area35_1(self.vision, screen)
            if s35_1:
                self.log(f"🎯 Selecting target stage '{'Area 35 Stage 1'}'...")
                self.adb.tap(int(w * 0.50), s35_1[1], delay_after=2.0)
                return
            self.handle_quest_navigation(screen, w, h, meta)
            return

        # Saiyan Training template match if chamber of spirit and time
        st_match = meta.get("stage_saiyan_training") or sf.find_stage_saiyan_training(
            self.vision, screen
        )
        if st_match:
            self.log("🥋 Selecting stage '1. Saiyan Training'...")
            self.adb.tap(st_match[0], st_match[1], delay_after=2.0)
            return

        # Fallback to Stage 1 at ~55% Y
        self.log("Selecting event stage...")
        self.adb.tap(int(w * 0.50), int(h * 0.55), delay_after=2.0)

    def open_box_filter(
        self, screen_w: int, screen_h: int, meta: dict[str, Any] | None = None
    ) -> bool:
        """Opens the Character Box Filter / Sort modal from Team Formation screen via the yellow button in bottom right."""
        return _deck.open_box_filter(self, screen_w, screen_h, meta)

    def set_box_link_filter(
        self,
        mode: str = "level_up_possible",
        screen_w: int | None = None,
        screen_h: int | None = None,
    ) -> bool:
        """Configures Display Order and Link Skill Level filter in the Filter / Sort modal."""
        return _deck.set_box_link_filter(self, mode=mode, screen_w=screen_w, screen_h=screen_h)

    def check_team_links_via_filter(self, screen_w: int, screen_h: int) -> dict[int, bool]:
        """Determines link max status for team slots 1..6 using Dokkan's 'Level Up Possible' filter."""
        return _deck.check_team_links_via_filter(self, screen_w, screen_h)

    def rebuild_team_from_box(
        self, screen_w: int, screen_h: int, meta: dict[str, Any] | None = None
    ) -> bool:
        """Clears the deck and populates 6 unmaxed units from the filtered Character Box."""
        result = _deck.rebuild_team_from_box(self, screen_w, screen_h, meta)
        if result:
            self._team_prepared_for_run = True
        return result

    def check_and_swap_team_via_filter(
        self, screen_w: int, screen_h: int, meta: dict[str, Any] | None = None
    ) -> bool:
        """Authoritative team link verification and automatic swap routine."""
        return _deck.check_and_swap_team_via_filter(self, screen_w, screen_h, meta)

    def swap_maxed_unit(
        self, slot_idx: int, screen_w: int, screen_h: int, meta: dict[str, Any]
    ) -> None:
        """Legacy helper kept for backward compatibility."""
        human_slot = slot_idx + 1
        self.log(f"🔄 Swapping unit in Slot {human_slot} (All Links MAX Lv. 10)...")
        self.check_and_swap_team_via_filter(screen_w, screen_h, meta)

    def check_and_swap_team_if_needed(
        self, _screen: Any, screen_w: int, screen_h: int, meta: dict[str, Any]
    ) -> bool:
        """
        Inspects all swappable slots (0 to 5) for MAX link level badges using the in-game filter.
        If a maxed slot is found, performs swap and returns True.
        """
        if not self.auto_swap:
            return False
        return self.check_and_swap_team_via_filter(screen_w, screen_h, meta)

    def _log_run_start(self) -> None:
        event_name = (
            self.stage_name
            or (self.target_event.get("name") if self.target_event else None)
            or "Link Level Stage"
        )
        runs_display = str(self.runs_target) if self.runs_target is not None else "∞"
        self.log(f"Starting Link Level farming on '{event_name}': {runs_display} runs scheduled.")
        rarity_tags: list[str] = []
        if self.filter_ur:
            rarity_tags.append("UR")
        if self.filter_lr:
            rarity_tags.append("LR")
        if rarity_tags:
            self.log(f"Active Card Rarity filter: {' + '.join(rarity_tags)}")
        if self.auto_swap:
            self.log(
                "Auto-Swap active: any unit with links at MAX Lv. 10 will be automatically replaced."
            )

    def _record_completed_run(self) -> None:
        self.runs_completed += 1
        self._needs_team_link_check = True
        self._team_prepared_for_run = False
        tot_display = self.runs_target if self.runs_target is not None else "∞"
        self.log(f"Link Level run completed! [{self.runs_completed}/{tot_display}]")
        self.on_run_complete(
            self.runs_completed, self.runs_target if self.runs_target is not None else 0
        )

    def _handle_mode_select(self, screen: np.ndarray, w: int, h: int, meta: dict[str, Any]) -> None:
        if self.target_stage in ("area_39_3", "area_35_1"):
            self.log(f"🗺️ Navigating to Quest Dokkan Story for '{self.stage_name}'...")
            if "quest_button" in meta:
                self.adb.tap(*meta["quest_button"], delay_after=2.0)
            else:
                quest_btn = sf.find_quest_button(self.vision, screen)
                if quest_btn:
                    self.adb.tap(quest_btn[0], quest_btn[1], delay_after=2.0)
                else:
                    self.adb.tap(int(w * 0.25), int(h * 0.54), delay_after=2.0)
            self.wait_check(2.0)
            return

        self.log("📋 Mode Menu detected: tapping Event...")
        if "event_button" in meta:
            self.adb.tap(*meta["event_button"], delay_after=2.0)
        else:
            self.adb.tap(int(w * 0.50), int(h * 0.35), delay_after=2.0)
        self.wait_check(1.5)

    def _handle_event_select(self, screen: np.ndarray, w: int, h: int, meta: dict[str, Any]) -> str:
        if self.target_stage in ("area_39_3", "area_35_1"):
            self.log(f"🗺️ Navigating to Quest Dokkan Story for '{self.stage_name}'...")
            back_btn = meta.get("back_green_button")
            if back_btn:
                self.adb.tap(*back_btn, delay_after=0.6)
            else:
                self.adb.tap(int(w * 0.14), int(h * 0.79), delay_after=0.6)
            self.wait_check(0.5)
            return "continue"

        found = self.navigate_to_event_banner(screen, w, h, meta)
        if not found:
            self.log("⚠️ Unable to locate event banner in Bonus tab. Stopping task.")
            self.stop()
            return "break"
        self.wait_check(1.0)
        return "ok"

    def _handle_team_confirm(
        self, screen: np.ndarray, w: int, h: int, meta: dict[str, Any]
    ) -> bool:
        """Handles Team Confirm screen. Returns True if run was started, False to continue loop."""
        if getattr(self, "use_boost", None) is not None:
            self.handle_boost_toggle(screen, w, h, meta)

        if not self._team_prepared_for_run:
            if self.rebuild_team_every_run:
                self.rebuild_team_from_box(w, h, meta)
                self._team_prepared_for_run = True
                self._needs_team_link_check = False
                return False
            if self.auto_swap and (not self.box_filter_initialized or self._needs_team_link_check):
                self.check_and_swap_team_via_filter(w, h, meta)
                self.box_filter_initialized = True
                self._needs_team_link_check = False
                self._team_prepared_for_run = True
                return False
            self._team_prepared_for_run = True
        elif self.auto_swap and self._needs_team_link_check:
            self.check_and_swap_team_via_filter(w, h, meta)
            self._needs_team_link_check = False
            return False

        self.handle_team_confirm_friend_reset(w, h, meta, screen=screen)
        self.tap_start_team(w, h, meta)
        self.wait_check(0.5)
        return True

    def _handle_team_edit(self, screen: np.ndarray, w: int, h: int, meta: dict[str, Any]) -> bool:
        """Handles Team Edit screen. Returns True if loop should continue immediately."""
        if self.rebuild_team_every_run and not self._team_prepared_for_run:
            self.rebuild_team_from_box(w, h, meta)
            return True
        c_match = self.vision.find_template(screen, "button_confirm_formation")
        if c_match:
            self.adb.tap(c_match[0], c_match[1], delay_after=0.6)
        else:
            self.adb.tap(int(w * 0.88), int(h * 0.88), delay_after=0.6)
        self.wait_check(0.5)
        return False

    def _handle_results_screen(
        self,
        screen: np.ndarray,
        w: int,
        h: int,
        meta: dict[str, Any],
        run_just_completed: bool,
    ) -> bool:
        """Handles Results screen. Returns True if target runs reached and loop should break."""
        if (
            run_just_completed
            and self.runs_target is not None
            and self.runs_completed >= self.runs_target
        ):
            self.log(f"Target of {self.runs_completed} runs reached!")
            self.dismiss_results_and_popups(w, h, meta, prefer_again=False, screen=screen)
            self.stop()
            return True

        prefer_again = self.use_attempt_again and (
            self.runs_target is None or self.runs_completed < self.runs_target
        )
        self.dismiss_results_and_popups(w, h, meta, prefer_again=prefer_again, screen=screen)
        self.wait_check(0.5)
        return False

    def _handle_unknown_state(
        self,
        screen: np.ndarray,
        w: int,
        h: int,
        meta: dict[str, Any],
        in_run: bool,
        unknown_counter: int,
    ) -> int:
        unknown_counter += 1
        if "ok_button" in meta:
            self.log("Detected confirmation/limit popup: tapping OK...")
            self.adb.tap(*meta["ok_button"], delay_after=1.5)
        elif self.target_stage in (
            "area_39_3",
            "area_35_1",
        ) and self.handle_quest_navigation(screen, w, h, meta):
            unknown_counter = 0
            self.wait_check(2.0)
        elif in_run:
            # Do not tap blindly during in-run transitions/animations; Auto Map & Auto Battle handle progression
            pass
        elif unknown_counter % 5 == 0:
            self.log("Advancing stage selection...")
            self.adb.tap(int(w * 0.50), int(h * 0.55), delay_after=0.8)
        return unknown_counter

    def run(self) -> None:
        """Main Link Level farm loop."""
        self.is_running = True
        self.runs_completed = 0
        self._log_run_start()

        unknown_counter = 0
        in_run = False
        battle_seen = False
        loop_delay = self.config.get("bot", {}).get("loop_delay", 0.4)

        while not self._stop_event.is_set() and (
            self.runs_target is None or self.runs_completed < self.runs_target
        ):
            self._pause_event.wait()

            try:
                screen = self.adb.screencap()
            except Exception as e:
                self.log(f"⚠️ Screencap error: {e!s}")
                self.wait_check(0.5)
                continue

            h, w = screen.shape[:2]
            state, meta = self.detector.detect(
                screen,
                expected_states=(
                    GameState.MAP_SCREEN,
                    GameState.BATTLE_SCREEN,
                    GameState.RESULTS_SCREEN,
                    GameState.TEAM_CONFIRM,
                    GameState.STAGE_SELECT,
                    GameState.FRIEND_SELECT,
                    GameState.KO_SCREEN,
                ),
                prev_state=self.current_state,
            )
            self.current_state = state

            if state == GameState.HOME_SCREEN:
                unknown_counter = 0
                self.log("🏠 Home Screen detected: tapping START/Events...")
                if "start_button" in meta:
                    self.adb.tap(*meta["start_button"], delay_after=2.0)
                else:
                    self.adb.tap(int(w * 0.50), int(h * 0.65), delay_after=2.0)
                self.wait_check(1.5)
            elif state == GameState.MODE_SELECT:
                unknown_counter = 0
                self._handle_mode_select(screen, w, h, meta)
            elif state == GameState.EVENT_SELECT:
                unknown_counter = 0
                if in_run and battle_seen:
                    self._record_completed_run()
                    in_run = False
                    battle_seen = False
                flow = self._handle_event_select(screen, w, h, meta)
                if flow == "continue":
                    continue
                if flow == "break":
                    break
            elif state == GameState.QUEST_SELECT:
                unknown_counter = 0
                if in_run and battle_seen:
                    self._record_completed_run()
                    in_run = False
                    battle_seen = False
                self.handle_quest_navigation(screen, w, h, meta)
                self.wait_check(0.6)
            elif state == GameState.STAGE_SELECT:
                unknown_counter = 0
                if in_run and battle_seen:
                    self._record_completed_run()
                    in_run = False
                    battle_seen = False
                if self.runs_target is not None and self.runs_completed >= self.runs_target:
                    self.log(f"Target of {self.runs_completed} runs reached!")
                    break
                self.handle_stage_selection(screen, w, h, meta)
                self.wait_check(0.5)
            elif state == GameState.FRIEND_SELECT:
                unknown_counter = 0
                self.handle_friend_select(w, h, meta)
                self.wait_check(0.5)
            elif state == GameState.TEAM_CONFIRM:
                unknown_counter = 0
                if not self._handle_team_confirm(screen, w, h, meta):
                    continue
                in_run = True
                battle_seen = False
            elif state == GameState.TEAM_EDIT:
                unknown_counter = 0
                if self._handle_team_edit(screen, w, h, meta):
                    continue
            elif state == GameState.STAMINA_EMPTY:
                unknown_counter = 0
                if not self.handle_stamina_refill(w, h, meta):
                    self.stop()
                    break
                self.wait_check(0.5)
            elif state == GameState.MAP_SCREEN:
                unknown_counter = 0
                in_run = True
                battle_seen = True
                self.handle_map(w, h, meta, screen=screen)
                self.wait_check(0.5)
            elif state == GameState.BATTLE_SCREEN:
                unknown_counter = 0
                in_run = True
                battle_seen = True
                self.handle_battle(w, h, meta, screen=screen)
                self.wait_check(0.5)
            elif state == GameState.KO_SCREEN:
                unknown_counter = 0
                battle_seen = True
                self.adb.tap(int(w * 0.50), int(h * 0.50), delay_after=0.4)
            elif state == GameState.RESULTS_SCREEN:
                unknown_counter = 0
                run_just_completed = in_run and battle_seen
                if run_just_completed:
                    self._record_completed_run()
                    in_run = False
                    battle_seen = False
                if self._handle_results_screen(screen, w, h, meta, run_just_completed):
                    break
            elif state == GameState.FRIEND_REQUEST:
                unknown_counter = 0
                self.dismiss_results_and_popups(w, h, meta, prefer_again=False, screen=screen)
                if in_run and battle_seen:
                    self._record_completed_run()
                    in_run = False
                    battle_seen = False
                self.wait_check(0.5)
            elif state == GameState.GAME_OVER:
                self.log("Unexpected Game Over! Stopping.")
                self.adb.tap(int(w * 0.35), int(h * 0.60), delay_after=1.0)
                self.stop()
                break
            else:
                unknown_counter = self._handle_unknown_state(
                    screen, w, h, meta, in_run, unknown_counter
                )

            self.wait_check(loop_delay)

        self.is_running = False
        self.log(f"Link Level farming finished: {self.runs_completed} runs executed.")
