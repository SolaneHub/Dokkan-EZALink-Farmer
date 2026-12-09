"""DokkanDB API/cache synchronization and card enrichment client."""

from __future__ import annotations

import asyncio
import json
import logging
import os
import time
from typing import Any, ClassVar, cast

from dokkan_eza_link_farmer.ai.models.card_models import DokkanCard
from dokkan_eza_link_farmer.ai.parsers.dokkandb_parser import parse_card_from_dokkandb
from dokkan_eza_link_farmer.ai.parsers.passive_parser import (
    parse_leader_spec,
    parse_passive_tags,
    parse_sa_tags,
    parse_team_conditional_buffs,
)
from dokkan_eza_link_farmer.core.system_tools import (
    CURRENT_SCHEMA_VERSION,
    AppPaths,
    atomic_write_json,
    validate_schema_version,
)
from dokkan_eza_link_farmer.integrations.dokkandb.client import (
    DOKKANDB_API_BASE_URL,
    SUPABASE_CHAR_THUMB_URL_TEMPLATE,
    DokkanDBClient,
)

logger = logging.getLogger(__name__)


class DokkanSyncer:
    """
    Autonomous DokkanDB synchronizer:
    1. Downloads 2 catalog chunks (/api/cards-catalog-with-transformations?chunk=1 & 2), filtering UR/LR.
    2. Downloads 250x250 transparent thumbnails from Supabase mirror into cache/thumbs/.
    3. Performs Lazy Details Fetching (/api/card?code={id}) with rate-limit semaphore ONLY for cards in user_box.json.
    4. Parses passive/SA tactical tags distinguishing Base vs EZA vs SEZA.
    """

    API_BASE = DOKKANDB_API_BASE_URL
    SUPABASE_THUMB_URL = SUPABASE_CHAR_THUMB_URL_TEMPLATE

    DEFAULT_HEADERS: ClassVar[dict[str, str]] = DokkanDBClient.DEFAULT_HEADERS

    @classmethod
    def _set_rate_limit_cooldown(cls, seconds: float) -> None:
        """Sets a cooperative cooldown across all threads and coroutines when HTTP 429 is hit."""
        DokkanDBClient.set_rate_limit_cooldown(seconds)

    @classmethod
    def _get_rate_limit_cooldown(cls) -> float:
        """Returns remaining seconds for active rate limit cooldown, or 0.0."""
        return DokkanDBClient.get_rate_limit_cooldown()

    def __init__(
        self,
        cache_dir: str | None = None,
        client: DokkanDBClient | None = None,
    ) -> None:
        if cache_dir is None:
            cache_dir = AppPaths.get_cache_dir()
            default_user_box = AppPaths.get_user_box_path()
        else:
            default_user_box = os.path.join(os.path.abspath(cache_dir), "user_box.json")
        self.cache_dir = os.path.abspath(cache_dir)
        self.thumbs_dir = os.path.join(self.cache_dir, "thumbs")
        self.cards_dir = os.path.join(self.cache_dir, "cards")
        self.catalog_cache_file = os.path.join(self.cache_dir, "dokkandb_catalog.json")
        self.user_box_file = default_user_box
        self.categories_cache_file = os.path.join(self.cache_dir, "dokkandb_categories.json")
        self.client = client if client is not None else DokkanDBClient(cache_dir=self.cache_dir)

        self._ensure_dirs()
        self._categories_catalog: list[dict[str, Any]] = []

    def _ensure_dirs(self) -> None:
        os.makedirs(self.cache_dir, exist_ok=True)
        os.makedirs(self.thumbs_dir, exist_ok=True)
        os.makedirs(self.cards_dir, exist_ok=True)

    @staticmethod
    def get_thumb_id(card_id: int) -> str:
        """Calculates Supabase thumbnail ID according to formula: str(card_id)[:-1] + '0'."""
        cid_str = str(card_id)
        if len(cid_str) <= 1:
            return "0"
        return cid_str[:-1] + "0"

    def get_thumb_url(self, card_id: int) -> str:
        """Returns direct Supabase CDN image URL for a given card ID."""
        tid = self.get_thumb_id(card_id)
        return self.SUPABASE_THUMB_URL.format(thumb_id=tid)

    def get_categories(self, force: bool = False) -> list[dict[str, Any]]:
        """Loads categories from local cache or fetches from DokkanDB."""
        if not force and self._categories_catalog:
            return self._categories_catalog

        if not force and os.path.exists(self.categories_cache_file):
            try:
                with open(self.categories_cache_file, encoding="utf-8") as f:
                    self._categories_catalog = json.load(f)
                    return self._categories_catalog
            except (OSError, json.JSONDecodeError, TypeError, ValueError) as e:
                logger.warning(f"Error reading categories cache: {e}")

        data = self.client.get_categories(force_refresh=force)
        if data:
            self._categories_catalog = data
            atomic_write_json(self.categories_cache_file, data)
            return self._categories_catalog

        return self._categories_catalog

    def sync_catalog(
        self,
        force: bool = False,
        include_ssr: bool = False,
        rarities: tuple[int, ...] | None = None,
    ) -> list[dict[str, Any]]:
        """
        Synchronizes DokkanDB catalog chunks (/api/cards-catalog-with-transformations?chunk=N),
        dynamically fetching until exhausted, filtering UR (4) and LR (5) characters by default (or SSR (3) if include_ssr=True).
        """
        _ = include_ssr
        allowed_rarities = set(rarities) if rarities is not None else {3, 4, 5}

        if not force and os.path.exists(self.catalog_cache_file):
            try:
                with open(self.catalog_cache_file, encoding="utf-8") as f:
                    data = json.load(f)
                if isinstance(data, list) and len(cast("list[Any]", data)) >= 800:
                    data_dicts = [
                        cast("dict[str, Any]", c)
                        for c in cast("list[Any]", data)
                        if isinstance(c, dict)
                    ]
                    cached_rarities: set[Any] = {c.get("rarity") for c in data_dicts}
                    if 3 in allowed_rarities and 3 not in cached_rarities:
                        logger.info(
                            f"Catalog cache missing SSRs (has {cached_rarities}); re-downloading chunks..."
                        )
                    else:
                        filtered = [c for c in data_dicts if c.get("rarity") in allowed_rarities]
                        if filtered:
                            logger.info(
                                f"Loaded {len(filtered)} cards from catalog cache (rarities: {allowed_rarities})."
                            )
                            return filtered
            except (OSError, json.JSONDecodeError, TypeError, ValueError) as e:
                logger.warning(f"Error loading catalog cache: {e}")

        logger.info("Downloading catalog chunks from DokkanDB until exhausted...")
        combined = self.client.fetch_all_catalog_chunks()

        all_cacheable_cards: list[dict[str, Any]] = []
        seen_all_ids: set[int] = set()
        for raw_card in combined:
            raw_obj: Any = raw_card
            if not isinstance(raw_obj, dict):
                continue
            card: dict[str, Any] = cast("dict[str, Any]", raw_obj)
            cid = card.get("id")
            rarity = card.get("rarity")
            if rarity in (allowed_rarities | {3, 4, 5}) and cid and int(cid) not in seen_all_ids:
                seen_all_ids.add(int(cid))
                all_cacheable_cards.append(card)

        atomic_write_json(self.catalog_cache_file, all_cacheable_cards)

        filtered_cards = [c for c in all_cacheable_cards if c.get("rarity") in allowed_rarities]

        logger.info(
            f"Successfully synced catalog: total raw {len(combined)}, filtered {len(filtered_cards)} (rarities: {allowed_rarities})."
        )
        return filtered_cards

    def sync_thumbnails(
        self,
        cards: list[dict[str, Any]] | None = None,
        max_workers: int = 8,
        limit: int | None = None,
    ) -> int:
        """
        Downloads 250x250 transparent character thumbnails from Supabase into cache/thumbs/.
        Skips already downloaded images.
        Returns number of newly downloaded thumbnails.
        """
        from concurrent.futures import ThreadPoolExecutor, as_completed

        if cards is None:
            cards = self.sync_catalog()

        thumb_map: dict[str, int] = {}
        for c in cards:
            cid = c.get("id")
            if cid:
                tid = self.get_thumb_id(int(cid))
                if tid not in thumb_map:
                    thumb_map[tid] = int(cid)

        items_to_download: list[tuple[str, int, str]] = []
        for tid, cid in thumb_map.items():
            dest = os.path.join(self.thumbs_dir, f"card_{tid}_thumb.png")
            if not os.path.exists(dest) or os.path.getsize(dest) < 100:
                url = self.get_thumb_url(cid)
                items_to_download.append((tid, cid, url))

        if limit is not None and limit > 0:
            items_to_download = items_to_download[:limit]

        if not items_to_download:
            logger.info("All thumbnails already present in cache.")
            return 0

        logger.info(f"Downloading {len(items_to_download)} thumbnails from Supabase...")
        downloaded = 0

        def _download_single(item: tuple[str, int, str]) -> bool:
            tid, _, url = item
            target_path = os.path.join(self.thumbs_dir, f"card_{tid}_thumb.png")
            return self.client.download_thumbnail(url, target_path, timeout=10)

        with ThreadPoolExecutor(max_workers=max_workers) as executor:
            futures = [executor.submit(_download_single, item) for item in items_to_download]
            for f in as_completed(futures):
                if f.result():
                    downloaded += 1

        logger.info(f"Downloaded {downloaded}/{len(items_to_download)} thumbnails.")
        return downloaded

    def get_cached_card_detail(self, card_id: int, region: str = "glb") -> dict[str, Any] | None:
        """Retrieves card deep detail JSON from disk cache if present."""
        path = os.path.join(self.cards_dir, f"card_{card_id}_{region.lower()}.json")
        if os.path.exists(path):
            try:
                with open(path, encoding="utf-8") as f:
                    return json.load(f)
            except (OSError, json.JSONDecodeError, TypeError, ValueError) as e:
                logger.warning(f"Error reading card cache {path}: {e}")
        return None

    def fetch_card_detail_sync(
        self, card_id: int, region: str = "glb", force: bool = False
    ) -> dict[str, Any] | None:
        """
        Synchronously fetches deep card details (/api/card?code={id}) with disk caching.
        Resilient against HTTP 429 rate limits with exponential backoff and smooth cache fallback.
        """
        cached = self.get_cached_card_detail(card_id, region=region)
        if not force and cached:
            return cached

        cooldown = self._get_rate_limit_cooldown()
        if cooldown > 0 and cached:
            return cached

        target_path = os.path.join(self.cards_dir, f"card_{card_id}_{region.lower()}.json")
        card_info = self.client.fetch_card_detail_with_retry(
            card_id,
            region=region,
            has_cached_fallback=cached is not None,
        )
        if card_info:
            atomic_write_json(target_path, card_info)
            return card_info
        return cached

    async def fetch_card_detail_async(
        self,
        card_id: int,
        semaphore: asyncio.Semaphore,
        region: str = "glb",
        force: bool = False,
    ) -> dict[str, Any] | None:
        """
        Asynchronously fetches card deep details (/api/card?code={id}) respecting rate limits.
        """
        cached = self.get_cached_card_detail(card_id, region=region)
        if not force and cached:
            return cached

        async with semaphore:
            cooldown = self._get_rate_limit_cooldown()
            if cooldown > 0:
                if cached:
                    return cached
                await asyncio.sleep(cooldown)

            loop = asyncio.get_running_loop()
            res = await loop.run_in_executor(
                None, self.fetch_card_detail_sync, card_id, region, force
            )
            await asyncio.sleep(0.15)
            return res

    def build_dokkan_card(
        self,
        card_data: dict[str, Any],
        is_rainbow: bool = False,
        is_eza: bool | None = None,
        is_seza: bool | None = None,
        potential_percent: int = 0,
        swipe_page: int = 0,
        grid_slot: int = 0,
    ) -> DokkanCard:
        """Builds a parsed DokkanCard with DefenseProfile, LeaderSkillSpec, PassiveTags, and SATags."""
        return parse_card_from_dokkandb(
            DokkanCard,
            card_data,
            is_rainbow=is_rainbow,
            is_eza=is_eza,
            is_seza=is_seza,
            categories_catalog=self.get_categories(),
            cached_detail_loader=self.get_cached_card_detail,
            potential_percent=potential_percent,
            swipe_page=swipe_page,
            grid_slot=grid_slot,
        )

    def sync_user_box_details(
        self,
        user_box_file: str | None = None,
        concurrency: int = 4,
        region: str = "glb",
        force: bool = False,
    ) -> list[DokkanCard]:
        """
        LAZY DETAILS FETCHING: Reads user_box.json and ONLY fetches detailed card records
        for characters actually owned by the player, respecting rate limits and caching to disk.
        """
        box_path = user_box_file or self.user_box_file
        if not os.path.exists(box_path):
            logger.warning(f"User box file {box_path} does not exist.")
            return []

        try:
            with open(box_path, encoding="utf-8") as f:
                raw_box = json.load(f)
        except Exception:
            logger.exception(f"Failed to read user box file {box_path}")
            return []

        try:
            raw_box = validate_schema_version(raw_box, source=box_path)
        except (ValueError, TypeError) as exc:
            logger.warning(str(exc))
            return []
        card_entries = raw_box.get("cards", [])
        if not card_entries:
            return []

        async def _run_async_sync() -> list[DokkanCard]:
            semaphore = asyncio.Semaphore(concurrency)
            tasks: list[Any] = []
            metadata_map: dict[int, dict[str, Any]] = {}

            for item in card_entries:
                if isinstance(item, dict) and "id" in item:
                    item_dict = cast("dict[str, Any]", item)
                    cid = int(item_dict["id"])
                    metadata_map[cid] = item_dict
                else:
                    continue

                tasks.append(
                    self.fetch_card_detail_async(
                        cid, semaphore=semaphore, region=region, force=force
                    )
                )

            details_results: list[Any] = await asyncio.gather(*tasks, return_exceptions=True)
            dokkan_cards: list[DokkanCard] = []

            for (_cid, meta), res in zip(metadata_map.items(), details_results, strict=False):
                if isinstance(res, dict) and "id" in res:
                    res_dict = cast("dict[str, Any]", res)
                    is_rainbow = bool(meta.get("is_rainbow", False))
                    is_eza = meta.get("is_eza")
                    is_seza = meta.get("is_seza")
                    pot_pct = int(meta.get("potential_percent", 0))
                    swipe_page = int(meta.get("swipe_page", 0))
                    grid_slot = int(meta.get("grid_slot", 0))

                    d_card = self.build_dokkan_card(
                        card_data=res_dict,
                        is_rainbow=is_rainbow,
                        is_eza=is_eza,
                        is_seza=is_seza,
                        potential_percent=pot_pct,
                        swipe_page=swipe_page,
                        grid_slot=grid_slot,
                    )
                    dokkan_cards.append(d_card)
                elif meta.get("name") and meta.get("category_ids") is not None:
                    dokkan_cards.append(DokkanCard.from_dict(meta))

            return dokkan_cards

        try:
            return asyncio.run(_run_async_sync())
        except RuntimeError:
            loop = asyncio.get_event_loop()
            return loop.run_until_complete(_run_async_sync())

    def sync_box_details(
        self,
        box_file: str | None = None,
        concurrency: int = 4,
        region: str = "glb",
        force: bool = False,
        save_to_file: bool = True,
    ) -> list[DokkanCard]:
        """
        Enriches all cards in box_file (defaulting to AppPaths.get_user_box_path())
        with category_ids, LeaderSkillSpec, and passive tactical tags from DokkanDB,
        persisting full models back to disk cache.
        """
        target_path = box_file or self.user_box_file

        cards = self.sync_user_box_details(
            user_box_file=target_path,
            concurrency=concurrency,
            region=region,
            force=force,
        )

        if save_to_file and os.path.exists(target_path):
            try:
                with open(target_path, encoding="utf-8") as f:
                    raw_data = json.load(f)

                meta_map: dict[int, dict[str, Any]] = {}
                raw_dict = cast("dict[str, Any]", raw_data) if isinstance(raw_data, dict) else {}
                entries = cast("list[Any]", raw_dict.get("cards", []))
                for it in entries:
                    if isinstance(it, dict) and "id" in it:
                        it_dict = cast("dict[str, Any]", it)
                        meta_map[int(it_dict["id"])] = it_dict

                enriched_entries: list[dict[str, Any]] = []
                for c in cards:
                    c_dict = c.to_dict()
                    orig = meta_map.get(c.id, {})
                    for k in ("copies", "scanned_at", "best_in_box_partners"):
                        if k in orig and k not in c_dict:
                            c_dict[k] = orig[k]
                    enriched_entries.append(c_dict)

                base_payload: dict[str, Any] = dict(raw_dict)
                base_payload["schema_version"] = CURRENT_SCHEMA_VERSION
                base_payload["cards"] = enriched_entries
                base_payload["unique_cards"] = len(enriched_entries)
                base_payload["updated_at"] = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
                output_payload = base_payload

                atomic_write_json(target_path, output_payload)

                if os.path.abspath(target_path) != os.path.abspath(self.user_box_file):
                    os.makedirs(os.path.dirname(self.user_box_file), exist_ok=True)
                    atomic_write_json(self.user_box_file, output_payload)

                logger.info(
                    f"Enriched and saved {len(cards)} cards to {target_path} and {self.user_box_file}."
                )
            except Exception:
                logger.exception(f"Failed to write enriched box to {target_path}")

        return cards


