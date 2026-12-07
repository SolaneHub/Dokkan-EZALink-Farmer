from __future__ import annotations

import contextlib
import json
import logging
import os
import tempfile
import time
from typing import Any

import requests

from dokkan_eza_link_farmer.core.system_tools import AppPaths, atomic_write_json

logger = logging.getLogger(__name__)


def atomic_write_bytes(path: str, content: bytes) -> None:
    """Atomically writes raw bytes to ``path`` using a same-directory temporary file."""
    parent = os.path.dirname(path) or "."
    os.makedirs(parent, exist_ok=True)
    tmp_path: str | None = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="wb",
            dir=parent,
            prefix=f".{os.path.basename(path)}.",
            suffix=".tmp",
            delete=False,
        ) as tmp_file:
            tmp_path = tmp_file.name
            tmp_file.write(content)
        os.replace(tmp_path, path)
    except BaseException:
        if tmp_path is not None:
            with contextlib.suppress(OSError):
                os.unlink(tmp_path)
        raise


class DokkanDBCache:
    """Local disk cache for DokkanDB JSON payloads and banner/thumbnail assets."""

    def __init__(self, cache_dir: str | None = None, cache_ttl_seconds: int = 43200) -> None:
        if cache_dir is None:
            cache_dir = AppPaths.get_cache_dir()
        self.cache_dir = os.path.abspath(cache_dir)
        self.banners_dir = os.path.join(self.cache_dir, "banners")
        self.cards_dir = os.path.join(self.cache_dir, "cards")
        self.cache_ttl_seconds = cache_ttl_seconds

    def ensure_dirs(self) -> None:
        """Creates cache directories lazily when actually writing files."""
        os.makedirs(self.cache_dir, exist_ok=True)
        os.makedirs(self.banners_dir, exist_ok=True)

    def path_for(self, filename: str) -> str:
        """Resolves a cache file path inside ``cache_dir``."""
        return os.path.join(self.cache_dir, filename)

    def card_path_for(self, filename: str) -> str:
        """Resolves a per-card cache file path inside ``cache_dir/cards``."""
        return os.path.join(self.cards_dir, filename)

    def read_json(
        self,
        cache_path: str,
        *,
        ignore_ttl: bool = False,
        max_age_seconds: float | None = None,
        label: str = "DokkanDB cache",
    ) -> Any | None:
        """Reads a JSON cache file if present and within TTL (unless ``ignore_ttl`` is True)."""
        if not os.path.exists(cache_path):
            return None
        try:
            if not ignore_ttl:
                ttl = self.cache_ttl_seconds if max_age_seconds is None else max_age_seconds
                mtime = os.path.getmtime(cache_path)
                if (time.time() - mtime) >= ttl:
                    return None
            with open(cache_path, encoding="utf-8") as f:
                return json.load(f)
        except (OSError, json.JSONDecodeError, ValueError) as e:
            logger.warning(f"Failed reading {label} {cache_path}: {e}")
            return None

    def write_json(self, cache_path: str, data: Any) -> None:
        """Atomically writes a JSON payload to ``cache_path``."""
        self.ensure_dirs()
        parent = os.path.dirname(cache_path)
        if parent:
            os.makedirs(parent, exist_ok=True)
        atomic_write_json(cache_path, data)

    def read_catalog_cache(
        self, region: str, *, min_entries: int = 800
    ) -> list[dict[str, Any]] | None:
        """Reads the unified or regional cards catalog cache if valid."""
        unified = self.read_json(self.path_for("dokkandb_catalog.json"), ignore_ttl=True)
        if isinstance(unified, list) and len(unified) >= min_entries:
            return unified
        regional = self.read_json(self.path_for(f"dokkandb_cards_catalog_{region.lower()}.json"))
        if isinstance(regional, list) and len(regional) >= min_entries:
            return regional
        return None

    def read_link_skills(self, region: str) -> dict[str, dict[str, Any]]:
        """Reads the regional link skills Lv.10 cache dictionary."""
        raw = self.read_json(
            self.path_for(f"link_skills_lv10_{region.lower()}.json"), ignore_ttl=True
        )
        return raw if isinstance(raw, dict) else {}

    def write_link_skills(self, region: str, data: dict[str, dict[str, Any]]) -> None:
        """Atomically persists the regional link skills Lv.10 cache dictionary."""
        self.write_json(self.path_for(f"link_skills_lv10_{region.lower()}.json"), data)

    def read_playable_catalog(self, max_age_hours: float) -> list[dict[str, Any]] | None:
        """Reads the cached playable UR/LR catalog index if fresh."""
        loaded = self.read_json(
            self.path_for("catalog_index.json"), max_age_seconds=max_age_hours * 3600.0
        )
        return loaded if isinstance(loaded, list) and loaded else None

    def write_playable_catalog(self, index: list[dict[str, Any]]) -> None:
        """Atomically persists the playable UR/LR catalog index."""
        self.write_json(self.path_for("catalog_index.json"), index)

    @staticmethod
    def build_playable_index(raw_catalog: list[dict[str, Any]]) -> list[dict[str, Any]]:
        """Filters a raw card catalog down to playable final-form UR/LR entries."""
        index: list[dict[str, Any]] = []
        for raw in raw_catalog:
            try:
                card_id = int(raw.get("id") or raw.get("card_id") or 0)
            except (TypeError, ValueError) as e:
                logger.debug(f"Skipping catalog entry with invalid card id {raw.get('id')!r}: {e}")
                continue
            if card_id <= 0 or (4_000_000 <= card_id < 5_000_000):
                continue
            rarity_val = str(raw.get("rarity") or "").strip().upper()
            if rarity_val not in {"UR", "LR", "4", "5"} or not raw.get("name"):
                continue
            index.append(raw)
        return index

    @staticmethod
    def filter_catalog_by_categories(
        index: list[dict[str, Any]], category_ids: list[int] | set[int]
    ) -> list[dict[str, Any]]:
        """Filters cached catalog entries to those matching at least one category ID."""
        target_cats = {int(c) for c in category_ids}
        filtered: list[dict[str, Any]] = []
        for raw in index:
            card_cat_ids: set[int] = set()
            for c in raw.get("categories") or raw.get("category_ids") or []:
                if isinstance(c, dict) and c.get("id") is not None:
                    card_cat_ids.add(int(c["id"]))
                elif isinstance(c, (int, str)) and str(c).isdigit():
                    card_cat_ids.add(int(c))
            if card_cat_ids & target_cats:
                filtered.append(raw)
        return filtered

    def _try_download_bytes(
        self,
        url: str,
        *,
        headers: dict[str, str],
        min_size: int,
        timeout: int,
        label: str,
    ) -> bytes | None:
        try:
            resp = requests.get(url, headers=headers, timeout=timeout)
            if resp.status_code == 200 and len(resp.content) > min_size:
                return resp.content
        except requests.RequestException as e:
            logger.debug(f"Failed downloading {label} from {url}: {e}")
        return None

    def download_banner(
        self,
        event: dict[str, Any],
        *,
        assets_mirror_url: str,
        assets_fallback_url: str,
        headers: dict[str, str],
        prefer_button: bool = True,
    ) -> str | None:
        """Downloads and caches an event banner image, returning its local path."""
        event_id = event.get("id")
        primary_rel = (
            event.get("listbutton_image_path") if prefer_button else event.get("banner_image_path")
        )
        secondary_rel = (
            event.get("banner_image_path") if prefer_button else event.get("listbutton_image_path")
        )

        rel_paths_to_try = [p for p in (primary_rel, secondary_rel) if p]
        if not rel_paths_to_try:
            return None

        for rel_path in rel_paths_to_try:
            clean_rel = rel_path.replace("\\", "/").lstrip("/")
            base_name = os.path.basename(clean_rel)
            legacy_path = os.path.join(self.banners_dir, f"eza_{event_id}_{base_name}")
            local_path = os.path.join(self.banners_dir, f"event_{event_id}_{base_name}")

            if os.path.exists(legacy_path) and os.path.getsize(legacy_path) > 1000:
                return legacy_path
            if os.path.exists(local_path) and os.path.getsize(local_path) > 1000:
                return local_path

            urls_to_try = (
                f"{assets_mirror_url}/{clean_rel}",
                f"{assets_fallback_url}/{clean_rel}",
            )
            for url in urls_to_try:
                content = self._try_download_bytes(
                    url, headers=headers, min_size=1000, timeout=10, label="banner"
                )
                if content is not None:
                    try:
                        self.ensure_dirs()
                        atomic_write_bytes(local_path, content)
                    except OSError as e:
                        logger.warning(f"Failed caching banner to {local_path}: {e}")
                        return None
                    return local_path

        return None

    def download_thumbnail(
        self,
        url: str,
        target_path: str,
        *,
        headers: dict[str, str],
        timeout: int = 10,
    ) -> bool:
        """Downloads a character thumbnail to ``target_path`` atomically."""
        content = self._try_download_bytes(
            url, headers=headers, min_size=100, timeout=timeout, label="thumbnail"
        )
        if content is None:
            return False
        try:
            atomic_write_bytes(target_path, content)
        except OSError as e:
            logger.debug(f"Failed saving thumbnail to {target_path}: {e}")
            return False
        return True


