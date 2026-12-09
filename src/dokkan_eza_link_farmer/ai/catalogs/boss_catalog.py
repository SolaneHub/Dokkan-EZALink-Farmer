"""Endgame Boss Catalog with dynamic DokkanDB fetching and local stage cache.

Persists normalized ``BossStage`` payloads under ``~/.dokkan-farmer/cache/stages/``
and maintains legacy alias mappings (e.g. ``rz_broly`` / ``10101`` -> ``17370143``).
Static JSON loading is supported only when ``file_path`` is explicitly supplied
(e.g. offline test fixtures).
"""

from __future__ import annotations

import contextlib
import json
import logging
import re
import time
from pathlib import Path
from typing import Any, cast
from urllib.parse import urlparse

from dokkan_eza_link_farmer.ai.models.boss_models import BossStage, parse_difficulty_code
from dokkan_eza_link_farmer.core.system_tools import AppPaths, atomic_write_json

logger = logging.getLogger(__name__)

DEFAULT_STAGE_CACHE_TTL_SECONDS = 43200

# Maps legacy catalog slugs and 5-digit stage IDs to (event_id, stage_id) on DokkanDB.
LEGACY_STAGE_ALIASES: dict[str, tuple[int, int]] = {
    "rz_broly": (1737, 17370143),
    "10101": (1737, 17370143),
    "rz_cell_max": (1737, 17370263),
    "10102": (1737, 17370263),
    "rz_zamasu": (1737, 17370313),
    "10103": (1737, 17370313),
    "rz_kid_buu": (1737, 17370423),
    "10104": (1737, 17370423),
    "rz_omega": (1737, 17370073),
    "10105": (1737, 17370073),
    "smb_beast_gohan": (1738, 17380083),
    "20101": (1738, 17380083),
    "smb_gogeta": (1738, 17380073),
    "20102": (1738, 17380073),
    "smb_evo_ui": (1738, 17380143),
    "20103": (1738, 17380143),
    "rz_pure_saiyans_6": (1737, 17370765),
    "stage_76": (1737, 17370765),
}


def get_stage_cache_dir(cache_dir: str | Path | None = None) -> Path:
    """Returns and ensures the persistent stage cache directory under AppPaths."""
    target = Path(cache_dir) if cache_dir is not None else Path(AppPaths.get_cache_dir()) / "stages"
    target.mkdir(parents=True, exist_ok=True)
    return target


def get_cached_stage_path(stage_id: int, cache_dir: str | Path | None = None) -> Path:
    """Returns the JSON cache file path for a normalized BossStage ID."""
    return get_stage_cache_dir(cache_dir) / f"stage_{int(stage_id)}.json"


def load_cached_stage(
    stage_id: int,
    cache_dir: str | Path | None = None,
    ttl_seconds: int = DEFAULT_STAGE_CACHE_TTL_SECONDS,
    allow_stale: bool = False,
) -> BossStage | None:
    """Loads a cached BossStage JSON from ``cache_dir`` if present and within TTL."""
    path = (
        Path(cache_dir) / f"stage_{int(stage_id)}.json"
        if cache_dir
        else (Path(AppPaths.get_cache_dir()) / "stages" / f"stage_{int(stage_id)}.json")
    )
    if not path.exists():
        return None
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError, TypeError, ValueError) as exc:
        logger.debug("Failed reading stage cache %s: %s", path, exc)
        return None

    if not isinstance(raw, dict):
        return None
    raw_dict = cast("dict[str, Any]", raw)
    cached_at = raw_dict.get("_cached_at")
    if (
        not allow_stale
        and isinstance(cached_at, (int, float))
        and ttl_seconds > 0
        and ((time.time() - float(cached_at)) >= ttl_seconds)
    ):
        return None

    return BossStage.from_dict(raw_dict)


