from __future__ import annotations

import contextlib
import json
import logging
import threading
import time
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any, ClassVar, cast

import requests

from dokkan_scouter.integrations.dokkandb import card_queries as _card_queries
from dokkan_scouter.integrations.dokkandb import stage_queries as _stage_queries
from dokkan_scouter.integrations.dokkandb.cache import (
    DokkanDBCache,
)
from dokkan_scouter.integrations.dokkandb.cache import (
    is_event_currently_open as _is_event_currently_open,
)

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

_FETCH_ERRORS = (requests.RequestException, json.JSONDecodeError, ValueError, TypeError, OSError)


def _first_item_or_none(data: Any) -> Any:
    return cast("list[Any]", data)[0] if isinstance(data, list) and data else None


def _list_or_none(data: Any) -> Any:
    return cast("list[Any]", data) if isinstance(data, list) else None


class DokkanDBClient:
    """Client for fetching Dokkan Battle event data and banner assets from dokkandb.com."""

    API_BASE_URL = DOKKANDB_API_BASE_URL
    API_JP_BASE_URL = DOKKANDB_API_JP_BASE_URL
    ASSETS_MIRROR_URL = DOKKANDB_ASSETS_MIRROR_URL
    ASSETS_FALLBACK_URL = DOKKANDB_ASSETS_FALLBACK_URL

    DEFAULT_HEADERS: ClassVar[dict[str, str]] = {
        "User-Agent": "Mozilla/5.0",
        "Referer": "https://dokkandb.com/",
        "Origin": "https://dokkandb.com",
        "Accept": "application/json, image/*, */*",
    }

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

    _rate_limit_until: ClassVar[float] = 0.0
    _rate_limit_lock: ClassVar[threading.Lock] = threading.Lock()
    _last_card_request_at: ClassVar[float] = 0.0
    _card_request_min_interval: ClassVar[float] = 0.12

    @classmethod
    def pace_card_request(cls) -> None:
        """Applies light cooperative pacing between live card API requests to avoid HTTP 429."""
        with cls._rate_limit_lock:
            now = time.monotonic()
            elapsed = now - cls._last_card_request_at
            if 0.0 <= elapsed < cls._card_request_min_interval:
                time.sleep(cls._card_request_min_interval - elapsed)
            cls._last_card_request_at = time.monotonic()

    @classmethod
    def _pace_card_request(cls) -> None:
        cls.pace_card_request()

    @classmethod
    def reset_rate_limit_state(cls) -> None:
        """Resets process-wide cooperative rate-limit and pacing timestamps."""
        with cls._rate_limit_lock:
            cls._rate_limit_until = 0.0
            cls._last_card_request_at = 0.0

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
        self._cache = DokkanDBCache(cache_dir=cache_dir, cache_ttl_seconds=cache_ttl_seconds)
        self.cache = self._cache
        self.cache_dir = self._cache.cache_dir
        self.last_http_status: int | None = None
        self.banners_dir = self._cache.banners_dir
        self.cache_ttl_seconds = self._cache.cache_ttl_seconds

    def get_api_url(self, endpoint: str, region: str = "glb") -> str:
        """Builds the full DokkanDB API URL for the given endpoint and region."""
        base = self.API_JP_BASE_URL if region.lower() == "jp" else self.API_BASE_URL
        endpoint = endpoint.lstrip("/")
        return f"{base}/{endpoint}"

    def _get_api_url(self, endpoint: str, region: str = "glb") -> str:
        return self.get_api_url(endpoint, region=region)

    def fetch_cached_json(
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
        cache_path = self._cache.path_for(cache_filename)
        if not force_refresh:
            cached = self._cache.read_json(cache_path)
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
                self._cache.write_json(cache_path, data)
        except _FETCH_ERRORS as e:
            logger.warning(f"Error fetching {endpoint} from DokkanDB ({url}): {e}")
            if fallback_to_stale:
                return self._cache.read_json(cache_path, ignore_ttl=True)
            return None
        else:
            return cast("list[dict[str, Any]]", data)

    _fetch_cached_json = fetch_cached_json

    def get_zbattles(
        self, region: str = "glb", active_only: bool = False, force_refresh: bool = False
    ) -> list[dict[str, Any]]:
        """Retrieves all Extreme Z-Battles from DokkanDB, using local cache if valid."""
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
        return [
            {**item, "is_currently_open": is_open}
            for item in _card_queries.unwrap_dict_list(data) or []
            if (is_open := _is_event_currently_open(item, now, label="zbattle")) or not active_only
        ]

    def get_events(
        self, category: int | None = None, region: str = "glb", force_refresh: bool = False
    ) -> list[dict[str, Any]]:
        """Retrieves general events (Story, Growth, Challenge, etc.) from DokkanDB."""
        data: list[dict[str, Any]] = (
            self._fetch_cached_json(
                f"dokkandb_events_{region.lower()}.json",
                "events-all",
                region=region,
                timeout=15,
                force_refresh=force_refresh,
            )
            or []
        )
        return [e for e in data if e.get("category") == category] if category is not None else data

    def download_banner(self, event: dict[str, Any], prefer_button: bool = True) -> str | None:
        """Downloads and caches the banner image for an event, returning its local path."""
        return self._cache.download_banner(
            event,
            assets_mirror_url=self.ASSETS_MIRROR_URL,
            assets_fallback_url=self.ASSETS_FALLBACK_URL,
            headers=self.DEFAULT_HEADERS,
            prefer_button=prefer_button,
        )

    def download_thumbnail(self, url: str, target_path: str, timeout: int = 10) -> bool:
        """Downloads a character thumbnail from Supabase CDN to target_path."""
        return self._cache.download_thumbnail(
            url, target_path, headers=self.DEFAULT_HEADERS, timeout=timeout
        )

    fetch_catalog_chunk = _card_queries.fetch_catalog_chunk
    fetch_all_catalog_chunks = _card_queries.fetch_all_catalog_chunks
    fetch_card_detail_with_retry = _card_queries.fetch_card_detail_with_retry
    _lookup_alternate_card_id = _card_queries.lookup_alternate_card_id

    def get_link_level_events(
        self, region: str = "glb", active_only: bool = False
    ) -> list[dict[str, Any]]:
        """Retrieves known Link Level farming events from DokkanDB."""
        now = datetime.now(UTC)
        target_keywords = (
            "chamber of spirit and time",
            "turtle school's intensive training",
            "grand elder guru's guidance",
            "god-level intensive training",
        )
        results: list[dict[str, Any]] = []
        for ev in self.get_events(region=region):
            if not any(kw in (ev.get("name") or "").lower() for kw in target_keywords):
                continue
            is_open = _is_event_currently_open(ev, now, label="link-level event")
            if active_only and not is_open:
                continue
            item = {**ev, "is_currently_open": is_open}
            if banner_path := self.download_banner(item, prefer_button=True):
                item["banner_local_path"] = banner_path
            results.append(item)

        results.sort(key=lambda x: (not x.get("is_currently_open", False), -int(x.get("id", 0))))
        return results

    def get_chamber_of_spirit_and_time(self, region: str = "glb") -> dict[str, Any] | None:
        """Finds the 'Chamber of Spirit and Time' event, prioritizing the currently active version."""
        spirit_events = [
            e
            for e in self.get_link_level_events(region=region, active_only=False)
            if "chamber of spirit and time" in (e.get("name") or "").lower()
        ]
        return next(
            (e for e in spirit_events if e.get("is_currently_open")),
            spirit_events[0] if spirit_events else None,
        )

    def get_area_tabs(
        self, region: str = "glb", force_refresh: bool = False
    ) -> list[dict[str, Any]]:
        """Retrieves the event tabs (Quests, Story, Growth, Bonus, Challenge, Limited, etc.) from DokkanDB."""
        return self._fetch_simple_list(
            f"dokkandb_area_tabs_{region.lower()}.json", "area-tabs", region, 12, force_refresh
        )

    def get_challenge_events(
        self, region: str = "glb", active_only: bool = False, force_refresh: bool = False
    ) -> list[dict[str, Any]]:
        """Retrieves challenge category events from DokkanDB matching Tab 5 ('Challenge') ordering."""
        challenge_cats: set[int] = {20}
        try:
            for t in self.get_area_tabs(region=region, force_refresh=force_refresh):
                if t.get("id") != 5 and (t.get("name") or "").strip().lower() not in (
                    "challenge",
                    "挑戦",
                ):
                    continue
                raw: Any = t.get("area_category_ids")
                if isinstance(raw, str):
                    try:
                        raw = json.loads(raw)
                    except (json.JSONDecodeError, TypeError) as e:
                        logger.warning(f"Failed parsing challenge area_category_ids ({raw!r}): {e}")
                        continue
                raw_dict = _card_queries.unwrap_dict(raw, unwrap_list=False)
                cats: Any = raw_dict.get("area_category_ids") if raw_dict is not None else raw
                if isinstance(cats, list):
                    challenge_cats.update(cast("list[Any]", cats))
        except _FETCH_ERRORS as e:
            logger.debug(f"Could not resolve area-tabs for challenge: {e}")

        now = datetime.now(UTC)
        results = [
            {**ev, "is_currently_open": is_open}
            for ev in self.get_events(region=region, force_refresh=force_refresh)
            if ev.get("category") in challenge_cats
            and "dummy_image.png" not in (ev.get("banner_image_path") or "").replace("\\", "/")
            and (
                (
                    is_open := _is_event_currently_open(
                        ev, now, allow_portal=True, label="challenge event"
                    )
                )
                or not active_only
            )
        ]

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
        """Retrieves full event details from DokkanDB (/api/event-details?code={event_id})."""
        return self._fetch_cached_json(
            f"dokkandb_event_details_{event_id}_{region.lower()}.json",
            f"event-details?code={event_id}",
            region=region,
            timeout=15,
            force_refresh=force_refresh,
            transform=_first_item_or_none,
        )

    def _fetch_by_ids(
        self, prefix: str, endpoint: str, ids: list[int], region: str, force_refresh: bool
    ) -> list[dict[str, Any]]:
        if not ids:
            return []
        ids_str = ",".join(str(x) for x in ids if x)
        data = self._fetch_cached_json(
            f"{prefix}_{abs(hash(ids_str))}_{region.lower()}.json",
            f"{endpoint}?ids={ids_str}",
            region=region,
            timeout=12,
            force_refresh=force_refresh,
            fallback_to_stale=False,
            transform=_list_or_none,
        )
        return data or []

    def get_cards_by_ids(
        self, card_ids: list[int], region: str = "glb", force_refresh: bool = False
    ) -> list[dict[str, Any]]:
        """Batch retrieves card summary metadata by IDs (/api/cards-by-ids?ids=...)."""
        return self._fetch_by_ids(
            "dokkandb_cards_by_ids", "cards-by-ids", card_ids, region, force_refresh
        )

    def get_enemy_skills_by_ids(
        self, skill_ids: list[int], region: str = "glb", force_refresh: bool = False
    ) -> list[dict[str, Any]]:
        """Batch retrieves enemy skills, immunities, and damage reduction mechanics."""
        return self._fetch_by_ids(
            "dokkandb_enemy_skills", "enemy-skills-by-ids", skill_ids, region, force_refresh
        )

    def get_enemy_ai_conditions(
        self, ai_types: list[int], region: str = "glb", force_refresh: bool = False
    ) -> list[dict[str, Any]]:
        """Batch retrieves enemy AI action conditions (weights, slots, cooldowns, max/turn)."""
        clean_types = sorted({int(t) for t in ai_types if t and int(t) > 0})
        if not clean_types:
            return []
        types_str = ",".join(str(t) for t in clean_types)
        data = self._fetch_cached_json(
            f"dokkandb_enemy_ai_{abs(hash(types_str))}_{region.lower()}.json",
            f"enemy-ai-conditions-by-ai-types?ai_types={types_str}",
            region=region,
            timeout=12,
            force_refresh=force_refresh,
            fallback_to_stale=False,
            transform=_list_or_none,
        )
        return data or []

    def _parse_stage_battles(
        self, stage_data: dict[str, Any], enemy_info: dict[str, Any]
    ) -> list[dict[str, Any]]:
        return _stage_queries.parse_stage_battles(stage_data, enemy_info)

    def _enrich_boss_cards(
        self,
        all_card_ids: set[int],
        cards_map: dict[Any, dict[str, Any]],
        region: str,
        *,
        force_refresh: bool = False,
    ) -> None:
        _stage_queries.enrich_boss_cards(
            self, all_card_ids, cards_map, region=region, force_refresh=force_refresh
        )

    def get_stage_boss_info(
        self, event_id: int, stage_id: int, region: str = "glb", force_refresh: bool = False
    ) -> dict[str, Any] | None:
        """Retrieves and parses complete stage boss statistics, phases, typing, and special mechanics."""
        return _stage_queries.fetch_stage_boss_info(
            self, event_id, stage_id, region=region, force_refresh=force_refresh
        )

    def get_event_missions(
        self, event_id: int, region: str = "glb", force_refresh: bool = False
    ) -> list[dict[str, Any]]:
        """Retrieves all missions and reward conditions associated with an event."""
        detail = self.get_event_details(event_id, region=region, force_refresh=force_refresh)
        return (
            [
                m
                for cat in _card_queries.unwrap_dict_list(detail.get("mission_categories")) or []
                for m in _card_queries.unwrap_dict_list(cat.get("missions")) or []
            ]
            if detail
            else []
        )

    def _fetch_simple_list(
        self, cache_name: str, endpoint: str, region: str, timeout: int, force_refresh: bool
    ) -> list[dict[str, Any]]:
        return (
            self._fetch_cached_json(
                cache_name, endpoint, region=region, timeout=timeout, force_refresh=force_refresh
            )
            or []
        )

    def get_categories(
        self, region: str = "glb", force_refresh: bool = False
    ) -> list[dict[str, Any]]:
        """Retrieves all card categories from DokkanDB."""
        return self._fetch_simple_list(
            f"dokkandb_categories_{region.lower()}.json", "categories", region, 12, force_refresh
        )

    def resolve_category_ids(self, category_names: list[str], region: str = "glb") -> set[int]:
        """Resolves category names (case-insensitive) to DokkanDB category IDs."""
        targets = {name.strip().lower() for name in category_names if name and name.strip()}
        if not targets:
            return set()
        resolved: set[int] = set()
        for cat in self.get_categories(region=region):
            if str(cat.get("name") or "").strip().lower() in targets and cat.get("id") is not None:
                with contextlib.suppress(TypeError, ValueError):
                    resolved.add(int(cat["id"]))
        return resolved

    def get_links(self, region: str = "glb", force_refresh: bool = False) -> list[dict[str, Any]]:
        """Retrieves all link skills from DokkanDB."""
        return self._fetch_simple_list(
            f"dokkandb_links_{region.lower()}.json", "links", region, 12, force_refresh
        )

    def get_category_leaders(
        self, category_id: int, region: str = "glb", force_refresh: bool = False
    ) -> list[dict[str, Any]]:
        """Retrieves leaders for a specific category from DokkanDB."""
        return self._fetch_simple_list(
            f"dokkandb_category_leaders_{category_id}_{region.lower()}.json",
            f"category-leaders?code={category_id}",
            region,
            12,
            force_refresh,
        )

    def get_leader_200_catalog(
        self, region: str = "glb", force_refresh: bool = False
    ) -> list[dict[str, Any]]:
        """Retrieves the 200% leader skill catalog from DokkanDB."""
        return self._fetch_simple_list(
            f"dokkandb_leader_200_{region.lower()}.json",
            "leader-200-catalog",
            region,
            15,
            force_refresh,
        )

    get_cards_catalog = _card_queries.get_cards_catalog
    get_playable_catalog = _card_queries.get_playable_catalog
    _fetch_card_json = _card_queries.fetch_card_json
    get_card = _card_queries.get_card
    get_card_stats_with_hp = _card_queries.get_card_stats_with_hp
    get_card_calculator_passive = _card_queries.get_card_calculator_passive
    get_link_skills_lv10 = _card_queries.get_link_skills_lv10
    search_cards = _card_queries.search_cards

    def get_challenge_missions(
        self,
        event_name: str | int,
        region: str = "glb",
        force_refresh: bool = False,
        stage_num: int | None = None,
        event_id: int | None = None,
    ) -> list[dict[str, Any]]:
        """Retrieves and filters missions associated with a challenge event from DokkanDB."""
        return _stage_queries.fetch_challenge_missions(
            self,
            event_name,
            region=region,
            force_refresh=force_refresh,
            stage_num=stage_num,
            event_id=event_id,
        )
