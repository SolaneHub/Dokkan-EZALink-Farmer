from __future__ import annotations

import logging
import math
import re
from dataclasses import dataclass, field
from typing import Any, cast

import numpy as np

from dokkan_scouter.automation.vision import screen_finders

logger = logging.getLogger(__name__)

AGED_MEAT_STA_VALUES: dict[str, int] = {
    "S": 20,
    "M": 60,
    "L": 100,
}

MEAT_SIZES: tuple[str, str, str] = ("S", "M", "L")


@dataclass(slots=True)
class MeatItemDetection:
    """Detected Aged Meat option on the Restore STA / Aged Meat selection modal."""

    size: str
    tap_coords: tuple[int, int]
    owned_count: int | None = None
    row_y: int = 0


@dataclass(slots=True)
class RestoreStaInspection:
    """Result of inspecting any Restore STA / Aged Meat modal via templates and OCR."""

    modal_kind: str = "unknown"  # "choice", "confirm_item", "select_item", "list", "unknown"
    items: dict[str, MeatItemDetection] = field(default_factory=dict[str, MeatItemDetection])
    generic_meat_button: tuple[int, int] | None = None
    change_button: tuple[int, int] | None = None
    minus_button: tuple[int, int] | None = None
    plus_button: tuple[int, int] | None = None
    back_button: tuple[int, int] | None = None
    ok_button: tuple[int, int] | None = None
    cancel_button: tuple[int, int] | None = None
    selected_size: str | None = None
    qty_to_use: int | None = None
    current_sta: int | None = None
    max_sta: int | None = None
    after_sta: int | None = None
    needed_sta: int | None = None

    @property
    def counts(self) -> dict[str, int] | None:
        counts_map = {
            sz: item.owned_count for sz, item in self.items.items() if item.owned_count is not None
        }
        return counts_map or None


