"""Card tactical heuristics, form timelines, Slot 1 viability, kit evaluation, and leader coverage."""

from __future__ import annotations

import re
from typing import TYPE_CHECKING, Any

from dokkan_scouter.ai.combat.damage_engine import check_type_matchup
from dokkan_scouter.ai.combat.stats_engine import compute_defense_profile
from dokkan_scouter.ai.models.boss_models import TYPE_NAMES
from dokkan_scouter.ai.models.card_models import DefenseProfile
from dokkan_scouter.ai.parsers.passive_parser import (
    calculate_team_conditional_defense,
    get_defense_profile,
)

if TYPE_CHECKING:
    from dokkan_scouter.ai.combat.stats_engine import DokkanDBStatsProtocol
    from dokkan_scouter.ai.models.card_models import DokkanCard


def get_tactical_form_timeline(card: Any) -> list[dict[str, str]]:
    """Builds a chronological summary of Standby, Active/Exchange/Switch, and Transformation states."""
    events: list[dict[str, str]] = []

    if card.standby_skill_name or card.has_standby:
        name = card.standby_skill_name or "Standby Mode"
        cond = (card.standby_skill_condition or "").lower()
        timing = (
            "Turno 4 (HP <= 50%)" if "4" in cond else ("Turno 3+" if "3" in cond else "Turno 4+")
        )
        events.append(
            {
                "type": "Standby Mode",
                "name": name,
                "timing": timing,
                "condition": card.standby_skill_condition,
                "effect": card.standby_skill_effect or "Enters Standby Mode",
            }
        )

    if card.active_skill_name or card.has_active_skill:
        name = card.active_skill_name or "Active Skill"
        name_lower = name.lower()
        eff_lower = (card.active_skill_effect or "").lower()
        cond_lower = (card.active_skill_condition or "").lower()

        if "switch" in name_lower or "switch" in eff_lower:
            prof_rev = get_defense_profile(card)
            t_str = (
                f"Turno {prof_rev.exchange_unlock_turn}+"
                if prof_rev.exchange_unlock_turn
                else "Turno 1+ (Ogni Turno)"
            )
            event_type, timing = "Scambio Reversibile (Switch)", t_str
        elif "exchange" in name_lower or "exchange" in eff_lower:
            event_type = "Scambio (Exchange)"
            timing = (
                "Turno 3"
                if "3" in cond_lower
                else ("Turno 4+" if "4" in cond_lower else "Turno 3+")
            )
        elif (
            "fusion" in name_lower
            or "fusion" in eff_lower
            or "potara" in eff_lower
            or "potara" in name_lower
        ):
            event_type = "Fusione (Potara / Fusion)"
            timing = "Turno 5+" if "5" in cond_lower else "Turno 4+"
        else:
            event_type = "Abilità Attiva (Active)"
            timing = (
                "Turno 5+"
                if "5" in cond_lower
                else ("Turno 4+" if "4" in cond_lower else "Attivabile")
            )
        events.append(
            {
                "type": event_type,
                "name": name,
                "timing": timing,
                "condition": card.active_skill_condition,
                "effect": card.active_skill_effect,
            }
        )

    for form in card.transformations or ():
        turn = form.min_turn if form.min_turn > 1 else 4
        events.append(
            {
                "type": "Trasformazione",
                "name": form.form_name or f"Form {form.form_index}",
                "timing": f"Fase Finale (Turno {turn}+)",
                "condition": f"A partire dal Turno {turn}",
                "effect": form.passive_skill_text,
            }
        )

    return events


def get_effective_potential_percent(card: Any) -> int:
    """Returns effective Hidden Potential %, using 55% baseline when OCR fell back to 0/None on UR/LR."""
    if getattr(card, "is_rainbow", False):
        return 100
    raw_pot = getattr(card, "potential_percent", None)
    if raw_pot is not None and int(raw_pot) > 0:
        return int(raw_pot)
    try:
        rarity = int(getattr(card, "rarity", 4) or 0)
    except (ValueError, TypeError):
        rarity = 0
    return 55 if rarity >= 4 else 0


