"""Pool deduplication, mission pre-filtering, and leader-spec catalog enrichment helpers."""

from __future__ import annotations

import contextlib
import logging
from typing import TYPE_CHECKING, Any

from dokkan_eza_link_farmer.ai.card_heuristics import get_effective_potential_percent
from dokkan_eza_link_farmer.ai.card_models import LeaderSkillSpec
from dokkan_eza_link_farmer.ai.category_catalog import get_category_id_by_name
from dokkan_eza_link_farmer.ai.passive_parser import parse_leader_spec

if TYPE_CHECKING:
    from dokkan_eza_link_farmer.ai.card_models import DokkanCard
    from dokkan_eza_link_farmer.integrations.dokkandb_client import DokkanDBClient

logger = logging.getLogger(__name__)


def deduplicate_pool(candidate_pool: list[DokkanCard]) -> list[DokkanCard]:
    """Deduplicates art variants/duplicates keeping highest HiPo/EZA/rainbow copy."""
    unique_map: dict[int, DokkanCard] = {}
    for card in candidate_pool:
        key = card.canonical_identity
        existing = unique_map.get(key)
        if existing is None:
            unique_map[key] = card
            continue
        card_pot = get_effective_potential_percent(card)
        ex_pot = get_effective_potential_percent(existing)
        card_eza = card.is_eza or card.is_seza
        ex_eza = existing.is_eza or existing.is_seza
        if (
            (card.is_rainbow and not existing.is_rainbow)
            or (card_pot > ex_pot)
            or (card_eza and not ex_eza)
        ):
            unique_map[key] = card
    unique_pool = list(unique_map.values())
    if len(unique_pool) < 6:
        raise ValueError(
            f"Need at least 6 distinct cards in candidate pool, found {len(unique_pool)}"
        )
    return unique_pool


def apply_mission_pre_filters(
    unique_pool: list[DokkanCard],
    mission_batch: Any | None,
    logs: list[str],
) -> list[DokkanCard]:
    """Applies hard 6x-class and 6x-category filters from `mission_batch`."""
    if mission_batch is None:
        return unique_pool

    logs.append(f"Mission Targeting Active: {mission_batch.summary}")
    if getattr(mission_batch, "requires_all_super", False):
        unique_pool = [c for c in unique_pool if c.card_class == "Super"]
        logs.append(f"Enforced Super Class Only restriction ({len(unique_pool)} cards remaining)")
    elif getattr(mission_batch, "requires_all_extreme", False):
        unique_pool = [c for c in unique_pool if c.card_class == "Extreme"]
        logs.append(f"Enforced Extreme Class Only restriction ({len(unique_pool)} cards remaining)")

    for req_count, cat_name in getattr(mission_batch, "required_categories", []):
        if req_count < 6:
            continue
        c_name_lower = cat_name.strip().lower()
        filtered = [
            c
            for c in unique_pool
            if any(c_cat.strip().lower() == c_name_lower for c_cat in c.categories)
        ]
        if len(filtered) < 6:
            raise ValueError(
                f"Cannot build team for mission 6x '{cat_name}': box only contains {len(filtered)} matching cards (need 6)."
            )
        unique_pool = filtered
        logs.append(
            f"Enforced 6x '{cat_name}' Category requirement (Pool: {len(unique_pool)} cards)"
        )

    if len(unique_pool) < 6:
        raise ValueError(
            f"Need at least 6 distinct cards in candidate pool to satisfy mission criteria, found {len(unique_pool)}"
        )
    return unique_pool


def enrich_leader_specs(
    unique_pool: list[DokkanCard],
    mission_batch: Any | None,
    dokkandb: DokkanDBClient | None,
) -> dict[int, dict[int, dict[str, Any]]]:
    """Populates missing LeaderSkillSpecs and fetches official category leader maps."""
    category_leaders_by_cat: dict[int, dict[int, dict[str, Any]]] = {}
    if mission_batch is not None and dokkandb is not None:
        for _req_cnt, req_cat in getattr(mission_batch, "required_categories", []):
            cat_id = get_category_id_by_name(req_cat, dokkandb=dokkandb)
            if cat_id is None:
                continue
            try:
                from dokkan_eza_link_farmer.ai.dokkandb_parser import build_category_leaders_map

                raw_leaders = dokkandb.get_category_leaders(cat_id)
                category_leaders_by_cat[cat_id] = build_category_leaders_map(raw_leaders, cat_id)
            except Exception as e:
                logger.debug(
                    "Could not load category leaders for category %s (%s): %s", cat_id, req_cat, e
                )

    cats_catalog: list[dict[str, Any]] | None = None
    cats_loaded = False

    def _get_catalog() -> list[dict[str, Any]] | None:
        nonlocal cats_catalog, cats_loaded
        if not cats_loaded:
            cats_catalog = dokkandb.get_categories() if dokkandb else None
            cats_loaded = True
        return cats_catalog

    for c in unique_pool:
        if c.leader_spec is None and c.leader_skill:
            with contextlib.suppress(Exception):
                c.leader_spec = parse_leader_spec(c.leader_skill, categories_catalog=_get_catalog())

    if not category_leaders_by_cat:
        return category_leaders_by_cat

    for c in unique_pool:
        for cid, leaders_map in category_leaders_by_cat.items():
            if c.id not in leaders_map:
                continue
            official_info = leaders_map[c.id]
            parsed_spec = None
            if c.leader_skill:
                with contextlib.suppress(Exception):
                    parsed_spec = parse_leader_spec(
                        c.leader_skill, categories_catalog=_get_catalog()
                    )

            base_boost = official_info["base_boost_pct"]
            extra_boost = official_info["extra_boost_pct"]
            hp_stat = official_info.get("hp_stat_pct", base_boost)
            if parsed_spec:
                base_boost = max(base_boost, float(parsed_spec.base_boost_pct))
                extra_boost = max(extra_boost, float(parsed_spec.extra_boost_pct))
                if parsed_spec.hp_stat_pct:
                    hp_stat = max(hp_stat, float(parsed_spec.hp_stat_pct))

            if c.leader_spec is None:
                c.leader_spec = LeaderSkillSpec(
                    base_boost_pct=base_boost,
                    extra_boost_pct=extra_boost,
                    hp_stat_pct=hp_stat,
                    atk_stat_pct=base_boost,
                    def_stat_pct=base_boost,
                )
            else:
                c.leader_spec.base_boost_pct = max(c.leader_spec.base_boost_pct, base_boost)
                c.leader_spec.extra_boost_pct = max(c.leader_spec.extra_boost_pct, extra_boost)
                if hp_stat > 0:
                    c.leader_spec.hp_stat_pct = max(c.leader_spec.hp_stat_pct, hp_stat)

            if parsed_spec:
                for m_id in parsed_spec.main_category_ids:
                    if m_id not in c.leader_spec.main_category_ids:
                        c.leader_spec.main_category_ids.append(m_id)
                for e_id in parsed_spec.extra_category_ids:
                    if e_id not in c.leader_spec.extra_category_ids:
                        c.leader_spec.extra_category_ids.append(e_id)

            if official_info.get("is_main_leader") and cid not in c.leader_spec.main_category_ids:
                c.leader_spec.main_category_ids.append(cid)
            if official_info.get("is_extra_leader") and cid not in c.leader_spec.extra_category_ids:
                c.leader_spec.extra_category_ids.append(cid)

    return category_leaders_by_cat


__all__ = [
    "apply_mission_pre_filters",
    "deduplicate_pool",
    "enrich_leader_specs",
]
