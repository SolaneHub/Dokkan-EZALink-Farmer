"""Dokkan Battle screen-specific UI finders built on top of VisionProtocol."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

import cv2
import numpy as np

from dokkan_eza_link_farmer.automation.vision.engine import Vision

if TYPE_CHECKING:
    from dokkan_eza_link_farmer.automation.vision.engine import VisionProtocol

_SMALL_OK_TEMPLATE_CACHE: dict[tuple[int, tuple[int, ...]], np.ndarray] = {}


def _prioritize_ok_matches(
    matches: list[tuple[int, int, float]],
    screen_height: int,
) -> tuple[int, int, float] | None:
    """Separates modal popup OK (40%..75% Y) from bottom OK (> 75% Y) and returns best match."""
    if not matches:
        return None

    modal_matches = [m for m in matches if 0.40 <= (m[1] / screen_height) <= 0.75]
    if modal_matches:
        modal_matches.sort(key=lambda x: x[2], reverse=True)
        best = modal_matches[0]
        return (int(best[0]), int(best[1]), float(best[2]))

    bottom_matches = [m for m in matches if (m[1] / screen_height) > 0.75]
    if bottom_matches:
        bottom_matches.sort(key=lambda x: x[2], reverse=True)
        best = bottom_matches[0]
        return (int(best[0]), int(best[1]), float(best[2]))

    matches.sort(key=lambda x: x[2], reverse=True)
    best = matches[0]
    return (int(best[0]), int(best[1]), float(best[2]))


def find_ok_button(
    vision: VisionProtocol,
    screen: np.ndarray,
    threshold: float = 0.80,
) -> tuple[int, int, float] | None:
    """Finds OK button, prioritizing modal dialog OK (40%..75% Y) over bottom OK (> 75% Y)."""
    s_h, s_w = screen.shape[:2]

    if not isinstance(vision, Vision):
        matches = vision.find_all_templates(
            screen, "button_ok", threshold=threshold, min_distance=30
        )
        return _prioritize_ok_matches(matches, s_h)

    template = vision.load_template("button_ok")
    if template is None:
        return None

    # Ensure contiguous screen array for zero-overhead OpenCV processing
    if not screen.flags.c_contiguous:
        screen = np.ascontiguousarray(screen)

    # Prior vertical ROI: OK buttons in Dokkan are exclusively within 35%..98% Y
    # For tall screens (>= 1600px), crop this vertical region to avoid unnecessary scanning
    y_offset = 0
    search_img = screen
    if s_h >= 1600:
        y1 = int(s_h * 0.35)
        y2 = int(s_h * 0.98)
        if (y2 - y1) >= template.shape[0] and s_w >= template.shape[1]:
            search_img = screen[y1:y2, :]
            y_offset = y1

    curr_h, curr_w = search_img.shape[:2]
    if curr_h >= 240 and curr_w >= 400:
        cache_key = (id(template), template.shape)
        tmpl_s = _SMALL_OK_TEMPLATE_CACHE.get(cache_key)
        if tmpl_s is None:
            resized_t = cv2.resize(
                template,
                (template.shape[1] // 2, template.shape[0] // 2),
                interpolation=cv2.INTER_LINEAR,
            )
            tmpl_s = (
                cv2.cvtColor(resized_t, cv2.COLOR_BGR2GRAY) if resized_t.ndim == 3 else resized_t
            )
            _SMALL_OK_TEMPLATE_CACHE[cache_key] = tmpl_s
        if tmpl_s.shape[0] <= curr_h // 2 and tmpl_s.shape[1] <= curr_w // 2:
            cached_half = vision.get_cached_half_frame(screen)
            if cached_half is not None:
                if curr_h < s_h:
                    img_s = cached_half[y_offset // 2 : (y_offset + curr_h) // 2, :]
                else:
                    img_s = cached_half
            else:
                resized_img = cv2.resize(
                    search_img, (curr_w // 2, curr_h // 2), interpolation=cv2.INTER_LINEAR
                )
                img_s = (
                    cv2.cvtColor(resized_img, cv2.COLOR_BGR2GRAY)
                    if resized_img.ndim == 3
                    else resized_img
                )
            if img_s.shape[0] >= tmpl_s.shape[0] and img_s.shape[1] >= tmpl_s.shape[1]:
                res_s = cv2.matchTemplate(img_s, tmpl_s, cv2.TM_CCOEFF_NORMED)
                _, max_s, _, _ = cv2.minMaxLoc(res_s)
                if max_s < threshold - 0.20:
                    return None

    res = cv2.matchTemplate(search_img, template, cv2.TM_CCOEFF_NORMED)
    loc = np.where(res >= threshold)

    candidates: list[tuple[int, int, float]] = [
        (pt[0], pt[1] + y_offset, float(res[pt[1], pt[0]])) for pt in zip(*loc[::-1], strict=False)
    ]

    if not candidates:
        return None

    # Sort candidates descending by confidence so true peaks are chosen first (proper NMS)
    candidates.sort(key=lambda c: c[2], reverse=True)

    matches: list[tuple[int, int, float]] = []
    for pt_x, pt_y, conf in candidates:
        cx = pt_x + template.shape[1] // 2
        cy = pt_y + template.shape[0] // 2
        if not any(abs(cx - m[0]) < 30 and abs(cy - m[1]) < 30 for m in matches):
            matches.append((int(cx), int(cy), conf))

    return _prioritize_ok_matches(matches, s_h)


def find_attempt_again_button(
    vision: VisionProtocol,
    screen: np.ndarray,
    ok_match: tuple[int, int, float] | tuple[int, int] | None = None,
) -> tuple[int, int] | None:
    """Detects the 'Attempt Again' button on the stage results / clear screen."""
    # 1. Template match
    m = vision.find_template(screen, "button_attempt_again", threshold=0.75)
    if m:
        return (m[0], m[1])

    # 2. Bottom OK geometry fallback
    s_h, s_w = screen.shape[:2]
    if ok_match is None:
        ok_match = find_ok_button(vision, screen)
    if ok_match:
        ok_x, ok_y = ok_match[0], ok_match[1]
        if (ok_y / s_h) > 0.75:
            if (ok_x / s_w) > 0.58:
                return (int(s_w * 0.28), ok_y)
            if (ok_x / s_w) < 0.42:
                return (int(s_w * 0.72), ok_y)

    return None


def is_slot_link_max(vision: VisionProtocol, screen: np.ndarray, slot_idx: int) -> bool:
    """Inspects character slot (0..5) on Team Preview to determine if all links are MAX."""
    h, w = screen.shape[:2]
    slot_centers_modern = [0.123, 0.256, 0.393, 0.530, 0.667, 0.804]
    slot_centers_legacy = [0.15, 0.29, 0.43, 0.57, 0.71, 0.85]

    if slot_idx < 0 or slot_idx >= len(slot_centers_modern):
        return False

    candidate_coords = [
        (slot_centers_modern[slot_idx], 0.429),
        (slot_centers_legacy[slot_idx], 0.480),
    ]

    for rx, ry in candidate_coords:
        cx = int(w * rx)
        cy = int(h * ry)

        badge_h = int(h * 0.05)
        badge_w = int(w * 0.10)
        y1 = cy + int(h * 0.015)
        y2 = min(h, y1 + badge_h)
        x1 = max(0, cx - badge_w // 2)
        x2 = min(w, cx + badge_w // 2)

        roi = screen[y1:y2, x1:x2]
        if roi.size == 0:
            continue

        tmpl_match = vision.find_template(roi, "badge_link_max", threshold=0.82)
        if tmpl_match is not None:
            return True

        hsv = cv2.cvtColor(roi, cv2.COLOR_BGR2HSV)
        lower_gold = np.array([18, 140, 160], dtype=np.uint8)
        upper_gold = np.array([32, 255, 255], dtype=np.uint8)
        mask = cv2.inRange(hsv, lower_gold, upper_gold)
        gold_ratio = np.count_nonzero(mask) / float(roi.shape[0] * roi.shape[1])

        if gold_ratio > 0.35:
            return True

    return False


def is_filter_dialog_open(vision: VisionProtocol, screen: np.ndarray) -> bool:
    """Determines if the Filter / Sort modal is currently displayed."""
    return (
        vision.find_template(screen, "button_remove_all", threshold=0.75) is not None
        or vision.find_template(screen, "header_link_skill_level", threshold=0.75) is not None
        or vision.find_template(screen, "btn_released_selected", threshold=0.75) is not None
        or vision.find_template(screen, "btn_ur_unselected", threshold=0.75) is not None
        or vision.find_template(screen, "btn_ur_selected", threshold=0.75) is not None
        or vision.find_template(screen, "btn_lr_unselected", threshold=0.75) is not None
        or vision.find_template(screen, "btn_lr_selected", threshold=0.75) is not None
    )


def get_link_level_filter_status(vision: VisionProtocol, screen: np.ndarray) -> dict[str, Any]:
    """Inspects the Filter / Sort modal Link Skill Level section and returns state and coords."""
    h, w = screen.shape[:2]
    header_link = vision.find_template(screen, "header_link_skill_level", threshold=0.80)
    has_link_section = header_link is not None
    default_btn_y = int(header_link[1] + 95) if header_link else int(h * 0.63)

    res: dict[str, Any] = {
        "is_open": is_filter_dialog_open(vision, screen),
        "has_link_section": has_link_section,
        "level_up_possible": {"selected": False, "coords": (int(w * 0.27), default_btn_y)},
        "all_at_max": {"selected": False, "coords": (int(w * 0.66), default_btn_y)},
        "ok_button": None,
        "remove_all": None,
    }

    ok_match = find_ok_button(vision, screen)
    if ok_match:
        res["ok_button"] = (ok_match[0], ok_match[1])
    else:
        res["ok_button"] = (int(w * 0.50), int(h * 0.85))

    rm_match = vision.find_template(screen, "button_remove_all", threshold=0.80)
    if rm_match:
        res["remove_all"] = (rm_match[0], rm_match[1])

    lu_sel = vision.find_template(screen, "btn_level_up_possible_selected", threshold=0.88)
    if lu_sel:
        res["level_up_possible"]["selected"] = True
        res["level_up_possible"]["coords"] = (lu_sel[0], lu_sel[1])
    else:
        lu_unsel = vision.find_template(screen, "btn_level_up_possible_unselected", threshold=0.85)
        if lu_unsel:
            res["level_up_possible"]["coords"] = (lu_unsel[0], lu_unsel[1])

    max_sel = vision.find_template(screen, "btn_all_at_max_selected", threshold=0.88)
    if max_sel:
        res["all_at_max"]["selected"] = True
        res["all_at_max"]["coords"] = (max_sel[0], max_sel[1])
    else:
        max_unsel = vision.find_template(screen, "btn_all_at_max_unselected", threshold=0.85)
        if max_unsel:
            res["all_at_max"]["coords"] = (max_unsel[0], max_unsel[1])

    return res


def get_team_slots_in_box(vision: VisionProtocol, screen: np.ndarray) -> list[int]:
    """Scans the character box grid (14%..70% Y) for active team slot badges (1..6)."""
    h = screen.shape[0]
    box_roi = screen[int(h * 0.14) : int(h * 0.70), :] if h >= 800 else screen
    found_slots: list[int] = []
    for slot in range(1, 7):
        tmpl = f"badge_team_slot_{slot}"
        m = vision.find_template(box_roi, tmpl, threshold=0.92)
        if m:
            found_slots.append(slot)
    return found_slots


def find_first_unselected_card(vision: VisionProtocol, screen: np.ndarray) -> tuple[int, int]:
    """Locates the first available card coordinate in the Character Box grid without a team badge."""
    h, w = screen.shape[:2]
    cols = [0.097, 0.296, 0.500, 0.699, 0.898]
    rows = [0.215, 0.323, 0.431, 0.539]

    badge_locations: list[tuple[int, int]] = []
    for slot in range(1, 7):
        tmpl = f"badge_team_slot_{slot}"
        m = vision.find_template(screen, tmpl, threshold=0.85)
        if m:
            badge_locations.append((m[0], m[1]))

    for ry in rows:
        for rx in cols:
            cx = int(w * rx)
            cy = int(h * ry)
            has_badge = False
            for bx, by in badge_locations:
                if abs(cx - bx) < int(w * 0.10) and abs(cy - by) < int(h * 0.08):
                    has_badge = True
                    break
            if not has_badge:
                return (cx, cy)

    return (int(w * cols[0]), int(h * rows[0]))


def is_boost_off(vision: VisionProtocol, screen: np.ndarray) -> tuple[int, int] | None:
    """Returns (x, y) coordinates of the BOOST OFF button if boost is currently disabled."""
    m = vision.find_template(screen, "button_boost_off", threshold=0.80)
    if m:
        return (m[0], m[1])
    return None


def find_stage_saiyan_training(
    vision: VisionProtocol, screen: np.ndarray
) -> tuple[int, int] | None:
    """Finds '1. Saiyan Training' stage header on event stage select screen."""
    m = vision.find_template(screen, "stage_saiyan_training", threshold=0.80)
    if m:
        return (m[0], m[1])
    return None


def find_deck_remove_all(vision: VisionProtocol, screen: np.ndarray) -> tuple[int, int] | None:
    """Finds the 'Remove All' button on the team deck in Team Formation."""
    m = vision.find_template(screen, "button_deck_remove_all", threshold=0.80)
    if m:
        return (m[0], m[1])
    return None


def find_yellow_sort_button(vision: VisionProtocol, screen: np.ndarray) -> tuple[int, int] | None:
    """Locates the yellow/gold Display Order & Filter button in the bottom right of the box."""
    m = vision.find_template(screen, "tag_sort_released", threshold=0.70) or vision.find_template(
        screen, "tag_filter_on", threshold=0.70
    )
    if m:
        return (m[0], m[1])

    h, w = screen.shape[:2]
    back_btn = vision.find_template(screen, "button_back_green", threshold=0.70)
    if back_btn:
        return (int(w * 0.79), int(back_btn[1]))

    aspect = h / float(w) if w > 0 else 1.77
    if aspect >= 1.85:
        return (int(w * 0.79), int(h * 0.760))
    return (int(w * 0.80), int(h * 0.958))


def is_sort_released(vision: VisionProtocol, screen: np.ndarray) -> bool:
    """Checks if character box sort order tag is currently set to 'Released'."""
    return vision.find_template(screen, "tag_sort_released", threshold=0.80) is not None


def is_filter_released_selected(vision: VisionProtocol, screen: np.ndarray) -> bool:
    """Checks if 'Released' is selected in the Display Order filter dialog."""
    return vision.find_template(screen, "btn_released_selected", threshold=0.80) is not None


def is_filter_ur_selected(vision: VisionProtocol, screen: np.ndarray) -> bool:
    """Checks if 'UR' rarity filter button is currently selected in the Filter dialog."""
    _h, w = screen.shape[:2]
    x_min, x_max = int(w * 0.58), int(w * 0.78)
    roi = screen[:, x_min:x_max]
    return vision.find_template(roi, "btn_ur_selected", threshold=0.85) is not None


def is_filter_lr_selected(vision: VisionProtocol, screen: np.ndarray) -> bool:
    """Checks if 'LR' rarity filter button is currently selected in the Filter dialog."""
    _h, w = screen.shape[:2]
    x_min, x_max = int(w * 0.77), int(w * 0.99)
    roi = screen[:, x_min:x_max]
    return vision.find_template(roi, "btn_lr_selected", threshold=0.85) is not None


def get_filter_ur_coords(vision: VisionProtocol, screen: np.ndarray) -> tuple[int, int]:
    """Returns (x, y) coordinates of the UR filter button in the Filter modal."""
    h, w = screen.shape[:2]
    x_min, x_max = int(w * 0.58), int(w * 0.78)
    roi = screen[:, x_min:x_max]
    m = vision.find_template(roi, "btn_ur_selected", threshold=0.80) or vision.find_template(
        roi, "btn_ur_unselected", threshold=0.80
    )
    if m:
        return (m[0] + x_min, m[1])
    return (int(w * 0.70), int(h * 0.638))


def get_filter_lr_coords(vision: VisionProtocol, screen: np.ndarray) -> tuple[int, int]:
    """Returns (x, y) coordinates of the LR filter button in the Filter modal."""
    h, w = screen.shape[:2]
    x_min, x_max = int(w * 0.77), int(w * 0.99)
    roi = screen[:, x_min:x_max]
    m = vision.find_template(roi, "btn_lr_selected", threshold=0.80) or vision.find_template(
        roi, "btn_lr_unselected", threshold=0.80
    )
    if m:
        return (m[0] + x_min, m[1])
    return (int(w * 0.84), int(h * 0.638))


def find_quest_button(vision: VisionProtocol, screen: np.ndarray) -> tuple[int, int] | None:
    """Finds 'Quest Dokkan Story' button on Mode Select screen."""
    m = vision.find_template(screen, "button_quest", threshold=0.80)
    return (m[0], m[1]) if m else None


def find_badge_area_39(vision: VisionProtocol, screen: np.ndarray) -> tuple[int, int] | None:
    """Finds Area 39 badge on Quest Chapter 6 area list."""
    m = vision.find_template(screen, "badge_area_39", threshold=0.85)
    return (m[0], m[1]) if m else None


def find_badge_area_35(vision: VisionProtocol, screen: np.ndarray) -> tuple[int, int] | None:
    """Finds Area 35 badge on Quest Chapter 6 area list."""
    m = vision.find_template(screen, "badge_area_35", threshold=0.85)
    return (m[0], m[1]) if m else None


def find_stage_area39_3(vision: VisionProtocol, screen: np.ndarray) -> tuple[int, int] | None:
    """Finds Stage 3 ('3. The Time Has Come...') inside Area 39."""
    m = vision.find_template(screen, "stage_area39_3", threshold=0.85)
    return (m[0], m[1]) if m else None


def find_stage_area35_1(vision: VisionProtocol, screen: np.ndarray) -> tuple[int, int] | None:
    """Finds Stage 1 ('1. Guldo vs. Chiaotzu') inside Area 35."""
    m = vision.find_template(screen, "stage_area35_1", threshold=0.85)
    return (m[0], m[1]) if m else None


def find_chapter_6(vision: VisionProtocol, screen: np.ndarray) -> tuple[int, int] | None:
    """Finds 'Chapter 6' text/banner in Quest story carousel or area header."""
    m = vision.find_template(screen, "text_chapter_6", threshold=0.82)
    return (m[0], m[1]) if m else None


def get_top_box_card_coords(screen: np.ndarray, count: int = 6) -> list[tuple[int, int]]:
    """Calculates coordinates for the top cards in the character box, top-to-bottom left-to-right."""
    h, w = screen.shape[:2]
    cols = [0.10, 0.30, 0.50, 0.70, 0.90]
    aspect = h / float(w)
    rows = [0.172, 0.284, 0.396, 0.508, 0.620] if aspect < 1.85 else [0.215, 0.323, 0.431, 0.539]

    coords: list[tuple[int, int]] = []
    for ry in rows:
        for rx in cols:
            coords.append((int(w * rx), int(h * ry)))
            if len(coords) >= count:
                return coords
    return coords


def _is_auto_toggle_green(
    vision: VisionProtocol,
    screen: np.ndarray,
    cx: int,
    cy: int,
    template_name: str,
) -> bool:
    """Checks whether the matched Auto Map / Auto Battle button patch is visually green (ON)."""
    tmpl = vision.load_template(template_name)
    t_h, t_w = tmpl.shape[:2] if tmpl is not None else (60, 110)
    s_h, s_w = screen.shape[:2]
    x1 = max(0, cx - t_w // 2)
    y1 = max(0, cy - t_h // 2)
    x2 = min(s_w, x1 + t_w)
    y2 = min(s_h, y1 + t_h)
    patch = screen[y1:y2, x1:x2]
    if patch.size == 0:
        return False
    ph, pw = patch.shape[:2]
    inner = patch[int(ph * 0.20) : max(int(ph * 0.80), 1), int(pw * 0.20) : max(int(pw * 0.80), 1)]
    if inner.size == 0:
        inner = patch
    hsv = cv2.cvtColor(inner, cv2.COLOR_BGR2HSV)
    green_mask = (
        (hsv[:, :, 0] >= 35) & (hsv[:, :, 0] <= 88) & (hsv[:, :, 1] >= 70) & (hsv[:, :, 2] >= 15)
    )
    return float(green_mask.mean()) >= 0.25


def _find_auto_toggle_off(
    vision: VisionProtocol,
    screen: np.ndarray,
    off_template: str,
    on_template: str,
) -> tuple[int, int] | None:
    """Returns (x, y) only when the toggle is genuinely OFF (grey)."""
    off_m = vision.find_template(screen, off_template, threshold=0.82)
    if not off_m:
        return None

    on_m = vision.find_template(screen, on_template, threshold=0.72)
    if on_m is not None:
        same_spot = abs(on_m[0] - off_m[0]) <= 40 and abs(on_m[1] - off_m[1]) <= 40
        if same_spot and on_m[2] >= off_m[2] - 0.05:
            return None

    if _is_auto_toggle_green(vision, screen, off_m[0], off_m[1], off_template):
        return None

    return (off_m[0], off_m[1])


def find_auto_map_off(vision: VisionProtocol, screen: np.ndarray) -> tuple[int, int] | None:
    """Returns (x, y) coordinates of the Auto Map button if it is currently OFF (grey)."""
    return _find_auto_toggle_off(vision, screen, "btn_auto_map_off", "btn_auto_map_on")


def find_auto_battle_off(vision: VisionProtocol, screen: np.ndarray) -> tuple[int, int] | None:
    """Returns (x, y) coordinates of the Auto Battle button if it is currently OFF (grey)."""
    return _find_auto_toggle_off(vision, screen, "btn_auto_battle_off", "btn_auto_battle_on")


def find_auto_map_on(vision: VisionProtocol, screen: np.ndarray) -> tuple[int, int] | None:
    """Returns (x, y) coordinates of the Auto Map button if it is currently ON (green)."""
    m = vision.find_template(screen, "btn_auto_map_on", threshold=0.80)
    return (m[0], m[1]) if m else None


def find_auto_battle_on(vision: VisionProtocol, screen: np.ndarray) -> tuple[int, int] | None:
    """Returns (x, y) coordinates of the Auto Battle button if it is currently ON (green)."""
    m = vision.find_template(screen, "btn_auto_battle_on", threshold=0.80)
    return (m[0], m[1]) if m else None


def has_auto_controls(vision: VisionProtocol, screen: np.ndarray) -> bool:
    """Checks if Auto Map or Auto Battle buttons are visible on screen."""
    return (
        find_auto_map_off(vision, screen) is not None
        or find_auto_map_on(vision, screen) is not None
        or find_auto_battle_off(vision, screen) is not None
        or find_auto_battle_on(vision, screen) is not None
    )
