"""Pool deduplication, mission pre-filtering, and leader-spec catalog enrichment helpers."""

from __future__ import annotations

import contextlib
import logging
from typing import TYPE_CHECKING, Any, Protocol, cast

from dokkan_scouter.ai.combat.card_heuristics import get_effective_potential_percent
from dokkan_scouter.ai.models.skill_models import LeaderSkillSpec
from dokkan_scouter.ai.parsers.passive_parser import parse_leader_spec

if TYPE_CHECKING:
    from dokkan_scouter.ai.models.card_models import DokkanCard

logger = logging.getLogger(__name__)


class DokkanDBSolverProtocol(Protocol):
    """Minimal protocol for optional DokkanDB category/leader metadata injected into the solver."""

    def get_categories(self, *args: Any, **kwargs: Any) -> list[dict[str, Any]]: ...

    def get_category_leaders(
        self, category_id: int, *args: Any, **kwargs: Any
    ) -> list[dict[str, Any]]: ...


def _build_categories_map(dokkandb: DokkanDBSolverProtocol | None) -> dict[int, str]:
    """Builds a pure in-memory category_id -> name map from an optional injected client."""
    cat_map: dict[int, str] = {}
    if dokkandb is None:
        return cat_map
    try:
        cats: Any = dokkandb.get_categories()
        if isinstance(cats, list):
            for raw_item in cast("list[Any]", cats):
                if isinstance(raw_item, dict) and "id" in raw_item and "name" in raw_item:
                    item = cast("dict[str, Any]", raw_item)
                    cat_map[int(item["id"])] = str(item["name"])
    except (OSError, TypeError, ValueError, KeyError, AttributeError) as e:
        logger.debug("Failed loading categories map from dokkandb: %s", e)
    return cat_map


def _get_category_id_in_memory(
    cat_name: str,
    dokkandb: DokkanDBSolverProtocol | None = None,
    categories_map: dict[int, str] | None = None,
) -> int | None:
    target_lower = cat_name.strip().lower()
    if not target_lower:
        return None
    cmap = categories_map if categories_map is not None else _build_categories_map(dokkandb)
    for cid, name in cmap.items():
        if name.strip().lower() == target_lower:
            return cid
    return None


def _resolve_category_name_in_memory(
    cid: int,
    card: Any,
    leader: Any,
    categories_map: dict[int, str] | None = None,
) -> str:
    c_ids = getattr(card, "category_ids", None) or ()
    c_names = getattr(card, "categories", None) or ()
    for item_id, item_name in zip(c_ids, c_names, strict=False):
        if item_id == cid and item_name:
            return str(item_name)

    l_ids = getattr(leader, "category_ids", None) or ()
    l_names = getattr(leader, "categories", None) or ()
    for item_id, item_name in zip(l_ids, l_names, strict=False):
        if item_id == cid and item_name:
            return str(item_name)

    if categories_map and cid in categories_map:
        return categories_map[cid]
    return str(cid)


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
    dokkandb: DokkanDBSolverProtocol | None,
) -> dict[int, dict[int, dict[str, Any]]]:
    """Populates missing LeaderSkillSpecs and fetches official category leader maps."""
    category_leaders_by_cat: dict[int, dict[int, dict[str, Any]]] = {}
    categories_map = (
        _build_categories_map(dokkandb)
        if (mission_batch is not None and dokkandb is not None)
        else {}
    )
    if mission_batch is not None and dokkandb is not None:
        for _req_cnt, req_cat in getattr(mission_batch, "required_categories", []):
            cat_id = _get_category_id_in_memory(
                req_cat, dokkandb=dokkandb, categories_map=categories_map
            )
            if cat_id is None:
                continue
            try:
                from dokkan_scouter.ai.parsers.dokkandb_parser import (
                    build_category_leaders_map,
                )

                raw_leaders = dokkandb.get_category_leaders(cat_id)
                category_leaders_by_cat[cat_id] = build_category_leaders_map(raw_leaders, cat_id)
            except (OSError, TypeError, ValueError, KeyError, AttributeError) as e:
                logger.debug(
                    "Could not load category leaders for category %s (%s): %s", cat_id, req_cat, e
                )

    cats_catalog: list[dict[str, Any]] | None = None
    cats_loaded = False

    def _get_catalog() -> list[dict[str, Any]] | None:
        nonlocal cats_catalog, cats_loaded
        if not cats_loaded:
            cats_catalog = dokkandb.get_categories() if dokkandb else None
            if not cats_catalog:
                by_id: dict[int, str] = {}
                for card in unique_pool:
                    for cid, cname in zip(card.category_ids, card.categories, strict=False):
                        if cid and cname and cid not in by_id:
                            by_id[int(cid)] = str(cname)
                if by_id:
                    cats_catalog = [{"id": cid, "name": name} for cid, name in by_id.items()]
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


