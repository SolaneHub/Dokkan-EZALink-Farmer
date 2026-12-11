"""Leader and Friend Leader selection and pair-scoring logic for DokkanConstraintSolver."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from dokkan_scouter.ai.solver.gimmicks import (
    _compress_unit_surplus,
    compute_domain_clash_penalty,
    compute_weakest_link_penalty,
    select_mission_and_flex_subs,
)
from dokkan_scouter.ai.solver.pool import (
    DokkanDBSolverProtocol,
    analyze_leader_mission_coverage,
    compute_leader_type_bonus,
    compute_rotation_synergy_bonus,
    is_leader_slot1_with_pool,
    rank_friend_candidates,
)
from dokkan_scouter.ai.solver.scoring import (
    MIN_LEADER_BOOST_PCT,
    MIN_SLOT1_REQUIRED,
    CandidateEvaluation,
    SolveEvalCache,
    StageContext,
    compute_combined_lead_boost,
    evaluate_card,
    has_sufficient_combined_lead,
)

if TYPE_CHECKING:
    from dokkan_scouter.ai.models.boss_models import BossStage
    from dokkan_scouter.ai.models.card_models import DokkanCard


def leader_meets_mission_constraints(
    leader: DokkanCard,
    eligible: list[DokkanCard],
    mission_batch: Any | None,
) -> bool:
    """Checks whether `leader` + `eligible` sub-pool can satisfy `mission_batch` constraints."""
    if mission_batch is None:
        return True

    req_categories = getattr(mission_batch, "required_categories", [])
    if req_categories:
        all_pool = [leader, *eligible]
        for req_cnt, req_cat in req_categories:
            cat_lower = req_cat.strip().lower()
            matching_cnt = sum(
                1
                for card in all_pool
                if any(c_cat.strip().lower() == cat_lower for c_cat in card.categories)
            )
            if matching_cnt < req_cnt:
                return False

    if (
        getattr(mission_batch, "requires_all_super", False)
        and (1 if leader.is_super else 0) + sum(1 for o in eligible if o.is_super) < 6
    ):
        return False
    if (
        getattr(mission_batch, "requires_all_extreme", False)
        and (1 if leader.is_extreme else 0) + sum(1 for o in eligible if o.is_extreme) < 6
    ):
        return False
    if getattr(mission_batch, "requires_rainbow", False):
        covered_types = {leader.element % 10} | {o.element % 10 for o in eligible}
        if len(covered_types) < 5:
            return False
    return True


def score_leader_friend_pair(
    leader: DokkanCard,
    friend: DokkanCard,
    sub_pool: list[DokkanCard],
    boss_stage: BossStage | None,
    mission_batch: Any | None,
    ctx: StageContext | None,
    eval_cache: SolveEvalCache,
    *,
    include_rotations: bool = True,
) -> tuple[float, list[DokkanCard], list[CandidateEvaluation]] | None:
    """Scores a 7-card roster, returning `(score, chosen_subs, roster_evs)`."""
    bl_l, bf_l, _ = compute_combined_lead_boost(leader, leader, friend, eval_cache=eval_cache)
    bl_f, bf_f, _ = compute_combined_lead_boost(friend, leader, friend, eval_cache=eval_cache)
    if not has_sufficient_combined_lead(bl_l, bf_l) or not has_sufficient_combined_lead(bl_f, bf_f):
        return None

    valid_subs = [
        o
        for o in sub_pool
        if o.id != leader.id
        and has_sufficient_combined_lead(
            *compute_combined_lead_boost(o, leader, friend, eval_cache=eval_cache)[:2]
        )
    ]
    if len(valid_subs) < 5 or not leader_meets_mission_constraints(
        leader, valid_subs, mission_batch
    ):
        return None

    req_cats: list[tuple[int, str]] = (
        list(getattr(mission_batch, "required_categories", None) or [])
        if mission_batch is not None
        else []
    )
    all_strict_cats = bool(req_cats) and all(cnt >= 6 for cnt, _ in req_cats)
    eval_pool = valid_subs
    if all_strict_cats:
        req_cat_names = {cat.strip().lower() for _, cat in req_cats}
        m_subs = [
            o
            for o in valid_subs
            if any(c_cat.strip().lower() in req_cat_names for c_cat in (o.categories or []))
        ]
        if len(m_subs) >= 5:
            eval_pool = m_subs

    all_sub_evs = sorted(
        (
            (
                o,
                evaluate_card(
                    o,
                    leader,
                    boss_stage,
                    selected_team=None,
                    friend_leader=friend,
                    stage_ctx=ctx,
                    eval_cache=eval_cache,
                ),
            )
            for o in eval_pool
        ),
        key=lambda pair: pair[1].score,
        reverse=True,
    )
    sub_evs = (
        select_mission_and_flex_subs(leader, all_sub_evs, req_cats)
        if req_cats and not all_strict_cats
        else all_sub_evs[:5]
    )
    chosen_subs = [o for o, _ in sub_evs]
    roster_7 = [leader, friend, *chosen_subs]
    roster_evs = [
        evaluate_card(
            c,
            leader,
            boss_stage,
            selected_team=roster_7,
            friend_leader=friend,
            stage_ctx=ctx,
            eval_cache=eval_cache,
        )
        for c in roster_7
    ]
    neg_penalty = sum(25.0 for ev in roster_evs[2:] if ev.score < 0)
    synergy_bonus = (
        compute_rotation_synergy_bonus(
            leader, friend, chosen_subs, roster_7, roster_evs, boss_stage, ctx, eval_cache
        )
        if include_rotations and len(chosen_subs) == 5
        else 0.0
    )
    s1_count = sum(1 for ev in roster_evs if ev.base_slot1_viable)
    s1_penalty = 60.0 * max(0, MIN_SLOT1_REQUIRED - s1_count)
    if s1_count == 0 and ctx is not None and ctx.max_boss_sa >= 5_000_000:
        s1_penalty += 80.0
    domain_penalty = compute_domain_clash_penalty(roster_7, leader, friend)
    locks_slots = bool(ctx is not None and any(ps.phase.locks_slots for ps in ctx.phases))
    weakest_link_penalty = compute_weakest_link_penalty(roster_evs, locks_slots=locks_slots)
    compressed_sum = sum(_compress_unit_surplus(ev.score) for ev in roster_evs)
    mirror_bonus = (
        24.0 if (leader.id == friend.id and not getattr(leader, "has_domain", False)) else 0.0
    )
    total = (
        compressed_sum
        - neg_penalty
        - s1_penalty
        + synergy_bonus
        + mirror_bonus
        - domain_penalty
        - weakest_link_penalty
    )
    return total, chosen_subs, roster_evs


def select_best_leader_and_friend(
    unique_pool: list[DokkanCard],
    friend_pool: list[DokkanCard],
    boss_stage: BossStage | None,
    mission_batch: Any | None,
    category_leaders_by_cat: dict[int, dict[int, dict[str, Any]]],
    ctx: StageContext | None,
    eval_cache: SolveEvalCache,
    dokkandb: DokkanDBSolverProtocol | None = None,
) -> tuple[DokkanCard, DokkanCard, float]:
    """Selects the highest-scoring `(leader, friend, score)` pair for the given pools and stage."""
    top_friends = rank_friend_candidates(friend_pool, boss_stage, ctx, eval_cache)
    leader_candidates: list[tuple[DokkanCard, float, list[tuple[DokkanCard, float]]]] = []
    for c in unique_pool:
        if (
            not c.leader_spec
            or not c.leader_spec.main_category_ids
            or c.leader_spec.base_boost_pct < 150.0
            or not c.category_ids
            or not bool(set(c.category_ids) & set(c.leader_spec.main_category_ids))
        ):
            continue
        main_cats = set(c.leader_spec.main_category_ids)
        eligible_pairs: list[tuple[DokkanCard, float]] = []
        for o in unique_pool:
            if o.id == c.id or not o.category_ids or not (set(o.category_ids) & main_cats):
                continue
            boost = compute_combined_lead_boost(o, c, eval_cache=eval_cache)[0]
            if boost >= 150.0:
                eligible_pairs.append((o, boost))
        if len(eligible_pairs) < 5:
            continue
        if not leader_meets_mission_constraints(c, [o for o, _ in eligible_pairs], mission_batch):
            continue
        max_boost = float(c.leader_spec.base_boost_pct + c.leader_spec.extra_boost_pct)
        leader_candidates.append((c, max_boost, eligible_pairs))

    has_mission_reqs = bool(
        mission_batch is not None and getattr(mission_batch, "required_categories", None)
    )
    all_cov_analysis: dict[int, tuple[bool, bool, bool]] = {}
    if has_mission_reqs:
        for c, _, _ in leader_candidates:
            all_cov_analysis[c.id] = analyze_leader_mission_coverage(
                c, mission_batch, category_leaders_by_cat, dokkandb
            )

    tier_ranges: tuple[tuple[float, float], ...] = (
        (200.0, float("inf")),
        (170.0, 200.0),
        (150.0, 170.0),
    )
    for tier_min, tier_max in tier_ranges:
        tier_cands = [item for item in leader_candidates if tier_min <= item[1] < tier_max]
        if not tier_cands:
            continue

        tier_has_spec = has_mission_reqs and any(
            all_cov_analysis[c.id][0] or all_cov_analysis[c.id][1] for c, _, _ in tier_cands
        )
        scored: list[tuple[DokkanCard, float, int]] = []
        for c, max_boost, eligible_pairs in tier_cands:
            count_200 = sum(1 for _, boost in eligible_pairs if boost >= 200.0)
            kit_power = eval_cache.kit_power(c)
            s1_bonus = (
                15.0
                if is_leader_slot1_with_pool(c, eligible_pairs, boss_stage, eval_cache)
                else -15.0
            )
            type_bonus = compute_leader_type_bonus(c, ctx)
            boost_200_bonus = (30.0 if count_200 >= 5 else 0.0) + min(count_200, 300) * 0.1

            mission_bonus = 0.0
            cov_prio = 0
            if has_mission_reqs:
                main_m, extra_m, personal_m = all_cov_analysis[c.id]
                if tier_has_spec:
                    if main_m:
                        cov_prio, mission_bonus = 2, 25.0
                    elif extra_m:
                        cov_prio, mission_bonus = 1, 15.0
                elif personal_m:
                    cov_prio, mission_bonus = 1, 15.0

            leader_eval_adj = 0.0
            if boss_stage is not None and max_boost >= MIN_LEADER_BOOST_PCT:
                leader_ev = evaluate_card(c, c, boss_stage, stage_ctx=ctx, eval_cache=eval_cache)
                leader_eval_adj = (
                    leader_ev.score * 1.5 - 20.0 if leader_ev.score < 0 else leader_ev.score * 0.65
                )

            l_score = (
                max_boost * 0.2
                + kit_power * 0.08
                + s1_bonus
                + type_bonus
                + boost_200_bonus
                + mission_bonus
                + leader_eval_adj
                + min(len(eligible_pairs), 20) * 0.5
            )
            scored.append((c, l_score, cov_prio))

        scored.sort(key=lambda item: item[1], reverse=True)
        cand_map = {c.id: [o for o, _ in eligible_pairs] for c, _, eligible_pairs in tier_cands}
        score_by_id = {c.id: sc for c, sc, _ in scored}
        top_k = scored[:6]
        prelim: list[
            tuple[
                DokkanCard,
                DokkanCard,
                float,
                float,
                list[DokkanCard],
                list[CandidateEvaluation],
            ]
        ] = []
        seen_mirrors: set[int] = set()

        for c, base_l_score, _cov_prio in top_k:
            sub_pool = cand_map.get(c.id, [])
            c_max = (
                float(c.leader_spec.base_boost_pct + c.leader_spec.extra_boost_pct)
                if c.leader_spec
                else 0.0
            )
            if (
                c_max >= MIN_LEADER_BOOST_PCT
                and c.id not in seen_mirrors
                and (
                    m_res := score_leader_friend_pair(
                        c,
                        c,
                        sub_pool,
                        boss_stage,
                        mission_batch,
                        ctx,
                        eval_cache,
                        include_rotations=False,
                    )
                )
            ):
                seen_mirrors.add(c.id)
                prelim.append((c, c, base_l_score, m_res[0], m_res[1], m_res[2]))

            tested_non_mirror = 0
            for f in top_friends:
                if f.id == c.id:
                    continue
                bl_l, bf_l, _ = compute_combined_lead_boost(c, c, f, eval_cache=eval_cache)
                bl_f, bf_f, _ = compute_combined_lead_boost(f, c, f, eval_cache=eval_cache)
                if not (
                    has_sufficient_combined_lead(bl_l, bf_l)
                    and has_sufficient_combined_lead(bl_f, bf_f)
                ):
                    continue
                if p_res := score_leader_friend_pair(
                    c,
                    f,
                    sub_pool,
                    boss_stage,
                    mission_batch,
                    ctx,
                    eval_cache,
                    include_rotations=False,
                ):
                    prelim.append((c, f, base_l_score, p_res[0], p_res[1], p_res[2]))
                    if f.id in cand_map and f.id not in seen_mirrors:
                        seen_mirrors.add(f.id)
                        if fm_res := score_leader_friend_pair(
                            f,
                            f,
                            cand_map[f.id],
                            boss_stage,
                            mission_batch,
                            ctx,
                            eval_cache,
                            include_rotations=False,
                        ):
                            prelim.append(
                                (
                                    f,
                                    f,
                                    score_by_id.get(f.id, base_l_score),
                                    fm_res[0],
                                    fm_res[1],
                                    fm_res[2],
                                )
                            )
                    tested_non_mirror += 1
                    if tested_non_mirror >= 2:
                        break

        prelim.sort(key=lambda it: it[2] * 0.18 + it[3] * 0.22, reverse=True)
        best_pairs: list[tuple[DokkanCard, DokkanCard, float]] = []
        for c, f, base_l_score, base_tot, chosen_subs, roster_evs in prelim[:5]:
            syn = (
                compute_rotation_synergy_bonus(
                    c,
                    f,
                    chosen_subs,
                    [c, f, *chosen_subs],
                    roster_evs,
                    boss_stage,
                    ctx,
                    eval_cache,
                )
                if len(chosen_subs) == 5
                else 0.0
            )
            best_pairs.append((c, f, base_l_score * 0.18 + (base_tot + syn) * 0.22))

        if best_pairs:
            best_pairs.sort(key=lambda item: item[2], reverse=True)
            return best_pairs[0]

    raise ValueError(
        "No valid (leader, friend) pair found meeting >= 340% combined coverage (min >= 150%) with >= 5 eligible sub-units."
    )


__all__ = [
    "leader_meets_mission_constraints",
    "score_leader_friend_pair",
    "select_best_leader_and_friend",
]
