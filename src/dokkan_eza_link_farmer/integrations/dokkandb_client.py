from __future__ import annotations

import contextlib
import json
import logging
import random
import re
import threading
import time
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any, ClassVar

import requests

from dokkan_eza_link_farmer.integrations.dokkandb_cache import DokkanDBCache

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

_AOE_TOKENS = ("all enemies", "all targets", "entire party", "aoe")
_FETCH_ERRORS = (requests.RequestException, json.JSONDecodeError, ValueError, TypeError, OSError)


def _first_item_or_none(data: Any) -> Any:
    return data[0] if isinstance(data, list) and data else None


def _list_or_none(data: Any) -> Any:
    return data if isinstance(data, list) else None


def _event_sort_key(k: Any) -> int:
    return int(k) if isinstance(k, str) and k.isdigit() else 0


def _unwrap_dict(data: Any, *, unwrap_list: bool = True) -> dict[str, Any] | None:
    if unwrap_list and isinstance(data, list) and data:
        return data[0] if isinstance(data[0], dict) else None
    return data if isinstance(data, dict) else None


def _is_event_currently_open(
    item: dict[str, Any], now: datetime, *, allow_portal: bool = False, label: str = "event"
) -> bool:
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


def _filter_missions_by_stage(
    missions: list[dict[str, Any]], stage_num: int | None
) -> list[dict[str, Any]]:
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
        self.cache_dir = self._cache.cache_dir
        self.banners_dir = self._cache.banners_dir
        self.cache_ttl_seconds = self._cache.cache_ttl_seconds

    def _get_api_url(self, endpoint: str, region: str = "glb") -> str:
        base = self.API_JP_BASE_URL if region.lower() == "jp" else self.API_BASE_URL
        endpoint = endpoint.lstrip("/")
        return f"{base}/{endpoint}"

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
            return data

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
            {**raw, "is_currently_open": is_open}
            for raw in data
            if isinstance(raw, dict)
            and (
                (is_open := _is_event_currently_open(raw, now, label="zbattle")) or not active_only
            )
        ]

    def get_events(
        self, category: int | None = None, region: str = "glb", force_refresh: bool = False
    ) -> list[dict[str, Any]]:
        """Retrieves general events (Story, Growth, Challenge, etc.) from DokkanDB."""
        data = (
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
        except (requests.RequestException, json.JSONDecodeError, ValueError) as e:
            if chunk_id > 2:
                logger.debug(f"Finished downloading catalog at chunk {chunk_id}: {e}")
            else:
                logger.warning(f"Failed to fetch chunk {chunk_id} from {url}: {e}")
            return None
        else:
            return data

    def fetch_all_catalog_chunks(
        self, region: str = "glb", max_chunks: int = 20, timeout: int = 25
    ) -> list[dict[str, Any]]:
        """Fetches all available cards-catalog-with-transformations chunks until exhausted."""
        combined: list[dict[str, Any]] = []
        for chunk_id in range(1, max_chunks + 1):
            if not (data := self.fetch_catalog_chunk(chunk_id, region=region, timeout=timeout)):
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
                    retry_after = resp.headers.get("Retry-After")
                    backoff = (
                        float(retry_after.strip())
                        if retry_after and retry_after.strip().isdigit()
                        else 2.0 * (2**attempt) + random.uniform(0.2, 0.6)  # noqa: S311
                    )
                    self.set_rate_limit_cooldown(backoff)
                    if attempt < max_retries and not has_cached_fallback:
                        logger.warning(
                            f"DokkanDB rate limited (429) for card {card_id}. "
                            f"Backing off for {backoff:.1f}s (attempt {attempt + 1}/{max_retries})..."
                        )
                        time.sleep(backoff)
                        continue
                    msg = (
                        f"DokkanDB rate limited (429) for card {card_id}; smoothly utilizing existing disk cache."
                        if has_cached_fallback
                        else f"DokkanDB rate limit (429) for card {card_id} could not be resolved after {max_retries} retries."
                    )
                    (logger.info if has_cached_fallback else logger.warning)(msg)
                    return None

                resp.raise_for_status()
                card_info = _unwrap_dict(resp.json(), unwrap_list=True) or (
                    self._lookup_alternate_card_id(card_id, region=region)
                )
            except requests.RequestException as e:
                if attempt < max_retries and not has_cached_fallback:
                    time.sleep(1.0 * (attempt + 1))
                    continue
                log_fn = logger.debug if has_cached_fallback else logger.warning
                log_fn(f"Network error fetching card {card_id} ({url}): {e}")
                return None
            except (json.JSONDecodeError, ValueError, TypeError) as e:
                logger.warning(f"Error processing card detail for {card_id} ({url}): {e}")
                return None
            else:
                return card_info
        return None

    def _lookup_alternate_card_id(self, card_id: int, region: str = "glb") -> dict[str, Any] | None:
        cid_str = str(card_id)
        if len(cid_str) <= 1 or cid_str[-1] in ("0", "1"):
            return None
        for fallback_last in ("1", "0"):
            alt_url = (
                f"{self._get_api_url('card', region=region)}?code={cid_str[:-1]}{fallback_last}"
            )
            try:
                alt_resp = requests.get(alt_url, headers=self.DEFAULT_HEADERS, timeout=8)
                if alt_resp.status_code == 200 and (
                    cand := _unwrap_dict(alt_resp.json(), unwrap_list=True)
                ):
                    return {**cand, "id": card_id}
            except (requests.RequestException, json.JSONDecodeError, ValueError) as e:
                logger.debug(f"Alternate card lookup failed for {alt_url}: {e}")
        return None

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
                raw = t.get("area_category_ids")
                if isinstance(raw, str):
                    try:
                        raw = json.loads(raw)
                    except (json.JSONDecodeError, TypeError) as e:
                        logger.warning(f"Failed parsing challenge area_category_ids ({raw!r}): {e}")
                        continue
                cats = raw.get("area_category_ids") if isinstance(raw, dict) else raw
                if isinstance(cats, list):
                    challenge_cats.update(cats)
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

    def _parse_stage_battles(
        self, stage_data: dict[str, Any], enemy_info: dict[str, Any]
    ) -> list[dict[str, Any]]:
        payload = stage_data.get("payload", {})
        sug = payload.get("sugoroku", {}) if isinstance(payload, dict) else {}
        events = sug.get("events", {}) if isinstance(sug, dict) else {}

        battle_events: list[dict[str, Any]] = []
        if isinstance(events, dict):
            battle_events = [
                events[k]
                for k in sorted(events.keys(), key=_event_sort_key)
                if isinstance(events[k], dict) and events[k].get("type") == 301
            ]

        if battle_events:
            return [
                {
                    "battle_no": b_idx,
                    "rounds": [
                        {
                            "round_no": r_idx,
                            "enemies": r_enemies if isinstance(r_enemies, list) else [r_enemies],
                        }
                        for r_idx, r_enemies in enumerate(
                            b_ev.get("content", {}).get("enemies", []), start=1
                        )
                    ],
                }
                for b_idx, b_ev in enumerate(battle_events, start=1)
            ]

        return [
            {
                "battle_no": b_idx,
                "rounds": [
                    {"round_no": int(r.get("round_no", idx)), "enemies": r.get("enemies", [])}
                    for idx, r in enumerate(b.get("rounds", []), start=1)
                ],
            }
            for b_idx, b in enumerate(enemy_info.get("battles", []), start=1)
        ]

    def _enrich_boss_cards(
        self, all_card_ids: set[int], cards_map: dict[Any, dict[str, Any]], region: str
    ) -> None:
        for cid in all_card_ids:
            card = cards_map.get(cid)
            if not card or (
                (card.get("category_names") or card.get("categories"))
                and card.get("special_descriptions")
            ):
                continue
            try:
                full_card: Any = self.get_card(cid, region=region)
                if not isinstance(full_card, dict):
                    continue
                if not card.get("category_names") and not card.get("categories"):
                    cats = full_card.get("category_names") or []
                    card["category_names"] = card["categories"] = cats
                    card["category_ids"] = full_card.get("category_ids") or []
                for field in ("special_descriptions", "special_descriptions_eza"):
                    if not card.get(field):
                        card[field] = full_card.get(field) or []
            except _FETCH_ERRORS as e:
                logger.warning(f"Failed enriching enemy card {cid} (region={region}): {e}")

    def get_stage_boss_info(
        self, event_id: int, stage_id: int, region: str = "glb", force_refresh: bool = False
    ) -> dict[str, Any] | None:
        """Retrieves and parses complete stage boss statistics, phases, typing, and special mechanics."""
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
        if isinstance(enemy_info_raw, str):
            try:
                enemy_info = json.loads(enemy_info_raw)
            except (json.JSONDecodeError, TypeError) as e:
                logger.debug(f"Failed parsing enemy_info JSON for stage {stage_id}: {e}")
                return None
        elif isinstance(enemy_info_raw, dict):
            enemy_info = enemy_info_raw
        else:
            return None

        parsed_battles = self._parse_stage_battles(stage_data, enemy_info)
        if not parsed_battles:
            return None

        enemies_flat = [
            en for b in parsed_battles for r in b.get("rounds", []) for en in r.get("enemies", [])
        ]
        all_card_ids = {cid for en in enemies_flat if (cid := int(en.get("card_id") or 0))}
        all_skill_ids = {
            int(sid)
            for en in enemies_flat
            for sid in en.get("enemy_skill_ids", [])
            if sid is not None
        }

        cards_list: list[Any] = self.get_cards_by_ids(list(all_card_ids), region=region)
        cards_map: dict[Any, dict[str, Any]] = {
            c.get("id"): c for c in cards_list if isinstance(c, dict) and "id" in c
        }
        self._enrich_boss_cards(all_card_ids, cards_map, region=region)

        skills_list: list[Any] = self.get_enemy_skills_by_ids(list(all_skill_ids), region=region)
        skills_map = {s.get("id"): s for s in skills_list if isinstance(s, dict) and "id" in s}

        summary: dict[str, Any] = {
            "event_id": event_id,
            "stage_id": stage_id,
            "event_name": stage_data.get("name", "Unknown Event"),
            "stage_name": stage_data.get("quest_name", "Unknown Stage"),
            "difficulty": stage_data.get("difficulty", 1),
            "total_battles": len(parsed_battles),
            "is_multi_battle": len(parsed_battles) > 1,
            "phases": [],
        }

        stage_diff = int(stage_data.get("difficulty") or 1)
        total_phase_index = 0
        for b in parsed_battles:
            for r in b["rounds"]:
                total_phase_index += 1
                phase_hp = phase_atk = phase_def = phase_actions = 0
                bosses = []

                for en in r["enemies"]:
                    cid = int(en.get("card_id") or 0)
                    card = cards_map.get(cid, {})
                    elem = int(card.get("element") or 0)
                    e_hp, e_atk = int(en.get("hp") or 0), int(en.get("attack") or 0)
                    e_def, e_actions = (
                        int(en.get("defence") or 0),
                        int(en.get("multi_atk_num") or 0),
                    )
                    phase_hp += e_hp
                    phase_atk = max(phase_atk, e_atk)
                    phase_def = max(phase_def, e_def)
                    phase_actions += max(1, e_actions)

                    boss_mechanics = [
                        {
                            "id": s.get("id"),
                            "name": s.get("name"),
                            "description": s.get("description") or s.get("effect", ""),
                        }
                        for sid in en.get("enemy_skill_ids", [])
                        if (s := skills_map.get(sid, {})).get("name")
                    ]
                    if not any(
                        any(
                            tok in f"{m.get('name', '')} {m.get('description', '')}".lower()
                            for tok in _AOE_TOKENS
                        )
                        for m in boss_mechanics
                    ):
                        for sa_desc in list(card.get("special_descriptions") or []) + list(
                            card.get("special_descriptions_eza") or []
                        ):
                            sa_clean = " ".join(str(sa_desc or "").split())
                            if any(tok in sa_clean.lower() for tok in _AOE_TOKENS):
                                boss_mechanics.append(
                                    {"id": 0, "name": "AoE Super Attack", "description": sa_clean}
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
                            "categories": card.get("category_names")
                            or card.get("categories")
                            or [],
                            "category_ids": card.get("category_ids") or [],
                            "card_class": "Extreme"
                            if elem >= 20
                            else ("Super" if elem >= 10 else ""),
                            "mechanics": boss_mechanics,
                        }
                    )

                if len(bosses) > 1:
                    is_rbw = {b_item["element"] % 10 for b_item in bosses} >= {0, 1, 2, 3, 4}
                    phase_elem = (
                        f"Rainbow ({len(bosses)} Enemies: All 5 Types)"
                        if is_rbw
                        else f"Multi-Type ({len(bosses)} Enemies)"
                    )
                else:
                    phase_elem = bosses[0]["type_name"] if bosses else ""

                mult = (
                    3.5
                    if (stage_diff >= 5 or phase_atk >= 1_000_000)
                    else (3.2 if (stage_diff >= 4 or phase_atk >= 600_000) else 2.5)
                )
                summary["phases"].append(
                    {
                        "phase_index": total_phase_index,
                        "phase": total_phase_index,
                        "battle_index": b["battle_no"],
                        "round_index": r["round_no"],
                        "is_new_battle": r["round_no"] == 1,
                        "element": bosses[0]["element"] if bosses else 0,
                        "element_name": phase_elem,
                        "hp": phase_hp,
                        "atk": phase_atk,
                        "def_stat": phase_def,
                        "actions_per_turn": phase_actions,
                        "estimated_sa_damage": int(phase_atk * mult) if phase_atk > 0 else 0,
                        "bosses": bosses,
                    }
                )

        return summary

    def get_event_missions(
        self, event_id: int, region: str = "glb", force_refresh: bool = False
    ) -> list[dict[str, Any]]:
        """Retrieves all missions and reward conditions associated with an event."""
        detail = self.get_event_details(event_id, region=region, force_refresh=force_refresh)
        return (
            [
                m
                for cat in detail.get("mission_categories", [])
                if isinstance(cat, dict)
                for m in cat.get("missions", [])
                if isinstance(m, dict)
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

    def get_cards_catalog(
        self, region: str = "glb", force_refresh: bool = False
    ) -> list[dict[str, Any]]:
        """Retrieves the full card catalog with transformations from DokkanDB (chunks 1 & 2)."""
        if not force_refresh:
            cached = self._cache.read_catalog_cache(region)
            if cached is not None:
                return cached

        cache_file = self._cache.path_for(f"dokkandb_cards_catalog_{region.lower()}.json")
        base_url = self._get_api_url("cards-catalog-with-transformations", region=region)
        combined: list[dict[str, Any]] = []
        for chunk in (1, 2):
            url = f"{base_url}?chunk={chunk}"
            try:
                resp = requests.get(url, headers=self.DEFAULT_HEADERS, timeout=25)
                resp.raise_for_status()
                data = resp.json()
                if isinstance(data, list):
                    combined.extend(data)
            except (requests.RequestException, json.JSONDecodeError, ValueError) as e:
                logger.warning(f"Error fetching catalog chunk {chunk} from {url}: {e}")

        if combined:
            self._cache.write_json(cache_file, combined)
            return combined

        stale = self._cache.read_json(cache_file, ignore_ttl=True, label="cached catalog")
        return stale if isinstance(stale, list) else []

    def get_playable_catalog(
        self,
        category_ids: list[int] | set[int] | None = None,
        max_age_hours: float = 24.0,
        region: str = "glb",
        force_refresh: bool = False,
    ) -> list[dict[str, Any]]:
        """Returns a cache-first index of playable final-form UR/LR cards from DokkanDB."""
        index = None if force_refresh else self._cache.read_playable_catalog(max_age_hours)
        if index is None:
            raw_catalog = self.get_cards_catalog(region=region, force_refresh=force_refresh)
            index = self._cache.build_playable_index(raw_catalog)
            if index:
                self._cache.write_playable_catalog(index)

        if not category_ids:
            return index
        return self._cache.filter_catalog_by_categories(index, category_ids)

    def _fetch_card_json(
        self,
        cache_prefix: str,
        endpoint: str,
        card_id: int,
        region: str,
        *,
        force_refresh: bool = False,
        unwrap_list: bool = False,
        cache_only: bool = False,
    ) -> dict[str, Any] | None:
        """Fetch card JSON from DokkanDB with disk cache and 429 retry."""
        cache_file = self._cache.card_path_for(f"{cache_prefix}_{card_id}_{region.lower()}.json")
        if not force_refresh:
            cached = self._cache.read_json(cache_file, ignore_ttl=cache_only)
            if isinstance(cached, dict):
                return cached
        if cache_only:
            return None

        url = self._get_api_url(endpoint, region=region)
        for attempt in range(4):
            try:
                resp = requests.get(url, headers=self.DEFAULT_HEADERS, timeout=10)
                if resp.status_code == 429:
                    retry_after = resp.headers.get("Retry-After")
                    backoff = (
                        float(retry_after.strip())
                        if retry_after and retry_after.strip().isdigit()
                        else 1.5 * (attempt + 1)
                    )
                    if attempt < 3:
                        time.sleep(backoff)
                        continue
                    break
                resp.raise_for_status()
                result = _unwrap_dict(resp.json(), unwrap_list=unwrap_list)
            except _FETCH_ERRORS as e:
                log_fn = logger.warning if attempt == 3 else logger.debug
                log_fn(f"Error fetching {url} from DokkanDB (attempt {attempt + 1}/4): {e}")
                time.sleep(0.5)
            else:
                if result is not None:
                    self._cache.write_json(cache_file, result)
                return result

        stale = self._cache.read_json(cache_file, ignore_ttl=True)
        return stale if isinstance(stale, dict) else None

    def get_card(
        self,
        card_id: int,
        region: str = "glb",
        force_refresh: bool = False,
        cache_only: bool = False,
    ) -> dict[str, Any] | None:
        """Retrieves detailed card data (passives, supers, links, categories) by ID/code."""
        return self._fetch_card_json(
            "card",
            f"card?code={card_id}",
            card_id,
            region,
            force_refresh=force_refresh,
            unwrap_list=True,
            cache_only=cache_only,
        )

    def get_card_stats_with_hp(
        self,
        card_id: int,
        region: str = "glb",
        force_refresh: bool = False,
        cache_only: bool = False,
    ) -> dict[str, Any] | None:
        """Retrieves base and EZA stats (HP/ATK/DEF) for a card."""
        return self._fetch_card_json(
            "card_stats",
            f"card-stats-with-hp?p_card_id={card_id}",
            card_id,
            region,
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
        return self._fetch_card_json(
            "card_calc_passive",
            f"card-calculator-passive?code={card_id}",
            card_id,
            region,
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

        cached = self._cache.read_link_skills(region)
        if cache_only:
            return {lid: cached[str(lid)] for lid in clean_ids if str(lid) in cached}

        missing = [lid for lid in clean_ids if force_refresh or str(lid) not in cached]
        if missing:
            updated = False
            for i in range(0, len(missing), 100):
                ids_param = ",".join(str(x) for x in missing[i : i + 100])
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
                except _FETCH_ERRORS as e:
                    logger.warning(f"Error fetching link skills batch {ids_param}: {e}")
            if updated:
                self._cache.write_link_skills(region, cached)

        return {lid: cached[str(lid)] for lid in clean_ids if str(lid) in cached}

    def search_cards(
        self, query: str, region: str = "glb", limit: int = 20
    ) -> list[dict[str, Any]]:
        """Searches cards by name, subname, or ID from the catalog."""
        q = query.strip().lower()
        return [
            card
            for card in self.get_cards_catalog(region=region)
            if q in (card.get("name") or "").lower()
            or q in (card.get("subname") or "").lower()
            or q == str(card.get("id") or "")
        ][:limit]

    def get_challenge_missions(
        self,
        event_name: str | int,
        region: str = "glb",
        force_refresh: bool = False,
        stage_num: int | None = None,
        event_id: int | None = None,
    ) -> list[dict[str, Any]]:
        """Retrieves and filters missions associated with a challenge event from DokkanDB."""
        if isinstance(event_name, int) and not event_id:
            event_id = event_name
            event_name = str(event_name)
        elif not isinstance(event_name, str):
            event_name = str(event_name or "")

        if not event_id and event_name:
            ev_clean = event_name.strip().lower()
            try:
                event_id = next(
                    (
                        ev.get("id")
                        for ev in self.get_events(region=region)
                        if (t := (ev.get("name") or "").strip().lower())
                        and (ev_clean in t or t in ev_clean)
                    ),
                    None,
                )
            except (requests.RequestException, OSError, ValueError, TypeError) as e:
                logger.warning(f"Failed resolving event_id for {event_name!r} ({region}): {e}")

        if event_id:
            direct = self.get_event_missions(event_id, region=region, force_refresh=force_refresh)
            if direct:
                return _filter_missions_by_stage(direct, stage_num)

        data = self._fetch_cached_json(
            f"dokkandb_missions_challenge_{region.lower()}.json",
            "missions-catalog-filtered?p_category=3",
            region=region,
            timeout=20,
            force_refresh=force_refresh,
        )
        if not data:
            return []

        bracket_match = re.search(r"\[(.*?)\]", event_name)
        edition_keyword = bracket_match.group(1).strip().lower() if bracket_match else ""
        clean_name = event_name.split("[")[0].replace("RE", "").strip().lower()

        seen_ids: set[int] = set()
        all_missions = [
            m
            for grp in data
            if isinstance(grp, dict)
            for m in grp.get("missions", [])
            if (m_id := m.get("id")) and m_id not in seen_ids and not seen_ids.add(m_id)
        ]

        matched: list[dict[str, Any]] = []
        for keyword in (edition_keyword, clean_name):
            if keyword:
                matched = [
                    m
                    for m in all_missions
                    if keyword in (m.get("description") or "").lower()
                    or keyword in (m.get("name") or "").lower()
                ]
            if matched:
                break

        return _filter_missions_by_stage(matched, stage_num)
