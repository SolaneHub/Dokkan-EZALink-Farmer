"""In-game Character Box filter verification and enforcement."""

from __future__ import annotations

import logging
from typing import Any, cast

from dokkan_scouter.automation.vision import screen_finders

logger = logging.getLogger(__name__)


def verify_and_enforce_filters(task: Any) -> bool:
    """
    Verifies that Character Box filters are set appropriately and sorted by Released.
    1. Checks Sort by Released on main grid.
    2. Checks tag_filter_on.png on main grid.
    3. If UR+LR filters are not confirmed active, opens filter popup, ensures UR and LR buttons
       are selected (clicking unselected if needed), and confirms with button_ok.png.
    """
    if not task.vision or not getattr(task, "adb", None):
        return True

    screen = task.adb.screencap() if task.adb else None
    if screen is None or (hasattr(screen, "size") and screen.size == 0):
        return True

    raw_size: Any = task.adb.get_screen_size() if task.adb else (1080, 2400)
    if isinstance(raw_size, (tuple, list)):
        size_seq = cast("tuple[Any, ...] | list[Any]", raw_size)
        w, h = (int(size_seq[0]), int(size_seq[1])) if len(size_seq) >= 2 else (1080, 2400)
    else:
        w, h = (1080, 2400)

    sort_ok = bool(
        task.vision.find_template(screen, "filters/tag_sort_released.png", threshold=0.70)
        or task.vision.find_template(screen, "tag_sort_released", threshold=0.70)
        or screen_finders.is_sort_released(task.vision, screen)
    )
    filter_on = bool(
        task.vision.find_template(screen, "filters/tag_filter_on.png", threshold=0.70)
        or task.vision.find_template(screen, "tag_filter_on", threshold=0.70)
    )

    if sort_ok and filter_on:
        task.log(
            f"In-game box filters already active: FilterOn={filter_on}, SortReleased={sort_ok}"
        )
        return True

    task.log(
        f"In-game box filters status: FilterOn={filter_on}, SortReleased={sort_ok}. Opening filter popup..."
    )

    # 1. Locate sort/filter button
    filter_btn_loc = screen_finders.find_yellow_sort_button(task.vision, screen)

    if not filter_btn_loc:
        m = (
            task.vision.find_template(screen, "tag_sort_released", threshold=0.70)
            or task.vision.find_template(screen, "filters/tag_sort_released.png", threshold=0.70)
            or task.vision.find_template(screen, "tag_filter_on", threshold=0.70)
            or task.vision.find_template(screen, "filters/tag_filter_on.png", threshold=0.70)
        )
        if m:
            filter_btn_loc = (m[0], m[1])

    if not filter_btn_loc:
        back_btn = task.vision.find_template(screen, "button_back_green", threshold=0.70)
        if back_btn:
            filter_btn_loc = (int(w * 0.79), int(back_btn[1]))
        elif (h / float(w)) >= 1.85:
            filter_btn_loc = (int(w * 0.79), int(h * 0.760))
        else:
            filter_btn_loc = (int(w * 0.80), int(h * 0.958))

    task.adb.tap(filter_btn_loc[0], filter_btn_loc[1], delay_after=1.5)
    popup_screen = task.adb.screencap()

    # 2. Verify filter modal is actually open
    is_open = screen_finders.is_filter_dialog_open(task.vision, popup_screen)

    if not is_open:
        # Retry opening once
        task.log("Filter modal not detected after tap. Retrying...")
        task.adb.tap(filter_btn_loc[0], filter_btn_loc[1], delay_after=2.0)
        popup_screen = task.adb.screencap()
        is_open = screen_finders.is_filter_dialog_open(task.vision, popup_screen)

    if not is_open:
        task.log(
            "⚠️ Could not open filter modal. Skipping filter configuration to prevent misclicks."
        )
        return False

    # 3. Ensure 'Released' sort is selected if not confirmed
    if not sort_ok:
        rel_selected = bool(
            task.vision.find_template(
                popup_screen, "filters/btn_released_selected.png", threshold=0.75
            )
            or task.vision.find_template(popup_screen, "btn_released_selected", threshold=0.75)
            or screen_finders.is_filter_released_selected(task.vision, popup_screen)
        )
        if not rel_selected:
            rel_loc = (int(w * 0.46), int(h * 0.422))
            task.adb.tap(rel_loc[0], rel_loc[1], delay_after=0.5)
            popup_screen = task.adb.screencap()

    # 4. Ensure UR is selected
    ur_selected = screen_finders.is_filter_ur_selected(task.vision, popup_screen)

    if not ur_selected:
        ur_coords = screen_finders.get_filter_ur_coords(task.vision, popup_screen)
        task.adb.tap(ur_coords[0], ur_coords[1], delay_after=0.6)
        popup_screen = task.adb.screencap()

    # 5. Ensure LR is selected (must check column-scoped ROI so selected UR doesn't falsely trigger LR)
    lr_selected = screen_finders.is_filter_lr_selected(task.vision, popup_screen)

    if not lr_selected:
        lr_coords = screen_finders.get_filter_lr_coords(task.vision, popup_screen)
        task.adb.tap(lr_coords[0], lr_coords[1], delay_after=0.6)
        popup_screen = task.adb.screencap()

        # Double check LR became selected; if not, retry once directly
        if not screen_finders.is_filter_lr_selected(task.vision, popup_screen):
            task.adb.tap(int(w * 0.842), int(h * 0.638), delay_after=0.6)
            popup_screen = task.adb.screencap()

    # Ensure UR is still selected (in case of unexpected toggle)
    if not screen_finders.is_filter_ur_selected(task.vision, popup_screen):
        ur_coords = screen_finders.get_filter_ur_coords(task.vision, popup_screen)
        task.adb.tap(ur_coords[0], ur_coords[1], delay_after=0.6)
        popup_screen = task.adb.screencap()

    # 6. Confirm OK
    ok_loc = task.vision.find_template(
        popup_screen, "buttons/button_ok.png", threshold=0.75
    ) or task.vision.find_template(popup_screen, "button_ok", threshold=0.75)
    if ok_loc:
        task.adb.tap(ok_loc[0], ok_loc[1], delay_after=1.5)
    else:
        task.adb.tap(int(w * 0.50), int(h * 0.843), delay_after=1.5)

    task.log("In-game box filters configured (UR+LR, Released).")
    return True


__all__ = ["verify_and_enforce_filters"]
