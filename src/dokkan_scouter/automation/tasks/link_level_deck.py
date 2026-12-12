from __future__ import annotations

from typing import TYPE_CHECKING, Any

from dokkan_scouter.automation.vision import screen_finders as sf
from dokkan_scouter.automation.vision.game_state import GameState

if TYPE_CHECKING:
    from dokkan_scouter.automation.tasks.link_level_farm import LinkLevelFarmTask


def open_box_filter(
    task: LinkLevelFarmTask, screen_w: int, screen_h: int, meta: dict[str, Any] | None = None
) -> bool:
    """Opens the Character Box Filter / Sort modal from Team Formation screen via the yellow button."""
    curr = task.adb.screencap()
    st, cur_meta = task.detector.detect(curr)
    meta = cur_meta or meta or {}

    if st == GameState.TEAM_CONFIRM:
        if "team_formation_button" in meta:
            task.adb.tap(*meta["team_formation_button"], delay_after=2.5)
        elif "edit_team_button" in meta:
            task.adb.tap(*meta["edit_team_button"], delay_after=2.5)
        else:
            task.adb.tap(int(screen_w * 0.80), int(screen_h * 0.49), delay_after=2.5)
        curr = task.adb.screencap()
        st, cur_meta = task.detector.detect(curr)
        meta = cur_meta or meta

    task.log("Opening Character Box filter options...")
    yellow_btn = sf.find_yellow_sort_button(task.vision, curr)
    if yellow_btn:
        fx, fy = yellow_btn
    elif "tag_sort_released" in meta:
        fx, fy = meta["tag_sort_released"]
    else:
        fx = int(screen_w * 0.80)
        fy = int(screen_h * 0.958)
    task.adb.tap(fx, fy, delay_after=2.0)

    screen = task.adb.screencap()
    st, _ = task.detector.detect(screen)
    if st == GameState.FILTER_MODAL or sf.is_filter_dialog_open(task.vision, screen):
        return True
    task.adb.tap(fx, fy, delay_after=2.0)
    screen = task.adb.screencap()
    return sf.is_filter_dialog_open(task.vision, screen)


def set_box_link_filter(
    task: LinkLevelFarmTask,
    mode: str = "level_up_possible",
    screen_w: int | None = None,
    screen_h: int | None = None,
) -> bool:
    """Configures Display Order ('Released') and Link Skill Level filter in the Filter / Sort modal."""
    curr_screen = task.adb.screencap()
    h, w = curr_screen.shape[:2]
    if screen_w is None:
        screen_w = int(w)
    if screen_h is None:
        screen_h = int(h)

    if not sf.is_filter_dialog_open(task.vision, curr_screen):
        opened = task.open_box_filter(screen_w, screen_h)
        if not opened:
            return False
        curr_screen = task.adb.screencap()

    if not sf.is_filter_released_selected(task.vision, curr_screen):
        task.log("Setting Display Order to 'Released'...")
        rel_x = int(screen_w * 0.46)
        rel_y = int(screen_h * 0.40)
        task.adb.tap(rel_x, rel_y, delay_after=0.8)
        curr_screen = task.adb.screencap()
    else:
        task.log("✅ Display Order 'Released' is already selected.")

    if task.filter_ur or task.filter_lr:
        ur_str = "ON" if task.filter_ur else "OFF"
        lr_str = "ON" if task.filter_lr else "OFF"
        task.log(f"Setting card rarity filter in box: UR={ur_str}, LR={lr_str}...")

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

    task.log("Scrolling to Link Skill Level filter section...")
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

    if mode == "level_up_possible":
        task.log("Setting filter to 'Level Up Possible' (showing unmaxed characters)...")
        if not lu_sel:
            task.adb.tap(lu_coords[0], lu_coords[1], delay_after=0.6)
        if max_sel:
            task.adb.tap(max_coords[0], max_coords[1], delay_after=0.6)
    elif mode == "all_max":
        task.log("Setting filter to 'All at Max Level' (showing maxed characters)...")
        if not max_sel:
            task.adb.tap(max_coords[0], max_coords[1], delay_after=0.6)
        if lu_sel:
            task.adb.tap(lu_coords[0], lu_coords[1], delay_after=0.6)

    ok_coords = status["ok_button"] or (int(screen_w * 0.50), int(screen_h * 0.93))
    task.adb.tap(ok_coords[0], ok_coords[1], delay_after=2.0)
    task.log("Link Skill Level filter updated and applied.")
    task.box_filter_initialized = True
    return True


def check_team_links_via_filter(
    task: LinkLevelFarmTask, screen_w: int, screen_h: int
) -> dict[int, bool]:
    """Determines link max status for team slots 1..6 using the 'Level Up Possible' filter."""
    task.log("Directly checking team link levels via in-game box filter...")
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
            task.log(f"Slot {slot} has all links MAXED (Lv. 10).")
        else:
            task.log(f"Slot {slot} has links available to level up.")

    return status


