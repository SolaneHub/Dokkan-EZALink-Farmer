"""Fallback card hydrator backed by Dokkan Info's server-rendered :datajson payload.

Used automatically by ``DokkanDBClient.get_card()`` when ``api.dokkandb.com/api/card``
returns HTTP 403/unavailable and no local cached card JSON exists on disk.
"""

from __future__ import annotations

import contextlib
import html
import json
import logging
import re
from typing import Any

import requests

logger = logging.getLogger(__name__)

_DATAJSON_RE = re.compile(r':datajson="([^"]+)"')
_DOKKANINFO_HEADERS: dict[str, str] = {
    "User-Agent": "Dokkan-EZALink-Farmer/1.0",
    "Accept": "text/html,application/xhtml+xml",
}


def _extract_datajson(page_html: str) -> dict[str, Any] | None:
    """Extracts and parses the embedded ``:datajson`` Vue prop from a Dokkan Info card page."""
    match = _DATAJSON_RE.search(page_html)
    if not match:
        return None
    try:
        parsed = json.loads(html.unescape(match.group(1)))
    except (json.JSONDecodeError, ValueError):
        return None
    return parsed if isinstance(parsed, dict) else None


def _extract_sa_descriptions(data: dict[str, Any]) -> list[str]:
    """Extracts Super Attack effect descriptions from ``super_attacks``."""
    out: list[str] = []
    for sa in data.get("super_attacks") or []:
        if not isinstance(sa, dict):
            continue
        atk = sa.get("attack")
        if isinstance(atk, dict):
            desc = str(atk.get("description") or "").strip()
            if desc and desc not in out:
                out.append(desc)
    return out


def _extract_passive_text(data: dict[str, Any]) -> str:
    """Extracts itemized or plain passive skill description from a Dokkan Info payload."""
    ps = data.get("passive_skill")
    if isinstance(ps, dict):
        return str(ps.get("itemized_description") or ps.get("description") or "").strip()
    return str(ps or "").strip()


def _extract_leader_text(data: dict[str, Any]) -> str:
    """Extracts Leader Skill description from a Dokkan Info payload."""
    ls = data.get("leader_skill")
    if isinstance(ls, dict):
        return str(ls.get("description") or "").strip()
    return str(ls or "").strip()


