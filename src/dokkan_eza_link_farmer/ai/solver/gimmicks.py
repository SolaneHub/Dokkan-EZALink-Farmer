"""Stage precomputation, per-solve evaluation cache, and boss gimmick scoring."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, cast

from dokkan_eza_link_farmer.ai.combat.card_heuristics import (
    evaluate_kit_power,
    is_slot1_viable,
)
from dokkan_eza_link_farmer.ai.combat.damage_engine import check_type_matchup
from dokkan_eza_link_farmer.ai.combat.defense_profile import resolve_exchange_unlock_turn
from dokkan_eza_link_farmer.ai.parsers.card_mechanics_parser import score_structured_mechanics
from dokkan_eza_link_farmer.ai.parsers.passive_parser import (
    calculate_team_conditional_defense,
    get_defense_profile,
)
from dokkan_eza_link_farmer.ai.solver.mechanics_scoring import (
    score_generalized_mechanics,
)

if TYPE_CHECKING:
    from dokkan_eza_link_farmer.ai.models.boss_models import BossStage
    from dokkan_eza_link_farmer.ai.models.card_models import DefenseProfile, DokkanCard


def get_base_form_name(card: DokkanCard) -> str:
    """Extracts and normalizes the base form name (form_index: 0) for same-name checks."""
    name = card.base_form.form_name if card.base_form and card.base_form.form_name else card.name
    cleaned = name.strip().lower()
    if cleaned.endswith(" (base)"):
        cleaned = cleaned[:-7].strip()
    return cleaned


@dataclass(frozen=True, slots=True)
class PhaseSnapshot:
    """Precomputed boss phase metadata avoiding repeated reflection in evaluation loops."""

    phase: Any
    phase_num: int
    is_final: bool
    is_rainbow: bool
    is_multi_enemy: bool
    element: int
    element_name: str
    sa_atk: int
    normal_atk: int
    dr_threshold: int
    enemies: tuple[tuple[str, int, str], ...]
    base_sa_atk: int = 0
    base_normal_atk: int = 0
    sa_lowers_def_pct: int = 0
    sa_guaranteed_slot0: bool = False
    sa_seals: bool = False
    fixed_turn_damage: int = 0
    damage_negation_threshold: int = 0


@dataclass(frozen=True, slots=True)
class StageContext:
    """Immutable stage-level metadata built once per solve() or boss evaluation."""

    boss_stage: Any
    phases: tuple[PhaseSnapshot, ...]
    num_phases: int
    is_multi_battle: bool
    total_battles: int
    is_long_event: bool
    cancels_dodge_any: bool
    has_aoe_any: bool
    locks_slots_any: bool
    has_multi_enemy: bool
    has_debuffable_multi_phase: bool
    has_rainbow_phase: bool
    max_boss_sa: int
    max_stage_sa: int
    is_high_difficulty_stage: bool


@dataclass(slots=True)
class SolveEvalCache:
    """Per-solve cache keyed by Python object identity `id(card)` to skip duplicate work."""

    base_name_by_id: dict[int, str] = field(default_factory=dict[int, str])
    links_set_by_id: dict[int, set[str]] = field(default_factory=dict[int, set[str]])
    kit_power_by_id: dict[int, float] = field(default_factory=dict[int, float])
    s1_base_by_id: dict[int, bool] = field(default_factory=dict[int, bool])
    gimmicks_by_id: dict[int, tuple[float, list[str], list[str]]] = field(
        default_factory=dict[int, tuple[float, list[str], list[str]]]
    )
    enemy_cond_by_id: dict[int, tuple[bool, list[int]]] = field(
        default_factory=dict[int, tuple[bool, list[int]]]
    )
    sot_def_by_key: dict[tuple[int, float], int] = field(
        default_factory=dict[tuple[int, float], int]
    )
    phase_sim_by_key: dict[tuple[int, float], tuple[Any, ...]] = field(
        default_factory=dict[tuple[int, float], tuple[Any, ...]]
    )
    lead_boost_by_pair: dict[tuple[int, int], float] = field(
        default_factory=dict[tuple[int, int], float]
    )
    base_eval_by_lead: dict[tuple[int, float, str], Any] = field(
        default_factory=dict[tuple[int, float, str], Any]
    )
    base_eval_by_pair: dict[tuple[int, int, float], Any] = field(
        default_factory=dict[tuple[int, int, float], Any]
    )

    def base_name(self, card: DokkanCard) -> str:
        cid = id(card)
        res = self.base_name_by_id.get(cid)
        if res is None:
            res = get_base_form_name(card)
            self.base_name_by_id[cid] = res
        return res

    def links_set(self, card: DokkanCard) -> set[str]:
        cid = id(card)
        res = self.links_set_by_id.get(cid)
        if res is None:
            res = set(card.links)
            self.links_set_by_id[cid] = res
        return res

    def kit_power(self, card: DokkanCard) -> float:
        cid = id(card)
        res = self.kit_power_by_id.get(cid)
        if res is None:
            res, _ = evaluate_kit_power(card, conservative_potential_baseline=True)
            self.kit_power_by_id[cid] = res
        return res

    def base_slot1(self, card: DokkanCard, boss_stage: Any) -> bool:
        cid = id(card)
        res = self.s1_base_by_id.get(cid)
        if res is None:
            res = is_slot1_viable(card, boss_stage)
            self.s1_base_by_id[cid] = res
        return res


def build_stage_context(boss_stage: Any | None) -> StageContext | None:
    """Precomputes per-phase attributes once so scoring loops avoid reflection and inner scans."""
    if not boss_stage or not getattr(boss_stage, "phases", None):
        return None

    raw_phases = list(boss_stage.phases)
    num_phases = len(raw_phases)
    is_multi_battle = bool(getattr(boss_stage, "is_multi_battle", False))
    total_battles = int(getattr(boss_stage, "total_battles", 1) or 1)
    diff = getattr(boss_stage, "difficulty", 0)
    is_high_diff = (isinstance(diff, (int, float)) and diff >= 8) or (
        isinstance(diff, str) and any(tok in diff.lower() for tok in ("super", "z-hard", "extreme"))
    )

    max_boss_sa = max(
        (
            (
                getattr(p, "peak_sa_damage", 0)
                or getattr(p, "estimated_sa_damage", 0)
                or (getattr(p, "atk", 0) * 3)
            )
            for p in raw_phases
        ),
        default=0,
    )
    max_stage_sa = 2_500_000 if (max_boss_sa == 0 and is_high_diff) else max_boss_sa

    snaps: list[PhaseSnapshot] = []
    for p_idx, p in enumerate(raw_phases):
        is_final = p_idx == num_phases - 1
        p_base_sa = getattr(p, "estimated_sa_damage", 0) or (getattr(p, "atk", 0) * 3)
        p_sa = getattr(p, "peak_sa_damage", 0) or p_base_sa
        if p_sa <= 0 and is_final and is_high_diff:
            p_sa = 2_500_000
            p_base_sa = 2_500_000
        p_base_norm = getattr(p, "atk", 0) or (
            int(p_base_sa / 3) if max_stage_sa >= 1_800_000 else 0
        )
        p_norm = getattr(p, "peak_atk", 0) or p_base_norm
        bosses: list[Any] = list(getattr(p, "bosses", None) or [])
        is_multi_enemy = bool(getattr(p, "is_multi_enemy", False) and bosses)
        enemies: list[tuple[str, int, str]] = []
        if is_multi_enemy:
            for b in bosses:
                b_elem = int(getattr(b, "element", 0) or 0)
                b_name = getattr(b, "name", "Enemy")
                b_type = getattr(b, "type_name", "") or str(b_elem)
                enemies.append((b_name, b_elem, b_type))
        else:
            p_elem = int(getattr(p, "element", 0) or 0)
            p_ename = getattr(p, "element_name", "") or str(p_elem)
            enemies.append((p_ename, p_elem, p_ename))

        snaps.append(
            PhaseSnapshot(
                phase=p,
                phase_num=int(getattr(p, "phase_index", p_idx + 1)),
                is_final=is_final,
                is_rainbow=bool(getattr(p, "is_rainbow", False)),
                is_multi_enemy=is_multi_enemy,
                element=int(getattr(p, "element", 0) or 0),
                element_name=str(getattr(p, "element_name", "") or ""),
                sa_atk=int(p_sa),
                normal_atk=int(p_norm),
                dr_threshold=50 if is_multi_enemy else 60,
                enemies=tuple(enemies),
                base_sa_atk=int(p_base_sa),
                base_normal_atk=int(p_base_norm),
                sa_lowers_def_pct=int(getattr(p, "sa_lowers_def_pct", 0) or 0),
                sa_guaranteed_slot0=bool(getattr(p, "sa_guaranteed_slot0", False)),
                sa_seals=bool(getattr(p, "sa_seals", False)),
                fixed_turn_damage=int(getattr(p, "fixed_turn_damage", 0) or 0),
                damage_negation_threshold=int(getattr(p, "damage_negation_threshold", 0) or 0),
            )
        )

    return StageContext(
        boss_stage=boss_stage,
        phases=tuple(snaps),
        num_phases=num_phases,
        is_multi_battle=is_multi_battle,
        total_battles=total_battles,
        is_long_event=num_phases >= 3 or is_multi_battle,
        cancels_dodge_any=any(bool(getattr(p, "cancels_dodge", False)) for p in raw_phases),
        has_aoe_any=any(bool(getattr(p, "has_aoe", False)) for p in raw_phases),
        locks_slots_any=any(bool(getattr(p, "locks_slots", False)) for p in raw_phases),
        has_multi_enemy=any(
            s.is_multi_enemy or getattr(s.phase, "is_multi_enemy", False) for s in snaps
        ),
        has_debuffable_multi_phase=any(
            bool(getattr(p, "is_multi_enemy", False))
            and not bool(getattr(p, "nullifies_atk_down", False))
            for p in raw_phases
        ),
        has_rainbow_phase=any(s.is_rainbow for s in snaps),
        max_boss_sa=max_boss_sa,
        max_stage_sa=max_stage_sa,
        is_high_difficulty_stage=is_high_diff,
    )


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


def resolve_enemy_cond(
    card: DokkanCard,
    prof: DefenseProfile,
    ctx: StageContext,
    eval_cache: SolveEvalCache | None,
) -> tuple[bool, int, bool, list[int]]:
    has_enemy_cond = prof.has_enemy_conditional_defense
    if not has_enemy_cond:
        return False, 0, False, []
    cached = eval_cache.enemy_cond_by_id.get(id(card)) if eval_cache is not None else None
    if cached is not None:
        matched, failing = cached
    else:
        matched, failing = card.check_enemy_conditions_match_all_phases(ctx.boss_stage)
        if eval_cache is not None:
            eval_cache.enemy_cond_by_id[id(card)] = (matched, failing)
    cond_dr = prof.enemy_conditional_dr if matched else 0
    cond_guard = prof.enemy_conditional_guard if matched else False
    return matched, cond_dr, cond_guard, failing


def _score_phase_matchups(
    card: DokkanCard,
    prof: DefenseProfile,
    ctx: StageContext,
    card_dr: int,
    card_has_guard: bool,
    counters: list[str],
    penalties: list[str],
) -> float:
    delta = 0.0
    for idx, ps in enumerate(ctx.phases):
        if ps.is_rainbow:
            continue
        has_phase1_guard = (
            idx == 0
            and prof.has_guard
            and prof.guard_turns_limit is not None
            and prof.guard_turns_limit >= 3
            and not prof.has_on_hit_guard
            and not prof.has_slot_2_3_guard
        )
        is_mitigated = card_has_guard or has_phase1_guard or (card_dr >= ps.dr_threshold)
        phase_disadv_applied = phase_adv_applied = False
        for enemy_name, enemy_elem, enemy_type in ps.enemies:
            matchup = check_type_matchup(card.element, enemy_elem)
            if matchup < 0 and not phase_disadv_applied:
                if is_mitigated:
                    if ps.is_final:
                        delta -= 5.0
                        counters.append(
                            f"Type Disadvantage against Final Phase mitigated by Guard/DR ({card_dr}%)"
                            if card_dr >= ps.dr_threshold and not card_has_guard
                            else "Type Disadvantage against Final Phase mitigated by Guard/DR"
                        )
                    else:
                        counters.append(
                            "Type Disadvantage in Phase 1 mitigated by early-turn Guard"
                            if has_phase1_guard and not card_has_guard
                            else f"Type Disadvantage in Phase {ps.phase_num} mitigated by Guard/DR"
                        )
                elif ps.is_final:
                    delta -= 25.0
                    penalties.append(
                        f"Severe Type Disadvantage against Boss Final Phase ({ps.element_name})"
                    )
                else:
                    delta -= 15.0
                    penalties.append(
                        f"Type Disadvantage in Phase {ps.phase_num} (vs {enemy_name} [{enemy_type}]) without Guard/DR"
                    )
                phase_disadv_applied = True
            elif matchup > 0 and not phase_adv_applied:
                if ps.is_final:
                    delta += 5.0
                    counters.append(
                        f"Type Advantage against Boss Final Phase ({ps.element_name}) (+5.0)"
                    )
                else:
                    delta += 3.0
                    counters.append(
                        f"Type Advantage in Phase {ps.phase_num} ({ps.element_name or enemy_type}) (+3.0)"
                    )
                phase_adv_applied = True
    return delta


def evaluate_boss_gimmicks(
    card: DokkanCard,
    boss_stage: BossStage | None,
    *,
    stage_ctx: StageContext | None = None,
    eval_cache: SolveEvalCache | None = None,
) -> tuple[float, list[str], list[str]]:
    """Evaluates boss phase gimmicks and calculates score modifiers and tactical points."""
    if eval_cache is not None and id(card) in eval_cache.gimmicks_by_id:
        cached_d, cached_c, cached_p = eval_cache.gimmicks_by_id[id(card)]
        return cached_d, list(cached_c), list(cached_p)

    ctx = stage_ctx if stage_ctx is not None else build_stage_context(boss_stage)
    if ctx is None:
        return 0.0, [], []

    prof = get_defense_profile(card)
    has_passive_txt = bool((card.passive_skill or "").strip())
    has_enemy_cond = prof.has_enemy_conditional_defense
    enemy_cond_matched, cond_dr, cond_guard, failing_phases = resolve_enemy_cond(
        card, prof, ctx, eval_cache
    )

    delta = 0.0
    counters: list[str] = []
    penalties: list[str] = []

    card_dr = max(
        prof.permanent_dr if (ctx.is_long_event or has_enemy_cond) else prof.max_dr, cond_dr
    )
    if (
        not has_passive_txt
        and card.base_form
        and card.base_form.passive_tags
        and (not ctx.is_long_event or card.base_form.passive_tags.is_dr_permanent)
        and card.base_form.passive_tags.dr_base_percent > card_dr
    ):
        card_dr = card.base_form.passive_tags.dr_base_percent

    card_has_guard = (
        ((prof.is_guard_permanent and prof.is_guard_unconditional) or cond_guard)
        if ctx.is_long_event
        else (
            (prof.has_guard and not prof.has_domain_only_guard and not has_enemy_cond)
            or cond_guard
            or (
                not has_passive_txt
                and card.base_form is not None
                and card.base_form.passive_tags.has_guard
            )
        )
    )

    delta += _score_phase_matchups(card, prof, ctx, card_dr, card_has_guard, counters, penalties)

    if ctx.cancels_dodge_any and (
        prof.dodge_chance_percent > 0 or prof.has_dodge or prof.enemy_conditional_dodge > 0
    ):
        effective_dodge = (
            prof.dodge_chance_percent
            if prof.dodge_chance_percent > 0
            else (prof.enemy_conditional_dodge if prof.enemy_conditional_dodge > 0 else 30)
        )
        penalties.append(f"Dodge ({effective_dodge}%) neutralized by Boss (Cancels Dodge)")

    if ctx.is_multi_battle:
        is_intro_only = (
            prof.guard_turns_limit is not None
            and prof.guard_turns_limit <= 6
            and not prof.is_guard_permanent
        )
        is_slot1_only = prof.has_slot_1_only_guard
        has_guard_reliable = (
            (prof.has_guard and not is_intro_only and not is_slot1_only)
            or (prof.is_guard_permanent and prof.is_guard_unconditional and not is_slot1_only)
            or bool(
                card.base_form
                and card.base_form.passive_tags
                and card.base_form.passive_tags.has_guard
                and card.base_form.passive_tags.is_guard_permanent
                and not card.base_form.passive_tags.has_slot_1_only_guard
            )
        )
        dr_any = max(
            prof.permanent_dr,
            card.base_form.passive_tags.permanent_dr_percent
            if card.base_form and card.base_form.passive_tags
            else (prof.max_dr if not prof.dr_turns_limit or prof.dr_turns_limit > 6 else 0),
        )
        if has_guard_reliable or dr_any >= 45:
            delta += 15.0
            counters.append(
                f"Multi-Battle Reliability: Immediate Turn-1 Guard/DR ({dr_any}%) protects unit across all {ctx.total_battles} separate battles (+15.0)"
            )
        elif prof.has_stacking_def:
            delta -= 20.0
            penalties.append(
                f"Stacking Reset Vulnerability: Stage has {ctx.total_battles} separate battles. DEF stacks reset to 0 at each battle start, exposing unit to Turn 1 fatal attacks (-20.0)"
            )

    if ctx.is_long_event:
        has_trans_bridge = any(
            getattr(form, "min_turn", 99) <= (prof.dr_turns_limit or 0) + 1
            for form in (card.transformations or ())
        )
        if (
            prof.dr_turns_limit is not None
            and prof.dr_turns_limit <= 6
            and prof.permanent_dr == 0
            and not has_trans_bridge
        ):
            delta -= 25.0
            penalties.append(
                f"Defensive Expiration: DR ({prof.max_dr}%) expires after {prof.dr_turns_limit} turn(s), leaving unit vulnerable in late game (-25.0)"
            )
        elif prof.dr_turns_limit is not None and prof.dr_turns_limit <= 6 and has_trans_bridge:
            delta += 15.0
            counters.append(
                f"Seamless Transformation Bridge: Intro DR ({prof.max_dr}%) protects unit until Turn {card.transformations[0].min_turn}+ transformation (+15.0)"
            )
        if (
            prof.guard_turns_limit is not None
            and prof.guard_turns_limit <= 6
            and not prof.is_guard_permanent
            and not has_trans_bridge
        ):
            delta -= 25.0
            penalties.append(
                f"Guard Expiration: Guard expires after {prof.guard_turns_limit} turn(s) / intro animation, leaving unit unprotected against late-game bosses (-25.0)"
            )

    if ctx.has_aoe_any:
        effective_aoe_dr = max(prof.permanent_dr, cond_dr) if has_enemy_cond else prof.max_dr
        has_sot_def = (
            (prof.has_guard and not prof.has_domain_only_guard and not has_enemy_cond)
            or cond_guard
            or effective_aoe_dr >= 40
        )
        if not has_sot_def:
            delta -= 22.0
            penalties.append(
                "AoE Vulnerability: lacks start-of-turn Guard/DR against pre-attack Super/AoE"
            )
        else:
            delta += 15.0
            counters.append("Start-of-turn Guard/DR mitigates Boss AoE attacks")

    if ctx.locks_slots_any:
        is_slot1 = (
            eval_cache.base_slot1(card, ctx.boss_stage)
            if eval_cache is not None
            else is_slot1_viable(card, ctx.boss_stage)
        )
        if is_slot1:
            delta += 15.0
            counters.append(
                "Slot locking immunity: unit is Slot 1 viable even if locked into position 1"
            )
        elif not card_has_guard and card_dr < 40:
            delta -= 35.0 if (ctx.is_long_event or ctx.max_boss_sa >= 1_800_000) else 15.0
            penalties.append(
                "Slot Lock Vulnerability: squishy unit lacks defensive kit if locked into Slot 1"
            )
        elif not card_has_guard and card_dr < 60:
            delta -= 15.0
            penalties.append(
                "Slot Lock Vulnerability: moderate defensive gap if locked into Slot 1 without permanent guard"
            )

    if ctx.has_multi_enemy and prof.has_aoe:
        delta += 25.0
        counters.append(
            "AoE Specialist: Attacks all enemies simultaneously, highly effective in multi-target stage phases (+25.0)"
        )
    if ctx.has_debuffable_multi_phase and prof.lowers_enemy_atk:
        delta += 15.0
        counters.append(
            "Debuff Specialist: Lowers enemy ATK in multi-enemy phase lacking ATK debuff immunity (+15.0)"
        )

    if ctx.has_rainbow_phase:
        is_omni_guard = (prof.is_guard_unconditional and not prof.has_slot_1_only_guard) or (
            card.base_form is not None
            and card.base_form.passive_tags.is_guard_unconditional
            and not card.base_form.passive_tags.has_slot_1_only_guard
        )
        has_high_dr = prof.max_dr >= 50 or (
            card.base_form is not None and card.base_form.passive_tags.dr_base_percent >= 50
        )
        if is_omni_guard or has_high_dr:
            delta += 15.0
            counters.append(
                "Omni-Guard/High-DR: Neutralizes all 5 enemy typings in multi-target Rainbow phase (+15.0)"
            )
        else:
            delta -= 15.0
            penalties.append(
                "Rainbow Phase Vulnerability: lacks unconditional Guard or high DR (>= 50%) against diverse enemy typings (-15.0)"
            )

    if has_enemy_cond:
        req_desc = ", ".join([*prof.enemy_conditional_categories, *prof.enemy_conditional_classes])
        if not enemy_cond_matched:
            penalty_amount = 35.0 * len(failing_phases)
            delta -= penalty_amount
            failing_str = ", ".join(str(p) for p in failing_phases)
            penalties.append(
                f"Conditional Defense Inactive: requires enemy ({req_desc}) missing in Phase(s) {failing_str}. Card loses DR/Guard/Dodge and is extremely vulnerable to oneshots (-{penalty_amount:.1f})"
            )
        else:
            delta += 20.0
            counters.append(
                f"Enemy Condition Satisfied: ({req_desc}) present across all phases, granting full conditional defense (+20.0)"
            )

    gen_delta, gen_counters, gen_penalties = score_generalized_mechanics(prof, ctx)
    delta += gen_delta
    counters.extend(gen_counters)
    penalties.extend(gen_penalties)

    if eval_cache is not None:
        eval_cache.gimmicks_by_id[id(card)] = (delta, list(counters), list(penalties))
    return delta, counters, penalties


def _compress_unit_surplus(score: float) -> float:
    """Compresses positive surplus above +40 so overkill tanks cannot mask lethal floaters."""
    return score if score <= 40.0 else 40.0 + (score - 40.0) * 0.35


def compute_weakest_link_penalty(roster_evs: Any, *, locks_slots: bool = False) -> float:
    """Penalizes lethal wipe liabilities and weakest-link floor across a 7-card roster."""
    if not roster_evs:
        return 0.0
    lock_add = 10.0 if locks_slots else 0.0
    penalty = 0.0
    for ev in roster_evs:
        dmg = ev.estimated_damage_taken or 0
        if ev.score < -45.0 or dmg >= 2_500_000:
            penalty += 45.0 + lock_add
        elif ev.score < -20.0 or dmg >= 2_000_000:
            penalty += 25.0 + lock_add
    min_score = min(ev.score for ev in roster_evs)
    if min_score < -25.0:
        penalty += abs(min_score + 25.0) * 0.75
    return penalty


def compute_domain_clash_penalty(
    roster: Any,
    leader: DokkanCard,
    friend: DokkanCard,
) -> float:
    """Computes team-level penalty for 2+ Domain units (3-turn Domain Lock conflict)."""
    domain_count = sum(1 for c in roster if get_defense_profile(c).has_domain)
    if domain_count < 2:
        return 0.0
    if leader.id == friend.id and get_defense_profile(leader).has_domain:
        has_domain_trans = bool(
            getattr(leader, "transformations", None)
            or "domain" in (getattr(leader, "active_skill_effect", "") or "").lower()
        )
        base_mirror = 55.0 if has_domain_trans else 40.0
        return base_mirror + 25.0 * max(0, domain_count - 2)
    return 25.0 * (domain_count - 1)


def apply_self_orb_changer_credit(
    card: Any,
    prof: Any,
    base_pre_hit_dr: int,
    base_pass_guard: bool,
    est_sot_def: int,
) -> tuple[int, bool, int]:
    """Credits orb-conditional DR/Guard/DEF for units that generate their own Ki Spheres."""
    if not (
        prof.has_orb_conditional_defense
        and (prof.has_orb_changing or prof.has_rainbow_orb_changing)
    ):
        return base_pre_hit_dr, base_pass_guard, est_sot_def
    ps_low = (getattr(card, "passive_skill", "") or "").lower()
    is_full_board = "changes ki spheres: all to" in ps_low or "changes all ki spheres" in ps_low
    if prof.max_dr > base_pre_hit_dr:
        orb_dr = (
            prof.max_dr
            if is_full_board
            else min(prof.max_dr, max(base_pre_hit_dr + 25, round(prof.max_dr * 0.75)))
        )
        base_pre_hit_dr = max(base_pre_hit_dr, orb_dr)
    if prof.has_guard and not prof.has_domain_only_guard and not prof.has_on_hit_guard:
        base_pass_guard = True
    return base_pre_hit_dr, base_pass_guard, int(est_sot_def * (1.5 if is_full_board else 1.25))


def classify_defensive_tier(
    *, has_pass_guard: bool, pre_hit_dr: int, post_attack_dr: int, dodge_pct: int
) -> str:
    """Returns a human-readable defensive tier label for a candidate card."""
    if has_pass_guard and pre_hit_dr >= 30:
        return f"God Tank (Passive Guard + {pre_hit_dr}% DR)"
    if pre_hit_dr >= 50:
        return f"Heavy DR Tank ({pre_hit_dr}% DR)"
    if has_pass_guard:
        return "Naked Guard Tank (Guard without DR)"
    if post_attack_dr >= 50:
        return f"Post-SA DR Tank ({post_attack_dr}% post-SA DR)"
    if dodge_pct >= 70:
        return f"High Dodge Specialist ({dodge_pct}%)"
    return "Standard / Offensive Unit"


def select_mission_and_flex_subs(
    leader: Any,
    all_sub_evs: list[tuple[Any, Any]],
    req_cats: list[tuple[int, str]],
) -> list[tuple[Any, Any]]:
    """Selects required partial-count mission subs first, then fills remaining slots with best flex subs."""
    picked: list[tuple[Any, Any]] = []
    picked_ids: set[int] = set()
    for req_cnt, cat_name in req_cats:
        cl = cat_name.strip().lower()
        have = int(any(c.strip().lower() == cl for c in cast("list[str]", leader.categories or [])))
        have += sum(
            1
            for o, _ in picked
            if any(c.strip().lower() == cl for c in cast("list[str]", o.categories or []))
        )
        for pair in all_sub_evs:
            if have >= req_cnt or len(picked) >= 5:
                break
            if pair[0].id not in picked_ids and any(
                c.strip().lower() == cl for c in cast("list[str]", pair[0].categories or [])
            ):
                picked.append(pair)
                picked_ids.add(pair[0].id)
                have += 1
    for pair in all_sub_evs:
        if len(picked) >= 5:
            break
        if pair[0].id not in picked_ids:
            picked.append(pair)
            picked_ids.add(pair[0].id)
    return picked[:5]


def score_card_structured_mechanics(
    card: DokkanCard,
    prof: Any,
    lead_cls: str,
    selected_team: list[DokkanCard] | None,
    card_mech: Any,
    form_profiles: dict[int, Any],
    ctx: StageContext | None,
    counter_points: list[str],
    penalty_points: list[str],
    mech_lookup: Any,
) -> float:
    """Scores structured active/domain/standby/finish/unit-SA/EX-SA mechanics when available."""
    unit_sas = card.unit_super_attacks or (card_mech.unit_super_attacks if card_mech else ())
    ex_sa = card.ex_super_attack or (card_mech.ex_super_attack if card_mech else None)
    if card_mech is None and not unit_sas and ex_sa is None:
        return 0.0
    has_act = bool((card.active_skill_name or card.active_skill_effect or "").strip())
    has_stb = bool((card.standby_skill_name or card.standby_skill_effect or "").strip())
    has_dom = bool(prof.has_domain or has_act)
    has_dom_conflict = bool(
        has_dom
        and card_mech is not None
        and card_mech.domain is not None
        and selected_team
        and any(
            m.id != card.id and (m.has_domain or ((mm := mech_lookup(m)) and mm.domain is not None))
            for m in selected_team
        )
    )
    st_obj = card_mech.standby if (card_mech and has_stb) else None
    st_prof = form_profiles.get(st_obj.standby_form_id) if st_obj else None
    m_delta, m_counters, m_penalties = score_structured_mechanics(
        active=card_mech.active if (card_mech and has_act) else None,
        domain=card_mech.domain if (card_mech and has_dom) else None,
        standby=st_obj,
        leader_class=lead_cls,
        standby_dr=st_prof.pre_hit_dr if st_prof is not None else 0.0,
        standby_guard=st_prof.pre_hit_guard if st_prof is not None else False,
        has_team_domain_conflict=has_dom_conflict,
        unit_super_attacks=unit_sas,
        ex_super_attack=ex_sa,
        self_card=card,
        selected_team=selected_team,
        base_stacks_def=bool(prof.has_stacking_def),
        has_multi_enemy_phase=bool(ctx and any(ps.is_multi_enemy for ps in ctx.phases)),
    )
    counter_points.extend(m_counters)
    penalty_points.extend(m_penalties)
    return m_delta


@dataclass(frozen=True, slots=True)
class _FormTeamProxy:
    """Lightweight duck-typed card proxy for evaluating a sub-form's team-conditional passive."""

    id: int
    element: int
    categories: tuple[str, ...]
    passive_skill: str
    super_attack: str = ""
    active_skill_effect: str = ""


