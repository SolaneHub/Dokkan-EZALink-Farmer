from __future__ import annotations

import json
import logging
import os
import random
import threading
import time
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any, ClassVar

import requests

from dokkan_eza_link_farmer.core.system_tools import AppPaths, atomic_write_json

if TYPE_CHECKING:
    from collections.abc import Callable

logger = logging.getLogger(__name__)

DOKKANDB_API_BASE_URL = "https://api.dokkandb.com/api"
DOKKANDB_API_JP_BASE_URL = "https://api.dokkandb.com/jp/api"
DOKKANDB_ASSETS_MIRROR_URL = "https://api.dokkandb.com/assets/mirror"
SUPABASE_ASSETS_BASE_URL = (
    "https://enaskhebnjtktdfszdcb.supabase.co/storage/v1/object/public/assets"
)
DOKKANDB_ASSETS_FALLBACK_URL = f"{SUPABASE_ASSETS_BASE_URL}/mirror"
SUPABASE_CHAR_THUMB_URL_TEMPLATE = (
    f"{SUPABASE_ASSETS_BASE_URL}/character/thumb"
    "/card_{thumb_id}_thumb_folder/card_{thumb_id}_thumb.png"
)


def _first_item_or_none(data: Any) -> Any:
    return data[0] if isinstance(data, list) and data else None


def _list_or_none(data: Any) -> Any:
    return data if isinstance(data, list) else None


