"""Structured defense profile resolution and cohesive per-card scoring sub-calculators."""

from __future__ import annotations

import math
from typing import TYPE_CHECKING, Any

from dokkan_scouter.ai.combat.card_heuristics import evaluate_kit_power
from dokkan_scouter.ai.combat.stats_engine import (
    StructuredCardMechanics,
    StructuredDefenseProfile,
    compute_card_mechanics,
    compute_defense_profile,
    compute_multi_form_profiles,
)
from dokkan_scouter.ai.solver.gimmicks import (
    SolveEvalCache,
    StageContext,
    classify_defensive_tier,
    evaluate_boss_gimmicks,
    score_team_and_transformation_synergy,
)

if TYPE_CHECKING:
    from dokkan_scouter.ai.combat.stats_engine import DokkanDBStatsProtocol
    from dokkan_scouter.ai.models.boss_models import BossStage
    from dokkan_scouter.ai.models.card_models import DokkanCard


def try_structured_profile(
    card: DokkanCard,
    lead_pct: float,
    *,
    stats_client: DokkanDBStatsProtocol | None = None,
) -> StructuredDefenseProfile | None:
    """Best-effort lookup of 55% HiPo / Link Lv.10 structured defense profile."""
    if (cid := int(getattr(card, "id", 0) or 0)) <= 0:
        return None
    try:
        prof = compute_defense_profile(cid, lead_pct=lead_pct, client=stats_client, cache_only=True)
    except (OSError, ValueError, TypeError, KeyError, AttributeError):
        return None
    return prof if prof.base_def_55 > 0 else None


def try_card_mechanics(
    card: DokkanCard,
    *,
    stats_client: DokkanDBStatsProtocol | None = None,
) -> StructuredCardMechanics | None:
    """Best-effort lookup of cached structured Active Skill, Domain, Standby, and transform IDs."""
    if (cid := int(getattr(card, "id", 0) or 0)) <= 0:
        return None
    try:
        return compute_card_mechanics(cid, client=stats_client, cache_only=True)
    except (OSError, ValueError, TypeError, KeyError, AttributeError):
        return None


def try_multi_form_profiles(
    card: DokkanCard,
    lead_pct: float,
    card_mech: StructuredCardMechanics | None,
    *,
    stats_client: DokkanDBStatsProtocol | None = None,
) -> dict[int, StructuredDefenseProfile]:
    """Best-effort lookup of 55% profiles for all transformed/standby/exchange forms."""
    cid = int(getattr(card, "id", 0) or 0)
    if cid <= 0:
        return {}
    tids = [int(t.form_id) for t in (card.transformations or ()) if int(t.form_id or 0) > 0]
    if not tids and card_mech is not None:
        tids = list(card_mech.transformation_ids)
    if not tids:
        return {}
    try:
        return compute_multi_form_profiles(
            cid, lead_pct=lead_pct, transformation_ids=tids, client=stats_client, cache_only=True
        )
    except (OSError, ValueError, TypeError, KeyError, AttributeError):
        return {}


