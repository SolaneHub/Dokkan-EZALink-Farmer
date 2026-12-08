"""Stateless pre-stage MAX Lv.10 link inspection and team swap helpers for LinkLevelFarmTask."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from dokkan_eza_link_farmer.automation import screen_finders as sf
from dokkan_eza_link_farmer.automation.game_state import GameState
from dokkan_eza_link_farmer.core.i18n import t

if TYPE_CHECKING:
    from dokkan_eza_link_farmer.automation.tasks.link_level_farm import LinkLevelFarmTask


def _navigate_to_team_edit(
    task: LinkLevelFarmTask,
    screen_w: int,
    screen_h: int,
    meta: dict[str, Any],
    *,
    log_start: bool = False,
) -> tuple[Any, GameState, dict[str, Any]]:
    """Ensures the game is on TEAM_EDIT if currently on TEAM_CONFIRM."""
    curr = task.adb.screencap()
    st, cur_meta = task.detector.detect(curr)
    merged_meta = cur_meta or meta or {}

    if st == GameState.TEAM_CONFIRM:
        if log_start:
            task.log(t("tasks.link.rebuilding_team_start"))
        if "team_formation_button" in merged_meta:
            task.adb.tap(*merged_meta["team_formation_button"], delay_after=2.5)
        elif "edit_team_button" in merged_meta:
            task.adb.tap(*merged_meta["edit_team_button"], delay_after=2.5)
        else:
            task.adb.tap(int(screen_w * 0.80), int(screen_h * 0.49), delay_after=2.5)
        curr = task.adb.screencap()
        st, cur_meta = task.detector.detect(curr)
        merged_meta = cur_meta or merged_meta

    return curr, st, merged_meta


def _confirm_team_formation(
    task: LinkLevelFarmTask,
    fresh_screen: Any,
    screen_w: int,
    screen_h: int,
    meta: dict[str, Any],
) -> None:
    """Taps the team formation confirm button using template, meta, or fallback coordinates."""
    confirm_match = task.vision.find_template(fresh_screen, "button_confirm_formation")
    if confirm_match:
        cx, cy = confirm_match[0], confirm_match[1]
    elif "button_confirm_formation" in meta:
        cx, cy = meta["button_confirm_formation"]
    else:
        cx, cy = (
            int(screen_w * task.box_confirm_coords[0]),
            int(screen_h * task.box_confirm_coords[1]),
        )

    task.log(t("tasks.link.confirm_char_select"))
    task.adb.tap(cx, cy, delay_after=2.5)


def open_box_filter(
    task: LinkLevelFarmTask,
    screen_w: int,
    screen_h: int,
    meta: dict[str, Any] | None = None,
) -> bool:
    """Opens the Character Box Filter / Sort modal from Team Formation screen via the yellow button in bottom right."""
    curr, _st, resolved_meta = _navigate_to_team_edit(task, screen_w, screen_h, meta or {})

    task.log(t("tasks.link.opening_box_filter"))
    yellow_btn = sf.find_yellow_sort_button(task.vision, curr)
    if yellow_btn:
        fx, fy = yellow_btn
    elif "tag_sort_released" in resolved_meta:
        fx, fy = resolved_meta["tag_sort_released"]
    else:
        fx = int(screen_w * 0.80)
        fy = int(screen_h * 0.958)
    task.adb.tap(fx, fy, delay_after=2.0)

    # Verify filter modal is open
    screen = task.adb.screencap()
    st, _ = task.detector.detect(screen)
    if st == GameState.FILTER_MODAL or sf.is_filter_dialog_open(task.vision, screen):
        return True
    # Retry tap once if needed
    task.adb.tap(fx, fy, delay_after=2.0)
    screen = task.adb.screencap()
    return sf.is_filter_dialog_open(task.vision, screen)


def set_box_link_filter(
    task: LinkLevelFarmTask,
    mode: str = "level_up_possible",
    screen_w: int | None = None,
    screen_h: int | None = None,
) -> bool:
    """
    Configures the Display Order and Link Skill Level filter in the Filter / Sort modal:
    1. Ensures Filter Modal is opened via the yellow sort button in bottom right.
    2. Verifies 'Released' is selected under Display Order (taps it if not).
    3. Swipes up to scroll down to the 'Link Skill Level' section.
    4. Verifies 'Level Up Possible' is active (and 'All at Max Level' is deactivated).
    5. Taps OK to save and close the modal.
    """
    curr_screen = task.adb.screencap()
    h, w = curr_screen.shape[:2]
    if screen_w is None:
        screen_w = int(w)
    if screen_h is None:
        screen_h = int(h)

    # 1. Ensure Filter Modal is open
    if not sf.is_filter_dialog_open(task.vision, curr_screen):
        opened = task.open_box_filter(screen_w, screen_h)
        if not opened:
            return False
        curr_screen = task.adb.screencap()

    # 2. Check Display Order 'Released' at top of dialog
    if not sf.is_filter_released_selected(task.vision, curr_screen):
        task.log(t("tasks.link.setting_display_order_released"))
        rel_x = int(screen_w * 0.46)
        rel_y = int(screen_h * 0.40)
        task.adb.tap(rel_x, rel_y, delay_after=0.8)
        curr_screen = task.adb.screencap()
    else:
        task.log(t("tasks.link.released_already_selected"))

    # 2b. Configure Card Rarity filter if UR/LR flags are requested
    if task.filter_ur or task.filter_lr:
        ur_str = "ON" if task.filter_ur else "OFF"
        lr_str = "ON" if task.filter_lr else "OFF"
        task.log(t("tasks.link.setting_rarity_filter", ur=ur_str, lr=lr_str))

        ur_is_sel = sf.is_filter_ur_selected(task.vision, curr_screen)
        if (task.filter_ur and not ur_is_sel) or (not task.filter_ur and ur_is_sel):
            ur_x, ur_y = sf.get_filter_ur_coords(task.vision, curr_screen)
            task.adb.tap(ur_x, ur_y, delay_after=0.6)
            curr_screen = task.adb.screencap()

        lr_is_sel = sf.is_filter_lr_selected(task.vision, curr_screen)
        if (task.filter_lr and not lr_is_sel) or (not task.filter_lr and lr_is_sel):
            lr_x, lr_y = sf.get_filter_lr_coords(task.vision, curr_screen)
            task.adb.tap(lr_x, lr_y, delay_after=0.6)
            curr_screen = task.adb.screencap()

    # 3. Scroll down to Link Skill Level section
    task.log(t("tasks.link.scrolling_to_link_filter"))
    task.adb.swipe(
        int(screen_w * 0.50),
        int(screen_h * 0.68),
        int(screen_w * 0.50),
        int(screen_h * 0.22),
        duration_ms=300,
    )
    task.wait_check(1.0)

    scrolled_screen = task.adb.screencap()
    status = sf.get_link_level_filter_status(task.vision, scrolled_screen)
    if not status.get("has_link_section", False):
        task.adb.swipe(
            int(screen_w * 0.50),
            int(screen_h * 0.68),
            int(screen_w * 0.50),
            int(screen_h * 0.30),
            duration_ms=250,
        )
        task.wait_check(1.0)
        scrolled_screen = task.adb.screencap()
        status = sf.get_link_level_filter_status(task.vision, scrolled_screen)

    lu_sel = status["level_up_possible"]["selected"]
    max_sel = status["all_at_max"]["selected"]
    lu_coords = status["level_up_possible"]["coords"]
    max_coords = status["all_at_max"]["coords"]

    # 4. Toggle buttons to match target mode
    if mode == "level_up_possible":
        task.log(t("tasks.link.setting_filter_level_up"))
        if not lu_sel:
            task.adb.tap(lu_coords[0], lu_coords[1], delay_after=0.6)
        if max_sel:
            task.adb.tap(max_coords[0], max_coords[1], delay_after=0.6)
    elif mode == "all_max":
        task.log(t("tasks.link.setting_filter_all_max"))
        if not max_sel:
            task.adb.tap(max_coords[0], max_coords[1], delay_after=0.6)
        if lu_sel:
            task.adb.tap(lu_coords[0], lu_coords[1], delay_after=0.6)

    # 5. Confirm with OK button
    ok_coords = status["ok_button"] or (int(screen_w * 0.50), int(screen_h * 0.93))
    task.adb.tap(ok_coords[0], ok_coords[1], delay_after=2.0)
    task.log(t("tasks.link.filter_applied"))
    task.box_filter_initialized = True
    return True


def check_team_links_via_filter(
    task: LinkLevelFarmTask, screen_w: int, screen_h: int
) -> dict[int, bool]:
    """
    Determines link max status for the entire team (slots 1 to 6) using ONLY
    Dokkan's 'Level Up Possible' filter (never 'All at Max Level'):
    - Ensures 'Level Up Possible' filter is active once (reused on subsequent runs).
    - Checks whether all 6 team slot numbers (1..6) appear in the filtered box.
    - Any slot number missing from the list has reached MAX Lv. 10 on all links.
    Returns dict mapping slot_number (1..6) -> is_maxed (True/False).
    """
    task.log(t("tasks.link.checking_team_max_status"))
    if not task.box_filter_initialized or task.ensure_filter_every_run:
        task.set_box_link_filter("level_up_possible", screen_w, screen_h)
        task.wait_check(1.0)

    box_screen = task.adb.screencap()
    visible_slots = sf.get_team_slots_in_box(task.vision, box_screen)

    status: dict[int, bool] = {}
    for slot in range(1, 7):
        is_max = slot not in visible_slots
        status[slot] = is_max
        if is_max:
            task.log(t("tasks.link.slot_links_maxed", slot=slot))
        else:
            task.log(t("tasks.link.slot_links_unmaxed", slot=slot))

    return status


def rebuild_team_from_box(
    task: LinkLevelFarmTask,
    screen_w: int,
    screen_h: int,
    meta: dict[str, Any] | None = None,
) -> bool:
    """
    Implements pre-stage team management before starting the stage:
    1. Opens Team Formation from the pre-battle screen (TEAM_CONFIRM).
    2. Ensures 'Released' + 'Level Up Possible' filter is active.
    3. Taps 'Remove All' on the team deck to clear all characters.
    4. Inserts 6 cards starting from top-to-bottom and left-to-right.
    5. Confirms the new team formation and returns to TEAM_CONFIRM.
    """
    curr_screen, _st, resolved_meta = _navigate_to_team_edit(
        task, screen_w, screen_h, meta or {}, log_start=True
    )

    if not task.box_filter_initialized or task.ensure_filter_every_run:
        rarity_desc = (
            "UR + LR"
            if (task.filter_ur and task.filter_lr)
            else ("UR" if task.filter_ur else ("LR" if task.filter_lr else "All"))
        )
        task.log(t("tasks.link.filter_first_run_init", rarities=rarity_desc))
        task.set_box_link_filter("level_up_possible", screen_w, screen_h)
        curr_screen = task.adb.screencap()
        _st, cur_meta = task.detector.detect(curr_screen)
        resolved_meta = cur_meta or resolved_meta
    else:
        task.log(t("tasks.link.filter_reused"))

    # Tap 'Remove All' button on the team deck
    task.log(t("tasks.link.team_remove_all"))
    deck_rm = resolved_meta.get("button_deck_remove_all") or sf.find_deck_remove_all(
        task.vision, curr_screen
    )
    rx, ry = deck_rm or (int(screen_w * 0.91), int(screen_h * 0.80))
    task.adb.tap(rx, ry, delay_after=0.8)

    # Check for popup confirmation OK
    popup_screen = task.adb.screencap()
    ok_match = sf.find_ok_button(task.vision, popup_screen)
    if ok_match:
        task.adb.tap(ok_match[0], ok_match[1], delay_after=0.8)
    task.wait_check(0.8)

    # Insert 6 cards from the top, top-to-bottom and left-to-right
    task.log(t("tasks.link.team_inserting_cards"))
    curr_box = task.adb.screencap()
    candidate_coords = sf.get_top_box_card_coords(curr_box, count=10)
    for idx in range(min(6, len(candidate_coords))):
        cx, cy = candidate_coords[idx]
        task.log(t("tasks.link.team_card_inserted", idx=idx + 1, x=cx, y=cy))
        task.adb.tap(cx, cy, delay_after=0.45)

    # Check if all 6 slots were populated
    fresh = task.adb.screencap()
    slots_filled = sf.get_team_slots_in_box(task.vision, fresh)
    if len(slots_filled) < 6:
        for cand in candidate_coords[6:]:
            if len(slots_filled) >= 6:
                break
            task.adb.tap(cand[0], cand[1], delay_after=0.45)
            fresh = task.adb.screencap()
            slots_filled = sf.get_team_slots_in_box(task.vision, fresh)

    _confirm_team_formation(task, fresh, screen_w, screen_h, resolved_meta)

    # Verify return to TEAM_CONFIRM
    chk = task.adb.screencap()
    chk_st, _ = task.detector.detect(chk)
    if chk_st == GameState.TEAM_EDIT:
        task.log(t("tasks.link.confirm_team"))
        c_match = task.vision.find_template(chk, "button_confirm_formation")
        if c_match:
            task.adb.tap(c_match[0], c_match[1], delay_after=2.5)
        else:
            task.adb.tap(int(screen_w * 0.88), int(screen_h * 0.88), delay_after=2.5)

    task.log(t("tasks.link.team_rebuild_complete"))
    return True


def check_and_swap_team_via_filter(
    task: LinkLevelFarmTask,
    screen_w: int,
    screen_h: int,
    meta: dict[str, Any] | None = None,
) -> bool:
    """
    Authoritative team link verification and automatic swap routine:
    1. Navigates to TEAM_EDIT from TEAM_CONFIRM if needed.
    2. Checks if all 6 team slot numbers are present in 'Level Up Possible' box.
    3. Rebuilds the team if any non-protected slot is maxed to Lv. 10.
    4. Confirms team formation and returns cleanly to TEAM_CONFIRM.
    Returns True if any unit was swapped, False otherwise.
    """
    if not task.auto_swap:
        return False

    _curr, _st, resolved_meta = _navigate_to_team_edit(task, screen_w, screen_h, meta or {})

    team_status = task.check_team_links_via_filter(screen_w, screen_h)
    maxed_slots = [
        slot for slot, is_max in team_status.items() if is_max and slot not in task.protected_slots
    ]

    if maxed_slots:
        task.log(t("tasks.link.unit_maxed_swap", slot=maxed_slots[0]))
        task.rebuild_team_from_box(screen_w, screen_h, resolved_meta)
        return True

    fresh_screen = task.adb.screencap()
    _confirm_team_formation(task, fresh_screen, screen_w, screen_h, resolved_meta)

    # Verify return to TEAM_CONFIRM (tap back if still in TEAM_EDIT)
    chk = task.adb.screencap()
    chk_st, _ = task.detector.detect(chk)
    if chk_st == GameState.TEAM_EDIT:
        task.log(t("tasks.link.confirm_team"))
        task.adb.tap(int(screen_w * 0.15), int(screen_h * 0.86), delay_after=2.0)

    return False
