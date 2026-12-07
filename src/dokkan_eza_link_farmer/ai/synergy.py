"""Dokkan Battle Link and Rotation Synergy Engine.

Provides pure mathematical functions for link skill matching, Ki synergy scoring,
and rotation pairing optimization. All functions are pure, deterministic, and free of side effects.
"""

from __future__ import annotations

import copy
import itertools
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from dokkan_eza_link_farmer.ai.card_models import DokkanCard

from dokkan_eza_link_farmer.ai.card_heuristics import (
    evaluate_kit_power,
    is_covered_by_leader,
    is_slot1_viable,
    resolve_phase_timed_defenses,
)
from dokkan_eza_link_farmer.ai.card_models import RotationPair
from dokkan_eza_link_farmer.ai.damage_engine import (
    calculate_damage_taken,
)
from dokkan_eza_link_farmer.ai.damage_engine import (
    check_type_matchup as _engine_check_type_matchup,
)
from dokkan_eza_link_farmer.ai.passive_parser import get_defense_profile
from dokkan_eza_link_farmer.ai.tactical_dictionary import SLOT_2_3_LOCKED_IDS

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
        # If neither is transformed yet, links are inactive (score = 0)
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
    ids_a = {int(x) for x in (getattr(card_a, "link_ids", None) or []) if int(x) > 0}
    ids_b = {int(x) for x in (getattr(card_b, "link_ids", None) or []) if int(x) > 0}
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
        except Exception:
            pass

    return score, shared, shared_ki


def calculate_slot1_def_priority(card: DokkanCard, boss_stage: Any = None) -> float:
    """Evaluates defensive priority for Slot 1 anchor: Permanent Guard > Permanent DR > Taunt/Revive > Infinite DEF Stack.
    Strictly penalizes units that rely on on-hit defense (receiving attacks first) or once-only DR.
    """
    priority = 0.0
    cancels_dodge = False
    is_long_event = False
    if boss_stage:
        phases = getattr(boss_stage, "phases", [])
        cancels_dodge = any(getattr(p, "cancels_dodge", False) for p in phases)
        is_long_event = len(phases) >= 3 or getattr(boss_stage, "is_multi_battle", False)

    prof = get_defense_profile(card)
    pre_hit_guard = prof.pre_hit_guard
    pre_hit_dr = prof.pre_hit_dr
    has_on_hit_guard = prof.has_on_hit_guard
    has_on_hit_dr = prof.has_on_hit_dr
    is_once_only_dr = prof.is_once_only_dr

    has_guard = prof.has_guard
    guard_limit = prof.guard_turns_limit

    # 1. Guard Priority: only genuine pre-hit guard gets top priority
    if prof.is_guard_permanent and prof.is_guard_unconditional and pre_hit_guard:
        priority += 50.0
    elif has_guard and not has_on_hit_guard:
        if is_long_event and guard_limit and guard_limit <= 6:
            priority += 5.0
        else:
            priority += 20.0

    # 2. Damage Reduction: only genuine pre-hit persistent DR gets full priority
    perm_dr = pre_hit_dr if pre_hit_dr > 0 else prof.permanent_dr
    if is_once_only_dr or has_on_hit_dr:
        perm_dr = pre_hit_dr

    if perm_dr > 0 and not prof.has_pre_attack_only_dr:
        priority += float(perm_dr) * 1.0

    dr_limit = prof.dr_turns_limit
    dr_percent = prof.max_dr
    if dr_limit and dr_limit <= 6 and is_long_event:
        priority += 2.0
    elif dr_limit and dr_limit <= 3:
        priority += 10.0
    elif dr_percent >= 40 and not perm_dr and not has_on_hit_dr and not is_once_only_dr:
        priority += 15.0

    if prof.has_target_taunt:
        priority += 35.0
    if prof.has_revive:
        priority += 30.0

    if prof.has_stacking_def:
        priority += 10.0 if getattr(boss_stage, "is_multi_battle", False) else 20.0

    if not cancels_dodge:
        dodge = prof.dodge_chance_percent
        if dodge >= 70:
            priority += 15.0
        elif dodge >= 50:
            priority += 10.0

    is_s1 = is_slot1_viable(card, boss_stage)
    if is_s1:
        priority += 25.0
    # Severe penalty for units whose defense is on-hit, once-only, or missing required enemy categories:
    # They MUST NOT take Slot 1 over true tanks or safer slot 1 units
    elif prof.has_enemy_conditional_defense:
        if boss_stage:
            all_match, _ = card.check_enemy_conditions_match_all_phases(boss_stage)
            priority -= 60.0 if not all_match else 20.0
        else:
            priority -= 40.0
    elif (
        prof.has_on_hit_defense
        or has_on_hit_guard
        or has_on_hit_dr
        or is_once_only_dr
        or prof.has_slot_2_3_guard
        or prof.has_orb_conditional_defense
        or prof.has_pre_attack_only_dr
    ):
        priority -= 45.0
    else:
        priority -= 20.0

    # Strict lock: Cards with guard/DR limited to slot 2/3 must never be placed in Slot 1
    if card.id in SLOT_2_3_LOCKED_IDS:
        priority -= 90.0

    return priority