def score_slot_and_kit_components(
    card: DokkanCard,
    prof: Any,
    lead_pct: float,
    base_s1: bool,
    team_def: dict[str, Any],
    selected_team: list[DokkanCard] | None,
    boss_stage: BossStage | None,
    ctx: StageContext | None,
    eval_cache: SolveEvalCache | None,
    counter_points: list[str],
    penalty_points: list[str],
) -> float:
    """Scores leader boost, slot restrictions, orb/kit/stacking, gimmicks, and transformations."""
    score = 0.0
    if lead_pct >= 200.0:
        score += 32.0
        counter_points.append(f"Full 200% Leader Boost ({lead_pct}%)")
    elif lead_pct >= 170.0:
        score += 24.0
        counter_points.append(f"170% Base Leader Boost ({lead_pct}%)")
    elif lead_pct >= 150.0:
        score += 12.0
        counter_points.append(f"150% Sub-Leader Boost ({lead_pct}%)")

    bypasses_orbs = bool(team_def.get("bypasses_orb_requirement", False))
    if base_s1:
        score += 28.0
        counter_points.append("Base Form is Slot 1 viable (guaranteed survival Turns 1-3)")
    elif prof.has_on_hit_defense:
        penalty_points.append(
            "On-hit defense (guard/DR/DEF requires receiving attacks first) - Vulnerable to Turn 1 Super Attack in Slot 1 (must be placed in Slot 2)"
        )
        counter_points.append(
            "Optimal Slot 2 Partner: launches Super Attack first (triggering post-SA DEF / stacks), then safely absorbs incoming hits for on-hit build-up"
        )
        score += 8.0

    if prof.has_slot_1_only_guard or prof.has_slot_1_only_dr:
        score -= 10.0
        penalty_points.append(
            "Slot-1 Restricted Defense: Guard/DR activates exclusively as 1st attacker in a turn; defense is completely disabled (0% guard / 0% DR) in Slot 2 or Slot 3 (-10.0)"
        )
    if prof.has_slot_2_3_guard:
        penalty_points.append(
            "Slot 2/3 Restricted Guard: Guard activates exclusively as 2nd or 3rd attacker in a turn; DO NOT PLACE IN SLOT 1 (Fatal Slot 1 Trap)"
        )
        counter_points.append(
            "Slot 2 Anchor Specialist: Guaranteed Guard when attacking 2nd/3rd, safely protected from pre-attack Slot 1 Super Attacks"
        )
    if prof.has_pre_attack_only_dr and int(team_def.get("post_attack_dr", 0) or 0) < 30:
        pre_at_dr = prof.pre_attack_dr or 50
        ki_req = prof.pre_attack_ki_req
        score -= 20.0
        ki_note = f" (requires {ki_req}+ Ki)" if ki_req else ""
        penalty_points.append(
            f"Pre-Attack Only DR: Damage reduction ({pre_at_dr}%){ki_note} ceases immediately after attacking (0% DR post-attack). Highly vulnerable to post-attack boss hits (-20.0)"
        )
        if ki_req and ki_req >= 18:
            score -= 10.0
            penalty_points.append(
                f"Ki-Restricted Pre-Attack Defense: Requires {ki_req}+ Ki before attack to activate DR (-10.0)"
            )

    if (
        prof.has_orb_conditional_defense
        and not bypasses_orbs
        and not prof.pre_hit_guard
        and prof.pre_hit_dr < 50
    ):
        penalty_points.append(
            "Ki Sphere Conditional Defense: DR/Guard/Dodge requires Ki Spheres; INACTIVE pre-attack in Slot 1 before collecting spheres (Slot 2/3 recommended)"
        )
        counter_points.append(
            "Slot 2/3 Specialist: Collects Ki Spheres before taking hits to activate orb-conditional DR/Guard/Dodge"
        )
    elif bypasses_orbs:
        counter_points.append(
            f"Team Composition Milestone: Full defensive kit activated via {team_def.get('dr', 0)}% DR + Guard (no Ki Spheres required!)"
        )
        score += 15.0

    if prof.has_rainbow_orb_changing:
        counter_points.append(
            "Rainbow Ki Sphere Changer: Provides consistent rainbow orbs, activating orb-conditional passives and Ki synergy across the team (+6.0)"
        )
        score += 6.0
    elif prof.has_orb_changing:
        counter_points.append(
            "Ki Sphere Changer: Improves Ki consistency and orb access for team members (+3.0)"
        )
        score += 3.0

    kit_power = (
        eval_cache.kit_power(card) if eval_cache is not None else evaluate_kit_power(card, True)[0]
    )
    score += kit_power * 0.4

    if prof.has_stacking_def or (card.base_form and card.base_form.sa_tags.stacks_def):
        score += 10.0
        counter_points.append(
            "Permanent DEF stacking on Super Attack provides late-game defense scaling"
        )
        if prof.has_on_hit_defense:
            score += 5.0
            counter_points.append(
                "Synergistic Slot 2 Stacker: Post-Super DEF stacking massively amplifies on-hit damage reduction/defense in Slot 2"
            )

    gimmick_delta, g_counters, g_penalties = evaluate_boss_gimmicks(
        card, boss_stage, stage_ctx=ctx, eval_cache=eval_cache
    )
    score += gimmick_delta
    counter_points.extend(g_counters)
    penalty_points.extend(g_penalties)
    score += score_team_and_transformation_synergy(
        card, prof, team_def, selected_team, ctx, counter_points
    )

    return score


