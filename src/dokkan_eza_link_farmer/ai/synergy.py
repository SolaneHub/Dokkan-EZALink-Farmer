"""Dokkan Battle Link and Rotation Synergy Engine.

Provides pure mathematical functions for link skill matching, Ki synergy scoring,
leader/sub rating, and friend leader selection. Rotation optimization lives in
``ai/rotation_optimizer.py`` and is re-exported here for existing callers.
"""

from __future__ import annotations

import copy
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from dokkan_eza_link_farmer.ai.card_models import DokkanCard

from dokkan_eza_link_farmer.ai.card_heuristics import (
    evaluate_kit_power,
    is_covered_by_leader,
    is_slot1_viable,
)
from dokkan_eza_link_farmer.ai.damage_engine import (
    check_type_matchup as _engine_check_type_matchup,
)
from dokkan_eza_link_farmer.ai.rotation_optimizer import (
    calculate_slot1_anchor_weight,
    calculate_slot1_def_priority,
    calculate_slot2_partner_weight,
    evaluate_rotation_pair,
    optimize_rotations_for_team,
)
from dokkan_eza_link_farmer.ai.team_models import RotationPair

KI_LINKS = {
    "Prepared for Battle",
    "Over in a Flash",
    "Shocking Speed",
    "Fused Fighter",
    "Tournament of Power",
    "GT",
    "Fear and Faith",
    "Strongest Clan in Space",
    "Royal Lineage",
}

TOP_TIER_STAT_LINKS = {
    "Big Bad Bosses",
    "Fierce Battle",
    "Legendary Power",
    "Super Saiyan",
    "Warrior Gods",
    "Saiyan Roar",
    "Majin",
    "Power Bestowed by God",
}


def calculate_link_synergy(
    card_a: DokkanCard | None, card_b: DokkanCard | None
) -> tuple[float, list[str], list[str]]:
    """Calculates synergy score between two cards based on shared link skills.

    Returns: (score, all_shared_links, shared_ki_links).
    """
    if card_a is None or card_b is None or card_a.id == card_b.id:
        return 0.0, [], []

    # Same Name Link Rule: Cards sharing the exact same base name cannot link in base form
    name_a = (getattr(card_a, "name", "") or "").strip().lower()
    name_b = (getattr(card_b, "name", "") or "").strip().lower()
    if name_a and name_a == name_b:
        return 0.0, [], []

    links_a = set(card_a.links or [])
    links_b = set(card_b.links or [])
    shared = sorted(links_a.intersection(links_b))
    shared_ki = [lnk for lnk in shared if lnk in KI_LINKS]

    score = float(len(shared)) * 1.5
    score += float(len(shared_ki)) * 2.0

    for lnk in shared:
        if lnk in TOP_TIER_STAT_LINKS:
            score += 1.5
        if lnk == "Big Bad Bosses":
            score += 2.0

    # Bonus if at least one card in the pair is a verified Slot 1 defensive tank
    if is_slot1_viable(card_a) or is_slot1_viable(card_b):
        score += 2.5

    # Exact Link Lv.10 defensive bonus when both cards expose numeric link_ids
    ids_a = {int(x) for x in list(getattr(card_a, "link_ids", None) or []) if int(x) > 0}
    ids_b = {int(x) for x in list(getattr(card_b, "link_ids", None) or []) if int(x) > 0}
    shared_ids = sorted(ids_a.intersection(ids_b))
    if shared_ids:
        try:
            from dokkan_eza_link_farmer.ai.stats_engine import sum_link_def_and_survival
            from dokkan_eza_link_farmer.integrations.dokkandb_client import DokkanDBClient

            link_map = DokkanDBClient().get_link_skills_lv10(shared_ids)
            link_def_pct, link_dr_pct, link_dodge_pct = sum_link_def_and_survival(
                link_map, shared_ids
            )
            score += (link_def_pct * 0.15) + (link_dr_pct * 0.5) + (link_dodge_pct * 0.2)
        except (OSError, ImportError, AttributeError, TypeError, ValueError) as exc:
            import logging

            logging.getLogger(__name__).debug("Link skill Lv.10 synergy lookup failed: %s", exc)

    return score, shared, shared_ki


def calculate_leader_boost_coverage(card: DokkanCard, leader: DokkanCard) -> float:
    """Calculates leader skill boost percentage for a card, supporting category name fallback."""
    is_cov, boost, _ = is_covered_by_leader(card, leader)
    if (
        (not is_cov or boost < 170.0)
        and not card.category_ids
        and leader.leader_spec
        and leader.leader_spec.main_category_ids
        and any(c_name.lower() in leader.leader_skill.lower() for c_name in card.categories)
    ):
        boost = max(boost, float(leader.leader_spec.base_boost_pct))
    return boost