class DokkanDBClient:
    """Client for fetching Dokkan Battle event data and banner assets from dokkandb.com."""

    API_BASE_URL = DOKKANDB_API_BASE_URL
    API_JP_BASE_URL = DOKKANDB_API_JP_BASE_URL
    ASSETS_MIRROR_URL = DOKKANDB_ASSETS_MIRROR_URL
    ASSETS_FALLBACK_URL = DOKKANDB_ASSETS_FALLBACK_URL

    DEFAULT_HEADERS: ClassVar[dict[str, str]] = {
        "User-Agent": (
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
            "(KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
        ),
        "Referer": "https://dokkandb.com/",
        "Origin": "https://dokkandb.com",
        "Accept": "application/json, image/*, */*",
    }

    _rate_limit_until: ClassVar[float] = 0.0
    _rate_limit_lock: ClassVar[threading.Lock] = threading.Lock()

    @classmethod
    def set_rate_limit_cooldown(cls, seconds: float) -> None:
        """Sets a cooperative cooldown across all threads and coroutines when HTTP 429 is hit."""
        with cls._rate_limit_lock:
            cls._rate_limit_until = max(cls._rate_limit_until, time.time() + seconds)

    @classmethod
    def get_rate_limit_cooldown(cls) -> float:
        """Returns remaining seconds for active rate limit cooldown, or 0.0."""
        with cls._rate_limit_lock:
            remaining = cls._rate_limit_until - time.time()
            return max(0.0, remaining)

    def __init__(self, cache_dir: str | None = None, cache_ttl_seconds: int = 43200) -> None:
        if cache_dir is None:
            # Default to user home directory to keep application/distribution directory completely clean
            cache_dir = AppPaths.get_cache_dir()
        self.cache_dir = os.path.abspath(cache_dir)
        self.banners_dir = os.path.join(self.cache_dir, "banners")
        self.cache_ttl_seconds = cache_ttl_seconds

    def _ensure_dirs(self) -> None:
        """Creates cache directories lazily when actually writing files."""
        os.makedirs(self.cache_dir, exist_ok=True)
        os.makedirs(self.banners_dir, exist_ok=True)

    def _get_api_url(self, endpoint: str, region: str = "glb") -> str:
        base = self.API_JP_BASE_URL if region.lower() == "jp" else self.API_BASE_URL
        endpoint = endpoint.lstrip("/")
        return f"{base}/{endpoint}"

    def _read_cache_file(self, cache_path: str, *, ignore_ttl: bool = False) -> Any | None:
        if not os.path.exists(cache_path):
            return None
        try:
            if not ignore_ttl:
                mtime = os.path.getmtime(cache_path)
                if (time.time() - mtime) >= self.cache_ttl_seconds:
                    return None
            with open(cache_path, encoding="utf-8") as f:
                return json.load(f)
        except Exception as e:
            logger.warning(f"Failed reading DokkanDB cache {cache_path}: {e}")
            return None

    def _write_cache_file(self, cache_path: str, data: Any) -> None:
        self._ensure_dirs()
        parent = os.path.dirname(cache_path)
        if parent:
            os.makedirs(parent, exist_ok=True)
        atomic_write_json(cache_path, data)

    def _fetch_cached_json(
        self,
        cache_filename: str,
        endpoint: str,
        region: str = "glb",
        timeout: int = 12,
        force_refresh: bool = False,
        *,
        fallback_to_stale: bool = True,
        transform: Callable[[Any], Any] | None = None,
    ) -> Any | None:
        """Reads a TTL-cached JSON file or fetches it from DokkanDB API, with optional stale fallback."""
        cache_path = os.path.join(self.cache_dir, cache_filename)
        if not force_refresh:
            cached = self._read_cache_file(cache_path)
            if cached is not None:
                return cached

        url = self._get_api_url(endpoint, region=region)
        try:
            resp = requests.get(url, headers=self.DEFAULT_HEADERS, timeout=timeout)
            resp.raise_for_status()
            data = resp.json()
            if transform is not None:
                data = transform(data)
            if data is not None:
                self._write_cache_file(cache_path, data)
        except Exception:
            logger.exception(f"Error fetching {endpoint} from DokkanDB ({url})")
            if fallback_to_stale:
                return self._read_cache_file(cache_path, ignore_ttl=True)
            return None
        else:
            return data

    def get_zbattles(
        self, region: str = "glb", active_only: bool = False, force_refresh: bool = False
    ) -> list[dict[str, Any]]:
        """
        Retrieves all Extreme Z-Battles from DokkanDB.
        Uses local cache if available and not expired.
        """
        data = self._fetch_cached_json(
            f"dokkandb_zbattles_{region.lower()}.json",
            "zbattle-all",
            region=region,
            timeout=12,
            force_refresh=force_refresh,
        )
        if not data:
            return []

        now = datetime.now(UTC)
        results: list[dict[str, Any]] = []
        for raw_item in data:
            raw_obj: Any = raw_item
            if not isinstance(raw_obj, dict):
                continue
            item: dict[str, Any] = raw_obj

            active_status = item.get("active")
            is_open = False
            if active_status == "normal":
                is_open = True
            else:
                st_str = item.get("start_at")
                et_str = item.get("end_at")
                if st_str and et_str:
                    try:
                        st = datetime.fromisoformat(st_str)
                        et = datetime.fromisoformat(et_str)
                        if st.tzinfo is None:
                            st = st.replace(tzinfo=UTC)
                        if et.tzinfo is None:
                            et = et.replace(tzinfo=UTC)
                        if st <= now <= et:
                            is_open = True
                    except (ValueError, TypeError) as e:
                        logger.debug(
                            f"Invalid zbattle date window ({st_str!r}, {et_str!r}) for id={item.get('id')}: {e}"
                        )

            item_copy = dict(item)
            item_copy["is_currently_open"] = is_open

            if active_only and not is_open:
                continue

            results.append(item_copy)

        return results

    def get_events(
        self, category: int | None = None, region: str = "glb", force_refresh: bool = False
    ) -> list[dict[str, Any]]:
        """Retrieves general events (Story, Growth, Challenge, etc.) from DokkanDB."""
        data = self._fetch_cached_json(
            f"dokkandb_events_{region.lower()}.json",
            "events-all",
            region=region,
            timeout=15,
            force_refresh=force_refresh,
        )
        if not data:
            return []

        if category is not None:
            return [e for e in data if e.get("category") == category]
        return data

    def download_banner(self, event: dict[str, Any], prefer_button: bool = True) -> str | None:
        """
        Downloads and caches the banner image for an event.
        Returns the absolute local path to the saved PNG image.
        """
        event_id = event.get("id")
        primary_rel = (
            event.get("listbutton_image_path") if prefer_button else event.get("banner_image_path")
        )
        secondary_rel = (
            event.get("banner_image_path") if prefer_button else event.get("listbutton_image_path")
        )

        rel_paths_to_try = [p for p in [primary_rel, secondary_rel] if p]
        if not rel_paths_to_try:
            return None

        for rel_path in rel_paths_to_try:
            clean_rel = rel_path.replace("\\", "/").lstrip("/")
            base_name = os.path.basename(clean_rel)
            # Check for existing legacy cache or modern name
            legacy_filename = f"eza_{event_id}_{base_name}"
            local_filename = f"event_{event_id}_{base_name}"
            legacy_path = os.path.join(self.banners_dir, legacy_filename)
            local_path = os.path.join(self.banners_dir, local_filename)

            if os.path.exists(legacy_path) and os.path.getsize(legacy_path) > 1000:
                return legacy_path
            if os.path.exists(local_path) and os.path.getsize(local_path) > 1000:
                return local_path

            urls_to_try = [
                f"{self.ASSETS_MIRROR_URL}/{clean_rel}",
                f"{self.ASSETS_FALLBACK_URL}/{clean_rel}",
            ]

            for u in urls_to_try:
                content = self._try_download_banner_bytes(u)
                if content is not None:
                    self._ensure_dirs()
                    with open(local_path, "wb") as f:
                        f.write(content)
                    return local_path

        return None

    def _try_download_banner_bytes(self, url: str) -> bytes | None:
        try:
            r = requests.get(url, headers=self.DEFAULT_HEADERS, timeout=10)
            if r.status_code == 200 and len(r.content) > 1000:
                return r.content
        except Exception as e:
            logger.debug(f"Failed downloading banner from {url}: {e}")
        return None

    def download_thumbnail(self, url: str, target_path: str, timeout: int = 10) -> bool:
        """Downloads a character thumbnail from Supabase CDN to target_path."""
        try:
            r = requests.get(url, headers=self.DEFAULT_HEADERS, timeout=timeout)
            if r.status_code == 200 and len(r.content) > 100:
                parent = os.path.dirname(target_path)
                if parent:
                    os.makedirs(parent, exist_ok=True)
                with open(target_path, "wb") as f:
                    f.write(r.content)
                return True
        except Exception as e:
            logger.debug(f"Failed downloading thumbnail from {url}: {e}")
        return False

    def fetch_catalog_chunk(
        self, chunk_id: int, region: str = "glb", timeout: int = 25
    ) -> list[dict[str, Any]] | None:
        """Fetches a single cards-catalog-with-transformations chunk from DokkanDB."""
        url = f"{self._get_api_url('cards-catalog-with-transformations', region=region)}?chunk={chunk_id}"
        try:
            resp = requests.get(url, headers=self.DEFAULT_HEADERS, timeout=timeout)
            if resp.status_code == 404:
                return None
            resp.raise_for_status()
            data = resp.json()
            if not data or not isinstance(data, list):
                return None
        except Exception:
            if chunk_id > 2:
                logger.debug(f"Finished downloading catalog at chunk {chunk_id}")
            else:
                logger.exception(f"Failed to fetch chunk {chunk_id} from {url}")
            return None
        else:
            return data

    def fetch_all_catalog_chunks(
        self, region: str = "glb", max_chunks: int = 20, timeout: int = 25
    ) -> list[dict[str, Any]]:
        """Fetches all available cards-catalog-with-transformations chunks until exhausted."""
        combined: list[dict[str, Any]] = []
        for chunk_id in range(1, max_chunks + 1):
            data = self.fetch_catalog_chunk(chunk_id, region=region, timeout=timeout)
            if not data:
                break
            combined.extend(data)
            logger.info(f"Downloaded chunk {chunk_id}: {len(data)} cards.")
        return combined

    def fetch_card_detail_with_retry(
        self,
        card_id: int,
        region: str = "glb",
        *,
        has_cached_fallback: bool = False,
        max_retries: int = 3,
        timeout: int = 12,
    ) -> dict[str, Any] | None:
        """Fetches deep card details (/api/card?code={id}) with 429 retry/backoff and alt-ID fallback."""
        url = f"{self._get_api_url('card', region=region)}?code={card_id}"
        for attempt in range(max_retries + 1):
            cooldown = self.get_rate_limit_cooldown()
            if cooldown > 0:
                if has_cached_fallback:
                    return None
                time.sleep(cooldown)

            try:
                resp = requests.get(url, headers=self.DEFAULT_HEADERS, timeout=timeout)
                if resp.status_code == 429:
                    retry_after_str = resp.headers.get("Retry-After")
                    if retry_after_str and retry_after_str.strip().isdigit():
                        backoff = float(retry_after_str.strip())
                    else:
                        backoff = 2.0 * (2**attempt) + random.uniform(0.2, 0.6)  # noqa: S311

                    self.set_rate_limit_cooldown(backoff)
                    if attempt < max_retries and not has_cached_fallback:
                        logger.warning(
                            f"DokkanDB rate limited (429) for card {card_id}. "
                            f"Backing off for {backoff:.1f}s (attempt {attempt + 1}/{max_retries})..."
                        )
                        time.sleep(backoff)
                        continue
                    if has_cached_fallback:
                        logger.info(
                            f"DokkanDB rate limited (429) for card {card_id}; smoothly utilizing existing disk cache."
                        )
                        return None
                    logger.warning(
                        f"DokkanDB rate limit (429) for card {card_id} could not be resolved after {max_retries} retries."
                    )
                    return None

                resp.raise_for_status()
                data = resp.json()
                card_info = (
                    data[0]
                    if isinstance(data, list) and data
                    else (data if isinstance(data, dict) else None)
                )
                if not card_info:
                    cid_str = str(card_id)
                    if len(cid_str) > 1 and cid_str[-1] not in ("0", "1"):
                        for fallback_last in ("1", "0"):
                            alt_code = int(cid_str[:-1] + fallback_last)
                            alt_url = f"{self._get_api_url('card', region=region)}?code={alt_code}"
                            try:
                                alt_resp = requests.get(
                                    alt_url, headers=self.DEFAULT_HEADERS, timeout=8
                                )
                                if alt_resp.status_code == 200:
                                    alt_data = alt_resp.json()
                                    cand = (
                                        alt_data[0]
                                        if isinstance(alt_data, list) and alt_data
                                        else (alt_data if isinstance(alt_data, dict) else None)
                                    )
                                    if cand:
                                        card_info = dict(cand)
                                        card_info["id"] = card_id
                                        break
                            except (requests.exceptions.RequestException, ValueError) as e:
                                logger.debug(f"Alternate card lookup failed for {alt_url}: {e}")
            except requests.exceptions.RequestException as e:
                if attempt < max_retries and not has_cached_fallback:
                    time.sleep(1.0 * (attempt + 1))
                    continue
                if has_cached_fallback:
                    logger.debug(
                        f"Network error fetching card {card_id} ({e}); using cached version."
                    )
                    return None
                logger.exception(f"Error fetching card detail for {card_id} ({url})")
                return None
            except Exception:
                logger.exception(f"Error processing card detail for {card_id} ({url})")
                return None
            else:
                return card_info
        return None

    def get_link_level_events(
        self, region: str = "glb", active_only: bool = False
    ) -> list[dict[str, Any]]:
        """
        Retrieves known Link Level farming events from DokkanDB:
        - Ultimate Leveling Up! Chamber of Spirit and Time (Stanza dello Spirito e del Tempo)
        - Study Hard, Play Hard! Turtle School's Intensive Training (Roshi)
        - Astonishing Power-Up! Grand Elder Guru's Guidance (Guru)
        - In Search of Greater Power! God-Level Intensive Training (Whis)
        """
        all_events = self.get_events(region=region)
        now = datetime.now(UTC)

        target_keywords = [
            "chamber of spirit and time",
            "turtle school's intensive training",
            "grand elder guru's guidance",
            "god-level intensive training",
        ]

        results: list[dict[str, Any]] = []
        for ev in all_events:
            name = (ev.get("name") or "").lower()
            if not any(kw in name for kw in target_keywords):
                continue

            active_status = ev.get("active")
            is_open = False
            if active_status == "normal":
                is_open = True
            else:
                st_str = ev.get("start_at")
                et_str = ev.get("end_at")
                if st_str and et_str:
                    try:
                        st = datetime.fromisoformat(st_str)
                        et = datetime.fromisoformat(et_str)
                        if st.tzinfo is None:
                            st = st.replace(tzinfo=UTC)
                        if et.tzinfo is None:
                            et = et.replace(tzinfo=UTC)
                        if st <= now <= et:
                            is_open = True
                    except (ValueError, TypeError) as e:
                        logger.debug(
                            f"Invalid link-level event date window ({st_str!r}, {et_str!r}) for id={ev.get('id')}: {e}"
                        )

            item = dict(ev)
            item["is_currently_open"] = is_open

            if active_only and not is_open:
                continue

            # Auto-download listbutton banner
            banner_path = self.download_banner(item, prefer_button=True)
            if banner_path:
                item["banner_local_path"] = banner_path

            results.append(item)

        # Sort: currently open first, then by event_priority or ID descending
        results.sort(key=lambda x: (not x.get("is_currently_open", False), -int(x.get("id", 0))))
        return results

    def get_chamber_of_spirit_and_time(self, region: str = "glb") -> dict[str, Any] | None:
        """
        Finds the 'Chamber of Spirit and Time' (Stanza dello Spirito e del Tempo) event.
        Prioritizes the currently active version.
        """
        events = self.get_link_level_events(region=region, active_only=False)
        spirit_events = [
            e for e in events if "chamber of spirit and time" in (e.get("name") or "").lower()
        ]

        if not spirit_events:
            return None

        # If any is open, return the open one
        for ev in spirit_events:
            if ev.get("is_currently_open"):
                return ev

        # Fallback to the latest event (highest ID)
        return spirit_events[0]

    ELEMENT_NAMES: ClassVar[dict[int, str]] = {
        0: "AGL",
        1: "TEQ",
        2: "INT",
        3: "STR",
        4: "PHY",
        10: "Super AGL",
        11: "Super TEQ",
        12: "Super INT",
        13: "Super STR",
        14: "Super PHY",
        20: "Extreme AGL",
        21: "Extreme TEQ",
        22: "Extreme INT",
        23: "Extreme STR",
        24: "Extreme PHY",
    }

    def get_area_tabs(
        self, region: str = "glb", force_refresh: bool = False
    ) -> list[dict[str, Any]]:
        """
        Retrieves the event tabs (Quests, Story, Growth, Bonus, Challenge, Limited, etc.) from DokkanDB.
        """
        data = self._fetch_cached_json(
            f"dokkandb_area_tabs_{region.lower()}.json",
            "area-tabs",
            region=region,
            timeout=12,
            force_refresh=force_refresh,
        )
        return data or []

    def get_challenge_events(
        self, region: str = "glb", active_only: bool = False, force_refresh: bool = False
    ) -> list[dict[str, Any]]:
        """
        Retrieves challenge category events from DokkanDB (Supreme Magnificent Battle, Red Zone, etc.).
        Challenge events correspond to Tab 5 ("Challenge") on dokkandb.com, mapping to area category ID 20.
        Matches https://www.dokkandb.com/events?category=5&only=true ordering and filtering.
        """
        # Determine challenge category IDs from area-tabs (default to {20} for Tab 5 "Challenge")
        challenge_cats: set[int] = {20}
        try:
            tabs = self.get_area_tabs(region=region, force_refresh=force_refresh)
            for t in tabs:
                if t.get("id") == 5 or (t.get("name") or "").strip().lower() in (
                    "challenge",
                    "挑戦",
                ):
                    raw_cat_ids = t.get("area_category_ids")
                    if isinstance(raw_cat_ids, str):
                        try:
                            parsed = json.loads(raw_cat_ids)
                            if isinstance(parsed, dict) and "area_category_ids" in parsed:
                                challenge_cats.update(parsed["area_category_ids"])
                            elif isinstance(parsed, list):
                                challenge_cats.update(parsed)
                        except (json.JSONDecodeError, TypeError) as e:
                            logger.warning(
                                f"Failed parsing challenge area_category_ids ({raw_cat_ids!r}): {e}"
                            )
                    elif isinstance(raw_cat_ids, list):
                        challenge_cats.update(raw_cat_ids)
                    elif isinstance(raw_cat_ids, dict) and "area_category_ids" in raw_cat_ids:
                        challenge_cats.update(raw_cat_ids["area_category_ids"])
        except Exception as e:
            logger.debug(f"Could not resolve area-tabs for challenge: {e}")

        all_events = self.get_events(region=region, force_refresh=force_refresh)
        now = datetime.now(UTC)
        results: list[dict[str, Any]] = []

        for ev in all_events:
            cat = ev.get("category")
            if cat not in challenge_cats:
                continue

            banner_path = (ev.get("banner_image_path") or "").replace("\\", "/")
            if "dummy_image.png" in banner_path:
                continue

            active_status = ev.get("active")
            is_portal = active_status == "portal"
            is_open = False
            if active_status == "normal" or is_portal:
                is_open = True

            st_str = ev.get("start_at")
            et_str = ev.get("end_at")
            if st_str and et_str:
                try:
                    st = datetime.fromisoformat(st_str)
                    et = datetime.fromisoformat(et_str)
                    if st.tzinfo is None:
                        st = st.replace(tzinfo=UTC)
                    if et.tzinfo is None:
                        et = et.replace(tzinfo=UTC)
                    if st <= now <= et:
                        is_open = True
                    elif et < now and active_status not in ("normal", "portal"):
                        is_open = False
                except (ValueError, TypeError) as e:
                    logger.debug(
                        f"Invalid challenge event date window ({st_str!r}, {et_str!r}) for id={ev.get('id')}: {e}"
                    )

            item = dict(ev)
            item["is_currently_open"] = is_open

            if active_only and not is_open:
                continue

            results.append(item)

        # Sort identical to dokkandb.com tab 5:
        # 1. Closed events last (if active_only=False)
        # 2. Portal events after normal active events
        # 3. event_priority descending (matches in-game banner order)
        # 4. announcement_id descending
        # 5. id descending
        results.sort(
            key=lambda x: (
                not x.get("is_currently_open", False),
                1 if x.get("active") == "portal" else 0,
                -int(x.get("event_priority") or 0),
                -int(x.get("announcement_id") or 0),
                -int(x.get("id") or 0),
            )
        )
        return results

    def get_event_details(
        self, event_id: int, region: str = "glb", force_refresh: bool = False
    ) -> dict[str, Any] | None:
        """
        Retrieves full event details from DokkanDB, including all quests, stages, and mission categories.
        Endpoint: /api/event-details?code={event_id}&search_term=
        """
        return self._fetch_cached_json(
            f"dokkandb_event_details_{event_id}_{region.lower()}.json",
            f"event-details?code={event_id}",
            region=region,
            timeout=15,
            force_refresh=force_refresh,
            transform=_first_item_or_none,
        )

    def get_cards_by_ids(
        self, card_ids: list[int], region: str = "glb", force_refresh: bool = False
    ) -> list[dict[str, Any]]:
        """
        Batch retrieves card summary metadata by IDs.
        Endpoint: /api/cards-by-ids?ids={id1,id2,...}
        """
        if not card_ids:
            return []
        ids_str = ",".join(str(cid) for cid in card_ids if cid)
        data = self._fetch_cached_json(
            f"dokkandb_cards_by_ids_{abs(hash(ids_str))}_{region.lower()}.json",
            f"cards-by-ids?ids={ids_str}",
            region=region,
            timeout=12,
            force_refresh=force_refresh,
            fallback_to_stale=False,
            transform=_list_or_none,
        )
        return data or []

    def get_enemy_skills_by_ids(
        self, skill_ids: list[int], region: str = "glb", force_refresh: bool = False
    ) -> list[dict[str, Any]]:
        """
        Batch retrieves enemy skills, immunities, and damage reduction mechanics.
        Endpoint: /api/enemy-skills-by-ids?ids={id1,id2,...}
        """
        if not skill_ids:
            return []
        ids_str = ",".join(str(sid) for sid in skill_ids if sid)
        data = self._fetch_cached_json(
            f"dokkandb_enemy_skills_{abs(hash(ids_str))}_{region.lower()}.json",
            f"enemy-skills-by-ids?ids={ids_str}",
            region=region,
            timeout=12,
            force_refresh=force_refresh,
            fallback_to_stale=False,
            transform=_list_or_none,
        )
        return data or []

    def get_stage_boss_info(
        self, event_id: int, stage_id: int, region: str = "glb", force_refresh: bool = False
    ) -> dict[str, Any] | None:
        """
        Retrieves and parses complete stage boss statistics, phases, typing, and special mechanics.
        Endpoint: /api/event-stats?code={event_id}&code2={stage_id}
        """
        data = self._fetch_cached_json(
            f"dokkandb_stage_stats_{stage_id}_{region.lower()}.json",
            f"event-stats?code={event_id}&code2={stage_id}",
            region=region,
            timeout=15,
            force_refresh=force_refresh,
        )

        if not data or not data[0]:
            return None

        stage_data = data[0]
        enemy_info_raw = stage_data.get("enemy_info")
        if not enemy_info_raw:
            return None

        if isinstance(enemy_info_raw, str):
            try:
                enemy_info = json.loads(enemy_info_raw)
            except Exception:
                return None
        else:
            enemy_info = enemy_info_raw

        # 1. Parse battles and rounds from sugoroku events (type 301) or fallback to enemy_info
        payload = stage_data.get("payload", {})
        sug = payload.get("sugoroku", {}) if isinstance(payload, dict) else {}
        events = sug.get("events", {}) if isinstance(sug, dict) else {}

        battle_events = []
        if isinstance(events, dict):

            def _event_sort_key(k: Any) -> int:
                return int(k) if isinstance(k, str) and k.isdigit() else 0

            for k in sorted(events.keys(), key=_event_sort_key):
                ev = events[k]
                if isinstance(ev, dict) and ev.get("type") == 301:
                    battle_events.append(ev)

        parsed_battles: list[dict[str, Any]] = []
        if battle_events:
            for b_idx, b_ev in enumerate(battle_events, start=1):
                rounds_list = b_ev.get("content", {}).get("enemies", [])
                rounds_data_b = []
                for r_idx, r_enemies in enumerate(rounds_list, start=1):
                    rounds_data_b.append(
                        {
                            "round_no": r_idx,
                            "enemies": r_enemies if isinstance(r_enemies, list) else [r_enemies],
                        }
                    )
                parsed_battles.append({"battle_no": b_idx, "rounds": rounds_data_b})
        else:
            enemy_info_raw = stage_data.get("enemy_info")
            enemy_info = {}
            if isinstance(enemy_info_raw, str):
                try:
                    enemy_info = json.loads(enemy_info_raw)
                except Exception:
                    enemy_info = {}
            elif isinstance(enemy_info_raw, dict):
                enemy_info = enemy_info_raw

            for b_idx, b in enumerate(enemy_info.get("battles", []), start=1):
                parsed_battles.append(
                    {
                        "battle_no": b_idx,
                        "rounds": [
                            {
                                "round_no": int(r.get("round_no", idx)),
                                "enemies": r.get("enemies", []),
                            }
                            for idx, r in enumerate(b.get("rounds", []), start=1)
                        ],
                    }
                )

        if not parsed_battles:
            return None

        all_card_ids: set[int] = set()
        all_skill_ids: set[int] = set()
        for b in parsed_battles:
            for r in b.get("rounds", []):
                for en in r.get("enemies", []):
                    cid = int(en.get("card_id") or 0)
                    sids = [int(s) for s in en.get("enemy_skill_ids", []) if s is not None]
                    if cid:
                        all_card_ids.add(cid)
                    for sid in sids:
                        all_skill_ids.add(sid)

        # Batch resolve cards and skills
        cards_list: list[Any] = self.get_cards_by_ids(list(all_card_ids), region=region)
        cards_map: dict[Any, dict[str, Any]] = {
            c.get("id"): c for c in cards_list if isinstance(c, dict) and "id" in c
        }

        # Enrich boss cards with categories if not present
        for cid in all_card_ids:
            card = cards_map.get(cid)
            if card and (
                (not card.get("category_names") and not card.get("categories"))
                or not card.get("special_descriptions")
            ):
                try:
                    full_card: Any = self.get_card(cid, region=region)
                    if full_card and isinstance(full_card, dict):
                        if not card.get("category_names") and not card.get("categories"):
                            card["category_names"] = full_card.get("category_names") or []
                            card["category_ids"] = full_card.get("category_ids") or []
                            card["categories"] = full_card.get("category_names") or []
                        if not card.get("special_descriptions"):
                            card["special_descriptions"] = (
                                full_card.get("special_descriptions") or []
                            )
                        if not card.get("special_descriptions_eza"):
                            card["special_descriptions_eza"] = (
                                full_card.get("special_descriptions_eza") or []
                            )
                except Exception as e:
                    logger.warning(f"Failed enriching enemy card {cid} (region={region}): {e}")

        skills_list: list[Any] = self.get_enemy_skills_by_ids(list(all_skill_ids), region=region)
        skills_map = {s.get("id"): s for s in skills_list if isinstance(s, dict) and "id" in s}

        summary: dict[str, Any] = {
            "event_id": event_id,
            "stage_id": stage_id,
            "event_name": stage_data.get("name", "Unknown Event"),
            "stage_name": stage_data.get("quest_name", "Unknown Stage"),
            "difficulty": stage_data.get("difficulty", 1),
            "total_battles": len(parsed_battles) if parsed_battles else 1,
            "is_multi_battle": len(parsed_battles) > 1,
            "phases": [],
        }

        total_phase_index = 0
        for b in parsed_battles:
            b_no = b["battle_no"]
            for r in b["rounds"]:
                total_phase_index += 1
                r_no = r["round_no"]
                is_new_battle = r_no == 1
                phase_hp = 0
                phase_atk = 0
                phase_def = 0
                phase_actions = 0
                bosses = []

                for en in r["enemies"]:
                    cid = int(en.get("card_id") or 0)
                    card = cards_map.get(cid, {})
                    skills = [skills_map.get(sid, {}) for sid in en.get("enemy_skill_ids", [])]
                    elem = int(card.get("element") or 0)

                    e_hp = int(en.get("hp") or 0)
                    e_atk = int(en.get("attack") or 0)
                    e_def = int(en.get("defence") or 0)
                    e_actions = int(en.get("multi_atk_num") or 0)

                    phase_hp += e_hp
                    phase_atk = max(phase_atk, e_atk)
                    phase_def = max(phase_def, e_def)
                    phase_actions += max(1, e_actions)

                    b_cats = card.get("category_names") or card.get("categories") or []
                    b_class = "Extreme" if elem >= 20 else ("Super" if elem >= 10 else "")

                    boss_mechanics = [
                        {
                            "id": s.get("id"),
                            "name": s.get("name"),
                            "description": s.get("description") or s.get("effect", ""),
                        }
                        for s in skills
                        if s.get("name")
                    ]
                    sa_descs = list(card.get("special_descriptions") or []) + list(
                        card.get("special_descriptions_eza") or []
                    )
                    already_has_aoe = any(
                        any(
                            tok in f"{m.get('name', '')} {m.get('description', '')}".lower()
                            for tok in ("all enemies", "all targets", "entire party", "aoe")
                        )
                        for m in boss_mechanics
                    )
                    if not already_has_aoe:
                        for sa_desc in sa_descs:
                            sa_clean = " ".join(str(sa_desc or "").split())
                            sa_low = sa_clean.lower()
                            if any(
                                tok in sa_low
                                for tok in ("all enemies", "all targets", "entire party", "aoe")
                            ):
                                boss_mechanics.append(
                                    {
                                        "id": 0,
                                        "name": "AoE Super Attack",
                                        "description": sa_clean,
                                    }
                                )
                                break

                    bosses.append(
                        {
                            "name": card.get("name", "Unknown Boss"),
                            "subname": card.get("subname", ""),
                            "card_id": cid,
                            "element": elem,
                            "type_name": self.ELEMENT_NAMES.get(elem, f"Type {elem}"),
                            "hp": e_hp,
                            "atk": e_atk,
                            "defence": e_def,
                            "def_stat": e_def,
                            "multi_atk_num": e_actions,
                            "actions_per_turn": max(1, e_actions),
                            "categories": b_cats,
                            "category_ids": card.get("category_ids") or [],
                            "card_class": b_class,
                            "mechanics": boss_mechanics,
                        }
                    )

                if len(bosses) > 1:
                    is_rainbow_phase = {b["element"] % 10 for b in bosses} >= {0, 1, 2, 3, 4}
                    if is_rainbow_phase:
                        phase_element_name = f"Rainbow ({len(bosses)} Enemies: All 5 Types)"
                    else:
                        phase_element_name = f"Multi-Type ({len(bosses)} Enemies)"
                elif bosses:
                    phase_element_name = bosses[0]["type_name"]
                else:
                    phase_element_name = ""

                stage_diff = int(stage_data.get("difficulty") or 1)
                if phase_atk <= 0:
                    est_sa_damage = 0
                elif stage_diff >= 5 or phase_atk >= 1_000_000:
                    est_sa_damage = int(phase_atk * 3.5)
                elif stage_diff >= 4 or phase_atk >= 600_000:
                    est_sa_damage = int(phase_atk * 3.2)
                else:
                    est_sa_damage = int(phase_atk * 2.5)

                phase_entry: dict[str, Any] = {
                    "phase_index": total_phase_index,
                    "phase": total_phase_index,
                    "battle_index": b_no,
                    "round_index": r_no,
                    "is_new_battle": is_new_battle,
                    "element": bosses[0]["element"] if bosses else 0,
                    "element_name": phase_element_name,
                    "hp": phase_hp,
                    "atk": phase_atk,
                    "def_stat": phase_def,
                    "actions_per_turn": phase_actions,
                    "estimated_sa_damage": est_sa_damage,
                    "bosses": bosses,
                }
                summary["phases"].append(phase_entry)

        return summary

    def get_event_missions(
        self, event_id: int, region: str = "glb", force_refresh: bool = False
    ) -> list[dict[str, Any]]:
        """
        Retrieves all missions and reward conditions associated with an event.
        """
        detail = self.get_event_details(event_id, region=region, force_refresh=force_refresh)
        if not detail:
            return []

        missions: list[dict[str, Any]] = [
            m
            for cat in detail.get("mission_categories", [])
            if isinstance(cat, dict)
            for m in cat.get("missions", [])
            if isinstance(m, dict)
        ]

        return missions

    def get_categories(
        self, region: str = "glb", force_refresh: bool = False
    ) -> list[dict[str, Any]]:
        """Retrieves all card categories from DokkanDB."""
        return (
            self._fetch_cached_json(
                f"dokkandb_categories_{region.lower()}.json",
                "categories",
                region=region,
                timeout=12,
                force_refresh=force_refresh,
            )
            or []
        )

    def resolve_category_ids(self, category_names: list[str], region: str = "glb") -> set[int]:
        """Resolves category names (case-insensitive) to DokkanDB category IDs."""
        if not category_names:
            return set()
        targets = {name.strip().lower() for name in category_names if name and name.strip()}
        if not targets:
            return set()
        resolved: set[int] = set()
        for cat in self.get_categories(region=region):
            cname = str(cat.get("name") or "").strip().lower()
            cid = cat.get("id")
            if cname in targets and cid is not None:
                from contextlib import suppress

                with suppress(TypeError, ValueError):
                    resolved.add(int(cid))
        return resolved

    def get_links(self, region: str = "glb", force_refresh: bool = False) -> list[dict[str, Any]]:
        """Retrieves all link skills from DokkanDB."""
        return (
            self._fetch_cached_json(
                f"dokkandb_links_{region.lower()}.json",
                "links",
                region=region,
                timeout=12,
                force_refresh=force_refresh,
            )
            or []
        )

    def get_category_leaders(
        self, category_id: int, region: str = "glb", force_refresh: bool = False
    ) -> list[dict[str, Any]]:
        """Retrieves leaders for a specific category from DokkanDB."""
        return (
            self._fetch_cached_json(
                f"dokkandb_category_leaders_{category_id}_{region.lower()}.json",
                f"category-leaders?code={category_id}",
                region=region,
                timeout=12,
                force_refresh=force_refresh,
            )
            or []
        )

    def get_leader_200_catalog(
        self, region: str = "glb", force_refresh: bool = False
    ) -> list[dict[str, Any]]:
        """Retrieves the 200% leader skill catalog from DokkanDB."""
        return (
            self._fetch_cached_json(
                f"dokkandb_leader_200_{region.lower()}.json",
                "leader-200-catalog",
                region=region,
                timeout=15,
                force_refresh=force_refresh,
            )
            or []
        )

    def get_cards_catalog(
        self, region: str = "glb", force_refresh: bool = False
    ) -> list[dict[str, Any]]:
        """Retrieves the full card catalog with transformations from DokkanDB (chunks 1 & 2)."""
        unified_catalog = os.path.join(self.cache_dir, "dokkandb_catalog.json")
        if not force_refresh and os.path.exists(unified_catalog):
            try:
                with open(unified_catalog, encoding="utf-8") as f:
                    u_data = json.load(f)
                    if isinstance(u_data, list) and len(u_data) >= 800:
                        return u_data
            except Exception as e:
                logger.debug(f"Reading unified catalog failed: {e}")

        cache_file = os.path.join(self.cache_dir, f"dokkandb_cards_catalog_{region.lower()}.json")
        if not force_refresh and os.path.exists(cache_file):
            try:
                mtime = os.path.getmtime(cache_file)
                if (time.time() - mtime) < self.cache_ttl_seconds:
                    with open(cache_file, encoding="utf-8") as f:
                        data = json.load(f)
                        if isinstance(data, list) and len(data) >= 800:
                            return data
            except Exception as e:
                logger.warning(f"Failed reading DokkanDB cards catalog cache: {e}")

        base_url = self._get_api_url("cards-catalog-with-transformations", region=region)
        combined: list[dict[str, Any]] = []
        for chunk in [1, 2]:
            url = f"{base_url}?chunk={chunk}"
            try:
                resp = requests.get(url, headers=self.DEFAULT_HEADERS, timeout=25)
                resp.raise_for_status()
                data = resp.json()
                if isinstance(data, list):
                    combined.extend(data)
            except Exception as e:
                logger.warning(f"Error fetching catalog chunk {chunk} from {url}: {e}")

        if combined:
            self._ensure_dirs()
            atomic_write_json(cache_file, combined)
            return combined

        if os.path.exists(cache_file):
            try:
                with open(cache_file, encoding="utf-8") as f:
                    return json.load(f)
            except (OSError, json.JSONDecodeError) as e:
                logger.warning(f"Failed reading cached catalog {cache_file}: {e}")
        return []

    def get_playable_catalog(
        self,
        category_ids: list[int] | set[int] | None = None,
        max_age_hours: float = 24.0,
        region: str = "glb",
        force_refresh: bool = False,
    ) -> list[dict[str, Any]]:
        """Returns a cache-first index of playable final-form UR/LR cards from DokkanDB."""
        cache_path = os.path.join(self.cache_dir, "catalog_index.json")
        index: list[dict[str, Any]] | None = None

        if not force_refresh and os.path.exists(cache_path):
            try:
                age_seconds = time.time() - os.path.getmtime(cache_path)
                if age_seconds < max_age_hours * 3600.0:
                    with open(cache_path, encoding="utf-8") as f:
                        loaded = json.load(f)
                        if isinstance(loaded, list) and loaded:
                            index = loaded
            except Exception as e:
                logger.warning(f"Failed reading catalog_index.json: {e}")

        if index is None:
            raw_catalog = self.get_cards_catalog(region=region, force_refresh=force_refresh)
            index = []
            for raw in raw_catalog:
                try:
                    card_id = int(raw.get("id") or raw.get("card_id") or 0)
                except (TypeError, ValueError) as e:
                    logger.debug(
                        f"Skipping catalog entry with invalid card id {raw.get('id')!r}: {e}"
                    )
                    continue
                if card_id <= 0 or (4_000_000 <= card_id < 5_000_000):
                    continue

                rarity_val = str(raw.get("rarity") or "").strip().upper()
                if rarity_val not in {"UR", "LR", "4", "5"}:
                    continue

                if not raw.get("name"):
                    continue

                index.append(raw)

            if index:
                self._write_cache_file(cache_path, index)

        if not category_ids:
            return index

        target_cats = {int(c) for c in category_ids}
        filtered: list[dict[str, Any]] = []
        for raw in index:
            raw_cats = raw.get("categories") or raw.get("category_ids") or []
            card_cat_ids: set[int] = set()
            for c in raw_cats:
                if isinstance(c, dict):
                    cid = c.get("id")
                    if cid is not None:
                        card_cat_ids.add(int(cid))
                elif isinstance(c, (int, str)) and str(c).isdigit():
                    card_cat_ids.add(int(c))
            if card_cat_ids & target_cats:
                filtered.append(raw)
        return filtered

    def get_card(
        self,
        card_id: int,
        region: str = "glb",
        force_refresh: bool = False,
        cache_only: bool = False,
    ) -> dict[str, Any] | None:
        """Retrieves detailed card data (passives, supers, links, categories) by ID/code."""
        cards_dir = os.path.join(self.cache_dir, "cards")
        os.makedirs(cards_dir, exist_ok=True)
        cache_file = os.path.join(cards_dir, f"card_{card_id}_{region.lower()}.json")

        if not force_refresh and os.path.exists(cache_file):
            try:
                mtime = os.path.getmtime(cache_file)
                if cache_only or (time.time() - mtime) < self.cache_ttl_seconds:
                    with open(cache_file, encoding="utf-8") as f:
                        return json.load(f)
            except Exception as e:
                logger.warning(f"Failed reading cached card {card_id}: {e}")

        if cache_only:
            return None

        url = f"{self._get_api_url('card', region=region)}?code={card_id}"
        for attempt in range(4):
            try:
                resp = requests.get(url, headers=self.DEFAULT_HEADERS, timeout=10)
                if resp.status_code == 429:
                    retry_after_str = resp.headers.get("Retry-After")
                    if retry_after_str and retry_after_str.strip().isdigit():
                        backoff = float(retry_after_str.strip())
                    else:
                        backoff = 1.5 * (attempt + 1)
                    if attempt < 3:
                        time.sleep(backoff)
                        continue
                    if os.path.exists(cache_file):
                        with open(cache_file, encoding="utf-8") as f:
                            return json.load(f)
                    else:
                        break
                resp.raise_for_status()
                data = resp.json()
                card_info = (
                    data[0]
                    if isinstance(data, list) and data
                    else (data if isinstance(data, dict) else None)
                )
            except Exception:
                if attempt == 3:
                    logger.exception(f"Error fetching card {card_id} from DokkanDB")
                time.sleep(0.5)
            else:
                if card_info:
                    atomic_write_json(cache_file, card_info)
                return card_info

        if os.path.exists(cache_file):
            with open(cache_file, encoding="utf-8") as f:
                return json.load(f)
        return None

    def _fetch_json_with_cache(
        self,
        cache_file: str,
        url: str,
        *,
        force_refresh: bool = False,
        unwrap_list: bool = False,
        cache_only: bool = False,
    ) -> dict[str, Any] | None:
        """Fetch JSON from DokkanDB with disk cache and 429 retry."""
        if not force_refresh and os.path.exists(cache_file):
            try:
                mtime = os.path.getmtime(cache_file)
                if cache_only or (time.time() - mtime) < self.cache_ttl_seconds:
                    with open(cache_file, encoding="utf-8") as f:
                        return json.load(f)
            except Exception as e:
                logger.warning(f"Failed reading cache {cache_file}: {e}")

        if cache_only:
            return None

        for attempt in range(4):
            try:
                resp = requests.get(url, headers=self.DEFAULT_HEADERS, timeout=10)
                if resp.status_code == 429:
                    retry_after_str = resp.headers.get("Retry-After")
                    backoff = (
                        float(retry_after_str.strip())
                        if retry_after_str and retry_after_str.strip().isdigit()
                        else 1.5 * (attempt + 1)
                    )
                    if attempt < 3:
                        time.sleep(backoff)
                        continue
                    break
                resp.raise_for_status()
                data = resp.json()
                result: dict[str, Any] | None
                if unwrap_list:
                    result = (
                        data[0]
                        if isinstance(data, list) and data
                        else (data if isinstance(data, dict) else None)
                    )
                else:
                    result = data if isinstance(data, dict) else None
            except Exception:
                if attempt == 3:
                    logger.exception(f"Error fetching {url} from DokkanDB")
                time.sleep(0.5)
            else:
                if result is not None:
                    os.makedirs(os.path.dirname(cache_file), exist_ok=True)
                    atomic_write_json(cache_file, result)
                return result

        if os.path.exists(cache_file):
            with open(cache_file, encoding="utf-8") as f:
                return json.load(f)
        return None

    def get_card_stats_with_hp(
        self,
        card_id: int,
        region: str = "glb",
        force_refresh: bool = False,
        cache_only: bool = False,
    ) -> dict[str, Any] | None:
        """Retrieves base and EZA stats (HP/ATK/DEF) for a card."""
        cards_dir = os.path.join(self.cache_dir, "cards")
        cache_file = os.path.join(cards_dir, f"card_stats_{card_id}_{region.lower()}.json")
        url = f"{self._get_api_url('card-stats-with-hp', region=region)}?p_card_id={card_id}"
        return self._fetch_json_with_cache(
            cache_file,
            url,
            force_refresh=force_refresh,
            unwrap_list=True,
            cache_only=cache_only,
        )

    def get_card_calculator_passive(
        self,
        card_id: int,
        region: str = "glb",
        force_refresh: bool = False,
        cache_only: bool = False,
    ) -> dict[str, Any] | None:
        """Retrieves structured calculator passive rows for a card."""
        cards_dir = os.path.join(self.cache_dir, "cards")
        cache_file = os.path.join(cards_dir, f"card_calc_passive_{card_id}_{region.lower()}.json")
        url = f"{self._get_api_url('card-calculator-passive', region=region)}?code={card_id}"
        return self._fetch_json_with_cache(
            cache_file,
            url,
            force_refresh=force_refresh,
            unwrap_list=False,
            cache_only=cache_only,
        )

    def get_link_skills_lv10(
        self,
        link_ids: list[int],
        region: str = "glb",
        force_refresh: bool = False,
        cache_only: bool = False,
    ) -> dict[int, dict[str, Any]]:
        """Retrieves Link Skill Lv.10 efficacies, caching all links in a single global file."""
        clean_ids = sorted({int(lid) for lid in link_ids if int(lid) > 0})
        if not clean_ids:
            return {}

        cache_file = os.path.join(self.cache_dir, f"link_skills_lv10_{region.lower()}.json")
        cached: dict[str, dict[str, Any]] = {}
        if os.path.exists(cache_file):
            try:
                with open(cache_file, encoding="utf-8") as f:
                    raw = json.load(f)
                    if isinstance(raw, dict):
                        cached = raw
            except Exception as e:
                logger.warning(f"Failed reading link skills cache: {e}")

        if cache_only:
            return {int(lid): cached[str(lid)] for lid in clean_ids if str(lid) in cached}

        missing = [lid for lid in clean_ids if force_refresh or str(lid) not in cached]
        if missing:
            updated = False
            for i in range(0, len(missing), 100):
                batch = missing[i : i + 100]
                ids_param = ",".join(str(x) for x in batch)
                url = f"{self._get_api_url('link-skills-with-efficacies', region=region)}?ids={ids_param}"
                try:
                    resp = requests.get(url, headers=self.DEFAULT_HEADERS, timeout=10)
                    resp.raise_for_status()
                    items = resp.json()
                    if isinstance(items, list):
                        for item in items:
                            if isinstance(item, dict) and "id" in item:
                                cached[str(item["id"])] = item
                                updated = True
                except Exception:
                    logger.exception(f"Error fetching link skills batch {ids_param}")
            if updated:
                os.makedirs(self.cache_dir, exist_ok=True)
                atomic_write_json(cache_file, cached)

        return {lid: cached[str(lid)] for lid in clean_ids if str(lid) in cached}

    def search_cards(
        self, query: str, region: str = "glb", limit: int = 20
    ) -> list[dict[str, Any]]:
        """Searches cards by name, subname, or ID from the catalog."""
        catalog = self.get_cards_catalog(region=region)
        q = query.strip().lower()
        results: list[dict[str, Any]] = []
        for card in catalog:
            name = (card.get("name") or "").lower()
            subname = (card.get("subname") or "").lower()
            card_id_str = str(card.get("id") or "")
            if q in name or q in subname or q == card_id_str:
                results.append(card)
                if len(results) >= limit:
                    break
        return results

    def get_challenge_missions(
        self,
        event_name: str | int,
        region: str = "glb",
        force_refresh: bool = False,
        stage_num: int | None = None,
        event_id: int | None = None,
    ) -> list[dict[str, Any]]:
        """Retrieves and filters missions associated with a challenge event from DokkanDB."""
        import re

        if isinstance(event_name, int) and not event_id:
            event_id = event_name
            event_name = str(event_name)
        elif not isinstance(event_name, str):
            event_name = str(event_name or "")

        # Try to resolve event_id by name if not provided
        if not event_id and event_name:
            ev_clean = event_name.strip().lower()
            try:
                for ev in self.get_events(region=region):
                    title = (ev.get("name") or "").strip().lower()
                    if ev_clean == title or ev_clean in title or title in ev_clean:
                        event_id = ev.get("id")
                        break
            except Exception as e:
                logger.warning(
                    f"Failed resolving event_id for {event_name!r} (region={region}): {e}"
                )

        # 1. Direct event missions if event_id is available
        if event_id:
            direct = self.get_event_missions(event_id, region=region, force_refresh=force_refresh)
            if direct:
                if stage_num is not None and stage_num > 0:
                    stage_matched = []
                    for m in direct:
                        desc = (m.get("description") or "") + " " + (m.get("name") or "")
                        st_found = [
                            int(s) for s in re.findall(r"\bstage\s*(\d+)\b", desc, re.IGNORECASE)
                        ]
                        if not st_found or stage_num in st_found:
                            stage_matched.append(m)
                    return stage_matched
                return direct

        data = self._fetch_cached_json(
            f"dokkandb_missions_challenge_{region.lower()}.json",
            "missions-catalog-filtered?p_category=3",
            region=region,
            timeout=20,
            force_refresh=force_refresh,
        )
        if not data:
            return []

        # Extract base name and optional edition (e.g. "Universe Survival Saga" from "[Universe Survival Saga]")
        bracket_match = re.search(r"\[(.*?)\]", event_name)
        edition_keyword = bracket_match.group(1).strip().lower() if bracket_match else ""
        clean_name = event_name.split("[")[0].replace("RE", "").strip().lower()

        # Collect all missions
        all_missions: list[dict[str, Any]] = []
        seen_all_ids: set[int] = set()
        for raw_group in data:
            group_obj: Any = raw_group
            if not isinstance(group_obj, dict):
                continue
            group: dict[str, Any] = group_obj
            for m in group.get("missions", []):
                m_id = m.get("id")
                if m_id and m_id not in seen_all_ids:
                    seen_all_ids.add(m_id)
                    all_missions.append(m)

        matched: list[dict[str, Any]] = []
        if edition_keyword:
            for m in all_missions:
                desc = (m.get("description") or "").lower()
                name = (m.get("name") or "").lower()
                if edition_keyword in desc or edition_keyword in name:
                    matched.append(m)

        # Fallback to matching base name if no edition or if edition query yielded 0
        if not matched:
            for m in all_missions:
                desc = (m.get("description") or "").lower()
                name = (m.get("name") or "").lower()
                if clean_name and (clean_name in desc or clean_name in name):
                    matched.append(m)

        if stage_num is not None and stage_num > 0:
            stage_matched = []
            for m in matched:
                desc = (m.get("description") or "") + " " + (m.get("name") or "")
                st_found = [int(s) for s in re.findall(r"\bstage\s*(\d+)\b", desc, re.IGNORECASE)]
                if not st_found or stage_num in st_found:
                    stage_matched.append(m)
            return stage_matched

        return matched
