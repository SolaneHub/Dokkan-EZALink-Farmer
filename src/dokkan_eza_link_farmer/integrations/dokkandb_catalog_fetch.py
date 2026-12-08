"""Payload fetching and normalization helpers for DokkanDB events, cards, and catalogs."""

from __future__ import annotations

import contextlib
import json
import logging
import re
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any

import requests

from dokkan_eza_link_farmer.integrations.dokkandb_cache import (
    filter_missions_by_stage,
    is_event_currently_open,
)

if TYPE_CHECKING:
    from collections.abc import Callable

logger = logging.getLogger(__name__)

FETCH_ERRORS = (requests.RequestException, json.JSONDecodeError, ValueError, TypeError, OSError)

LINK_LEVEL_EVENT_KEYWORDS = (
    "chamber of spirit and time",
    "turtle school's intensive training",
    "grand elder guru's guidance",
    "god-level intensive training",
)

BOSS_CARD_SA_FIELDS = (
    "special_descriptions",
    "special_descriptions_eza",
    "special_names",
    "special_types",
    "special_increase_rates",
    "special_ids",
    "specials_rows",
)


def first_item_or_none(data: Any) -> Any:
    return data[0] if isinstance(data, list) and data else None


def list_or_none(data: Any) -> Any:
    return data if isinstance(data, list) else None


def event_sort_key(k: Any) -> int:
    return int(k) if isinstance(k, str) and k.isdigit() else 0


def unwrap_dict(data: Any, *, unwrap_list: bool = True) -> dict[str, Any] | None:
    if unwrap_list and isinstance(data, list) and data:
        return data[0] if isinstance(data[0], dict) else None
    return data if isinstance(data, dict) else None


def normalize_zbattles(
    data: list[Any] | None, *, active_only: bool = False, now: datetime | None = None
) -> list[dict[str, Any]]:
    """Annotates Extreme Z-Battle payloads with open status and filters if active_only."""
    if not data:
        return []
    current_time = now or datetime.now(UTC)
    return [
        {**raw, "is_currently_open": is_open}
        for raw in data
        if isinstance(raw, dict)
        and (
            (is_open := is_event_currently_open(raw, current_time, label="zbattle"))
            or not active_only
        )
    ]


def filter_link_level_events(
    events: list[dict[str, Any]],
    *,
    active_only: bool,
    download_banner: Callable[[dict[str, Any]], str | None],
    now: datetime | None = None,
) -> list[dict[str, Any]]:
    """Filters and sorts known Link Level farming events, attaching cached banner paths."""
    current_time = now or datetime.now(UTC)
    results: list[dict[str, Any]] = []
    for ev in events:
        if not any(kw in (ev.get("name") or "").lower() for kw in LINK_LEVEL_EVENT_KEYWORDS):
            continue
        is_open = is_event_currently_open(ev, current_time, label="link-level event")
        if active_only and not is_open:
            continue
        item = {**ev, "is_currently_open": is_open}
        if banner_path := download_banner(item):
            item["banner_local_path"] = banner_path
        results.append(item)

    results.sort(key=lambda x: (not x.get("is_currently_open", False), -int(x.get("id", 0))))
    return results


def resolve_challenge_categories(area_tabs: list[dict[str, Any]]) -> set[int]:
    """Resolves DokkanDB Challenge tab category IDs from area-tabs payload."""
    challenge_cats: set[int] = {20}
    for tab in area_tabs:
        if tab.get("id") != 5 and (tab.get("name") or "").strip().lower() not in (
            "challenge",
            "挑戦",
        ):
            continue
        raw = tab.get("area_category_ids")
        if isinstance(raw, str):
            try:
                raw = json.loads(raw)
            except (json.JSONDecodeError, TypeError) as e:
                logger.warning(f"Failed parsing challenge area_category_ids ({raw!r}): {e}")
                continue
        cats = raw.get("area_category_ids") if isinstance(raw, dict) else raw
        if isinstance(cats, list):
            challenge_cats.update(cats)
    return challenge_cats