def resolve_phase_timed_defenses(
    card: Any,
    def_mech_or_profile: DefenseProfile | dict[str, Any] | None,
    phase: Any,
    p_idx: int,
    num_phases: int,
    base_dr: int,
    base_guard: bool,
    base_dodge: int,
    has_enemy_cond: bool,
    enemy_cond_phase_ok: bool | None = None,
) -> tuple[int, bool, int]:
    """Returns `(phase_dr, phase_guard, phase_dodge)` accounting for turn limits and enemy conditions."""
    turn_horizon = (p_idx + 1) * 2 if num_phases >= 3 else (p_idx * 2 + 1)
    phase_dr = base_dr
    phase_guard = base_guard
    cancels_dodge = bool(getattr(phase, "cancels_dodge", False))
    phase_dodge = 0 if cancels_dodge else base_dodge

    if isinstance(def_mech_or_profile, DefenseProfile):
        prof = def_mech_or_profile
        dr_limit = prof.dr_turns_limit
        is_dr_perm = prof.is_dr_permanent
        max_dr = prof.max_dr
        perm_dr = prof.permanent_dr
        is_once_dr = prof.is_once_only_dr
        has_on_hit_def = prof.has_on_hit_defense
        has_on_hit_dr = prof.has_on_hit_dr
        has_pre_atk_only_dr = prof.has_pre_attack_only_dr
        guard_limit = prof.guard_turns_limit
        is_guard_perm = prof.is_guard_permanent
        cond_dr_val = prof.enemy_conditional_dr
        cond_guard_val = prof.enemy_conditional_guard
        cond_dodge_val = prof.enemy_conditional_dodge
    elif isinstance(def_mech_or_profile, dict):
        d = def_mech_or_profile
        prof = get_defense_profile(card)
        dr_limit = d.get("dr_turns_limit") or prof.dr_turns_limit
        is_dr_perm = bool(d.get("is_dr_permanent", False))
        max_dr = int(d.get("max_dr", 0) or prof.max_dr)
        perm_dr = int(d.get("permanent_dr", 0) or 0)
        is_once_dr = bool(d.get("is_once_only_dr", False))
        has_on_hit_def = prof.has_on_hit_defense
        has_on_hit_dr = bool(d.get("has_on_hit_dr", False))
        has_pre_atk_only_dr = prof.has_pre_attack_only_dr
        guard_limit = d.get("guard_turns_limit") or prof.guard_turns_limit
        is_guard_perm = bool(d.get("is_guard_permanent", False))
        cond_dr_val = int(prof.enemy_conditional_dr or d.get("enemy_conditional_dr", 0))
        cond_guard_val = bool(
            prof.enemy_conditional_guard or d.get("enemy_conditional_guard", False)
        )
        cond_dodge_val = int(prof.enemy_conditional_dodge or d.get("enemy_conditional_dodge", 0))
    else:
        prof = get_defense_profile(card)
        dr_limit = prof.dr_turns_limit
        is_dr_perm = prof.is_dr_permanent
        max_dr = prof.max_dr
        perm_dr = prof.permanent_dr
        is_once_dr = prof.is_once_only_dr
        has_on_hit_def = prof.has_on_hit_defense
        has_on_hit_dr = prof.has_on_hit_dr
        has_pre_atk_only_dr = prof.has_pre_attack_only_dr
        guard_limit = prof.guard_turns_limit
        is_guard_perm = prof.is_guard_permanent
        cond_dr_val = prof.enemy_conditional_dr
        cond_guard_val = prof.enemy_conditional_guard
        cond_dodge_val = prof.enemy_conditional_dodge

    if (
        not is_dr_perm
        and dr_limit is not None
        and not is_once_dr
        and not has_on_hit_def
        and not has_on_hit_dr
        and not has_pre_atk_only_dr
    ):
        if int(dr_limit) >= turn_horizon:
            phase_dr = max(phase_dr, max_dr)
        elif num_phases >= 2 and int(dr_limit) < turn_horizon:
            phase_dr = perm_dr

    if (
        phase_guard
        and not is_guard_perm
        and guard_limit is not None
        and int(guard_limit) < turn_horizon
    ):
        phase_guard = False

    if has_enemy_cond:
        matches_phase = (
            enemy_cond_phase_ok
            if enemy_cond_phase_ok is not None
            else (
                card.check_enemy_conditions_match_phase(phase)
                if hasattr(card, "check_enemy_conditions_match_phase")
                else False
            )
        )
        if matches_phase:
            phase_dr = max(phase_dr, cond_dr_val)
            if cond_guard_val:
                phase_guard = True
            if not cancels_dodge and cond_dodge_val > 0:
                phase_dodge = max(phase_dodge, cond_dodge_val)

    return phase_dr, phase_guard, phase_dodge


