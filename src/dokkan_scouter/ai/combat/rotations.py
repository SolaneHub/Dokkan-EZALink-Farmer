"""Dokkan Battle Rotation Pairing & Friend Leader Optimization.

Pure deterministic rotation optimization built on top of ``ai.combat.synergy``.
"""

from __future__ import annotations

import copy
import itertools
from typing import TYPE_CHECKING, Any

from dokkan_scouter.ai.catalogs.tactical_dictionary import SLOT_2_3_LOCKED_IDS
from dokkan_scouter.ai.combat.card_heuristics import (
    evaluate_kit_power,
    is_slot1_viable,
)
from dokkan_scouter.ai.combat.leader_coverage import (
    compute_combined_lead_boost,
    is_covered_by_leader,
)
from dokkan_scouter.ai.combat.synergy import (
    calculate_link_synergy,
    calculate_slot1_anchor_weight,
    calculate_slot1_def_priority,
    calculate_slot2_partner_weight,
    has_coercion_lock,
    has_lethal_normal_risk,
    is_coercion_safe,
)
from dokkan_scouter.ai.models.team_models import RotationPair
from dokkan_scouter.ai.parsers.passive_parser import get_defense_profile

if TYPE_CHECKING:
    from collections.abc import Callable

    from dokkan_scouter.ai.models.card_models import DokkanCard


def evaluate_rotation_pair(
    card_a: DokkanCard,
    card_b: DokkanCard,
    boss_stage: Any = None,
    *,
    team: list[DokkanCard] | None = None,
) -> RotationPair:
    """Determines who should be in Slot 1 (tank/defensive anchor) and Slot 2 (damage/link partner)."""
    score, shared, shared_ki = calculate_link_synergy(card_a, card_b)

    a_def_priority = calculate_slot1_def_priority(card_a, boss_stage=boss_stage, team=team)
    b_def_priority = calculate_slot1_def_priority(card_b, boss_stage=boss_stage, team=team)

    kit_a, _ = evaluate_kit_power(card_a)
    kit_b, _ = evaluate_kit_power(card_b)

    a_locked = getattr(card_a, "id", None) in SLOT_2_3_LOCKED_IDS
    b_locked = getattr(card_b, "id", None) in SLOT_2_3_LOCKED_IDS

    a_s1_viable = is_slot1_viable(card_a, boss_stage, team=team)
    b_s1_viable = is_slot1_viable(card_b, boss_stage, team=team)

    if not a_s1_viable and not b_s1_viable:
        phases: list[Any] = getattr(boss_stage, "phases", None) or []
        p1_cancels_dodge = bool(phases and getattr(phases[0], "cancels_dodge", False))

        def _s1_fallback_adj(c: DokkanCard, other: DokkanCard) -> float:
            p = get_defense_profile(c)
            po = get_defense_profile(other)
            adj = 0.0
            if p.has_post_attack_dr:
                adj -= 90.0
            if (
                p.has_on_hit_defense
                and not (not p1_cancels_dodge and p.dodge_chance_percent >= 50)
                and (po.pre_hit_dr > p.pre_hit_dr or po.sot_def_pct >= p.sot_def_pct)
            ):
                adj -= 80.0
            if not p1_cancels_dodge and p.dodge_chance_percent >= 50:
                adj += 60.0
            adj += p.pre_hit_dr * 1.5 + (p.sot_def_pct * 0.05)
            return adj

        a_def_priority += _s1_fallback_adj(card_a, card_b)
        b_def_priority += _s1_fallback_adj(card_b, card_a)

    if a_locked and not b_locked:
        slot1, slot2 = card_b, card_a
    elif (b_locked and not a_locked) or (a_s1_viable and not b_s1_viable):
        slot1, slot2 = card_a, card_b
    elif b_s1_viable and not a_s1_viable:
        slot1, slot2 = card_b, card_a
    elif a_def_priority != b_def_priority:
        slot1, slot2 = (card_a, card_b) if a_def_priority > b_def_priority else (card_b, card_a)
    else:
        a_is_lr = bool(getattr(card_a, "is_lr", False))
        b_is_lr = bool(getattr(card_b, "is_lr", False))
        if a_is_lr != b_is_lr:
            slot1, slot2 = (card_a, card_b) if a_is_lr else (card_b, card_a)
        elif kit_a != kit_b:
            slot1, slot2 = (card_a, card_b) if kit_a > kit_b else (card_b, card_a)
        else:
            slot1, slot2 = (
                (card_a, card_b)
                if getattr(card_a, "id", 0) <= getattr(card_b, "id", 0)
                else (card_b, card_a)
            )

    if (
        shared
        and is_slot1_viable(slot1, boss_stage, team=team)
        and (
            getattr(slot2, "has_stacking_def", False)
            or getattr(slot2, "has_on_hit_defense", False)
            or getattr(slot2, "has_slot_2_3_buff", False)
            or getattr(slot2, "raises_def_on_sa", False)
        )
    ):
        score += 5.0

    return RotationPair(
        slot1=slot1,
        slot2=slot2,
        shared_links=shared,
        shared_ki_links=shared_ki,
        synergy_score=score,
    )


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


