"""Phase-by-phase defensive damage simulation for candidate units."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from dokkan_eza_link_farmer.ai.combat.card_heuristics import resolve_phase_timed_defenses
from dokkan_eza_link_farmer.ai.combat.damage_engine import calculate_damage_taken
from dokkan_eza_link_farmer.ai.combat.defense_profile import resolve_exchange_unlock_turn
from dokkan_eza_link_farmer.ai.solver.gimmicks import (
    PhaseSnapshot,
    StageContext,
    apply_self_orb_changer_credit,
    apply_team_def_multiplier,
    evaluate_form_team_defense,
    get_phase_matchup_and_class,
)

if TYPE_CHECKING:
    from collections.abc import Sequence

    from dokkan_eza_link_farmer.ai.combat.stats_engine import (
        StructuredCardMechanics,
        StructuredDefenseProfile,
    )
    from dokkan_eza_link_farmer.ai.models.card_models import DefenseProfile, DokkanCard


def _resolve_base_defenses(
    card: DokkanCard,
    prof: DefenseProfile,
    ctx: StageContext | None,
    est_sot_def: int,
    base_s1: bool,
    enemy_cond_matched: bool,
    struct_prof: StructuredDefenseProfile | None,
    team_def: dict[str, Any] | None,
) -> tuple[
    int,
    bool,
    int,
    int,
    int,
    bool,
    int,
    int,
    bool,
    float,
    int,
    bool,
    Any,
]:
    """Resolves baseline pre/post-attack defensive stats and best transformation candidate."""
    has_passive_txt = bool((card.passive_skill or "").strip())
    if struct_prof is not None:
        base_pre_hit_dr = round(struct_prof.pre_hit_dr)
        base_pass_guard = bool(struct_prof.pre_hit_guard)
        post_def_val = int(struct_prof.post_attack_def)
        post_dr_val = round(struct_prof.post_attack_dr)
        post_guard_val = bool(struct_prof.post_attack_guard)
        sa_def_raise = float(struct_prof.sa_def_raise_pct)
    else:
        if has_passive_txt:
            base_pre_hit_dr = prof.pre_hit_dr
            base_pass_guard = prof.pre_hit_guard or (
                prof.has_guard and prof.is_guard_unconditional and not prof.has_domain_only_guard
            )
        else:
            bt = (
                card.base_form.passive_tags
                if (card.base_form and card.base_form.passive_tags)
                else None
            )
            base_pre_hit_dr = int(
                prof.pre_hit_dr
                or (bt.permanent_dr_percent or bt.dr_base_percent if bt else 0)
                or prof.max_dr
            )
            base_pass_guard = bool(
                prof.pre_hit_guard
                or (
                    prof.has_guard
                    and prof.is_guard_unconditional
                    and not prof.has_domain_only_guard
                )
                or (bt.has_guard and bt.is_guard_unconditional if bt else False)
            )
        sa_mult = 1.5 if (prof.raises_def_on_sa or prof.has_stacking_def) else 1.0
        post_def_val = int(est_sot_def * sa_mult)
        post_dr_val = max(base_pre_hit_dr, prof.post_attack_dr_percent)
        post_guard_val = base_pass_guard
        sa_def_raise = 50.0 if (prof.raises_def_on_sa or prof.has_stacking_def) else 0.0

    if prof.has_on_hit_guard:
        base_pass_guard = False
    if prof.has_on_hit_dr and prof.pre_hit_dr == 0 and struct_prof is None:
        base_pre_hit_dr = 0
    if prof.has_slot_1_only_guard and not base_s1:
        base_pass_guard = False
    if prof.has_slot_1_only_dr and not base_s1:
        base_pre_hit_dr = 0

    team_dr = int(team_def.get("dr", 0) or 0) if team_def else 0
    team_post_dr = (
        int(
            team_def.get(
                "orb_post_attack_dr" if not base_s1 else "post_attack_dr",
                team_def.get("post_attack_dr", team_dr),
            )
            or 0
        )
        if team_def
        else 0
    )
    team_guard = bool(team_def.get("guard", False)) if team_def else False
    team_dodge = int(team_def.get("dodge", 0) or 0) if team_def else 0
    base_pre_hit_dr = max(base_pre_hit_dr, team_dr)
    post_dr_val = max(post_dr_val, team_post_dr)
    base_pass_guard = base_pass_guard or team_guard
    post_guard_val = post_guard_val or team_guard
    if struct_prof is not None and team_def:
        post_def_val = apply_team_def_multiplier(post_def_val, prof, team_def)
    base_dodge = max(prof.dodge_chance_percent, team_dodge)
    base_pre_hit_dr, base_pass_guard, est_sot_def = apply_self_orb_changer_credit(
        card, prof, base_pre_hit_dr, base_pass_guard, est_sot_def
    )

    pre_hit_dr = base_pre_hit_dr
    has_pass_guard = base_pass_guard
    if struct_prof is not None:
        pre_hit_dr = max(pre_hit_dr, round(struct_prof.pre_hit_dr))
        if struct_prof.pre_hit_guard:
            has_pass_guard = True
    if enemy_cond_matched:
        pre_hit_dr = max(pre_hit_dr, prof.enemy_conditional_dr)
        post_dr_val = max(post_dr_val, prof.enemy_conditional_dr)
        if prof.enemy_conditional_guard:
            has_pass_guard = True
            post_guard_val = True

    best_trans = None
    if (
        ctx is not None
        and card.transformations
        and (ctx.num_phases >= 3 or prof.has_reversible_exchange)
    ):
        best_trans = max(
            card.transformations,
            key=lambda t: (
                (1 if t.passive_tags.has_guard else 0) * 100
                + max(t.passive_tags.permanent_dr_percent, t.passive_tags.dr_base_percent)
            ),
        )
        if (
            not prof.has_reversible_exchange
            and ctx.num_phases >= 3
            and 1 < best_trans.min_turn <= 4
            and base_s1
        ):
            if best_trans.passive_tags.has_guard:
                has_pass_guard = True
            pre_hit_dr = max(pre_hit_dr, best_trans.passive_tags.permanent_dr_percent)

    return (
        base_pre_hit_dr,
        base_pass_guard,
        base_dodge,
        est_sot_def,
        pre_hit_dr,
        has_pass_guard,
        post_def_val,
        post_dr_val,
        post_guard_val,
        sa_def_raise,
        team_post_dr,
        team_guard,
        best_trans,
    )


def _resolve_phase_effective_stats(
    card: DokkanCard,
    prof: DefenseProfile,
    ctx: StageContext,
    p_idx: int,
    ps: PhaseSnapshot,
    final_ps: PhaseSnapshot,
    is_final_present: bool,
    final_matchup: int,
    base_s1: bool,
    base_pre_hit_dr: int,
    base_pass_guard: bool,
    base_dodge: int,
    est_sot_def: int,
    post_def_val: int,
    post_dr_val: int,
    post_guard_val: bool,
    sa_def_raise: float,
    best_trans: Any,
    struct_prof: StructuredDefenseProfile | None,
    form_profiles: dict[int, StructuredDefenseProfile] | None,
    card_mech: StructuredCardMechanics | None,
    selected_team: Sequence[DokkanCard] | None,
) -> tuple[int, int, bool, int, int, int, int, int, bool, bool, float, int, int]:
    """Resolves phase-specific matchup, dodge, and effective pre/post-attack defenses."""
    active_elem, trans_guard, trans_dr = card.element, False, 0
    turn_horizon = (p_idx + 1) * 2 if ctx.num_phases >= 3 else (p_idx * 2 + 1)
    eff_unlock_turn = (
        resolve_exchange_unlock_turn(card, prof, selected_team, ps.phase)
        if prof.has_reversible_exchange and best_trans is not None
        else 99
    )
    rev_active = (
        prof.has_reversible_exchange
        and best_trans is not None
        and (eff_unlock_turn == 1 or turn_horizon >= eff_unlock_turn)
    )
    if (
        best_trans is not None
        and p_idx >= 1
        and 1 < best_trans.min_turn <= 4
        and base_s1
        and not prof.has_reversible_exchange
    ):
        trans_guard = bool(best_trans.passive_tags.has_guard)
        trans_dr = int(best_trans.passive_tags.permanent_dr_percent)
        if best_trans.element:
            active_elem = best_trans.element
            if ps.is_final and is_final_present:
                final_matchup, _ = get_phase_matchup_and_class(
                    active_elem, card.card_class, final_ps.phase
                )

    p_dr, p_guard, p_dodge = resolve_phase_timed_defenses(
        card=card,
        def_mech_or_profile=prof,
        phase=ps.phase,
        p_idx=p_idx,
        num_phases=ctx.num_phases,
        base_dr=max(base_pre_hit_dr, trans_dr),
        base_guard=base_pass_guard or trans_guard,
        base_dodge=base_dodge,
        has_enemy_cond=prof.has_enemy_conditional_defense,
    )
    if struct_prof is not None:
        turn_horizon = (p_idx + 1) * 2
        p_dr = max(p_dr, round(struct_prof.pre_hit_dr))
        if struct_prof.pre_hit_guard:
            p_guard = True
        if struct_prof.temp_dr_turns > 0 and turn_horizon <= struct_prof.temp_dr_turns:
            p_dr = max(p_dr, round(struct_prof.temp_pre_hit_dr))
        if (
            struct_prof.temp_guard_turns > 0
            and turn_horizon <= struct_prof.temp_guard_turns
            and struct_prof.temp_pre_hit_guard
        ):
            p_guard = True
    p_matchup, p_s_vs_e = get_phase_matchup_and_class(active_elem, card.card_class, ps.phase)
    if rev_active and best_trans is not None:
        b_elem = best_trans.element or card.element
        b_pt = best_trans.passive_tags
        b_tdef = (
            evaluate_form_team_defense(best_trans, card, selected_team) if selected_team else {}
        )
        b_uncond_guard = bool(
            b_pt.pre_hit_guard
            or b_pt.is_guard_unconditional
            or (
                b_pt.has_guard
                and not b_pt.has_orb_conditional_guard
                and not b_pt.team_conditional_buffs
            )
        )
        b_guard = p_guard or b_uncond_guard or bool(b_tdef.get("guard", False))
        b_dr = max(
            p_dr,
            int(b_pt.permanent_dr_percent),
            int(b_pt.dr_base_percent),
            int(b_tdef.get("dr", 0) or 0),
        )
        b_dodge = max(p_dodge, int(b_pt.dodge_chance_percent), int(b_tdef.get("dodge", 0) or 0))
        if b_dr == p_dr and not b_guard and best_trans.passive_skill_text and not b_tdef:
            from dokkan_eza_link_farmer.ai.parsers.skill_parser import parse_passive_snapshot

            b_snap = parse_passive_snapshot(best_trans.passive_skill_text)
            b_guard = b_guard or bool(b_snap.pre_hit_guard or b_snap.is_guard_unconditional)
            b_dr = max(b_dr, int(b_snap.permanent_dr))
        b_def = apply_team_def_multiplier(est_sot_def, prof, b_tdef) if b_tdef else est_sot_def
        b_matchup, _ = get_phase_matchup_and_class(b_elem, card.card_class, ps.phase)
        a_sa_est = calculate_damage_taken(
            enemy_atk=ps.sa_atk,
            type_matchup=p_matchup,
            has_passive_guard=p_guard,
            dr_pct=p_dr,
            def_stat=est_sot_def,
            is_super_vs_extreme=bool(p_s_vs_e),
            enemy_def_debuff_pct=ps.sa_lowers_def_pct,
        )
        b_sa_est = calculate_damage_taken(
            enemy_atk=ps.sa_atk,
            type_matchup=b_matchup,
            has_passive_guard=b_guard,
            dr_pct=b_dr,
            def_stat=b_def,
            is_super_vs_extreme=bool(p_s_vs_e),
            enemy_def_debuff_pct=ps.sa_lowers_def_pct,
        )
        eff_b_sa_est = (
            int(b_sa_est * (1.0 - min(0.85, b_dodge / 100.0)))
            if (b_dodge >= 50 and not ps.phase.cancels_dodge)
            else b_sa_est
        )
        if eff_b_sa_est < a_sa_est:
            p_dr, p_guard, p_matchup, p_dodge = b_dr, b_guard, b_matchup, b_dodge
            est_sot_def = max(est_sot_def, b_def)
            if ps.is_final and is_final_present:
                final_matchup = b_matchup

    eff_pre_def = est_sot_def
    eff_post_def = post_def_val
    eff_pre_dr = p_dr
    eff_post_dr = max(p_dr, post_dr_val)
    eff_pre_guard = p_guard
    eff_post_guard = p_guard or post_guard_val
    eff_sa_raise = sa_def_raise

    if form_profiles and p_idx >= 1 and ps.sa_atk > 0:
        phase_turn_est = p_idx * 2 + 1
        giant_tid = (
            card_mech.active.transforms_to_card_id
            if (card_mech and card_mech.active and card_mech.active.is_giant_form)
            else 0
        )
        best_phase_dmg = calculate_damage_taken(
            enemy_atk=ps.sa_atk,
            type_matchup=p_matchup,
            has_passive_guard=eff_pre_guard,
            dr_pct=eff_pre_dr,
            def_stat=eff_pre_def,
            is_super_vs_extreme=p_s_vs_e,
            enemy_def_debuff_pct=ps.sa_lowers_def_pct,
        )
        form_min_turns = {int(t.form_id): int(t.min_turn) for t in card.transformations}
        for fid, fprof in form_profiles.items():
            if fid == int(card.id) or fid == giant_tid or fprof.base_def_55 <= 0:
                continue
            if form_min_turns.get(fid, 4) > phase_turn_est:
                continue
            f_dr = round(fprof.pre_hit_dr)
            f_guard = bool(fprof.pre_hit_guard)
            f_def = int(fprof.pre_attack_def)
            cand_dmg = calculate_damage_taken(
                enemy_atk=ps.sa_atk,
                type_matchup=p_matchup,
                has_passive_guard=f_guard,
                dr_pct=f_dr,
                def_stat=f_def,
                is_super_vs_extreme=p_s_vs_e,
                enemy_def_debuff_pct=ps.sa_lowers_def_pct,
            )
            if cand_dmg < best_phase_dmg:
                best_phase_dmg = cand_dmg
                eff_pre_def = f_def
                eff_post_def = int(fprof.post_attack_def)
                eff_pre_dr = f_dr
                eff_post_dr = max(f_dr, round(fprof.post_attack_dr))
                eff_pre_guard = f_guard
                eff_post_guard = f_guard or bool(fprof.post_attack_guard)
                eff_sa_raise = float(fprof.sa_def_raise_pct)

    return (
        final_matchup,
        p_matchup,
        p_s_vs_e,
        p_dodge,
        eff_pre_def,
        eff_post_def,
        eff_pre_dr,
        eff_post_dr,
        eff_pre_guard,
        eff_post_guard,
        eff_sa_raise,
        trans_dr,
        p_dr,
    )


def _evaluate_single_phase_damage(
    prof: DefenseProfile,
    ctx: StageContext,
    ps: PhaseSnapshot,
    base_s1: bool,
    base_pre_hit_dr: int,
    trans_dr: int,
    team_dr: int,
    team_guard: bool,
    struct_prof: StructuredDefenseProfile | None,
    p_matchup: int,
    p_s_vs_e: bool,
    p_dodge: int,
    eff_pre_def: int,
    eff_post_def: int,
    eff_pre_dr: int,
    eff_post_dr: int,
    eff_pre_guard: bool,
    eff_post_guard: bool,
    eff_sa_raise: float,
) -> tuple[int, int, int, bool, int, bool, int]:
    """Computes SA (pre/post/effective) and normal damage taken for a single boss phase."""
    is_post_sa_slot = (
        not base_s1
        and not ps.phase.has_aoe
        and not ps.phase.locks_slots
        and not ps.phase.sa_guaranteed_slot0
    )
    post_sp_dr = round(struct_prof.post_attack_dr) if struct_prof is not None else 0
    post_sp_guard = bool(struct_prof.post_attack_guard) if struct_prof is not None else False
    has_mut_excl = (prof.is_once_only_dr or prof.has_pre_attack_only_dr) and (
        prof.has_on_hit_guard
        or (struct_prof is not None and not struct_prof.pre_hit_guard and post_sp_guard)
    )
    hit2_dr = max(base_pre_hit_dr, trans_dr, post_sp_dr, prof.post_attack_dr_percent, team_dr)
    if is_post_sa_slot:
        sa_mult = 2.0 if (prof.raises_def_on_sa or prof.has_stacking_def) else 1.0
        eff_def = max(eff_post_def, int(eff_pre_def * sa_mult))
        eff_dr = (
            hit2_dr
            if has_mut_excl
            else max(eff_pre_dr, eff_post_dr, post_sp_dr, prof.post_attack_dr_percent, team_dr)
        )
        eff_guard = eff_pre_guard or eff_post_guard or post_sp_guard or team_guard
    else:
        eff_def, eff_dr, eff_guard = eff_pre_def, eff_pre_dr, eff_pre_guard

    pre_sa_dmg = 0
    p_post_sa_dmg = 0
    p_sa_dmg = 0
    phase_masked_vuln = False
    if ps.sa_atk > 0:
        pre_sa_dmg = calculate_damage_taken(
            enemy_atk=ps.sa_atk,
            type_matchup=p_matchup,
            has_passive_guard=eff_pre_guard,
            dr_pct=eff_pre_dr,
            def_stat=eff_pre_def,
            is_super_vs_extreme=p_s_vs_e,
            enemy_def_debuff_pct=ps.sa_lowers_def_pct,
        )
        p_post_sa_dmg = calculate_damage_taken(
            enemy_atk=ps.sa_atk,
            type_matchup=p_matchup,
            has_passive_guard=eff_post_guard,
            dr_pct=eff_post_dr,
            def_stat=eff_post_def,
            is_super_vs_extreme=p_s_vs_e,
            enemy_def_debuff_pct=ps.sa_lowers_def_pct,
            sa_def_raise_pct=eff_sa_raise,
        )
        if has_mut_excl:
            hit1_def = eff_def if is_post_sa_slot else eff_pre_def
            hit1_dr = (
                eff_pre_dr
                if struct_prof is not None
                else max(eff_pre_dr, min(100, base_pre_hit_dr + prof.pre_attack_dr))
            )
            dmg_hit1 = calculate_damage_taken(
                enemy_atk=ps.sa_atk,
                type_matchup=p_matchup,
                has_passive_guard=eff_pre_guard,
                dr_pct=hit1_dr,
                def_stat=hit1_def,
                is_super_vs_extreme=p_s_vs_e,
                enemy_def_debuff_pct=ps.sa_lowers_def_pct,
            )
            hit2_guard = eff_pre_guard or prof.has_on_hit_guard or post_sp_guard or team_guard
            dmg_hit2 = calculate_damage_taken(
                enemy_atk=ps.sa_atk,
                type_matchup=p_matchup,
                has_passive_guard=hit2_guard,
                dr_pct=hit2_dr,
                def_stat=eff_def,
                is_super_vs_extreme=p_s_vs_e,
                enemy_def_debuff_pct=ps.sa_lowers_def_pct,
                sa_def_raise_pct=eff_sa_raise if is_post_sa_slot else 0.0,
            )
            if dmg_hit1 >= dmg_hit2:
                p_sa_dmg, eff_guard, eff_dr = dmg_hit1, eff_pre_guard, hit1_dr
            else:
                p_sa_dmg, eff_guard, eff_dr = dmg_hit2, hit2_guard, hit2_dr
        elif is_post_sa_slot:
            p_sa_dmg = calculate_damage_taken(
                enemy_atk=ps.sa_atk,
                type_matchup=p_matchup,
                has_passive_guard=eff_guard,
                dr_pct=eff_dr,
                def_stat=eff_def,
                is_super_vs_extreme=p_s_vs_e,
                enemy_def_debuff_pct=ps.sa_lowers_def_pct,
                sa_def_raise_pct=eff_sa_raise,
            )
        else:
            p_sa_dmg = pre_sa_dmg
        if not eff_pre_guard and p_matchup <= 0 and p_sa_dmg >= 1_000_000:
            phase_masked_vuln = True

    p_norm_dmg = -1
    if ctx.max_stage_sa >= 1_800_000 and ps.normal_atk > 0 and eff_pre_dr <= 55 and p_dodge < 70:
        p_norm_dmg = calculate_damage_taken(
            enemy_atk=ps.normal_atk,
            type_matchup=p_matchup,
            has_passive_guard=eff_pre_guard,
            dr_pct=eff_pre_dr,
            def_stat=eff_pre_def,
            is_super_vs_extreme=p_s_vs_e,
        )

    return pre_sa_dmg, p_post_sa_dmg, p_sa_dmg, eff_guard, eff_dr, phase_masked_vuln, p_norm_dmg


def simulate_damage_across_phases(
    card: DokkanCard,
    prof: DefenseProfile,
    ctx: StageContext | None,
    est_sot_def: int,
    base_s1: bool,
    enemy_cond_matched: bool,
    struct_prof: StructuredDefenseProfile | None = None,
    form_profiles: dict[int, StructuredDefenseProfile] | None = None,
    card_mech: StructuredCardMechanics | None = None,
    team_def: dict[str, Any] | None = None,
    selected_team: Sequence[DokkanCard] | None = None,
) -> tuple[
    int,
    int | None,
    int,
    bool,
    int,
    int,
    int,
    int | None,
    int,
    bool,
    int,
    bool,
    int,
    int | None,
    int,
]:
    """Simulates worst-case pre-SA, post-SA, and normal damage taken across all boss phases."""
    (
        base_pre_hit_dr,
        base_pass_guard,
        base_dodge,
        est_sot_def,
        pre_hit_dr,
        has_pass_guard,
        post_def_val,
        post_dr_val,
        post_guard_val,
        sa_def_raise,
        team_post_dr,
        team_guard,
        best_trans,
    ) = _resolve_base_defenses(
        card, prof, ctx, est_sot_def, base_s1, enemy_cond_matched, struct_prof, team_def
    )

    worst_sa_dmg = worst_sa_bench = worst_sa_matchup = worst_norm_dmg = final_matchup = 0
    pre_sa_worst_dmg = 0
    worst_sa_phase: int | None = None
    worst_norm_phase: int | None = None
    worst_post_sa_dmg: int | None = None
    worst_sa_guard, worst_sa_dr, worst_norm_dr = has_pass_guard, pre_hit_dr, pre_hit_dr
    masked_nat_vuln = False

    if ctx is not None:
        final_ps = ctx.phases[-1]
        is_final_present = not final_ps.is_rainbow
        final_matchup, _ = get_phase_matchup_and_class(
            card.element, card.card_class, final_ps.phase
        )
        for p_idx, ps in enumerate(ctx.phases):
            (
                final_matchup,
                p_matchup,
                p_s_vs_e,
                p_dodge,
                eff_pre_def,
                eff_post_def,
                eff_pre_dr,
                eff_post_dr,
                eff_pre_guard,
                eff_post_guard,
                eff_sa_raise,
                trans_dr,
                _p_dr,
            ) = _resolve_phase_effective_stats(
                card,
                prof,
                ctx,
                p_idx,
                ps,
                final_ps,
                is_final_present,
                final_matchup,
                base_s1,
                base_pre_hit_dr,
                base_pass_guard,
                base_dodge,
                est_sot_def,
                post_def_val,
                post_dr_val,
                post_guard_val,
                sa_def_raise,
                best_trans,
                struct_prof,
                form_profiles,
                card_mech,
                selected_team,
            )
            (
                pre_sa_dmg,
                p_post_sa_dmg,
                p_sa_dmg,
                eff_guard,
                eff_dr,
                phase_masked_vuln,
                p_norm_dmg,
            ) = _evaluate_single_phase_damage(
                prof,
                ctx,
                ps,
                base_s1,
                base_pre_hit_dr,
                trans_dr,
                team_post_dr,
                team_guard,
                struct_prof,
                p_matchup,
                p_s_vs_e,
                p_dodge,
                eff_pre_def,
                eff_post_def,
                eff_pre_dr,
                eff_post_dr,
                eff_pre_guard,
                eff_post_guard,
                eff_sa_raise,
            )
            if ps.sa_atk > 0:
                pre_sa_worst_dmg = max(pre_sa_worst_dmg, pre_sa_dmg)
                if phase_masked_vuln:
                    masked_nat_vuln = True
                if worst_sa_phase is None or p_sa_dmg >= worst_sa_dmg:
                    worst_sa_dmg = p_sa_dmg
                    worst_post_sa_dmg = p_post_sa_dmg
                    worst_sa_phase = ps.phase_num
                    worst_sa_bench = ps.sa_atk
                    worst_sa_guard = eff_guard
                    worst_sa_dr = eff_dr
                    worst_sa_matchup = p_matchup
            if p_norm_dmg >= 0 and p_norm_dmg >= worst_norm_dmg:
                worst_norm_dmg = p_norm_dmg
                worst_norm_phase = ps.phase_num
                worst_norm_dr = eff_pre_dr

    return (
        worst_sa_dmg,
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
        worst_post_sa_dmg,
        pre_sa_worst_dmg,
    )