def filter_challenge_events(
    events: list[dict[str, Any]],
    challenge_cats: set[int],
    *,
    active_only: bool = False,
    now: datetime | None = None,
) -> list[dict[str, Any]]:
    """Filters and sorts Challenge events matching Dokkan's Tab 5 ordering."""
    current_time = now or datetime.now(UTC)
    results = [
        {**ev, "is_currently_open": is_open}
        for ev in events
        if ev.get("category") in challenge_cats
        and "dummy_image.png" not in (ev.get("banner_image_path") or "").replace("\\", "/")
        and (
            (
                is_open := is_event_currently_open(
                    ev, current_time, allow_portal=True, label="challenge event"
                )
            )
            or not active_only
        )
    ]

    results.sort(
        key=lambda x: (
            not x.get("is_currently_open", False),
            1 if x.get("active") == "portal" else 0,
            -int(x.get("event_priority") or 0),
            -int(x.get("announcement_id") or 0),
            -int(x.get("id") or 0),
        )
    )
    return results


def parse_stage_battles(
    stage_data: dict[str, Any], enemy_info: dict[str, Any]
) -> list[dict[str, Any]]:
    """Extracts ordered battle and round enemy lists from DokkanDB stage payloads."""
    payload = stage_data.get("payload", {})
    sug = payload.get("sugoroku", {}) if isinstance(payload, dict) else {}
    events = sug.get("events", {}) if isinstance(sug, dict) else {}

    battle_events: list[dict[str, Any]] = []
    if isinstance(events, dict):
        battle_events = [
            events[k]
            for k in sorted(events.keys(), key=event_sort_key)
            if isinstance(events[k], dict) and events[k].get("type") == 301
        ]

    if battle_events:
        return [
            {
                "battle_no": b_idx,
                "rounds": [
                    {
                        "round_no": r_idx,
                        "enemies": r_enemies if isinstance(r_enemies, list) else [r_enemies],
                    }
                    for r_idx, r_enemies in enumerate(
                        b_ev.get("content", {}).get("enemies", []), start=1
                    )
                ],
            }
            for b_idx, b_ev in enumerate(battle_events, start=1)
        ]

    return [
        {
            "battle_no": b_idx,
            "rounds": [
                {"round_no": int(r.get("round_no", idx)), "enemies": r.get("enemies", [])}
                for idx, r in enumerate(b.get("rounds", []), start=1)
            ],
        }
        for b_idx, b in enumerate(enemy_info.get("battles", []), start=1)
    ]


def collect_stage_boss_ids(
    parsed_battles: list[dict[str, Any]],
) -> tuple[set[int], set[int], set[int]]:
    """Collects unique card IDs, enemy skill IDs, and AI types from parsed stage battles."""
    enemies_flat = [
        en for b in parsed_battles for r in b.get("rounds", []) for en in r.get("enemies", [])
    ]
    all_card_ids = {cid for en in enemies_flat if (cid := int(en.get("card_id") or 0))}
    all_skill_ids = {
        int(sid) for en in enemies_flat for sid in en.get("enemy_skill_ids", []) if sid is not None
    }
    all_ai_types = {ai_t for en in enemies_flat if (ai_t := int(en.get("ai_type") or 0)) > 0}
    return all_card_ids, all_skill_ids, all_ai_types


def enrich_boss_cards(
    all_card_ids: set[int],
    cards_map: dict[Any, dict[str, Any]],
    fetch_card: Callable[[int, bool], Any],
    *,
    region: str = "glb",
    force_refresh: bool = False,
) -> None:
    """Enriches stage boss card entries with categories and special attack metadata."""
    for cid in all_card_ids:
        card = cards_map.get(cid)
        if not card or (
            not force_refresh
            and (card.get("category_names") or card.get("categories"))
            and card.get("special_descriptions")
            and card.get("special_increase_rates")
        ):
            continue
        try:
            full_card: Any = fetch_card(cid, force_refresh)
            if (
                isinstance(full_card, dict)
                and not full_card.get("special_increase_rates")
                and not force_refresh
            ):
                refreshed = fetch_card(cid, True)
                if isinstance(refreshed, dict):
                    full_card = refreshed
            if not isinstance(full_card, dict):
                continue
            if not card.get("category_names") and not card.get("categories"):
                cats = full_card.get("category_names") or []
                card["category_names"] = card["categories"] = cats
                card["category_ids"] = full_card.get("category_ids") or []
            for field in BOSS_CARD_SA_FIELDS:
                if not card.get(field):
                    card[field] = full_card.get(field) or []
        except FETCH_ERRORS as e:
            logger.warning(f"Failed enriching enemy card {cid} (region={region}): {e}")


