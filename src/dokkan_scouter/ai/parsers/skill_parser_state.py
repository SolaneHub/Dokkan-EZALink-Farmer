"""Passive scan accumulation state and finalization helpers for skill_parser."""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from dokkan_scouter.ai.parsers.mechanics_extractor import (
    extract_generalized_mechanics,
)
from dokkan_scouter.ai.parsers.passive_text_rules import (
    ACTIVE_TOKENS,
    ADD_CRIT_TOKENS,
    ALLY_CONDITIONAL_PATTERNS,
    ALLY_GUARD_STRIP_RE,
    AOE_RE,
    CHANCE_OF_GUARDING_RE,
    DOMAIN_CONDITIONAL_PATTERNS,
    GLOBAL_GUARD_RE,
    GUARD_PHRASES,
    LOWERS_ATK_RE,
    RAINBOW_ORB_RES,
    SECTION_SPLIT_RE,
    SUPPORT_TOKENS,
    TAUNT_TOKENS,
    ParsedPassiveSnapshot,
    ParsedSATags,
    extract_sot_def_percent,
    has_orb_conditional_defense_clause,
)
from dokkan_scouter.ai.parsers.skill_tag_parser import (
    parse_team_conditional_buff_data,
)


@dataclass(slots=True)
class PassiveScanState:
    """Mutable accumulator populated during single-pass passive section scanning."""

    max_dr: int = 0
    dr_base_for_tags: int = 0
    permanent_dr: int = 0
    pre_hit_dr: int = 0
    dr_turn_limits: list[int] = field(default_factory=list[int])
    has_guard: bool = False
    has_non_enemy_guard: bool = False
    is_guard_permanent: bool = False
    is_guard_unconditional: bool = False
    pre_hit_guard: bool = False
    guard_turn_limits: list[int] = field(default_factory=list[int])
    has_domain_guard: bool = False
    has_non_domain_perm_guard: bool = False
    has_orb_conditional_defense: bool = False
    has_orb_conditional_dr: bool = False
    has_orb_conditional_dodge: bool = False
    has_orb_conditional_guard: bool = False
    has_on_hit_guard: bool = False
    has_on_hit_dr: bool = False
    has_on_hit_def: bool = False
    is_once_only_dr: bool = False
    has_post_attack_dr: bool = False
    post_attack_dr_percent: int = 0
    has_pre_attack_only_dr: bool = False
    pre_attack_dr: int = 0
    pre_attack_ki_req: int | None = None
    has_pre_attack_only_guard: bool = False
    has_slot_1_buff: bool = False
    has_slot_2_buff: bool = False
    has_slot_3_buff: bool = False
    has_slot_2_3_guard: bool = False
    has_slot_1_only_guard: bool = False
    has_slot_1_only_dr: bool = False
    slot_1_dr: int = 0
    slot_1_dodge: int = 0
    slot_3_dr: int = 0
    slot_3_dodge: int = 0
    has_enemy_conditional_defense: bool = False
    enemy_conditional_categories: list[str] = field(default_factory=list[str])
    enemy_conditional_classes: list[str] = field(default_factory=list[str])
    enemy_conditional_dr: int = 0
    enemy_conditional_guard: bool = False
    enemy_conditional_dodge: int = 0
    has_dodge: bool = False
    base_dodge: int = 0
    max_dodge: int = 0
    repeatable_max_dodge: int = 0
    once_only_dodge: int = 0
    dodge_turn_limits: list[int] = field(default_factory=list[int])


