"""Canonical persistence layer for ``user_box.json``."""

from __future__ import annotations

import json
import logging
import os
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any, cast

from dokkan_scouter.ai.models.art_variants import (
    get_canonical_card_id,
    is_art_variant,
)
from dokkan_scouter.ai.models.card_models import DokkanCard
from dokkan_scouter.core.system_tools import AppPaths, atomic_write_json

if TYPE_CHECKING:
    from collections.abc import Callable

type BoxEnrichFn = Callable[[Any, list[dict[str, Any]]], list[dict[str, Any]]]

logger = logging.getLogger(__name__)


def resolve_box_path(preferred_path: str | None = None) -> str:
    """Resolves canonical user box path (``AppPaths.get_user_box_path()`` unless overridden)."""
    return preferred_path or AppPaths.get_user_box_path()


def load_user_box_data(path: str | None = None) -> dict[str, Any]:
    """Loads a user box JSON file and validates its structure.

    Raises ValueError/TypeError/OSError if the file is unreadable, corrupted, or malformed.
    """
    target_path = resolve_box_path(path)
    with open(target_path, encoding="utf-8") as f:
        try:
            data = json.load(f)
        except json.JSONDecodeError as exc:
            raise ValueError(f"Corrupted JSON in box file {target_path}: {exc}") from exc

    if not isinstance(data, dict):
        raise TypeError(
            f"Corrupted box file {target_path}: expected JSON object, got {type(data).__name__}."
        )
    data_dict = cast("dict[str, Any]", data)
    if not isinstance(data_dict.get("cards"), list):
        raise TypeError(f"Corrupted box file {target_path}: 'cards' must be a list.")
    return data_dict


def get_user_box_card_ids(path: str | None = None) -> list[int]:
    """Reads player-owned card IDs from ``user_box.json`` if available."""
    target_path = resolve_box_path(path)
    if not os.path.exists(target_path):
        return []
    try:
        data = load_user_box_data(target_path)
        cards = cast("list[Any]", data.get("cards", []))
        return [
            int(cast("dict[str, Any]", item)["id"])
            for item in cards
            if isinstance(item, dict) and "id" in item
        ]
    except (OSError, ValueError, TypeError) as e:
        logger.warning("Error reading user box file %s: %s", target_path, e)
        return []


def load_existing_box(output_file: str | None = None) -> dict[int, dict[str, Any]]:
    """Loads previously scanned cards so scans are resumable."""
    target_path = resolve_box_path(output_file)
    cards: dict[int, dict[str, Any]] = {}
    if os.path.exists(target_path):
        data = load_user_box_data(target_path)
        for raw_item in cast("list[Any]", data.get("cards", [])):
            if isinstance(raw_item, dict) and "id" in raw_item:
                item = cast("dict[str, Any]", raw_item)
                cards[int(item["id"])] = item
        logger.info("Loaded %d existing cards from %s", len(cards), target_path)
    return cards


def save_box_payload(output_file: str | os.PathLike[str], payload: dict[str, Any]) -> None:
    """Atomically persists a pre-built ``user_box.json`` payload dictionary."""
    atomic_write_json(output_file, payload)


def save_box(
    output_file: str,
    scanned_cards: dict[int, dict[str, Any]],
    dokkandb: Any = None,
    enrich: bool = True,
    enrich_fn: BoxEnrichFn | None = None,
) -> None:
    """Persists discovered cards to ``output_file``, optionally enriching with ``enrich_fn``."""
    card_list = list(scanned_cards.values())
    if enrich and dokkandb and enrich_fn is not None:
        try:
            card_list = enrich_fn(dokkandb, card_list)
            for ec in card_list:
                cid = int(ec.get("id") or 0)
                if cid and cid in scanned_cards:
                    orig = scanned_cards[cid]
                    ec["copies"] = orig.get("copies", 1)
                    ec["swipe_page"] = orig.get("swipe_page", 0)
                    ec["grid_slot"] = orig.get("grid_slot", 0)
                    ec["subname"] = orig.get("subname") or ec.get("subname", "")
                    ec["is_rainbow"] = orig.get("is_rainbow", False)
                    ec["is_eza"] = orig.get("is_eza", False)
                    ec["is_seza"] = orig.get("is_seza", False)
                    ec["potential_percent"] = orig.get("potential_percent", 0)
                    ec["canonical_id"] = orig.get("canonical_id", get_canonical_card_id(cid))
                    ec["is_art_variant"] = orig.get("is_art_variant", is_art_variant(cid))
                    if "scanned_at" in orig:
                        ec["scanned_at"] = orig["scanned_at"]
                    ec.setdefault("leader_skill", orig.get("leader_skill", ""))
                    ec.setdefault("super_attack", orig.get("super_attack", ""))
                    ec.setdefault("categories", orig.get("categories", []))
                    for k in (
                        "leader_spec",
                        "passive_tags",
                        "sa_tags",
                        "link_ids",
                        "category_ids",
                        "links",
                        "categories",
                        "leader_skill",
                        "super_attack",
                        "best_in_box_partners",
                    ):
                        if k not in ec and k in orig:
                            ec[k] = orig[k]
                    scanned_cards[cid] = ec
        except (OSError, ValueError, TypeError, KeyError, RuntimeError) as exc:
            logger.warning("Error enriching box with DokkanDB: %s", exc)

    # Ensure base contract guarantees on all card dictionaries in card_list
    for c in card_list:
        c.setdefault("subname", "")
        c.setdefault("is_rainbow", False)
        c.setdefault("leader_skill", "")
        c.setdefault("super_attack", "")
        c.setdefault("categories", [])

    total_instances = sum(int(c.get("copies", 1)) for c in scanned_cards.values())
    payload = {
        "updated_at": datetime.now(UTC).isoformat(),
        "total_cards": total_instances,
        "unique_cards": len(scanned_cards),
        "cards": card_list,
    }
    save_box_payload(output_file, payload)


def load_user_box(box_path: str | None = None) -> list[DokkanCard]:
    """Loads and parses ``user_box.json`` into ``DokkanCard`` objects."""
    from dokkan_scouter.core.catalogs.syncer import DokkanSyncer

    target_path = resolve_box_path(box_path)
    if not os.path.exists(target_path):
        raise FileNotFoundError(
            f"Box file {target_path} not found. Run a box scan first or check your box path."
        )

    data_dict = load_user_box_data(target_path)
    card_dicts: list[Any] = data_dict.get("cards", [])
    syncer = DokkanSyncer()

    cards: list[DokkanCard] = []
    for c in card_dicts:
        if not isinstance(c, dict):
            continue
        c_dict = cast("dict[str, Any]", c)
        try:
            cards.append(DokkanCard.from_dict(c_dict))
        except (ValueError, TypeError, KeyError, AttributeError):
            try:
                cards.append(syncer.build_dokkan_card(c_dict))
            except (ValueError, TypeError, KeyError, AttributeError) as inner_e:
                logger.debug("Failed parsing card %s: %s", c_dict.get("id"), inner_e)

    if not cards:
        raise ValueError(
            f"Box file {target_path} contains 0 valid cards. Run a box scan or check the file."
        )

    logger.info("Loaded %d cards from %s", len(cards), target_path)
    return cards


__all__ = [
    "BoxEnrichFn",
    "get_user_box_card_ids",
    "load_existing_box",
    "load_user_box",
    "load_user_box_data",
    "resolve_box_path",
    "save_box",
    "save_box_payload",
]