def save_cached_stage(
    stage: BossStage,
    cache_dir: str | Path | None = None,
    aliases: list[str] | None = None,
) -> Path | None:
    """Persists a normalized BossStage to the persistent disk cache."""
    if not stage.stage_id:
        return None
    try:
        path = get_cached_stage_path(stage.stage_id, cache_dir=cache_dir)
        payload = stage.to_dict()
        payload["_cached_at"] = time.time()
        if aliases:
            existing_aliases: list[str] = []
            if path.exists():
                with contextlib.suppress(Exception):
                    prev = json.loads(path.read_text(encoding="utf-8"))
                    if isinstance(prev, dict):
                        prev_aliases = cast("dict[str, Any]", prev).get("aliases")
                        if isinstance(prev_aliases, list):
                            existing_aliases = [str(a) for a in cast("list[Any]", prev_aliases)]
            merged = sorted({*existing_aliases, *(a.strip().lower() for a in aliases if a)})
            payload["aliases"] = merged
        atomic_write_json(path, payload)
    except (OSError, json.JSONDecodeError, TypeError, ValueError) as exc:
        logger.debug("Failed persisting stage %s to cache: %s", stage.stage_id, exc)
        return None
    else:
        return path


def _can_use_global_cache(dokkandb: Any, cache_dir: str | Path | None) -> bool:
    """Avoids letting stale host stage cache intercept mocked DokkanDB clients in tests."""
    if cache_dir is not None or dokkandb is None:
        return True
    return type(dokkandb).__name__ == "DokkanDBClient"


def _load_stages_from_json_file(path: Path) -> dict[str, BossStage]:
    if not path.exists():
        logger.warning("Boss stages catalog file not found at %s", path)
        return {}
    data = json.loads(path.read_text(encoding="utf-8"))
    stage_list: list[Any] = []
    if isinstance(data, list):
        stage_list = cast("list[Any]", data)
    elif isinstance(data, dict):
        stage_list = list(cast("dict[str, Any]", data).get("stages", []))

    catalog: dict[str, BossStage] = {}
    for raw_item in stage_list:
        if not isinstance(raw_item, dict):
            continue
        item = cast("dict[str, Any]", raw_item)
        stage = BossStage.from_dict(item)
        slug = str(item.get("slug") or f"stage_{stage.stage_id}").strip().lower()
        catalog[slug] = stage
        catalog[str(stage.stage_id)] = stage
    return catalog


def load_boss_catalog(
    file_path: str | Path | None = None,
    cache_dir: str | Path | None = None,
) -> dict[str, BossStage]:
    """Loads BossStage entries from an explicit JSON file or the stage disk cache."""
    if file_path is not None:
        return _load_stages_from_json_file(Path(file_path))

    sdir = Path(cache_dir) if cache_dir is not None else Path(AppPaths.get_cache_dir()) / "stages"
    if not sdir.exists():
        return {}

    catalog: dict[str, BossStage] = {}
    for fp in sorted(sdir.glob("stage_*.json")):
        try:
            raw = json.loads(fp.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError, TypeError, ValueError) as exc:
            logger.debug("Skipping unreadable stage cache %s: %s", fp, exc)
            continue
        if not isinstance(raw, dict):
            continue
        raw_dict = cast("dict[str, Any]", raw)
        stage = BossStage.from_dict(raw_dict)
        if not stage.stage_id:
            continue
        catalog[str(stage.stage_id)] = stage
        if stage.stage_name:
            catalog[stage.stage_name.strip().lower()] = stage
        for alias in cast("list[Any]", raw_dict.get("aliases") or []):
            if isinstance(alias, str) and alias.strip():
                catalog[alias.strip().lower()] = stage
        for alias_key, (_ev_id, target_st_id) in LEGACY_STAGE_ALIASES.items():
            if target_st_id == stage.stage_id and alias_key not in catalog:
                catalog[alias_key] = stage
    return catalog


def list_boss_stages(
    file_path: str | Path | None = None,
    cache_dir: str | Path | None = None,
) -> list[BossStage]:
    """Returns deduplicated cached (or fixture) BossStage instances sorted by stage_id."""
    cat = load_boss_catalog(file_path=file_path, cache_dir=cache_dir)
    seen_ids: set[int] = set()
    stages: list[BossStage] = []
    for stage in cat.values():
        if stage.stage_id not in seen_ids:
            seen_ids.add(stage.stage_id)
            stages.append(stage)
    stages.sort(key=lambda s: s.stage_id)
    return stages