def _survives_phase_requirements(
    prof: DefenseProfile,
    p_dr: int,
    p_guard: bool,
    p_dodge: int,
    phase_sa: int,
    max_boss_sa: int,
    slot1_exclusive: bool,
    is_orb_dependent: bool,
    team_bypass: bool,
    team_def: dict[str, Any],
) -> bool:
    team_shield_active = team_bypass and (
        (bool(team_def.get("guard")) and p_dr >= 30) or p_dr >= 75
    )
    has_unshielded_hit_gate = not team_shield_active and (
        (prof.is_once_only_dr and not (p_guard and prof.permanent_dr >= 30))
        or prof.has_on_hit_guard
        or prof.has_on_hit_dr
    )
    has_on_hit_fragility = (
        not team_shield_active and prof.has_on_hit_defense and not (slot1_exclusive and p_dr >= 30)
    )

    if max_boss_sa >= 1_800_000 or phase_sa >= 1_800_000:
        if p_dodge >= 100 and not is_orb_dependent:
            return True
        if not p_guard and p_dr >= 75:
            eff_sa = max(phase_sa, max_boss_sa)
            return p_dr >= 88 if eff_sa >= 4_500_000 else True
        if not p_guard or has_unshielded_hit_gate or has_on_hit_fragility:
            return False
        return bool(
            p_dr >= 30
            or p_dodge >= 50
            or (
                prof.has_revive
                and prof.guard_turns_limit is None
                and not prof.has_domain_only_guard
                and max(phase_sa, max_boss_sa) < 3_500_000
            )
        )

    if p_dr >= 60 or p_dodge >= 70:
        return True
    if p_guard:
        return not (has_unshielded_hit_gate or has_on_hit_fragility)
    return bool(slot1_exclusive and p_dr >= 30)


