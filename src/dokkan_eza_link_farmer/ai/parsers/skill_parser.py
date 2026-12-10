"""Unified deterministic Dokkan skill text parser.

Consolidates passive skill, team-conditional, SA stacking/utility, and leader skill
parsing into a single deterministic pass used by domain models, syncer, and runtime helpers.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from dokkan_eza_link_farmer.ai.parsers.mechanics_extractor import (
    extract_generalized_mechanics,
)
from dokkan_eza_link_farmer.ai.parsers.passive_text_rules import (
    ACTIVE_TOKENS,
    ADD_CRIT_TOKENS,
    ALLY_CONDITIONAL_PATTERNS,
    ALLY_GUARD_STRIP_RE,
    AOE_RE,
    BEFORE_RECEIVING_PATTERNS,
    BUILDUP_ACTION_PATTERNS,
    CHANCE_OF_GUARDING_RE,
    DOMAIN_CONDITIONAL_PATTERNS,
    DR_VALUE_RE,
    FOR_TURNS_RE,
    GLOBAL_GUARD_RE,
    GUARD_PHRASES,
    KI_REQ_RE,
    LOWERS_ATK_RE,
    ON_HIT_DEF_RE,
    ON_HIT_PATTERNS,
    ONCE_ONLY_PATTERNS,
    PRE_ATTACK_PATTERNS,
    RAINBOW_ORB_RES,
    SA_RAISES_DEF_SIMPLE_RE,
    SA_STACKS_DEF_RE_1,
    SECTION_SPLIT_RE,
    SLOT_1_PATTERNS,
    SLOT_2_PATTERNS,
    SLOT_3_PATTERNS,
    SUPPORT_TOKENS,
    TAUNT_TOKENS,
    ParsedLeaderSpec,
    ParsedPassiveSnapshot,
    ParsedSATags,
    ParsedTeamBuff,
    extract_enemy_condition_targets,
    extract_sot_def_percent,
    has_orb_conditional_defense_clause,
    is_ally_targeted_defense_line,
    join_continuation_lines,
    parse_dodge_percentage_from_text,
    split_sections_lower,
)
from dokkan_eza_link_farmer.ai.parsers.skill_tag_parser import (
    parse_leader_spec_data,
    parse_sa_tags_data,
    parse_team_conditional_buff_data,
)


def _append_unique(dst: list[str], items: list[str]) -> None:
    for item in items:
        if item not in dst:
            dst.append(item)


@dataclass(slots=True)
class _HeaderContext:
    header: str
    is_basic: bool
    is_conditional: bool
    is_timed: bool
    turns: int | None
    is_entrance: bool
    is_on_hit: bool
    is_once_only: bool
    is_slot_1: bool
    is_slot_2_3: bool
    is_ally_cond: bool
    is_pre_attack: bool
    is_domain: bool
    is_before_receiving: bool
    is_buildup: bool
    is_sphere: bool
    ki_req: int | None
    is_enemy_cond: bool
    req_cats: list[str]
    req_classes: list[str]


@dataclass(slots=True)
class _LineFlags:
    timed: bool
    turns: int | None
    on_hit: bool
    once_only: bool
    slot_1: bool
    slot_2_3: bool
    ally_cond: bool
    pre_attack: bool
    domain: bool
    before_receiving: bool
    buildup: bool
    sphere_rel: bool
    ki_req: int | None
    ally_targeted: bool
    enemy_cond: bool
    req_cats: list[str]
    req_classes: list[str]


@dataclass(slots=True)
class _PassiveScanState:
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


def _extract_header_context(header: str) -> _HeaderContext:
    is_timed = False
    turns: int | None = None
    if m_ht := FOR_TURNS_RE.search(header):
        is_timed = True
        turns = int(m_ht.group(1))
    elif "for 1 turn" in header or "within the character's next attacking turn" in header:
        is_timed = True
        turns = 1

    is_entrance = "entrance animation" in header or "upon the character's entry" in header
    is_on_hit = any(p in header for p in ON_HIT_PATTERNS)
    is_once_only = any(p in header for p in ONCE_ONLY_PATTERNS)
    is_slot_1 = any(p in header for p in SLOT_1_PATTERNS)
    is_slot_2 = any(p in header for p in SLOT_2_PATTERNS)
    is_slot_3 = any(p in header for p in SLOT_3_PATTERNS)
    is_slot_2_3 = is_slot_2 or is_slot_3
    is_ally_cond = any(p in header for p in ALLY_CONDITIONAL_PATTERNS)
    is_pre_attack = any(p in header for p in PRE_ATTACK_PATTERNS)
    is_domain = any(p in header for p in DOMAIN_CONDITIONAL_PATTERNS)
    is_before_receiving = any(p in header for p in BEFORE_RECEIVING_PATTERNS)
    is_buildup = any(p in header for p in BUILDUP_ACTION_PATTERNS)
    is_sphere = (
        "ki spheres obtained" in header
        or "sphere" in header
        or "spheres" in header
        or "collecting" in header
    )
    m_hki = KI_REQ_RE.search(header)
    ki_req = int(m_hki.group(1)) if m_hki else None
    header_clean = " ".join(header.split())
    is_enemy_cond, req_cats, req_classes = extract_enemy_condition_targets(header_clean)
    if not is_enemy_cond and re.search(
        r"(?:facing|are)\s+[2-9]\s+or\s+more\s+enemies", header_clean
    ):
        is_enemy_cond = True
    is_basic = "basic effect" in header or header == ""
    is_conditional = (
        is_sphere
        or "when hp is" in header
        or "whenever hp is" in header
        or "when attacking" in header
        or is_slot_1
        or is_slot_2_3
        or is_on_hit
        or is_pre_attack
        or is_ally_cond
        or is_enemy_cond
        or is_domain
        or is_before_receiving
        or is_buildup
        or "at the start of each turn" in header
        or "starting from" in header
        or "after the character's" in header
        or is_timed
        or is_entrance
    )
    return _HeaderContext(
        header=header,
        is_basic=is_basic,
        is_conditional=is_conditional,
        is_timed=is_timed,
        turns=turns,
        is_entrance=is_entrance,
        is_on_hit=is_on_hit,
        is_once_only=is_once_only,
        is_slot_1=is_slot_1,
        is_slot_2_3=is_slot_2_3,
        is_ally_cond=is_ally_cond,
        is_pre_attack=is_pre_attack,
        is_domain=is_domain,
        is_before_receiving=is_before_receiving,
        is_buildup=is_buildup,
        is_sphere=is_sphere,
        ki_req=ki_req,
        is_enemy_cond=is_enemy_cond,
        req_cats=req_cats,
        req_classes=req_classes,
    )


def _scan_line_flags(line: str, hctx: _HeaderContext, st: _PassiveScanState) -> _LineFlags:
    is_forever = "{passiveimg:forever}" in line
    timed, turns = hctx.is_timed, hctx.turns
    if is_forever:
        timed, turns = False, None
    elif m_lt := FOR_TURNS_RE.search(line):
        timed, turns = True, int(m_lt.group(1))
    elif (
        "for 1 turn" in line
        or "within the same turn" in line
        or "within the character's next attacking turn" in line
    ):
        timed, turns = True, 1
    elif hctx.is_entrance and not timed:
        timed, turns = True, 4

    slot_1 = hctx.is_slot_1 or any(p in line for p in SLOT_1_PATTERNS)
    slot_2 = any(p in line for p in SLOT_2_PATTERNS)
    slot_3 = any(p in line for p in SLOT_3_PATTERNS)
    if slot_1:
        st.has_slot_1_buff = True
    if slot_2 or any(p in hctx.header for p in SLOT_2_PATTERNS):
        st.has_slot_2_buff = True
    if slot_3 or any(p in hctx.header for p in SLOT_3_PATTERNS):
        st.has_slot_3_buff = True

    ki_req = hctx.ki_req
    if not ki_req and (m_lki := KI_REQ_RE.search(line)):
        ki_req = int(m_lki.group(1))

    line_clean = " ".join(line.split())
    own_enemy_cond, l_cats, l_classes = extract_enemy_condition_targets(line_clean)
    if not own_enemy_cond and re.search(
        r"(?:facing|are)\s+[2-9]\s+or\s+more\s+enemies", line_clean
    ):
        own_enemy_cond = True
    guard_activated_hit = any(
        p in hctx.header or p in line
        for p in (
            "whenever guard is activated",
            "when guard is activated",
            "after guard is activated",
        )
    )
    return _LineFlags(
        timed=timed,
        turns=turns,
        on_hit=hctx.is_on_hit or guard_activated_hit or any(p in line for p in ON_HIT_PATTERNS),
        once_only=(
            False
            if is_forever
            else (hctx.is_once_only or any(p in line for p in ONCE_ONLY_PATTERNS))
        ),
        slot_1=slot_1,
        slot_2_3=hctx.is_slot_2_3 or slot_2 or slot_3,
        ally_cond=hctx.is_ally_cond or any(p in line for p in ALLY_CONDITIONAL_PATTERNS),
        pre_attack=hctx.is_pre_attack or any(p in line for p in PRE_ATTACK_PATTERNS),
        domain=hctx.is_domain or any(p in line for p in DOMAIN_CONDITIONAL_PATTERNS),
        before_receiving=hctx.is_before_receiving
        or any(p in line for p in BEFORE_RECEIVING_PATTERNS),
        buildup=(
            hctx.is_buildup
            or guard_activated_hit
            or any(p in line for p in BUILDUP_ACTION_PATTERNS)
            or "(up to " in line
        ),
        sphere_rel=(
            hctx.is_sphere
            or "per ki sphere" in line
            or "per rainbow" in line
            or "ki sphere" in line
            or "spheres obtained" in line
        ),
        ki_req=ki_req,
        ally_targeted=is_ally_targeted_defense_line(line_clean),
        enemy_cond=hctx.is_enemy_cond or own_enemy_cond,
        req_cats=list(hctx.req_cats) if hctx.req_cats else l_cats,
        req_classes=list(hctx.req_classes) if hctx.req_classes else l_classes,
    )


def _apply_dr_line(line: str, lf: _LineFlags, hctx: _HeaderContext, st: _PassiveScanState) -> None:
    if lf.ally_targeted:
        return
    for d in DR_VALUE_RE.findall(line):
        val = int(d)
        st.max_dr = max(st.max_dr, val)
        if lf.sphere_rel:
            st.has_orb_conditional_defense = True
            st.has_orb_conditional_dr = True
        if lf.on_hit:
            st.has_on_hit_dr = True
        is_multi_turn_entrance = (
            "entrance animation" in hctx.header.lower() and lf.turns is not None and lf.turns >= 3
        )
        if lf.before_receiving or (lf.once_only and not is_multi_turn_entrance):
            st.is_once_only_dr = True
        hdr_l = hctx.header.lower()
        line_l = line.lower()
        if (
            "per attack performed" in hdr_l
            or "each attack performed" in hdr_l
            or "for every attack performed" in hdr_l
            or "when attacking" in hdr_l
        ) and ("within the turn" in line_l or "within the turn" in hdr_l):
            st.has_post_attack_dr = True
            extra_dr = 30 if val <= 10 else val
            st.post_attack_dr_percent = max(
                st.post_attack_dr_percent, min(80, st.pre_hit_dr + extra_dr)
            )
        if lf.pre_attack:
            st.has_pre_attack_only_dr = True
            st.pre_attack_dr = max(st.pre_attack_dr, val)
            if lf.ki_req:
                st.pre_attack_ki_req = lf.ki_req
        if lf.slot_1:
            st.has_slot_1_only_dr = True
            st.slot_1_dr = max(st.slot_1_dr, val)
        if any(p in line or p in hctx.header for p in SLOT_3_PATTERNS) and val > st.slot_3_dr:
            st.slot_3_dr = val

        if lf.enemy_cond:
            st.has_enemy_conditional_defense = True
            st.enemy_conditional_dr = max(st.enemy_conditional_dr, val)
            _append_unique(st.enemy_conditional_categories, lf.req_cats)
            _append_unique(st.enemy_conditional_classes, lf.req_classes)
        elif not any(
            (
                lf.pre_attack,
                lf.once_only,
                lf.before_receiving,
                lf.on_hit,
                lf.buildup,
                lf.domain,
                lf.sphere_rel and not hctx.is_basic,
            )
        ):
            st.dr_base_for_tags = max(st.dr_base_for_tags, val)

        if lf.timed:
            if lf.turns:
                st.dr_turn_limits.append(lf.turns)
        elif (
            hctx.is_basic
            or not hctx.is_conditional
            or (
                hctx.is_entrance
                and "{passiveimg:forever}" in line
                and not hctx.is_ally_cond
                and not hctx.is_enemy_cond
                and not any(k in hctx.header for k in ("when ", "if ", "hp is"))
            )
        ) and not any(
            (
                lf.on_hit,
                lf.once_only,
                lf.before_receiving,
                lf.buildup,
                lf.domain,
                lf.slot_1,
                lf.slot_2_3,
                lf.enemy_cond,
                lf.pre_attack,
                lf.sphere_rel and not hctx.is_basic,
            )
        ):
            st.permanent_dr = max(st.permanent_dr, val)
            if not lf.ally_cond and not lf.sphere_rel:
                st.pre_hit_dr = max(st.pre_hit_dr, val)


def _apply_guard_line(
    line: str, lf: _LineFlags, hctx: _HeaderContext, st: _PassiveScanState
) -> None:
    if (
        lf.ally_targeted
        or "guard" not in line
        or "chance of guarding" in line
        or "disables enemy" in line
        or not any(k in line for k in GUARD_PHRASES)
    ):
        return

    st.has_guard = True
    if lf.sphere_rel:
        st.has_orb_conditional_defense = True
        st.has_orb_conditional_guard = True
    if lf.domain:
        st.has_domain_guard = True
    if lf.slot_2_3:
        st.has_slot_2_3_guard = True
    if lf.on_hit:
        st.has_on_hit_guard = True
    if lf.slot_1:
        st.has_slot_1_only_guard = True
    if lf.pre_attack:
        st.has_pre_attack_only_guard = True
    if lf.enemy_cond:
        st.has_enemy_conditional_defense = True
        st.enemy_conditional_guard = True
        _append_unique(st.enemy_conditional_categories, lf.req_cats)
        _append_unique(st.enemy_conditional_classes, lf.req_classes)
    else:
        st.has_non_enemy_guard = True

    if lf.timed:
        if lf.turns:
            st.guard_turn_limits.append(lf.turns)
        return

    if not any(
        (
            lf.enemy_cond,
            lf.slot_1,
            lf.slot_2_3,
            lf.pre_attack,
            lf.domain,
            lf.before_receiving,
            lf.buildup,
        )
    ):
        st.is_guard_permanent = True
        st.has_non_domain_perm_guard = True

    if (
        hctx.is_basic
        or not hctx.is_conditional
        or (
            hctx.is_entrance
            and "{passiveimg:forever}" in line
            and not hctx.is_ally_cond
            and not hctx.is_enemy_cond
            and not any(k in hctx.header for k in ("when ", "if ", "hp is"))
        )
    ) and not any(
        (
            lf.on_hit,
            lf.once_only,
            lf.before_receiving,
            lf.buildup,
            lf.domain,
            lf.ally_cond,
            lf.slot_1,
            lf.slot_2_3,
            lf.enemy_cond,
            lf.pre_attack,
            lf.sphere_rel,
        )
    ):
        st.is_guard_unconditional = True
        st.pre_hit_guard = True


def _apply_dodge_line(
    line: str, lf: _LineFlags, hctx: _HeaderContext, st: _PassiveScanState
) -> None:
    if lf.ally_targeted or not any(k in line for k in ("evad", "evasion", "dodge")):
        return
    if lf.sphere_rel:
        st.has_orb_conditional_dodge = True
    line_val = parse_dodge_percentage_from_text(line)
    if line_val <= 0:
        return

    st.has_dodge = True
    if lf.sphere_rel and not hctx.is_basic:
        st.has_orb_conditional_defense = True
    if lf.once_only:
        st.once_only_dodge = max(st.once_only_dodge, line_val)
    else:
        st.repeatable_max_dodge = max(st.repeatable_max_dodge, line_val)
        st.max_dodge = st.repeatable_max_dodge

    if lf.enemy_cond:
        st.has_enemy_conditional_defense = True
        st.enemy_conditional_dodge = max(st.enemy_conditional_dodge, line_val)
        _append_unique(st.enemy_conditional_categories, lf.req_cats)
        _append_unique(st.enemy_conditional_classes, lf.req_classes)

    if lf.slot_1 and line_val > st.slot_1_dodge:
        st.slot_1_dodge = line_val
    if any(p in line or p in hctx.header for p in SLOT_3_PATTERNS) and line_val > st.slot_3_dodge:
        st.slot_3_dodge = line_val

    if lf.timed:
        if lf.turns:
            st.dodge_turn_limits.append(lf.turns)
    elif (
        (hctx.is_basic or not hctx.is_conditional)
        and not any(
            (lf.on_hit, lf.once_only, lf.before_receiving, lf.buildup, lf.domain, lf.enemy_cond)
        )
        and line_val > st.base_dodge
    ):
        st.base_dodge = line_val


def _parse_reversible_exchange_unlock(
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


def _finalize_passive_state(
    st: _PassiveScanState,
    sa_data: ParsedSATags,
    passive: str,
    text: str,
    combined_ps: str,
    raises_def_on_sa: bool,
    has_reversible_exchange: bool,
    active_low: str = "",
    sa_text: str = "",
) -> ParsedPassiveSnapshot:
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
        _parse_reversible_exchange_unlock(passive)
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


def parse_passive_snapshot(
    passive_text: str,
    sa_text: str = "",
    active_text: str = "",
) -> ParsedPassiveSnapshot:
    """Single-pass deterministic passive + SA parser returning all tactical and defensive flags."""
    passive = passive_text or ""
    sa = sa_text or ""
    active_low = (active_text or "").lower()
    sa_data = parse_sa_tags_data(sa)
    combined_ps = f"{passive} {sa}".lower()
    has_reversible_exchange = ("reversible" in active_low) or ("reversible" in passive.lower())
    raises_def_on_sa = bool(
        sa_data.stacks_def
        or sa_data.raise_def_turns > 0
        or (
            sa
            and (
                SA_STACKS_DEF_RE_1.search(sa.lower()) or SA_RAISES_DEF_SIMPLE_RE.search(sa.lower())
            )
        )
    )

    st = _PassiveScanState()
    if passive.strip():
        for header, content in split_sections_lower(passive):
            hctx = _extract_header_context(header)
            for line in join_continuation_lines(content):
                lf = _scan_line_flags(line, hctx, st)
                if lf.on_hit and ON_HIT_DEF_RE.search(line):
                    st.has_on_hit_def = True
                _apply_dr_line(line, lf, hctx, st)
                _apply_guard_line(line, lf, hctx, st)
                _apply_dodge_line(line, lf, hctx, st)

    return _finalize_passive_state(
        st,
        sa_data,
        passive,
        passive.lower(),
        combined_ps,
        raises_def_on_sa,
        has_reversible_exchange,
        active_low=active_low,
        sa_text=sa,
    )


__all__ = [
    "BEFORE_RECEIVING_PATTERNS",
    "BUILDUP_ACTION_PATTERNS",
    "DOMAIN_CONDITIONAL_PATTERNS",
    "ParsedLeaderSpec",
    "ParsedPassiveSnapshot",
    "ParsedSATags",
    "ParsedTeamBuff",
    "extract_enemy_condition_targets",
    "extract_sot_def_percent",
    "has_orb_conditional_defense_clause",
    "is_ally_targeted_defense_line",
    "parse_dodge_percentage_from_text",
    "parse_leader_spec_data",
    "parse_passive_snapshot",
    "parse_sa_tags_data",
    "parse_team_conditional_buff_data",
]
