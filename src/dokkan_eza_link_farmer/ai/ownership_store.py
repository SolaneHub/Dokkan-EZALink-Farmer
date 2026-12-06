from __future__ import annotations

import json
import logging
import os
import tempfile
from typing import TYPE_CHECKING

from dokkan_eza_link_farmer.core.system_tools import AppPaths

if TYPE_CHECKING:
    from collections.abc import Iterable
    from pathlib import Path

logger = logging.getLogger(__name__)


class OwnershipStore:
    """Lightweight persistent store for lazy unit ownership (~/.dokkan-farmer/ownership.json)."""

    SCHEMA_VERSION = 1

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
            if isinstance(data, dict):
                owned_raw = data.get("owned", [])
                missing_raw = data.get("missing", [])
                if isinstance(owned_raw, list):
                    self._owned = {int(x) for x in owned_raw if str(x).isdigit()}
                if isinstance(missing_raw, list):
                    self._missing = {int(x) for x in missing_raw if str(x).isdigit()}
                # Enforce mutual exclusion on load
                self._missing -= self._owned
        except Exception as e:
            logger.warning(f"Failed loading ownership store {self.path}: {e}")
        return self

    def save(self) -> None:
        """Atomically writes ownership.json using a temporary file and os.replace."""
        parent = os.path.dirname(self.path)
        if parent:
            os.makedirs(parent, exist_ok=True)
        payload = {
            "version": self.SCHEMA_VERSION,
            "owned": sorted(self._owned),
            "missing": sorted(self._missing),
        }
        fd, tmp_path = tempfile.mkstemp(prefix=".ownership_", suffix=".tmp", dir=parent or ".")
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                json.dump(payload, f, ensure_ascii=False, indent=2)
            os.replace(tmp_path, self.path)
        except Exception:
            if os.path.exists(tmp_path):
                os.unlink(tmp_path)
            raise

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