def is_slot1_viable(
    card: Any,
    boss_stage: Any = None,
    team: list[Any] | None = None,
    *,
    team_def_override: dict[str, Any] | None = None,
) -> bool:
    """Determines whether a card can anchor Slot 1 safely before attacking in Base Form."""
    if getattr(card, "is_tank_override", None) is not None:
        return bool(card.is_tank_override)

    prof = get_defense_profile(card)
    team_def: dict[str, Any] = (
        team_def_override
        if team_def_override is not None
        else (calculate_team_conditional_defense(card, team) if team else {})
    )
    team_bypass = bool(team_def.get("bypasses_orb_requirement", False))

    phases = list(getattr(boss_stage, "phases", None) or ()) if boss_stage else []
    cancels_dodge = any(getattr(p, "cancels_dodge", False) for p in phases)
    is_long_event = bool(
        boss_stage and (len(phases) >= 3 or getattr(boss_stage, "is_multi_battle", False))
    )

    if prof.has_enemy_conditional_defense:
        if not boss_stage:
            return False
        all_match, _ = card.check_enemy_conditions_match_all_phases(boss_stage)
        if not all_match:
            return False

    if (
        prof.has_on_hit_guard
        and not prof.pre_hit_guard
        and not (team_bypass and team_def.get("guard"))
    ):
        return False

    if (
        prof.has_slot_2_3_guard
        and not prof.pre_hit_guard
        and not prof.is_guard_unconditional
        and not (team_bypass and team_def.get("guard"))
    ):
        return False

    has_guard = False
    if (
        prof.pre_hit_guard
        or (prof.is_guard_unconditional and prof.has_guard)
        or (
            prof.has_guard
            and not prof.has_domain_only_guard
            and prof.guard_turns_limit is None
            and prof.has_revive
        )
        or (team_bypass and bool(team_def.get("guard")))
    ) or (
        not (getattr(card, "passive_skill", "") or "")
        and card.base_form is not None
        and card.base_form.passive_tags is not None
        and card.base_form.passive_tags.has_guard
        and not card.base_form.passive_tags.has_on_hit_defense
    ):
        has_guard = True

    if prof.has_rng_guard_clause or prof.has_disables_enemy_guard_only:
        has_guard = False
    if (
        is_long_event
        and prof.guard_turns_limit
        and prof.guard_turns_limit <= 6
        and not prof.is_guard_permanent
    ):
        has_guard = False

    if (
        not (getattr(card, "passive_skill", "") or "")
        and card.base_form
        and card.base_form.passive_tags
    ):
        dr = (
            card.base_form.passive_tags.permanent_dr_percent
            or card.base_form.passive_tags.dr_base_percent
        )
    else:
        dr = prof.pre_hit_dr
    if team_def.get("dr", 0) > dr and team_def.get("dr", 0) > 0:
        dr = max(dr, int(team_def["dr"]))
    if prof.has_normal_only_dr_clause:
        dr = 0
    if is_long_event and prof.dr_turns_limit and prof.dr_turns_limit <= 6 and dr < 50:
        dr = 0

    has_passive_txt = bool((getattr(card, "passive_skill", "") or "").strip())
    dodge = (
        0
        if cancels_dodge
        else max(
            prof.base_dodge if has_passive_txt else prof.dodge_chance_percent,
            int(team_def.get("dodge", 0)),
        )
    )

    has_slot1_trigger = prof.has_slot1_def_text_clause or prof.has_slot_1_buff
    has_slot1_def = prof.has_slot1_guard_text or prof.slot_1_dr > 0
    slot1_exclusive = bool(
        has_slot1_trigger
        and not prof.is_once_only_dr
        and not prof.has_on_hit_dr
        and not prof.has_on_hit_guard
        and has_slot1_def
    )
    if slot1_exclusive:
        if prof.slot_1_dr > 0:
            dr = max(dr, prof.slot_1_dr)
        if not cancels_dodge and prof.slot_1_dodge > 0:
            dodge = max(dodge, min(100, dodge + prof.slot_1_dodge))

    if prof.has_enemy_conditional_defense:
        dr = max(dr, prof.enemy_conditional_dr)
        if prof.enemy_conditional_guard:
            has_guard = True
        if prof.enemy_conditional_dodge > 0 and not cancels_dodge:
            dodge = max(dodge, prof.enemy_conditional_dodge)

    max_boss_sa = max(
        (
            max(
                getattr(p, "peak_sa_damage", 0) or 0,
                getattr(p, "estimated_sa_damage", 0) or (getattr(p, "atk", 0) * 3),
            )
            for p in phases
        ),
        default=0,
    )
    slot1_has_guard = has_guard or (slot1_exclusive and prof.has_slot_1_only_guard)

    if (prof.has_pre_attack_only_dr or prof.pre_attack_ki_req is not None) and not slot1_has_guard:
        return False

    is_orb_dependent = prof.has_orb_conditional_defense
    base_uncond_dodge = (
        0
        if cancels_dodge
        else max(prof.base_dodge if has_passive_txt else dodge, int(team_def.get("dodge", 0)))
    )
    effective_s1_dodge = base_uncond_dodge if (is_orb_dependent and not team_bypass) else dodge

    if (
        is_orb_dependent
        and not team_bypass
        and max_boss_sa >= 1_500_000
        and not (slot1_has_guard and (dr >= 30 or base_uncond_dodge >= 50))
        and dr < 75
        and effective_s1_dodge < 100
    ):
        return False

    if effective_s1_dodge >= 100:
        return True

    if phases:
        num_p = len(phases)
        for p_idx, phase in enumerate(phases):
            p_dr, p_guard, p_dodge = resolve_phase_timed_defenses(
                card=card,
                def_mech_or_profile=prof,
                phase=phase,
                p_idx=p_idx,
                num_phases=num_p,
                base_dr=dr,
                base_guard=slot1_has_guard,
                base_dodge=dodge,
                has_enemy_cond=prof.has_enemy_conditional_defense,
            )
            if team_bypass and team_def.get("dr", 0) > p_dr:
                p_dr = max(p_dr, int(team_def["dr"]))
            if team_bypass and bool(team_def.get("guard")):
                p_guard = True
            phase_sa = max(
                getattr(phase, "peak_sa_damage", 0) or 0,
                getattr(phase, "estimated_sa_damage", 0) or (getattr(phase, "atk", 0) * 3),
            )
            if not _survives_phase_requirements(
                prof,
                p_dr,
                p_guard,
                p_dodge,
                phase_sa,
                max_boss_sa,
                slot1_exclusive,
                is_orb_dependent,
                team_bypass,
                team_def,
            ):
                return False
        return True

    return _survives_phase_requirements(
        prof,
        dr,
        slot1_has_guard,
        dodge,
        max_boss_sa,
        max_boss_sa,
        slot1_exclusive,
        is_orb_dependent,
        team_bypass,
        team_def,
    )