def analyze_leader_mission_coverage(
    card: DokkanCard,
    mission_batch: Any | None,
    category_leaders_by_cat: dict[int, dict[int, dict[str, Any]]],
    dokkandb: DokkanDBSolverProtocol | None,
) -> tuple[bool, bool, bool]:
    """Determines `(main_match, extra_match, personal_match)` of a leader against mission categories."""
    if not mission_batch:
        return False, False, False
    categories_map = _build_categories_map(dokkandb)
    main_match = extra_match = personal_match = False
    for _req_cnt, req_cat in getattr(mission_batch, "required_categories", []):
        r_lower = req_cat.strip().lower()
        if any(c_cat.strip().lower() == r_lower for c_cat in card.categories):
            personal_match = True
        cid = _get_category_id_in_memory(req_cat, dokkandb=dokkandb, categories_map=categories_map)
        if (
            cid is not None
            and cid in category_leaders_by_cat
            and card.id in category_leaders_by_cat[cid]
        ):
            off = category_leaders_by_cat[cid][card.id]
            main_match = main_match or bool(off.get("is_main_leader"))
            extra_match = extra_match or bool(off.get("is_extra_leader"))
        if card.leader_spec:
            for l_cid in card.leader_spec.main_category_ids:
                if (
                    _resolve_category_name_in_memory(l_cid, card, card, categories_map)
                    .strip()
                    .lower()
                    == r_lower
                ):
                    main_match = True
            for l_cid in card.leader_spec.extra_category_ids:
                if (
                    _resolve_category_name_in_memory(l_cid, card, card, categories_map)
                    .strip()
                    .lower()
                    == r_lower
                ):
                    extra_match = True
    return main_match, extra_match, personal_match


def rank_friend_candidates(
    friend_pool: list[DokkanCard],
    boss_stage: Any,
    ctx: Any,
    eval_cache: Any,
) -> list[DokkanCard]:
    """Builds a bounded shortlist (top 18) of strong Friend Leaders (max boost >= 170%)."""
    from dokkan_scouter.ai.solver.scoring import MIN_LEADER_BOOST_PCT, evaluate_card

    ranked: list[tuple[DokkanCard, float]] = []
    for f in friend_pool:
        if (
            not f.leader_spec
            or not f.leader_spec.main_category_ids
            or not f.category_ids
            or not bool(set(f.category_ids) & set(f.leader_spec.main_category_ids))
        ):
            continue
        max_b = float(f.leader_spec.base_boost_pct + f.leader_spec.extra_boost_pct)
        if max_b < MIN_LEADER_BOOST_PCT:
            continue
        s1_b = 22.0 if eval_cache.base_slot1(f, boss_stage) else -10.0
        ev_s = (
            evaluate_card(f, f, boss_stage, stage_ctx=ctx, eval_cache=eval_cache).score
            if boss_stage is not None
            else eval_cache.kit_power(f) * 0.2
        )
        ranked.append((f, ev_s + s1_b + max_b * 0.15))
    ranked.sort(key=lambda it: it[1], reverse=True)
    return [f for f, _ in ranked[:18]]


