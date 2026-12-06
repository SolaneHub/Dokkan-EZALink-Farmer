"""Box storage resolution, loading, saving, and cache synchronization."""

from __future__ import annotations

import json
import logging
import os
import shutil
from datetime import UTC, datetime
from typing import Any

from dokkan_eza_link_farmer.ai.art_variants import (
    get_canonical_card_id,
    is_art_variant,
)
from dokkan_eza_link_farmer.core.system_tools import AppPaths

logger = logging.getLogger(__name__)

CANONICAL_BOX_PATH = "config/box.json"


def resolve_box_path(preferred_path: str | None = None) -> str:
    """Resolves canonical user box path (config/box.json or AppPaths.get_user_box_path())."""
    current_canonical_box = AppPaths.get_user_box_path()
    if preferred_path and preferred_path not in (
        current_canonical_box,
        CANONICAL_BOX_PATH,
    ):
        return preferred_path
    if os.path.exists(CANONICAL_BOX_PATH):
        return CANONICAL_BOX_PATH
    if os.path.exists(current_canonical_box):
        return current_canonical_box
    return preferred_path or CANONICAL_BOX_PATH


def sync_box_cache(source_path: str, target_path: str | None = None) -> None:
    """Synchronizes source box file between config/box.json and AppPaths user_box.json."""
    if not source_path or not os.path.exists(source_path):
        return
    current_canonical_box = AppPaths.get_user_box_path()
    if target_path:
        destinations = [target_path]
    elif os.path.abspath(source_path) == os.path.abspath(CANONICAL_BOX_PATH):
        destinations = [current_canonical_box]
    elif os.path.abspath(source_path) == os.path.abspath(current_canonical_box):
        destinations = [CANONICAL_BOX_PATH]
    else:
        return

    source_real = os.path.abspath(source_path)
    for dest in destinations:
        if not dest:
            continue
        dest_real = os.path.abspath(dest)
        if source_real != dest_real:
            try:
                os.makedirs(os.path.dirname(dest_real), exist_ok=True)
                shutil.copy2(source_path, dest_real)
                logger.debug("Synchronized box file from %s to %s", source_path, dest_real)
            except Exception as exc:
                logger.debug("Failed to sync box from %s to %s: %s", source_path, dest_real, exc)


def _normalize_legacy_box_payload(data: Any, box_path: str) -> tuple[dict[str, Any], int | str]:
    """Normalizes a legacy (v1/v2 or unversioned) box payload to schema_version == 3."""
    if isinstance(data, list):
        old_ver: int | str = 0
        raw_cards = data
        meta: dict[str, Any] = {}
    elif isinstance(data, dict):
        raw_ver = data.get("schema_version")
        if raw_ver is not None and not isinstance(raw_ver, int):
            raise ValueError(
                f"Corrupted box schema in {box_path}: invalid schema_version {raw_ver!r}"
            )
        if raw_ver is not None and raw_ver > 3:
            raise ValueError(
                f"Unsupported future box schema in {box_path}: schema_version={raw_ver} > 3"
            )
        old_ver = raw_ver if raw_ver is not None else 0
        raw_cards = data.get("cards") if "cards" in data else data.get("units")
        if not isinstance(raw_cards, list):
            raise TypeError(f"Corrupted box file {box_path}: missing 'cards' list.")
        meta = data
    else:
        raise TypeError(
            f"Corrupted box file {box_path}: expected JSON object or list, got {type(data).__name__}."
        )

    migrated_cards: list[dict[str, Any]] = []
    for item in raw_cards:
        if not isinstance(item, dict) or "id" not in item:
            continue
        card = dict(item)
        cid = int(card["id"])
        card["id"] = cid
        card.setdefault("subname", "")
        card.setdefault("is_rainbow", bool(card.get("rainbow", False)))
        card.setdefault("potential_percent", int(card.get("hidden_potential", 0) or 0))
        card.setdefault("is_eza", bool(card.get("has_eza", False)))
        card.setdefault("leader_skill", "")
        card.setdefault("super_attack", "")
        card.setdefault("categories", [])
        card.setdefault("canonical_id", get_canonical_card_id(cid))
        card.setdefault("is_art_variant", is_art_variant(cid))
        migrated_cards.append(card)

    total_instances = sum(int(c.get("copies", 1) or 1) for c in migrated_cards)
    payload: dict[str, Any] = {
        "schema_version": 3,
        "updated_at": meta.get("updated_at") or datetime.now(UTC).isoformat(),
        "total_cards": meta.get("total_cards", total_instances),
        "unique_cards": len(migrated_cards),
        "cards": migrated_cards,
    }
    return payload, old_ver