def calculate_slot1_anchor_weight(card: DokkanCard, boss_stage: Any = None) -> float:
    """Assigns rotation anchor fitness bonus: Heavily rewards god-tier permanent tanks in Slot 1."""
    if card.id in SLOT_2_3_LOCKED_IDS:
        return 0.0

    prof = get_defense_profile(card)
    if prof.has_pre_attack_only_dr:
        return 0.0

    if not is_slot1_viable(card, boss_stage):
        return 0.0

    if prof.has_enemy_conditional_defense:
        if not boss_stage:
            return 0.0
        all_match, _ = card.check_enemy_conditions_match_all_phases(boss_stage)
        if not all_match:
            return 0.0

    if prof.has_on_hit_defense:
        has_solid_guard = prof.is_guard_permanent or prof.has_guard or prof.pre_hit_guard
        has_high_dr = prof.pre_hit_dr >= 40 or prof.slot_1_dr >= 40
        has_high_dodge = prof.base_dodge >= 50 or prof.slot_1_dodge >= 40
        if not (has_solid_guard and (has_high_dr or has_high_dodge)):
            return 0.0

    bonus = 0.0
    if (
        prof.is_guard_permanent
        and (prof.is_guard_unconditional or prof.has_guard)
        and (prof.pre_hit_guard or prof.has_guard)
    ):
        bonus += 10.0
    if prof.pre_hit_dr >= 40 or prof.slot_1_dr >= 40:
        bonus += 8.0
    if prof.has_target_taunt or prof.has_revive:
        bonus += 6.0
    if prof.has_slot_1_buff:
        bonus += 12.0
    bonus += 6.0
    return bonus


def _has_coercion_lock(boss_stage: Any) -> bool:
    """Return True if any phase of the boss stage enforces Slot Lock / Coercion."""
    return bool(
        boss_stage
        and any(getattr(p, "locks_slots", False) for p in getattr(boss_stage, "phases", []))
    )


def _has_lethal_normal_risk(card: DokkanCard, boss_stage: Any) -> bool:
    """Return True if the unit is exposed to lethal (>= 500k) endgame boss normal attacks in any phase."""
    phases = getattr(boss_stage, "phases", None) if boss_stage else None
    if not phases:
        return False

    max_stage_sa = max(
        (getattr(p, "estimated_sa_damage", 0) or (getattr(p, "atk", 0) * 3) for p in phases),
        default=0,
    )
    if max_stage_sa < 1_800_000:
        return False

    from dokkan_eza_link_farmer.ai.solver_scoring import (
        estimate_sot_defense,
        get_phase_matchup_and_class,
    )

    prof = get_defense_profile(card)
    has_on_hit = prof.has_on_hit_defense or prof.has_on_hit_guard
    base_dr = 0 if has_on_hit else prof.pre_hit_dr
    base_guard = False if has_on_hit else prof.pre_hit_guard
    if not (card.passive_skill or "").strip() and not has_on_hit:
        base_dr = max(base_dr, prof.max_dr)
        base_guard = prof.has_guard

    has_enemy_cond = prof.has_enemy_conditional_defense
    est_sot_def = estimate_sot_defense(card, prof=prof)
    num_phases = len(phases)

    for p_idx, phase in enumerate(phases):
        p_sa = getattr(phase, "estimated_sa_damage", 0) or (getattr(phase, "atk", 0) * 3)
        p_norm_atk = getattr(phase, "atk", 0) or int(p_sa / 3)
        if p_norm_atk <= 0:
            continue
        p_dr, p_guard, p_dodge = resolve_phase_timed_defenses(
            card=card,
            def_mech_or_profile=prof,
            phase=phase,
            p_idx=p_idx,
            num_phases=num_phases,
            base_dr=base_dr,
            base_guard=base_guard,
            base_dodge=prof.dodge_chance_percent,
            has_enemy_cond=has_enemy_cond,
        )
        if p_guard or prof.has_slot_2_3_guard or p_dr > 55 or p_dodge >= 70:
            continue
        p_matchup, p_s_vs_e = get_phase_matchup_and_class(card.element, card.card_class, phase)
        sim_normal = calculate_damage_taken(
            enemy_atk=p_norm_atk,
            type_matchup=p_matchup,
            has_passive_guard=False,
            dr_pct=p_dr,
            def_stat=est_sot_def,
            is_super_vs_extreme=p_s_vs_e,
            variance=1.0,
        )
        if sim_normal >= 500_000:
            return True
    return False