def evaluate_kit_power(
    card: Any,
    conservative_potential_baseline: bool = False,
) -> tuple[float, dict[str, Any]]:
    """Computes kit power score and diagnostic breakdown from precomputed DefenseProfile."""
    prof = get_defense_profile(card)
    def_score = 0.0
    breakdown: dict[str, Any] = {}

    has_guard = prof.has_guard
    dr_pct = prof.max_dr
    dodge_chance = prof.dodge_chance_percent
    is_guaranteed_dodge = dodge_chance >= 100

    if has_guard:
        def_score += 15.0
        breakdown["guard"] = 15.0
    if dr_pct >= 50:
        def_score += 16.0
        breakdown["dr"] = f"{dr_pct}% (+16.0)"
    elif dr_pct >= 30 or prof.max_dr > 0:
        def_score += 12.0
        breakdown["dr"] = f"{dr_pct or 'present'}% (+12.0)"

    if prof.has_stacking_def:
        def_score += 12.0
        breakdown["stack_def"] = 12.0

    if prof.has_dodge or dodge_chance > 0:
        for threshold, pts, lbl in (
            (100, 16.0, "100% Guaranteed (+16.0)"),
            (70, 12.0, "70% Great Chance (+12.0)"),
            (50, 9.0, "50% High Chance (+9.0)"),
            (30, 6.0, "30% Medium Chance (+6.0)"),
        ):
            if dodge_chance >= threshold or (threshold == 100 and is_guaranteed_dodge):
                def_score += pts
                breakdown["dodge_tier"] = lbl
                break
        else:
            def_score += 4.0
            breakdown["dodge_tier"] = f"{dodge_chance}% Tier (+4.0)"

    if is_slot1_viable(card):
        def_score += 10.0
        breakdown["slot1_tank"] = 10.0

    if prof.is_guard_permanent and prof.is_guard_unconditional and prof.permanent_dr >= 30:
        def_score += 35.0
        breakdown["composite_god_tank_guard_dr"] = 35.0
    elif has_guard and dr_pct >= 30:
        def_score += 18.0
        breakdown["composite_conditional_guard_dr"] = 18.0

    if prof.permanent_dr >= 70:
        def_score += 30.0
        breakdown["composite_heavy_dr_70"] = 30.0
    elif dr_pct >= 70:
        def_score += 20.0
        breakdown["composite_timed_heavy_dr"] = 20.0

    if (prof.has_dodge or dodge_chance > 0) and (dodge_chance >= 70 or is_guaranteed_dodge):
        if prof.is_dodge_permanent:
            def_score += 28.0
            breakdown["composite_great_or_guaranteed_dodge"] = 28.0
        else:
            def_score += 16.0
            breakdown["composite_timed_dodge"] = 16.0

    mech_score = 0.0
    m = prof.mechanics
    for enabled, pts, key in (
        (prof.has_revive, 10.0, "revive"),
        (prof.has_standby, 8.0, "standby"),
        (prof.has_target_taunt, 10.0, "taunt"),
        (prof.has_domain, 6.0, "domain"),
        (m.has_scouter, 6.0, "scouter"),
        (m.has_ally_cover, 6.0, "ally_cover"),
        (m.has_sa_nullify or m.has_ki_blast_absorb, 6.0, "sa_nullify"),
        (m.has_survive_ko, 5.0, "survive_ko"),
        (m.has_action_break, 4.0, "action_break"),
        (m.has_giant_form, 4.0, "giant_form"),
    ):
        if enabled:
            mech_score += pts
            breakdown[key] = pts

    util_score = 0.0
    if prof.has_support:
        util_score += 8.0
        breakdown["support"] = 8.0
    if m.ally_support_dr_pct > 0:
        dr_sup_pts = min(8.0, m.ally_support_dr_pct * 0.5)
        util_score += dr_sup_pts
        breakdown["ally_dr_support"] = dr_sup_pts
    if m.ally_support_turns >= 2 and (m.ally_support_def_pct >= 30 or m.ally_support_atk_pct >= 30):
        util_score += 4.0
        breakdown["multi_turn_support"] = 4.0
    if prof.has_orb_changing:
        util_score += 6.0
        breakdown["orb_changing"] = 6.0
    if m.has_heal and m.heal_hp_pct > 0:
        heal_pts = min(5.0, max(2.0, m.heal_hp_pct * 0.1))
        util_score += heal_pts
        breakdown["heal"] = heal_pts
    if m.has_guaranteed_hit or m.cancels_enemy_evasion:
        util_score += 3.0
        breakdown["guaranteed_hit"] = 3.0

    atk_score = 0.0
    for enabled, pts, key in (
        (prof.has_additionals_or_crit, 6.0, "additionals_crit"),
        (prof.has_stacking_atk, 4.0, "stack_atk"),
        (prof.has_active_skill, 4.0, "active_skill"),
        (m.has_counter, 6.0, "counter"),
        (m.is_effective_all_types, 3.0, "effective_all_types"),
    ):
        if enabled:
            atk_score += pts
            breakdown[key] = pts
    if m.additional_sa_count >= 1:
        add_sa_pts = min(6.0, m.additional_sa_count * 3.0)
        atk_score += add_sa_pts
        breakdown["additional_sa"] = add_sa_pts

    tier_score = 0.0
    if getattr(card, "is_lr", False):
        tier_score += 5.0
        breakdown["lr"] = 5.0
    if getattr(card, "has_eza", False):
        tier_score += 4.0
        breakdown["eza"] = 4.0

    is_rainbow = bool(getattr(card, "is_rainbow", False))
    pot_pct = (
        get_effective_potential_percent(card)
        if conservative_potential_baseline
        else getattr(card, "potential_percent", 100 if is_rainbow else 0)
    )
    if is_rainbow or pot_pct > 0:
        pot_bonus = (pot_pct / 100.0) * 4.0 if pot_pct > 0 else (4.0 if is_rainbow else 0.0)
        tier_score += pot_bonus
        if is_rainbow:
            breakdown["rainbow"] = 4.0
        elif pot_bonus > 0:
            breakdown["potential"] = round(pot_bonus, 2)

    return def_score + mech_score + util_score + atk_score + tier_score, breakdown


