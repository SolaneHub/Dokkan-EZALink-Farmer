"""Deterministic parsers for Dokkan SA tags, team-conditional buffs, and leader specs."""

from __future__ import annotations

import contextlib
import re
from typing import Any

from dokkan_eza_link_farmer.ai.parsers.passive_text_rules import (
    ANY_TAG_RE,
    AOE_RE,
    EVADE_RATE_RE,
    GLOBAL_GUARD_RE,
    GUARD_PHRASES,
    LOWERS_ATK_RE,
    ON_HIT_PATTERNS,
    ONCE_ONLY_PATTERNS,
    PCT_EVADING_RE,
    PRE_ATTACK_PATTERNS,
    QUOTED_STR_RE,
    SA_STACKS_DEF_RE_1,
    SECTION_SPLIT_RE,
    ParsedLeaderSpec,
    ParsedSATags,
    ParsedTeamBuff,
    is_ally_targeted_defense_line,
    parse_dodge_percentage_from_text,
)

_SA_TURN_LIMIT_STRIP_RE = re.compile(
    r"(?:greatly|massively)?\s*raises\s+(?:atk\s*(?:and|&)\s*def|def\s*(?:and|&)\s*atk|def|atk)\s+for\s+\d+\s+turns?"
)
_SA_STACKS_DEF_RE_2 = re.compile(r"raises\s+def\s*(?:and|&)\s*atk")
_SA_STACKS_ATK_RE_1 = re.compile(r"raises\s+(?:def\s*(?:and|&)\s*)?atk")
_SA_STACKS_ATK_RE_2 = re.compile(r"raises\s+atk\s*(?:and|&)\s*def")
_SA_DEF_TURNS_RE_1 = re.compile(r"raises\s+(?:atk\s*(?:and|&)\s*)?def.*?for\s+(\d+)\s+turns?")
_SA_DEF_TURNS_RE_2 = re.compile(r"raises\s+def\s*(?:and|&)\s*atk.*?for\s+(\d+)\s+turns?")
_SA_ATK_TURNS_RE_1 = re.compile(r"raises\s+(?:def\s*(?:and|&)\s*)?atk.*?for\s+(\d+)\s+turns?")
_SA_ATK_TURNS_RE_2 = re.compile(r"raises\s+atk\s*(?:and|&)\s*def.*?for\s+(\d+)\s+turns?")