def _is_coercion_safe(card: DokkanCard, boss_stage: Any = None) -> bool:
    """Return True if a unit retains high pre-attack survivability when Slot-Locked."""
    if is_slot1_viable(card, boss_stage):
        return True

    phases = getattr(boss_stage, "phases", []) if boss_stage else []
    is_long_event = bool(
        boss_stage and (len(phases) >= 3 or getattr(boss_stage, "is_multi_battle", False))
    )
    has_enemy_cond = getattr(card, "has_enemy_conditional_defense", False)
    cond_dr = 0
    cond_guard = False
    if has_enemy_cond and boss_stage and hasattr(card, "check_enemy_conditions_match_all_phases"):
        all_match, _ = card.check_enemy_conditions_match_all_phases(boss_stage)
        if all_match:
            cond_dr = getattr(card, "enemy_conditional_dr", 0)
            cond_guard = getattr(card, "enemy_conditional_guard", False)

    eff_dr = max(
        getattr(card, "permanent_damage_reduction_percent", 0)
        if (is_long_event or has_enemy_cond)
        else getattr(card, "damage_reduction_percent", 0),
        cond_dr,
    )
    eff_guard = cond_guard or (
        getattr(card, "is_guard_permanent", False)
        and getattr(card, "is_guard_unconditional", False)
        if is_long_event
        else getattr(card, "has_guard", False)
    )
    return eff_dr >= 60 or (eff_guard and eff_dr >= 30)