class AgedMeatPlanner:
    """
    Plans homogeneous / uniform Aged Meat consumption across S (20 STA), M (60 STA),
    and L (100 STA) without immediately draining L or M reserves and NEVER exceeding max_sta.
    """

    def __init__(self) -> None:
        self.session_used: dict[str, int] = {"S": 0, "M": 0, "L": 0}
        self.exhausted: set[str] = set()

    def mark_exhausted(self, size: str) -> None:
        if size in MEAT_SIZES:
            self.exhausted.add(size)

    def record_usage(self, sizes: list[str] | str) -> None:
        items = [sizes] if isinstance(sizes, str) else list(sizes)
        for sz in items:
            if sz in self.session_used:
                self.session_used[sz] += 1

    def choose_next_size(
        self,
        counts: dict[str, int] | None = None,
        needed_sta: int | None = None,
        runs_remaining: int | None = None,
        available_sizes: list[str] | tuple[str, ...] | None = None,
        current_sta: int | None = None,
        max_sta: int | None = None,
    ) -> str | None:
        """
        Selects the next Aged Meat size ('S', 'M', or 'L') homogeneously:
        1. Strictly excludes any meat size whose STA value would exceed `max_sta`
           (zero stamina overflow / extra allowed).
        2. If known counts exist, prioritizes the size with the largest remaining stock
           so all sizes equalize and converge together instead of draining L or M first.
        3. Breaks ties by lowest session usage count (rotating evenly S -> M -> L).
        4. On complete tie, prefers smaller size (S < M < L) to avoid unnecessary waste.
        5. On final run when <= 20 STA is needed and S is available, prefers S.
        """
        candidate_pool = list(available_sizes) if available_sizes is not None else list(MEAT_SIZES)
        avail = [sz for sz in candidate_pool if sz in MEAT_SIZES and sz not in self.exhausted]

        if current_sta is not None and max_sta is not None:
            headroom = max(0, max_sta - current_sta)
            avail = [sz for sz in avail if AGED_MEAT_STA_VALUES[sz] <= headroom]

        if not avail:
            return None

        if counts is not None:
            in_stock = [sz for sz in avail if counts.get(sz, 0) > 0]
            if not in_stock:
                return None

            if (
                runs_remaining == 1
                and needed_sta is not None
                and 0 < needed_sta <= AGED_MEAT_STA_VALUES["S"]
                and "S" in in_stock
            ):
                return "S"

            return min(
                in_stock,
                key=lambda sz: (
                    -int(counts.get(sz, 0)),
                    self.session_used.get(sz, 0),
                    MEAT_SIZES.index(sz),
                ),
            )

        # Fallback when exact stock counts are unknown: balanced round-robin across S, M, L
        return min(
            avail,
            key=lambda sz: (self.session_used.get(sz, 0), MEAT_SIZES.index(sz)),
        )

    def choose_refill_plan(
        self,
        counts: dict[str, int] | None = None,
        needed_sta: int | None = None,
        runs_remaining: int | None = None,
        available_sizes: list[str] | tuple[str, ...] | None = None,
        current_sta: int | None = None,
        max_sta: int | None = None,
        max_items: int = 5,
    ) -> list[str]:
        """
        Builds a homogeneous sequence of Aged Meat selections (up to `max_items`).
        Strictly enforces `current_sta + total_gained <= max_sta` when bounds are known.
        """
        if needed_sta is None or needed_sta <= 0:
            single = self.choose_next_size(
                counts=counts,
                needed_sta=needed_sta,
                runs_remaining=runs_remaining,
                available_sizes=available_sizes,
                current_sta=current_sta,
                max_sta=max_sta,
            )
            return [single] if single else []

        sim_counts = dict(counts) if counts is not None else None
        sim_planner = AgedMeatPlanner()
        sim_planner.session_used = dict(self.session_used)
        sim_planner.exhausted = set(self.exhausted)

        plan: list[str] = []
        gained = 0
        for _ in range(max_items):
            rem_need = needed_sta - gained
            sim_cur = (current_sta + gained) if current_sta is not None else None
            choice = sim_planner.choose_next_size(
                counts=sim_counts,
                needed_sta=rem_need,
                runs_remaining=runs_remaining,
                available_sizes=available_sizes,
                current_sta=sim_cur,
                max_sta=max_sta,
            )
            if not choice:
                break
            plan.append(choice)
            gained += AGED_MEAT_STA_VALUES[choice]
            sim_planner.record_usage(choice)
            if sim_counts is not None:
                sim_counts[choice] = max(0, sim_counts.get(choice, 0) - 1)
            if gained >= needed_sta:
                break

        return plan

    @staticmethod
    def compute_safe_quantity(
        size: str,
        current_sta: int | None,
        max_sta: int | None,
        needed_sta: int | None = None,
        owned_count: int | None = None,
    ) -> int:
        """
        Computes the exact number of items of `size` to use on the Restore STA confirm modal:
        - Always at least 1 if possible without exceeding `max_sta`.
        - Never exceeds `max_sta` (`current_sta + qty * sta_val <= max_sta`).
        - Covers `needed_sta` if known and within headroom; otherwise uses 1.
        """
        sta_val = AGED_MEAT_STA_VALUES.get(size)
        if not sta_val:
            return 0

        if current_sta is not None and max_sta is not None:
            headroom = max(0, max_sta - current_sta)
            max_qty = headroom // sta_val
            if max_qty <= 0:
                return 0
        else:
            max_qty = 99

        if owned_count is not None:
            max_qty = min(max_qty, max(0, owned_count))
        if max_qty <= 0:
            return 0

        if needed_sta is not None and needed_sta > 0:
            req_qty = math.ceil(needed_sta / sta_val)
            return min(max_qty, max(1, req_qty))

        return 1


def get_ocr_engine() -> Any:
    """Safely fetches the shared RapidOCR instance without failing if unavailable."""
    try:
        from dokkan_scouter.automation.vision import get_shared_ocr

        return get_shared_ocr()
    except Exception:
        return None


def _get_ocr_engine() -> Any:
    return get_ocr_engine()


def _detect_meat_size_from_text(text: str) -> str | None:
    """Identifies Aged Meat size ('S', 'M', 'L') from an OCR text snippet."""
    up = text.upper()
    if "STONE" in up:
        return None
    if re.search(r"\(\s*S\s*\)|\bMEAT\s*S\b|\b20\s*STA\b", up):
        return "S"
    if re.search(r"\(\s*M\s*\)|\bMEAT\s*M\b|\b60\s*STA\b", up):
        return "M"
    if re.search(r"\(\s*L\s*\)|\bMEAT\s*L\b|\b100\s*STA\b", up):
        return "L"
    return None