def rebuild_team_from_box(
    task: LinkLevelFarmTask, screen_w: int, screen_h: int, meta: dict[str, Any] | None = None
) -> bool:
    """Clears the current deck and populates 6 unmaxed units from the filtered Character Box."""
    curr_screen = task.adb.screencap()
    st, cur_meta = task.detector.detect(curr_screen)
    meta = cur_meta or meta or {}

    if st == GameState.TEAM_CONFIRM:
        task.log("🧹 Pre-stage team prep: opening Team Formation...")
        if "team_formation_button" in meta:
            task.adb.tap(*meta["team_formation_button"], delay_after=2.5)
        elif "edit_team_button" in meta:
            task.adb.tap(*meta["edit_team_button"], delay_after=2.5)
        else:
            task.adb.tap(int(screen_w * 0.80), int(screen_h * 0.49), delay_after=2.5)
        curr_screen = task.adb.screencap()
        st, cur_meta = task.detector.detect(curr_screen)
        meta = cur_meta or meta

    if not task.box_filter_initialized or task.ensure_filter_every_run:
        rarity_desc = (
            "UR + LR"
            if (task.filter_ur and task.filter_lr)
            else ("UR" if task.filter_ur else ("LR" if task.filter_lr else "All"))
        )
        task.log(
            f"⚙️ Initializing box filters (Run 1): Setting 'Released', '{rarity_desc}' and 'Level Up Possible'..."
        )
        task.set_box_link_filter("level_up_possible", screen_w, screen_h)
        curr_screen = task.adb.screencap()
        st, cur_meta = task.detector.detect(curr_screen)
        meta = cur_meta or meta
    else:
        task.log(
            "⚡ Box filters already active from Run 1: skipping filter check and proceeding directly to card rebuild..."
        )

    task.log("🗑️ Tapping 'Remove All': clearing all cards from team...")
    deck_rm = meta.get("button_deck_remove_all") or sf.find_deck_remove_all(
        task.vision, curr_screen
    )
    rx, ry = deck_rm or (int(screen_w * 0.91), int(screen_h * 0.80))
    task.adb.tap(rx, ry, delay_after=0.8)

    popup_screen = task.adb.screencap()
    ok_match = sf.find_ok_button(task.vision, popup_screen)
    if ok_match:
        task.adb.tap(ok_match[0], ok_match[1], delay_after=0.8)
    task.wait_check(0.8)

    task.log("🃏 Inserting 6 cards from filtered box (top-to-bottom, left-to-right)...")
    curr_box = task.adb.screencap()
    candidate_coords = sf.get_top_box_card_coords(curr_box, count=10)
    for idx in range(min(6, len(candidate_coords))):
        cx, cy = candidate_coords[idx]
        task.log(f"🃏 Inserted card {idx + 1}/6 at coords ({cx}, {cy}).")
        task.adb.tap(cx, cy, delay_after=0.45)

    fresh = task.adb.screencap()
    slots_filled = sf.get_team_slots_in_box(task.vision, fresh)
    if len(slots_filled) < 6:
        for cand in candidate_coords[6:]:
            if len(slots_filled) >= 6:
                break
            task.adb.tap(cand[0], cand[1], delay_after=0.45)
            fresh = task.adb.screencap()
            slots_filled = sf.get_team_slots_in_box(task.vision, fresh)

    confirm_match = task.vision.find_template(fresh, "button_confirm_formation")
    if confirm_match:
        cx, cy = confirm_match[0], confirm_match[1]
    elif "button_confirm_formation" in meta:
        cx, cy = meta["button_confirm_formation"]
    else:
        cx, cy = (
            int(screen_w * task.box_confirm_coords[0]),
            int(screen_h * task.box_confirm_coords[1]),
        )

    task.log("Confirming character selection...")
    task.adb.tap(cx, cy, delay_after=2.5)

    chk = task.adb.screencap()
    chk_st, _ = task.detector.detect(chk)
    if chk_st == GameState.TEAM_EDIT:
        task.log("Confirming new team and returning to mission...")
        c_match = task.vision.find_template(chk, "button_confirm_formation")
        if c_match:
            task.adb.tap(c_match[0], c_match[1], delay_after=2.5)
        else:
            task.adb.tap(int(screen_w * 0.88), int(screen_h * 0.88), delay_after=2.5)

    task.log("✅ Team successfully rebuilt with 'Released' and 'Level Up Possible' cards!")
    return True


def check_and_swap_team_via_filter(
    task: LinkLevelFarmTask, screen_w: int, screen_h: int, meta: dict[str, Any] | None = None
) -> bool:
    """Checks team link status via filter and swaps maxed units if any are found."""
    if not task.auto_swap:
        return False

    curr_screen = task.adb.screencap()
    st, cur_meta = task.detector.detect(curr_screen)
    meta = cur_meta or meta or {}

    if st == GameState.TEAM_CONFIRM:
        if "team_formation_button" in meta:
            task.adb.tap(*meta["team_formation_button"], delay_after=2.5)
        elif "edit_team_button" in meta:
            task.adb.tap(*meta["edit_team_button"], delay_after=2.5)
        else:
            task.adb.tap(int(screen_w * 0.80), int(screen_h * 0.49), delay_after=2.5)
        curr_screen = task.adb.screencap()
        st, cur_meta = task.detector.detect(curr_screen)
        meta = cur_meta or meta

    team_status = task.check_team_links_via_filter(screen_w, screen_h)
    maxed_slots = [
        slot for slot, is_max in team_status.items() if is_max and slot not in task.protected_slots
    ]

    if maxed_slots:
        task.log(f"🔄 Swapping unit in Slot {maxed_slots[0]} (All Links MAX Lv. 10)...")
        task.rebuild_team_from_box(screen_w, screen_h, meta)
        return True

    fresh_screen = task.adb.screencap()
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

    task.log("Confirming character selection...")
    task.adb.tap(cx, cy, delay_after=2.5)

    chk = task.adb.screencap()
    chk_st, _ = task.detector.detect(chk)
    if chk_st == GameState.TEAM_EDIT:
        task.log("Confirming new team and returning to mission...")
        task.adb.tap(int(screen_w * 0.15), int(screen_h * 0.86), delay_after=2.0)

    return False