def calculate_slot2_partner_weight(card: DokkanCard | None, boss_stage: Any = None) -> float:
    """Evaluates suitability of a card to be locked as the Slot 2 partner in a main rotation.

    Heavily rewards:
    1. Permanent DEF Stacking: Main rotation ensures SA launches every 2 turns (vital for scaling).
    2. Post-Super DEF / Raises DEF on SA: Attacks before Slot 2 hits, raising defense pre-impact.
    3. On-Hit Defense / Buildup: Safely triggers after Super Attack raises DEF, avoiding pre-super oneshots.
    4. Slot 2 specific passive bonuses (e.g. LR Buu Boys 60% DR in Slot 2/3).
    5. High Kit Power / Damage output.

    Disqualifies:
    Units that are Slot 1 or Slot 3 ONLY (e.g. Pui Pui 1033031) or units with Slot 3 buffs that have NO Slot 2 buffs.
    """
    if card is None:
        return 0.0

    # 0. Strict check: Units that are Slot 1 or Slot 3 ONLY (e.g. Pui Pui 1033031) or have Slot 3 buffs without Slot 2 buffs
    # must NEVER be placed in Slot 2! In Slot 2 they lose their buffs, having 0% slot DR and 0% slot dodge.
    if getattr(card, "is_slot_1_or_3_only", False) or (
        getattr(card, "has_slot_3_buff", False) and not getattr(card, "has_slot_2_buff", False)
    ):
        return -100.0

    weight = 0.0
    is_long_event = False
    max_boss_sa = 0
    if boss_stage:
        phases = getattr(boss_stage, "phases", [])
        is_long_event = len(phases) >= 3 or getattr(boss_stage, "is_multi_battle", False)
        max_boss_sa = max(
            (getattr(p, "estimated_sa_damage", 0) or (getattr(p, "atk", 0) * 3) for p in phases),
            default=0,
        )

        # Severe penalty if card depends on enemy conditions that are NOT met in this stage
        if getattr(card, "has_enemy_conditional_defense", False):
            all_match, _ = card.check_enemy_conditions_match_all_phases(boss_stage)
            if not all_match:
                weight -= 30.0

    lethal_normal_risk = _has_lethal_normal_risk(card, boss_stage)
    if lethal_normal_risk:
        weight -= 24.0

    # 1. DEF Stacking: Crucial to keep in main rotation, unless fragile against boss normals
    has_stacking = bool(
        getattr(card, "has_stacking_def", False)
        or (card.base_form and card.base_form.sa_tags and card.base_form.sa_tags.stacks_def)
    )
    if has_stacking:
        if lethal_normal_risk:
            weight += 4.0
        else:
            weight += 16.0 if is_long_event else 12.0

    # 2. Raises DEF on Super Attack (1-turn or multi-turn boost)
    if not lethal_normal_risk and (getattr(card, "raises_def_on_sa", False) or has_stacking):
        weight += 6.0

    # 3. On-Hit Defense: true on-hit DR/Guard needs Slot 2 strongly, unless killed by normals
    has_on_hit_mitigation = getattr(card, "has_on_hit_dr", False) or getattr(
        card, "has_on_hit_guard", False
    )
    has_on_hit_stat = getattr(card, "has_on_hit_defense", False) or getattr(
        card, "has_on_hit_def", False
    )
    if not lethal_normal_risk:
        if has_on_hit_mitigation:
            weight += 14.0
            if has_stacking or getattr(card, "raises_def_on_sa", False):
                weight += 6.0
        elif has_on_hit_stat:
            weight += 8.0
            if has_stacking or getattr(card, "raises_def_on_sa", False):
                weight += 4.0

    # 3b. Persistent Slot 2 defensive durability (permanent Guard + DR / high permanent DR)
    perm_dr = getattr(card, "permanent_damage_reduction_percent", 0)
    if (
        getattr(card, "is_guard_permanent", False)
        and getattr(card, "is_guard_unconditional", True)
        and perm_dr >= 30
    ):
        weight += 18.0 if max_boss_sa >= 1_800_000 else 10.0
    elif perm_dr >= 50:
        weight += 10.0 if max_boss_sa >= 1_800_000 else 6.0

    if boss_stage is not None and is_slot1_viable(card, boss_stage):
        weight += 8.0

    # 4. Slot 2 specific passive bonus
    if getattr(card, "has_slot_2_3_guard", False):
        weight += 18.0
    elif getattr(card, "has_slot_2_buff", False) or getattr(card, "has_slot_2_3_buff", False):
        weight += 10.0

    # 5. Orb-conditional defense: picks up Ki Spheres in Slot 2 before receiving the bulk of enemy hits
    if getattr(card, "has_orb_conditional_defense", False):
        weight += 12.0

    # 6. Kit power / damage output in Slot 2
    kit_power, _ = evaluate_kit_power(card)
    weight += min(kit_power * 0.15, 22.0)

    # 7. Coercion (Slot Lock) survivability in Slot 2:
    # Under locks_slots, Slot 2 units can be randomly dragged into Slot 1 before attacking.
    if _has_coercion_lock(boss_stage):
        if is_slot1_viable(card, boss_stage):
            weight += 14.0
        elif _is_coercion_safe(card, boss_stage):
            weight += 6.0
        else:
            weight -= 32.0

    return weight


