"""Persistent local storage for user box, ownership state, and episodic endgame memory."""

from __future__ import annotations

import json
import logging
import os
from typing import Any, cast

from dokkan_scouter.ai.models.card_models import DokkanCard
from dokkan_scouter.core.catalogs.syncer import DokkanSyncer
from dokkan_scouter.core.storage.memory import EpisodicMemory
from dokkan_scouter.core.storage.ownership_store import OwnershipStore
from dokkan_scouter.core.system_tools import AppPaths

logger = logging.getLogger(__name__)


def resolve_box_path(preferred_path: str | None = None) -> str:
    """Resolves canonical user box path (`AppPaths.get_user_box_path()` unless overridden)."""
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
    """Reads player-owned card IDs from `user_box.json` if available."""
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


def load_user_box(box_path: str | None = None) -> list[DokkanCard]:
    """Loads and parses `user_box.json` into `DokkanCard` objects."""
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
    "EpisodicMemory",
    "OwnershipStore",
    "get_user_box_card_ids",
    "load_user_box",
    "load_user_box_data",
    "resolve_box_path",
]