def _get_dokkandb_client(dokkandb: Any) -> Any:
    if dokkandb is not None:
        return dokkandb
    try:
        from dokkan_eza_link_farmer.integrations.dokkandb.client import DokkanDBClient

        return DokkanDBClient()
    except (ImportError, OSError, ValueError, TypeError):
        return None


def _stage_difficulty(stage_item: dict[str, Any]) -> int:
    return int(stage_item.get("difficulty") or 0)


def _select_stage_from_quest(
    quest: dict[str, Any], difficulty: int | str | None
) -> dict[str, Any] | None:
    stages_arr: list[dict[str, Any]] = quest.get("stages") or []
    if not stages_arr:
        return None
    diff_code = parse_difficulty_code(difficulty) if difficulty is not None else None
    if diff_code is not None:
        matched = next(
            (s for s in stages_arr if int(s.get("difficulty") or 0) == diff_code),
            None,
        )
        if matched is not None:
            return matched
    return max(stages_arr, key=_stage_difficulty)


def _fetch_and_cache_stage(
    client: Any,
    ev_id: int,
    st_id: int,
    *,
    fallback_stage_name: str = "",
    fallback_event_name: str = "",
    fallback_difficulty: int = 4,
    aliases: list[str] | None = None,
    cache_dir: str | Path | None = None,
    persist: bool = True,
) -> BossStage | None:
    boss_info = client.get_stage_boss_info(ev_id, st_id)
    if boss_info and boss_info.get("phases"):
        stage = BossStage.from_dokkandb(boss_info)
        if persist:
            save_cached_stage(stage, cache_dir=cache_dir, aliases=aliases)
        return stage

    det = client.get_event_details(ev_id)
    st_name = fallback_stage_name or f"Stage {st_id}"
    det_dict = cast("dict[str, Any]", det) if isinstance(det, dict) else None
    ev_name = (
        (det_dict.get("name") if det_dict else None) or fallback_event_name or f"Event {ev_id}"
    )
    diff = fallback_difficulty
    if det_dict and det_dict.get("quests"):
        for q in cast("list[dict[str, Any]]", det_dict["quests"]):
            for s in cast("list[dict[str, Any]]", q.get("stages", [])):
                if s.get("stage_id") == st_id:
                    st_name = q.get("quest_name") or st_name
                    diff = int(s.get("difficulty") or diff)
                    break
    return BossStage(
        stage_id=st_id,
        event_id=ev_id,
        stage_name=st_name,
        event_name=ev_name,
        difficulty=diff,
        phases=[],
    )


def _parse_stage_ref(stage_ref: int | str) -> tuple[str, int, int | None] | None:
    """Parses DokkanDB challenge URLs or composite 'event_id/stage_id' pairs.

    Returns:
        ('pair', event_id, stage_id_or_ordinal) or ('event', event_id, None), or None.

    """
    text = str(stage_ref or "").strip()
    if not text:
        return None

    lowered = text.lower()
    if "dokkandb.com/" in lowered:
        normalized_url = (
            text if lowered.startswith(("http://", "https://")) else f"https://{text.lstrip('/')}"
        )
        parsed = urlparse(normalized_url)
        parts = [p for p in parsed.path.split("/") if p]
        if len(parts) >= 2 and parts[-2].isdigit() and parts[-1].isdigit():
            return ("pair", int(parts[-2]), int(parts[-1]))
        if parts and parts[-1].isdigit():
            return ("event", int(parts[-1]), None)

    pair_match = re.match(r"^\s*(\d+)\s*[/:]\s*(\d+)\s*$", text)
    if pair_match:
        return ("pair", int(pair_match.group(1)), int(pair_match.group(2)))

    return None


