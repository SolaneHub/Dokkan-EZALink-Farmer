"""Stateful DokkanDB catalogs, boss stage cache, category maps, and pool hydration."""

from __future__ import annotations

import contextlib
import json
import logging
import os
import time
from concurrent.futures import ThreadPoolExecutor
from typing import TYPE_CHECKING, Any, cast

from dokkan_scouter.ai.models.card_models import DokkanCard
from dokkan_scouter.ai.parsers.dokkandb_parser import parse_card_from_dokkandb
from dokkan_scouter.core.catalogs.boss_catalog import (
    DEFAULT_STAGE_CACHE_TTL_SECONDS,
    LEGACY_STAGE_ALIASES,
    get_boss_stage,
    get_stage_cache_dir,
    list_boss_stages,
    load_boss_catalog,
    resolve_stage_input,
)
from dokkan_scouter.core.catalogs.category_catalog import (
    get_category_id_by_name,
    get_global_category_map,
    resolve_category_name,
)
from dokkan_scouter.core.catalogs.syncer import (
    DokkanSyncer,
    enrich_box_cards,
    enrich_card_data,
    find_best_linking_partners,
    load_user_box_card_ids,
)
from dokkan_scouter.core.system_tools import AppPaths

if TYPE_CHECKING:
    from dokkan_scouter.integrations.dokkandb.client import DokkanDBClient

logger = logging.getLogger(__name__)


def load_cached_card_detail(tid: int, cache_dir: str | None = None) -> dict[str, Any] | None:
    """Loads a cached DokkanDB card detail JSON from disk if present."""
    cards_dir = os.path.join(cache_dir or AppPaths.get_cache_dir(), "cards")
    for reg in ("glb", "jp"):
        cp = os.path.join(cards_dir, f"card_{tid}_{reg}.json")
        if os.path.exists(cp):
            with (
                contextlib.suppress(OSError, json.JSONDecodeError, TypeError, ValueError),
                open(cp, encoding="utf-8") as fh,
            ):
                loaded = json.load(fh)
                if isinstance(loaded, dict):
                    return cast("dict[str, Any]", loaded)
    return None