def _extract_owned_count(band_texts: list[str]) -> int | None:
    """Extracts owned quantity (e.g. 'x12', '×5', 'Held: 8', '0') from row OCR texts."""
    joined = " ".join(band_texts)
    cleaned = re.sub(r"\b(?:20|60|100)\s*STA\b", "", joined, flags=re.IGNORECASE)
    m_mult = re.search(r"[x×]\s*(\d{1,4})\b", cleaned, flags=re.IGNORECASE)
    if m_mult:
        return int(m_mult.group(1))
    m_owned = re.search(
        r"(?:owned|held|qty|left|have)[:\s]*(\d{1,4})\b", cleaned, flags=re.IGNORECASE
    )
    if m_owned:
        return int(m_owned.group(1))
    for txt in band_texts:
        stripped = txt.strip()
        if re.fullmatch(r"\d{1,4}", stripped) and stripped not in ("20", "60", "100"):
            return int(stripped)
    return None


def _extract_confirm_qty_from_crop(
    ocr_engine: Any,
    screen: np.ndarray | None,
    mx: int,
    px: int,
    my: int,
    w: int,
    h: int,
) -> int | None:
    """Reads the single-digit quantity inside the dark-green Item(s) to Use box when full-screen OCR skips it."""
    if ocr_engine is None or screen is None or not hasattr(screen, "shape"):
        return None
    y1 = max(0, my - int(h * 0.022))
    y2 = min(h, my + int(h * 0.022))
    x1 = min(w, mx + int(w * 0.075))
    x2 = max(x1, px - int(w * 0.075))
    if (x2 - x1) < 20 or (y2 - y1) < 12:
        return None
    crop = screen[y1:y2, x1:x2]
    if crop.size == 0 or not np.any(crop):
        return None

    for _cx, _cy, txt in _ocr_boxes(ocr_engine, crop):
        cleaned = txt.strip()
        if re.fullmatch(r"\d{1,3}", cleaned):
            return int(cleaned)

    try:
        import cv2

        upscaled = cv2.resize(crop, None, fx=2.5, fy=2.5, interpolation=cv2.INTER_CUBIC)
        for _cx, _cy, txt in _ocr_boxes(ocr_engine, upscaled):
            cleaned = txt.strip()
            if re.fullmatch(r"\d{1,3}", cleaned):
                return int(cleaned)
    except Exception as exc:
        logger.debug("Stamina OCR failed: %s", exc)
    return None


def _ocr_boxes(ocr_engine: Any, screen: np.ndarray) -> list[tuple[int, int, str]]:
    """Runs OCR and returns list of (center_x, center_y, text)."""
    if ocr_engine is None:
        return []
    try:
        results: Any
        results, _ = ocr_engine(screen)
    except Exception as e:
        logger.debug(f"OCR execution failed: {e}")
        return []
    boxes: list[tuple[int, int, str]] = []
    ocr_list: list[Any] = cast("list[Any]", results) if isinstance(results, list) else []
    for item in ocr_list:
        if not isinstance(item, (list, tuple)):
            continue
        item_seq = cast("list[Any] | tuple[Any, ...]", item)
        if len(item_seq) < 2:
            continue
        pts_raw, txt = item_seq[0], str(item_seq[1]).strip()
        if not txt or not isinstance(pts_raw, (list, tuple)):
            continue
        pts = cast("list[Any] | tuple[Any, ...]", pts_raw)
        if not pts:
            continue
        cx = int(sum(float(p[0]) for p in pts) / len(pts))
        cy = int(sum(float(p[1]) for p in pts) / len(pts))
        boxes.append((cx, cy, txt))
    return boxes