_TC_BULLET_SPLIT_RE = re.compile(r"\n(?=- )")
_TC_PER_ALLY_RE = re.compile(r"\bper\s+(?:ally|each|member)")
_TC_FOR_EACH_ALLY_RE = re.compile(r"\bfor each\s+(?:ally|member)")
_TC_PER_RE = re.compile(r"\bper\b")
_TC_JOINT_DR_DODGE_RE = re.compile(
    r"(?:(?:chance of evading|evasion).*?&.*?damage reduction rate|damage reduction rate.*?&.*?(?:chance of evading|chance to evade|evasion)|chance of performing a critical hit.*?&.*?(?:damage reduction rate|chance of evading)).*?(\d+)%",
    re.IGNORECASE,
)
_TC_DR_RE = re.compile(
    r"(?:damage reduction (?:rate\s*(?:,|&)[^\d%]*|rate|of)?|reduces? damage(?: received)? by|damage received\s*-\s*)\s*(\d+)%",
    re.IGNORECASE,
)
_TC_UP_TO_DR_RE = re.compile(r"damage reduction[^)]*\(up to (\d+)%\)", re.IGNORECASE)
_TC_EVADE_UP_TO_RE = re.compile(r"evad\w*[^)]*\(up to (\d+)%\)", re.IGNORECASE)
_TC_DUAL_ORB_RE = re.compile(
    r"(\d+)\s+or\s+more\s+ki\s+spheres?\s+obtained,\s*or\s+when\s+(\d+)\s+or\s+more\s+(extreme|super)\s+class\s+allies\s+are\s+on\s+the\s+team",
    re.IGNORECASE,
)
_TC_ALL_CLASS_RE = re.compile(
    r"when\s+all\s+allies\s+are\s+(extreme|super)\s+class\s+characters",
    re.IGNORECASE,
)
_TC_CLASS_COUNT_RE = re.compile(
    r"(?:when\s+)?(\d+)\s+or\s+more\s+(extreme|super)\s+class\s+allies\s+are\s+on\s+the\s+team",
    re.IGNORECASE,
)
_TC_TURN_ALLIES_RE = re.compile(
    r"when\s+there\s+are\s+(\d+)\s*(?:(extreme|super)\s+class)?\s*(?:.*Category\s+)?allies\s+attacking\s+in\s+the\s+same\s+turn",
    re.IGNORECASE,
)
_TC_CAT_COUNT_RE = re.compile(
    r"(?:when\s+)?(\d+)\s+or\s+more(?:\s+extreme|\s+super)?\s+(?:.*Category\s+)?allies\s+are\s+on\s+the\s+team",
    re.IGNORECASE,
)
_TC_ANOTHER_CAT_RE = re.compile(
    r"when\s+there\s+(?:is|are)\s+(?:another|an?)\s+(?:.*Category\s+ally\s+)?(on\s+the\s+team|attacking\s+in\s+the\s+same\s+turn|upon\s+the\s+character's\s+entry)",
    re.IGNORECASE,
)
_TC_PER_NAME_RE = re.compile(
    r'per\s+(?:"[^"]+"\s+Category\s+)?ally\s+whose\s+name\s+includes\s+"([^"]+)"',
    re.IGNORECASE,
)
_TC_WHEN_NAME_RE = re.compile(
    r'when\s+there\s+is\s+(?:another\s+|an\s+)?ally\s+whose\s+name\s+includes\s+"([^"]+)"',
    re.IGNORECASE,
)
_TC_OR_WHEN_SPLIT_RE = re.compile(r",\s*or\s+(?=when\b)", re.IGNORECASE)
_TC_SELF_DEF_RE = re.compile(r"(?<!-)\b(?:atk\s*(?:&|and)\s*)?def\s*\+?\s*(\d+)%", re.IGNORECASE)
_TC_KI_ORB_RE = re.compile(
    r"\bki\s*\+(\d+)\s+(?:with\s+at\s+least\s+1\s+ki\s+sphere|(?:per|for\s+every|for\s+each)\s+(?:type\s+|rainbow\s+)?ki\s+sphere)",
    re.IGNORECASE,
)
_TC_ALLY_SUP_DEF_RE = re.compile(
    r"(?:allies['\u2019]?\s*(?:ki\s*\+\d+\s+and\s+)?(?:atk\s*(?:&|and)\s*)?def\s*\+?\s*(\d+)%|(?:additional\s+)?(?:atk\s*(?:&|and)\s*)?def\s*\+?\s*(\d+)%\s+for\s+(?:all\s+allies|characters\s+who|\"[^\"]+\"\s+category\s+allies))",
    re.IGNORECASE,
)


def _extract_team_block_extras(
    raw_bullet: str,
    bullet_clean: str,
    bullet_lower: str,
) -> tuple[int, bool, int, bool, int]:
    """Extracts (self_def_pct, is_on_receive_def, ki_orb_bonus, grants_add_sa, ally_sup_pct)."""
    raw_low = raw_bullet.lower()
    is_once = (
        any(p in raw_low for p in ONCE_ONLY_PATTERNS) and "{passiveimg:forever}" not in raw_low
    )
    ki_orb = 0
    if not is_once and (m_ki := _TC_KI_ORB_RE.search(bullet_clean)):
        ki_orb = int(m_ki.group(1))
    add_sa = not is_once and "launches an additional super attack" in bullet_lower
    ally_sup = 0
    for m_sup in _TC_ALLY_SUP_DEF_RE.finditer(bullet_clean):
        ally_sup += int(m_sup.group(1) or m_sup.group(2) or 0)
    ally_sup = min(80, ally_sup)

    self_def = 0
    on_recv_def = False
    if (
        not is_once
        and ally_sup == 0
        and not is_ally_targeted_defense_line(bullet_lower)
        and "allies" not in bullet_lower
        and "for characters" not in bullet_lower
        and "enemy's def" not in bullet_lower
        and "lowers" not in bullet_lower
        and "chance of def" not in bullet_lower
    ):
        for m_def in _TC_SELF_DEF_RE.finditer(bullet_clean):
            self_def = max(self_def, int(m_def.group(1)))
        if self_def > 0 and any(p in bullet_lower for p in ON_HIT_PATTERNS):
            on_recv_def = True
    return self_def, on_recv_def, ki_orb, add_sa, ally_sup