def evaluate_leader_spec_coverage(
    card: Any,
    spec: Any,
    allow_sub_elements: bool = True,
) -> tuple[bool, float, str]:
    """Evaluates LeaderSkillSpec coverage supporting per-branch base boosts and extra exclusions."""
    my_cats = set(card.category_ids)
    main_cats = set(spec.main_category_ids)
    extra_cats = set(spec.extra_category_ids)
    shared_main = my_cats & main_cats

    if shared_main:
        has_extra = bool(my_cats & extra_cats)
        cat_base_map: dict[int, float] = dict(getattr(spec, "category_base_boosts", None) or {})
        extra_main_allow = set(getattr(spec, "extra_eligible_main_category_ids", None) or [])

        if cat_base_map or extra_main_allow:
            best_total, best_base, best_extra = 0.0, float(spec.base_boost_pct), 0.0
            for cid in shared_main:
                c_base = float(cat_base_map.get(cid, spec.base_boost_pct) or spec.base_boost_pct)
                can_extra = (not extra_main_allow) or (cid in extra_main_allow)
                c_extra = (
                    float(spec.extra_boost_pct)
                    if (can_extra and has_extra and spec.extra_boost_pct > 0)
                    else 0.0
                )
                if c_base + c_extra > best_total:
                    best_total, best_base, best_extra = c_base + c_extra, c_base, c_extra
            if best_extra > 0:
                label = "200%" if int(best_total) == 200 else f"{int(best_total)}%"
                return True, best_total, f"{label} ({best_base}+{best_extra}%) Leader Spec Match"
            return True, best_base, f"{best_base}% Leader Spec Match"

        if has_extra and spec.extra_boost_pct > 0:
            total_pct = float(spec.base_boost_pct + spec.extra_boost_pct)
            label = "200%" if int(total_pct) == 200 else f"{int(total_pct)}%"
            return (
                True,
                total_pct,
                f"{label} ({spec.base_boost_pct}+{spec.extra_boost_pct}%) Leader Spec Match",
            )
        return True, float(spec.base_boost_pct), f"{spec.base_boost_pct}% Leader Spec Match"

    if (
        allow_sub_elements
        and spec.sub_elements_classes
        and (
            card.element in spec.sub_elements_classes
            or (card.element % 10) in spec.sub_elements_classes
        )
    ):
        boost = (
            float(spec.sub_boost_pct)
            if spec.sub_boost_pct > 0
            else (float(spec.base_boost_pct) if not spec.main_category_ids else 90.0)
        )
        return True, boost, f"{int(boost)}% Sub-Element/Class Leader Spec Match"

    return False, 0.0, "No matching main category or sub-element on Leader Skill"


