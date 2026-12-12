from __future__ import annotations

import json
import logging
import random
import time
from typing import TYPE_CHECKING, Any, cast

import requests

if TYPE_CHECKING:
    from dokkan_scouter.integrations.dokkandb.client import DokkanDBClient

logger = logging.getLogger(__name__)

_FETCH_ERRORS = (requests.RequestException, json.JSONDecodeError, ValueError, TypeError, OSError)


def unwrap_dict(data: Any, *, unwrap_list: bool = True) -> dict[str, Any] | None:
    """Safely narrows an arbitrary JSON payload to a dict, optionally unwrapping a 1-element list."""
    if unwrap_list and isinstance(data, list) and data:
        first: Any = cast("list[Any]", data)[0]
        return cast("dict[str, Any]", first) if isinstance(first, dict) else None
    return cast("dict[str, Any]", data) if isinstance(data, dict) else None


def unwrap_dict_list(data: Any) -> list[dict[str, Any]] | None:
    """Safely narrows an arbitrary JSON payload to a list of dicts."""
    if not isinstance(data, list):
        return None
    return [
        d
        for item in cast("list[Any]", data)
        if (d := unwrap_dict(item, unwrap_list=False)) is not None
    ]


def fetch_catalog_chunk(
    client: DokkanDBClient, chunk_id: int, region: str = "glb", timeout: int = 25
) -> list[dict[str, Any]] | None:
    """Fetches a single cards-catalog-with-transformations chunk from DokkanDB."""
    url = f"{client.get_api_url('cards-catalog-with-transformations', region=region)}?chunk={chunk_id}"
    try:
        resp = requests.get(url, headers=client.DEFAULT_HEADERS, timeout=timeout)
        if resp.status_code == 404:
            return None
        resp.raise_for_status()
        data = unwrap_dict_list(resp.json())
        if not data:
            return None
    except (requests.RequestException, json.JSONDecodeError, ValueError) as e:
        if chunk_id > 2:
            logger.debug(f"Finished downloading catalog at chunk {chunk_id}: {e}")
        else:
            logger.warning(f"Failed to fetch chunk {chunk_id} from {url}: {e}")
        return None
    else:
        return data


def fetch_all_catalog_chunks(
    client: DokkanDBClient, region: str = "glb", max_chunks: int = 20, timeout: int = 25
) -> list[dict[str, Any]]:
    """Fetches all available cards-catalog-with-transformations chunks until exhausted."""
    combined: list[dict[str, Any]] = []
    for chunk_id in range(1, max_chunks + 1):
        if not (data := client.fetch_catalog_chunk(chunk_id, region=region, timeout=timeout)):
            break
        combined.extend(data)
        logger.info(f"Downloaded chunk {chunk_id}: {len(data)} cards.")
    return combined


def lookup_alternate_card_id(
    client: DokkanDBClient, card_id: int, region: str = "glb"
) -> dict[str, Any] | None:
    """Attempts fallback card lookup by swapping the trailing digit to 1 or 0."""
    cid_str = str(card_id)
    if len(cid_str) <= 1 or cid_str[-1] in ("0", "1"):
        return None
    for fallback_last in ("1", "0"):
        alt_url = f"{client.get_api_url('card', region=region)}?code={cid_str[:-1]}{fallback_last}"
        try:
            alt_resp = requests.get(alt_url, headers=client.DEFAULT_HEADERS, timeout=8)
            if alt_resp.status_code == 200 and (
                cand := unwrap_dict(alt_resp.json(), unwrap_list=True)
            ):
                return {**cand, "id": card_id}
        except (requests.RequestException, json.JSONDecodeError, ValueError) as e:
            logger.debug(f"Alternate card lookup failed for {alt_url}: {e}")
    return None