def _parse_single_team_conditional_block(
    h: str, body: str, *, or_group_id: int = 0
) -> ParsedTeamBuff | None:
    h_lower = h.lower()
    if not any(w in h_lower for w in ("allies", "ally", "extreme class", "super class")):
        return None

    cats = tuple(QUOTED_STR_RE.findall(h))
    is_same_turn = "attacking in the same turn" in h_lower or "on the same turn" in h_lower
    dr = dodge = per_ally_dr = per_ally_dodge = max_dr = max_dodge = 0
    def_pct = ki_orb_bonus = ally_sup_pct = 0
    guard = pre_atk_only_dr = has_non_pre_atk_dr = on_recv_def = add_sa = False

    raw_bullets = [" ".join(b.split()) for b in _TC_BULLET_SPLIT_RE.split(body.strip())]
    for raw_b in raw_bullets:
        bullet = " ".join(ANY_TAG_RE.sub("", raw_b).split())
        bullet_lower = bullet.lower()
        b_def, b_recv, b_ki, b_sa, b_sup = _extract_team_block_extras(raw_b, bullet, bullet_lower)
        if b_def > def_pct:
            def_pct = b_def
            on_recv_def = b_recv
        ki_orb_bonus += b_ki
        add_sa = add_sa or b_sa
        ally_sup_pct = max(ally_sup_pct, b_sup)

        if (
            any(g in bullet_lower for g in GUARD_PHRASES)
            and "chance of guarding" not in bullet_lower
        ):
            guard = True
        is_per_ally = bool(
            _TC_PER_ALLY_RE.search(bullet_lower)
            or _TC_FOR_EACH_ALLY_RE.search(bullet_lower)
            or _TC_PER_RE.search(h_lower)
        )
        is_bullet_pre_atk = any(p in bullet_lower or p in h_lower for p in PRE_ATTACK_PATTERNS)
        found_bullet_dr = False
        for val_s in _TC_JOINT_DR_DODGE_RE.findall(bullet):
            val = int(val_s)
            found_bullet_dr = True
            if is_per_ally:
                per_ally_dr = max(per_ally_dr, val)
                per_ally_dodge = max(per_ally_dodge, val)
            else:
                dr = max(dr, val)
                dodge = max(dodge, val)
        for d in _TC_DR_RE.findall(bullet):
            val = int(d)
            found_bullet_dr = True
            if is_per_ally:
                per_ally_dr = max(per_ally_dr, val)
            else:
                dr = max(dr, val)
        if found_bullet_dr:
            if is_bullet_pre_atk:
                pre_atk_only_dr = True
            else:
                has_non_pre_atk_dr = True
        if up_to_dr := _TC_UP_TO_DR_RE.search(bullet):
            max_dr = int(up_to_dr.group(1))
        if any(k in bullet_lower for k in ("evad", "evasion", "dodge")):
            line_dodge = (
                70
                if "great chance" in bullet_lower
                else (
                    50
                    if "high chance" in bullet_lower
                    else (
                        30
                        if ("medium chance" in bullet_lower or "med chance" in bullet_lower)
                        else (
                            100
                            if (
                                "guaranteed to evade" in bullet_lower
                                or "guaranteed evasion" in bullet_lower
                            )
                            else 0
                        )
                    )
                )
            )
            for pattern in (PCT_EVADING_RE, EVADE_RATE_RE):
                for m in pattern.finditer(bullet):
                    line_dodge = max(line_dodge, int(m.group(1)))
            for m in _TC_EVADE_UP_TO_RE.finditer(bullet):
                max_dodge = max(max_dodge, int(m.group(1)))
            if is_per_ally:
                per_ally_dodge = max(per_ally_dodge, line_dodge)
            else:
                dodge = max(dodge, line_dodge)

    if not (
        dr
        or guard
        or dodge
        or per_ally_dr
        or per_ally_dodge
        or def_pct
        or ki_orb_bonus
        or add_sa
        or ally_sup_pct
    ):
        return None
    eff_pre_atk_dr = pre_atk_only_dr and not has_non_pre_atk_dr
    extra_kw: dict[str, Any] = {
        "is_pre_attack_only_dr": eff_pre_atk_dr,
        "def_percent": def_pct,
        "is_on_receive_def": on_recv_def,
        "ki_with_orb_bonus": ki_orb_bonus,
        "grants_additional_sa": add_sa,
        "ally_support_pct": ally_sup_pct,
        "or_group_id": or_group_id,
    }
    if m_dual := _TC_DUAL_ORB_RE.search(h):
        return ParsedTeamBuff(
            "dual_orb_class",
            req_class=m_dual.group(3).title(),
            min_allies=int(m_dual.group(2)),
            has_orb_alternative=True,
            orb_count=int(m_dual.group(1)),
            dr_percent=dr,
            has_guard=guard,
            dodge_percent=dodge,
            **extra_kw,
        )
    if m_all := _TC_ALL_CLASS_RE.search(h):
        return ParsedTeamBuff(
            "all_class",
            req_class=m_all.group(1).title(),
            req_categories=cats,
            all_allies=True,
            dr_percent=dr,
            has_guard=guard,
            dodge_percent=dodge,
            **extra_kw,
        )
    if m_cls := _TC_CLASS_COUNT_RE.search(h):
        return ParsedTeamBuff(
            "class_count",
            req_class=m_cls.group(2).title(),
            min_allies=int(m_cls.group(1)),
            dr_percent=dr,
            has_guard=guard,
            dodge_percent=dodge,
            **extra_kw,
        )
    if m_turn := _TC_TURN_ALLIES_RE.search(h):
        return ParsedTeamBuff(
            "turn_allies",
            req_class=m_turn.group(2).title() if m_turn.group(2) else None,
            req_categories=cats,
            min_allies=int(m_turn.group(1)),
            same_turn=True,
            dr_percent=dr,
            has_guard=guard,
            dodge_percent=dodge,
            **extra_kw,
        )
    if (m_cat := _TC_CAT_COUNT_RE.search(h)) and cats:
        return ParsedTeamBuff(
            "category_count",
            req_categories=cats,
            min_allies=int(m_cat.group(1)),
            dr_percent=dr,
            has_guard=guard,
            dodge_percent=dodge,
            **extra_kw,
        )
    if (_TC_ANOTHER_CAT_RE.search(h) or "when there is another" in h_lower) and cats:
        return ParsedTeamBuff(
            "another_category",
            req_categories=cats,
            min_allies=1,
            same_turn=is_same_turn,
            dr_percent=dr,
            has_guard=guard,
            dodge_percent=dodge,
            **extra_kw,
        )
    if m_wname := _TC_WHEN_NAME_RE.search(h):
        return ParsedTeamBuff(
            "another_category",
            name_substr=m_wname.group(1),
            req_categories=cats,
            min_allies=1,
            same_turn=is_same_turn,
            dr_percent=dr,
            has_guard=guard,
            dodge_percent=dodge,
            **extra_kw,
        )
    if m_name := _TC_PER_NAME_RE.search(h):
        return ParsedTeamBuff(
            "per_name",
            name_substr=m_name.group(1),
            req_categories=cats,
            per_ally_dr=per_ally_dr,
            per_ally_dodge=per_ally_dodge,
            max_dr=max_dr,
            max_dodge=max_dodge,
            **extra_kw,
        )
    if "per " in h_lower and cats:
        return ParsedTeamBuff(
            "per_category",
            req_categories=cats,
            per_ally_dr=per_ally_dr,
            per_ally_dodge=per_ally_dodge,
            max_dr=max_dr,
            max_dodge=max_dodge,
            **extra_kw,
        )
    return None