def is_covered_by_leader(card: Any, leader: Any) -> tuple[bool, float, str]:
    """Determines if `card` falls under `leader`'s Leader Skill and returns `(covered, boost_pct, desc)`."""
    if leader.leader_spec and (
        leader.leader_spec.main_category_ids
        or leader.leader_spec.extra_category_ids
        or leader.leader_spec.sub_elements_classes
    ):
        return evaluate_leader_spec_coverage(card, leader.leader_spec, allow_sub_elements=True)

    lead_text = (leader.leader_skill or "").strip()
    if not lead_text:
        return False, 0.0, "No leader skill"

    lead_lower = lead_text.lower()
    parts = re.split(r"plus an (?:additional|extra)", lead_text, flags=re.IGNORECASE)
    base_part = parts[0]
    extra_part = (
        re.sub(r"\([^)]*\bexcluded\b[^)]*\)", "", parts[1], flags=re.IGNORECASE)
        if len(parts) > 1
        else ""
    )

    matched_base_cat = next((c for c in card.categories if c.lower() in base_part.lower()), None)
    if matched_base_cat:
        matched_extra_cat = next(
            (c for c in card.categories if c.lower() in extra_part.lower()), None
        )
        if "200%" in base_part:
            return True, 200.0, f"Flat 200% on '{matched_base_cat}'"
        if matched_extra_cat:
            extra_pct = 50.0 if "50%" in extra_part else 30.0
            total_pct = 170.0 + extra_pct
            return (
                True,
                total_pct,
                f"170%+{int(extra_pct)}% ({int(total_pct)}%) on '{matched_base_cat}' & '{matched_extra_cat}'",
            )
        for pct_tok, pct_val in (("170%", 170.0), ("150%", 150.0), ("130%", 130.0)):
            if pct_tok in base_part:
                return True, pct_val, f"{int(pct_val)}% on '{matched_base_cat}'"
        return True, 120.0, f"Category lead on '{matched_base_cat}'"

    is_super = 10 <= card.element < 20
    is_extreme = card.element >= 20
    if "all types" in lead_lower:
        pct = 150.0 if "150%" in lead_lower else (130.0 if "130%" in lead_lower else 100.0)
        return True, pct, "All Types Leader"
    if ("super class" in lead_lower or "super type" in lead_lower) and is_super:
        pct = 150.0 if "150%" in lead_lower else (130.0 if "130%" in lead_lower else 120.0)
        return True, pct, "Super Class Leader"
    if ("extreme class" in lead_lower or "extreme type" in lead_lower) and is_extreme:
        pct = 150.0 if "150%" in lead_lower else (130.0 if "130%" in lead_lower else 120.0)
        return True, pct, "Extreme Class Leader"

    card_type_name = TYPE_NAMES.get(card.element % 10, "").lower()
    if card_type_name and f"{card_type_name} type" in lead_lower:
        pct = 130.0 if "130%" in lead_lower else (120.0 if "120%" in lead_lower else 100.0)
        return True, pct, f"Mono-{card_type_name.upper()} Type Leader"

    return False, 0.0, "No matching category or type on Leader Skill"


def compute_combined_lead_boost(
    card: DokkanCard,
    leader: DokkanCard,
    friend_leader: DokkanCard | None = None,
    *,
    eval_cache: Any = None,
) -> tuple[float, float, float]:
    """Return (boost_L, boost_F, avg_lead_pct) for a card under (leader, friend_leader)."""
    eff_friend = friend_leader if friend_leader is not None else leader
    if eval_cache is not None:
        l_key = (id(card), id(leader))
        boost_l_cached = eval_cache.lead_boost_by_pair.get(l_key)
        if boost_l_cached is None:
            c_cats = set(card.category_ids or [])
            l_main: set[int] = (
                set(leader.leader_spec.main_category_ids) if leader.leader_spec else set()
            )
            if c_cats & l_main:
                cov_l, pct_l, _ = is_covered_by_leader(card, leader)
                boost_l_cached = float(pct_l) if cov_l else 0.0
            else:
                boost_l_cached = 0.0
            eval_cache.lead_boost_by_pair[l_key] = boost_l_cached
        boost_l = boost_l_cached
        if eff_friend is leader:
            boost_f = boost_l
        else:
            f_key = (id(card), id(eff_friend))
            boost_f_cached = eval_cache.lead_boost_by_pair.get(f_key)
            if boost_f_cached is None:
                c_cats = set(card.category_ids or [])
                f_main: set[int] = (
                    set(eff_friend.leader_spec.main_category_ids)
                    if eff_friend.leader_spec
                    else set()
                )
                if c_cats & f_main:
                    cov_f, pct_f, _ = is_covered_by_leader(card, eff_friend)
                    boost_f_cached = float(pct_f) if cov_f else 0.0
                else:
                    boost_f_cached = 0.0
                eval_cache.lead_boost_by_pair[f_key] = boost_f_cached
            boost_f = boost_f_cached
        return boost_l, boost_f, (boost_l + boost_f) / 2.0

    c_cats = set(card.category_ids or [])
    l_main = set(leader.leader_spec.main_category_ids) if leader.leader_spec else set()
    cov_l, pct_l, _ = is_covered_by_leader(card, leader)
    boost_l = float(pct_l) if (cov_l and (c_cats & l_main)) else 0.0
    if eff_friend is leader:
        boost_f = boost_l
    else:
        f_main = set(eff_friend.leader_spec.main_category_ids) if eff_friend.leader_spec else set()
        cov_f, pct_f, _ = is_covered_by_leader(card, eff_friend)
        boost_f = float(pct_f) if (cov_f and (c_cats & f_main)) else 0.0
    return boost_l, boost_f, (boost_l + boost_f) / 2.0


