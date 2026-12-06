"""Box storage resolution, loading, and saving."""

from __future__ import annotations

import json
import logging
import os
import tempfile
from datetime import UTC, datetime
from typing import Any

from dokkan_eza_link_farmer.ai.art_variants import (
    get_canonical_card_id,
    is_art_variant,
)
from dokkan_eza_link_farmer.core.system_tools import AppPaths

logger = logging.getLogger(__name__)


def resolve_box_path(preferred_path: str | None = None) -> str:
    """Resolves canonical user box path (AppPaths.get_user_box_path() unless overridden)."""
    return preferred_path or AppPaths.get_user_box_path()


def load_user_box_data(path: str | None = None) -> dict[str, Any]:
    """Loads a user box JSON file and validates that schema_version == 3.

    Raises ValueError/OSError if the file is unreadable, corrupted, or has an unsupported schema.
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
    if data.get("schema_version") != 3:
        raise ValueError(
            f"Unsupported box schema in {target_path}: "
            f"expected schema_version == 3, got {data.get('schema_version')!r}."
        )
    if not isinstance(data.get("cards"), list):
        raise TypeError(f"Corrupted box file {target_path}: 'cards' must be a list.")
    return data


def get_user_box_card_ids(path: str | None = None) -> list[int]:
    """Reads player-owned card IDs from schema v3 user_box.json if available."""
    target_path = resolve_box_path(path)
    if not os.path.exists(target_path):
        return []
    try:
        data = load_user_box_data(target_path)
        cards = data.get("cards", [])
        return [int(item["id"]) for item in cards if isinstance(item, dict) and "id" in item]
    except (OSError, ValueError, TypeError) as e:
        logger.warning("Error reading user box file %s: %s", target_path, e)
        return []


def load_existing_box(output_file: str | None = None) -> dict[int, dict[str, Any]]:
    """Loads previously scanned cards (schema_version == 3) so scans are resumable."""
    target_path = resolve_box_path(output_file)
    cards: dict[int, dict[str, Any]] = {}
    if os.path.exists(target_path):
        data = load_user_box_data(target_path)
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
            from dokkan_eza_link_farmer.ai.syncer import enrich_box_cards

            card_list = enrich_box_cards(dokkandb, card_list)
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
        except Exception as exc:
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
        "schema_version": 3,
        "updated_at": datetime.now(UTC).isoformat(),
        "total_cards": total_instances,
        "unique_cards": len(scanned_cards),
        "cards": card_list,
    }
    target_dir = os.path.dirname(os.path.abspath(output_file))
    fd, tmp_path = tempfile.mkstemp(dir=target_dir, prefix=".box_", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(payload, f, ensure_ascii=False, indent=2)
        os.replace(tmp_path, output_file)
    except Exception:
        if os.path.exists(tmp_path):
            os.unlink(tmp_path)
        raise


__all__ = [
    "get_user_box_card_ids",
    "load_existing_box",
    "load_user_box_data",
    "resolve_box_path",
    "save_box",
]
