"""Compiled text patterns, immutable snapshot types, and leaf clause helpers for Dokkan skills.

Pure standard-library leaf module shared by the unified skill parser without cycles.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from dokkan_eza_link_farmer.ai.parsers.mechanics_extractor import (
    GeneralizedMechanicsSnapshot,
)

DOMAIN_CONDITIONAL_PATTERNS: tuple[str, ...] = (
    "when the domain",
    "while a domain",
    "while the domain",
    "domain is active",
)

BEFORE_RECEIVING_PATTERNS: tuple[str, ...] = (
    "before receiving",
    "before taking an attack",
)

BUILDUP_ACTION_PATTERNS: tuple[str, ...] = (
    "for every super attack",
    "for each super attack",
    "with each super attack",
    "per super attack",
    "for every attack performed",
    "for each attack performed",
    "with each attack performed",
    "per attack performed",
    "for every attack evaded",
    "for each attack evaded",
    "with each attack evaded",
    "per attack evaded",
    "after receiving",
    "after guard is activated",
    "when guard is activated",
)

ON_HIT_PATTERNS: tuple[str, ...] = (
    "when receiving an attack",
    "after receiving an attack",
    "after receiving attack",
    "for every attack received",
    "for each attack received",
    "with each attack received",
    "per attack received",
    "when receiving a super attack",
    "when receiving a normal attack",
    "starting from the turn in which the character receives an attack",
    "starting from the turn in which the character receives a super attack",
    "when receiving damage",
    "after receiving damage",
)

ONCE_ONLY_PATTERNS: tuple[str, ...] = (
    "{passiveimg:once}",
    "(once only)",
    "once only",
)

SLOT_1_PATTERNS: tuple[str, ...] = (
    "as the 1st attacker in a turn",
    "as the 1st attacker",
    "in the 1st slot",
    "1st attacker in a turn",
    "1st slot",
)

_SLOT_2_ONLY: tuple[str, ...] = (
    "as the 2nd attacker in a turn",
    "as the 2nd attacker",
    "in the 2nd slot",
    "2nd attacker in a turn",
    "2nd slot",
)

_SLOT_3_ONLY: tuple[str, ...] = (
    "as the 3rd attacker in a turn",
    "as the 3rd attacker",
    "in the 3rd slot",
    "3rd attacker in a turn",
    "3rd slot",
)

_SLOT_2_3_SHARED: tuple[str, ...] = (
    "as the 2nd or 3rd attacker",
    "in the 2nd or 3rd slot",
    "2nd or 3rd attacker",
    "2nd or 3rd slot",
)

SLOT_2_PATTERNS: tuple[str, ...] = _SLOT_2_ONLY + _SLOT_2_3_SHARED
SLOT_3_PATTERNS: tuple[str, ...] = _SLOT_3_ONLY + _SLOT_2_3_SHARED

ALLY_CONDITIONAL_PATTERNS: tuple[str, ...] = (
    "allies attacking in the same turn",
    "when there are",
    "when there is another",
    "when there is an ally",
    "extreme class allies",
    "super class allies",
    "category ally",
    "category allies",
    "per ally",
    "for each ally",
    "on the team",
)

PRE_ATTACK_PATTERNS: tuple[str, ...] = (
    "before attacking",
    "before the character attacks",
    "before launching a super attack",
)

NAMED_DODGE_CHANCES: dict[str, int] = {
    "guaranteed": 100,
    "great": 70,
    "high": 50,
    "medium": 30,
    "med": 30,
    "rare": 20,
}

ANCHORED_DODGE_RE = re.compile(
    r"\b(guaranteed|great|high|medium|med|rare)\s+(?:chance\s+(?:of|to)|to)\s+"
    r"(?:(?:(?!\bchance\b|\bcritical\b|\bsuper attack\b|\badditional attack\b|\bstun\w*|\bseal\w*|\bguard\w*|\batk\b|\bdef\b|[.;\n,])[^.;\n,])*\b)?"
    r"(?:evad\w*|dodge\w*|evasion)",
    re.IGNORECASE,
)
UNCONDITIONAL_EVADE_RE = re.compile(
    r"(?<!chance of )(?<!chance to )(?<!great )(?<!high )(?<!medium )(?<!rare )(?<!med )(?<!guaranteed to )evades?\s+enemy(?:'s)?\s+attacks?",
    re.IGNORECASE,
)
PCT_EVADING_RE = re.compile(r"(\d+)%\s*chance of evading", re.IGNORECASE)
EVADE_RATE_RE = re.compile(
    r"(?:chance of evading|chance to evade|chance of dodging|chance to dodge|evasion rate)\s*(?:enemy(?:'s)?\s+attacks?)?\s*(?:&[^\d%]*|\([^)]*\))?\s*(?:rate\s*)?\+?\s*(\d+)%",
    re.IGNORECASE,
)
EVADE_UP_TO_RE = re.compile(r"(?:evad\w*|dodge\w*)[^.\n\*\-]{0,60}\(up to (\d+)%\)", re.IGNORECASE)

SECTION_SPLIT_RE = re.compile(r"\*([^*]+)\*")
PASSIVE_IMG_RE = re.compile(r"\{passiveimg:[^}]*\}", re.IGNORECASE)
ANY_TAG_RE = re.compile(r"\{[^}]+\}")
ALLY_FOR_RE = re.compile(r"\bfor\s+(?:all\s+|category\s+)?allies\b")
ALLY_QUOTED_FOR_RE = re.compile(r'\bfor\s+"[^"]+"(?!\s+category\s+enem)')
ALLY_POSSESSIVE_DEF_RE = re.compile(
    r"\ballies'\s+(?:guard|damage reduction|chance of evad|evasion|dodge)"
)
ALLY_STATS_RE = re.compile(
    r"\ballies['\u2019]?\s*(?:\w+\s+)*(?:ki\b|atk\b|def\b|stats?\b|guard|damage|chance|evad|dodge)"
)
CLASS_ALLY_RE = re.compile(r"\b(?:super|extreme)\s+class\s+all(?:y|ies)\b")
TURN_RANGE_RE = re.compile(r"\bfor\s+[1-7]\s+turns?\b|\bwithin\s+the\b")
QUOTED_STR_RE = re.compile(r'"([^"]+)"')

SOT_DEF_PCT_RE = re.compile(r"(?<!-)\bdef\b\s*(?:\+|by\s+)?(\d+)\s*%", re.IGNORECASE)
SOT_HEADER_ALLOWED_RE = re.compile(
    r"^(?:basic\s+effects?(?:\(s\))?|(?:at\s+the\s+)?start\s+of\s+(?:the\s+)?(?:turn|battle)(?:\s+effects?)?)?$"
)
SOT_COND_SPLIT_RE = re.compile(
    r",\s*(?=(?:plus\s+(?:an\s+additional\s+)?|and\s+)?[^,]*"
    r"(?:\bwhen\b|\bafter\b|\bwhile\b|\bif\b|\bbefore\b|\bper\b|\bfor\s+(?:every|each|allies)\b"
    r"|\bwith\s+\d+|\bas\s+the\b|\bagainst\b))"
)

SOT_DISQUALIFYING_PHRASES: tuple[str, ...] = (
    "when attacking",
    "upon attacking",
    "when performing",
    "after attacking",
    "before attacking",
    "before the character attacks",
    "before launching",
    "or more ki",
    "when ki is",
    "when receiving",
    "after receiving",
    "before receiving",
    "before taking an attack",
    "for every ",
    "for each ",
    "with each ",
    "per ki sphere",
    "per rainbow",
    "ki sphere",
    "spheres obtained",
    "when guard is activated",
    "after guard is activated",
    "when evading",
    "attack evaded",
    "when the domain",
    "while a domain",
    "while the domain",
    "domain is active",
    "when activating the active skill",
    "active skill",
    "reversible exchange",
    "after exchange",
    "when exchanged",
    "when switching",
    "standby",
    "revival",
    "revive",
    "when facing",
    "when there is a",
    "when there is another",
    "when there are",
    "category enemy",
    "category enemies",
    "class enemy",
    "class enemies",
    "enemy's",
    "enemies'",
    "lowers",
    "reduces def",
    "def -",
    "when hp is",
    "whenever hp is",
    "if hp is",
    "at the end of turn",
    "starting from",
    "up to ",
    "chance of",
    "chance to",
    "1st attacker",
    "2nd attacker",
    "3rd attacker",
    "2nd or 3rd",
    "1st slot",
    "2nd slot",
    "3rd slot",
    "2nd or 3rd slot",
    "allies attacking",
    "for allies",
    "(self excluded)",
)

ENEMY_COUNT_RE = re.compile(r"\bwhen facing\s+\d+\s+or\s+(?:more|less|fewer)\s+enem(?:y|ies)\b")
FOR_QUOTED_RE = re.compile(r'\bfor\s+"[^"]+"')
CAT_ALLY_QUOTED_RE = re.compile(r'"[^"]+"\s+category\s+all(?:y|ies)\b')
ENEMY_CLASS_RE = re.compile(r"(extreme|super)\s+class", re.IGNORECASE)

GUARD_PHRASES: tuple[str, ...] = (
    "guards all attacks",
    "guards against all attacks",
    "all attacks guarded",
    "guaranteed to guard",
)
SPHERE_TOKENS: tuple[str, ...] = (
    "ki sphere",
    "ki spheres",
    "rainbow ki sphere",
    "spheres obtained",
    "collecting",
)
DEF_EFFECT_TOKENS: tuple[str, ...] = (
    "damage reduction",
    "reduces damage",
    "damage received",
    "guards all",
    "guards against all",
    "all attacks guarded",
    "guaranteed to guard",
    "evad",
    "evasion",
    "dodge",
)
ORB_GUARD_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"damage reduction"),
    re.compile(r"reduces damage"),
    re.compile(r"damage received"),
    re.compile(r"guard"),
    re.compile(r"evad"),
    re.compile(r"dodge"),
)


@dataclass(frozen=True, slots=True)
class ParsedTeamBuff:
    condition_type: str
    req_class: str | None = None
    req_categories: tuple[str, ...] = ()
    min_allies: int = 0
    all_allies: bool = False
    same_turn: bool = False
    has_orb_alternative: bool = False
    orb_count: int = 0
    dr_percent: int = 0
    is_pre_attack_only_dr: bool = False
    has_guard: bool = False
    dodge_percent: int = 0
    def_percent: int = 0
    is_on_receive_def: bool = False
    ki_with_orb_bonus: int = 0
    grants_additional_sa: bool = False
    ally_support_pct: int = 0
    per_ally_dr: int = 0
    per_ally_dodge: int = 0
    max_dr: int = 0
    max_dodge: int = 0
    name_substr: str = ""
    or_group_id: int = 0


@dataclass(frozen=True, slots=True)
class ParsedSATags:
    stacks_def: bool = False
    stacks_atk: bool = False
    raise_def_turns: int = 0
    raise_atk_turns: int = 0
    is_aoe: bool = False
    lowers_enemy_atk: bool = False
    has_sa_guard: bool = False
    sa_raw_dodge: int = 0
    sa_effective_dodge: int = 0


@dataclass(frozen=True, slots=True)
class ParsedLeaderSpec:
    main_category_ids: tuple[int, ...] = ()
    extra_category_ids: tuple[int, ...] = ()
    sub_elements_classes: tuple[int, ...] = ()
    base_boost_pct: float = 170.0
    extra_boost_pct: float = 30.0
    sub_boost_pct: float = 0.0
    hp_stat_pct: float = 170.0
    atk_stat_pct: float = 170.0
    def_stat_pct: float = 170.0
    category_base_boosts: tuple[tuple[int, float], ...] = ()
    extra_eligible_main_category_ids: tuple[int, ...] = ()


@dataclass(frozen=True, slots=True)
class ParsedPassiveSnapshot:
    sot_def_pct: int = 0
    max_dr: int = 0
    dr_base_for_tags: int = 0
    permanent_dr: int = 0
    pre_hit_dr: int = 0
    is_dr_permanent: bool = False
    dr_turns_limit: int | None = None
    has_guard: bool = False
    has_tag_guard: bool = False
    pre_hit_guard: bool = False
    is_guard_permanent: bool = False
    is_guard_unconditional: bool = False
    guard_turns_limit: int | None = None
    has_domain_guard: bool = False
    has_domain_only_guard: bool = False
    has_orb_conditional_defense: bool = False
    has_orb_conditional_dr: bool = False
    has_orb_conditional_dodge: bool = False
    has_orb_conditional_guard: bool = False
    is_orb_hungry: bool = False
    has_on_hit_defense: bool = False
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
    has_slot_1_only_guard: bool = False
    has_slot_1_only_dr: bool = False
    has_slot_2_3_guard: bool = False
    has_slot_2_3_buff: bool = False
    has_slot_1_buff: bool = False
    has_slot_2_buff: bool = False
    has_slot_3_buff: bool = False
    is_slot_1_or_3_only: bool = False
    slot_1_dr: int = 0
    slot_1_dodge: int = 0
    slot_3_dr: int = 0
    slot_3_dodge: int = 0
    has_enemy_conditional_defense: bool = False
    enemy_conditional_categories: tuple[str, ...] = ()
    enemy_conditional_classes: tuple[str, ...] = ()
    enemy_conditional_dr: int = 0
    enemy_conditional_guard: bool = False
    enemy_conditional_dodge: int = 0
    has_dodge: bool = False
    base_dodge: int = 0
    max_dodge: int = 0
    is_dodge_permanent: bool = False
    dodge_turns_limit: int | None = None
    has_revive: bool = False
    has_taunt: bool = False
    has_support: bool = False
    has_standby: bool = False
    has_domain: bool = False
    has_orb_changing: bool = False
    has_rainbow_orb_changing: bool = False
    slot1_viable: bool = False
    has_active_skill: bool = False
    has_additionals_or_crit: bool = False
    is_aoe: bool = False
    lowers_enemy_atk: bool = False
    stacks_def: bool = False
    raises_def_on_sa: bool = False
    stacks_atk: bool = False
    raise_def_turns: int = 0
    raise_atk_turns: int = 0
    sa_raw_dodge: int = 0
    sa_effective_dodge: int = 0
    has_rng_guard_clause: bool = False
    has_disables_enemy_guard_only: bool = False
    has_normal_only_dr_clause: bool = False
    has_slot1_def_text_clause: bool = False
    has_slot1_guard_text: bool = False
    has_reversible_exchange: bool = False
    exchange_unlock_turn: int | None = None
    exchange_early_turn: int = 1
    exchange_from_entry_turn: bool = False
    exchange_unlock_categories: tuple[str, ...] = ()
    exchange_unlock_class: str | None = None
    exchange_unlock_min_allies: int = 1
    exchange_unlock_min_enemies: int = 0
    team_conditional_buffs: tuple[ParsedTeamBuff, ...] = ()
    mechanics: GeneralizedMechanicsSnapshot = field(default_factory=GeneralizedMechanicsSnapshot)


def split_sections_lower(text: str) -> list[tuple[str, str]]:
    """Splits `*Header*` markdown blocks into `(header_lower, content_lower)` tuples."""
    blocks = SECTION_SPLIT_RE.split(text)
    sections: list[tuple[str, str]] = [("", blocks[0].lower())]
    for i in range(1, len(blocks), 2):
        header = blocks[i].lower().strip()
        content = blocks[i + 1].lower().strip() if i + 1 < len(blocks) else ""
        sections.append((header, content))
    return sections


def join_continuation_lines(content: str) -> list[str]:
    """Joins wrapped passive lines onto their owning bullet (`- ...`)."""
    lines: list[str] = []
    for raw_line in content.split("\n"):
        stripped = raw_line.strip()
        if not stripped:
            continue
        if stripped.startswith("-") or not lines:
            lines.append(stripped)
        else:
            lines[-1] = f"{lines[-1]} {stripped}"
    return lines


def is_ally_targeted_defense_line(line_clean: str) -> bool:
    """Returns True when guard/DR/dodge on a line is granted to allies rather than self."""
    if ALLY_FOR_RE.search(line_clean) or ALLY_QUOTED_FOR_RE.search(line_clean):
        return True
    return bool(ALLY_POSSESSIVE_DEF_RE.search(line_clean))


def has_orb_conditional_defense_clause(text: str) -> bool:
    """Returns True only when DR, Guard, or Dodge is gated by Ki Spheres in the same clause."""
    if not text:
        return False
    for hdr, body in split_sections_lower(text.lower()):
        hdr_has_sphere = any(tok in hdr.strip() for tok in SPHERE_TOKENS)
        for line in body.splitlines():
            line_clean = line.strip()
            if not line_clean or is_ally_targeted_defense_line(line_clean):
                continue
            line_has_sphere = hdr_has_sphere or (
                any(tok in line_clean for tok in SPHERE_TOKENS)
                and "changes" not in line_clean
                and "ki +" not in line_clean.split("with")[0]
            )
            if line_has_sphere and any(d in line_clean for d in DEF_EFFECT_TOKENS):
                if "per ki sphere" in line_clean and not any(
                    p.search(line_clean) for p in ORB_GUARD_PATTERNS
                ):
                    continue
                return True
    return False


def parse_dodge_percentage_from_text(text: str) -> int:
    """Extracts dodge / evasion percentage anchored to dodge/evasion clauses."""
    clean_text = " ".join((text or "").lower().split())
    if not clean_text or not any(k in clean_text for k in ("evad", "evasion", "dodge")):
        return 0

    named = 0
    if (
        "guaranteed to evade" in clean_text
        or "guaranteed to dodge" in clean_text
        or "guaranteed evasion" in clean_text
    ):
        named = 100
    else:
        for m in ANCHORED_DODGE_RE.finditer(clean_text):
            named = max(named, NAMED_DODGE_CHANCES.get(m.group(1).lower(), 0))

    if UNCONDITIONAL_EVADE_RE.search(clean_text):
        named = max(named, 100)

    explicit_vals = [int(m.group(1)) for m in PCT_EVADING_RE.finditer(clean_text)]
    explicit_vals.extend(int(m.group(1)) for m in EVADE_RATE_RE.finditer(clean_text))
    explicit_vals.extend(int(m.group(1)) for m in EVADE_UP_TO_RE.finditer(clean_text))

    valid_explicit = [v for v in explicit_vals if v <= 100]
    if valid_explicit:
        return max(named, *valid_explicit)
    if named > 0:
        return named
    if any(
        k in clean_text
        for k in (
            "chance of evading",
            "chance to evade",
            "chance of dodging",
            "chance to dodge",
            "evasion",
        )
    ):
        return 30
    return 0


def extract_enemy_condition_targets(text_clean: str) -> tuple[bool, list[str], list[str]]:
    """Extracts enemy category/class conditions while ignoring enemy-count and ally-name clauses."""
    cleaned = ENEMY_COUNT_RE.sub("", text_clean)
    cleaned = FOR_QUOTED_RE.sub("", cleaned)
    cleaned = CAT_ALLY_QUOTED_RE.sub("", cleaned)

    has_enemy_word = "enemy" in cleaned or "enemies" in cleaned
    is_enemy_cond = any(
        p in cleaned for p in ("category enemy", "category enemies", "class enemy", "class enemies")
    ) or (
        has_enemy_word
        and ("when facing" in cleaned or "when there is a" in cleaned or "against" in cleaned)
    )

    if not is_enemy_cond:
        return False, [], []

    cats_found = [x.title() for x in QUOTED_STR_RE.findall(cleaned)]
    req_cats = [c for c in cats_found if "class" not in c.lower()]
    req_classes: list[str] = []
    if class_m := ENEMY_CLASS_RE.search(cleaned):
        req_classes.append(class_m.group(1).title())
    for c in cats_found:
        c_low = c.lower()
        if "extreme" in c_low and "Extreme" not in req_classes:
            req_classes.append("Extreme")
        elif "super" in c_low and "Super" not in req_classes:
            req_classes.append("Super")
    return True, req_cats, req_classes


def extract_sot_def_percent(passive_text: str) -> int:
    """Extracts unconditional Start-of-Turn / Basic-effect DEF % active pre-attack."""
    passive = passive_text or ""
    if not passive.strip():
        return 0

    total_sot_def = 0
    for header, content in split_sections_lower(passive):
        if not SOT_HEADER_ALLOWED_RE.match(" ".join(header.split())):
            continue
        for line in join_continuation_lines(content):
            cleaned_line = PASSIVE_IMG_RE.sub("", line)
            for chunk in cleaned_line.split(";"):
                chunk_clean = " ".join(chunk.split())
                if not chunk_clean:
                    continue
                if any(
                    p in chunk_clean for p in SOT_DISQUALIFYING_PHRASES[:6]
                ) and chunk_clean.startswith(
                    (
                        "when ",
                        "after ",
                        "if ",
                        "while ",
                        "before ",
                        "for ",
                        "with ",
                        "as ",
                        "against ",
                    )
                ):
                    continue
                for clause in SOT_COND_SPLIT_RE.split(chunk_clean):
                    clause_clean = " ".join(clause.split())
                    if not clause_clean or is_ally_targeted_defense_line(clause_clean):
                        continue
                    if ALLY_STATS_RE.search(clause_clean) or CLASS_ALLY_RE.search(clause_clean):
                        continue
                    if TURN_RANGE_RE.search(clause_clean):
                        continue
                    if any(p in clause_clean for p in SOT_DISQUALIFYING_PHRASES):
                        continue
                    if extract_enemy_condition_targets(clause_clean)[0]:
                        continue
                    for m in SOT_DEF_PCT_RE.finditer(clause_clean):
                        total_sot_def += int(m.group(1))
    return total_sot_def


GLOBAL_GUARD_RE = re.compile(r"guard(?:s|ing)?\s+(?:against\s+)?all")
AOE_RE = re.compile(
    r"(?:causes\s+(?:mass|destructive|colossal|mega-colossal|extreme|supreme)\s+damage\s+to\s+all\s+enemies|attacks\s+all\s+enemies|damage\s+to\s+all\s+enemies)"
)
LOWERS_ATK_RE = re.compile(
    r"(?:greatly\s+lowers?\s+atk|massively\s+lowers?\s+atk|lowers?\s+atk|reduces?\s+enemy(?:'s)?\s+atk)"
)
SA_STACKS_DEF_RE_1 = re.compile(r"raises\s+(?:atk\s*(?:and|&)\s*)?def")
SA_RAISES_DEF_SIMPLE_RE = re.compile(r"raises\s+def")
FOR_TURNS_RE = re.compile(r"for\s+(\d+)\s+turns?")
KI_REQ_RE = re.compile(r"(?:with\s+)?(\d+)\s+or\s+more\s+ki(?!\s+spheres?)\b", re.IGNORECASE)
ON_HIT_DEF_RE = re.compile(r"def\s*\+?\s*(\d+)%")
DR_VALUE_RE = re.compile(
    r"(?:damage reduction rate\s*(?:,|&)[^\d%]*|damage reduction (?:rate|of)?|damage received by(?:\s+up to)?|reduces damage(?: received)? by(?:\s+up to)?(?:\s+an additional)?|damage received\s*-\s*)\s*(\d+)%",
    re.IGNORECASE,
)
ALLY_GUARD_STRIP_RE = re.compile(
    r"guards?\s+(?:against\s+)?all(?:\s+attacks)?\s+for\s+(?:all\s+|category\s+)?allies[^\n.]*"
)
CHANCE_OF_GUARDING_RE = re.compile(r"chance\s+of\s+guarding")
RAINBOW_ORB_RES = (
    re.compile(r"changes?\s+.*to\s+rainbow\s+ki sphere"),
    re.compile(r"randomly changes?\s+.*to\s+rainbow"),
    re.compile(r"changes?\s+.*ki spheres?\s+(?:of\s+a\s+certain\s+type\s+)?to\s+rainbow"),
)
SUPPORT_TOKENS = (
    "allies' ki",
    "all allies' atk",
    "all allies' def",
    "allies' atk",
    "allies' def",
    "all allies ki",
    "allies ki",
    "allies atk",
    "allies def",
    "super class allies",
    "extreme class allies",
    "category allies",
    "for all allies",
    "to all allies",
    "for allies",
)
TAUNT_TOKENS = ("target of enemy", "directs enemy", "redirects enemy", "taunt")
ACTIVE_TOKENS = ("active skill", "can be activated", "ultimate attack")
ADD_CRIT_TOKENS = (
    "additional super attack",
    "launches an additional",
    "critical hit",
    "effective against all types",
)


__all__ = [
    "ACTIVE_TOKENS",
    "ADD_CRIT_TOKENS",
    "ALLY_CONDITIONAL_PATTERNS",
    "ALLY_GUARD_STRIP_RE",
    "ANCHORED_DODGE_RE",
    "ANY_TAG_RE",
    "AOE_RE",
    "BEFORE_RECEIVING_PATTERNS",
    "BUILDUP_ACTION_PATTERNS",
    "CHANCE_OF_GUARDING_RE",
    "DOMAIN_CONDITIONAL_PATTERNS",
    "DR_VALUE_RE",
    "EVADE_RATE_RE",
    "EVADE_UP_TO_RE",
    "FOR_TURNS_RE",
    "GLOBAL_GUARD_RE",
    "GUARD_PHRASES",
    "KI_REQ_RE",
    "LOWERS_ATK_RE",
    "ONCE_ONLY_PATTERNS",
    "ON_HIT_DEF_RE",
    "ON_HIT_PATTERNS",
    "PCT_EVADING_RE",
    "PRE_ATTACK_PATTERNS",
    "QUOTED_STR_RE",
    "RAINBOW_ORB_RES",
    "SA_RAISES_DEF_SIMPLE_RE",
    "SA_STACKS_DEF_RE_1",
    "SECTION_SPLIT_RE",
    "SLOT_1_PATTERNS",
    "SLOT_2_PATTERNS",
    "SLOT_3_PATTERNS",
    "SUPPORT_TOKENS",
    "TAUNT_TOKENS",
    "ParsedLeaderSpec",
    "ParsedPassiveSnapshot",
    "ParsedSATags",
    "ParsedTeamBuff",
    "extract_enemy_condition_targets",
    "extract_sot_def_percent",
    "has_orb_conditional_defense_clause",
    "is_ally_targeted_defense_line",
    "join_continuation_lines",
    "parse_dodge_percentage_from_text",
    "split_sections_lower",
]