def estimate_sot_defense(
    card: DokkanCard,
    lead_pct: float = 170.0,
    def_mech: dict[str, Any] | None = None,
    prof: DefenseProfile | None = None,
    *,
    stats_client: DokkanDBStatsProtocol | None = None,
) -> int:
    """Estimates Start-of-Turn (pre-SA) DEF from rarity, EZA/SEZA, HiPo %, lead %, and SOT DEF%."""
    raw_def = int(card.defense or 0)
    if raw_def >= 50_000:
        return raw_def

    if def_mech is None and stats_client is not None:
        cid = int(getattr(card, "id", 0) or 0)
        if cid > 0:
            try:
                struct_prof = compute_defense_profile(
                    cid, lead_pct=lead_pct, client=stats_client, cache_only=True
                )
            except (OSError, ValueError, TypeError, KeyError, AttributeError):
                struct_prof = None
            if (
                struct_prof is not None
                and struct_prof.base_def_55 > 0
                and struct_prof.pre_attack_def > 0
            ):
                return int(struct_prof.pre_attack_def)

    if raw_def > 0:
        base_def = raw_def
    else:
        eff_pot = get_effective_potential_percent(card)
        is_lr = card.rarity >= 5
        is_eza = bool(card.is_eza or card.has_eza)
        is_seza = bool(card.is_seza)
        if is_lr:
            raw_base = 12_200 if is_seza else (11_800 if is_eza else 11_300)
            hipo_def = (
                int((eff_pot / 55.0) * 2_000)
                if eff_pot <= 55
                else int(2_000 + ((eff_pot - 55.0) / 45.0) * 2_800)
            )
        else:
            raw_base = 9_000 if is_seza else (8_200 if is_eza else 7_200)
            hipo_def = (
                int((eff_pot / 55.0) * 1_800)
                if eff_pot <= 55
                else int(1_800 + ((eff_pot - 55.0) / 45.0) * 2_200)
            )
        base_def = raw_base + hipo_def

    profile = prof if prof is not None else get_defense_profile(card)
    lead_mult = 1.0 + 2.0 * (max(float(lead_pct), 0.0) / 100.0)
    sot_pct = float(def_mech.get("sot_def_pct", 0) or 0) if def_mech else float(profile.sot_def_pct)
    if sot_pct <= 0:
        has_on_hit = bool(
            profile.has_on_hit_defense
            or profile.has_on_hit_def
            or (def_mech is not None and def_mech.get("has_on_hit_def", False))
        )
        sot_pct = 60.0 if has_on_hit else 120.0

    return int(base_def * lead_mult * (1.0 + sot_pct / 100.0))


def get_phase_matchup_and_class(
    unit_elem: int,
    unit_class: str,
    phase: Any,
) -> tuple[int, bool]:
    """Returns `(worst_type_matchup, is_super_vs_extreme)` for a given boss phase."""
    if getattr(phase, "is_rainbow", False):
        return 0, True

    u_cls = (unit_class or "").lower()
    if not u_cls:
        u_cls = "extreme" if unit_elem >= 20 else ("super" if 10 <= unit_elem < 20 else "")

    bosses: list[Any] = list(getattr(phase, "bosses", None) or [])
    if getattr(phase, "is_multi_enemy", False) and bosses:
        worst_pair: tuple[int, bool] | None = None
        for b in bosses:
            b_elem = int(getattr(b, "element", 0) or getattr(phase, "element", 0) or 0)
            m = check_type_matchup(unit_elem, b_elem)
            b_cls = (getattr(b, "card_class", "") or "").lower()
            if not b_cls:
                b_cls = "extreme" if b_elem >= 20 else ("super" if 10 <= b_elem < 20 else "")
            s_vs_e = (u_cls != b_cls) if (u_cls and b_cls) else True
            cand = (m, s_vs_e)
            if (
                worst_pair is None
                or cand[0] < worst_pair[0]
                or (cand[0] == worst_pair[0] and cand[1] and not worst_pair[1])
            ):
                worst_pair = cand
        if worst_pair is not None:
            return worst_pair

    p_elem = int(
        getattr(phase, "element", 0) or (getattr(bosses[0], "element", 0) if bosses else 0) or 0
    )
    b_cls = (getattr(bosses[0], "card_class", "") or "").lower() if bosses else ""
    if not b_cls:
        b_cls = "extreme" if p_elem >= 20 else ("super" if 10 <= p_elem < 20 else "")
    is_s_vs_e = (u_cls != b_cls) if (u_cls and b_cls) else True
    return check_type_matchup(unit_elem, p_elem), is_s_vs_e


__all__ = [
    "compute_combined_lead_boost",
    "estimate_sot_defense",
    "evaluate_kit_power",
    "evaluate_leader_spec_coverage",
    "get_effective_potential_percent",
    "get_phase_matchup_and_class",
    "get_tactical_form_timeline",
    "is_covered_by_leader",
    "is_slot1_viable",
    "resolve_phase_timed_defenses",
]