def parse_confirm_sta_requirements(
    screen: np.ndarray | None,
    ocr: Any | None = None,
) -> tuple[int | None, int | None, int | None]:
    """
    Extracts (required_sta, current_sta, max_sta) from Dokkan's 'Please Confirm' modal.
    """
    if screen is None or not hasattr(screen, "shape"):
        return (None, None, None)
    if ocr is None and not np.any(screen):
        return (None, None, None)

    ocr_engine = ocr if ocr is not None else _get_ocr_engine()
    boxes = _ocr_boxes(ocr_engine, screen)
    if not boxes:
        return (None, None, None)

    req_sta: int | None = None
    cur_sta: int | None = None
    max_sta: int | None = None

    for idx, (_cx, cy, txt) in enumerate(boxes):
        m_req = re.search(r"STA\s*Required[\s!:]*(\d{1,3})", txt, re.IGNORECASE)
        if m_req:
            req_sta = int(m_req.group(1))
        elif "STA REQUIRED" in txt.upper():
            # Sometimes number is a separate OCR box right next to "STA Required"
            for _bx, by, bt in boxes[max(0, idx - 2) : idx + 3]:
                if abs(by - cy) <= 35 and re.fullmatch(r"\d{1,3}", bt.strip()):
                    req_sta = int(bt.strip())
                    break

        m_cur = re.search(r"(\d{1,4})\s*/\s*(\d{2,4})", txt)
        if m_cur:
            cur_sta = int(m_cur.group(1))
            max_sta = int(m_cur.group(2))

    return (req_sta, cur_sta, max_sta)


def _find_modal_ok_cancel(
    vision: Any, screen: np.ndarray, h: int, y_max_ratio: float = 0.78
) -> tuple[tuple[int, int] | None, tuple[int, int] | None]:
    """Locates OK and Cancel buttons strictly within the modal popup area (ignoring dimmed background buttons)."""
    ok_btn: tuple[int, int] | None = None
    cancel_btn: tuple[int, int] | None = None

    ok_m = screen_finders.find_ok_button(vision, screen)
    if ok_m and ok_m[1] < int(h * y_max_ratio):
        ok_btn = (ok_m[0], ok_m[1])
    elif h >= 800:
        # Search upper/mid modal band explicitly if background OK won full-screen match
        band_y1, band_y2 = int(h * 0.45), int(h * y_max_ratio)
        sub_ok = screen_finders.find_ok_button(vision, screen[band_y1:band_y2, :])
        if sub_ok:
            ok_btn = (sub_ok[0], sub_ok[1] + band_y1)

    cancel_m = vision.find_template(screen, "button_cancel")
    if cancel_m:
        cancel_btn = (cancel_m[0], cancel_m[1])

    return (ok_btn, cancel_btn)


def _inspect_restore_sta_templates(
    screen: np.ndarray,
    vision: Any,
    w: int,
    h: int,
    inspection: RestoreStaInspection,
) -> None:
    """Detects Restore STA modal kind, controls, and meat icon/button templates."""
    select_hdr = vision.find_template(screen, "header_select_sta_item")
    use_meat_btn = vision.find_template(screen, "button_use_meat")
    change_btn = vision.find_template(screen, "button_change_sta_item")
    minus_btn = vision.find_template(screen, "button_meat_minus")
    plus_btn = vision.find_template(screen, "button_meat_plus")

    # On Select STA-Restoring Item modal, look for the modal's own green back button
    # (y ~ 0.62..0.77 H) so we never match a dimmed background back button lower down.
    back_btn = None
    if h >= 800:
        by1, by2 = int(h * 0.60), int(h * 0.77)
        sub_back = vision.find_template(screen[by1:by2, :], "button_back_green", threshold=0.80)
        if sub_back:
            back_btn = (sub_back[0], sub_back[1] + by1, sub_back[2])
    if back_btn is None:
        back_btn = vision.find_template(screen, "button_back_green", threshold=0.80)

    if select_hdr:
        inspection.modal_kind = "select_item"
    elif change_btn or minus_btn or plus_btn:
        inspection.modal_kind = "confirm_item"
    elif use_meat_btn:
        inspection.modal_kind = "choice"

    if change_btn:
        inspection.change_button = (change_btn[0], change_btn[1])
    if minus_btn:
        inspection.minus_button = (minus_btn[0], minus_btn[1])
    if plus_btn:
        inspection.plus_button = (plus_btn[0], plus_btn[1])
    if back_btn:
        inspection.back_button = (back_btn[0], back_btn[1])

    if use_meat_btn:
        # Target the orange 'Select' button on the lower-right of the 'Restore STA with Item' box
        select_x = int(w * 0.785)
        select_y = min(int(h * 0.65), use_meat_btn[1] + int(h * 0.056))
        inspection.generic_meat_button = (select_x, select_y)

    ok_btn, cancel_btn = _find_modal_ok_cancel(vision, screen, h)
    inspection.ok_button = ok_btn
    inspection.cancel_button = cancel_btn

    # On Screen 3 ('select_item'), match S/M/L meat icon templates immediately
    if inspection.modal_kind == "select_item":
        for sz, tmpl_name in (("S", "icon_meat_s"), ("M", "icon_meat_m"), ("L", "icon_meat_l")):
            m = vision.find_template(screen, tmpl_name, threshold=0.72)
            if m:
                inspection.items[sz] = MeatItemDetection(
                    size=sz,
                    tap_coords=(m[0], m[1]),
                    owned_count=None,
                    row_y=m[1],
                )
    else:
        for sz, tmpl_name in (
            ("S", "button_meat_s"),
            ("M", "button_meat_m"),
            ("L", "button_meat_l"),
        ):
            m = vision.find_template(screen, tmpl_name)
            if m:
                inspection.items[sz] = MeatItemDetection(
                    size=sz,
                    tap_coords=(m[0], m[1]),
                    owned_count=None,
                    row_y=m[1],
                )