def parse_dokkaninfo_datajson(
    card_id: int,
    base_data: dict[str, Any],
    eza_data: dict[str, Any] | None = None,
) -> dict[str, Any] | None:
    """Converts Dokkan Info ``:datajson`` payload(s) into ``DokkanCard.from_dokkandb()`` schema."""
    card_meta = base_data.get("card")
    transforms_raw = base_data.get("transformations") or []
    if not isinstance(card_meta, dict):
        card_meta = (
            transforms_raw[0] if transforms_raw and isinstance(transforms_raw[0], dict) else {}
        )
    if not card_meta and not base_data.get("passive_skill"):
        return None

    cid = int(card_meta.get("id") or card_id)
    try:
        element = int(card_meta.get("element") or 0)
    except (TypeError, ValueError):
        element = 0
    try:
        rarity = int(base_data.get("rarity") or card_meta.get("rarity") or 4)
    except (TypeError, ValueError):
        rarity = 4

    max_eza_step = int(base_data.get("max_eza_step") or 0)
    has_eza = max_eza_step > 0 or eza_data is not None
    has_seza = max_eza_step >= 8

    links_raw = base_data.get("links") or []
    link_names: list[str] = []
    link_ids: list[int] = []
    for lk in links_raw:
        if isinstance(lk, dict):
            name = str(lk.get("name") or "").strip()
            if name:
                link_names.append(name)
            if lk.get("id") is not None:
                with contextlib.suppress(TypeError, ValueError):
                    link_ids.append(int(lk["id"]))

    cats_raw = base_data.get("categories") or []
    category_names: list[str] = []
    category_ids: list[int] = []
    for cat in cats_raw:
        if isinstance(cat, dict) and cat.get("name"):
            cat_name = str(cat["name"]).strip()
            category_names.append(cat_name)
            cat_id_val = cat.get("id")
            if cat_id_val is not None:
                with contextlib.suppress(TypeError, ValueError):
                    category_ids.append(int(cat_id_val))

    active_raw = base_data.get("active_skill")
    active_name = ""
    active_effect = ""
    active_cond = ""
    if isinstance(active_raw, dict):
        active_name = str(active_raw.get("name") or "").strip()
        active_effect = str(active_raw.get("effect_description") or "").strip()
        active_cond = str(active_raw.get("condition_description") or "").strip()

    subname = str(
        (base_data.get("leader_skill") or {}).get("name")
        if isinstance(base_data.get("leader_skill"), dict)
        else ""
    ).strip()

    result: dict[str, Any] = {
        "id": cid,
        "name": str(card_meta.get("name") or "").strip(),
        "subname": subname,
        "title": subname,
        "element": element,
        "rarity": rarity,
        "hp_max": int(card_meta.get("hp_max") or 0),
        "atk_max": int(card_meta.get("atk_max") or 0),
        "def_max": int(card_meta.get("def_max") or 0),
        "leader_skill": _extract_leader_text(base_data),
        "passive_skill_description": _extract_passive_text(base_data),
        "special_descriptions": _extract_sa_descriptions(base_data),
        "category_names": category_names,
        "category_ids": category_ids,
        "link_ids": link_ids,
        "active_skill_name": active_name,
        "active_skill_effect": active_effect,
        "active_skill_condition": active_cond,
        "has_eza": has_eza,
        "has_seza": has_seza,
        "source": "dokkaninfo",
    }
    for idx, lname in enumerate(link_names[:7], 1):
        result[f"link_skill_name_{idx}"] = lname

    if eza_data is not None:
        eza_ls = _extract_leader_text(eza_data)
        eza_ps = _extract_passive_text(eza_data)
        eza_sa = _extract_sa_descriptions(eza_data)
        if eza_ls:
            result["eza_leader_skill"] = eza_ls
        if eza_ps:
            result["eza_passive_skill_description"] = eza_ps
        if eza_sa:
            result["special_descriptions_eza"] = eza_sa
        eza_card = eza_data.get("card")
        if isinstance(eza_card, dict):
            for stat_key in ("hp_max", "atk_max", "def_max"):
                if int(eza_card.get(stat_key) or 0) > int(result.get(stat_key) or 0):
                    result[stat_key] = int(eza_card[stat_key])

    return result


def fetch_dokkaninfo_card(
    card_id: int,
    region: str = "glb",
    timeout: int = 12,
) -> dict[str, Any] | None:
    """Fetches and converts a card page from Dokkan Info as a fallback for DokkanDB."""
    host = "https://jpnen.dokkaninfo.com" if region.lower() == "jp" else "https://dokkaninfo.com"
    base_url = f"{host}/cards/{card_id}"
    try:
        resp = requests.get(base_url, headers=_DOKKANINFO_HEADERS, timeout=timeout)
        if resp.status_code != 200:
            logger.debug(f"DokkanInfo returned HTTP {resp.status_code} for {base_url}")
            return None
        base_data = _extract_datajson(resp.text)
        if base_data is None:
            return None

        eza_data: dict[str, Any] | None = None
        max_eza_step = int(base_data.get("max_eza_step") or 0)
        if max_eza_step > 0:
            eza_url = f"{base_url}?eza=true"
            eza_resp = requests.get(eza_url, headers=_DOKKANINFO_HEADERS, timeout=timeout)
            if eza_resp.status_code == 200:
                eza_data = _extract_datajson(eza_resp.text)

        return parse_dokkaninfo_datajson(card_id, base_data, eza_data=eza_data)
    except (requests.RequestException, ValueError) as exc:
        logger.debug(f"DokkanInfo fallback failed for card {card_id}: {exc}")
        return None


__all__ = ["fetch_dokkaninfo_card", "parse_dokkaninfo_datajson"]