def load_user_box_card_ids() -> list[int]:
    """Loads player-owned card IDs from schema v3 user_box.json if available."""
    box_path = AppPaths.get_user_box_path()
    if os.path.exists(box_path):
        try:
            with open(box_path, encoding="utf-8") as f:
                data = json.load(f)
            data = validate_schema_version(data, source=box_path)
            cards = data.get("cards")
            if not isinstance(cards, list):
                return []
            ids = [
                int(cast("dict[str, Any]", item)["id"])
                for item in cast("list[Any]", cards)
                if isinstance(item, dict) and "id" in item
            ]
            if ids:
                return ids
        except (OSError, ValueError, TypeError) as e:
            logger.warning(f"Error reading user box file {box_path}: {e}")
    return []


def find_best_linking_partners(
    client: DokkanDBClient,
    card_id: int,
    pool_card_ids: list[int] | None = None,
    top_n: int = 5,
    region: str = "glb",
) -> list[dict[str, Any]]:
    """Finds the best linking partners for a given card ID using DokkanDB catalog & links."""
    catalog = client.get_cards_catalog(region=region)
    card = next((c for c in catalog if c.get("id") == card_id), None)
    if not card:
        full_card = client.get_card(card_id, region=region)
        if not full_card:
            return []
        card = full_card

    card_links = set(card.get("link_ids") or []) - {None}
    if not card_links:
        return []
    card_cats = set(card.get("category_ids") or [])

    links_meta: list[Any] = client.get_links(region=region)
    link_name_map: dict[Any, Any] = {
        cast("dict[str, Any]", link_item)["id"]: cast("dict[str, Any]", link_item)["name"]
        for link_item in links_meta
        if isinstance(link_item, dict) and "id" in link_item and "name" in link_item
    }

    candidates = catalog
    if pool_card_ids:
        pool_set = set(pool_card_ids)
        candidates = [c for c in catalog if c.get("id") in pool_set]

    partners: list[dict[str, Any]] = []
    for other in candidates:
        o_id = other.get("id")
        if not o_id or o_id == card_id:
            continue
        o_links = set(other.get("link_ids") or []) - {None}
        shared_links = card_links & o_links
        if not shared_links:
            continue
        o_cats = set(other.get("category_ids") or [])
        shared_cats = card_cats & o_cats

        shared_link_names = [link_name_map.get(lid, f"Link_{lid}") for lid in shared_links]
        partners.append(
            {
                "card_id": o_id,
                "name": other.get("name"),
                "subname": other.get("subname"),
                "shared_links_count": len(shared_links),
                "shared_links": shared_link_names,
                "shared_categories_count": len(shared_cats),
            }
        )

    partners.sort(
        key=lambda x: (x["shared_links_count"], x["shared_categories_count"]), reverse=True
    )
    return partners[:top_n]