def resolve_ai_conditions_map(
    all_ai_types: set[int],
    fetch_ai_conditions: Callable[[list[int]], list[dict[str, Any]]],
) -> dict[int, list[dict[str, Any]]]:
    """Resolves transitive enemy AI condition chains up to 6 hops."""
    ai_map: dict[int, list[dict[str, Any]]] = {}
    pending_ai_types: set[int] = set(all_ai_types)
    seen_ai_types: set[int] = set()
    for _ in range(6):
        to_fetch = sorted(pending_ai_types - seen_ai_types)
        if not to_fetch:
            break
        seen_ai_types.update(to_fetch)
        next_types: set[int] = set()
        for row in fetch_ai_conditions(to_fetch):
            if row.get("ai_type") is None:
                continue
            ai_map.setdefault(int(row["ai_type"]), []).append(row)
            nxt = row.get("next_ai_type")
            if nxt is not None:
                with contextlib.suppress(TypeError, ValueError):
                    nxt_id = int(nxt)
                    if nxt_id > 0 and nxt_id not in seen_ai_types:
                        next_types.add(nxt_id)
        pending_ai_types = next_types
    return ai_map


def extract_event_missions(detail: dict[str, Any] | None) -> list[dict[str, Any]]:
    """Flattens mission_categories from an event detail payload."""
    if not detail:
        return []
    return [
        m
        for cat in detail.get("mission_categories", [])
        if isinstance(cat, dict)
        for m in cat.get("missions", [])
        if isinstance(m, dict)
    ]


def match_challenge_missions(
    data: list[Any] | None, event_name: str, stage_num: int | None
) -> list[dict[str, Any]]:
    """Deduplicates and matches challenge missions from the filtered missions catalog."""
    if not data:
        return []

    bracket_match = re.search(r"\[(.*?)\]", event_name)
    edition_keyword = bracket_match.group(1).strip().lower() if bracket_match else ""
    clean_name = event_name.split("[", maxsplit=1)[0].replace("RE", "").strip().lower()

    seen_ids: set[int] = set()
    all_missions = [
        m
        for grp in data
        if isinstance(grp, dict)
        for m in grp.get("missions", [])
        if (m_id := m.get("id")) and m_id not in seen_ids and not seen_ids.add(m_id)
    ]

    matched: list[dict[str, Any]] = []
    for keyword in (edition_keyword, clean_name):
        if keyword:
            matched = [
                m
                for m in all_missions
                if keyword in (m.get("description") or "").lower()
                or keyword in (m.get("name") or "").lower()
            ]
        if matched:
            break

    return filter_missions_by_stage(matched, stage_num)


def filter_cards_by_query(
    catalog: list[dict[str, Any]], query: str, limit: int = 20
) -> list[dict[str, Any]]:
    """Searches cards by name, subname, or ID from a catalog list."""
    q = query.strip().lower()
    return [
        card
        for card in catalog
        if q in (card.get("name") or "").lower()
        or q in (card.get("subname") or "").lower()
        or q == str(card.get("id") or "")
    ][:limit]


def parse_enemy_info_payload(stage_data: dict[str, Any], stage_id: int) -> dict[str, Any] | None:
    """Parses enemy_info JSON string or dict from a stage_stats payload."""
    enemy_info_raw = stage_data.get("enemy_info")
    if isinstance(enemy_info_raw, str):
        try:
            parsed = json.loads(enemy_info_raw)
        except (json.JSONDecodeError, TypeError) as e:
            logger.debug(f"Failed parsing enemy_info JSON for stage {stage_id}: {e}")
            return None
        return parsed if isinstance(parsed, dict) else None
    return enemy_info_raw if isinstance(enemy_info_raw, dict) else None


def resolve_event_id_by_name(events: list[dict[str, Any]], event_name: str) -> int | None:
    """Finds the first matching event ID for a case-insensitive event name substring."""
    ev_clean = event_name.strip().lower()
    if not ev_clean:
        return None
    return next(
        (
            ev.get("id")
            for ev in events
            if (title := (ev.get("name") or "").strip().lower())
            and (ev_clean in title or title in ev_clean)
        ),
        None,
    )