def fetch_card_detail_with_retry(
    client: DokkanDBClient,
    card_id: int,
    region: str = "glb",
    *,
    has_cached_fallback: bool = False,
    max_retries: int = 3,
    timeout: int = 12,
) -> dict[str, Any] | None:
    """Fetches deep card details (/api/card?code={id}) with 429 retry/backoff and alt-ID fallback."""
    url = f"{client.get_api_url('card', region=region)}?code={card_id}"
    for attempt in range(max_retries + 1):
        cooldown = client.get_rate_limit_cooldown()
        if cooldown > 0:
            if has_cached_fallback:
                return None
            time.sleep(cooldown)

        try:
            resp = requests.get(url, headers=client.DEFAULT_HEADERS, timeout=timeout)
            if resp.status_code == 429:
                retry_after = resp.headers.get("Retry-After")
                backoff = (
                    float(retry_after.strip())
                    if retry_after and retry_after.strip().isdigit()
                    else 2.0 * (2**attempt) + random.uniform(0.2, 0.6)  # noqa: S311
                )
                client.set_rate_limit_cooldown(backoff)
                if attempt < max_retries and not has_cached_fallback:
                    logger.warning(
                        f"DokkanDB rate limited (429) for card {card_id}. "
                        f"Backing off for {backoff:.1f}s (attempt {attempt + 1}/{max_retries})..."
                    )
                    time.sleep(backoff)
                    continue
                msg = (
                    f"DokkanDB rate limited (429) for card {card_id}; smoothly utilizing existing disk cache."
                    if has_cached_fallback
                    else f"DokkanDB rate limit (429) for card {card_id} could not be resolved after {max_retries} retries."
                )
                (logger.info if has_cached_fallback else logger.warning)(msg)
                return None

            if resp.status_code in (403, 404):
                logger.debug(f"DokkanDB returned {resp.status_code} for {url}; skipping retries")
                break
            resp.raise_for_status()
            card_info = unwrap_dict(resp.json(), unwrap_list=True) or lookup_alternate_card_id(
                client, card_id, region=region
            )
        except requests.RequestException as e:
            if attempt < max_retries and not has_cached_fallback:
                time.sleep(1.0 * (attempt + 1))
                continue
            log_fn = logger.debug if has_cached_fallback else logger.warning
            log_fn(f"Network error fetching card {card_id} ({url}): {e}")
            return None
        except (json.JSONDecodeError, ValueError, TypeError) as e:
            logger.warning(f"Error processing card detail for {card_id} ({url}): {e}")
            return None
        else:
            return card_info
    return None


def get_cards_catalog(
    client: DokkanDBClient, region: str = "glb", force_refresh: bool = False
) -> list[dict[str, Any]]:
    """Retrieves the full card catalog with transformations from DokkanDB (chunks 1 & 2)."""
    if not force_refresh:
        cached = client.cache.read_catalog_cache(region)
        if cached is not None:
            return cached

    cache_file = client.cache.path_for(f"dokkandb_cards_catalog_{region.lower()}.json")
    base_url = client.get_api_url("cards-catalog-with-transformations", region=region)
    combined: list[dict[str, Any]] = []
    for chunk in (1, 2):
        url = f"{base_url}?chunk={chunk}"
        try:
            resp = requests.get(url, headers=client.DEFAULT_HEADERS, timeout=25)
            if resp.status_code in (403, 404):
                logger.debug(f"DokkanDB returned {resp.status_code} for {url}; skipping retries")
                break
            resp.raise_for_status()
            if (items := unwrap_dict_list(resp.json())) is not None:
                combined.extend(items)
        except (requests.RequestException, json.JSONDecodeError, ValueError) as e:
            logger.warning(f"Error fetching catalog chunk {chunk} from {url}: {e}")

    if combined:
        client.cache.write_json(cache_file, combined)
        return combined

    stale = client.cache.read_json(cache_file, ignore_ttl=True, label="cached catalog")
    return unwrap_dict_list(stale) or []


def get_playable_catalog(
    client: DokkanDBClient,
    category_ids: list[int] | set[int] | None = None,
    max_age_hours: float = 24.0,
    region: str = "glb",
    force_refresh: bool = False,
) -> list[dict[str, Any]]:
    """Returns a cache-first index of playable final-form UR/LR cards from DokkanDB."""
    index = None if force_refresh else client.cache.read_playable_catalog(max_age_hours)
    if index is None:
        raw_catalog = client.get_cards_catalog(region=region, force_refresh=force_refresh)
        index = client.cache.build_playable_index(raw_catalog)
        if index:
            client.cache.write_playable_catalog(index)

    if not category_ids:
        return index
    return client.cache.filter_catalog_by_categories(index, category_ids)


def fetch_card_json(
    client: DokkanDBClient,
    cache_prefix: str,
    endpoint: str,
    card_id: int,
    region: str,
    *,
    force_refresh: bool = False,
    unwrap_list: bool = False,
    cache_only: bool = False,
) -> dict[str, Any] | None:
    """Fetch card JSON from DokkanDB with persistent disk cache, pacing, and 429 retry."""
    cache_file = client.cache.card_path_for(f"{cache_prefix}_{card_id}_{region.lower()}.json")
    if not force_refresh:
        cached = unwrap_dict(client.cache.read_json(cache_file, ignore_ttl=True), unwrap_list=False)
        if cached is not None:
            return cached
    if cache_only:
        return None

    url = client.get_api_url(endpoint, region=region)
    client.last_http_status = None
    for attempt in range(4):
        client.pace_card_request()
        try:
            resp = requests.get(url, headers=client.DEFAULT_HEADERS, timeout=10)
            client.last_http_status = resp.status_code
            if resp.status_code == 429:
                retry_after = resp.headers.get("Retry-After")
                backoff = (
                    float(retry_after.strip())
                    if retry_after and retry_after.strip().isdigit()
                    else 1.5 * (attempt + 1)
                )
                if attempt < 3:
                    time.sleep(backoff)
                    continue
                break
            if resp.status_code in (403, 404):
                logger.debug(f"DokkanDB returned {resp.status_code} for {url}; skipping retries")
                break
            resp.raise_for_status()
            result = unwrap_dict(resp.json(), unwrap_list=unwrap_list)
        except _FETCH_ERRORS as e:
            log_fn = logger.warning if attempt == 3 else logger.debug
            log_fn(f"Error fetching {url} from DokkanDB (attempt {attempt + 1}/4): {e}")
            time.sleep(0.5)
        else:
            if result is not None:
                client.cache.write_json(cache_file, result)
            return result

    stale = unwrap_dict(client.cache.read_json(cache_file, ignore_ttl=True), unwrap_list=False)
    if stale is not None:
        return stale
    if cache_prefix == "card" and client.last_http_status in (403, 429):
        from dokkan_scouter.integrations.dokkandb.dokkaninfo_fallback import (
            fetch_dokkaninfo_card,
        )

        if (fb := fetch_dokkaninfo_card(card_id, region=region)) is not None:
            client.cache.write_json(cache_file, fb)
            client.last_http_status = 200
            return fb
    return None