def _classify_restore_sta_modal_from_ocr(
    boxes: list[tuple[int, int, str]],
    w: int,
    h: int,
    inspection: RestoreStaInspection,
) -> bool:
    """Refines modal_kind via OCR text. Returns True if modal is 'restored' (terminal)."""
    all_upper = " | ".join(bt.upper() for _, _, bt in boxes)
    if "STA HAS BEEN RESTORED" in all_upper:
        inspection.modal_kind = "restored"
        inspection.change_button = None
        inspection.minus_button = None
        inspection.plus_button = None
        if inspection.ok_button is None:
            inspection.ok_button = (w // 2, int(h * 0.556))
        return True
    if "USE ITEM(S) TO RESTORE STA" in all_upper or (
        "USE ITEM" in all_upper and "RESTORE STA?" in all_upper
    ):
        inspection.modal_kind = "confirm_use"
        inspection.change_button = None
        inspection.minus_button = None
        inspection.plus_button = None
    elif "SELECT STA-RESTORING ITEM" in all_upper:
        inspection.modal_kind = "select_item"
    elif "ITEM(S) TO USE" in all_upper or "CHANGE" in all_upper or "STA AFTER" in all_upper:
        inspection.modal_kind = "confirm_item"
    elif "RESTORE STA WITH ITEM" in all_upper:
        inspection.modal_kind = "choice"
    return False


def _parse_sta_fractions(
    boxes: list[tuple[int, int, str]],
    h: int,
) -> tuple[int | None, int | None, int | None]:
    """Parses (req_sta, frac_cur, frac_max) from modal OCR boxes."""
    req_sta: int | None = None
    frac_cur: int | None = None
    frac_max: int | None = None
    for _, cy, txt in boxes:
        if cy > int(h * 0.78):
            continue
        m_req = re.search(
            r"(?:STA\s*Required|Required\s*STA|Need)[:\s]*(\d{1,3})", txt, re.IGNORECASE
        )
        if m_req:
            req_sta = int(m_req.group(1))
        m_frac = re.search(r"(\d{1,4})\s*/\s*(\d{2,4})", txt)
        if m_frac:
            frac_cur = int(m_frac.group(1))
            frac_max = int(m_frac.group(2))
    return (req_sta, frac_cur, frac_max)


def _populate_confirm_item_inspection(
    inspection: RestoreStaInspection,
    boxes: list[tuple[int, int, str]],
    ocr_engine: Any,
    screen: np.ndarray,
    w: int,
    h: int,
    frac_cur: int | None,
    frac_max: int | None,
) -> None:
    """Extracts selected meat size, owned count, qty_to_use, and STA bounds on Screen 2."""
    for cx, cy, txt in boxes:
        if cy > int(h * 0.78):
            continue
        sz = _detect_meat_size_from_text(txt)
        if sz is not None and inspection.selected_size is None:
            inspection.selected_size = sz
        if txt.strip().upper() == "CHANGE" and inspection.change_button is None:
            inspection.change_button = (cx, cy)

    if inspection.change_button is None:
        inspection.change_button = (int(w * 0.782), int(h * 0.427))
    if inspection.minus_button is None:
        inspection.minus_button = (int(w * 0.305), int(h * 0.531))
    if inspection.plus_button is None:
        inspection.plus_button = (int(w * 0.695), int(h * 0.531))

    my = inspection.minus_button[1]
    mx = inspection.minus_button[0]
    px = inspection.plus_button[0]
    for cx, cy, txt in boxes:
        if abs(cy - my) <= int(h * 0.03) and mx < cx < px and re.fullmatch(r"\d{1,3}", txt.strip()):
            inspection.qty_to_use = int(txt.strip())
            break
    if inspection.qty_to_use is None:
        inspection.qty_to_use = _extract_confirm_qty_from_crop(ocr_engine, screen, mx, px, my, w, h)

    for cx, cy, txt in boxes:
        if "OWNED" in txt.upper():
            m_own = re.search(r"OWNED[:\s]*(\d{1,4})", txt, re.IGNORECASE)
            if m_own:
                if inspection.selected_size:
                    inspection.items[inspection.selected_size] = MeatItemDetection(
                        size=inspection.selected_size,
                        tap_coords=inspection.plus_button,
                        owned_count=int(m_own.group(1)),
                        row_y=cy,
                    )
            else:
                for bx, by, bt in boxes:
                    if (
                        abs(by - cy) <= int(h * 0.03)
                        and bx > cx
                        and re.fullmatch(r"\d{1,4}", bt.strip())
                    ):
                        if inspection.selected_size:
                            inspection.items[inspection.selected_size] = MeatItemDetection(
                                size=inspection.selected_size,
                                tap_coords=inspection.plus_button,
                                owned_count=int(bt.strip()),
                                row_y=cy,
                            )
                        break

    if frac_cur is not None and frac_max is not None:
        inspection.after_sta = frac_cur
        inspection.max_sta = frac_max
        if inspection.selected_size and inspection.qty_to_use is not None:
            gained = inspection.qty_to_use * AGED_MEAT_STA_VALUES[inspection.selected_size]
            inspection.current_sta = max(0, frac_cur - gained)


def _populate_select_item_inspection(
    inspection: RestoreStaInspection,
    boxes: list[tuple[int, int, str]],
    w: int,
    h: int,
) -> None:
    """Pairs S/M/L icons with ×N counts (or positional fallback) on Screen 3."""
    count_boxes: list[tuple[int, int, int]] = []
    for cx, cy, txt in boxes:
        if int(h * 0.42) <= cy <= int(h * 0.56):
            m_cnt = re.search(r"[x×]\s*(\d{1,4})\b", txt, re.IGNORECASE)
            if m_cnt:
                count_boxes.append((cx, cy, int(m_cnt.group(1))))

    if inspection.items:
        for item in inspection.items.values():
            ix, iy = item.tap_coords
            best_cnt: int | None = None
            best_dist = 10**9
            for cx, cy, val in count_boxes:
                if cy > iy and abs(cx - ix) <= int(w * 0.10) and (cy - iy) <= int(h * 0.10):
                    d = abs(cx - ix) + (cy - iy)
                    if d < best_dist:
                        best_dist = d
                        best_cnt = val
            item.owned_count = best_cnt
    elif count_boxes:
        count_boxes.sort(key=lambda c: c[0])
        for sz, (cx, cy, val) in zip(MEAT_SIZES, count_boxes, strict=False):
            inspection.items[sz] = MeatItemDetection(
                size=sz,
                tap_coords=(cx, cy - int(h * 0.045)),
                owned_count=val,
                row_y=cy - int(h * 0.045),
            )


def _populate_legacy_list_inspection(
    inspection: RestoreStaInspection,
    boxes: list[tuple[int, int, str]],
    stone_ys: list[int],
    w: int,
    h: int,
    req_sta: int | None,
    frac_cur: int | None,
    frac_max: int | None,
) -> None:
    """Parses legacy/generic 'list' layout with horizontal Aged Meat (S/M/L) rows."""
    band_tol = max(30, int(h * 0.05))
    if frac_cur is not None and frac_max is not None:
        inspection.current_sta = frac_cur
        inspection.max_sta = frac_max
        if req_sta is not None and req_sta > frac_cur:
            inspection.needed_sta = req_sta - frac_cur

    for cx, cy, txt in boxes:
        sz = _detect_meat_size_from_text(txt)
        if sz is None:
            up = txt.upper()
            if (
                "AGED MEAT" in up
                and (not stone_ys or cy > max(stone_ys) + int(h * 0.05))
                and inspection.generic_meat_button is None
            ):
                inspection.generic_meat_button = (cx, cy)
            continue

        if any(abs(cy - sy) <= band_tol for sy in stone_ys):
            continue

        band_entries = [(bx, by, bt) for (bx, by, bt) in boxes if abs(by - cy) <= band_tol]
        band_texts = [bt for _, _, bt in band_entries]
        owned = _extract_owned_count(band_texts)

        tap_pt: tuple[int, int] | None = None
        has_action_btn = False
        for bx, by, bt in band_entries:
            if bx > cx and bt.strip().upper() in ("+", "USE", "SELECT"):
                tap_pt = (bx, by)
                has_action_btn = True
                break
        if tap_pt is None:
            tap_pt = (
                (int(w * 0.78), cy)
                if sz not in inspection.items
                else inspection.items[sz].tap_coords
            )

        if sz in inspection.items:
            if owned is not None:
                inspection.items[sz].owned_count = owned
        else:
            inspection.items[sz] = MeatItemDetection(
                size=sz,
                tap_coords=tap_pt,
                owned_count=owned,
                row_y=cy,
            )

        if has_action_btn or len(inspection.items) >= 2:
            inspection.modal_kind = "list"


def inspect_restore_sta_screen(
    screen: np.ndarray | None,
    vision: Any,
    ocr: Any | None = None,
) -> RestoreStaInspection:
    """
    Inspects any Restore STA / Aged Meat modal using templates and OCR:
    - Screen 1 ('choice'): 'Restore STA with Dragon Stone' vs 'Restore STA with Item'
    - Screen 2 ('confirm_item'): 'Restore STA' with selected item, 'Change', '-', '+', 'STA After Restoration'
    - Screen 3 ('select_item'): 'Select STA-Restoring Item' with S, M, L icons and ×count labels
    - Legacy ('list'): single dialog listing Aged Meat (S/M/L) rows directly
    Explicitly avoids the Dragon Stone section.
    """
    inspection = RestoreStaInspection()
    if screen is None or not hasattr(screen, "shape"):
        return inspection

    h, w = screen.shape[:2]
    _inspect_restore_sta_templates(screen, vision, w, h, inspection)

    # Skip OCR on completely blank all-zero synthetic test frames
    if ocr is None and not np.any(screen):
        return inspection

    ocr_engine = ocr if ocr is not None else _get_ocr_engine()
    boxes = _ocr_boxes(ocr_engine, screen)
    if not boxes:
        return inspection

    if _classify_restore_sta_modal_from_ocr(boxes, w, h, inspection):
        return inspection

    stone_ys = [
        cy
        for _, cy, txt in boxes
        if "DRAGON STONE" in txt.upper() or txt.upper().strip() == "STONE"
    ]
    req_sta, frac_cur, frac_max = _parse_sta_fractions(boxes, h)

    if inspection.modal_kind == "choice":
        if frac_cur is not None and frac_max is not None:
            inspection.current_sta = frac_cur
            inspection.max_sta = frac_max
            if req_sta is not None and req_sta > frac_cur:
                inspection.needed_sta = req_sta - frac_cur

        if inspection.generic_meat_button is None:
            for _cx, cy, txt in boxes:
                up = txt.upper()
                if ("RESTORE" in up and "ITEM" in up and "STONE" not in up) or (
                    "AGED MEAT" in up and (not stone_ys or cy > max(stone_ys) + int(h * 0.05))
                ):
                    inspection.generic_meat_button = (int(w * 0.785), cy + int(h * 0.089))
                    break
        return inspection

    if inspection.modal_kind == "confirm_use":
        if frac_cur is not None and frac_max is not None:
            inspection.after_sta = frac_cur
            inspection.max_sta = frac_max
        return inspection

    if inspection.modal_kind == "confirm_item":
        _populate_confirm_item_inspection(
            inspection, boxes, ocr_engine, screen, w, h, frac_cur, frac_max
        )
        return inspection

    if inspection.modal_kind == "select_item":
        _populate_select_item_inspection(inspection, boxes, w, h)
        return inspection

    _populate_legacy_list_inspection(inspection, boxes, stone_ys, w, h, req_sta, frac_cur, frac_max)
    return inspection
