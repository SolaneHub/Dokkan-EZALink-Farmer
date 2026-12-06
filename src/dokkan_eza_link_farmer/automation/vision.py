import contextlib
import logging
import os
from collections.abc import Callable, Generator
from typing import Any, ClassVar, Protocol, runtime_checkable

import cv2
import numpy as np

from dokkan_eza_link_farmer.core.system_tools import get_resource_path

logger = logging.getLogger(__name__)

SHARED_OCR_CACHE: dict[str, Any] = {}
_ocr_cache = SHARED_OCR_CACHE


def get_shared_ocr() -> Any:
    """Returns a single shared, lazy RapidOCR engine instance across the application."""
    if SHARED_OCR_CACHE.get("instance") is None:
        try:
            from rapidocr_onnxruntime import RapidOCR

            SHARED_OCR_CACHE["instance"] = RapidOCR()
            logger.info("RapidOCR engine initialized successfully.")
        except Exception:
            logger.exception("Failed to initialize RapidOCR engine")
    return SHARED_OCR_CACHE.get("instance")


@runtime_checkable
class VisionProtocol(Protocol):
    """Structural protocol for Vision implementations and lightweight test fakes."""

    def frame_context(self, screen: np.ndarray) -> Any: ...

    def find_template(
        self,
        screen: np.ndarray,
        template_name: str,
        threshold: float | None = None,
        scales: list[float] | None = None,
    ) -> tuple[int, int, float] | None: ...

    def find_ok_button(
        self, screen: np.ndarray, threshold: float = 0.80
    ) -> tuple[int, int, float] | None: ...

    def find_attempt_again_button(self, screen: np.ndarray) -> tuple[int, int] | None: ...

    def find_any_template(
        self,
        screen: np.ndarray,
        template_names: list[str],
        threshold: float | None = None,
    ) -> tuple[str, int, int, float] | None: ...

    def has_auto_controls(self, screen: np.ndarray) -> bool: ...

    def find_auto_map_off(self, screen: np.ndarray) -> tuple[int, int] | None: ...

    def find_auto_battle_off(self, screen: np.ndarray) -> tuple[int, int] | None: ...

    def load_template(self, template_name: str) -> np.ndarray | None: ...

    def load_image(self, path: str) -> np.ndarray | None: ...

    def find_all_templates(
        self,
        screen: np.ndarray,
        template_name: str,
        threshold: float = 0.78,
        min_distance: int = 80,
    ) -> list[tuple[int, int, float]]: ...

    def find_banner_on_screen(
        self,
        screen: np.ndarray | None,
        banner_img: np.ndarray | None,
        threshold: float = 0.72,
        scales: list[float] | None = None,
    ) -> tuple[int, int, float] | None: ...

    def is_filter_dialog_open(self, screen: np.ndarray) -> bool: ...

    def get_link_level_filter_status(self, screen: np.ndarray) -> dict[str, Any]: ...

    def get_team_slots_in_box(self, screen: np.ndarray) -> list[int]: ...

    def find_stage_saiyan_training(self, screen: np.ndarray) -> tuple[int, int] | None: ...

    def find_deck_remove_all(self, screen: np.ndarray) -> tuple[int, int] | None: ...

    def find_yellow_sort_button(self, screen: np.ndarray) -> tuple[int, int] | None: ...

    def is_filter_released_selected(self, screen: np.ndarray) -> bool: ...

    def is_filter_ur_selected(self, screen: np.ndarray) -> bool: ...

    def is_filter_lr_selected(self, screen: np.ndarray) -> bool: ...

    def get_filter_ur_coords(self, screen: np.ndarray) -> tuple[int, int]: ...

    def get_filter_lr_coords(self, screen: np.ndarray) -> tuple[int, int]: ...

    def find_quest_button(self, screen: np.ndarray) -> tuple[int, int] | None: ...

    def find_badge_area_39(self, screen: np.ndarray) -> tuple[int, int] | None: ...

    def find_badge_area_35(self, screen: np.ndarray) -> tuple[int, int] | None: ...

    def find_stage_area39_3(self, screen: np.ndarray) -> tuple[int, int] | None: ...

    def find_stage_area35_1(self, screen: np.ndarray) -> tuple[int, int] | None: ...

    def find_chapter_6(self, screen: np.ndarray) -> tuple[int, int] | None: ...

    def get_top_box_card_coords(
        self, screen: np.ndarray, count: int = 6
    ) -> list[tuple[int, int]]: ...

    def find_first_unselected_card(self, screen: np.ndarray) -> tuple[int, int]: ...