def optimize_rotations_for_team(
    cards: list[DokkanCard],
    boss_stage: Any = None,
    *,
    friend_leader: DokkanCard | None = None,
    stage_ctx: Any = None,
    eval_cache: Any = None,
    precomputed_evs: dict[int, Any] | None = None,
    card_evaluator: Callable[..., Any] | None = None,
) -> tuple[RotationPair, RotationPair, list[DokkanCard]]:
    """Given 6 or 7 cards, finds the 2 optimal rotation pairs (Rotation A & B) and Floaters."""
    if len(cards) < 6:
        raise ValueError(f"Need at least 6 cards to optimize rotations, got {len(cards)}")
    if len(cards) == 6 and friend_leader is not None:
        cards = [*cards, friend_leader]

    best_score = -float("inf")
    best_rot_a: RotationPair | None = None
    best_rot_b: RotationPair | None = None
    best_floaters: list[DokkanCard] = []

    locks_slots_any = has_coercion_lock(boss_stage)
    s1_map = {
        id(c): (
            is_slot1_viable(c, boss_stage, team=cards)
            if get_defense_profile(c).team_conditional_buffs
            else (
                eval_cache.base_slot1(c, boss_stage)
                if eval_cache is not None
                else is_slot1_viable(c, boss_stage)
            )
        )
        for c in cards
    }
    fragile_normal_map = {id(c): has_lethal_normal_risk(c, boss_stage) for c in cards}
    coercion_safe_map = (
        {id(c): is_coercion_safe(c, boss_stage) for c in cards} if locks_slots_any else {}
    )
    ev_score_map: dict[int, float] = {}
    ev_dmg_map: dict[int, int] = {}
    eff_friend = (
        friend_leader if friend_leader is not None else (cards[6] if len(cards) >= 7 else cards[0])
    )
    if boss_stage is not None:
        leader_card = cards[0]
        ls = getattr(leader_card, "leader_spec", None)
        has_valid_lead = bool(
            precomputed_evs is None and ls and ls.main_category_ids and ls.base_boost_pct >= 150.0
        )
        for c in cards:
            ev = precomputed_evs.get(id(c)) if precomputed_evs is not None else None
            if (
                ev is None
                and card_evaluator is not None
                and has_valid_lead
                and c.category_ids
                and is_covered_by_leader(c, leader_card)[1] >= 150.0
            ):
                ev = card_evaluator(
                    c,
                    leader_card,
                    boss_stage,
                    selected_team=cards,
                    friend_leader=eff_friend,
                    stage_ctx=stage_ctx,
                    eval_cache=eval_cache,
                )
            if ev is not None:
                ev_score_map[id(c)] = ev.score
                if ev.estimated_damage_taken is not None:
                    ev_dmg_map[id(c)] = ev.estimated_damage_taken
    team_s1_count = sum(1 for c in cards if s1_map[id(c)])
    s1_anchor_map: dict[int, float] = {}
    for c in cards:
        w = calculate_slot1_anchor_weight(c, boss_stage=boss_stage, team=cards)
        if w <= 0.0 and team_s1_count < 2 and c.id not in SLOT_2_3_LOCKED_IDS:
            c_prof = get_defense_profile(c)
            if not (
                c_prof.has_post_attack_dr
                or c_prof.has_pre_attack_only_dr
                or c_prof.has_slot_2_3_guard
                or c_prof.has_orb_conditional_defense
            ):
                w = (
                    max(0.0, calculate_slot1_def_priority(c, boss_stage=boss_stage, team=cards))
                    * 0.9
                )
        s1_anchor_map[id(c)] = w
    s2_partner_map = {
        id(c): calculate_slot2_partner_weight(c, boss_stage=boss_stage) for c in cards
    }

    n = len(cards)
    pair_cache: dict[tuple[int, int], RotationPair] = {
        (i, j): evaluate_rotation_pair(cards[i], cards[j], boss_stage=boss_stage, team=cards)
        for i in range(n)
        for j in range(i + 1, n)
    }

    leader_card = cards[0]
    hungry_map = {
        id(c): bool(
            getattr(c, "is_orb_hungry", False) or getattr(c, "has_orb_conditional_defense", False)
        )
        for c in cards
    }
    rb_changer_map = {id(c): bool(getattr(c, "has_rainbow_orb_changing", False)) for c in cards}
    orb_changer_map = {id(c): bool(getattr(c, "has_orb_changing", False)) for c in cards}
    is_friend_map = {id(c): bool(getattr(c, "is_friend_leader", False)) for c in cards}
    rot_unit_bonus = {
        id(c): (
            (ev_score_map[id(c)] * 0.25 + (-22.0 if ev_score_map[id(c)] < -15.0 else 0.0))
            if id(c) in ev_score_map
            else 0.0
        )
        + (
            0.0
            if (not locks_slots_any or s1_map[id(c)])
            else (-6.0 if coercion_safe_map[id(c)] else -26.0)
        )
        for c in cards
    }
    floater_orb_bonus = {
        id(c): (8.0 if rb_changer_map[id(c)] else (4.0 if orb_changer_map[id(c)] else 0.0))
        for c in cards
    }
    floater_base_delta: dict[int, float] = {}
    for fl in cards:
        fid = id(fl)
        fl_stacks = getattr(fl, "has_stacking_def", False) or bool(
            fl.base_form and fl.base_form.sa_tags and fl.base_form.sa_tags.stacks_def
        )
        fl_has_slot3 = (
            getattr(fl, "has_slot_3_buff", False) or getattr(fl, "slot_3_dr_percent", 0) > 0
        )
        fl_slot1_or_3 = getattr(fl, "is_slot_1_or_3_only", False)
        fl_is_fragile = fragile_normal_map[fid] or (
            fid in ev_score_map and ev_score_map[fid] < 20.0
        )
        fl_is_pure_support = (
            bool(getattr(fl, "has_support", False)) and not s1_map[fid] and not fl_stacks
        )
        if s1_map[fid] and fl_stacks:
            delta = -25.0
        elif fid in ev_dmg_map and ev_dmg_map[fid] <= 350_000:
            delta = -8.0 if fl_is_pure_support else -20.0
        elif s1_map[fid] and fid in ev_dmg_map and ev_dmg_map[fid] <= 500_000:
            delta = -14.0
        else:
            delta = 0.0
        if fl_has_slot3 or fl_slot1_or_3:
            delta += 12.0
        elif getattr(fl, "has_slot_1_only_guard", False) or (
            getattr(fl, "has_slot_1_only_dr", False) and not fl_has_slot3
        ):
            delta -= 35.0
        elif fl_stacks:
            if not (fl_is_fragile or (locks_slots_any and not coercion_safe_map[fid])):
                delta -= 12.0
        elif (
            getattr(fl, "has_on_hit_defense", False)
            and not fl_is_fragile
            and not getattr(fl, "has_support", False)
            and not rb_changer_map[fid]
        ):
            delta -= 8.0
        floater_base_delta[fid] = delta

    avg_boost_map: dict[int, float] = {}
    if leader_card.leader_spec and any(is_friend_map.values()):
        for u in cards:
            avg_boost_map[id(u)] = (
                compute_combined_lead_boost(u, leader_card, eff_friend, eval_cache=eval_cache)[2]
                if eff_friend.id != leader_card.id
                else calculate_leader_boost_coverage(u, leader_card)
            )

    pair_extra_score: dict[tuple[int, int], float] = {}
    for pk, rot in pair_cache.items():
        u1, u2 = rot.slot1, rot.slot2
        u1_id, u2_id = getattr(u1, "id", None), getattr(u2, "id", None)
        u1_name = (getattr(u1, "name", "") or "").strip().lower()
        u2_name = (getattr(u2, "name", "") or "").strip().lower()
        p_tot = rot.synergy_score + s1_anchor_map[id(u1)] + s2_partner_map[id(u2)]
        if (u1_id is not None and u1_id == u2_id) or (u1_name and u1_name == u2_name):
            p_tot -= 50.0
        ki_count = len(rot.shared_ki_links)
        n_shared = len(rot.shared_links)
        if ki_count >= 2:
            p_tot += 12.0
        elif ki_count == 1:
            p_tot += 4.0
        else:
            p_tot -= 22.0
        if n_shared == 0 and u1_id != u2_id and u1_name != u2_name:
            p_tot -= 28.0
        elif n_shared == 1:
            p_tot -= 16.0
        u1_h, u2_h = hungry_map[id(u1)], hungry_map[id(u2)]
        if (u1_h and rb_changer_map[id(u2)]) or (u2_h and rb_changer_map[id(u1)]):
            p_tot += 12.0
        elif (u1_h and orb_changer_map[id(u2)]) or (u2_h and orb_changer_map[id(u1)]):
            p_tot += 7.0
        pair_extra_score[pk] = p_tot + rot_unit_bonus[id(u1)] + rot_unit_bonus[id(u2)]

    all_idx = tuple(range(n))
    for idxs in itertools.combinations(all_idx, 4):
        i1, i2, i3, i4 = idxs
        idx_set = {i1, i2, i3, i4}
        cand_floaters = [cards[i] for i in all_idx if i not in idx_set]
        fl_base_sum = sum(floater_base_delta[id(fl)] for fl in cand_floaters)
        fl_orb_sum = sum(floater_orb_bonus[id(fl)] for fl in cand_floaters)
        rot_has_hungry = any(hungry_map[id(cards[i])] for i in idxs)
        pairings = (
            ((i1, i2), (i3, i4)),
            ((i1, i3), (i2, i4)),
            ((i1, i4), (i2, i3)),
        )
        for p1_key, p2_key in pairings:
            rot1 = pair_cache[p1_key]
            rot2 = pair_cache[p2_key]

            if (
                getattr(rot1.slot1, "id", None) in SLOT_2_3_LOCKED_IDS
                or getattr(rot2.slot1, "id", None) in SLOT_2_3_LOCKED_IDS
            ):
                continue
            total = (
                pair_extra_score[p1_key]
                + pair_extra_score[p2_key]
                + fl_base_sum
                + (fl_orb_sum if rot_has_hungry else 0.0)
            )
            if team_s1_count >= 2 and (not s1_map[id(rot1.slot1)] or not s1_map[id(rot2.slot1)]):
                total -= 100.0

            if avg_boost_map:
                rot_units = (rot1.slot1, rot1.slot2, rot2.slot1, rot2.slot2)
                friend_in_rot = next((c for c in rot_units if is_friend_map[id(c)]), None)
                if friend_in_rot is not None:
                    fid = id(friend_in_rot)
                    friend_boost = avg_boost_map[fid]
                    min_rot_boost = min(
                        (avg_boost_map[id(c)] for c in rot_units if not is_friend_map[id(c)]),
                        default=200.0,
                    )
                    floaters_max_boost = max(
                        (avg_boost_map[id(c)] for c in cand_floaters), default=0.0
                    )
                    friend_is_top_tank = (
                        fid in ev_dmg_map and ev_dmg_map[fid] <= 350_000
                    ) or s1_map[fid]
                    if not friend_is_top_tank and (
                        friend_boost < min_rot_boost
                        or friend_boost < floaters_max_boost
                        or (friend_boost < 200.0 and floaters_max_boost >= 200.0)
                    ):
                        diff = max(200.0 - friend_boost, floaters_max_boost - friend_boost, 30.0)
                        total -= diff * 2.0

            if total > best_score:
                best_score = total
                best_rot_a = rot1
                best_rot_b = rot2
                best_floaters = cand_floaters

    if best_rot_a is None or best_rot_b is None:
        p_a = evaluate_rotation_pair(cards[0], cards[1], boss_stage=boss_stage)
        p_b = evaluate_rotation_pair(cards[2], cards[3], boss_stage=boss_stage)
        if getattr(p_a.slot1, "id", None) in SLOT_2_3_LOCKED_IDS:
            p_a = RotationPair(
                slot1=p_a.slot2,
                slot2=p_a.slot1,
                shared_links=p_a.shared_links,
                shared_ki_links=p_a.shared_ki_links,
                synergy_score=p_a.synergy_score,
            )
        if getattr(p_b.slot1, "id", None) in SLOT_2_3_LOCKED_IDS:
            p_b = RotationPair(
                slot1=p_b.slot2,
                slot2=p_b.slot1,
                shared_links=p_b.shared_links,
                shared_ki_links=p_b.shared_ki_links,
                synergy_score=p_b.synergy_score,
            )
        best_rot_a = p_a
        best_rot_b = p_b
        best_floaters = cards[4:]

    return best_rot_a, best_rot_b, best_floaters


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

    for cand in candidate_pool:
        if cand.id == leader.id:
            friend = copy.copy(cand)
            friend.is_friend_leader = True
            return friend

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