def parse_team_conditional_buff_data(raw_text: str) -> tuple[ParsedTeamBuff, ...]:
    """Parses defensive buffs gated by team composition into immutable data tuples."""
    if not raw_text:
        return ()
    blocks = SECTION_SPLIT_RE.split(raw_text)
    buffs: list[ParsedTeamBuff] = []
    next_group_id = 1
    for i in range(1, len(blocks), 2):
        h = " ".join(blocks[i].split())
        body = blocks[i + 1].strip() if i + 1 < len(blocks) else ""
        if not _TC_DUAL_ORB_RE.search(h) and len(sub_headers := _TC_OR_WHEN_SPLIT_RE.split(h)) > 1:
            sub_buffs = [
                sb
                for sh in sub_headers
                if (
                    sb := _parse_single_team_conditional_block(
                        sh.strip(), body, or_group_id=next_group_id
                    )
                )
            ]
            if sub_buffs:
                buffs.extend(sub_buffs)
                if len(sub_buffs) > 1:
                    next_group_id += 1
                continue
        if parsed := _parse_single_team_conditional_block(h, body):
            buffs.append(parsed)
    return tuple(buffs)


def parse_sa_tags_data(sa_text: str) -> ParsedSATags:
    """Parses Super Attack text to extract stacking, turn limits, AoE, debuffs, and SA guard/dodge."""
    if not sa_text or not sa_text.strip():
        return ParsedSATags()

    text = sa_text.lower()
    clean_sa = _SA_TURN_LIMIT_STRIP_RE.sub("", text)
    stacks_def = bool(SA_STACKS_DEF_RE_1.search(clean_sa) or _SA_STACKS_DEF_RE_2.search(clean_sa))
    stacks_atk = bool(_SA_STACKS_ATK_RE_1.search(clean_sa) or _SA_STACKS_ATK_RE_2.search(clean_sa))

    def_turns = atk_turns = 0
    if m_def := (_SA_DEF_TURNS_RE_1.search(text) or _SA_DEF_TURNS_RE_2.search(text)):
        with contextlib.suppress(ValueError):
            def_turns = int(m_def.group(1))
    if m_atk := (_SA_ATK_TURNS_RE_1.search(text) or _SA_ATK_TURNS_RE_2.search(text)):
        with contextlib.suppress(ValueError):
            atk_turns = int(m_atk.group(1))

    sa_raw_dodge = parse_dodge_percentage_from_text(text)
    sa_effective_dodge = (
        0 if ("for 1 turn" in text or "causes ultimate damage" in text) else sa_raw_dodge
    )
    return ParsedSATags(
        stacks_def=stacks_def,
        stacks_atk=stacks_atk,
        raise_def_turns=def_turns,
        raise_atk_turns=atk_turns,
        is_aoe=bool(AOE_RE.search(text)),
        lowers_enemy_atk=bool(LOWERS_ATK_RE.search(text)),
        has_sa_guard=bool(GLOBAL_GUARD_RE.search(text)),
        sa_raw_dodge=sa_raw_dodge,
        sa_effective_dodge=sa_effective_dodge,
    )