def is_leader_slot1_with_pool(
    card: DokkanCard,
    eligible_pairs: list[tuple[DokkanCard, float]],
    boss_stage: Any,
    eval_cache: Any,
) -> bool:
    """Checks if a leader is Slot 1 viable alone or with its own eligible sub-pool."""
    if eval_cache.base_slot1(card, boss_stage):
        return True
    prof = getattr(card, "defense_profile", None)
    if not (prof and prof.team_conditional_buffs and len(eligible_pairs) >= 5):
        return False
    from dokkan_scouter.ai.combat.card_heuristics import is_slot1_viable

    sample_subs = sorted(
        (o for o, _ in eligible_pairs),
        key=lambda o: (o.card_class == card.card_class, eval_cache.kit_power(o)),
        reverse=True,
    )[:5]
    return is_slot1_viable(card, boss_stage=boss_stage, team=[card, card, *sample_subs])


def compute_rotation_synergy_bonus(
    leader: DokkanCard,
    friend: DokkanCard,
    chosen_subs: list[DokkanCard],
    roster_7: list[DokkanCard],
    roster_evs: list[Any],
    boss_stage: Any,
    ctx: Any,
    eval_cache: Any,
) -> float:
    """Computes rotation link/Ki synergy bonus for a 7-card roster using precomputed evaluations."""
    from dokkan_scouter.ai.combat.rotations import optimize_rotations_for_team

    pre_evs = {id(c): ev for c, ev in zip(roster_7, roster_evs, strict=True)}
    rots = optimize_rotations_for_team(
        [leader, *chosen_subs],
        boss_stage=boss_stage,
        friend_leader=friend,
        stage_ctx=ctx,
        eval_cache=eval_cache,
        precomputed_evs=pre_evs,
    )
    bonus = 0.0
    for rp in rots[:2]:
        n_links = len(rp.shared_links)
        ki_links = len(rp.shared_ki_links)
        if n_links <= 1:
            bonus -= 35.0
        if ki_links == 0:
            bonus -= 22.0
        if n_links > 1 and ki_links > 0:
            bonus += n_links * 4.0 + ki_links * 3.0
    return bonus


def compute_leader_type_bonus(card: DokkanCard, ctx: Any) -> float:
    """Computes phase-weighted type advantage/disadvantage bonus for a candidate leader."""
    from dokkan_scouter.ai.combat.damage_engine import check_type_matchup

    if ctx is None or not ctx.phases:
        return 0.0
    weighted_sum = total_weight = 0.0
    for ps in ctx.phases:
        if ps.is_rainbow:
            continue
        weight = 2.0 if (ps.is_final and ctx.num_phases > 1) else 1.0
        if ps.is_multi_enemy:
            p_matchups = [check_type_matchup(card.element, b_el) for _, b_el, _ in ps.enemies]
            p_matchup = sum(p_matchups) / len(p_matchups) if p_matchups else 0.0
        else:
            p_matchup = float(check_type_matchup(card.element, ps.element))
        weighted_sum += p_matchup * weight
        total_weight += weight

    type_bonus = (
        max(-10.0, min(10.0, (weighted_sum / total_weight) * 10.0)) if total_weight > 0 else 0.0
    )
    final_ps = ctx.phases[-1]
    if not final_ps.is_rainbow and final_ps.sa_atk >= 3_000_000:
        if final_ps.is_multi_enemy:
            fm = [check_type_matchup(card.element, b_el) for _, b_el, _ in final_ps.enemies]
            final_m = sum(fm) / len(fm) if fm else 0.0
        else:
            final_m = float(check_type_matchup(card.element, final_ps.element))
        if final_m < 0:
            has_mitigation = (
                card.is_guard_permanent and card.is_guard_unconditional
            ) or card.permanent_damage_reduction_percent >= 60
            type_bonus += -12.0 if has_mitigation else -25.0
        elif final_m > 0:
            type_bonus += 10.0
    return type_bonus


__all__ = [
    "analyze_leader_mission_coverage",
    "apply_mission_pre_filters",
    "compute_leader_type_bonus",
    "compute_rotation_synergy_bonus",
    "deduplicate_pool",
    "enrich_leader_specs",
    "is_leader_slot1_with_pool",
    "rank_friend_candidates",
]
