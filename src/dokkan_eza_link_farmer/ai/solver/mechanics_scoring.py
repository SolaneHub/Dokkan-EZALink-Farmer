"""Generalized boss-aware scoring for all card mechanics in the heuristic solver."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any, cast

if TYPE_CHECKING:
    from dokkan_eza_link_farmer.ai.combat.defense_profile import DefenseProfile
    from dokkan_eza_link_farmer.ai.solver.gimmicks import StageContext


def _stage_has_evasion(ctx: StageContext) -> bool:
    for p in ctx.phases:
        raw_skills: Any = getattr(p.phase, "special_skills", None) or []
        if not isinstance(raw_skills, (list, tuple)):
            continue
        for item in cast("list[Any]", raw_skills):
            s_low = str(item).lower()
            if "evad" in s_low or "dodge" in s_low:
                return True
    return False


def _stage_allows_stun_or_seal(ctx: StageContext) -> bool:
    return any(not bool(getattr(p.phase, "nullifies_stun_seal", False)) for p in ctx.phases)


def _stage_has_fixed_damage(ctx: StageContext) -> bool:
    return any(p.fixed_turn_damage > 0 for p in ctx.phases)


def _stage_has_dmg_threshold_or_heavy_dr(ctx: StageContext) -> bool:
    return any(
        p.damage_negation_threshold > 0
        or int(getattr(p.phase, "damage_reduction_pct", 0) or 0) >= 50
        for p in ctx.phases
    )


def score_generalized_mechanics(
    prof: DefenseProfile,
    ctx: StageContext,
) -> tuple[float, list[str], list[str]]:
    """Scores generalized passive and SA mechanics against the current stage context."""
    m: Any = prof.mechanics
    delta = 0.0
    counters: list[str] = []
    penalties: list[str] = []

    if m.has_scouter and (ctx.is_high_difficulty_stage or ctx.locks_slots_any):
        pts = 9.0 if m.scouter_turns > 0 else 14.0
        delta += pts
        counters.append(f"Scouter: Foresees enemy Super Attacks (+{pts:.0f})")

    if m.has_ally_cover:
        delta += 12.0
        counters.append("Ally Cover: Covers and absorbs damage for fragile allies (+12)")

    if m.has_ki_blast_absorb:
        delta += 15.0
        counters.append("Ki Blast Absorb: Nullifies Ki Blast Super Attacks and heals (+15)")
    elif m.has_sa_nullify:
        delta += 12.0
        counters.append("SA Nullification: Nullifies enemy Super Attacks (+12)")

    if m.has_counter:
        pts = 14.0 if ctx.is_high_difficulty_stage else 10.0
        delta += pts
        counters.append(f"Counter: Counters enemy attacks for extra damage (+{pts:.0f})")

    if m.has_survive_ko:
        delta += 12.0
        counters.append("Survive K.O.: Built-in K.O. survival safety net (+12)")

    if m.has_action_break:
        delta += 10.0
        counters.append("Action Break: Interrupts/disables enemy actions (+10)")

    if m.has_heal and m.heal_hp_pct > 0:
        pts = min(12.0, max(5.0, m.heal_hp_pct * 0.25))
        if _stage_has_fixed_damage(ctx):
            pts += 4.0
        delta += pts
        counters.append(f"HP Recovery: Recovers {m.heal_hp_pct}% HP (+{pts:.0f})")

    if m.has_giant_form:
        delta += 10.0
        counters.append("Giant/Rage Form: Invulnerable turn(s) and cancels boss SA/AoE (+10)")

    if m.ally_support_dr_pct > 0:
        pts = min(18.0, m.ally_support_dr_pct * 0.9)
        delta += pts
        counters.append(f"Ally DR Support: +{m.ally_support_dr_pct}% DR to allies (+{pts:.0f})")

    if m.ally_support_turns >= 2 and (m.ally_support_def_pct >= 30 or m.ally_support_atk_pct >= 30):
        delta += 8.0
        counters.append(f"Multi-Turn Support: {m.ally_support_turns}-turn ally ATK/DEF buff (+8)")

    if m.has_guaranteed_hit or m.cancels_enemy_evasion:
        pts = 12.0 if _stage_has_evasion(ctx) else 5.0
        delta += pts
        counters.append(f"Guaranteed Hit / Evasion Cancel: Bypasses enemy dodge (+{pts:.0f})")

    if m.disables_enemy_guard:
        delta += 4.0
        counters.append("Disables Enemy Guard (+4)")

    if (
        m.crit_chance_percent >= 50 or m.is_effective_all_types
    ) and _stage_has_dmg_threshold_or_heavy_dr(ctx):
        delta += 10.0
        counters.append("Crit / Type-Effective: Pierces boss DR / damage threshold (+10)")

    if m.additional_sa_count >= 1:
        pts = min(10.0, m.additional_sa_count * 5.0)
        delta += pts
        counters.append(f"Additional SAs ({m.additional_sa_count}x) (+{pts:.0f})")

    if (m.seals_sa or m.stuns_enemy) and _stage_allows_stun_or_seal(ctx):
        delta += 8.0
        counters.append("SA Seal / Stun: Disrupts debuffable boss phase (+8)")

    if m.has_turn_decay and ctx.is_long_event:
        delta -= 18.0
        penalties.append("Turn Decay: Stats/DR/Dodge decay per turn passed in long event (-18.0)")

    if m.max_ki_requirement >= 18 or m.receive_ki_requirement >= 12:
        if m.is_ki_self_sufficient:
            delta += 5.0
            counters.append(
                f"Ki Self-Sufficient: Easily reaches {m.max_ki_requirement}+ Ki threshold (+5)"
            )
        elif not prof.has_orb_changing:
            delta -= 8.0
            penalties.append(
                f"Ki-Hungry: Requires {m.max_ki_requirement}+ Ki with low passive Ki gain (-8.0)"
            )

    if m.min_spheres_required >= 5 and not prof.has_orb_changing:
        delta -= 6.0
        penalties.append(
            f"Orb-Hungry: Requires {m.min_spheres_required}+ Ki Spheres without orb-changing (-6.0)"
        )

    return delta, counters, penalties
