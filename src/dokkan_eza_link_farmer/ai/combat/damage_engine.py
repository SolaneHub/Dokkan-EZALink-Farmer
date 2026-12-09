"""High-performance pure mathematical damage and guard calculation engine for Dokkan Battle.

Decoupled from solver.py to provide zero-overhead evaluation of incoming damage,
cyclic type wheel matchups, and guard mechanics.
"""

from __future__ import annotations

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


__all__ = [
    "DOKKAN_VARIANCE_MAX",
    "DOKKAN_VARIANCE_MIN",
    "ELEMENT_ADVANTAGE",
    "ELEMENT_DISADVANTAGE",
    "calculate_damage_range",
    "calculate_damage_taken",
    "calculate_max_tankable_atk",
    "check_type_matchup",
]
