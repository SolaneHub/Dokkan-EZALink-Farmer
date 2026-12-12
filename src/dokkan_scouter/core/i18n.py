from __future__ import annotations

import logging
import os
from typing import Any, cast

import yaml

from dokkan_scouter.core.system_tools import get_resource_path

DEFAULT_LANGUAGE = "en"
_I18N_STATE: dict[str, Any] = {"loaded": False}
_catalog: dict[str, Any] = {}


def _load_locale() -> None:
    """Loads the English translation catalog from assets/locales/en.yaml."""
    _catalog.clear()

    locales_dir = get_resource_path("locales")
    if not os.path.isdir(locales_dir):
        local_dir = os.path.abspath("locales")
        if os.path.isdir(local_dir):
            locales_dir = local_dir

    filepath = os.path.join(locales_dir, "en.yaml")
    if os.path.isfile(filepath):
        try:
            with open(filepath, encoding="utf-8") as f:
                data: Any = yaml.safe_load(f) or {}
                if isinstance(data, dict):
                    _catalog.update(cast("dict[str, Any]", data))
        except (OSError, yaml.YAMLError) as exc:
            logging.getLogger(__name__).debug("Failed loading locale %s: %s", filepath, exc)

    _I18N_STATE["loaded"] = True


def get_available_languages() -> list[str]:
    """Returns supported language codes."""
    return [DEFAULT_LANGUAGE]


def set_language(lang_code: str | None) -> bool:
    """English-only runtime: accepts None/empty/'en', rejects other codes."""
    if not lang_code:
        return True
    return lang_code.strip().lower() == DEFAULT_LANGUAGE


def get_language() -> str:
    """Returns active language code."""
    return DEFAULT_LANGUAGE


get_current_language = get_language


def _lookup_key(catalog: dict[str, Any], key: str) -> str | None:
    """Navigates dot-separated key inside a nested dictionary."""
    parts = key.split(".")
    curr: Any = catalog
    for p in parts:
        if isinstance(curr, dict) and p in curr:
            curr = cast("dict[str, Any]", curr)[p]
        else:
            return None
    if isinstance(curr, str):
        return curr
    return None


def t(key: str, **kwargs: Any) -> str:
    """
    Translates a dot-notated key using assets/locales/en.yaml.
    Interpolates any keyword arguments provided (e.g. t('msg', count=5)).
    """
    if not _I18N_STATE["loaded"]:
        _load_locale()

    val = _lookup_key(_catalog, key)
    if val is None:
        val = key

    if kwargs:
        try:
            return val.format(**kwargs)
        except (KeyError, IndexError, ValueError, TypeError):
            return val
    return val
