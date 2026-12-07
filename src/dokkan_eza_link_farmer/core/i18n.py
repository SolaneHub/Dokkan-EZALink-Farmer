from __future__ import annotations

import os
from typing import Any

import yaml

from dokkan_eza_link_farmer.core.system_tools import get_resource_path

DEFAULT_LANGUAGE = "en"
_I18N_STATE: dict[str, Any] = {"language": DEFAULT_LANGUAGE, "loaded": False}
_catalogs: dict[str, dict[str, Any]] = {}


def _load_all_locales() -> None:
    """Loads all translation catalogs from the locales directory."""
    _catalogs.clear()

    locales_dir = get_resource_path("locales")
    if not os.path.isdir(locales_dir):
        # Fallback to local locales directory
        local_dir = os.path.abspath("locales")
        if os.path.isdir(local_dir):
            locales_dir = local_dir

    if os.path.isdir(locales_dir):
        for entry in os.listdir(locales_dir):
            if entry.endswith((".yaml", ".yml")):
                lang_code = os.path.splitext(entry)[0].lower()
                filepath = os.path.join(locales_dir, entry)
                try:
                    with open(filepath, encoding="utf-8") as f:
                        data = yaml.safe_load(f) or {}
                        _catalogs[lang_code] = data
                except (OSError, yaml.YAMLError) as exc:
                    import logging

                    logging.getLogger(__name__).debug("Failed loading locale %s: %s", filepath, exc)

    _I18N_STATE["loaded"] = True


def get_available_languages() -> list[str]:
    """Returns list of loaded language codes."""
    if not _I18N_STATE["loaded"]:
        _load_all_locales()
    langs = sorted(_catalogs.keys())
    if DEFAULT_LANGUAGE not in langs:
        langs.insert(0, DEFAULT_LANGUAGE)
    return langs


def set_language(lang_code: str | None) -> bool:
    """
    Sets active language code. Defaults to 'en' if code is empty or unsupported.
    """
    if not _I18N_STATE["loaded"]:
        _load_all_locales()

    if not lang_code:
        _I18N_STATE["language"] = DEFAULT_LANGUAGE
        return True

    clean = lang_code.strip().lower()
    if clean in _catalogs:
        _I18N_STATE["language"] = clean
        return True

    _I18N_STATE["language"] = DEFAULT_LANGUAGE
    return False


def get_language() -> str:
    """Returns active language code."""
    return str(_I18N_STATE["language"])


get_current_language = get_language


def _lookup_key(catalog: dict[str, Any], key: str) -> str | None:
    """Navigates dot-separated key inside a nested dictionary."""
    parts = key.split(".")
    curr: Any = catalog
    for p in parts:
        if isinstance(curr, dict) and p in curr:
            curr = curr[p]
        else:
            return None
    if isinstance(curr, str):
        return curr
    return None


def t(key: str, **kwargs: Any) -> str:
    """
    Translates a dot-notated key into the active language, with fallback to English.
    Interpolates any keyword arguments provided (e.g. t('msg', count=5)).
    """
    if not _I18N_STATE["loaded"]:
        _load_all_locales()

    # 1. Try active language
    active_lang = str(_I18N_STATE["language"])
    val = None
    if active_lang in _catalogs:
        val = _lookup_key(_catalogs[active_lang], key)

    # 2. Fallback to default English
    if val is None and DEFAULT_LANGUAGE in _catalogs:
        val = _lookup_key(_catalogs[DEFAULT_LANGUAGE], key)

    # 3. Fallback to raw key if not found in catalogs
    if val is None:
        val = key

    # Format parameters if provided
    if kwargs:
        try:
            return val.format(**kwargs)
        except (KeyError, IndexError, ValueError, TypeError):
            return val
    return val