def evaluate_form_team_defense(
    form: Any,
    base_card: Any,
    selected_team: Any,
) -> dict[str, Any]:
    """Evaluates calculate_team_conditional_defense for a transformed/exchange CardForm."""
    p_txt = str(getattr(form, "passive_skill_text", "") or "").strip()
    if not p_txt or not selected_team:
        return {}
    proxy = _FormTeamProxy(
        id=int(getattr(form, "form_id", 0) or getattr(base_card, "id", 0) or 0),
        element=int(getattr(form, "element", 0) or getattr(base_card, "element", 0) or 0),
        categories=tuple(getattr(base_card, "categories", None) or ()),
        passive_skill=p_txt,
        super_attack=str(getattr(form, "super_attack_text", "") or ""),
    )
    return calculate_team_conditional_defense(proxy, list(selected_team))


def apply_team_def_multiplier(base_def: int, prof: Any, team_def: dict[str, Any] | None) -> int:
    """Applies active team-conditional DEF% bonuses (on-receive multiplicative + SOT additive) to DEF."""
    if not team_def or base_def <= 0:
        return base_def
    total_bonus = int(team_def.get("def_pct_bonus", 0) or 0)
    if total_bonus <= 0:
        return base_def
    on_recv = int(team_def.get("on_receive_def_pct", 0) or 0)
    sot_add = max(0, total_bonus - on_recv)
    sot_denom = 100.0 + max(float(getattr(prof, "sot_def_pct", 0) or 0), 100.0)
    sot_mult = 1.0 + (sot_add / sot_denom) if sot_add > 0 else 1.0
    recv_mult = min(3.5, 1.0 + (on_recv / 100.0)) if on_recv > 0 else 1.0
    return int(base_def * sot_mult * recv_mult)