def enrich_card_data(
    client: DokkanDBClient,
    card: dict[str, Any],
    region: str = "glb",
) -> dict[str, Any]:
    """Enriches a card dictionary with full DokkanDB data."""
    cid = int(card.get("id") or 0)
    if not cid:
        return card

    card_data = client.get_card(cid, region=region)
    if not card_data:
        return card

    enriched = dict(card)
    if "name" not in enriched or not enriched["name"] or enriched["name"] == "Unknown":
        enriched["name"] = card_data.get("name")
    if "subname" not in enriched or not enriched["subname"]:
        enriched["subname"] = card_data.get("subname")
    if "rarity" not in enriched:
        enriched["rarity"] = card_data.get("rarity")
    if "element" not in enriched:
        enriched["element"] = card_data.get("element")

    links_meta: list[Any] = client.get_links(region=region)
    link_name_map: dict[Any, Any] = {
        cast("dict[str, Any]", link_item)["id"]: cast("dict[str, Any]", link_item)["name"]
        for link_item in links_meta
        if isinstance(link_item, dict) and "id" in link_item and "name" in link_item
    }
    raw_link_ids: list[Any] = list(card_data.get("link_ids") or [])
    enriched["link_ids"] = [lid for lid in raw_link_ids if lid is not None]
    enriched["links"] = [link_name_map.get(lid, f"Link_{lid}") for lid in enriched["link_ids"]]

    cat_names: list[Any] = list(card_data.get("category_names") or [])
    enriched["categories"] = [c for c in cat_names if c]
    raw_cat_ids: list[Any] = list(card_data.get("category_ids") or [])
    enriched["category_ids"] = [c for c in raw_cat_ids if c is not None]

    leader = card_data.get("eza_leader_skill") or card_data.get("leader_skill")
    if leader:
        enriched["leader_skill"] = leader

    passive = card_data.get("eza_passive_skill_description") or card_data.get(
        "passive_skill_description"
    )
    if passive:
        enriched["passive_skill"] = passive

    sa_descs: Any = (
        card_data.get("special_descriptions_eza") or card_data.get("special_descriptions") or []
    )
    if isinstance(sa_descs, list):
        sa_text = " | ".join(str(s) for s in cast("list[Any]", sa_descs) if s)
        if sa_text:
            enriched["super_attack"] = sa_text

    if "transformations" not in enriched:
        trans_list: list[dict[str, Any]] = []
        trans_data = card_data.get("transformation_data")
        if isinstance(trans_data, list) and trans_data:
            for idx, raw_trans in enumerate(cast("list[Any]", trans_data), start=1):
                if isinstance(raw_trans, dict):
                    trans = cast("dict[str, Any]", raw_trans)
                    trans_list.append(
                        {
                            "form_id": int(trans.get("id") or 0),
                            "form_index": idx,
                            "form_name": str(trans.get("name") or f"Transform_{idx}"),
                            "element": int(trans.get("element") or card_data.get("element", 0)),
                            "links": [
                                str(trans.get(f"link_skill_name_{i}"))
                                for i in range(1, 8)
                                if trans.get(f"link_skill_name_{i}")
                            ],
                            "link_ids": [
                                int(lid)
                                for lid in cast("list[Any]", trans.get("link_ids") or [])
                                if lid is not None
                            ],
                            "passive_skill_text": trans.get("passive_skill_description") or "",
                            "super_attack_text": " | ".join(
                                str(s)
                                for s in cast("list[Any]", trans.get("special_descriptions") or [])
                                if s
                            ),
                            "min_turn": int(trans.get("min_turn", idx + 2)),
                        }
                    )
        elif card_data.get("transformation_names") or card_data.get("transformation_ids"):
            t_names: list[Any] = list(card_data.get("transformation_names") or [])
            t_ids: list[Any] = list(card_data.get("transformation_ids") or [])
            t_elems: list[Any] = list(card_data.get("transformation_elements") or [])
            count = max(len(t_names), len(t_ids))
            for idx in range(count):
                tid = int(t_ids[idx]) if idx < len(t_ids) else 0
                tname = str(t_names[idx]) if idx < len(t_names) else f"Transform_{idx + 1}"
                telem = (
                    int(t_elems[idx]) if idx < len(t_elems) else int(card_data.get("element", 0))
                )
                trans_list.append(
                    {
                        "form_id": tid,
                        "form_index": idx + 1,
                        "form_name": tname,
                        "element": telem,
                        "min_turn": idx + 3,
                    }
                )
        elif isinstance(card_data.get("transformations"), list):
            trans_list = [
                t if isinstance(t, dict) else t.to_dict() for t in card_data["transformations"]
            ]

        if not trans_list:
            tids = parse_transformation_ids(
                card_data.get("transformation_ids") or enriched.get("transformation_ids")
            )
            for idx, tid in enumerate(tids):
                try:
                    side_b_raw = client.get_card(tid) if client else None
                except (OSError, ValueError, TypeError, KeyError, AttributeError):
                    side_b_raw = None
                if not isinstance(side_b_raw, dict):
                    continue
                side_b_name = str(side_b_raw.get("name", "") or "").replace("\n", " ").strip()
                side_b_passive = str(
                    side_b_raw.get("eza_passive_skill_description")
                    or side_b_raw.get("passive_skill_description")
                    or ""
                )
                side_b_elem = int(side_b_raw.get("element", enriched.get("element", 0)) or 0)
                side_b_tags = parse_passive_tags(side_b_passive)
                trans_list.append(
                    {
                        "form_id": tid,
                        "form_index": idx + 1,
                        "form_name": side_b_name,
                        "element": side_b_elem,
                        "min_turn": 4,
                        "passive_skill_text": side_b_passive,
                        "passive_tags": side_b_tags.to_dict(),
                    }
                )

        if trans_list:
            enriched["transformations"] = trans_list

    return enriched


