"""High-performance pure mathematical damage and guard calculation engine for Dokkan Battle.

Decoupled from solver.py to provide zero-overhead evaluation of incoming damage,
cyclic type wheel matchups, and guard mechanics.
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Sequence

    from dokkan_eza_link_farmer.ai.models.boss_models import BossStage
    from dokkan_eza_link_farmer.ai.models.card_models import DokkanCard

# Dokkan cyclic type effectiveness mapping: Base type ID % 10 (0: AGL, 1: TEQ, 2: INT, 3: STR, 4: PHY)
# Attacker element beats defender element:
# AGL (0) beats STR (3)
# STR (3) beats PHY (4)
# PHY (4) beats INT (2)
# INT (2) beats TEQ (1)
# TEQ (1) beats AGL (0)
ELEMENT_ADVANTAGE: dict[int, int] = {
    0: 3,  # AGL > STR
    3: 4,  # STR > PHY
    4: 2,  # PHY > INT
    2: 1,  # INT > TEQ
    1: 0,  # TEQ > AGL
}

ELEMENT_DISADVANTAGE: dict[int, int] = {
    0: 1,  # AGL < TEQ
    1: 2,  # TEQ < INT
    2: 4,  # INT < PHY
    3: 0,  # STR < AGL
    4: 3,  # PHY < STR
}


def check_type_matchup(attacker_type: int, defender_type: int) -> int:
    """Determines Dokkan Battle cyclic type effectiveness:
    AGL (0) > STR (3) > PHY (4) > INT (2) > TEQ (1) > AGL (0)

    Returns:
        +1: Attacker has type advantage
        -1: Attacker has type disadvantage
         0: Neutral matchup

    """
    attacker = attacker_type % 10
    defender = defender_type % 10

    if ELEMENT_ADVANTAGE.get(attacker) == defender:
        return 1
    if ELEMENT_DISADVANTAGE.get(attacker) == defender:
        return -1
    return 0


DOKKAN_VARIANCE_MIN: float = 1.00
DOKKAN_VARIANCE_MAX: float = 1.03


def _resolve_type_and_guard(
    type_matchup: int,
    has_passive_guard: bool,
    is_super_vs_extreme: bool,
) -> tuple[float, float]:
    """Returns `(type_modifier, guard_reduction)` for Dokkan's incoming damage formula."""
    if has_passive_guard:
        return 0.8, 0.5
    if type_matchup > 0:
        return (0.9 if is_super_vs_extreme else 1.0), 0.5
    if type_matchup < 0:
        return (1.5 if is_super_vs_extreme else 1.25), 1.0
    return (1.15 if is_super_vs_extreme else 1.0), 1.0


def _effective_def_after_debuff(
    def_stat: float,
    enemy_def_debuff_pct: float = 0.0,
    sa_def_raise_pct: float = 0.0,
) -> float:
    """Applies enemy SA DEF-lowering debuff to ally DEF using Dokkan's SA-multiplier rule."""
    clean_def = float(max(0.0, def_stat))
    debuff = max(0.0, float(enemy_def_debuff_pct))
    if debuff <= 0.0 or clean_def <= 0.0:
        return clean_def
    sa_raise = max(0.0, float(sa_def_raise_pct))
    if sa_raise > 0.0:
        pre_sa_def = clean_def / (1.0 + sa_raise / 100.0)
        return pre_sa_def * max(0.0, 1.0 + (sa_raise - debuff) / 100.0)
    return clean_def * max(0.0, 1.0 - debuff / 100.0)