def _resolve_event_stage_pair(
    event_id: int,
    stage_or_num: int,
    *,
    dokkandb: Any = None,
    difficulty: int | str | None = None,
    cache_dir: str | Path | None = None,
    force_refresh: bool = False,
    use_cache: bool = True,
    persist_cache: bool = True,
) -> BossStage | None:
    """Resolves a composite (event_id, stage_id_or_num) pair cache-first then via DokkanDB."""
    diff_code = parse_difficulty_code(difficulty) if difficulty is not None else None
    client = None

    # Full DokkanDB stage_id (e.g. 17370765) vs quest/stage ordinal (e.g. 76)
    target_stage_id: int | None = stage_or_num if stage_or_num >= 1000 else None
    fallback_stage_name = ""
    fallback_event_name = ""
    fallback_difficulty = (
        diff_code if diff_code is not None else (5 if stage_or_num % 10 == 5 else 4)
    )

    if target_stage_id is not None and use_cache and not force_refresh:
        cached = load_cached_stage(target_stage_id, cache_dir=cache_dir)
        if cached is not None:
            return cached

    if target_stage_id is None and use_cache and not force_refresh:
        for s in list_boss_stages(cache_dir=cache_dir):
            if (
                s.event_id == event_id
                and ((s.stage_id // 10) % 1000 == stage_or_num)
                and (diff_code is None or s.difficulty == diff_code)
            ):
                return s

    client = _get_dokkandb_client(dokkandb)
    if target_stage_id is None and client is not None:
        try:
            det = client.get_event_details(event_id)
            if isinstance(det, dict):
                det_dict = cast("dict[str, Any]", det)
                fallback_event_name = str(det_dict.get("name") or "")
                quests: list[dict[str, Any]] = cast(
                    "list[dict[str, Any]]", det_dict.get("quests") or []
                )
                matched_quest = next(
                    (q for q in quests if q.get("quest_id") == stage_or_num),
                    None,
                )
                if matched_quest is None and 1 <= stage_or_num <= len(quests):
                    matched_quest = quests[stage_or_num - 1]
                if matched_quest is not None:
                    fallback_stage_name = str(matched_quest.get("quest_name") or "")
                    sel = _select_stage_from_quest(matched_quest, difficulty)
                    if sel and sel.get("stage_id"):
                        target_stage_id = int(sel["stage_id"])
                        fallback_difficulty = int(sel.get("difficulty") or fallback_difficulty)
        except (OSError, ValueError, TypeError, KeyError, AttributeError) as exc:
            logger.debug("Event details lookup failed for %s/%s: %s", event_id, stage_or_num, exc)

    if target_stage_id is not None and use_cache and not force_refresh:
        cached = load_cached_stage(target_stage_id, cache_dir=cache_dir)
        if cached is not None:
            return cached

    if target_stage_id is not None and client is not None:
        try:
            fetched = _fetch_and_cache_stage(
                client,
                event_id,
                target_stage_id,
                fallback_stage_name=fallback_stage_name,
                fallback_event_name=fallback_event_name,
                fallback_difficulty=fallback_difficulty,
                cache_dir=cache_dir,
                persist=persist_cache,
            )
            if fetched is not None:
                return fetched
        except (OSError, ValueError, TypeError, KeyError, AttributeError) as exc:
            logger.warning("DokkanDB fetch failed for %s/%s: %s", event_id, target_stage_id, exc)
            if use_cache:
                stale = load_cached_stage(target_stage_id, cache_dir=cache_dir)
                if stale is not None:
                    return stale

    return None


def resolve_stage_input(
    stage_ref: int | str | BossStage,
    file_path: str | Path | None = None,
    dokkandb: Any = None,
    difficulty: int | str | None = None,
    cache_dir: str | Path | None = None,
    force_refresh: bool = False,
) -> BossStage:
    """Resolves DokkanDB URLs, 'event_id/stage_id', 'event_id:stage_id', aliases, IDs, or slugs."""
    return get_boss_stage(
        stage_identifier=stage_ref,
        file_path=file_path,
        dokkandb=dokkandb,
        difficulty=difficulty,
        cache_dir=cache_dir,
        force_refresh=force_refresh,
    )


def get_boss_stage(
    stage_identifier: int | str | BossStage,
    file_path: str | Path | None = None,
    dokkandb: Any = None,
    difficulty: int | str | None = None,
    cache_dir: str | Path | None = None,
    force_refresh: bool = False,
) -> BossStage:
    """Resolves a BossStage via offline file_path, persistent stage cache, or live DokkanDB."""
    if isinstance(stage_identifier, BossStage):
        return stage_identifier

    parsed_ref = _parse_stage_ref(stage_identifier)
    key = str(stage_identifier).strip().lower()

    # 1. Explicit fixture/override file mode (hermetic offline tests)
    if file_path is not None:
        catalog = load_boss_catalog(file_path=file_path)
        if key in catalog:
            return catalog[key]
        if parsed_ref is not None:
            ref_kind, ev_id, st_id = parsed_ref
            if ref_kind == "pair" and st_id is not None:
                if str(st_id) in catalog:
                    return catalog[str(st_id)]
                for stage in catalog.values():
                    if stage.event_id == ev_id and (
                        stage.stage_id == st_id or ((stage.stage_id // 10) % 1000 == st_id)
                    ):
                        return stage
            elif ref_kind == "event":
                for stage in catalog.values():
                    if stage.event_id == ev_id:
                        return stage
        for k, stage in catalog.items():
            if key in k or key in stage.stage_name.lower():
                return stage
        available = sorted({f"{s.stage_id} ({k})" for k, s in catalog.items()})
        raise KeyError(
            f"Boss stage '{stage_identifier}' not found in catalog. Available: {available}"
        )

    use_cache = _can_use_global_cache(dokkandb, cache_dir)
    persist_cache = use_cache or (cache_dir is not None)

    if parsed_ref is not None:
        ref_kind, ev_id, st_id = parsed_ref
        if ref_kind == "pair" and st_id is not None:
            resolved_pair = _resolve_event_stage_pair(
                ev_id,
                st_id,
                dokkandb=dokkandb,
                difficulty=difficulty,
                cache_dir=cache_dir,
                force_refresh=force_refresh,
                use_cache=use_cache,
                persist_cache=persist_cache,
            )
            if resolved_pair is not None:
                return resolved_pair
            raise KeyError(
                f"Boss stage '{stage_identifier}' ({ev_id}/{st_id}) not found in cache or DokkanDB."
            )
        if ref_kind == "event":
            stage_identifier = ev_id
            key = str(ev_id)

    # 2. Legacy slug / legacy 5-digit ID alias resolution
    if key in LEGACY_STAGE_ALIASES:
        alias_ev_id, alias_st_id = LEGACY_STAGE_ALIASES[key]
        if use_cache and not force_refresh:
            cached = load_cached_stage(alias_st_id, cache_dir=cache_dir)
            if cached is not None and cached.phases:
                return cached
        client = _get_dokkandb_client(dokkandb)
        if client is not None:
            try:
                stage = _fetch_and_cache_stage(
                    client,
                    alias_ev_id,
                    alias_st_id,
                    aliases=[key],
                    cache_dir=cache_dir,
                    persist=persist_cache,
                )
                if stage is not None and stage.phases:
                    return stage
            except (OSError, ValueError, TypeError, KeyError, AttributeError) as exc:
                logger.debug(
                    "Error fetching legacy alias '%s' (%s/%s): %s",
                    key,
                    alias_ev_id,
                    alias_st_id,
                    exc,
                )
        if use_cache:
            stale = load_cached_stage(alias_st_id, cache_dir=cache_dir, allow_stale=True)
            if stale is not None:
                return stale

    # 3. Cached stage hit by ID, alias, or name
    if use_cache and not force_refresh:
        cached_catalog = load_boss_catalog(cache_dir=cache_dir)
        if key in cached_catalog:
            return cached_catalog[key]
        for k, stage in cached_catalog.items():
            if key in k or key in stage.stage_name.lower():
                return stage

    # 4. Numeric stage_id (>= 6 digits) or event_id via DokkanDB
    client = _get_dokkandb_client(dokkandb)
    if key.isdigit() and client is not None:
        st_num = int(key)
        try:
            if len(key) >= 6:
                ev_id = int(key[:-4])
                if use_cache and not force_refresh:
                    cached = load_cached_stage(st_num, cache_dir=cache_dir)
                    if cached is not None:
                        return cached
                stage = _fetch_and_cache_stage(
                    client,
                    ev_id,
                    st_num,
                    cache_dir=cache_dir,
                    persist=persist_cache,
                )
                if stage is not None:
                    return stage

            det = client.get_event_details(st_num)
            if isinstance(det, dict) and cast("dict[str, Any]", det).get("quests"):
                det_dict = cast("dict[str, Any]", det)
                first_q = cast("dict[str, Any]", det_dict["quests"][0])
                chosen_s = _select_stage_from_quest(first_q, difficulty)
                if chosen_s and chosen_s.get("stage_id"):
                    st_id = int(chosen_s["stage_id"])
                    stage = _fetch_and_cache_stage(
                        client,
                        st_num,
                        st_id,
                        fallback_stage_name=first_q.get("quest_name") or "Stage 1",
                        fallback_event_name=det_dict.get("name") or f"Event {st_num}",
                        fallback_difficulty=int(chosen_s.get("difficulty") or 4),
                        cache_dir=cache_dir,
                        persist=persist_cache,
                    )
                    if stage is not None:
                        return stage
        except (OSError, ValueError, TypeError, KeyError, AttributeError) as exc:
            logger.debug("Error checking DokkanDB event/stage %s: %s", st_num, exc)

    # 5. Live Challenge events & quests search by slug/name
    if client is not None:
        try:
            events = client.get_challenge_events(active_only=False)
            for ev in events:
                ev_name = (ev.get("name") or "").lower()
                ev_id_raw = ev.get("id")
                if ev_id_raw is None:
                    continue
                ev_id = int(ev_id_raw)
                event_matched = key in ev_name or key == str(ev_id)
                if not event_matched and not any(
                    tok in ev_name for tok in ("red zone", "magnificent battle")
                ):
                    continue
                det = client.get_event_details(ev_id)
                if not isinstance(det, dict):
                    continue
                det_dict = cast("dict[str, Any]", det)
                if not det_dict.get("quests"):
                    continue
                matched_quest: dict[str, Any] | None = None
                for q in cast("list[dict[str, Any]]", det_dict["quests"]):
                    qname = (q.get("quest_name") or "").lower()
                    if key in qname or (event_matched and matched_quest is None):
                        matched_quest = q
                        if key in qname:
                            break
                if matched_quest is None:
                    continue
                chosen_s = _select_stage_from_quest(matched_quest, difficulty)
                if chosen_s and chosen_s.get("stage_id"):
                    st_id = int(chosen_s["stage_id"])
                    stage = _fetch_and_cache_stage(
                        client,
                        ev_id,
                        st_id,
                        fallback_stage_name=matched_quest.get("quest_name") or "Stage 1",
                        fallback_event_name=ev.get("name") or f"Event {ev_id}",
                        fallback_difficulty=int(chosen_s.get("difficulty") or 4),
                        aliases=[key],
                        cache_dir=cache_dir,
                        persist=persist_cache,
                    )
                    if stage is not None:
                        return stage
        except (OSError, ValueError, TypeError, KeyError, AttributeError) as exc:
            logger.debug("Error searching DokkanDB events for '%s': %s", key, exc)

    raise KeyError(
        f"Boss stage '{stage_identifier}' not found in cache or DokkanDB. "
        f"Known aliases: {sorted(LEGACY_STAGE_ALIASES.keys())}"
    )


__all__ = [
    "DEFAULT_STAGE_CACHE_TTL_SECONDS",
    "LEGACY_STAGE_ALIASES",
    "get_boss_stage",
    "get_cached_stage_path",
    "get_stage_cache_dir",
    "list_boss_stages",
    "load_boss_catalog",
    "load_cached_stage",
    "resolve_stage_input",
    "save_cached_stage",
]
