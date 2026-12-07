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

    def load_image(self, path: str) -> np.ndarray | None: ...

    def load_template(self, template_name: str) -> np.ndarray | None: ...

    def find_template(
        self,
        screen: np.ndarray,
        template_name: str,
        threshold: float | None = None,
        scales: list[float] | None = None,
    ) -> tuple[int, int, float] | None: ...

    def find_all_templates(
        self,
        screen: np.ndarray,
        template_name: str,
        threshold: float = 0.78,
        min_distance: int = 80,
    ) -> list[tuple[int, int, float]]: ...

    def find_any_template(
        self,
        screen: np.ndarray,
        template_names: list[str],
        threshold: float | None = None,
    ) -> tuple[str, int, int, float] | None: ...

    def find_banner_on_screen(
        self,
        screen: np.ndarray | None,
        banner_img: np.ndarray | None,
        threshold: float = 0.72,
        scales: list[float] | None = None,
    ) -> tuple[int, int, float] | None: ...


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

    def match_template_score(
        self,
        image: np.ndarray,
        template: np.ndarray,
    ) -> float:
        """Returns the maximum normalized cross-correlation score for template in image."""
        if image.shape[0] < template.shape[0] or image.shape[1] < template.shape[1]:
            return 0.0
        res = cv2.matchTemplate(image, template, cv2.TM_CCOEFF_NORMED)
        _, max_val, _, _ = cv2.minMaxLoc(res)
        return float(max_val)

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