def calculate_damage_taken(
    enemy_atk: int,
    type_matchup: int = 0,
    has_passive_guard: bool = False,
    dr_pct: float = 0,
    def_stat: float = 0,
    is_super_vs_extreme: bool = True,
    variance: float = 1.0,
    enemy_def_debuff_pct: float = 0.0,
    sa_def_raise_pct: float = 0.0,
) -> int:
    """Calculates exact Dokkan Battle incoming damage using the official order of operations:
    Damage = {[(Enemy ATK * Variance * Type Modifier) * (1 - DR%)] - Ally DEF} * Guard Reduction

    Order of Operations & Mechanics:
    1. Type Modifier:
       - Passive Guard: Always 0.8 regardless of enemy typing or class.
       - Natural Advantage (Natural Guard): 0.9 (Super vs Extreme) or 1.0 (Same Class).
       - Neutral: 1.15 (Super vs Extreme) or 1.0 (Same Class).
       - Disadvantage: 1.5 (Super vs Extreme) or 1.25 (Same Class).
    2. Damage Reduction (DR%):
       - Multiplied BEFORE Ally DEF subtraction: compresses raw incoming boss attack.
    3. Ally DEF Subtraction (accounting for any enemy SA DEF-lowering debuff):
       - Post-DEF = max(0, damage_before_def - effective_def).
    4. Guard Reduction:
       - If Passive Guard OR Natural Type Advantage: Guard Reduction = 0.5 (halving remainder).
       - Else: Guard Reduction = 1.0.
       - Final Damage = int(Post-DEF * Guard Reduction).
    """
    type_mod, guard_reduction = _resolve_type_and_guard(
        type_matchup, has_passive_guard, is_super_vs_extreme
    )
    effective_dr = max(0.0, min(1.0, float(dr_pct) / 100.0))
    effective_def = _effective_def_after_debuff(def_stat, enemy_def_debuff_pct, sa_def_raise_pct)
    damage_before_def = enemy_atk * variance * type_mod * (1.0 - effective_dr)
    damage_after_def = max(0.0, damage_before_def - effective_def)
    return int(damage_after_def * guard_reduction)


def calculate_damage_range(
    enemy_atk: int,
    type_matchup: int = 0,
    has_passive_guard: bool = False,
    dr_pct: float = 0,
    def_stat: float = 0,
    is_super_vs_extreme: bool = True,
    enemy_def_debuff_pct: float = 0.0,
    sa_def_raise_pct: float = 0.0,
) -> tuple[int, int]:
    """Returns `(min_damage, max_damage)` across Dokkan's 1.00–1.03 variance roll."""
    low = calculate_damage_taken(
        enemy_atk=enemy_atk,
        type_matchup=type_matchup,
        has_passive_guard=has_passive_guard,
        dr_pct=dr_pct,
        def_stat=def_stat,
        is_super_vs_extreme=is_super_vs_extreme,
        variance=DOKKAN_VARIANCE_MIN,
        enemy_def_debuff_pct=enemy_def_debuff_pct,
        sa_def_raise_pct=sa_def_raise_pct,
    )
    high = calculate_damage_taken(
        enemy_atk=enemy_atk,
        type_matchup=type_matchup,
        has_passive_guard=has_passive_guard,
        dr_pct=dr_pct,
        def_stat=def_stat,
        is_super_vs_extreme=is_super_vs_extreme,
        variance=DOKKAN_VARIANCE_MAX,
        enemy_def_debuff_pct=enemy_def_debuff_pct,
        sa_def_raise_pct=sa_def_raise_pct,
    )
    return low, high


def calculate_max_tankable_atk(
    damage_limit: int = 0,
    type_matchup: int = 0,
    has_passive_guard: bool = False,
    dr_pct: float = 0,
    def_stat: float = 0,
    is_super_vs_extreme: bool = True,
    variance: float = DOKKAN_VARIANCE_MAX,
) -> int:
    """Returns the maximum raw enemy ATK tankable within `damage_limit` at `variance` (worst roll)."""
    type_mod, guard_reduction = _resolve_type_and_guard(
        type_matchup, has_passive_guard, is_super_vs_extreme
    )
    effective_dr = max(0.0, min(1.0, float(dr_pct) / 100.0))
    denom = variance * type_mod * (1.0 - effective_dr)
    if denom <= 0.0:
        return 999_999_999
    target_pre_def = float(max(0.0, def_stat)) + (float(max(0, damage_limit)) / guard_reduction)
    return int(target_pre_def / denom)


