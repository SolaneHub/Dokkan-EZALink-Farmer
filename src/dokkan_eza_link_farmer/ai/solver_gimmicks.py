"""Stage precomputation, per-solve evaluation cache, and boss gimmick scoring."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

from dokkan_eza_link_farmer.ai.card_heuristics import (
    evaluate_kit_power,
    is_slot1_viable,
)
from dokkan_eza_link_farmer.ai.damage_engine import check_type_matchup
from dokkan_eza_link_farmer.ai.passive_parser import get_defense_profile

if TYPE_CHECKING:
    from dokkan_eza_link_farmer.ai.boss_models import BossStage
    from dokkan_eza_link_farmer.ai.card_models import DefenseProfile, DokkanCard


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


@dataclass
class SolveEvalCache:
    """Per-solve cache keyed by Python object identity `id(card)` to skip duplicate work."""

    base_name_by_id: dict[int, str] = field(default_factory=dict)
    links_set_by_id: dict[int, set[str]] = field(default_factory=dict)
    kit_power_by_id: dict[int, float] = field(default_factory=dict)
    s1_base_by_id: dict[int, bool] = field(default_factory=dict)
    gimmicks_by_id: dict[int, tuple[float, list[str], list[str]]] = field(default_factory=dict)
    enemy_cond_by_id: dict[int, tuple[bool, list[int]]] = field(default_factory=dict)
    sot_def_by_key: dict[tuple[int, float], int] = field(default_factory=dict)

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
        ((getattr(p, "estimated_sa_damage", 0) or (getattr(p, "atk", 0) * 3)) for p in raw_phases),
        default=0,
    )
    max_stage_sa = 2_500_000 if (max_boss_sa == 0 and is_high_diff) else max_boss_sa

    snaps: list[PhaseSnapshot] = []
    for p_idx, p in enumerate(raw_phases):
        is_final = p_idx == num_phases - 1
        p_sa = getattr(p, "estimated_sa_damage", 0) or (getattr(p, "atk", 0) * 3)
        if p_sa <= 0 and is_final and is_high_diff:
            p_sa = 2_500_000
        p_norm = getattr(p, "atk", 0) or (int(p_sa / 3) if max_stage_sa >= 1_800_000 else 0)
        bosses = getattr(p, "bosses", None) or []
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

    bosses = getattr(phase, "bosses", None) or []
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

    if ctx.cancels_dodge_any and (prof.dodge_chance_percent > 0 or prof.has_dodge):
        effective_dodge = prof.dodge_chance_percent if prof.dodge_chance_percent > 0 else 30
        penalties.append(f"Dodge ({effective_dodge}%) neutralized by Boss (Cancels Dodge)")
        dr_base = max(
            prof.max_dr,
            card.base_form.passive_tags.dr_base_percent
            if card.base_form and card.base_form.passive_tags
            else 0,
        )
        effective_dr = prof.permanent_dr if ctx.is_long_event else dr_base
        if cond_dr > effective_dr:
            effective_dr = cond_dr
        elif has_enemy_cond and not enemy_cond_matched and not ctx.is_long_event:
            effective_dr = prof.permanent_dr
        stacking_reliable = prof.has_stacking_def and not ctx.is_multi_battle
        if not card_has_guard and effective_dr < 40 and not stacking_reliable:
            delta -= 60.0
            penalties.append(
                "Severe Glass Cannon Vulnerability: relies on dodge but lacks Guard/DR against Cancels Dodge (-60.0)"
            )
        else:
            counters.append("Resilience preserved via Guard/DR/Stacking despite Cancels Dodge")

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

    if eval_cache is not None:
        eval_cache.gimmicks_by_id[id(card)] = (delta, list(counters), list(penalties))
    return delta, counters, penalties


__all__ = [
    "PhaseSnapshot",
    "SolveEvalCache",
    "StageContext",
    "build_stage_context",
    "evaluate_boss_gimmicks",
    "get_base_form_name",
    "get_phase_matchup_and_class",
    "resolve_enemy_cond",
]