def score_team_and_transformation_synergy(
    card: Any,
    prof: Any,
    team_def: dict[str, Any],
    selected_team: Any,
    ctx: StageContext | None,
    counter_points: list[str],
) -> float:
    """Scores team-unlocked orb/Ki/AA/Support extras and transformations / Reversible Exchange forms."""
    delta = 0.0
    if team_def:
        ki_orb = int(team_def.get("ki_with_orb_bonus", 0) or 0)
        if ki_orb >= 3:
            ki_pts = round(min(6.0, ki_orb * 0.55), 1)
            delta += ki_pts
            counter_points.append(
                f"Orb Ki Burst: +{ki_orb} Ki with >=1 Ki Sphere obtained guarantees 18-24 Ki threshold (+{ki_pts})"
            )
        if team_def.get("grants_additional_sa", False):
            delta += 4.0
            counter_points.append(
                "Team/Orb Milestone: unlocks guaranteed Additional Super Attack (+4.0)"
            )
        sup_pct = int(team_def.get("ally_support_pct", 0) or 0)
        if sup_pct >= 20:
            sup_pts = round(min(8.0, sup_pct * 0.16), 1)
            delta += sup_pts
            counter_points.append(
                f"Team/Orb Support Milestone: unlocks +{sup_pct}% allies' ATK & DEF support (+{sup_pts})"
            )

    if not card.transformations:
        return delta

    rev_unlock_turn = (
        resolve_exchange_unlock_turn(card, prof, selected_team)
        if prof.has_reversible_exchange
        else 99
    )
    for form in card.transformations:
        pt = form.passive_tags
        f_tdef = (
            evaluate_form_team_defense(form, card, selected_team)
            if (selected_team and (pt.team_conditional_buffs or prof.has_reversible_exchange))
            else {}
        )
        eff_guard = bool(
            f_tdef.get("guard", False)
            or pt.pre_hit_guard
            or pt.is_guard_unconditional
            or (pt.has_guard and not pt.has_orb_conditional_guard and not pt.team_conditional_buffs)
        )
        eff_dr = max(int(pt.dr_base_percent), int(f_tdef.get("dr", 0) or 0))
        eff_dodge = max(int(pt.dodge_chance_percent), int(f_tdef.get("dodge", 0) or 0))
        eff_sup = int(f_tdef.get("ally_support_pct", 0) or 0)
        eff_ki_orb = int(f_tdef.get("ki_with_orb_bonus", 0) or 0)
        eff_turn = rev_unlock_turn if prof.has_reversible_exchange else int(form.min_turn)

        if prof.has_reversible_exchange and f_tdef and (eff_dr >= 40 or eff_dodge >= 70):
            r_score = (10.0 if eff_guard else 0.0) + (12.0 if eff_dr >= 40 else 0.0)
            if eff_dodge >= 70:
                r_score += 8.0
            if eff_sup >= 20:
                r_score += min(8.0, eff_sup * 0.15)
            if eff_ki_orb >= 3:
                r_score += min(4.0, eff_ki_orb * 0.4)
            weight = 0.75 if eff_turn <= 1 else (0.55 if eff_turn <= 3 else 0.45)
            pts = round(r_score * weight, 1)
            delta += pts
            counter_points.append(
                f"Reversible Exchange '{form.form_name}' (Turn {eff_turn}+) activates team kit ({eff_dr}% DR"
                f"{', Guard' if eff_guard else ''}"
                f"{f', {eff_dodge}% Dodge' if eff_dodge >= 50 else ''}"
                f"{f', +{eff_sup}% Support' if eff_sup >= 20 else ''}) (+{pts} pts)"
            )
            continue

        if form.min_turn >= 4:
            t_score = 0.0
            if eff_guard:
                t_score += 10.0
            if eff_dr >= 40:
                t_score += 10.0
            if pt.has_revive or pt.has_taunt:
                t_score += 12.0
            if form.sa_tags.stacks_def:
                t_score += 8.0
            if ctx is not None:
                target_phases = ctx.phases[1:] if ctx.num_phases >= 3 else ctx.phases
                if any(
                    not ps.is_rainbow and check_type_matchup(form.element, ps.element) > 0
                    for ps in target_phases
                ):
                    t_score += 12.0
            delta += t_score * 0.5
            counter_points.append(
                f"Transformation '{form.form_name}' (Turn {form.min_turn}+) adds late-game power (+{t_score * 0.5:.1f} pts)"
            )
        elif form.min_turn > 1:
            t_score = (6.0 if eff_guard else 0.0) + (6.0 if eff_dr >= 40 else 0.0)
            if ctx is not None:
                target_phases = ctx.phases[:2] if ctx.num_phases >= 2 else ctx.phases
                if any(
                    not ps.is_rainbow and check_type_matchup(form.element, ps.element) > 0
                    for ps in target_phases
                ):
                    t_score += 8.0
            delta += t_score * 0.3
    return delta


__all__ = [
    "PhaseSnapshot",
    "SolveEvalCache",
    "StageContext",
    "_compress_unit_surplus",
    "apply_self_orb_changer_credit",
    "apply_team_def_multiplier",
    "build_stage_context",
    "classify_defensive_tier",
    "compute_domain_clash_penalty",
    "compute_weakest_link_penalty",
    "evaluate_boss_gimmicks",
    "evaluate_form_team_defense",
    "get_base_form_name",
    "get_phase_matchup_and_class",
    "resolve_enemy_cond",
    "score_card_structured_mechanics",
    "score_team_and_transformation_synergy",
    "select_mission_and_flex_subs",
]