_ATK_PCT_RE = re.compile(
    r"(?:atk\s*(?:&|and)\s*def|def\s*(?:&|and)\s*atk|\batk)\s*\+?\s*(\d{2,4})%",
    re.IGNORECASE,
)


@dataclass(frozen=True, slots=True)
class UnitDamageEstimate:
    """Estimated per-turn offensive output for a single unit against a boss phase."""

    card_name: str
    attack_stat: int
    expected_sa_damage: int
    expected_turn_damage: int


@dataclass(frozen=True, slots=True)
class PhaseSimulationResult:
    """Simulated clear metrics for a single boss phase."""

    phase_index: int
    boss_hp: int
    team_dps_per_turn: int
    estimated_turns: int
    worst_sa_taken: int
    worst_normal_taken: int
    survivable: bool


def _estimate_passive_atk_mult(passive_text: str) -> float:
    """Estimates combined SoT * on-attack passive ATK multiplier using Dokkan's phase rule."""
    if not passive_text:
        return 3.0
    pcts = [int(m.group(1)) for m in _ATK_PCT_RE.finditer(passive_text)]
    if not pcts:
        return 3.0
    top_pcts = sorted(pcts, reverse=True)[:2]
    if len(top_pcts) == 2:
        # Dokkan multiplies Start-of-Turn ATK% by On-Attack / Ki-triggered ATK%
        sot_mult = 1.0 + (min(450, top_pcts[0]) / 100.0)
        on_atk_mult = 1.0 + (min(350, top_pcts[1]) / 100.0)
        return sot_mult * on_atk_mult
    return 1.0 + (min(500, top_pcts[0]) / 100.0)


def estimate_unit_turn_damage(
    card: DokkanCard,
    *,
    lead_boost_l: float = 200.0,
    lead_boost_f: float = 200.0,
    boss_dr_pct: int = 0,
    boss_element: int = 0,
    boss_dmg_threshold: int = 0,
) -> UnitDamageEstimate:
    """Estimates a unit's expected per-SA and per-turn damage against a boss phase."""
    m = card.defense_profile.mechanics
    if m.cannot_attack:
        return UnitDamageEstimate(card.name, 0, 0, 0)

    is_lr = card.rarity == 5
    base_atk = 17_500 if is_lr else 13_500
    pot = float(card.potential_percent or (100 if card.is_rainbow else 55))
    hipo_atk_bonus = (5_000.0 if is_lr else 4_000.0) * (pot / 100.0)
    effective_base_atk = base_atk + hipo_atk_bonus

    lead_mult = 1.0 + ((lead_boost_l + lead_boost_f) / 100.0)
    passive_mult = _estimate_passive_atk_mult(card.passive_skill or "")
    link_mult = 1.25  # Conservative active ATK link baseline
    ki_mult = 2.0 if is_lr else 1.5
    sa_mult = 5.70 if is_lr else 5.05
    if card.has_eza:
        sa_mult += 0.55

    raw_attack_stat = int(effective_base_atk * lead_mult * passive_mult * link_mult * ki_mult)
    raw_sa_power = float(raw_attack_stat) * sa_mult

    # Type & Crit multiplier
    crit_prob = max(0.0, min(1.0, float(m.crit_chance_percent) / 100.0))
    matchup = check_type_matchup(card.element, boss_element)
    non_crit_type = (
        1.5 if m.is_effective_all_types else (1.5 if matchup > 0 else (0.8 if matchup < 0 else 1.0))
    )
    eff_type_crit = (crit_prob * 1.9) + ((1.0 - crit_prob) * non_crit_type)

    dr_mult = max(0.05, 1.0 - (max(0, min(95, boss_dr_pct)) / 100.0))
    single_sa_dmg = int(raw_sa_power * eff_type_crit * dr_mult)
    if boss_dmg_threshold > 0 and single_sa_dmg < boss_dmg_threshold:
        # Crit/effective or higher-ATK active can still chip, but threshold suppresses sub-threshold hits
        single_sa_dmg = int(single_sa_dmg * crit_prob)

    expected_sas = (
        1.0
        + float(m.additional_sa_count)
        + (0.35 if card.defense_profile.has_additionals_or_crit else 0.0)
    )
    turn_dmg = int(single_sa_dmg * expected_sas)
    if m.has_counter:
        turn_dmg += int(single_sa_dmg * 0.85)
    return UnitDamageEstimate(
        card_name=card.name,
        attack_stat=raw_attack_stat,
        expected_sa_damage=single_sa_dmg,
        expected_turn_damage=turn_dmg,
    )


