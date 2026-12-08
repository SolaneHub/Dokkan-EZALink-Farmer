"""Unified DokkanDB category map cache and lookup helpers."""

from __future__ import annotations

import json
import logging
import os
from typing import TYPE_CHECKING, Any, cast

from dokkan_eza_link_farmer.core.system_tools import AppPaths

if TYPE_CHECKING:
    from dokkan_eza_link_farmer.integrations.dokkandb_client import DokkanDBClient

logger = logging.getLogger(__name__)

_GLOBAL_CATEGORIES_CACHE: dict[str, dict[int, str] | None] = {"map": None}


def get_global_category_map() -> dict[int, str]:
    """Loads and caches the global category ID -> name mapping from local cache files."""
    cached = _GLOBAL_CATEGORIES_CACHE["map"]
    if cached is not None:
        return cached

    cat_map: dict[int, str] = {}
    cache_dir = AppPaths.get_cache_dir()
    possible_cache_files = [
        os.path.join(cache_dir, "dokkandb_categories_glb.json"),
        os.path.join(cache_dir, "dokkandb_categories.json"),
        os.path.join("data", "dokkandb_categories.json"),
    ]
    for cache_file in possible_cache_files:
        if os.path.exists(cache_file):
            try:
                with open(cache_file, encoding="utf-8") as f:
                    data = json.load(f)
                    if isinstance(data, list):
                        for raw_item in cast("list[Any]", data):
                            if (
                                isinstance(raw_item, dict)
                                and "id" in raw_item
                                and "name" in raw_item
                            ):
                                item = cast("dict[str, Any]", raw_item)
                                cat_map[int(item["id"])] = str(item["name"])
                if cat_map:
                    break
            except (OSError, json.JSONDecodeError, TypeError, ValueError) as e:
                logger.debug("Could not load global categories cache from %s: %s", cache_file, e)

    _GLOBAL_CATEGORIES_CACHE["map"] = cat_map
    return cat_map


def resolve_category_name(cid: int, card: Any, leader: Any) -> str:
    """Maps a category ID to a human-readable name via card, leader, or global catalog."""
    c_ids = getattr(card, "category_ids", None) or ()
    c_names = getattr(card, "categories", None) or ()
    for item_id, item_name in zip(c_ids, c_names, strict=False):
        if item_id == cid and item_name:
            return str(item_name)

    l_ids = getattr(leader, "category_ids", None) or ()
    l_names = getattr(leader, "categories", None) or ()
    for item_id, item_name in zip(l_ids, l_names, strict=False):
        if item_id == cid and item_name:
            return str(item_name)

    global_map = get_global_category_map()
    return global_map.get(cid) or str(cid)


def get_category_id_by_name(cat_name: str, dokkandb: DokkanDBClient | None = None) -> int | None:
    """Resolves a category name to its integer ID via the global map or DokkanDB client."""
    target_lower = cat_name.strip().lower()
    if not target_lower:
        return None
    global_map = get_global_category_map()
    for cid, name in global_map.items():
        if name.strip().lower() == target_lower:
            return cid

    if dokkandb is not None:
        try:
            cats: Any = dokkandb.get_categories()
            if isinstance(cats, list):
                for raw_item in cast("list[Any]", cats):
                    if isinstance(raw_item, dict) and "id" in raw_item and "name" in raw_item:
                        item = cast("dict[str, Any]", raw_item)
                        if str(item["name"]).strip().lower() == target_lower:
                            cid = int(item["id"])
                            global_map[cid] = str(item["name"])
                            return cid
        except (OSError, TypeError, ValueError, KeyError, AttributeError) as e:
            logger.debug("Failed resolving category id via dokkandb.get_categories: %s", e)

    return None


__all__ = [
    "get_category_id_by_name",
    "get_global_category_map",
    "resolve_category_name",
]