def _strip_excluded_leader_clauses(text: str) -> str:
    return re.sub(r"\([^)]*\bexcluded\b[^)]*\)", "", text, flags=re.IGNORECASE)


def _parse_leader_boost_pct(base_part: str) -> tuple[int, int]:
    base_pct = 0
    if match_atk_def := re.search(
        r"(?:atk\s*(?:and|&)\s*def|def\s*(?:and|&)\s*atk|hp,\s*atk\s*(?:and|&)\s*def)\s*\+\s*(\d{2,3})%",
        base_part,
        re.IGNORECASE,
    ):
        with contextlib.suppress(ValueError):
            base_pct = int(match_atk_def.group(1))
    elif match_stat := re.search(r"(?:atk|def)\s*\+\s*(\d{2,3})%", base_part, re.IGNORECASE):
        with contextlib.suppress(ValueError):
            base_pct = int(match_stat.group(1))
    elif match_base := re.search(r"(\d{2,3})%", base_part):
        with contextlib.suppress(ValueError):
            base_pct = int(match_base.group(1))

    hp_pct = base_pct
    if match_hp := re.search(r"hp\s*\+\s*(\d{2,3})%", base_part, re.IGNORECASE):
        with contextlib.suppress(ValueError):
            hp_pct = int(match_hp.group(1))
    return base_pct, hp_pct