def load_catalog_pool(
    dokkandb: DokkanDBClient,
    category_ids: list[int] | set[int] | None = None,
    required_category_names: list[str] | None = None,
    excluded_ids: set[int] | None = None,
    max_unfiltered_candidates: int = 180,
    region: str = "glb",
    *,
    strict_category_filter: bool = True,
) -> list[DokkanCard]:
    """Pre-filters playable catalog stubs and selectively hydrates them with local cache."""
    target_cats: set[int] = {int(c) for c in (category_ids or [])}
    if required_category_names:
        target_cats.update(dokkandb.resolve_category_ids(required_category_names, region=region))

    all_stubs = dokkandb.get_playable_catalog(category_ids=None, region=region)
    excluded = excluded_ids or set()

    def _stub_id(raw: dict[str, Any]) -> int:
        try:
            return int(raw.get("id") or raw.get("card_id") or 0)
        except (TypeError, ValueError):
            return 0

    def _stub_cats(raw: dict[str, Any]) -> set[int]:
        cats: set[int] = set()
        raw_cats: list[Any] = raw.get("category_ids") or raw.get("categories") or []
        for c in raw_cats:
            if isinstance(c, dict):
                c_dict = cast("dict[str, Any]", c)
                if c_dict.get("id") is not None:
                    cats.add(int(c_dict["id"]))
            elif isinstance(c, (int, str)) and str(c).isdigit():
                cats.add(int(c))
        return cats

    non_excluded = [s for s in all_stubs if (cid := _stub_id(s)) > 0 and cid not in excluded]
    cards_dir = os.path.join(dokkandb.cache_dir, "cards")
    reg_lower = region.lower()

    if target_cats and strict_category_filter:
        selected_stubs = [s for s in non_excluded if _stub_cats(s) & target_cats]
    else:
        sorted_stubs = sorted(
            non_excluded,
            key=lambda s: str(s.get("open_at_update") or s.get("open_at") or ""),
            reverse=True,
        )
        cat_stubs = [s for s in non_excluded if _stub_cats(s) & target_cats] if target_cats else []
        seen_ids = {_stub_id(s) for s in cat_stubs}
        top_stubs = [
            s for s in sorted_stubs[:max_unfiltered_candidates] if _stub_id(s) not in seen_ids
        ]
        seen_ids.update(_stub_id(s) for s in top_stubs)
        cached_extras = [
            s
            for s in sorted_stubs[max_unfiltered_candidates:]
            if os.path.exists(os.path.join(cards_dir, f"card_{_stub_id(s)}_{reg_lower}.json"))
            and _stub_id(s) not in seen_ids
        ]
        selected_stubs = cat_stubs + top_stubs + cached_extras

    if not selected_stubs:
        return []

    cached_stubs: list[dict[str, Any]] = []
    uncached_stubs: list[dict[str, Any]] = []
    for stub in selected_stubs:
        cid = _stub_id(stub)
        if os.path.exists(os.path.join(cards_dir, f"card_{cid}_{reg_lower}.json")):
            cached_stubs.append(stub)
        else:
            uncached_stubs.append(stub)

    def _detail_loader(tid: int) -> dict[str, Any] | None:
        return load_cached_card_detail(tid, cache_dir=dokkandb.cache_dir)

    def _hydrate_sub_forms(merged: dict[str, Any]) -> None:
        name_str = str(merged.get("name") or "")
        pass_str = str(
            merged.get("eza_passive_skill_description")
            or merged.get("passive_skill_description")
            or ""
        )
        has_standby = bool(merged.get("standby_skill_name") or merged.get("standby_skill_effect"))
        if " + " not in name_str and "reversible" not in pass_str.lower() and not has_standby:
            return
        for raw_tid in cast("list[Any]", merged.get("transformation_ids") or []):
            if str(raw_tid).isdigit() and (tid := int(raw_tid)) > 0:
                dokkandb.get_card(tid, region=region)
                dokkandb.get_card_stats_with_hp(tid, region=region)
                dokkandb.get_card_calculator_passive(tid, region=region)

    def _hydrate_cached(stub: dict[str, Any]) -> DokkanCard | None:
        cid = _stub_id(stub)
        try:
            full = dokkandb.get_card(cid, region=region)
            dokkandb.get_card_stats_with_hp(cid, region=region)
            dokkandb.get_card_calculator_passive(cid, region=region)
            merged = {**stub, **full} if isinstance(full, dict) else stub
            _hydrate_sub_forms(merged)
            return parse_card_from_dokkandb(DokkanCard, merged, cached_detail_loader=_detail_loader)
        except (OSError, ValueError, TypeError, KeyError, AttributeError) as e:
            logger.debug("Failed hydrating cached card %s: %s", cid, e)
            return None

    cards: list[DokkanCard] = []
    hydrated_count = 0
    if cached_stubs:
        with ThreadPoolExecutor(max_workers=4) as pool:
            for card_obj in pool.map(_hydrate_cached, cached_stubs):
                if card_obj is not None:
                    cards.append(card_obj)
                    hydrated_count += 1

    consecutive_blocked = 0
    blocked_status: int | None = None
    for idx, stub in enumerate(uncached_stubs):
        cid = _stub_id(stub)
        try:
            full = dokkandb.get_card(cid, region=region)
            status = getattr(dokkandb, "last_http_status", None)
            if full is None and status in (403, 429):
                consecutive_blocked += 1
                blocked_status = int(status)
                if consecutive_blocked >= 5:
                    logger.warning(
                        "Aborting card hydration after %d consecutive HTTP %d responses from DokkanDB.",
                        consecutive_blocked,
                        blocked_status,
                    )
                    break
                continue
            consecutive_blocked = 0
            if isinstance(full, dict):
                dokkandb.get_card_stats_with_hp(cid, region=region)
                dokkandb.get_card_calculator_passive(cid, region=region)
                merged_full = {**stub, **full}
                _hydrate_sub_forms(merged_full)
                cards.append(
                    parse_card_from_dokkandb(
                        DokkanCard, merged_full, cached_detail_loader=_detail_loader
                    )
                )
                hydrated_count += 1
            else:
                cards.append(
                    parse_card_from_dokkandb(DokkanCard, stub, cached_detail_loader=_detail_loader)
                )
            if idx + 1 < len(uncached_stubs) and status is not None:
                time.sleep(0.05)
        except (OSError, ValueError, TypeError, KeyError, AttributeError) as e:
            logger.debug("Failed hydrating catalog card %s: %s", cid, e)

    if blocked_status in (403, 429) and hydrated_count < 6:
        raise RuntimeError(
            f"DokkanDB API blocked card detail requests (HTTP {blocked_status}) and only "
            f"{hydrated_count} hydrated cards are available in local cache ({cards_dir}). "
            f"Wait for rate-limit/WAF cooldown or restore your local card cache."
        )

    all_link_ids: list[int] = sorted(
        {
            int(lid)
            for c in cards
            for lid in (
                *cast("list[Any]", getattr(c, "link_ids", None) or []),
                *(
                    tlid
                    for t in (getattr(c, "transformations", None) or ())
                    for tlid in (getattr(t, "link_ids", None) or ())
                ),
            )
            if int(lid) > 0
        }
    )
    if all_link_ids:
        try:
            dokkandb.get_link_skills_lv10(all_link_ids, region=region)
        except (OSError, ValueError, TypeError, KeyError, AttributeError) as e:
            logger.debug("Prefetching link skills failed: %s", e)

    return cards


__all__ = [
    "DEFAULT_STAGE_CACHE_TTL_SECONDS",
    "LEGACY_STAGE_ALIASES",
    "DokkanSyncer",
    "enrich_box_cards",
    "enrich_card_data",
    "find_best_linking_partners",
    "get_boss_stage",
    "get_category_id_by_name",
    "get_global_category_map",
    "get_stage_cache_dir",
    "list_boss_stages",
    "load_boss_catalog",
    "load_cached_card_detail",
    "load_catalog_pool",
    "load_user_box_card_ids",
    "resolve_category_name",
    "resolve_stage_input",
]
