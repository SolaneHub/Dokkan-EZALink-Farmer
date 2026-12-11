"""Dokkan Battle Link and Rotation Synergy Engine.

Provides pure mathematical functions for link skill matching, Ki synergy scoring,
and rotation pairing optimization. All functions are pure, deterministic, and free of side effects.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from dokkan_scouter.ai.combat.stats_engine import DokkanDBStatsProtocol
    from dokkan_scouter.ai.models.card_models import DokkanCard

from dokkan_scouter.ai.catalogs.tactical_dictionary import SLOT_2_3_LOCKED_IDS
from dokkan_scouter.ai.combat.card_heuristics import (
    evaluate_kit_power,
    is_covered_by_leader,
    is_slot1_viable,
    resolve_phase_timed_defenses,
)
from dokkan_scouter.ai.combat.damage_engine import (
    calculate_damage_taken,
)
from dokkan_scouter.ai.combat.damage_engine import (
    check_type_matchup as _engine_check_type_matchup,
)
from dokkan_scouter.ai.parsers.card_mechanics_parser import unit_sa_partner_matches
from dokkan_scouter.ai.parsers.passive_parser import (
    calculate_team_conditional_defense,
    get_defense_profile,
)

KI_LINKS = {
    "Android Assault",
    "Attack of the Clones",
    "Battlefield Diva",
    "Champion's Strength",
    "Cooler's Underling",
    "Courage",
    "Coward",
    "Demonic Ways",
    "Dismal Future",
    "Dodon Ray",
    "Energy Absorption",
    "Evil Autocrats",
    "Family Ties",
    "Fear and Faith",
    "Flee",
    "Fortuneteller Baba's Fighter",
    "Fused Fighter",
    "Fusion",
    "GT",
    "Galactic Warriors",
    "Gaze of Respect",
    "Gentleman",
    "Golden Warrior",
    "Golden Z-Fighter",
    "Hardened Grudge",
    "Hatred of Saiyans",
    "High Compatibility",
    "Infinite Energy",
    "Infinite Regeneration",
    "Loyalty",
    "Majin",
    "Majin Resurrection Plan",
    "Mechanical Menaces",
    "Money Money Money",
    "Organic Upgrade",
    "Over in a Flash",
    "Patrol",
    "Prepared for Battle",
    "Resurrection 'F'",
    "Revival",
    "Royal Lineage",
    "Scientist",
    "Shattering the Limit",
    "Shocking Speed",
    "Signature Pose",
    "Soul vs Soul",
    "Strength in Unity",
    "Strongest Clan in Space",
    "Supreme Warrior",
    "Team Bardock",
    "Team Turles",
    "Telepathy",
    "The Hera Clan",
    "The Incredible Adventure",
    "The Saiyan Lineage",
    "Tournament of Power",
    "Transform",
    "Turtle School",
    "Twin Terrors",
    "Ultimate Lifeform",
    "Warriors of Universe 6",
    "World Tournament Champion",
}

TOP_TIER_STAT_LINKS = {
    "All in the Family",
    "Big Bad Bosses",
    "Brainiacs",
    "Cold Judgment",
    "Experienced Fighters",
    "Fierce Battle",
    "Guidance of the Dragon Balls",
    "Legendary Power",
    "Majin",
    "Metamorphosis",
    "Power Bestowed by God",
    "Saiyan Roar",
    "Super Saiyan",
    "Tough as Nails",
    "Warrior Gods",
}


def _score_raw_link_sets(
    links_a: set[str], links_b: set[str]
) -> tuple[float, list[str], list[str]]:
    shared = sorted(links_a.intersection(links_b))
    shared_ki = [lnk for lnk in shared if lnk.strip() in KI_LINKS]
    score = float(len(shared)) * 1.5 + float(len(shared_ki)) * 2.5
    for lnk in shared:
        clean = lnk.strip()
        if clean in TOP_TIER_STAT_LINKS:
            score += 1.5
        if clean == "Big Bad Bosses":
            score += 2.0
    return score, shared, shared_ki


def calculate_link_synergy(
    card_a: DokkanCard | None,
    card_b: DokkanCard | None,
    *,
    stats_client: DokkanDBStatsProtocol | None = None,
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

    links_a = {lnk.strip() for lnk in (card_a.links or []) if lnk}
    links_b = {lnk.strip() for lnk in (card_b.links or []) if lnk}
    score, shared, shared_ki = _score_raw_link_sets(links_a, links_b)

    # Reversible Exchange bridge bonus: credit blended synergy when Side B links better
    best_alt_score = score
    if getattr(card_a, "has_reversible_exchange", False) and card_a.transformations:
        alt_a = {lnk.strip() for lnk in (card_a.transformations[0].links or []) if lnk}
        if alt_a:
            best_alt_score = max(best_alt_score, _score_raw_link_sets(alt_a, links_b)[0])
    if getattr(card_b, "has_reversible_exchange", False) and card_b.transformations:
        alt_b = {lnk.strip() for lnk in (card_b.transformations[0].links or []) if lnk}
        if alt_b:
            best_alt_score = max(best_alt_score, _score_raw_link_sets(links_a, alt_b)[0])
    if best_alt_score > score:
        score += (best_alt_score - score) * 0.45

    # Bonus if at least one card in the pair is a verified Slot 1 defensive tank
    if is_slot1_viable(card_a) or is_slot1_viable(card_b):
        score += 2.5

    # Unit Super Attack same-turn partner activation bonus
    usa_a = getattr(card_a, "unit_super_attacks", ()) or ()
    usa_b = getattr(card_b, "unit_super_attacks", ()) or ()
    if any(unit_sa_partner_matches(u, card_a, card_b) for u in usa_a) or any(
        unit_sa_partner_matches(u, card_b, card_a) for u in usa_b
    ):
        score += 6.0

    # Exact Link Lv.10 defensive bonus when both cards expose numeric link_ids
    raw_ids_a: list[int] = getattr(card_a, "link_ids", None) or []
    raw_ids_b: list[int] = getattr(card_b, "link_ids", None) or []
    ids_a = {int(x) for x in raw_ids_a if int(x) > 0}
    ids_b = {int(x) for x in raw_ids_b if int(x) > 0}
    shared_ids = sorted(ids_a.intersection(ids_b))
    if shared_ids:
        try:
            from dokkan_scouter.ai.combat.stats_engine import (
                get_shared_stats_client,
                sum_link_def_and_survival,
            )

            eff_client = stats_client if stats_client is not None else get_shared_stats_client()
            if eff_client is not None:
                link_map = eff_client.get_link_skills_lv10(shared_ids)
                link_def_pct, link_dr_pct, link_dodge_pct = sum_link_def_and_survival(
                    link_map, shared_ids
                )
                score += (link_def_pct * 0.15) + (link_dr_pct * 0.5) + (link_dodge_pct * 0.2)
        except (OSError, ImportError, AttributeError, TypeError, ValueError) as exc:
            import logging

            logging.getLogger(__name__).debug("Link skill Lv.10 synergy lookup failed: %s", exc)

    return score, shared, shared_ki


def calculate_slot1_def_priority(
    card: DokkanCard,
    boss_stage: Any = None,
    *,
    team: list[DokkanCard] | None = None,
) -> float:
    """Evaluates defensive priority for Slot 1 anchor across all card archetypes.

    Hierarchy:
    1. Turn-1 Pre-Hit Guard reliability (Permanent Unconditional > Turn-1 Multi-Turn Entrance > Domain-gated).
    2. Every-turn Pre-Hit Damage Reduction (including active team-conditional DR).
    3. Verified Slot 1 pre-attack safety + hit-receiving buildup synergy for already-safe tanks.
    4. Once-per-battle Revival safety net as a secondary tie-breaker (Target Focus/Taunt is slot-agnostic 1/2/3 and excluded).
    """
    priority = 0.0
    cancels_dodge = False
    is_long_event = False
    if boss_stage:
        phases = getattr(boss_stage, "phases", [])
        cancels_dodge = any(getattr(p, "cancels_dodge", False) for p in phases)
        is_long_event = len(phases) >= 3 or getattr(boss_stage, "is_multi_battle", False)

    prof = get_defense_profile(card)
    tdef = (
        calculate_team_conditional_defense(card, team)
        if (team and prof.team_conditional_buffs)
        else {}
    )
    team_guard = bool(tdef.get("guard", False))
    team_dr = int(tdef.get("dr", 0) or 0)
    team_dodge = int(tdef.get("dodge", 0) or 0)

    pre_hit_guard = prof.pre_hit_guard or team_guard
    pre_hit_dr = max(prof.pre_hit_dr, team_dr)
    has_on_hit_guard = prof.has_on_hit_guard
    has_on_hit_dr = prof.has_on_hit_dr
    is_once_only_dr = prof.is_once_only_dr

    has_guard = prof.has_guard or team_guard
    guard_limit = prof.guard_turns_limit

    # 1. Guard Priority stratified by Turn-1 availability & permanence
    if (prof.is_guard_permanent and prof.is_guard_unconditional and pre_hit_guard) or (
        team_guard and not guard_limit
    ):
        priority += 45.0
    elif has_guard and not has_on_hit_guard:
        if prof.has_domain_only_guard and not team_guard:
            # Inactive on Turn 1 until Domain is popped mid-fight
            priority += 6.0
        elif prof.has_pre_attack_only_guard:
            priority += 14.0
        elif is_long_event and guard_limit and guard_limit <= 6:
            priority += 18.0 if guard_limit >= 5 else 10.0
        else:
            priority += 28.0 if (not guard_limit or guard_limit >= 5) else 22.0

    # 2. Every-turn Pre-Hit Damage Reduction (including additive Slot-1 DR bonus)
    perm_dr = pre_hit_dr if pre_hit_dr > 0 else prof.permanent_dr
    if is_once_only_dr or (has_on_hit_dr and team_dr <= 0):
        perm_dr = pre_hit_dr
    if prof.slot_1_dr > 0 and not has_on_hit_dr and not is_once_only_dr:
        perm_dr = min(100, (perm_dr + prof.slot_1_dr) if perm_dr > 0 else prof.slot_1_dr)

    if perm_dr > 0 and (not prof.has_pre_attack_only_dr or team_dr >= perm_dr):
        priority += float(perm_dr) * 1.0

    dr_limit = prof.dr_turns_limit
    dr_percent = max(prof.max_dr, team_dr)
    if dr_limit and dr_limit <= 6 and is_long_event:
        priority += 2.0
    elif dr_limit and dr_limit <= 3:
        priority += 10.0
    elif dr_percent >= 40 and not perm_dr and not has_on_hit_dr and not is_once_only_dr:
        priority += 15.0

    # 3. Once-per-battle Revival tie-breaker (Taunt is slot-agnostic across Slots 1/2/3 and intentionally unscored here)
    if prof.has_revive:
        priority += 10.0

    if prof.has_stacking_def:
        priority += 10.0 if getattr(boss_stage, "is_multi_battle", False) else 20.0

    if not cancels_dodge:
        dodge = max(prof.dodge_chance_percent, team_dodge)
        if dodge >= 70:
            priority += 15.0
        elif dodge >= 50:
            priority += 10.0

    is_s1 = is_slot1_viable(card, boss_stage, team=team)
    if is_s1:
        priority += 25.0
        if prof.has_on_hit_def and not has_on_hit_dr and not has_on_hit_guard:
            # Safe Slot 1 tanks that scale ATK/DEF/Crit upon receiving hits or guarding want Slot 1 exposure
            priority += 8.0
        if prof.slot_1_dr > 0 or prof.slot_1_dodge > 0:
            priority += 18.0
        if prof.has_slot_1_buff:
            priority += 16.0
        if prof.mechanics.has_on_hit_offensive_or_support or prof.mechanics.has_counter:
            priority += 10.0
        if (
            prof.mechanics.has_on_evade_buildup
            and not cancels_dodge
            and prof.dodge_chance_percent >= 50
        ):
            priority += 8.0
        if prof.mechanics.has_slot_2_3_orb_or_support and not prof.has_slot_1_buff:
            priority -= 15.0
    # Severe penalty for units whose defense is on-hit, once-only, or missing required enemy categories:
    # They MUST NOT take Slot 1 over true tanks or safer slot 1 units
    elif prof.has_enemy_conditional_defense:
        if boss_stage:
            all_match, _ = card.check_enemy_conditions_match_all_phases(boss_stage)
            priority -= 60.0 if not all_match else 20.0
        else:
            priority -= 40.0
    elif (
        (prof.has_on_hit_defense and pre_hit_dr < 60)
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


def calculate_slot1_anchor_weight(
    card: DokkanCard,
    boss_stage: Any = None,
    *,
    team: list[DokkanCard] | None = None,
) -> float:
    """Assigns rotation anchor fitness bonus: Heavily rewards god-tier permanent tanks in Slot 1."""
    if card.id in SLOT_2_3_LOCKED_IDS:
        return 0.0

    prof = get_defense_profile(card)
    if prof.has_pre_attack_only_dr and not (
        team and prof.team_conditional_buffs and is_slot1_viable(card, boss_stage, team=team)
    ):
        return 0.0

    if not is_slot1_viable(card, boss_stage, team=team):
        return 0.0

    if prof.has_enemy_conditional_defense:
        if not boss_stage:
            return 0.0
        all_match, _ = card.check_enemy_conditions_match_all_phases(boss_stage)
        if not all_match:
            return 0.0

    tdef = (
        calculate_team_conditional_defense(card, team)
        if (team and prof.team_conditional_buffs)
        else {}
    )
    team_guard = bool(tdef.get("guard", False))
    team_dr = int(tdef.get("dr", 0) or 0)
    team_dodge = int(tdef.get("dodge", 0) or 0)

    eff_dr = max(prof.pre_hit_dr, prof.slot_1_dr, team_dr)
    eff_dodge = max(prof.base_dodge, prof.slot_1_dodge, team_dodge)
    has_active_team_guard = team_guard or not (team and prof.team_conditional_buffs)
    has_solid_guard = (
        prof.is_guard_permanent
        or prof.pre_hit_guard
        or team_guard
        or (prof.has_guard and not prof.has_domain_only_guard and has_active_team_guard)
    )

    if prof.has_on_hit_defense and not (
        eff_dr >= 70 or (has_solid_guard and (eff_dr >= 40 or eff_dodge >= 50))
    ):
        return 0.0

    bonus = 0.0
    if (
        prof.is_guard_permanent
        and not prof.has_domain_only_guard
        and (prof.is_guard_unconditional or has_active_team_guard)
        and (prof.pre_hit_guard or has_active_team_guard)
    ) or (team_guard and not prof.guard_turns_limit):
        bonus += 10.0
    elif (
        prof.has_guard
        and not prof.has_domain_only_guard
        and not prof.has_on_hit_guard
        and has_active_team_guard
    ) or team_guard:
        bonus += 5.0
    if eff_dr >= 40:
        bonus += 8.0
    if prof.has_revive:
        bonus += 6.0
    if prof.has_slot_1_buff:
        bonus += 12.0
    bonus += 6.0
    return bonus


def has_coercion_lock(boss_stage: Any) -> bool:
    """Return True if any phase of the boss stage enforces Slot Lock / Coercion."""
    return bool(
        boss_stage
        and any(getattr(p, "locks_slots", False) for p in getattr(boss_stage, "phases", []))
    )


def has_lethal_normal_risk(card: DokkanCard, boss_stage: Any) -> bool:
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

    from dokkan_scouter.ai.solver.scoring import (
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


def is_coercion_safe(card: DokkanCard, boss_stage: Any = None) -> bool:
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

    lethal_normal_risk = has_lethal_normal_risk(card, boss_stage)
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
    if has_coercion_lock(boss_stage):
        if is_slot1_viable(card, boss_stage):
            weight += 14.0
        elif is_coercion_safe(card, boss_stage):
            weight += 6.0
        else:
            weight -= 32.0

    return weight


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
    "calculate_link_synergy",
    "calculate_slot1_anchor_weight",
    "calculate_slot1_def_priority",
    "calculate_slot2_partner_weight",
    "check_type_matchup",
    "has_coercion_lock",
    "has_lethal_normal_risk",
    "is_coercion_safe",
    "rate_leader_for_batch",
    "rate_sub_unit",
]