def select_best_friend_leader(
    cards: list[DokkanCard], candidate_pool: list[DokkanCard]
) -> DokkanCard:
    """Selects the optimal complementary Friend Leader from candidate_pool for the team."""
    if not cards:
        raise ValueError("Cannot select friend leader for an empty team")

    leader = cards[0]
    if not candidate_pool:
        lead = copy.copy(leader)
        lead.is_friend_leader = True
        return lead

    # 1. Top priority: exact same card (card.id == leader.id) if present in pool
    for cand in candidate_pool:
        if cand.id == leader.id:
            friend = copy.copy(cand)
            friend.is_friend_leader = True
            return friend

    # 2. Alternative: candidates with compatible leader skill covering leader's main_category_ids,
    # verifying they cover at least 5 team members with boost >= 170.0.
    leader_main_cats: set[int] = set()
    if leader.leader_spec and leader.leader_spec.main_category_ids:
        leader_main_cats = set(leader.leader_spec.main_category_ids)

    best_cand: DokkanCard | None = None
    best_score = -1000.0

    for cand in candidate_pool:
        cand_main_cats: set[int] = set()
        if cand.leader_spec and cand.leader_spec.main_category_ids:
            cand_main_cats = set(cand.leader_spec.main_category_ids)

        if leader_main_cats and not (leader_main_cats & cand_main_cats):
            continue

        score = 0.0
        covered_count = 0
        for c in cards:
            is_cov, boost, _ = is_covered_by_leader(c, cand)
            if (
                (not is_cov or boost < 170.0)
                and not c.category_ids
                and cand_main_cats
                and any(c_name.lower() in cand.leader_skill.lower() for c_name in c.categories)
            ):
                is_cov = True
                boost = max(boost, 170.0)
            if is_cov and boost >= 170.0:
                covered_count += 1
                score += boost * 0.1

        if covered_count < 5:
            continue

        kit, _ = evaluate_kit_power(cand)
        score += kit * 0.2
        if is_slot1_viable(cand):
            score += 15.0
        if getattr(cand, "permanent_damage_reduction_percent", 0) >= 40:
            score += 20.0
        if getattr(cand, "is_guard_permanent", False) and getattr(
            cand, "is_guard_unconditional", False
        ):
            score += 25.0

        if score > best_score:
            best_score = score
            best_cand = cand

    friend = copy.copy(leader) if best_cand is None else copy.copy(best_cand)
    friend.is_friend_leader = True
    return friend


def find_best_partners_for_card(
    card: DokkanCard, candidate_pool: list[DokkanCard], top_k: int = 5
) -> list[tuple[DokkanCard, float, list[str]]]:
    """Finds the highest-synergy linking partners for a specific card."""
    scored: list[tuple[DokkanCard, float, list[str]]] = []
    for cand in candidate_pool:
        if cand.id == card.id:
            continue
        score, shared, _ = calculate_link_synergy(card, cand)
        if shared:
            scored.append((cand, score, shared))
    scored.sort(key=lambda x: x[1], reverse=True)
    return scored[:top_k]


def rate_leader_for_batch(card: DokkanCard, batch: Any) -> float:
    """Rates how effective a card is as a leader for the required batch missions."""
    leader_text = card.leader_skill.lower()
    if not leader_text:
        return 0.0
    score = next(
        (
            pts
            for tok, pts in (
                ("200%", 12.0),
                ("170%", 9.0),
                ("150%", 6.0),
                ("130%", 4.0),
                ("120%", 3.0),
            )
            if tok in leader_text
        ),
        0.0,
    )
    req_cats = getattr(batch, "required_categories", [])
    if req_cats:
        matched_cats = sum(1 for _, cat_name in req_cats if cat_name.lower() in leader_text)
        score = score + matched_cats * 8.0 if matched_cats > 0 else score * 0.1
    if getattr(batch, "requires_rainbow", False) and any(
        k in leader_text
        for k in ("all types", "super type", "extreme type", "super class", "extreme class")
    ):
        score += 6.0
    kit_power, _ = evaluate_kit_power(card)
    return score + kit_power * 0.1


def rate_sub_unit(card: DokkanCard, leader: DokkanCard) -> float:
    """Rates an individual sub unit according to the 3-level Dokkan Battle priority hierarchy."""
    is_covered, lead_pct, _ = is_covered_by_leader(card, leader)
    if not is_covered:
        return -100.0
    lead_score = next(
        (
            pts
            for thr, pts in ((200.0, 30.0), (170.0, 22.0), (150.0, 15.0), (130.0, 10.0))
            if lead_pct >= thr
        ),
        5.0,
    )
    kit_score, _ = evaluate_kit_power(card)
    name_card = (getattr(card, "name", "") or "").strip().lower()
    name_lead = (getattr(leader, "name", "") or "").strip().lower()
    if name_card and name_card == name_lead:
        link_score = 0.0
    else:
        shared = set(card.links or []) & set(leader.links or [])
        shared_ki = sum(1 for lnk in shared if lnk in KI_LINKS)
        top_stat = sum(1 for lnk in shared if lnk in TOP_TIER_STAT_LINKS)
        link_score = (len(shared) * 1.5) + (shared_ki * 2.0) + (top_stat * 1.5)
    return lead_score + kit_score + link_score


def check_type_matchup(attacker_element: int, defender_element: int) -> int:
    """Determines elemental matchup:

    Returns +1 for Type Advantage, -1 for Type Disadvantage, 0 for Neutral.
    """
    return _engine_check_type_matchup(attacker_element, defender_element)


__all__ = [
    "KI_LINKS",
    "TOP_TIER_STAT_LINKS",
    "RotationPair",
    "calculate_leader_boost_coverage",
    "calculate_link_synergy",
    "calculate_slot1_anchor_weight",
    "calculate_slot1_def_priority",
    "calculate_slot2_partner_weight",
    "check_type_matchup",
    "evaluate_rotation_pair",
    "find_best_partners_for_card",
    "optimize_rotations_for_team",
    "rate_leader_for_batch",
    "rate_sub_unit",
    "select_best_friend_leader",
]