def simulate_team_vs_stage(
    team_members: Sequence[DokkanCard],
    boss_stage: BossStage,
    *,
    lead_boost_l: float = 200.0,
    lead_boost_f: float = 200.0,
    team_hp: int = 780_000,
    worst_sa_by_member: dict[int, int] | None = None,
    post_sa_by_member: dict[int, int] | None = None,
    worst_norm_by_member: dict[int, int] | None = None,
    slot1_ids: set[int] | None = None,
) -> list[PhaseSimulationResult]:
    """Simulates expected DPS, turns-to-clear, and survivability per boss phase."""
    results: list[PhaseSimulationResult] = []
    if not team_members or not boss_stage.phases:
        return results

    sa_map = worst_sa_by_member or {}
    post_map = post_sa_by_member or sa_map
    norm_map = worst_norm_by_member or {}
    # Pick the 2 best pre-SA tanks as Slot 1 anchors when explicit slot1_ids are not provided
    eff_slot1 = (
        slot1_ids
        if slot1_ids is not None
        else {c.id for c in sorted(team_members, key=lambda x: sa_map.get(x.id, 0))[:2]}
    )
    worst_norm = max((norm_map.get(c.id, 0) for c in team_members), default=0)

    for phase in boss_stage.phases:
        requires_all_pre_sa = bool(
            getattr(phase, "has_aoe", False) or getattr(phase, "locks_slots", False)
        )
        worst_sa = max(
            (
                sa_map.get(c.id, 0)
                if (requires_all_pre_sa or c.id in eff_slot1)
                else post_map.get(c.id, sa_map.get(c.id, 0))
                for c in team_members
            ),
            default=0,
        )
        unit_dmgs = [
            estimate_unit_turn_damage(
                c,
                lead_boost_l=lead_boost_l,
                lead_boost_f=lead_boost_f,
                boss_dr_pct=int(getattr(phase, "damage_reduction_pct", 0) or 0),
                boss_element=int(getattr(phase, "element", 0) or 0),
                boss_dmg_threshold=int(getattr(phase, "damage_negation_threshold", 0) or 0),
            ).expected_turn_damage
            for c in team_members
        ]
        # Average 3 attackers per turn across the 7-unit roster
        avg_dps = int((sum(unit_dmgs) / max(1, len(unit_dmgs))) * 3.0)
        boss_hp = int(getattr(phase, "hp", 0) or 0)
        est_turns = math.ceil(boss_hp / avg_dps) if (boss_hp > 0 and avg_dps > 0) else 1
        survivable = worst_sa < team_hp and worst_norm < (team_hp // 3)
        results.append(
            PhaseSimulationResult(
                phase_index=int(getattr(phase, "phase_index", 1) or 1),
                boss_hp=boss_hp,
                team_dps_per_turn=avg_dps,
                estimated_turns=est_turns,
                worst_sa_taken=worst_sa,
                worst_normal_taken=worst_norm,
                survivable=survivable,
            )
        )
    return results


__all__ = [
    "DOKKAN_VARIANCE_MAX",
    "DOKKAN_VARIANCE_MIN",
    "ELEMENT_ADVANTAGE",
    "ELEMENT_DISADVANTAGE",
    "PhaseSimulationResult",
    "UnitDamageEstimate",
    "calculate_damage_range",
    "calculate_damage_taken",
    "calculate_max_tankable_atk",
    "check_type_matchup",
    "estimate_unit_turn_damage",
    "simulate_team_vs_stage",
]