def parse_reversible_exchange_unlock(
    passive: str,
) -> tuple[int | None, int, bool, tuple[str, ...], str | None, int, int]:
    """Extract Reversible Exchange unlock turns, entry-turn flag, categories, class, and counts."""
    blocks = SECTION_SPLIT_RE.split(passive)
    for i in range(1, len(blocks), 2):
        header = " ".join(blocks[i].split())
        content = blocks[i + 1].lower() if i + 1 < len(blocks) else ""
        if "reversible exchange" not in content:
            continue
        h_low = header.lower()
        if h_low.startswith("basic effect"):
            return 1, 1, False, (), None, 1, 0
        from_entry = "from the character's entry turn" in h_low
        or_parts = re.split(
            r",\s*or\s+(?=starting\s+from\b)", header, maxsplit=1, flags=re.IGNORECASE
        )
        cond_header = or_parts[0]
        cond_low = cond_header.lower()
        if len(or_parts) == 2:
            fb_m = re.search(r"starting from the (\d+)(?:st|nd|rd|th) turn", or_parts[1].lower())
            unlock_turn = int(fb_m.group(1)) if fb_m else None
            early_m = re.search(r"starting from the (\d+)(?:st|nd|rd|th) turn", cond_low)
            early_turn = int(early_m.group(1)) if early_m else 1
        else:
            turn_m = re.search(r"starting from the (\d+)(?:st|nd|rd|th) turn", h_low)
            unlock_turn = int(turn_m.group(1)) if turn_m else None
            early_turn = 1
        cats: tuple[str, ...] = ()
        req_cls: str | None = None
        min_allies = 1
        if "category all" in cond_low:
            cats = tuple(re.findall(r'"([^"]+)"', cond_header))
            if cnt_m := re.search(r"(?:another\s+)?(\d+)\s+or\s+more", cond_low):
                min_allies = int(cnt_m.group(1))
        elif cls_m := re.search(r"(\d+)\s+or\s+more\s+(super|extreme)\s+class\s+allies", cond_low):
            min_allies = int(cls_m.group(1))
            req_cls = cls_m.group(2).title()
        enemy_m = re.search(r"facing (\d+) or more enemies", cond_low)
        min_enemies = int(enemy_m.group(1)) if enemy_m else 0
        return unlock_turn, early_turn, from_entry, cats, req_cls, min_allies, min_enemies
    return None, 1, False, (), None, 1, 0


def _reconcile_guard_and_slot_flags(
    st: PassiveScanState,
    sa_data: ParsedSATags,
    text: str,
) -> bool:
    """Reconciles global/SA guard fallbacks and slot-restriction flags; returns is_slot_1_or_3_only."""
    text_no_ally_guard = ALLY_GUARD_STRIP_RE.sub("", text)
    if (
        not st.has_guard
        and not st.has_enemy_conditional_defense
        and (
            bool(GLOBAL_GUARD_RE.search(text_no_ally_guard))
            or "all attacks guarded" in text_no_ally_guard
            or "guaranteed to guard" in text_no_ally_guard
        )
        and "chance of guarding" not in text_no_ally_guard
        and "disables enemy" not in text_no_ally_guard
    ):
        st.has_guard = True
        st.has_non_enemy_guard = True
        if (
            not st.has_on_hit_guard
            and not any(p in text for p in ALLY_CONDITIONAL_PATTERNS)
            and not any(p in text for p in DOMAIN_CONDITIONAL_PATTERNS)
        ):
            st.pre_hit_guard = True
            st.is_guard_unconditional = True
            st.is_guard_permanent = True

    if not st.has_guard and sa_data.has_sa_guard:
        st.has_guard = True
        st.is_guard_permanent = True
        st.pre_hit_guard = False

    if st.has_slot_1_only_guard and st.has_slot_2_3_guard:
        st.has_slot_1_only_guard = False
        st.has_slot_2_3_guard = False

    domain_only = st.has_domain_guard and not st.has_non_domain_perm_guard
    if (
        st.has_guard
        and not st.guard_turn_limits
        and not st.has_on_hit_guard
        and not st.has_slot_1_only_guard
        and not st.has_slot_2_3_guard
        and not domain_only
    ):
        st.is_guard_permanent = True
    elif st.has_guard and not st.is_guard_permanent:
        st.is_guard_permanent = False

    is_slot_1_or_3_only = (st.has_slot_1_buff or st.has_slot_3_buff) and not st.has_slot_2_buff
    if st.has_slot_1_only_dr and st.slot_3_dr > 0:
        st.has_slot_1_only_dr = False
    if st.has_slot_1_only_guard and (
        st.has_slot_3_buff
        or st.has_slot_2_buff
        or st.has_slot_2_3_guard
        or st.is_guard_unconditional
    ):
        st.has_slot_1_only_guard = False
    return is_slot_1_or_3_only


