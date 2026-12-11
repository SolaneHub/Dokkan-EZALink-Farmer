from __future__ import annotations

import contextlib
import json
import logging
import os
from typing import TYPE_CHECKING, Any, cast

from dokkan_scouter.core.system_tools import (
    AppPaths,
    atomic_write_json,
)

if TYPE_CHECKING:
    from collections.abc import Iterable
    from pathlib import Path

logger = logging.getLogger(__name__)


class OwnershipStore:
    """Lightweight persistent store for lazy unit ownership (~/.dokkan-scouter/ownership.json)."""

    def __init__(self, path: str | Path | None = None) -> None:
        if path is None:
            path = os.path.join(AppPaths.get_base_dir(), "ownership.json")
        self.path = os.path.abspath(str(path))
        self._owned: set[int] = set()
        self._missing: set[int] = set()
        self.load()

    def load(self) -> OwnershipStore:
        """Loads ownership.json if present; initializes empty sets otherwise."""
        self._owned.clear()
        self._missing.clear()
        if not os.path.exists(self.path):
            return self
        try:
            with open(self.path, encoding="utf-8") as f:
                data = json.load(f)
        except (OSError, json.JSONDecodeError) as e:
            logger.warning(
                "Failed loading ownership store %s (%s); backing up and resetting.", self.path, e
            )
            with contextlib.suppress(OSError):
                os.replace(self.path, f"{self.path}.bak")
            self._owned.clear()
            self._missing.clear()
            return self

        if not isinstance(data, dict):
            logger.warning(
                "Invalid ownership store %s (expected JSON object, got %s); backing up and resetting.",
                self.path,
                type(data).__name__,
            )
            with contextlib.suppress(OSError):
                os.replace(self.path, f"{self.path}.bak")
            return self

        data_dict = cast("dict[str, Any]", data)
        owned_raw: Any = data_dict.get("owned", [])
        missing_raw: Any = data_dict.get("missing", [])
        if isinstance(owned_raw, list):
            self._owned = {int(x) for x in cast("list[Any]", owned_raw) if str(x).isdigit()}
        if isinstance(missing_raw, list):
            self._missing = {int(x) for x in cast("list[Any]", missing_raw) if str(x).isdigit()}
        # Enforce mutual exclusion on load
        self._missing -= self._owned
        return self

    def save(self) -> None:
        """Atomically writes ownership.json."""
        payload = {
            "owned": sorted(self._owned),
            "missing": sorted(self._missing),
        }
        atomic_write_json(self.path, payload)

    def mark_owned(self, card_ids: Iterable[int]) -> None:
        """Marks card IDs as owned and removes them from missing."""
        ids = {int(cid) for cid in card_ids if int(cid) > 0}
        self._owned.update(ids)
        self._missing.difference_update(ids)

    def mark_missing(self, card_ids: Iterable[int]) -> None:
        """Marks card IDs as missing and removes them from owned."""
        ids = {int(cid) for cid in card_ids if int(cid) > 0}
        self._missing.update(ids)
        self._owned.difference_update(ids)

    def reset_missing(self) -> None:
        """Clears only the missing set."""
        self._missing.clear()

    def reset_all(self) -> None:
        """Clears both owned and missing sets."""
        self._owned.clear()
        self._missing.clear()

    def is_owned(self, card_id: int) -> bool:
        """Returns True if card_id is recorded as owned."""
        return int(card_id) in self._owned

    def is_missing(self, card_id: int) -> bool:
        """Returns True if card_id is recorded as missing."""
        return int(card_id) in self._missing

    @property
    def owned_ids(self) -> set[int]:
        """Returns a copy of owned card IDs."""
        return set(self._owned)

    @property
    def excluded_ids(self) -> set[int]:
        """Returns card IDs to exclude from team solving (missing units)."""
        return set(self._missing)