def score_phase_simulation_outcomes(
    prof: Any,
    ctx: StageContext | None,
    est_sot_def: int,
    base_s1: bool,
    enemy_matched: bool,
    struct_prof: Any,
    team_dr: int,
    team_post_dr: int,
    team_guard: bool,
    team_dodge: int,
    cached_sim: tuple[Any, ...],
    counter_points: list[str],
    penalty_points: list[str],
) -> tuple[float, bool, str, str]:
    """Converts phase simulation results into score delta, slot-1 status, guard type, and tier."""
    (
        sim_sa_dmg,
        worst_sa_phase,
        worst_sa_bench,
        worst_sa_guard,
        worst_sa_dr,
        worst_sa_matchup,
        worst_norm_dmg,
        worst_norm_phase,
        worst_norm_dr,
        masked_nat_vuln,
        final_matchup,
        has_pass_guard,
        pre_hit_dr,
        _sim_post_sa_dmg,
        pre_sa_worst_dmg,
    ) = cached_sim

    score = 0.0
    if base_s1 and worst_sa_bench >= 1_800_000 and pre_sa_worst_dmg >= 800_000:
        base_s1 = False
        score -= 28.0
        penalty_points.append(
            f"Slot 1 Downgrade: lethal pre-SA damage ({pre_sa_worst_dmg:,} >= 800k) (-28.0)"
        )

    if enemy_matched and prof.enemy_conditional_guard:
        has_pass_guard = True
    dodge_pct = prof.dodge_chance_percent
    post_attack_dr = prof.post_attack_dr_percent
    if struct_prof is not None:
        pre_hit_dr = max(round(struct_prof.pre_hit_dr), team_dr)
        post_attack_dr = max(round(struct_prof.post_attack_dr), team_post_dr)
        dodge_pct = max(round(struct_prof.dodge_chance), team_dodge)
        has_pass_guard = bool(struct_prof.pre_hit_guard) or team_guard
        incremental_post_dr = max(0, post_attack_dr - pre_hit_dr)
        if pre_hit_dr >= 30:
            score += min(18.0, (pre_hit_dr - 25) * 0.35)
        if incremental_post_dr >= 20:
            score += min(16.0, incremental_post_dr * 0.35)

    if enemy_matched:
        pre_hit_dr = max(pre_hit_dr, prof.enemy_conditional_dr)

    if has_pass_guard:
        guard_type = "passive_guard"
    elif final_matchup > 0 and not masked_nat_vuln:
        guard_type = "natural_guard"
    else:
        guard_type = "none"

    phase_tag = f" [Phase {worst_sa_phase}]" if worst_sa_phase is not None else ""
    if worst_sa_bench > 0:
        if sim_sa_dmg >= 1_000_000:
            log_extra = 22.0 * math.log10(max(1.0, sim_sa_dmg / 1_000_000.0))
            ratio_extra = (
                20.0 * min(1.0, sim_sa_dmg / max(worst_sa_bench, 1))
                if worst_sa_bench >= 3_000_000
                else 0.0
            )
            sa_penalty = min(90.0, 40.0 + log_extra + ratio_extra)
            score -= sa_penalty
            penalty_points.append(
                f"Lethal SA Vulnerability: Takes simulated {sim_sa_dmg:,} damage from boss Super Attack{phase_tag} (instant oneshot / wipes total team HP) (-{sa_penalty:.1f})"
            )
            if (
                (worst_sa_guard or worst_sa_matchup > 0)
                and worst_sa_dr < 30
                and sim_sa_dmg >= 2_000_000
            ):
                naked_pen = 15.0 * (1.0 - (worst_sa_dr / 30.0))
                score -= naked_pen
                penalty_points.append(
                    f"Naked Guard Multi-Million Vulnerability: Guard with {worst_sa_dr}% DR still takes lethal {sim_sa_dmg:,} SA{phase_tag} (-{naked_pen:.1f})"
                )
        elif sim_sa_dmg >= 700_000:
            score -= 20.0
            penalty_points.append(
                f"Severe SA Vulnerability: Takes simulated {sim_sa_dmg:,} damage from boss Super Attack{phase_tag} (exceeds typical ~650k-700k team HP pool) (-20.0)"
            )
        elif sim_sa_dmg <= 250_000:
            score += 15.0
            counter_points.append(
                f"Defensive Wall: Takes only simulated {sim_sa_dmg:,} damage from boss Super Attack{phase_tag} (+15.0)"
            )

    if worst_norm_dmg >= 500_000 and worst_norm_phase is not None:
        if struct_prof is not None and struct_prof.post_attack_def > 0:
            floater_def = int(struct_prof.post_attack_def)
            base_floater_dr = max(worst_norm_dr, round(struct_prof.post_attack_dr), post_attack_dr)
            floater_dr = min(80, base_floater_dr + (15 if prof.has_orb_conditional_defense else 0))
        else:
            sa_mult = 2.0 if (prof.raises_def_on_sa or prof.has_stacking_def) else 1.25
            floater_def = int(est_sot_def * sa_mult)
            base_floater_dr = max(worst_norm_dr, post_attack_dr)
            floater_dr = min(80, base_floater_dr + (15 if prof.has_orb_conditional_defense else 0))
        raw_norm_pre_def = worst_norm_dmg + est_sot_def
        raw_atk_est = int(raw_norm_pre_def / max(0.2, 1.0 - worst_norm_dr / 100.0))
        floater_norm_dmg = max(0, int(raw_atk_est * (1.0 - floater_dr / 100.0)) - floater_def)
        if floater_norm_dmg >= 500_000:
            score -= 35.0
            penalty_points.append(
                f"Lethal Normal Attack Vulnerability: Naked {worst_norm_dr}% DR without Guard takes simulated {floater_norm_dmg:,} damage per normal hit in Phase {worst_norm_phase} from endgame boss (lethal even as floater) (-35.0)"
            )
    elif (
        has_pass_guard
        and worst_norm_dr < 30
        and worst_norm_dmg >= 180_000
        and worst_norm_phase is not None
    ):
        heavy_pen = 30.0 if (prof.has_on_hit_defense and est_sot_def < 180_000) else 20.0
        score -= heavy_pen
        penalty_points.append(
            f"Heavy Normal Vulnerability: Naked Guard ({worst_norm_dr}% DR) takes {worst_norm_dmg:,} per normal pre-SA in Phase {worst_norm_phase} (-{heavy_pen:.1f})"
        )

    if (
        ctx is not None
        and ctx.cancels_dodge_any
        and (prof.dodge_chance_percent > 0 or prof.enemy_conditional_dodge > 0)
        and est_sot_def < 160_000
        and pre_hit_dr == 0
        and post_attack_dr < 40
        and not has_pass_guard
        and sim_sa_dmg >= 2_000_000
    ):
        score -= 35.0
        penalty_points.append(
            "Low-DEF Dodge-Reliant Glass Cannon: neutralized dodge exposes <160k DEF to >=2M SA (-35.0)"
        )
    elif (
        ctx is not None
        and ctx.cancels_dodge_any
        and pre_hit_dr < 30
        and post_attack_dr < 40
        and not has_pass_guard
        and dodge_pct >= 50
    ):
        score -= 35.0
        penalty_points.append(
            "Cancels Dodge Exposure: dodge-reliant unit with <30% pre-DR & <40% post-DR (-35.0)"
        )

    def_tier = classify_defensive_tier(
        has_pass_guard=has_pass_guard,
        pre_hit_dr=pre_hit_dr,
        post_attack_dr=post_attack_dr,
        dodge_pct=dodge_pct,
    )
    return score, base_s1, guard_type, def_tier


__all__ = [
    "score_phase_simulation_outcomes",
    "score_slot_and_kit_components",
    "try_card_mechanics",
    "try_multi_form_profiles",
    "try_structured_profile",
]