def parse_transformation_ids(raw_tids: Any) -> list[int]:
    """Parses DokkanDB transformation_ids from JSON string, list, or None."""
    if not raw_tids:
        return []
    if isinstance(raw_tids, str):
        try:
            parsed = json.loads(raw_tids)
            raw_tids = cast("list[Any]", parsed) if isinstance(parsed, list) else []
        except (json.JSONDecodeError, TypeError, ValueError):
            return []
    if not isinstance(raw_tids, list):
        return []
    out: list[int] = []
    for item in cast("list[Any]", raw_tids):
        try:
            tid = int(item)
            if tid > 0 and tid not in out:
                out.append(tid)
        except (TypeError, ValueError):
            continue
    return out


def enrich_box_cards(
    client: DokkanDBClient,
    cards: list[dict[str, Any]],
    region: str = "glb",
) -> list[dict[str, Any]]:
    """Enriches player box cards with DokkanDB details and best in-box linking partners."""
    pool_ids = [int(c["id"]) for c in cards if c.get("id")]
    enriched_list: list[dict[str, Any]] = []

    for c in cards:
        cid = int(c.get("id") or 0)
        ec = enrich_card_data(client, c, region=region)
        if cid:
            ec["best_in_box_partners"] = find_best_linking_partners(
                client, cid, pool_card_ids=pool_ids, top_n=3, region=region
            )
        enriched_list.append(ec)
        time.sleep(0.02)

    return enriched_list


__all__ = [
    "DokkanSyncer",
    "enrich_box_cards",
    "enrich_card_data",
    "find_best_linking_partners",
    "load_user_box_card_ids",
    "parse_leader_spec",
    "parse_passive_tags",
    "parse_sa_tags",
    "parse_team_conditional_buffs",
]