def _match_leader_category_ids(fragment: str, cat_lookup: list[tuple[int, str]]) -> list[int]:
    if not fragment or not cat_lookup:
        return []
    frag_clean = _strip_excluded_leader_clauses(fragment)
    quoted = [q.lower().strip() for q in QUOTED_STR_RE.findall(frag_clean)]
    frag_lower = frag_clean.lower()
    matched: list[int] = []
    for cid_int, c_name_lower in cat_lookup:
        if (
            c_name_lower in quoted
            or (not quoted and re.search(rf"\b{re.escape(c_name_lower)}\s+category\b", frag_lower))
        ) and cid_int not in matched:
            matched.append(cid_int)
    return matched


def parse_leader_spec_data(
    leader_text: str,
    categories_catalog: list[dict[str, Any]] | None = None,
) -> ParsedLeaderSpec:
    """Parses Leader Skill text into structured branch/boost tuples."""
    if not leader_text:
        return ParsedLeaderSpec()

    lead_clean = " ".join(leader_text.split()).strip()
    cat_lookup: list[tuple[int, str]] = []
    if isinstance(categories_catalog, list):
        for raw_cat in categories_catalog:
            c_name, c_id = raw_cat.get("name"), raw_cat.get("id")
            if isinstance(c_name, str) and c_name and c_id is not None:
                with contextlib.suppress(ValueError, TypeError):
                    cat_lookup.append((int(c_id), c_name.lower().strip()))

    raw_branches = [b.strip() for b in lead_clean.split(";") if b.strip()]
    cat_branches: list[tuple[list[int], list[int], int, int, int]] = []
    for b_text in raw_branches:
        if re.match(r"^or\s+", b_text, re.IGNORECASE) and not QUOTED_STR_RE.search(b_text):
            continue
        b_parts = re.split(
            r"plus an (?:additional|extra)|plus (?:additional|extra)",
            b_text,
            flags=re.IGNORECASE,
        )
        b_base, b_extra = b_parts[0], (b_parts[1] if len(b_parts) > 1 else "")
        b_base_pct, b_hp_pct = _parse_leader_boost_pct(b_base)
        b_extra_pct = 0
        if b_extra:
            if m_ex := re.search(
                r"(?:atk\s*(?:and|&)\s*def|def\s*(?:and|&)\s*atk|hp,\s*atk\s*(?:and|&)\s*def|atk|def)?\s*\+\s*(\d{1,3})%",
                b_extra,
                re.IGNORECASE,
            ):
                with contextlib.suppress(ValueError):
                    b_extra_pct = int(m_ex.group(1))
            elif m_ex2 := re.search(r"(\d{1,3})%", b_extra):
                with contextlib.suppress(ValueError):
                    b_extra_pct = int(m_ex2.group(1))
            else:
                b_extra_pct = 30
        b_main_ids = _match_leader_category_ids(b_base, cat_lookup)
        b_extra_ids = _match_leader_category_ids(b_extra, cat_lookup) if b_extra else []
        if b_main_ids or b_extra_ids or len(raw_branches) == 1:
            cat_branches.append((b_main_ids, b_extra_ids, b_base_pct, b_extra_pct, b_hp_pct))

    main_category_ids: list[int] = []
    extra_category_ids: list[int] = []
    category_base_boosts: dict[int, float] = {}
    extra_eligible_main_category_ids: list[int] = []
    for b_main_ids, b_extra_ids, b_base_pct, b_extra_pct, _ in cat_branches:
        for cid in b_main_ids:
            if cid not in main_category_ids:
                main_category_ids.append(cid)
            category_base_boosts[cid] = max(category_base_boosts.get(cid, 0.0), float(b_base_pct))
            if b_extra_ids and b_extra_pct > 0 and cid not in extra_eligible_main_category_ids:
                extra_eligible_main_category_ids.append(cid)
        for cid in b_extra_ids:
            if cid not in extra_category_ids:
                extra_category_ids.append(cid)

    branches_with_main = [b for b in cat_branches if b[0]]
    if len(branches_with_main) <= 1:
        if branches_with_main:
            _, _, base_pct, extra_pct, hp_pct = branches_with_main[0]
        elif cat_branches:
            _, _, base_pct, extra_pct, hp_pct = cat_branches[0]
        else:
            base_pct, hp_pct = _parse_leader_boost_pct(lead_clean)
            extra_pct = 0
        category_base_boosts, extra_eligible_main_category_ids = {}, []
    else:
        extra_branches = [b for b in branches_with_main if b[1] and b[3] > 0]
        if extra_branches:
            base_pct = min(b[2] for b in extra_branches)
            extra_pct = max(0, max(b[2] + b[3] for b in branches_with_main) - base_pct)
        else:
            base_pct, extra_pct, extra_eligible_main_category_ids = (
                max(b[2] for b in branches_with_main),
                0,
                [],
            )
        hp_pct = max(b[4] for b in branches_with_main)

    sub_elements: list[int] = []
    lead_lower = lead_clean.lower()
    if "all types" in lead_lower:
        sub_elements.extend(range(25))
    elif "super class" in lead_lower or "super type" in lead_lower:
        sub_elements.extend((10, 11, 12, 13, 14))
    elif "extreme class" in lead_lower or "extreme type" in lead_lower:
        sub_elements.extend((20, 21, 22, 23, 24))

    for t_str, (all_eids, super_eid, extreme_eid) in {
        "agl": ([0, 10, 20], 10, 20),
        "teq": ([1, 11, 21], 11, 21),
        "int": ([2, 12, 22], 12, 22),
        "str": ([3, 13, 23], 13, 23),
        "phy": ([4, 14, 24], 14, 24),
    }.items():
        if f"super {t_str}" in lead_lower and super_eid not in sub_elements:
            sub_elements.append(super_eid)
        if f"extreme {t_str}" in lead_lower and extreme_eid not in sub_elements:
            sub_elements.append(extreme_eid)
        if (
            f"{t_str} type" in lead_lower
            and f"super {t_str}" not in lead_lower
            and f"extreme {t_str}" not in lead_lower
        ):
            for eid in all_eids:
                if eid not in sub_elements:
                    sub_elements.append(eid)

    sub_boost_pct = 0
    sub_clause_match = re.search(r";\s*or\s+([^;\n]+)", lead_clean, re.IGNORECASE)
    if sub_clause_match and not QUOTED_STR_RE.search(sub_clause_match.group(1)):
        if m_sub := re.search(r"(\d{2,3})%", sub_clause_match.group(1)):
            with contextlib.suppress(ValueError):
                sub_boost_pct = int(m_sub.group(1))
    elif not main_category_ids and sub_elements:
        if m_elem := re.search(
            r"(?:all types|super class|extreme class|super type|extreme type|[a-z]{3}\s+type)[^;\n]*?(\d{2,3})%",
            lead_lower,
        ):
            with contextlib.suppress(ValueError):
                sub_boost_pct = int(m_elem.group(1))
        else:
            sub_boost_pct = 0
            sub_elements.clear()

    if not main_category_ids and not sub_elements:
        base_pct = extra_pct = hp_pct = 0

    return ParsedLeaderSpec(
        main_category_ids=tuple(main_category_ids),
        extra_category_ids=tuple(extra_category_ids),
        sub_elements_classes=tuple(sub_elements),
        base_boost_pct=float(base_pct),
        extra_boost_pct=float(extra_pct),
        sub_boost_pct=float(sub_boost_pct),
        hp_stat_pct=float(hp_pct),
        atk_stat_pct=float(base_pct),
        def_stat_pct=float(base_pct),
        category_base_boosts=tuple(sorted(category_base_boosts.items())),
        extra_eligible_main_category_ids=tuple(extra_eligible_main_category_ids),
    )


__all__ = [
    "parse_leader_spec_data",
    "parse_sa_tags_data",
    "parse_team_conditional_buff_data",
]
