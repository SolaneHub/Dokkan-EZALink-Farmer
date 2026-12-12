from __future__ import annotations

import contextlib
import json
import logging
import re
from typing import TYPE_CHECKING, Any, cast

import requests

from dokkan_scouter.integrations.dokkandb.cache import (
    filter_missions_by_stage as _filter_missions_by_stage,
)
from dokkan_scouter.integrations.dokkandb.stage_parser import (
    assemble_stage_boss_summary,
)

if TYPE_CHECKING:
    from dokkan_scouter.integrations.dokkandb.client import DokkanDBClient

logger = logging.getLogger(__name__)

_FETCH_ERRORS = (requests.RequestException, json.JSONDecodeError, ValueError, TypeError, OSError)


def _event_sort_key(k: Any) -> int:
    return int(k) if isinstance(k, str) and k.isdigit() else 0


def parse_stage_battles(
    stage_data: dict[str, Any], enemy_info: dict[str, Any]
) -> list[dict[str, Any]]:
    payload: Any = stage_data.get("payload", {})
    sug: Any = (
        cast("dict[str, Any]", payload).get("sugoroku", {}) if isinstance(payload, dict) else {}
    )
    events: Any = cast("dict[str, Any]", sug).get("events", {}) if isinstance(sug, dict) else {}

    battle_events: list[dict[str, Any]] = []
    if isinstance(events, dict):
        events_dict = cast("dict[str, Any]", events)
        battle_events = [
            cast("dict[str, Any]", events_dict[k])
            for k in sorted(events_dict.keys(), key=_event_sort_key)
            if isinstance(events_dict[k], dict)
            and cast("dict[str, Any]", events_dict[k]).get("type") == 301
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


def enrich_boss_cards(
    client: DokkanDBClient,
    all_card_ids: set[int],
    cards_map: dict[Any, dict[str, Any]],
    region: str,
    *,
    force_refresh: bool = False,
) -> None:
    sa_fields = (
        "special_descriptions",
        "special_descriptions_eza",
        "special_names",
        "special_types",
        "special_increase_rates",
        "special_ids",
        "specials_rows",
    )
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
            raw_card: Any = client.get_card(cid, region=region, force_refresh=force_refresh)
            full_card: dict[str, Any] | None = (
                cast("dict[str, Any]", raw_card) if isinstance(raw_card, dict) else None
            )
            if (
                full_card is not None
                and not full_card.get("special_increase_rates")
                and not force_refresh
            ):
                refreshed: Any = client.get_card(cid, region=region, force_refresh=True)
                if isinstance(refreshed, dict):
                    full_card = cast("dict[str, Any]", refreshed)
            if full_card is None:
                continue
            if not card.get("category_names") and not card.get("categories"):
                cats: list[Any] = full_card.get("category_names") or []
                card["category_names"] = card["categories"] = cats
                card["category_ids"] = full_card.get("category_ids") or []
            for field in sa_fields:
                if not card.get(field):
                    card[field] = full_card.get(field) or []
        except _FETCH_ERRORS as e:
            logger.warning(f"Failed enriching enemy card {cid} (region={region}): {e}")


def fetch_stage_boss_info(
    client: DokkanDBClient,
    event_id: int,
    stage_id: int,
    region: str = "glb",
    *,
    force_refresh: bool = False,
) -> dict[str, Any] | None:
    """Retrieves and parses complete stage boss statistics, phases, typing, and special mechanics."""
    data = client.fetch_cached_json(
        f"dokkandb_stage_stats_{stage_id}_{region.lower()}.json",
        f"event-stats?code={event_id}&code2={stage_id}",
        region=region,
        timeout=15,
        force_refresh=force_refresh,
    )
    if not data or not data[0]:
        return None

    stage_data = data[0]
    enemy_info_raw: Any = stage_data.get("enemy_info")
    enemy_info: dict[str, Any]
    if isinstance(enemy_info_raw, str):
        try:
            parsed_info: Any = json.loads(enemy_info_raw)
        except (json.JSONDecodeError, TypeError) as e:
            logger.debug(f"Failed parsing enemy_info JSON for stage {stage_id}: {e}")
            return None
        if not isinstance(parsed_info, dict):
            return None
        enemy_info = cast("dict[str, Any]", parsed_info)
    elif isinstance(enemy_info_raw, dict):
        enemy_info = cast("dict[str, Any]", enemy_info_raw)
    else:
        return None

    parsed_battles = parse_stage_battles(stage_data, enemy_info)
    if not parsed_battles:
        return None

    enemies_flat = [
        en for b in parsed_battles for r in b.get("rounds", []) for en in r.get("enemies", [])
    ]
    all_card_ids = {cid for en in enemies_flat if (cid := int(en.get("card_id") or 0))}
    all_skill_ids = {
        int(sid) for en in enemies_flat for sid in en.get("enemy_skill_ids", []) if sid is not None
    }
    all_ai_types = {ai_t for en in enemies_flat if (ai_t := int(en.get("ai_type") or 0)) > 0}

    cards_list: list[Any] = client.get_cards_by_ids(list(all_card_ids), region=region)
    cards_map: dict[Any, dict[str, Any]] = {
        cast("dict[str, Any]", c).get("id"): cast("dict[str, Any]", c)
        for c in cards_list
        if isinstance(c, dict) and "id" in c
    }
    enrich_boss_cards(client, all_card_ids, cards_map, region=region, force_refresh=force_refresh)

    skills_list: list[Any] = client.get_enemy_skills_by_ids(list(all_skill_ids), region=region)
    skills_map: dict[Any, dict[str, Any]] = {
        cast("dict[str, Any]", s).get("id"): cast("dict[str, Any]", s)
        for s in skills_list
        if isinstance(s, dict) and "id" in s
    }

    ai_map: dict[int, list[dict[str, Any]]] = {}
    pending_ai_types: set[int] = set(all_ai_types)
    seen_ai_types: set[int] = set()
    for _ in range(6):
        to_fetch = sorted(pending_ai_types - seen_ai_types)
        if not to_fetch:
            break
        seen_ai_types.update(to_fetch)
        next_types: set[int] = set()
        for row in client.get_enemy_ai_conditions(to_fetch, region=region):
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

    return assemble_stage_boss_summary(
        event_id=event_id,
        stage_id=stage_id,
        stage_data=stage_data,
        parsed_battles=parsed_battles,
        cards_map=cards_map,
        skills_map=skills_map,
        ai_map=ai_map,
        element_names=client.ELEMENT_NAMES,
    )


def fetch_challenge_missions(
    client: DokkanDBClient,
    event_name: str | int,
    region: str = "glb",
    *,
    force_refresh: bool = False,
    stage_num: int | None = None,
    event_id: int | None = None,
) -> list[dict[str, Any]]:
    """Retrieves and filters missions associated with a challenge event from DokkanDB."""
    if isinstance(event_name, int) and not event_id:
        event_id = event_name
        event_name = str(event_name)
    elif not isinstance(event_name, str):
        event_name = str(event_name or "")

    if not event_id and event_name:
        ev_clean = event_name.strip().lower()
        try:
            event_id = next(
                (
                    ev.get("id")
                    for ev in client.get_events(region=region)
                    if (t := (ev.get("name") or "").strip().lower())
                    and (ev_clean in t or t in ev_clean)
                ),
                None,
            )
        except (requests.RequestException, OSError, ValueError, TypeError) as e:
            logger.warning(f"Failed resolving event_id for {event_name!r} ({region}): {e}")

    if event_id:
        direct = client.get_event_missions(event_id, region=region, force_refresh=force_refresh)
        if direct:
            return _filter_missions_by_stage(direct, stage_num)

    data = client.fetch_cached_json(
        f"dokkandb_missions_challenge_{region.lower()}.json",
        "missions-catalog-filtered?p_category=3",
        region=region,
        timeout=20,
        force_refresh=force_refresh,
    )
    if not data:
        return []

    bracket_match = re.search(r"\[(.*?)\]", event_name)
    edition_keyword = bracket_match.group(1).strip().lower() if bracket_match else ""
    clean_name = event_name.split("[")[0].replace("RE", "").strip().lower()

    seen_ids: set[int] = set()
    all_missions: list[dict[str, Any]] = []
    for grp in data:
        if not isinstance(grp, dict):
            continue
        for m in cast("list[Any]", cast("dict[str, Any]", grp).get("missions", [])):
            if not isinstance(m, dict):
                continue
            m_dict = cast("dict[str, Any]", m)
            m_id = m_dict.get("id")
            if m_id and m_id not in seen_ids:
                seen_ids.add(int(m_id))
                all_missions.append(m_dict)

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

    return _filter_missions_by_stage(matched, stage_num)