def evaluate_rotation_pair(
    card_a: DokkanCard, card_b: DokkanCard, boss_stage: Any = None
) -> RotationPair:
    """Determines who should be in Slot 1 (tank/defensive anchor) and Slot 2 (damage/link partner)."""
    score, shared, shared_ki = calculate_link_synergy(card_a, card_b)

    a_def_priority = calculate_slot1_def_priority(card_a, boss_stage=boss_stage)
    b_def_priority = calculate_slot1_def_priority(card_b, boss_stage=boss_stage)

    kit_a, _ = evaluate_kit_power(card_a)
    kit_b, _ = evaluate_kit_power(card_b)

    # Check SLOT_2_3_LOCKED_IDS: Cards in this set must NEVER be in Slot 1
    a_locked = getattr(card_a, "id", None) in SLOT_2_3_LOCKED_IDS
    b_locked = getattr(card_b, "id", None) in SLOT_2_3_LOCKED_IDS

    a_s1_viable = is_slot1_viable(card_a, boss_stage)
    b_s1_viable = is_slot1_viable(card_b, boss_stage)

    if not a_s1_viable and not b_s1_viable:
        phases = getattr(boss_stage, "phases", None) or []
        p1_cancels_dodge = bool(phases and getattr(phases[0], "cancels_dodge", False))

        def _s1_fallback_adj(c: DokkanCard, other: DokkanCard) -> float:
            p = get_defense_profile(c)
            po = get_defense_profile(other)
            adj = 0.0
            # Penalize post-attack DR (Slot 2/3 profile) in Slot 1
            if p.has_post_attack_dr:
                adj -= 90.0
            # Only penalize on-hit defense if unit lacks F1 dodge and partner has better pre-hit DR or base DEF
            if (
                p.has_on_hit_defense
                and not (not p1_cancels_dodge and p.dodge_chance_percent >= 50)
                and (po.pre_hit_dr > p.pre_hit_dr or po.sot_def_pct >= p.sot_def_pct)
            ):
                adj -= 80.0
            if not p1_cancels_dodge and p.dodge_chance_percent >= 50:
                adj += 60.0
            # Prefer higher pre-hit DR and higher SOT DEF when both are S1=False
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

    # Symbiotic Tank + Slot 2 Specialist Bonus:
    # True Slot 1 Tank shields pre-attack hits, while Slot 2 attacks first, raises DEF/stacks, and safely absorbs hits
    if (
        shared
        and is_slot1_viable(slot1, boss_stage)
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

    from dokkan_eza_link_farmer.ai.solver_scoring import evaluate_card

    locks_slots_any = _has_coercion_lock(boss_stage)
    s1_map = {
        id(c): (
            eval_cache.base_slot1(c, boss_stage)
            if eval_cache is not None
            else is_slot1_viable(c, boss_stage)
        )
        for c in cards
    }
    fragile_normal_map = {id(c): _has_lethal_normal_risk(c, boss_stage) for c in cards}
    coercion_safe_map = (
        {id(c): _is_coercion_safe(c, boss_stage) for c in cards} if locks_slots_any else {}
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
                and has_valid_lead
                and c.category_ids
                and is_covered_by_leader(c, leader_card)[1] >= 150.0
            ):
                ev = evaluate_card(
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
    s1_anchor_map = {id(c): calculate_slot1_anchor_weight(c, boss_stage=boss_stage) for c in cards}
    s2_partner_map = {
        id(c): calculate_slot2_partner_weight(c, boss_stage=boss_stage) for c in cards
    }

    n = len(cards)
    pair_cache: dict[tuple[int, int], RotationPair] = {
        (i, j): evaluate_rotation_pair(cards[i], cards[j], boss_stage=boss_stage)
        for i in range(n)
        for j in range(i + 1, n)
    }
    # Evaluate combinations of 4 card indices to form 2 rotation pairs
    for idxs in itertools.combinations(range(n), 4):
        i1, i2, i3, i4 = idxs
        pairings = (
            ((i1, i2), (i3, i4)),
            ((i1, i3), (i2, i4)),
            ((i1, i4), (i2, i3)),
        )
        for p1_key, p2_key in pairings:
            rot1 = pair_cache[p1_key]
            rot2 = pair_cache[p2_key]

            # Prevent cards in SLOT_2_3_LOCKED_IDS from anchoring Slot 1
            if (
                getattr(rot1.slot1, "id", None) in SLOT_2_3_LOCKED_IDS
                or getattr(rot2.slot1, "id", None) in SLOT_2_3_LOCKED_IDS
            ):
                continue
            total = (
                (rot1.synergy_score + rot2.synergy_score)
                + (s1_anchor_map[id(rot1.slot1)] + s1_anchor_map[id(rot2.slot1)])
                + (s2_partner_map[id(rot1.slot2)] + s2_partner_map[id(rot2.slot2)])
            )

            # Defensive anchor balance: If the team possesses at least 2 Slot 1 viable units,
            # each rotation MUST have one in Slot 1. Heavy penalty if a rotation lacks a Slot 1 tank.
            if team_s1_count >= 2:
                s1_rot1 = s1_map[id(rot1.slot1)]
                s1_rot2 = s1_map[id(rot2.slot1)]
                if not s1_rot1 or not s1_rot2:
                    total -= 100.0

            # Under Slot Lock (Coercion), keep pre-attack-fragile S1=False units out of
            # fixed 2-turn main rotations whenever safer S1=True or high-DR units exist.
            rot_units = [rot1.slot1, rot1.slot2, rot2.slot1, rot2.slot2]
            if ev_score_map:
                for u in rot_units:
                    if id(u) in ev_score_map:
                        total += ev_score_map[id(u)] * 0.25
                        if ev_score_map[id(u)] < -15.0:
                            total -= 22.0
            if locks_slots_any:
                for u in rot_units:
                    if s1_map[id(u)]:
                        continue
                    if coercion_safe_map[id(u)]:
                        total -= 6.0
                    else:
                        total -= 26.0

            # Orb Synergy & Ki-link / same-name consistency per rotation
            for rot in (rot1, rot2):
                u1_id = getattr(rot.slot1, "id", None)
                u2_id = getattr(rot.slot2, "id", None)
                u1_name = (getattr(rot.slot1, "name", "") or "").strip().lower()
                u2_name = (getattr(rot.slot2, "name", "") or "").strip().lower()
                if (u1_id is not None and u1_id == u2_id) or (u1_name and u1_name == u2_name):
                    total -= 50.0

                ki_count = len(rot.shared_ki_links)
                if ki_count >= 2:
                    total += 8.0
                elif ki_count == 0:
                    total -= 16.0

                u1, u2 = rot.slot1, rot.slot2
                u1_hungry = getattr(u1, "is_orb_hungry", False) or getattr(
                    u1, "has_orb_conditional_defense", False
                )
                u2_hungry = getattr(u2, "is_orb_hungry", False) or getattr(
                    u2, "has_orb_conditional_defense", False
                )
                u1_changer = getattr(u1, "has_orb_changing", False)
                u2_changer = getattr(u2, "has_orb_changing", False)
                u1_rb_changer = getattr(u1, "has_rainbow_orb_changing", False)
                u2_rb_changer = getattr(u2, "has_rainbow_orb_changing", False)

                if (u1_hungry and u2_rb_changer) or (u2_hungry and u1_rb_changer):
                    total += 12.0
                elif (u1_hungry and u2_changer) or (u2_hungry and u1_changer):
                    total += 7.0

            # Floater opportunity cost: Stacking, on-hit, and slot-1 restricted units should NOT be floated!
            cand_floaters = [cards[i] for i in range(n) if i not in idxs]
            rot_has_hungry = any(
                getattr(c, "is_orb_hungry", False)
                or getattr(c, "has_orb_conditional_defense", False)
                for c in (rot1.slot1, rot1.slot2, rot2.slot1, rot2.slot2)
            )
            for fl in cand_floaters:
                if rot_has_hungry:
                    if getattr(fl, "has_rainbow_orb_changing", False):
                        total += 8.0
                    elif getattr(fl, "has_orb_changing", False):
                        total += 4.0
            for fl in cand_floaters:
                fl_stacks = getattr(fl, "has_stacking_def", False) or bool(
                    fl.base_form and fl.base_form.sa_tags and fl.base_form.sa_tags.stacks_def
                )
                fl_on_hit = getattr(fl, "has_on_hit_defense", False)
                fl_slot1_guard = getattr(fl, "has_slot_1_only_guard", False)
                fl_slot1_dr = getattr(fl, "has_slot_1_only_dr", False)
                fl_has_slot3 = (
                    getattr(fl, "has_slot_3_buff", False) or getattr(fl, "slot_3_dr_percent", 0) > 0
                )
                fl_slot1_or_3 = getattr(fl, "is_slot_1_or_3_only", False)

                fl_is_fragile = fragile_normal_map[id(fl)] or (
                    id(fl) in ev_score_map and ev_score_map[id(fl)] < 20.0
                )
                fl_top_tank = (id(fl) in ev_dmg_map and ev_dmg_map[id(fl)] <= 350_000) or (
                    s1_map[id(fl)] and fl_stacks
                )
                if fl_top_tank:
                    total -= 25.0
                if fl_has_slot3 or fl_slot1_or_3:
                    # Slot 3 specialist / floater receives strong floater synergy bonus
                    total += 12.0
                elif fl_slot1_guard or (fl_slot1_dr and not fl_has_slot3):
                    # Floating a unit whose guard/DR only works as 1st attacker disables its defense completely in Slot 3
                    total -= 35.0
                elif fl_stacks:
                    # Floating a stacking unit cuts its SA frequency by ~33-50%,
                    # except when it is fragile against boss normals/score or brittle under Coercion.
                    if not (fl_is_fragile or (locks_slots_any and not coercion_safe_map[id(fl)])):
                        total -= 12.0
                elif (
                    fl_on_hit
                    and not fl_is_fragile
                    and not getattr(fl, "has_support", False)
                    and not getattr(fl, "has_rainbow_orb_changing", False)
                ):
                    total -= 8.0

            # Rotation consistency: Friend Leader should not displace a core unit if receiving lower boost
            leader_card = cards[0]
            friend_in_rot = next(
                (c for c in rot_units if getattr(c, "is_friend_leader", False)), None
            )
            if friend_in_rot is not None and leader_card.leader_spec:
                from dokkan_eza_link_farmer.ai.solver_scoring import compute_combined_lead_boost

                def _avg_boost(
                    u: DokkanCard, lc: DokkanCard = leader_card, ef: DokkanCard = eff_friend
                ) -> float:
                    return (
                        compute_combined_lead_boost(u, lc, ef)[2]
                        if ef.id != lc.id
                        else calculate_leader_boost_coverage(u, lc)
                    )

                friend_boost = _avg_boost(friend_in_rot)
                non_friends_in_rot = [
                    c for c in rot_units if not getattr(c, "is_friend_leader", False)
                ]
                min_rot_boost = min((_avg_boost(c) for c in non_friends_in_rot), default=200.0)
                floaters_max_boost = max((_avg_boost(c) for c in cand_floaters), default=0.0)
                friend_is_top_tank = (
                    id(friend_in_rot) in ev_dmg_map and ev_dmg_map[id(friend_in_rot)] <= 350_000
                ) or s1_map[id(friend_in_rot)]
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
                used_indices = {i1, i2, i3, i4}
                best_floaters = [cards[i] for i in range(n) if i not in used_indices]

    if best_rot_a is None or best_rot_b is None:
        p_a = evaluate_rotation_pair(cards[0], cards[1], boss_stage=boss_stage)
        p_b = evaluate_rotation_pair(cards[2], cards[3], boss_stage=boss_stage)
        # Ensure slot 1 is never a locked card even in emergency fallback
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

    # 1. Top priority: exact same card (card.id == leader.id) if present in pool
    for cand in candidate_pool:
        if cand.id == leader.id:
            friend = copy.copy(cand)
            friend.is_friend_leader = True
            return friend

    # 2. Alternative: candidates with compatible leader skill covering leader's main_category_ids,
    # verifying they cover at least 5 team members with boost >= 170.0.
    leader_main_cats = set()
    if leader.leader_spec and leader.leader_spec.main_category_ids:
        leader_main_cats = set(leader.leader_spec.main_category_ids)

    best_cand: DokkanCard | None = None
    best_score = -1000.0

    for cand in candidate_pool:
        cand_main_cats = set()
        if cand.leader_spec and cand.leader_spec.main_category_ids:
            cand_main_cats = set(cand.leader_spec.main_category_ids)

        # Must share/cover the leader's primary categories if specified
        if leader_main_cats and not (leader_main_cats & cand_main_cats):
            continue

        score = 0.0
        covered_count = 0
        for c in cards:
            is_cov, boost, _ = is_covered_by_leader(c, cand)
            # Fallback: if category_ids is not populated on card, check if card.categories matches cand's main categories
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

        # Must cover at least 5 team members with boost >= 170.0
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

    # Fallback: if no identical or fully complementary friend exists in candidate_pool,
    # fallback to an exact copy of the team leader.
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