def is_event_currently_open(
    item: dict[str, Any], now: Any, *, allow_portal: bool = False, label: str = "event"
) -> bool:
    """Returns True if an event/zbattle dict is currently active within its date window."""
    from datetime import UTC, datetime

    active_status = item.get("active")
    is_open = active_status == "normal" or (allow_portal and active_status == "portal")
    st_str, et_str = item.get("start_at"), item.get("end_at")
    if st_str and et_str and (allow_portal or not is_open):
        try:
            st = datetime.fromisoformat(st_str)
            et = datetime.fromisoformat(et_str)
            st = st.replace(tzinfo=UTC) if st.tzinfo is None else st
            et = et.replace(tzinfo=UTC) if et.tzinfo is None else et
            if st <= now <= et:
                return True
            if allow_portal and et < now and active_status not in ("normal", "portal"):
                return False
        except (ValueError, TypeError) as e:
            logger.debug(
                f"Invalid {label} date window ({st_str!r}, {et_str!r}) for id={item.get('id')}: {e}"
            )
    return is_open


def filter_missions_by_stage(
    missions: list[dict[str, Any]], stage_num: int | None
) -> list[dict[str, Any]]:
    """Filters mission dicts to those matching ``stage_num`` (or stage-agnostic missions)."""
    import re

    if stage_num is None or stage_num <= 0:
        return missions
    return [
        m
        for m in missions
        if not (
            st_found := [
                int(s)
                for s in re.findall(
                    r"\bstage\s*(\d+)\b",
                    f"{m.get('description') or ''} {m.get('name') or ''}",
                    re.IGNORECASE,
                )
            ]
        )
        or stage_num in st_found
    ]