class Vision:
    """Handles Computer Vision, template matching, and UI element detection for Dokkan."""

    @staticmethod
    def save_frame(image: np.ndarray, output_path: str) -> str:
        """Saves an image frame (BGR numpy array) to disk at output_path."""
        parent = os.path.dirname(os.path.abspath(output_path))
        if parent:
            os.makedirs(parent, exist_ok=True)
        cv2.imwrite(output_path, image)
        return output_path

    @staticmethod
    def load_banner_template(banner_path: str) -> np.ndarray | None:
        """Loads a banner image from disk as a BGR numpy array."""
        if not os.path.exists(banner_path):
            return None
        img = cv2.imread(banner_path, cv2.IMREAD_UNCHANGED)
        if img is None:
            return None
        if len(img.shape) == 3 and img.shape[2] == 4:
            return img[:, :, :3]
        return img

    def __init__(
        self,
        template_dir: str = "templates/glb",
        default_threshold: float = 0.78,
        template_loader: Callable[[str], np.ndarray | None] | None = None,
    ) -> None:
        self.template_dir = (
            template_dir if os.path.isabs(template_dir) else get_resource_path(template_dir)
        )
        self.default_threshold = default_threshold
        self._template_loader = template_loader
        self._template_cache: dict[str, np.ndarray | None] = {}
        self._template_small_cache: dict[str, np.ndarray | None] = {}
        self._template_map: dict[str, str] = {}
        self._active_frame_id: int | None = None
        self._active_frame_half: np.ndarray | None = None
        os.makedirs(self.template_dir, exist_ok=True)
        self.refresh_template_index()

    @contextlib.contextmanager
    def frame_context(self, screen: np.ndarray) -> Generator[np.ndarray | None, None, None]:
        """Precomputes the 0.5x downscaled frame once for all template matches on this screen."""
        prev_id = self._active_frame_id
        prev_half = self._active_frame_half
        s_h, s_w = screen.shape[:2]
        frame_id = id(screen)
        if prev_id == frame_id and prev_half is not None:
            yield prev_half
            return
        half: np.ndarray | None = None
        if s_h >= 240 and s_w >= 400:
            contiguous = screen if screen.flags.c_contiguous else np.ascontiguousarray(screen)
            resized = cv2.resize(contiguous, (s_w // 2, s_h // 2), interpolation=cv2.INTER_LINEAR)
            half = cv2.cvtColor(resized, cv2.COLOR_BGR2GRAY) if resized.ndim == 3 else resized
        self._active_frame_id = frame_id
        self._active_frame_half = half
        try:
            yield half
        finally:
            self._active_frame_id = prev_id
            self._active_frame_half = prev_half

    def refresh_template_index(self) -> None:
        """Scans the template directory recursively and maps template names to file paths."""
        self._template_map.clear()
        self._template_small_cache.clear()
        if not os.path.exists(self.template_dir):
            return

        for root, _, files in os.walk(self.template_dir):
            for file in files:
                if file.lower().endswith((".png", ".jpg", ".jpeg")):
                    full_path = os.path.abspath(os.path.join(root, file))
                    rel_path = os.path.relpath(full_path, self.template_dir).replace("\\", "/")
                    name_without_ext = os.path.splitext(file)[0]
                    rel_without_ext = os.path.splitext(rel_path)[0]

                    # Map multiple lookup keys for seamless compatibility:
                    # 1. Base filename with ext: "button_ok.png"
                    # 2. Base filename without ext: "button_ok"
                    # 3. Relative path with ext: "buttons/button_ok.png"
                    # 4. Relative path without ext: "buttons/button_ok"
                    self._template_map[file] = full_path
                    self._template_map[name_without_ext] = full_path
                    self._template_map[rel_path] = full_path
                    self._template_map[rel_without_ext] = full_path

    def list_templates_by_category(self) -> dict[str, list[str]]:
        """Returns a dict of subfolder categories and their template filenames."""
        categories: dict[str, list[str]] = {}
        for root, _, files in os.walk(self.template_dir):
            cat = os.path.relpath(root, self.template_dir).replace("\\", "/")
            if cat == ".":
                cat = "root"
            img_files = [f for f in sorted(files) if f.lower().endswith((".png", ".jpg", ".jpeg"))]
            if img_files:
                categories[cat] = img_files
        return categories

    def register_template(self, template_name: str, image: np.ndarray | None) -> None:
        """Registers an in-memory template image by name, bypassing disk lookup."""
        norm_key = template_name.replace("\\", "/")
        self._template_cache[template_name] = image
        self._template_cache[norm_key] = image
        self._template_small_cache.pop(template_name, None)
        self._template_small_cache.pop(norm_key, None)

    def load_image(self, path: str) -> np.ndarray | None:
        """Loads an image from disk with unchanged channels, returning None if unreadable."""
        return cv2.imread(path, cv2.IMREAD_UNCHANGED)

    def load_template(self, template_name: str) -> np.ndarray | None:
        """Loads and caches a template image from disk, supporting nested category subfolders."""
        # Check cache first
        if template_name in self._template_cache:
            return self._template_cache[template_name]

        norm_key = template_name.replace("\\", "/")
        if norm_key in self._template_cache:
            return self._template_cache[norm_key]

        if self._template_loader is not None:
            img = self._template_loader(template_name)
            self._template_cache[template_name] = img
            self._template_cache[norm_key] = img
            return img

        # Look up in indexed mapping
        path = self._template_map.get(norm_key)
        if not path and not norm_key.endswith((".png", ".jpg", ".jpeg")):
            path = self._template_map.get(norm_key + ".png")

        # Fallback to direct path in template_dir
        if not path:
            candidate = os.path.join(self.template_dir, norm_key)
            if not candidate.endswith((".png", ".jpg", ".jpeg")):
                candidate += ".png"
            if os.path.exists(candidate):
                path = candidate

        if not path or not os.path.exists(path):
            self._template_cache[template_name] = None
            self._template_cache[norm_key] = None
            return None

        # Check if already cached by resolved path
        if path in self._template_cache:
            img = self._template_cache[path]
            self._template_cache[template_name] = img
            return img

        img = cv2.imread(path, cv2.IMREAD_COLOR)
        self._template_cache[path] = img
        self._template_cache[template_name] = img
        self._template_cache[norm_key] = img
        return img

    # Prior vertical regions of interest (ymin_ratio, ymax_ratio) for common templates
    # to avoid scanning unnecessary parts of tall mobile screens (e.g. 1080x2400)
    TEMPLATE_VERTICAL_ROIS: ClassVar[dict[str, tuple[float, float]]] = {
        "button_start": (0.60, 0.98),
        "button_confirm_formation": (0.50, 0.98),
        "button_deck_remove_all": (0.15, 0.45),
        "button_team_formation": (0.30, 0.55),
        "tag_sort_released": (0.75, 1.0),
        "btn_released_selected": (0.15, 0.55),
        "header_link_skill_level": (0.30, 0.60),
        "button_remove_all": (0.55, 0.85),
        "button_ok": (0.35, 0.98),
        "button_attempt_again": (0.60, 0.95),
        "button_cancel": (0.45, 0.85),
        "button_close": (0.45, 0.85),
        "button_back_green": (0.70, 0.98),
        "button_dont_send": (0.50, 0.85),
        "popup_friend_request": (0.20, 0.50),
        "popup_stamina_empty": (0.18, 0.55),
        "header_restore_sta": (0.18, 0.45),
        "header_select_sta_item": (0.20, 0.45),
        "button_use_meat": (0.40, 0.70),
        "button_change_sta_item": (0.35, 0.55),
        "button_meat_minus": (0.45, 0.62),
        "button_meat_plus": (0.45, 0.62),
        "icon_meat_s": (0.35, 0.60),
        "icon_meat_m": (0.35, 0.60),
        "icon_meat_l": (0.35, 0.60),
        "popup_game_over": (0.25, 0.60),
        "header_character_list": (0.05, 0.25),
        "header_team_formation": (0.05, 0.25),
        "header_clear": (0.10, 0.40),
        "header_rewards": (0.10, 0.40),
        "header_select_friend": (0.05, 0.25),
        "button_friend_refresh": (0.10, 0.75),
        "button_friend_auto": (0.10, 0.75),
        "diff_super": (0.25, 0.65),
        "diff_z_hard": (0.30, 0.70),
        "diff_super2": (0.20, 0.60),
        "stage_saiyan_training": (0.20, 0.55),
        "button_boost_off": (0.45, 0.95),
        "button_battle_menu": (0.0, 0.20),
        "button_auto_battle": (0.0, 0.20),
        "battle_auto_on": (0.0, 0.20),
        "battle_auto_off": (0.0, 0.20),
        "button_item": (0.75, 1.0),
        "battle_speed_2x": (0.75, 1.0),
        "battle_speed_1x": (0.75, 1.0),
        "btn_auto_map_off": (0.78, 0.96),
        "btn_auto_map_on": (0.78, 0.96),
        "btn_auto_battle_off": (0.78, 0.96),
        "btn_auto_battle_on": (0.78, 0.96),
        "map_auto_on": (0.78, 0.96),
        "map_auto_off": (0.78, 0.96),
        "button_eza_battle_info": (0.60, 0.95),
        "button_eza_select_lv": (0.60, 0.95),
        "button_eza_fight": (0.70, 0.98),
        "text_eza_fight": (0.70, 0.98),
        "tag_lv_999": (0.15, 0.98),
        "tag_next_lv": (0.15, 0.98),
        "num_999": (0.15, 0.98),
        "badge_area_39": (0.15, 0.85),
        "badge_area_35": (0.15, 0.85),
        "stage_area39_3": (0.15, 0.85),
        "stage_area35_1": (0.15, 0.85),
        "text_chapter_6": (0.05, 0.35),
        "button_quest": (0.30, 0.60),
    }

    def find_template(
        self,
        screen: np.ndarray,
        template_name: str,
        threshold: float | None = None,
        scales: list[float] | None = None,
    ) -> tuple[int, int, float] | None:
        """
        Locates a template on the screen using multi-scale template matching.
        Returns: (center_x, center_y, max_val) or None
        """
        if scales is None:
            scales = [0.85, 0.9, 0.95, 1.0, 1.05, 1.1, 1.15]
        template = self.load_template(template_name)
        if template is None:
            return None

        # Ensure contiguous screen array for zero-overhead OpenCV processing
        if not screen.flags.c_contiguous:
            screen = np.ascontiguousarray(screen)

        thresh = threshold if threshold is not None else self.default_threshold
        t_h, t_w = template.shape[:2]
        s_h, s_w = screen.shape[:2]

        # Prior vertical ROI optimization: crop vertical scan area if known a priori
        clean_name = os.path.splitext(os.path.basename(template_name))[0]
        y_offset = 0
        search_img = screen
        if s_h >= 1600 and clean_name in self.TEMPLATE_VERTICAL_ROIS:
            ymin_r, ymax_r = self.TEMPLATE_VERTICAL_ROIS[clean_name]
            y1 = max(0, int(s_h * ymin_r))
            y2 = min(s_h, int(s_h * ymax_r))
            if (y2 - y1) >= t_h and s_w >= t_w:
                search_img = screen[y1:y2, :]
                y_offset = y1

        curr_h, curr_w = search_img.shape[:2]

        # 0. Fast downscaled grayscale pyramid candidate check on large frames (< 5ms)
        if curr_h >= 240 and curr_w >= 400 and t_w >= 30 and t_h >= 30:
            if clean_name not in self._template_small_cache:
                resized_t = cv2.resize(
                    template, (t_w // 2, t_h // 2), interpolation=cv2.INTER_LINEAR
                )
                self._template_small_cache[clean_name] = (
                    cv2.cvtColor(resized_t, cv2.COLOR_BGR2GRAY)
                    if resized_t.ndim == 3
                    else resized_t
                )
            tmpl_s = self._template_small_cache[clean_name]
            if (
                tmpl_s is not None
                and tmpl_s.shape[0] <= curr_h // 2
                and tmpl_s.shape[1] <= curr_w // 2
            ):
                cached_half = (
                    self._active_frame_half if self._active_frame_id == id(screen) else None
                )
                if cached_half is not None:
                    if y_offset > 0:
                        y1_h = y_offset // 2
                        y2_h = (y_offset + curr_h) // 2
                        img_s = cached_half[y1_h:y2_h, :]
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
                    _, max_s, _, loc_s = cv2.minMaxLoc(res_s)
                    if max_s >= thresh - 0.20:
                        cand_x = loc_s[0] * 2
                        cand_y = loc_s[1] * 2
                        pad = 16
                        sub_x1 = max(0, cand_x - pad)
                        sub_y1 = max(0, cand_y - pad)
                        sub_x2 = min(curr_w, cand_x + t_w + pad)
                        sub_y2 = min(curr_h, cand_y + t_h + pad)
                        patch = search_img[sub_y1:sub_y2, sub_x1:sub_x2]
                        if patch.shape[0] >= t_h and patch.shape[1] >= t_w:
                            res_p = cv2.matchTemplate(patch, template, cv2.TM_CCOEFF_NORMED)
                            _, max_val, _, max_loc = cv2.minMaxLoc(res_p)
                            if max_val >= thresh:
                                center_x = sub_x1 + max_loc[0] + t_w // 2
                                center_y = sub_y1 + y_offset + max_loc[1] + t_h // 2
                                return (int(center_x), int(center_y), float(max_val))
                    elif y_offset > 0 and s_h >= 240 and s_w >= 400:
                        if cached_half is not None:
                            img_s_full = cached_half
                        else:
                            resized_full = cv2.resize(
                                screen, (s_w // 2, s_h // 2), interpolation=cv2.INTER_LINEAR
                            )
                            img_s_full = (
                                cv2.cvtColor(resized_full, cv2.COLOR_BGR2GRAY)
                                if resized_full.ndim == 3
                                else resized_full
                            )
                        res_s_full = cv2.matchTemplate(img_s_full, tmpl_s, cv2.TM_CCOEFF_NORMED)
                        _, max_s_full, _, loc_s_full = cv2.minMaxLoc(res_s_full)
                        if max_s_full >= thresh - 0.20:
                            cand_x = loc_s_full[0] * 2
                            cand_y = loc_s_full[1] * 2
                            pad = 16
                            sub_x1 = max(0, cand_x - pad)
                            sub_y1 = max(0, cand_y - pad)
                            sub_x2 = min(s_w, cand_x + t_w + pad)
                            sub_y2 = min(s_h, cand_y + t_h + pad)
                            patch = screen[sub_y1:sub_y2, sub_x1:sub_x2]
                            if patch.shape[0] >= t_h and patch.shape[1] >= t_w:
                                res_p = cv2.matchTemplate(patch, template, cv2.TM_CCOEFF_NORMED)
                                _, max_val, _, max_loc = cv2.minMaxLoc(res_p)
                                if max_val >= thresh:
                                    center_x = sub_x1 + max_loc[0] + t_w // 2
                                    center_y = sub_y1 + max_loc[1] + t_h // 2
                                    return (int(center_x), int(center_y), float(max_val))
                        return None
                    else:
                        return None

        # 1. Check 1.0 scale first for instant matching on native resolution
        if t_w <= curr_w and t_h <= curr_h:
            res = cv2.matchTemplate(search_img, template, cv2.TM_CCOEFF_NORMED)
            _, max_val, _, max_loc = cv2.minMaxLoc(res)
            if max_val >= thresh:
                center_x = max_loc[0] + t_w // 2
                center_y = max_loc[1] + y_offset + t_h // 2
                return (int(center_x), int(center_y), float(max_val))
            best_val = max_val
            best_loc = max_loc
        else:
            best_val = -1.0
            best_loc = None

        # Fallback to full screen if ROI search missed with scale 1.0 (e.g. unexpected layout / test canvas)
        if best_val < 0.65 and y_offset > 0 and t_w <= s_w and t_h <= s_h:
            res_full = cv2.matchTemplate(screen, template, cv2.TM_CCOEFF_NORMED)
            _, max_f, _, loc_f = cv2.minMaxLoc(res_full)
            if max_f >= thresh:
                center_x = loc_f[0] + t_w // 2
                center_y = loc_f[1] + t_h // 2
                return (int(center_x), int(center_y), float(max_f))
            if max_f > best_val:
                best_val = max_f
                best_loc = loc_f
                search_img = screen
                curr_h, curr_w = s_h, s_w
                y_offset = 0

        best_w, best_h = t_w, t_h

        # 2. Multi-scale fallback only if native scale showed plausible candidate (>= 0.65)
        if best_val >= 0.65:
            for scale in scales:
                if scale == 1.0:
                    continue
                scaled_w = int(t_w * scale)
                scaled_h = int(t_h * scale)

                if scaled_w > curr_w or scaled_h > curr_h or scaled_w < 10 or scaled_h < 10:
                    continue

                scaled_template = cv2.resize(
                    template, (scaled_w, scaled_h), interpolation=cv2.INTER_AREA
                )
                res = cv2.matchTemplate(search_img, scaled_template, cv2.TM_CCOEFF_NORMED)
                _, max_val, _, max_loc = cv2.minMaxLoc(res)

                if max_val > best_val:
                    best_val = max_val
                    best_loc = max_loc
                    best_w, best_h = scaled_w, scaled_h
                    if best_val >= thresh:
                        break

        if best_val >= thresh and best_loc is not None:
            center_x = best_loc[0] + best_w // 2
            center_y = best_loc[1] + y_offset + best_h // 2
            return (int(center_x), int(center_y), float(best_val))

        return None

    def find_all_templates(
        self,
        screen: np.ndarray,
        template_name: str,
        threshold: float = 0.78,
        min_distance: int = 80,
    ) -> list[tuple[int, int, float]]:
        """
        Finds all occurrences of a template on screen, filtered by non-maximum suppression.
        Returns: list of (center_x, center_y, confidence)
        """
        template = self.load_template(template_name)
        if template is None:
            return []

        s_h, s_w = screen.shape[:2]
        t_h, t_w = template.shape[:2]
        if t_w > s_w or t_h > s_h:
            return []

        res = cv2.matchTemplate(screen, template, cv2.TM_CCOEFF_NORMED)
        loc = np.where(res >= threshold)

        candidates: list[tuple[int, int, float]] = [
            (pt[0] + t_w // 2, pt[1] + t_h // 2, float(res[pt[1], pt[0]]))
            for pt in zip(*loc[::-1], strict=False)
        ]

        if not candidates:
            return []

        # Sort candidates descending by confidence
        candidates.sort(key=lambda c: c[2], reverse=True)

        filtered: list[tuple[int, int, float]] = []
        for c in candidates:
            if not any(
                abs(c[0] - f[0]) < min_distance and abs(c[1] - f[1]) < min_distance
                for f in filtered
            ):
                filtered.append(c)

        return filtered

    def find_ok_button(
        self, screen: np.ndarray, threshold: float = 0.80
    ) -> tuple[int, int, float] | None:
        """
        Finds OK button. If a modal dialog OK button is present (between 40% and 75% Y),
        returns that modal OK button with priority to dismiss the dialog.
        Otherwise returns the bottom results OK button (80-95% Y).
        """
        template = self.load_template("button_ok")
        if template is None:
            return None

        # Ensure contiguous screen array for zero-overhead OpenCV processing
        if not screen.flags.c_contiguous:
            screen = np.ascontiguousarray(screen)

        s_h, s_w = screen.shape[:2]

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
            if "button_ok" not in self._template_small_cache:
                self._template_small_cache["button_ok"] = cv2.resize(
                    template,
                    (template.shape[1] // 2, template.shape[0] // 2),
                    interpolation=cv2.INTER_LINEAR,
                )
            tmpl_s = self._template_small_cache["button_ok"]
            if (
                tmpl_s is not None
                and tmpl_s.shape[0] <= curr_h // 2
                and tmpl_s.shape[1] <= curr_w // 2
            ):
                img_s = cv2.resize(
                    search_img, (curr_w // 2, curr_h // 2), interpolation=cv2.INTER_LINEAR
                )
                res_s = cv2.matchTemplate(img_s, tmpl_s, cv2.TM_CCOEFF_NORMED)
                _, max_s, _, _ = cv2.minMaxLoc(res_s)
                if max_s < threshold - 0.20:
                    return None

        res = cv2.matchTemplate(search_img, template, cv2.TM_CCOEFF_NORMED)
        loc = np.where(res >= threshold)

        candidates: list[tuple[int, int, float]] = [
            (pt[0], pt[1] + y_offset, float(res[pt[1], pt[0]]))
            for pt in zip(*loc[::-1], strict=False)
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

        if not matches:
            return None

        # Separate into modal popup OK (40% to 75% Y) and bottom OK (> 75% Y)
        modal_matches = [m for m in matches if 0.40 <= (m[1] / s_h) <= 0.75]
        if modal_matches:
            modal_matches.sort(key=lambda x: x[2], reverse=True)
            best = modal_matches[0]
            return (int(best[0]), int(best[1]), float(best[2]))

        bottom_matches = [m for m in matches if (m[1] / s_h) > 0.75]
        if bottom_matches:
            bottom_matches.sort(key=lambda x: x[2], reverse=True)
            best = bottom_matches[0]
            return (int(best[0]), int(best[1]), float(best[2]))

        matches.sort(key=lambda x: x[2], reverse=True)
        best = matches[0]
        return (int(best[0]), int(best[1]), float(best[2]))

    def find_attempt_again_button(
        self, screen: np.ndarray, ok_match: tuple[int, int, float] | tuple[int, int] | None = None
    ) -> tuple[int, int] | None:
        """
        Detects the 'Attempt Again' button on the stage results / clear screen.
        Checks:
        1. Template 'button_attempt_again' if present (primary match).
        2. Geometry of bottom OK button:
           - In modern Dokkan, 'Attempt Again' is on the left (~0.28 * w) and 'OK' is on the right (~0.72 * w).
           - If OK button is right-shifted (> 0.58 * w), returns left coordinate (~0.28 * w).
           - If OK button is left-shifted (< 0.42 * w), returns right coordinate (~0.72 * w).
        Returns (x, y) coordinates of the 'Attempt Again' button, or None if single centered OK.
        """
        # 1. Template match
        m = self.find_template(screen, "button_attempt_again", threshold=0.75)
        if m:
            return (m[0], m[1])

        # 2. Bottom OK geometry fallback
        s_h, s_w = screen.shape[:2]
        if ok_match is None:
            ok_match = self.find_ok_button(screen)
        if ok_match:
            ok_x, ok_y = ok_match[0], ok_match[1]
            if (ok_y / s_h) > 0.75:
                if (ok_x / s_w) > 0.58:
                    return (int(s_w * 0.28), ok_y)
                if (ok_x / s_w) < 0.42:
                    return (int(s_w * 0.72), ok_y)

        return None

    def find_any_template(
        self, screen: np.ndarray, template_names: list[str], threshold: float | None = None
    ) -> tuple[str, int, int, float] | None:
        """Tests multiple templates and returns the first match found with (name, x, y, conf)."""
        for name in template_names:
            match = self.find_template(screen, name, threshold)
            if match:
                return (name, match[0], match[1], match[2])
        return None

    def save_template_crop(
        self,
        screen: np.ndarray,
        box: tuple[int, int, int, int],
        name: str,
        category: str | None = None,
    ) -> str:
        """
        Saves a cropped region as a template file for future matching.
        box: (x, y, width, height)
        """
        x, y, w, h = box
        crop = screen[y : y + h, x : x + w]
        if not name.endswith(".png"):
            name += ".png"

        if category:
            target_dir = os.path.join(self.template_dir, category)
            os.makedirs(target_dir, exist_ok=True)
            path = os.path.join(target_dir, name)
        else:
            path = os.path.join(self.template_dir, name)

        cv2.imwrite(path, crop)
        # Refresh index and clear cache for this template
        self.refresh_template_index()
        self._template_cache.pop(name, None)
        self._template_cache.pop(os.path.splitext(name)[0], None)
        self._template_cache.pop(path, None)
        return path

    @staticmethod
    def get_dominant_color_in_rect(
        screen: np.ndarray, x1: int, y1: int, x2: int, y2: int
    ) -> tuple[int, int, int]:
        """Returns average BGR color in a given rectangular area."""
        roi = screen[y1:y2, x1:x2]
        if roi.size == 0:
            return (0, 0, 0)
        mean_bgr = cv2.mean(roi)[:3]
        return (int(mean_bgr[0]), int(mean_bgr[1]), int(mean_bgr[2]))

    def is_slot_link_max(self, screen: np.ndarray, slot_idx: int) -> bool:
        """
        Inspects character slot (0 to 5) on the Team Preview screen to determine
        if all links are MAX (Lv. 10). Checks for golden MAX badge or template match.
        Supports both modern UI and legacy layouts.
        """
        h, w = screen.shape[:2]
        # Relative horizontal centers for slots 0 to 5 (Leader = 0, Sub units = 1..5)
        # Modern UI: [0.123, 0.256, 0.393, 0.530, 0.667, 0.804]
        # Legacy UI: [0.15, 0.29, 0.43, 0.57, 0.71, 0.85]
        slot_centers_modern = [0.123, 0.256, 0.393, 0.530, 0.667, 0.804]
        slot_centers_legacy = [0.15, 0.29, 0.43, 0.57, 0.71, 0.85]

        if slot_idx < 0 or slot_idx >= len(slot_centers_modern):
            return False

        # Try both modern vertical center (~0.43) and legacy (~0.48)
        candidate_coords = [
            (slot_centers_modern[slot_idx], 0.429),
            (slot_centers_legacy[slot_idx], 0.480),
        ]

        for rx, ry in candidate_coords:
            cx = int(w * rx)
            cy = int(h * ry)

            # Region around the character's link skill badge (lower portion of character circle)
            badge_h = int(h * 0.05)
            badge_w = int(w * 0.10)
            y1 = cy + int(h * 0.015)
            y2 = min(h, y1 + badge_h)
            x1 = max(0, cx - badge_w // 2)
            x2 = min(w, cx + badge_w // 2)

            roi = screen[y1:y2, x1:x2]
            if roi.size == 0:
                continue

            # 1. Try template match if badge_link_max exists
            tmpl_match = self.find_template(roi, "badge_link_max", threshold=0.82)
            if tmpl_match is not None:
                return True

            # 2. Color analysis: Gold/Yellow badge detection in HSV
            # High threshold prevents false positives from character artwork (yellow hair, armor, background)
            hsv = cv2.cvtColor(roi, cv2.COLOR_BGR2HSV)
            lower_gold = np.array([18, 140, 160], dtype=np.uint8)
            upper_gold = np.array([32, 255, 255], dtype=np.uint8)
            mask = cv2.inRange(hsv, lower_gold, upper_gold)
            gold_ratio = np.count_nonzero(mask) / float(roi.shape[0] * roi.shape[1])

            if gold_ratio > 0.35:
                return True

        return False

    def find_banner_on_screen(
        self,
        screen: np.ndarray | None,
        banner_img: np.ndarray | None,
        threshold: float = 0.72,
        scales: list[float] | None = None,
    ) -> tuple[int, int, float] | None:
        """
        Locates a DokkanDB banner on the game screen using multi-scale template matching.
        Crops the inner graphic region (10% to 88% width) including artwork for maximum recognition.
        Returns (center_x, center_y, confidence) or None.
        """
        if banner_img is None or screen is None:
            return None

        # Clean 4-channel BGRA to 3-channel BGR if needed
        banner_bgr = (
            banner_img[:, :, :3]
            if len(banner_img.shape) == 3 and banner_img.shape[2] == 4
            else banner_img
        )

        bh, bw = banner_bgr.shape[:2]
        s_h, s_w = screen.shape[:2]

        # Crop inner portion (both logo and character artwork, omitting outer bezels)
        crop = banner_bgr[int(bh * 0.10) : int(bh * 0.90), int(bw * 0.10) : int(bw * 0.88)]
        ch, cw = crop.shape[:2]

        if scales is None:
            # Game banners typically span ~88-92% of screen width.
            ideal_scale = (s_w * 0.90) / max(1, bw)
            scales = [ideal_scale * f for f in [0.88, 0.94, 1.0, 1.06, 1.12]]

        best_val = -1.0
        best_loc = None
        best_w, best_h = cw, ch

        for s in scales:
            scaled_w = int(cw * s)
            scaled_h = int(ch * s)

            if scaled_w > s_w or scaled_h > s_h or scaled_w < 20 or scaled_h < 20:
                continue

            scaled_crop = cv2.resize(crop, (scaled_w, scaled_h), interpolation=cv2.INTER_AREA)
            res = cv2.matchTemplate(screen, scaled_crop, cv2.TM_CCOEFF_NORMED)
            _, max_val, _, max_loc = cv2.minMaxLoc(res)

            if max_val > best_val:
                best_val = max_val
                best_loc = max_loc
                best_w, best_h = scaled_w, scaled_h
                if best_val >= threshold:
                    break

        if best_val >= threshold and best_loc is not None:
            center_x = best_loc[0] + best_w // 2
            center_y = best_loc[1] + best_h // 2
            return (int(center_x), int(center_y), float(best_val))

        return None

    def is_filter_dialog_open(self, screen: np.ndarray) -> bool:
        """Determines if the Filter / Sort modal is currently displayed."""
        return (
            self.find_template(screen, "button_remove_all", threshold=0.75) is not None
            or self.find_template(screen, "header_link_skill_level", threshold=0.75) is not None
            or self.find_template(screen, "btn_released_selected", threshold=0.75) is not None
            or self.find_template(screen, "btn_ur_unselected", threshold=0.75) is not None
            or self.find_template(screen, "btn_ur_selected", threshold=0.75) is not None
            or self.find_template(screen, "btn_lr_unselected", threshold=0.75) is not None
            or self.find_template(screen, "btn_lr_selected", threshold=0.75) is not None
        )

    def get_link_level_filter_status(self, screen: np.ndarray) -> dict[str, Any]:
        """
        Inspects the Filter / Sort modal (specifically the Link Skill Level section at the bottom)
        and detects the state and click coordinates of:
        - 'Level Up Possible' (unmaxed units)
        - 'All at Max Level' (maxed units)
        - 'OK' button
        - 'Remove All' button
        """
        h, w = screen.shape[:2]
        header_link = self.find_template(screen, "header_link_skill_level", threshold=0.80)
        has_link_section = header_link is not None
        default_btn_y = int(header_link[1] + 95) if header_link else int(h * 0.63)

        res: dict[str, Any] = {
            "is_open": self.is_filter_dialog_open(screen),
            "has_link_section": has_link_section,
            "level_up_possible": {"selected": False, "coords": (int(w * 0.27), default_btn_y)},
            "all_at_max": {"selected": False, "coords": (int(w * 0.66), default_btn_y)},
            "ok_button": None,
            "remove_all": None,
        }

        # Check OK and Remove All buttons
        ok_match = self.find_ok_button(screen)
        if ok_match:
            res["ok_button"] = (ok_match[0], ok_match[1])
        else:
            res["ok_button"] = (int(w * 0.50), int(h * 0.85))

        rm_match = self.find_template(screen, "button_remove_all", threshold=0.80)
        if rm_match:
            res["remove_all"] = (rm_match[0], rm_match[1])

        # Detect 'Level Up Possible' (threshold 0.85 to avoid false matches on unscrolled screens)
        lu_sel = self.find_template(screen, "btn_level_up_possible_selected", threshold=0.88)
        if lu_sel:
            res["level_up_possible"]["selected"] = True
            res["level_up_possible"]["coords"] = (lu_sel[0], lu_sel[1])
        else:
            lu_unsel = self.find_template(
                screen, "btn_level_up_possible_unselected", threshold=0.85
            )
            if lu_unsel:
                res["level_up_possible"]["coords"] = (lu_unsel[0], lu_unsel[1])

        # Detect 'All at Max Level' (threshold 0.85)
        max_sel = self.find_template(screen, "btn_all_at_max_selected", threshold=0.88)
        if max_sel:
            res["all_at_max"]["selected"] = True
            res["all_at_max"]["coords"] = (max_sel[0], max_sel[1])
        else:
            max_unsel = self.find_template(screen, "btn_all_at_max_unselected", threshold=0.85)
            if max_unsel:
                res["all_at_max"]["coords"] = (max_unsel[0], max_unsel[1])

        return res

    def get_team_slots_in_box(self, screen: np.ndarray) -> list[int]:
        """
        Scans the character box grid (upper ~14%..70% of screen) for active team slot badges (1 to 6).
        Returns a list of integer slot numbers (1..6) that are currently visible on cards in the box.
        """
        h = screen.shape[0]
        box_roi = screen[int(h * 0.14) : int(h * 0.70), :] if h >= 800 else screen
        found_slots: list[int] = []
        for slot in range(1, 7):
            tmpl = f"badge_team_slot_{slot}"
            m = self.find_template(box_roi, tmpl, threshold=0.92)
            if m:
                found_slots.append(slot)
        return found_slots

    def find_first_unselected_card(self, screen: np.ndarray) -> tuple[int, int]:
        """
        Locates the first available card coordinate in the Character Box grid (Rows 1-4, Cols 1-5)
        that does not have an active team slot badge.
        Returns (x, y) tap coordinates.
        """
        h, w = screen.shape[:2]
        cols = [0.097, 0.296, 0.500, 0.699, 0.898]
        rows = [0.215, 0.323, 0.431, 0.539]

        # Find all active team slot badges and their locations
        badge_locations: list[tuple[int, int]] = []
        for slot in range(1, 7):
            tmpl = f"badge_team_slot_{slot}"
            m = self.find_template(screen, tmpl, threshold=0.85)
            if m:
                badge_locations.append((m[0], m[1]))

        for ry in rows:
            for rx in cols:
                cx = int(w * rx)
                cy = int(h * ry)
                # Check if this card slot has a team badge (within badge area)
                has_badge = False
                for bx, by in badge_locations:
                    if abs(cx - bx) < int(w * 0.10) and abs(cy - by) < int(h * 0.08):
                        has_badge = True
                        break
                if not has_badge:
                    return (cx, cy)

        # Fallback to Row 1, Col 1 coordinates
        return (int(w * cols[0]), int(h * rows[0]))

    def is_boost_off(self, screen: np.ndarray) -> tuple[int, int] | None:
        """Returns (x, y) coordinates of the BOOST OFF button if boost is currently disabled, else None."""
        m = self.find_template(screen, "button_boost_off", threshold=0.80)
        if m:
            return (m[0], m[1])
        return None

    def find_stage_saiyan_training(self, screen: np.ndarray) -> tuple[int, int] | None:
        """Finds '1. Saiyan Training' stage header on event stage select screen."""
        m = self.find_template(screen, "stage_saiyan_training", threshold=0.80)
        if m:
            return (m[0], m[1])
        return None

    def find_deck_remove_all(self, screen: np.ndarray) -> tuple[int, int] | None:
        """Finds the 'Remove All' button on the team deck in Team Formation."""
        m = self.find_template(screen, "button_deck_remove_all", threshold=0.80)
        if m:
            return (m[0], m[1])
        return None

    def find_yellow_sort_button(self, screen: np.ndarray) -> tuple[int, int] | None:
        """
        Locates the yellow/gold Display Order & Filter button in the bottom right of the Character Box / Team Formation screen.
        First tries template matching for 'tag_sort_released' and 'tag_filter_on'.
        If neither matches, checks green back button to align Y coordinate.
        Finally falls back to aspect-ratio adapted bottom-right coordinates.
        """
        m = self.find_template(screen, "tag_sort_released", threshold=0.70) or self.find_template(
            screen, "tag_filter_on", threshold=0.70
        )
        if m:
            return (m[0], m[1])

        h, w = screen.shape[:2]
        back_btn = self.find_template(screen, "button_back_green", threshold=0.70)
        if back_btn:
            return (int(w * 0.79), int(back_btn[1]))

        aspect = h / float(w) if w > 0 else 1.77
        if aspect >= 1.85:
            # Modern tall display (e.g. 1080x2400)
            return (int(w * 0.79), int(h * 0.760))
        # Standard 16:9 display (e.g. 1080x1920)
        return (int(w * 0.80), int(h * 0.958))

    def is_sort_released(self, screen: np.ndarray) -> bool:
        """Checks if character box sort order tag is currently set to 'Released'."""
        return self.find_template(screen, "tag_sort_released", threshold=0.80) is not None

    def is_filter_released_selected(self, screen: np.ndarray) -> bool:
        """Checks if 'Released' is selected in the Display Order filter dialog."""
        return self.find_template(screen, "btn_released_selected", threshold=0.80) is not None

    def is_filter_ur_selected(self, screen: np.ndarray) -> bool:
        """Checks if 'UR' rarity filter button is currently selected in the Filter dialog."""
        _h, w = screen.shape[:2]
        x_min, x_max = int(w * 0.58), int(w * 0.78)
        roi = screen[:, x_min:x_max]
        return self.find_template(roi, "btn_ur_selected", threshold=0.85) is not None

    def is_filter_lr_selected(self, screen: np.ndarray) -> bool:
        """Checks if 'LR' rarity filter button is currently selected in the Filter dialog."""
        _h, w = screen.shape[:2]
        x_min, x_max = int(w * 0.77), int(w * 0.99)
        roi = screen[:, x_min:x_max]
        return self.find_template(roi, "btn_lr_selected", threshold=0.85) is not None

    def get_filter_ur_coords(self, screen: np.ndarray) -> tuple[int, int]:
        """Returns (x, y) coordinates of the UR filter button in the Filter modal."""
        h, w = screen.shape[:2]
        x_min, x_max = int(w * 0.58), int(w * 0.78)
        roi = screen[:, x_min:x_max]
        m = self.find_template(roi, "btn_ur_selected", threshold=0.80) or self.find_template(
            roi, "btn_ur_unselected", threshold=0.80
        )
        if m:
            return (m[0] + x_min, m[1])
        return (int(w * 0.70), int(h * 0.638))

    def get_filter_lr_coords(self, screen: np.ndarray) -> tuple[int, int]:
        """Returns (x, y) coordinates of the LR filter button in the Filter modal."""
        h, w = screen.shape[:2]
        x_min, x_max = int(w * 0.77), int(w * 0.99)
        roi = screen[:, x_min:x_max]
        m = self.find_template(roi, "btn_lr_selected", threshold=0.80) or self.find_template(
            roi, "btn_lr_unselected", threshold=0.80
        )
        if m:
            return (m[0] + x_min, m[1])
        return (int(w * 0.84), int(h * 0.638))

    def find_quest_button(self, screen: np.ndarray) -> tuple[int, int] | None:
        """Finds 'Quest Dokkan Story' button on Mode Select screen."""
        m = self.find_template(screen, "button_quest", threshold=0.80)
        return (m[0], m[1]) if m else None

    def find_badge_area_39(self, screen: np.ndarray) -> tuple[int, int] | None:
        """Finds Area 39 badge on Quest Chapter 6 area list."""
        m = self.find_template(screen, "badge_area_39", threshold=0.85)
        return (m[0], m[1]) if m else None

    def find_badge_area_35(self, screen: np.ndarray) -> tuple[int, int] | None:
        """Finds Area 35 badge on Quest Chapter 6 area list."""
        m = self.find_template(screen, "badge_area_35", threshold=0.85)
        return (m[0], m[1]) if m else None

    def find_stage_area39_3(self, screen: np.ndarray) -> tuple[int, int] | None:
        """Finds Stage 3 ('3. The Time Has Come...') inside Area 39."""
        m = self.find_template(screen, "stage_area39_3", threshold=0.85)
        return (m[0], m[1]) if m else None

    def find_stage_area35_1(self, screen: np.ndarray) -> tuple[int, int] | None:
        """Finds Stage 1 ('1. Guldo vs. Chiaotzu') inside Area 35."""
        m = self.find_template(screen, "stage_area35_1", threshold=0.85)
        return (m[0], m[1]) if m else None

    def find_chapter_6(self, screen: np.ndarray) -> tuple[int, int] | None:
        """Finds 'Chapter 6' text/banner in Quest story carousel or area header."""
        m = self.find_template(screen, "text_chapter_6", threshold=0.82)
        return (m[0], m[1]) if m else None

    def get_top_box_card_coords(self, screen: np.ndarray, count: int = 6) -> list[tuple[int, int]]:
        """
        Calculates coordinates for the top cards in the character box,
        ordered strictly top-to-bottom and left-to-right (Row 1 Cols 1..5, Row 2 Cols 1..5, etc.).
        Dynamically adapts between standard 16:9 (1080x1920) and tall 20:9 (1080x2400) aspect ratios.
        """
        h, w = screen.shape[:2]
        cols = [0.10, 0.30, 0.50, 0.70, 0.90]
        aspect = h / float(w)
        # Standard 16:9 display (e.g. 1080x1920) vs tall 20:9 display with top padding (e.g. 1080x2400)
        rows = (
            [0.172, 0.284, 0.396, 0.508, 0.620] if aspect < 1.85 else [0.215, 0.323, 0.431, 0.539]
        )

        coords: list[tuple[int, int]] = []
        for ry in rows:
            for rx in cols:
                coords.append((int(w * rx), int(h * ry)))
                if len(coords) >= count:
                    return coords
        return coords

    def _is_auto_toggle_green(
        self, screen: np.ndarray, cx: int, cy: int, template_name: str
    ) -> bool:
        """
        Checks whether the matched Auto Map / Auto Battle button patch is visually green (ON),
        including dimmed green during battle animations/overlays.
        Prevents TM_CCOEFF_NORMED false positives from toggling an active green button OFF.
        """
        tmpl = self.load_template(template_name)
        t_h, t_w = tmpl.shape[:2] if tmpl is not None else (60, 110)
        s_h, s_w = screen.shape[:2]
        x1 = max(0, cx - t_w // 2)
        y1 = max(0, cy - t_h // 2)
        x2 = min(s_w, x1 + t_w)
        y2 = min(s_h, y1 + t_h)
        patch = screen[y1:y2, x1:x2]
        if patch.size == 0:
            return False
        # Inspect inner 60% of the button to exclude the dark-green HUD background in the corners
        ph, pw = patch.shape[:2]
        inner = patch[
            int(ph * 0.20) : max(int(ph * 0.80), 1), int(pw * 0.20) : max(int(pw * 0.80), 1)
        ]
        if inner.size == 0:
            inner = patch
        hsv = cv2.cvtColor(inner, cv2.COLOR_BGR2HSV)
        # Green hue [35..88], saturated (>= 70), allowing dark/dimmed value (>= 15)
        green_mask = (
            (hsv[:, :, 0] >= 35)
            & (hsv[:, :, 0] <= 88)
            & (hsv[:, :, 1] >= 70)
            & (hsv[:, :, 2] >= 15)
        )
        return float(green_mask.mean()) >= 0.25

    def _find_auto_toggle_off(
        self, screen: np.ndarray, off_template: str, on_template: str
    ) -> tuple[int, int] | None:
        """
        Returns (x, y) only when the toggle is genuinely OFF (grey):
        - off_template matches >= 0.82
        - on_template does not match competitively at the same position
        - the matched patch is NOT green (even if dimmed)
        """
        off_m = self.find_template(screen, off_template, threshold=0.82)
        if not off_m:
            return None

        on_m = self.find_template(screen, on_template, threshold=0.72)
        if on_m is not None:
            same_spot = abs(on_m[0] - off_m[0]) <= 40 and abs(on_m[1] - off_m[1]) <= 40
            if same_spot and on_m[2] >= off_m[2] - 0.05:
                return None

        if self._is_auto_toggle_green(screen, off_m[0], off_m[1], off_template):
            return None

        return (off_m[0], off_m[1])

    def find_auto_map_off(self, screen: np.ndarray) -> tuple[int, int] | None:
        """Returns (x, y) coordinates of the Auto Map button if it is currently OFF (grey), else None."""
        return self._find_auto_toggle_off(screen, "btn_auto_map_off", "btn_auto_map_on")

    def find_auto_battle_off(self, screen: np.ndarray) -> tuple[int, int] | None:
        """Returns (x, y) coordinates of the Auto Battle button if it is currently OFF (grey), else None."""
        return self._find_auto_toggle_off(screen, "btn_auto_battle_off", "btn_auto_battle_on")

    def find_auto_map_on(self, screen: np.ndarray) -> tuple[int, int] | None:
        """Returns (x, y) coordinates of the Auto Map button if it is currently ON (green), else None."""
        m = self.find_template(screen, "btn_auto_map_on", threshold=0.80)
        return (m[0], m[1]) if m else None

    def find_auto_battle_on(self, screen: np.ndarray) -> tuple[int, int] | None:
        """Returns (x, y) coordinates of the Auto Battle button if it is currently ON (green), else None."""
        m = self.find_template(screen, "btn_auto_battle_on", threshold=0.80)
        return (m[0], m[1]) if m else None

    def has_auto_controls(self, screen: np.ndarray) -> bool:
        """Checks if Auto Map or Auto Battle buttons are visible on screen."""
        return (
            self.find_auto_map_off(screen) is not None
            or self.find_auto_map_on(screen) is not None
            or self.find_auto_battle_off(screen) is not None
            or self.find_auto_battle_on(screen) is not None
        )