def get_card(
    client: DokkanDBClient,
    card_id: int,
    region: str = "glb",
    force_refresh: bool = False,
    cache_only: bool = False,
) -> dict[str, Any] | None:
    """Retrieves detailed card data (passives, supers, links, categories) by ID/code."""
    return fetch_card_json(
        client,
        "card",
        f"card?code={card_id}",
        card_id,
        region,
        force_refresh=force_refresh,
        unwrap_list=True,
        cache_only=cache_only,
    )


def get_card_stats_with_hp(
    client: DokkanDBClient,
    card_id: int,
    region: str = "glb",
    force_refresh: bool = False,
    cache_only: bool = False,
) -> dict[str, Any] | None:
    """Retrieves base and EZA stats (HP/ATK/DEF) for a card."""
    return fetch_card_json(
        client,
        "card_stats",
        f"card-stats-with-hp?p_card_id={card_id}",
        card_id,
        region,
        force_refresh=force_refresh,
        unwrap_list=True,
        cache_only=cache_only,
    )


def get_card_calculator_passive(
    client: DokkanDBClient,
    card_id: int,
    region: str = "glb",
    force_refresh: bool = False,
    cache_only: bool = False,
) -> dict[str, Any] | None:
    """Retrieves structured calculator passive rows for a card."""
    return fetch_card_json(
        client,
        "card_calc_passive",
        f"card-calculator-passive?code={card_id}",
        card_id,
        region,
        force_refresh=force_refresh,
        unwrap_list=False,
        cache_only=cache_only,
    )


def get_link_skills_lv10(
    client: DokkanDBClient,
    link_ids: list[int],
    region: str = "glb",
    force_refresh: bool = False,
    cache_only: bool = False,
) -> dict[int, dict[str, Any]]:
    """Retrieves Link Skill Lv.10 efficacies, caching all links in a single global file."""
    clean_ids = sorted({int(lid) for lid in link_ids if int(lid) > 0})
    if not clean_ids:
        return {}

    cached = client.cache.read_link_skills(region)
    if cache_only:
        return {lid: cached[str(lid)] for lid in clean_ids if str(lid) in cached}

    missing = [lid for lid in clean_ids if force_refresh or str(lid) not in cached]
    if missing:
        updated = False
        for i in range(0, len(missing), 100):
            ids_param = ",".join(str(x) for x in missing[i : i + 100])
            url = (
                f"{client.get_api_url('link-skills-with-efficacies', region=region)}"
                f"?ids={ids_param}"
            )
            try:
                resp = requests.get(url, headers=client.DEFAULT_HEADERS, timeout=10)
                if resp.status_code in (403, 404):
                    logger.debug(
                        f"DokkanDB returned {resp.status_code} for {url}; skipping retries"
                    )
                    break
                resp.raise_for_status()
                for item in unwrap_dict_list(resp.json()) or []:
                    if "id" in item:
                        cached[str(item["id"])] = item
                        updated = True
            except _FETCH_ERRORS as e:
                logger.warning(f"Error fetching link skills batch {ids_param}: {e}")
        if updated:
            client.cache.write_link_skills(region, cached)

    return {lid: cached[str(lid)] for lid in clean_ids if str(lid) in cached}


def search_cards(
    client: DokkanDBClient, query: str, region: str = "glb", limit: int = 20
) -> list[dict[str, Any]]:
    """Searches cards by name, subname, or ID from the catalog."""
    q = query.strip().lower()
    return [
        card
        for card in client.get_cards_catalog(region=region)
        if q in (card.get("name") or "").lower()
        or q in (card.get("subname") or "").lower()
        or q == str(card.get("id") or "")
    ][:limit]