def load_and_migrate_box(output_file: str | None = None) -> dict[str, Any]:
    """Loads a box JSON file, migrating legacy schemas (< 3) to schema_version == 3 with backup.

    Raises ValueError/OSError if the file is unreadable or corrupted.
    """
    target_path = resolve_box_path(output_file)
    with open(target_path, encoding="utf-8") as f:
        try:
            data = json.load(f)
        except json.JSONDecodeError as exc:
            raise ValueError(f"Corrupted JSON in box file {target_path}: {exc}") from exc

    if isinstance(data, dict) and data.get("schema_version") == 3:
        if not isinstance(data.get("cards"), list):
            raise ValueError(f"Corrupted box file {target_path}: 'cards' must be a list.")
        return data

    payload, old_ver = _normalize_legacy_box_payload(data, target_path)
    timestamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
    backup_path = f"{target_path}.v{old_ver}.{timestamp}.bak"
    shutil.copy2(target_path, backup_path)
    logger.info(
        "Migrated box %s from schema v%s to v3 (backup saved to %s, %d cards).",
        target_path,
        old_ver,
        backup_path,
        len(payload["cards"]),
    )
    with open(target_path, "w", encoding="utf-8") as f:
        json.dump(payload, f, ensure_ascii=False, indent=2)
    sync_box_cache(target_path)
    return payload


def load_existing_box(output_file: str | None = None) -> dict[int, dict[str, Any]]:
    """Loads previously scanned cards (migrating legacy schemas to v3) so scans are resumable."""
    target_path = resolve_box_path(output_file)
    cards: dict[int, dict[str, Any]] = {}
    if os.path.exists(target_path):
        data = load_and_migrate_box(target_path)
        for item in data.get("cards", []):
            if isinstance(item, dict) and "id" in item:
                cards[int(item["id"])] = item
        logger.info("Loaded %d existing cards from %s", len(cards), target_path)
    return cards


def save_box(
    output_file: str,
    scanned_cards: dict[int, dict[str, Any]],
    dokkandb: Any = None,
    enrich: bool = True,
) -> None:
    """Persists discovered cards to output_file, optionally enriching with DokkanDB details."""
    os.makedirs(os.path.dirname(os.path.abspath(output_file)), exist_ok=True)
    card_list = list(scanned_cards.values())
    if enrich and dokkandb:
        try:
            enriched = dokkandb.enrich_box(card_list)
            if isinstance(enriched, list):
                card_list = enriched
                for ec in card_list:
                    if isinstance(ec, dict):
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
                            ec["canonical_id"] = orig.get(
                                "canonical_id", get_canonical_card_id(cid)
                            )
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
        except Exception as exc:
            logger.warning("Error enriching box with DokkanDB: %s", exc)

    # Ensure base contract guarantees on all card dictionaries in card_list
    for c in card_list:
        if isinstance(c, dict):
            c.setdefault("subname", "")
            c.setdefault("is_rainbow", False)
            c.setdefault("leader_skill", "")
            c.setdefault("super_attack", "")
            c.setdefault("categories", [])

    total_instances = sum(int(c.get("copies", 1)) for c in scanned_cards.values())
    payload = {
        "schema_version": 3,
        "updated_at": datetime.now(UTC).isoformat(),
        "total_cards": total_instances,
        "unique_cards": len(scanned_cards),
        "cards": card_list,
    }
    with open(output_file, "w", encoding="utf-8") as f:
        json.dump(payload, f, ensure_ascii=False, indent=2)
    sync_box_cache(output_file)


__all__ = [
    "CANONICAL_BOX_PATH",
    "load_and_migrate_box",
    "load_existing_box",
    "resolve_box_path",
    "save_box",
    "sync_box_cache",
]