def finalize_passive_state(
    st: PassiveScanState,
    sa_data: ParsedSATags,
    passive: str,
    text: str,
    combined_ps: str,
    raises_def_on_sa: bool,
    has_reversible_exchange: bool,
    active_low: str = "",
    sa_text: str = "",
) -> ParsedPassiveSnapshot:
    """Finalizes accumulated PassiveScanState into an immutable ParsedPassiveSnapshot."""
    is_slot_1_or_3_only = _reconcile_guard_and_slot_flags(st, sa_data, text)

    if st.max_dodge == 0 and st.once_only_dodge > 0:
        st.max_dodge = st.once_only_dodge
    dodge_turns_limit = min(st.dodge_turn_limits) if st.dodge_turn_limits else None

    has_support = any(tok in text for tok in SUPPORT_TOKENS)
    has_rainbow_orb_changing = any(p.search(text) for p in RAINBOW_ORB_RES)
    has_orb_changing = any(
        tok in text
        for tok in ("changes ki spheres", "changes spheres", "orb changing", "rainbow ki sphere")
    )
    is_orb_hungry = (
        st.has_orb_conditional_dr or st.has_orb_conditional_dodge or st.has_orb_conditional_guard
    )
    has_orb_cond_def = st.has_orb_conditional_defense or has_orb_conditional_defense_clause(passive)
    has_on_hit_defense = bool(
        st.has_on_hit_guard
        or st.has_on_hit_dr
        or (st.has_on_hit_def and st.pre_hit_dr < 50 and not st.pre_hit_guard)
        or (st.is_once_only_dr and st.pre_hit_dr < 50 and not st.pre_hit_guard)
    )
    slot1_exclusive = (
        (
            "1st attacker in a turn" in text
            or "in the 1st slot" in text
            or "as the 1st attacker" in text
            or st.has_slot_1_buff
        )
        and not st.is_once_only_dr
        and not st.has_on_hit_dr
        and not st.has_on_hit_guard
        and not st.has_orb_conditional_guard
        and (
            "guard" in text
            or "damage reduction" in text
            or "reduces damage" in text
            or st.slot_1_dr > 0
            or st.has_slot_1_only_guard
        )
    )
    slot1_viable = bool(
        st.pre_hit_dr >= 50
        or st.base_dodge >= 70
        or (st.pre_hit_guard and not has_on_hit_defense and not st.has_orb_conditional_guard)
        or (
            slot1_exclusive
            and (
                st.pre_hit_dr >= 30
                or st.pre_hit_guard
                or st.slot_1_dr >= 30
                or st.has_slot_1_only_guard
                or (st.slot_1_dodge >= 50 and (st.pre_hit_guard or st.has_guard))
            )
        )
    )

    has_rng_guard_clause = bool(CHANCE_OF_GUARDING_RE.search(combined_ps))
    has_disables_enemy_guard_only = (
        "disables enemy" in combined_ps
        and "guard" in combined_ps
        and not any(k in combined_ps for k in GUARD_PHRASES[:3])
    )
    has_normal_only_dr_clause = False
    if "damage received from normal attacks" in combined_ps:
        clean_norm = combined_ps.replace("damage received from normal attacks", "")
        if not any(
            k in clean_norm for k in ("damage reduction", "reduces damage", "damage received -")
        ):
            has_normal_only_dr_clause = True
    has_slot1_def_text_clause = any(
        k in combined_ps
        for k in ("1st attacker in a turn", "in the 1st slot", "as the 1st attacker")
    ) and any(k in combined_ps for k in ("guard", "damage reduction", "reduces damage"))
    has_slot1_guard_text = "guard" in combined_ps

    (
        ex_turn,
        ex_early_turn,
        ex_entry,
        ex_cats,
        ex_cls,
        ex_min_allies,
        ex_enemies,
    ) = (
        parse_reversible_exchange_unlock(passive)
        if has_reversible_exchange
        else (None, 1, False, (), None, 1, 0)
    )
    return ParsedPassiveSnapshot(
        sot_def_pct=extract_sot_def_percent(passive),
        max_dr=st.max_dr,
        dr_base_for_tags=st.dr_base_for_tags,
        permanent_dr=st.permanent_dr,
        pre_hit_dr=st.pre_hit_dr,
        is_dr_permanent=st.permanent_dr > 0,
        dr_turns_limit=min(st.dr_turn_limits) if st.dr_turn_limits else None,
        has_guard=st.has_guard,
        has_tag_guard=st.has_non_enemy_guard,
        pre_hit_guard=st.pre_hit_guard,
        is_guard_permanent=st.is_guard_permanent,
        is_guard_unconditional=st.is_guard_unconditional,
        guard_turns_limit=min(st.guard_turn_limits) if st.guard_turn_limits else None,
        has_domain_guard=st.has_domain_guard,
        has_domain_only_guard=bool(
            st.has_guard
            and st.has_domain_guard
            and not st.has_non_domain_perm_guard
            and not st.is_guard_unconditional
            and not st.pre_hit_guard
        ),
        has_orb_conditional_defense=has_orb_cond_def,
        has_orb_conditional_dr=st.has_orb_conditional_dr,
        has_orb_conditional_dodge=st.has_orb_conditional_dodge,
        has_orb_conditional_guard=st.has_orb_conditional_guard,
        is_orb_hungry=is_orb_hungry,
        has_on_hit_defense=has_on_hit_defense,
        has_on_hit_guard=st.has_on_hit_guard,
        has_on_hit_dr=st.has_on_hit_dr,
        has_on_hit_def=st.has_on_hit_def,
        is_once_only_dr=st.is_once_only_dr,
        has_post_attack_dr=st.has_post_attack_dr,
        post_attack_dr_percent=(
            min(80, st.pre_hit_dr + st.post_attack_dr_percent) if st.has_post_attack_dr else 0
        ),
        has_pre_attack_only_dr=st.has_pre_attack_only_dr and st.permanent_dr == 0,
        pre_attack_dr=st.pre_attack_dr,
        pre_attack_ki_req=st.pre_attack_ki_req,
        has_pre_attack_only_guard=st.has_pre_attack_only_guard,
        has_slot_1_only_guard=st.has_slot_1_only_guard,
        has_slot_1_only_dr=st.has_slot_1_only_dr,
        has_slot_2_3_guard=st.has_slot_2_3_guard,
        has_slot_2_3_buff=st.has_slot_2_buff,
        has_slot_1_buff=st.has_slot_1_buff,
        has_slot_2_buff=st.has_slot_2_buff,
        has_slot_3_buff=st.has_slot_3_buff,
        is_slot_1_or_3_only=is_slot_1_or_3_only,
        slot_1_dr=st.slot_1_dr,
        slot_1_dodge=st.slot_1_dodge,
        slot_3_dr=st.slot_3_dr,
        slot_3_dodge=st.slot_3_dodge,
        has_enemy_conditional_defense=st.has_enemy_conditional_defense,
        enemy_conditional_categories=tuple(st.enemy_conditional_categories),
        enemy_conditional_classes=tuple(st.enemy_conditional_classes),
        enemy_conditional_dr=st.enemy_conditional_dr,
        enemy_conditional_guard=st.enemy_conditional_guard,
        enemy_conditional_dodge=st.enemy_conditional_dodge,
        has_dodge=st.has_dodge or (sa_data.sa_raw_dodge > 0),
        base_dodge=st.base_dodge,
        max_dodge=st.max_dodge,
        is_dodge_permanent=bool(
            st.has_dodge and (dodge_turns_limit is None or dodge_turns_limit <= 0)
        ),
        dodge_turns_limit=dodge_turns_limit,
        has_revive="revive" in combined_ps or "revival" in combined_ps,
        has_taunt=any(k in combined_ps for k in TAUNT_TOKENS)
        or any(k in active_low for k in TAUNT_TOKENS),
        has_support=has_support,
        has_standby="standby" in combined_ps,
        has_domain=("domain" in combined_ps) or ("domain" in active_low),
        has_orb_changing=has_orb_changing,
        has_rainbow_orb_changing=has_rainbow_orb_changing,
        slot1_viable=slot1_viable,
        has_active_skill=bool(active_low.strip()) or any(k in combined_ps for k in ACTIVE_TOKENS),
        has_additionals_or_crit=any(k in combined_ps for k in ADD_CRIT_TOKENS),
        is_aoe=sa_data.is_aoe or bool(AOE_RE.search(combined_ps)),
        lowers_enemy_atk=sa_data.lowers_enemy_atk or bool(LOWERS_ATK_RE.search(combined_ps)),
        stacks_def=sa_data.stacks_def,
        raises_def_on_sa=raises_def_on_sa,
        stacks_atk=sa_data.stacks_atk,
        raise_def_turns=sa_data.raise_def_turns,
        raise_atk_turns=sa_data.raise_atk_turns,
        sa_raw_dodge=sa_data.sa_raw_dodge,
        sa_effective_dodge=sa_data.sa_effective_dodge,
        has_rng_guard_clause=has_rng_guard_clause,
        has_disables_enemy_guard_only=has_disables_enemy_guard_only,
        has_normal_only_dr_clause=has_normal_only_dr_clause,
        has_slot1_def_text_clause=has_slot1_def_text_clause,
        has_slot1_guard_text=has_slot1_guard_text,
        has_reversible_exchange=has_reversible_exchange,
        exchange_unlock_turn=ex_turn,
        exchange_early_turn=ex_early_turn,
        exchange_from_entry_turn=ex_entry,
        exchange_unlock_categories=ex_cats,
        exchange_unlock_class=ex_cls,
        exchange_unlock_min_allies=ex_min_allies,
        exchange_unlock_min_enemies=ex_enemies,
        team_conditional_buffs=parse_team_conditional_buff_data(passive),
        mechanics=extract_generalized_mechanics(passive, sa_text),
    )


__all__ = [
    "PassiveScanState",
    "finalize_passive_state",
    "parse_reversible_exchange_unlock",
]
