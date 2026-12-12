from __future__ import annotations

import logging
import threading
import time
from typing import TYPE_CHECKING, Any, cast

import numpy as np

from dokkan_scouter.automation.stamina_meat import (
    AGED_MEAT_STA_VALUES,
    AgedMeatPlanner,
    inspect_restore_sta_screen,
    parse_confirm_sta_requirements,
)
from dokkan_scouter.automation.vision import VisionProtocol, screen_finders
from dokkan_scouter.automation.vision.game_state import GameState, StateDetector

if TYPE_CHECKING:
    from collections.abc import Callable

    from dokkan_scouter.integrations.adb_client import ADBProtocol


class BaseTask:
    """Base class for all Dokkan Battle automation tasks."""

    def __init__(
        self,
        adb: ADBProtocol,
        vision: VisionProtocol,
        config: dict[str, Any],
        on_status: Callable[[str], None] | None = None,
        on_run_complete: Callable[[int, int], None] | None = None,
        use_meat: bool | None = None,
    ) -> None:
        self.adb = adb
        self.vision = vision
        self.config = config
        self.detector = StateDetector(vision)
        on_status_cb: Callable[[str], None] = on_status or (lambda _msg: None)
        on_complete_cb: Callable[[int, int], None] = on_run_complete or (lambda _curr, _tot: None)
        self.on_status = on_status_cb
        self.on_run_complete = on_complete_cb
        self.use_meat: bool | None = use_meat
        self.meat_planner = AgedMeatPlanner()

        self._stop_event = threading.Event()
        self._pause_event = threading.Event()
        self._pause_event.set()  # Unpaused by default

        self.runs_completed = 0
        self.runs_target = 0
        self.current_state = GameState.UNKNOWN
        self.is_running = False
        self._last_auto_map_tap_ts = 0.0
        self._last_auto_battle_tap_ts = 0.0
        self._auto_toggle_cooldown_s = 3.0
        self._last_sta_required: int | None = None
        self._last_sta_current: int | None = None
        self._last_sta_max: int | None = None

    @property
    def last_sta_required(self) -> int | None:
        return self._last_sta_required

    @last_sta_required.setter
    def last_sta_required(self, value: int | None) -> None:
        self._last_sta_required = value

    @property
    def last_sta_current(self) -> int | None:
        return self._last_sta_current

    @property
    def last_sta_max(self) -> int | None:
        return self._last_sta_max

    def record_stage_sta_from_row(
        self, screen: np.ndarray, row_y: int, screen_w: int, screen_h: int
    ) -> None:
        self._record_stage_sta_from_row(screen, row_y, screen_w, screen_h)

    def _record_stage_sta_from_row(
        self, screen: np.ndarray, row_y: int, screen_w: int, screen_h: int
    ) -> None:
        """Reads STA cost from the selected difficulty banner (avoiding double-counting when Boost is already ON)."""
        if not np.any(screen):
            return
        try:
            import re

            from dokkan_scouter.automation.vision import get_shared_ocr

            y1 = max(0, row_y - int(screen_h * 0.025))
            y2 = min(screen_h, row_y + int(screen_h * 0.025))
            x1 = int(screen_w * 0.65)
            strip = screen[y1:y2, x1:]
            ocr_engine = get_shared_ocr()
            if ocr_engine is None:
                return
            res: Any
            res, _ = ocr_engine(strip)
            ocr_items: list[Any] = cast("list[Any]", res) if isinstance(res, list) else []
            text_parts: list[str] = []
            for item in ocr_items:
                if isinstance(item, (list, tuple)):
                    item_seq = cast("list[Any] | tuple[Any, ...]", item)
                    if len(item_seq) >= 2:
                        text_parts.append(str(item_seq[1]))
            texts = " ".join(text_parts)
            m = re.search(r"(?:STA\s*)?(\d{1,3})", texts, re.IGNORECASE)
            if m:
                cost = int(m.group(1))
                had_boost_off = bool(self.vision.find_template(screen, "button_boost_off"))
                # Banner in `screen` showed unboosted cost only when button_boost_off was visible;
                # if Boost was already ON, banner already includes the 2x multiplier.
                if had_boost_off and getattr(self, "use_boost", None) is True:
                    cost *= 2
                elif not had_boost_off and getattr(self, "use_boost", None) is False:
                    cost = max(1, cost // 2)
                if 5 <= cost <= 200:
                    self._last_sta_required = cost
        except Exception as exc:
            logging.getLogger(__name__).debug("Failed to parse stamina requirement: %s", exc)

    def log(self, message: str) -> None:
        """Emits a log message to the registered callback."""
        self.on_status(message)

    def stop(self) -> None:
        """Requests the task loop to terminate."""
        self._stop_event.set()
        self._pause_event.set()
        self.is_running = False
        self.log("Task stop requested...")

    def pause(self) -> None:
        """Pauses the task loop."""
        self._pause_event.clear()
        self.log("Task paused.")

    def resume(self) -> None:
        """Resumes the task loop."""
        self._pause_event.set()
        self.log("Task resumed.")

    def is_stopped(self) -> bool:
        """Returns True if the task has been asked to stop."""
        return self._stop_event.is_set()

    def run(self) -> None:
        """Main task loop to be overridden by subclasses."""
        raise NotImplementedError

    def wait_check(self, seconds: float) -> None:
        """Waits for specified duration while periodically checking stop and pause events."""
        start = time.time()
        while time.time() - start < seconds:
            if self._stop_event.is_set():
                return
            self._pause_event.wait()
            time.sleep(0.1)

    def handle_friend_select(
        self, screen_w: int, screen_h: int, meta: dict[str, Any] | None = None
    ) -> None:
        """
        When landing on FRIEND_SELECT, selects the first card available
        to proceed immediately to TEAM_CONFIRM.
        """
        mode = self.config.get("farming", {}).get("friend_selection_mode", "reset_on_confirm")
        if mode == "refresh" and meta and "friend_refresh_button" in meta:
            x, y = meta["friend_refresh_button"]
            self.log(f"Auto-assigning Friend supporter via Refresh button ({x}, {y})...")
            self.adb.tap(x, y, delay_after=0.8)
            return

        # Pick first card in Friend Select list (~50% X, ~32% Y)
        first_card_x = int(screen_w * 0.50)
        first_card_y = int(screen_h * 0.32)
        self.log(
            f"Selecting first supporter card in Friend Select list ({first_card_x}, {first_card_y})..."
        )
        self.adb.tap(first_card_x, first_card_y, delay_after=0.8)

    def handle_team_confirm_friend_reset(
        self,
        screen_w: int,
        screen_h: int,
        meta: dict[str, Any] | None = None,
        screen: np.ndarray | None = None,
    ) -> None:
        """
        In the screen before start (TEAM_CONFIRM), taps the friend reset button
        to auto-assign a friend supporter directly from the game.
        """
        refresh_coord = None
        if meta and "friend_refresh_button" in meta:
            refresh_coord = meta["friend_refresh_button"]
        elif screen is not None:
            match = self.vision.find_template(screen, "button_friend_refresh", threshold=0.80)
            if match:
                refresh_coord = (match[0], match[1])

        if refresh_coord:
            rx, ry = refresh_coord
            self.log(f"Friend reset: tapping auto-assign supporter on TEAM_CONFIRM ({rx}, {ry})...")
            self.adb.tap(rx, ry, delay_after=0.8)
        else:
            # Fallback coordinate for friend reset button on TEAM_CONFIRM (~85% X, ~58.5% Y)
            rx = int(screen_w * 0.85)
            ry = int(screen_h * 0.585)
            self.log(f"Friend reset: tapping auto-assign supporter on TEAM_CONFIRM ({rx}, {ry})...")
            self.adb.tap(rx, ry, delay_after=0.8)

    def handle_boost_toggle(self, screen: np.ndarray, w: int, h: int, meta: dict[str, Any]) -> None:
        """Controls the Boost feature according to self.use_boost flag and handles 0/3 depletion."""
        if getattr(self, "use_boost", None) is None:
            return

        boost_off_coord = meta.get("boost_off") or self.vision.find_template(
            screen, "button_boost_off"
        )
        had_modal_ok = "ok_button" in meta
        had_cancel = "cancel_button" in meta

        if self.use_boost:
            if boost_off_coord:
                boost_btn_x, boost_btn_y = boost_off_coord[0], boost_off_coord[1]
                self.log("🚀 Boost flag enabled: activating Boost (tapping BOOST OFF)...")
                self.adb.tap(boost_btn_x, boost_btn_y, delay_after=0.5)
                # Check if 0/3 charges depleted popup dialog appears
                try:
                    chk_screen = self.adb.screencap()
                    ok_match = screen_finders.find_ok_button(self.vision, chk_screen)
                    # Depletion modal only appeared if:
                    # 1) There was no OK button previously (e.g. stage select) and now an OK button appeared
                    # 2) Or there was a cancel button previously (e.g. Attempt Again modal) and now the cancel button is gone
                    depleted = False
                    if ok_match:
                        if not had_modal_ok:
                            depleted = True
                        elif had_cancel:
                            cancel_match = self.vision.find_template(chk_screen, "button_cancel")
                            if not cancel_match:
                                depleted = True

                    if depleted and ok_match:
                        self.log(
                            "Boost charges depleted (0/3). Popup dismissed, continuing farming without boost."
                        )
                        self.adb.tap(ok_match[0], ok_match[1], delay_after=0.5)
                        self.use_boost = False
                except Exception as exc:
                    logging.getLogger(__name__).debug(
                        "Failed to dismiss boost depleted dialog: %s", exc
                    )
            else:
                self.log("Boost already active.")
        elif not boost_off_coord:
            # Only tap to disable if we are on a screen known to contain a boost button (STAGE_SELECT or modal)
            is_stage_or_modal = (
                "diff_super" in meta or "diff_z_hard" in meta or "diff_super2" in meta or had_cancel
            )
            if is_stage_or_modal:
                boost_btn_x = int(w * 0.64)
                boost_btn_y = int(h * 0.777)
                self.log("Boost flag disabled: turning Boost OFF if active...")
                self.adb.tap(boost_btn_x, boost_btn_y, delay_after=0.4)
        else:
            self.log("Boost already OFF.")

    def tap_friend_first(
        self, screen_w: int, screen_h: int, meta: dict[str, Any] | None = None
    ) -> None:
        """Backwards-compatible alias for handle_friend_select."""
        self.handle_friend_select(screen_w, screen_h, meta)

    def tap_start_team(self, screen_w: int, screen_h: int, meta: dict[str, Any]) -> None:
        """Taps the START button on the team preview screen."""
        if "start_button" in meta:
            x, y = meta["start_button"]
        else:
            # Fallback coordinate for START button: bottom right (~75% X, ~88% Y)
            x, y = int(screen_w * 0.75), int(screen_h * 0.88)
        self.log(f"Starting mission (START at {x}, {y})...")
        self.adb.tap(x, y, delay_after=0.4)

    def dismiss_results_and_popups(
        self,
        screen_w: int,
        screen_h: int,
        meta: dict[str, Any],
        prefer_again: bool = False,
        screen: np.ndarray | None = None,
    ) -> None:
        """
        Taps to dismiss result screens, rank up, rewards, or OK popups.
        If prefer_again is True and 'Attempt Again' button is available on final results screen,
        taps 'Attempt Again' to restart the stage directly via team management.
        """
        if "dont_send_button" in meta:
            x, y = meta["dont_send_button"]
            self.log(f"Declining friend request at ({x}, {y})...")
            self.adb.tap(x, y, delay_after=0.4)
            return

        if "close_button" in meta:
            x, y = meta["close_button"]
            self.log(f"Tapped Close at ({x}, {y})...")
            self.adb.tap(x, y, delay_after=0.4)
            return

        if screen is None:
            screen = self.adb.screencap()

        # If a modal confirmation dialog is open (e.g. 'Please Confirm' STA dialog after tapping Attempt Again),
        # prioritize confirming the modal dialog instead of looking for Attempt Again in the background!
        is_modal_confirm = "ok_button" in meta and (
            "cancel_button" in meta or (0.40 <= meta["ok_button"][1] / screen_h <= 0.75)
        )
        if is_modal_confirm:
            if getattr(self, "use_boost", None) is not None:
                before_boost_off = meta.get("boost_off") or self.vision.find_template(
                    screen, "button_boost_off"
                )
                self.handle_boost_toggle(screen, screen_w, screen_h, meta)
                toggled_boost = (bool(before_boost_off) and self.use_boost is True) or (
                    not before_boost_off and self.use_boost is False
                )
                if toggled_boost:
                    screen = self.adb.screencap()
            if self.get_stamina_refill_mode() == "meat":
                req_sta, cur_sta, max_sta = parse_confirm_sta_requirements(screen)
                if req_sta is not None:
                    self._last_sta_required = req_sta
                if cur_sta is not None:
                    self._last_sta_current = cur_sta
                if max_sta is not None:
                    self._last_sta_max = max_sta
            x, y = meta["ok_button"]
            self.log(f"Tapped OK at ({x}, {y})...")
            self.adb.tap(x, y, delay_after=0.5)
            return

        # Check for 'Attempt Again' on results screen if requested
        if prefer_again:
            again_pos = meta.get(
                "attempt_again_button"
            ) or screen_finders.find_attempt_again_button(self.vision, screen)
            if again_pos:
                self.log(
                    f"🔄 'Attempt Again' detected at ({again_pos[0]}, {again_pos[1]}): restarting stage directly via team management..."
                )
                self.adb.tap(again_pos[0], again_pos[1], delay_after=0.5)
                return
            # Guard: if bottom OK is right-shifted (side-by-side with Attempt Again), never tap OK
            if "ok_button" in meta:
                ok_x, ok_y = meta["ok_button"]
                if (ok_y / screen_h) > 0.75 and (ok_x / screen_w) > 0.55:
                    fallback_again = (int(screen_w * 0.28), ok_y)
                    self.log(
                        f"🔄 'Attempt Again' detected at ({fallback_again[0]}, {fallback_again[1]}): restarting stage directly via team management..."
                    )
                    self.adb.tap(fallback_again[0], fallback_again[1], delay_after=0.5)
                    return

        if "ok_button" in meta:
            x, y = meta["ok_button"]
            self.log(f"Tapped OK at ({x}, {y})...")
            self.adb.tap_burst(
                [(int(screen_w * 0.50), int(screen_h * 0.50)), (x, y)], interval_ms=80
            )
        else:
            # Tap center to skip counting animations, then tap OK button (50% X, 85% Y)
            ok_x = int(screen_w * 0.50)
            ok_y = int(screen_h * 0.85)
            self.log(f"Advancing results: skip tap and OK press at ({ok_x}, {ok_y})...")
            self.adb.tap_burst([(ok_x, int(screen_h * 0.50)), (ok_x, ok_y)], interval_ms=80)

    def get_stamina_refill_mode(self) -> str:
        """Returns effective stamina refill mode ('meat' or 'none'), honoring the explicit meat flag."""
        if self.use_meat is True:
            return "meat"
        if self.use_meat is False:
            return "none"
        return str(self.config.get("farming", {}).get("stamina_refill_mode", "none")).lower()

    def _consume_meat_from_inspection(self, inspection: Any, cancel_pos: tuple[int, int]) -> bool:
        """Selects Aged Meat (S/M/L) homogeneously from a single-list modal and confirms OK."""
        runs_remaining = (
            max(1, self.runs_target - self.runs_completed)
            if getattr(self, "runs_target", None)
            else None
        )
        cur_sta = (
            inspection.current_sta if inspection.current_sta is not None else self._last_sta_current
        )
        max_sta = inspection.max_sta if inspection.max_sta is not None else self._last_sta_max
        needed_sta = inspection.needed_sta
        if (
            needed_sta is None
            and self._last_sta_required is not None
            and cur_sta is not None
            and self._last_sta_required > cur_sta
        ):
            needed_sta = self._last_sta_required - cur_sta

        plan = self.meat_planner.choose_refill_plan(
            counts=inspection.counts,
            needed_sta=needed_sta,
            runs_remaining=runs_remaining,
            available_sizes=list(inspection.items.keys()),
            current_sta=cur_sta,
            max_sta=max_sta,
        )
        if not plan:
            self.log(
                "Out of Aged Meat! Cancelled dialog to prevent Dragon Stone usage. Stopping bot."
            )
            self.adb.tap(*cancel_pos, delay_after=0.5)
            return False

        plan_desc = ", ".join(f"{sz}(+{AGED_MEAT_STA_VALUES[sz]})" for sz in plan)
        self.log(
            f"🥩 Homogeneous Aged Meat refill: {plan_desc} [Session used -> S:{self.meat_planner.session_used['S'] + plan.count('S')}, M:{self.meat_planner.session_used['M'] + plan.count('M')}, L:{self.meat_planner.session_used['L'] + plan.count('L')}]"
        )
        for sz in plan:
            item = inspection.items[sz]
            self.adb.tap(item.tap_coords[0], item.tap_coords[1], delay_after=0.35)

        self.meat_planner.record_usage(plan)
        conf_screen = self.adb.screencap()
        ok_match = inspection.ok_button or screen_finders.find_ok_button(self.vision, conf_screen)
        if ok_match:
            self.adb.tap(ok_match[0], ok_match[1], delay_after=0.6)
            return True

        self.adb.tap(*cancel_pos, delay_after=0.5)
        return False

    def handle_stamina_refill(self, screen_w: int, screen_h: int, meta: dict[str, Any]) -> bool:
        """
        Handles stamina empty screens cleanly across Dokkan's Restore STA flow:
        1. 'choice': 'Restore STA with Dragon Stone' vs 'Restore STA with Item' -> taps Item 'Select'.
        2. 'select_item': 'Select STA-Restoring Item' (S/M/L icons & counts) -> chooses homogeneously.
        3. 'confirm_item': 'Restore STA' with selected meat, 'Change', '-/+', 'STA After Restoration'
           -> enforces zero overflow (`after_sta <= max_sta`) before tapping OK.
        4. 'list': legacy single-list Aged Meat modal.
        NEVER uses Dragon Stones.
        """
        mode = self.get_stamina_refill_mode()
        default_cancel = (int(screen_w * 0.30), int(screen_h * 0.60))
        cancel_pos = meta.get("cancel_button") or default_cancel

        if mode != "meat":
            self.log("Stamina depleted! Refill mode is disabled. Stopping bot.")
            self.adb.tap(*cancel_pos, delay_after=0.5)
            return False

        self.log("Stamina depleted: using Aged Meat...")
        runs_remaining = (
            max(1, self.runs_target - self.runs_completed)
            if getattr(self, "runs_target", None)
            else None
        )
        checked_item_stocks = False
        chosen_size: str | None = None
        pending_usage: tuple[str, int, int] | None = None
        confirmed_use = False
        usage_recorded = False

        def _commit_pending_usage() -> None:
            nonlocal usage_recorded
            if usage_recorded or pending_usage is None:
                return
            p_sz, p_qty, p_val = pending_usage
            self.meat_planner.record_usage([p_sz] * p_qty)
            self.log(
                f"🥩 Homogeneous Aged Meat refill: {f'{p_qty}x {p_sz}(+{p_qty * p_val} STA)'} [Session used -> S:{self.meat_planner.session_used['S']}, M:{self.meat_planner.session_used['M']}, L:{self.meat_planner.session_used['L']}]"
            )
            usage_recorded = True

        for _step in range(20):
            screen = self.adb.screencap()
            insp = inspect_restore_sta_screen(screen, self.vision)

            if insp.cancel_button:
                cancel_pos = insp.cancel_button

            if insp.current_sta is not None:
                self._last_sta_current = insp.current_sta
            if insp.max_sta is not None:
                self._last_sta_max = insp.max_sta

            cur_sta = insp.current_sta if insp.current_sta is not None else self._last_sta_current
            max_sta = insp.max_sta if insp.max_sta is not None else self._last_sta_max
            needed_sta = insp.needed_sta
            if (
                needed_sta is None
                and self._last_sta_required is not None
                and cur_sta is not None
                and self._last_sta_required > cur_sta
            ):
                needed_sta = self._last_sta_required - cur_sta

            # Screen 5: "STA has been restored." final acknowledgment popup
            if insp.modal_kind == "restored":
                _commit_pending_usage()
                if insp.ok_button:
                    self.adb.tap(insp.ok_button[0], insp.ok_button[1], delay_after=0.8)
                return True

            # Screen 4: "Use item(s) to restore STA?" confirmation dialog after Confirm Item OK
            if insp.modal_kind == "confirm_use":
                if insp.after_sta is not None and max_sta is not None and insp.after_sta > max_sta:
                    self.adb.tap(*cancel_pos, delay_after=0.5)
                    pending_usage = None
                    meta = {}
                    continue
                ok_btn = insp.ok_button or meta.get("ok_button")
                if ok_btn:
                    _commit_pending_usage()
                    confirmed_use = True
                    self.adb.tap(ok_btn[0], ok_btn[1], delay_after=0.9)
                    meta = {}
                    continue
                self.adb.tap(*cancel_pos, delay_after=0.5)
                return False

            if confirmed_use and insp.modal_kind == "unknown":
                return True

            # Screen 1: "Restore STA" choice (Dragon Stone vs Item)
            if insp.modal_kind == "choice" or (
                insp.modal_kind == "unknown"
                and (meta.get("meat_button") or insp.generic_meat_button)
            ):
                if (
                    cur_sta is not None
                    and max_sta is not None
                    and (max_sta - cur_sta) < AGED_MEAT_STA_VALUES["S"]
                ):
                    self.log(
                        "⚠️ Skipping Aged Meat refill: any item would exceed max STA (no extra allowed). Stopping bot."
                    )
                    self.adb.tap(*cancel_pos, delay_after=0.5)
                    return False

                meat_select = insp.generic_meat_button
                if meat_select is None and meta.get("meat_button"):
                    mb = meta["meat_button"]
                    meat_select = (
                        int(screen_w * 0.785),
                        min(int(screen_h * 0.65), mb[1] + int(screen_h * 0.056)),
                    )
                if not meat_select:
                    self.log(
                        "Out of Aged Meat! Cancelled dialog to prevent Dragon Stone usage. Stopping bot."
                    )
                    self.adb.tap(*cancel_pos, delay_after=0.5)
                    return False

                self.adb.tap(meat_select[0], meat_select[1], delay_after=0.7)
                meta = {}
                continue

            # Screen 3: "Select STA-Restoring Item" (S / M / L icons & ×counts)
            if insp.modal_kind == "select_item":
                chosen = self.meat_planner.choose_next_size(
                    counts=insp.counts,
                    needed_sta=needed_sta,
                    runs_remaining=runs_remaining,
                    available_sizes=list(insp.items.keys()),
                    current_sta=cur_sta,
                    max_sta=max_sta,
                )
                if not chosen or chosen not in insp.items:
                    self.log(
                        "Out of Aged Meat! Cancelled dialog to prevent Dragon Stone usage. Stopping bot."
                    )
                    exit_btn = insp.back_button or cancel_pos
                    self.adb.tap(exit_btn[0], exit_btn[1], delay_after=0.5)
                    return False

                chosen_size = chosen
                checked_item_stocks = True
                tap_xy = insp.items[chosen].tap_coords
                self.adb.tap(tap_xy[0], tap_xy[1], delay_after=0.45)

                # In Dokkan, tapping an S/M/L icon moves the green checkmark onto it;
                # tapping the modal's green back button ('<<<') confirms and returns to Screen 2.
                chk_screen = self.adb.screencap()
                if self.vision.find_template(chk_screen, "header_select_sta_item"):
                    back_btn = insp.back_button or (int(screen_w * 0.142), int(screen_h * 0.705))
                    self.adb.tap(back_btn[0], back_btn[1], delay_after=0.7)

                meta = {}
                continue

            # Screen 2: "Restore STA" item confirmation (- / + / Change / STA After Restoration)
            if insp.modal_kind == "confirm_item":
                sel_sz = insp.selected_size or chosen_size
                if not sel_sz:
                    self.adb.tap(*cancel_pos, delay_after=0.5)
                    return False

                # First inspect all 3 S/M/L stocks via 'Change' so consumption is truly homogeneous
                if not checked_item_stocks and insp.change_button:
                    self.adb.tap(insp.change_button[0], insp.change_button[1], delay_after=0.7)
                    meta = {}
                    continue

                item_val = AGED_MEAT_STA_VALUES[sel_sz]
                if cur_sta is not None and max_sta is not None and (cur_sta + item_val) > max_sta:
                    # Selected item exceeds max_sta even at qty=1 -> switch via Change or abort
                    if insp.change_button:
                        self.meat_planner.mark_exhausted(sel_sz)
                        checked_item_stocks = True
                        self.adb.tap(insp.change_button[0], insp.change_button[1], delay_after=0.7)
                        meta = {}
                        continue
                    self.log(
                        "⚠️ Skipping Aged Meat refill: any item would exceed max STA (no extra allowed). Stopping bot."
                    )
                    self.adb.tap(*cancel_pos, delay_after=0.5)
                    return False

                owned_cnt = insp.items[sel_sz].owned_count if sel_sz in insp.items else None
                target_qty = self.meat_planner.compute_safe_quantity(
                    sel_sz,
                    current_sta=cur_sta,
                    max_sta=max_sta,
                    needed_sta=needed_sta,
                    owned_count=owned_cnt,
                )
                if target_qty <= 0:
                    self.log(
                        "⚠️ Skipping Aged Meat refill: any item would exceed max STA (no extra allowed). Stopping bot."
                    )
                    self.adb.tap(*cancel_pos, delay_after=0.5)
                    return False

                cur_qty = insp.qty_to_use
                if cur_qty is None and insp.after_sta is not None and cur_sta is not None:
                    diff = insp.after_sta - cur_sta
                    est = round(diff / item_val) if diff > 0 else 0
                    if 1 <= est <= 99 and abs(diff - est * item_val) <= 2:
                        cur_qty = est

                if cur_qty is None:
                    self.wait_check(0.35)
                    meta = {}
                    continue

                # Adjust - / + buttons until current quantity strictly matches exact target_qty
                if cur_qty != target_qty:
                    btn = insp.minus_button if cur_qty > target_qty else insp.plus_button
                    steps_needed = min(20, abs(cur_qty - target_qty))
                    if btn:
                        for _ in range(steps_needed):
                            self.adb.tap(btn[0], btn[1], delay_after=0.08)
                        self.wait_check(0.35)
                        # Re-inspect after adjusting count before confirming OK
                        meta = {}
                        continue

                # Strict final zero-overflow check on STA After Restoration before pressing OK
                if insp.after_sta is not None and max_sta is not None and insp.after_sta > max_sta:
                    if insp.minus_button and cur_qty > 1:
                        self.adb.tap(insp.minus_button[0], insp.minus_button[1], delay_after=0.3)
                        meta = {}
                        continue
                    self.log(
                        "⚠️ Skipping Aged Meat refill: any item would exceed max STA (no extra allowed). Stopping bot."
                    )
                    self.adb.tap(*cancel_pos, delay_after=0.5)
                    return False

                ok_btn = insp.ok_button or meta.get("ok_button")
                if ok_btn:
                    pending_usage = (sel_sz, cur_qty, item_val)
                    self.adb.tap(ok_btn[0], ok_btn[1], delay_after=0.8)
                    meta = {}
                    continue

                self.adb.tap(*cancel_pos, delay_after=0.5)
                return False

            # Legacy single-list layout
            if insp.modal_kind == "list" and insp.items:
                return self._consume_meat_from_inspection(insp, cancel_pos)

            # Unknown / no Aged Meat detected -> Cancel safely, NEVER touch Dragon Stones
            self.log(
                "Out of Aged Meat! Cancelled dialog to prevent Dragon Stone usage. Stopping bot."
            )
            self.adb.tap(*cancel_pos, delay_after=0.5)
            return False

        self.log("Out of Aged Meat! Cancelled dialog to prevent Dragon Stone usage. Stopping bot.")
        self.adb.tap(*cancel_pos, delay_after=0.5)
        return False

    def ensure_stage_auto_controls(self, screen: np.ndarray) -> bool:
        """
        Always verifies that Auto Map and Auto Battle are active whenever they appear in stage.
        If either appears and is currently OFF (grey), taps it to activate, with a short
        cooldown to prevent double-toggling while the UI updates during animations.
        Returns True if an inactive auto toggle was pressed, False otherwise.
        """
        now = time.monotonic()

        if now - self._last_auto_map_tap_ts >= self._auto_toggle_cooldown_s:
            map_off = screen_finders.find_auto_map_off(self.vision, screen)
            if map_off:
                self.log(f"🗺️ Auto Map is inactive: turning ON at ({map_off[0]}, {map_off[1]})...")
                self.adb.tap(map_off[0], map_off[1], delay_after=0.3)
                self._last_auto_map_tap_ts = time.monotonic()
                return True

        if now - self._last_auto_battle_tap_ts >= self._auto_toggle_cooldown_s:
            battle_off = screen_finders.find_auto_battle_off(self.vision, screen)
            if battle_off:
                self.log(
                    f"⚔️ Auto Battle is inactive: turning ON at ({battle_off[0]}, {battle_off[1]})..."
                )
                self.adb.tap(battle_off[0], battle_off[1], delay_after=0.3)
                self._last_auto_battle_tap_ts = time.monotonic()
                return True

        return False

    def handle_battle(
        self,
        screen_w: int,
        screen_h: int,
        meta: dict[str, Any],
        screen: np.ndarray | None = None,
    ) -> None:
        """Ensures Auto-Battle and Auto-Map are enabled; does not touch screen while auto is active."""
        if "back_green_button" in meta:
            # If a character details sheet was opened, tap the green 3-arrows button at bottom left to close it
            self.adb.tap(*meta["back_green_button"], delay_after=0.4)
            return

        if screen is None:
            screen = self.adb.screencap()
        if self.ensure_stage_auto_controls(screen):
            return

        # Only tap manually if auto controls are not present (e.g. first time clearing a stage)
        if not screen_finders.has_auto_controls(self.vision, screen):
            self.log("ℹ️ Auto controls not present on screen: proceeding with manual advance...")
            self.adb.tap(int(screen_w * 0.50), int(screen_h * 0.52), delay_after=0.5)

    def handle_map(
        self,
        screen_w: int,
        screen_h: int,
        _meta: dict[str, Any],
        screen: np.ndarray | None = None,
    ) -> None:
        """Ensures Auto-Map and Auto-Battle are enabled; does not touch screen while Auto Map is active."""
        if screen is None:
            screen = self.adb.screencap()
        if self.ensure_stage_auto_controls(screen):
            return

        # Only tap center dice if auto controls are NOT present on screen (e.g. first time clear)
        if not screen_finders.has_auto_controls(self.vision, screen):
            self.adb.tap(int(screen_w * 0.50), int(screen_h * 0.80), delay_after=0.6)

    def navigate_to_zbattle_list(self, max_steps: int = 15) -> bool:
        """
        Universally navigates to the Z-Battle event list screen from any game screen:
        1. If already on Z_BATTLE_LIST -> done!
        2. If on EVENT_SELECT -> taps Z-Battle tab.
        3. If on MODE_SELECT -> taps Event button.
        4. If on HOME_SCREEN -> taps START button.
        5. If on TITLE_SCREEN -> taps to start.
        6. If on RESULTS_SCREEN -> taps to skip and confirms OK.
        7. If on FRIEND_REQUEST -> rejects or dismisses friend popup.
        8. If popups (Close, OK, Cancel) -> dismisses them.
        9. Anywhere else (EZA screen, Team, Box, Shop, etc.) -> taps bottom bar HOME icon to reset to Home.
        """
        self.log("🌐 Navigating to Z-Battle event list...")

        for _step in range(1, max_steps + 1):
            if self._stop_event.is_set():
                return False

            try:
                screen = self.adb.screencap()
            except Exception as e:
                self.log(f"Screencap error during navigation: {e}")
                self.wait_check(1.5)
                continue

            h, w = screen.shape[:2]
            state, meta = self.detector.detect(
                screen,
                expected_states=(
                    GameState.Z_BATTLE_LIST,
                    GameState.EVENT_SELECT,
                    GameState.MODE_SELECT,
                    GameState.HOME_SCREEN,
                ),
                prev_state=self.current_state,
            )

            if state == GameState.Z_BATTLE_LIST:
                self.log("✅ Arrived at Z-Battle event list!")
                return True

            if state == GameState.EVENT_SELECT:
                self.log("📑 At Event Select -> selecting Z-Battle tab...")
                if "zbattle_tab" in meta:
                    self.adb.tap(*meta["zbattle_tab"], delay_after=2.0)
                else:
                    self.adb.tap(int(w * 0.83), int(h * 0.21), delay_after=2.0)

            elif state == GameState.MODE_SELECT:
                self.log("📋 At Mode Select -> tapping Event...")
                if "event_button" in meta:
                    self.adb.tap(*meta["event_button"], delay_after=2.5)
                else:
                    self.adb.tap(int(w * 0.50), int(h * 0.32), delay_after=2.5)

            elif state == GameState.HOME_SCREEN:
                self.log("🏠 At Home Screen -> tapping START...")
                if "start_button" in meta:
                    self.adb.tap(*meta["start_button"], delay_after=2.0)
                else:
                    self.adb.tap(int(w * 0.50), int(h * 0.64), delay_after=2.0)

            elif state == GameState.TITLE_SCREEN:
                self.log("Tapping Title Screen to start...")
                if "touch_start" in meta:
                    self.adb.tap(*meta["touch_start"], delay_after=3.0)
                else:
                    self.adb.tap(int(w * 0.50), int(h * 0.70), delay_after=3.0)

            elif state == GameState.RESULTS_SCREEN:
                self.log("Results screen: pressed OK...")
                self.adb.tap(int(w * 0.50), int(h * 0.50), delay_after=0.3)
                if "ok_button" in meta:
                    self.adb.tap(*meta["ok_button"], delay_after=1.5)
                else:
                    self.adb.tap(int(w * 0.50), int(h * 0.85), delay_after=1.5)

            elif state == GameState.FRIEND_REQUEST:
                self.dismiss_results_and_popups(w, h, meta)

            elif "dont_send_button" in meta:
                self.log(
                    f"Declining friend request at ({meta['dont_send_button'][0]}, {meta['dont_send_button'][1]})..."
                )
                self.adb.tap(*meta["dont_send_button"], delay_after=1.5)

            elif "close_button" in meta:
                self.log("Dismissing Close popup...")
                self.adb.tap(*meta["close_button"], delay_after=1.5)

            elif "ok_button" in meta:
                self.log("Dismissing OK popup...")
                self.adb.tap(int(w * 0.50), int(h * 0.50), delay_after=0.2)
                self.adb.tap(*meta["ok_button"], delay_after=1.5)

            elif "cancel_button" in meta:
                self.log("Dismissing Cancel popup...")
                self.adb.tap(*meta["cancel_button"], delay_after=1.5)

            else:
                # Any other screen: tap bottom bar HOME button
                home_x = int(w * 0.095)
                home_y = int(h * 0.854)
                self.log(f"Resetting to HOME via bottom navigation bar ({home_x}, {home_y})...")
                self.adb.tap(home_x, home_y, delay_after=2.5)

            self.wait_check(1.0)

        self.log("⚠️ Could not reach Z-Battle event list automatically.")
        return False
