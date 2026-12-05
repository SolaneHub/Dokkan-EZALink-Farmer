"""Passive skill parsing, evasion extraction, and conditional defense calculations."""

from __future__ import annotations

import re
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from dokkan_eza_link_farmer.ai.card_models import TeamConditionalBuff


_NAMED_DODGE_CHANCES: dict[str, int] = {
    "guaranteed": 100,
    "great": 70,
    "high": 50,
    "medium": 30,
    "med": 30,
    "rare": 20,
}

_ANCHORED_DODGE_RE = re.compile(
    r"\b(guaranteed|great|high|medium|med|rare)\s+(?:chance\s+(?:of|to)|to)\s+"
    r"(?:(?:(?!\bchance\b|\bcritical\b|\bsuper attack\b|\badditional attack\b|\bstun\w*|\bseal\w*|\bguard\w*|\batk\b|\bdef\b|[.;\n,])[^.;\n,])*\b)?"
    r"(?:evad\w*|dodge\w*|evasion)",
    re.IGNORECASE,
)

DOMAIN_CONDITIONAL_PATTERNS = (
    "when the domain",
    "while a domain",
    "while the domain",
    "domain is active",
)

BEFORE_RECEIVING_PATTERNS = (
    "before receiving",
    "before taking an attack",
)

BUILDUP_ACTION_PATTERNS = (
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


def has_orb_conditional_defense_clause(text: str) -> bool:
    """Returns True only when DR, Guard, or Dodge is gated by Ki Spheres in the same section/line."""
    if not text:
        return False
    blocks = re.split(r"\*([^*]+)\*", text.lower())
    sections: list[tuple[str, str]] = [("", blocks[0])]
    if len(blocks) > 1:
        sections = [("", blocks[0])]
        for i in range(1, len(blocks), 2):
            hdr = blocks[i].strip()
            body = blocks[i + 1].strip() if i + 1 < len(blocks) else ""
            sections.append((hdr, body))

    sphere_tokens = (
        "ki sphere",
        "ki spheres",
        "rainbow ki sphere",
        "spheres obtained",
        "collecting",
    )
    def_tokens = (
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
    for hdr, body in sections:
        hdr_has_sphere = any(tok in hdr for tok in sphere_tokens)
        for line in body.splitlines():
            line_clean = line.strip()
            if not line_clean or is_ally_targeted_defense_line(line_clean):
                continue
            line_has_sphere = hdr_has_sphere or (
                any(tok in line_clean for tok in sphere_tokens)
                and "changes" not in line_clean
                and "ki +" not in line_clean.split("with")[0]
            )
            if line_has_sphere and any(d in line_clean for d in def_tokens):
                # Ignore pure Ki-per-orb or HP-recovery lines without defensive effect on the same clause
                if "per ki sphere" in line_clean and not any(
                    re.search(p, line_clean)
                    for p in (
                        r"damage reduction",
                        r"reduces damage",
                        r"damage received",
                        r"guard",
                        r"evad",
                        r"dodge",
                    )
                ):
                    continue
                return True
    return False


def parse_dodge_percentage_from_text(text: str) -> int:
    """Extracts dodge / evasion percentage anchored to dodge/evasion clauses."""
    clean_text = " ".join(text.lower().split())
    if not any(k in clean_text for k in ("evad", "evasion", "dodge")):
        return 0

    named = 0
    if (
        "guaranteed to evade" in clean_text
        or "guaranteed to dodge" in clean_text
        or "guaranteed evasion" in clean_text
    ):
        named = 100
    else:
        for m in _ANCHORED_DODGE_RE.finditer(clean_text):
            val = _NAMED_DODGE_CHANCES.get(m.group(1).lower(), 0)
            named = max(named, val)

    if re.search(
        r"(?<!chance of )(?<!chance to )(?<!great )(?<!high )(?<!medium )(?<!rare )(?<!med )(?<!guaranteed to )evades?\s+enemy(?:'s)?\s+attacks?",
        clean_text,
    ):
        named = max(named, 100)

    explicit_vals: list[int] = [
        int(m.group(1)) for m in re.finditer(r"(\d+)%\s*chance of evading", clean_text)
    ]
    explicit_vals.extend(
        int(m.group(1))
        for m in re.finditer(
            r"(?:chance of evading|chance to evade|chance of dodging|chance to dodge|evasion rate)\s*(?:enemy(?:'s)?\s+attacks?)?\s*(?:&[^\d%]*|\([^)]*\))?\s*(?:rate\s*)?\+?\s*(\d+)%",
            clean_text,
        )
    )
    explicit_vals.extend(
        int(m.group(1))
        for m in re.finditer(
            r"(?:evad\w*|dodge\w*)[^.\n\*\-]{0,60}\(up to (\d+)%\)",
            clean_text,
        )
    )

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


def is_ally_targeted_defense_line(line_clean: str) -> bool:
    """Returns True when guard/DR/dodge on a line is granted to allies rather than unconditionally self."""
    if re.search(r"\bfor\s+(?:all\s+|category\s+)?allies\b", line_clean):
        return True
    if re.search(r'\bfor\s+"[^"]+"(?!\s+category\s+enem)', line_clean):
        return True
    return bool(
        re.search(
            r"\ballies'\s+(?:guard|damage reduction|chance of evad|evasion|dodge)", line_clean
        )
    )


_SOT_DEF_PCT_RE = re.compile(
    r"(?<!-)\bdef\b\s*(?:\+|by\s+)?(\d+)\s*%",
    re.IGNORECASE,
)

_SOT_HEADER_ALLOWED_RE = re.compile(
    r"^(?:basic\s+effects?(?:\(s\))?|(?:at\s+the\s+)?start\s+of\s+(?:the\s+)?(?:turn|battle)(?:\s+effects?)?)?$"
)

_SOT_DISQUALIFYING_PHRASES = (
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

_SOT_COND_SPLIT_RE = re.compile(
    r",\s*(?=(?:plus\s+(?:an\s+additional\s+)?|and\s+)?[^,]*"
    r"(?:\bwhen\b|\bafter\b|\bwhile\b|\bif\b|\bbefore\b|\bper\b|\bfor\s+(?:every|each|allies)\b"
    r"|\bwith\s+\d+|\bas\s+the\b|\bagainst\b))"
)


def extract_sot_def_percent(passive_text: str) -> int:
    """Extract unconditional Start-of-Turn / Basic-effect DEF % active pre-attack.

    Excludes post-attack, Ki-gated, on-hit, orb-dependent, ally-support, Domain-only,
    enemy-conditional, and non-Turn-1 Exchange/Standby blocks.
    """
    passive = passive_text or ""
    if not passive.strip():
        return 0

    blocks = re.split(r"\*([^*]+)\*", passive)
    sections: list[tuple[str, str]] = []
    if len(blocks) == 1:
        sections.append(("", blocks[0].lower()))
    else:
        sections.append(("", blocks[0].lower()))
        for i in range(1, len(blocks), 2):
            header = blocks[i].lower().strip()
            content = blocks[i + 1].lower().strip() if i + 1 < len(blocks) else ""
            sections.append((header, content))

    total_sot_def = 0
    for header, content in sections:
        header_clean = " ".join(header.split())
        if not _SOT_HEADER_ALLOWED_RE.match(header_clean):
            continue

        raw_lines = [line.strip() for line in content.split("\n") if line.strip()]
        lines: list[str] = []
        for rline in raw_lines:
            if rline.startswith("-") or not lines:
                lines.append(rline)
            else:
                lines[-1] = f"{lines[-1]} {rline}"

        for line in lines:
            cleaned_line = re.sub(r"\{passiveimg:[^}]*\}", "", line)
            for chunk in cleaned_line.split(";"):
                chunk_clean = " ".join(chunk.split())
                if not chunk_clean:
                    continue
                if any(
                    p in chunk_clean for p in _SOT_DISQUALIFYING_PHRASES[:6]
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
                sub_clauses = _SOT_COND_SPLIT_RE.split(chunk_clean)
                for clause in sub_clauses:
                    clause_clean = " ".join(clause.split())
                    if not clause_clean:
                        continue
                    if is_ally_targeted_defense_line(clause_clean):
                        continue
                    if re.search(
                        r"\ballies['\u2019]?\s*(?:\w+\s+)*(?:ki\b|atk\b|def\b|stats?\b|guard|damage|chance|evad|dodge)",
                        clause_clean,
                    ):
                        continue
                    if re.search(r"\b(?:super|extreme)\s+class\s+all(?:y|ies)\b", clause_clean):
                        continue
                    if re.search(r"\bfor\s+[1-7]\s+turns?\b|\bwithin\s+the\b", clause_clean):
                        continue
                    if any(p in clause_clean for p in _SOT_DISQUALIFYING_PHRASES):
                        continue
                    if extract_enemy_condition_targets(clause_clean)[0]:
                        continue
                    for m in _SOT_DEF_PCT_RE.finditer(clause_clean):
                        total_sot_def += int(m.group(1))

    return total_sot_def


def extract_enemy_condition_targets(text_clean: str) -> tuple[bool, list[str], list[str]]:
    """Extracts enemy category/class conditions while ignoring enemy-count and ally-name clauses."""
    # Ignore pure count checks such as "when facing 3 or less enemies"
    cleaned_for_check = re.sub(
        r"\bwhen facing\s+\d+\s+or\s+(?:more|less|fewer)\s+enem(?:y|ies)\b",
        "",
        text_clean,
    )
    cleaned_for_check = re.sub(r'\bfor\s+"[^"]+"', "", cleaned_for_check)
    cleaned_for_check = re.sub(r'"[^"]+"\s+category\s+all(?:y|ies)\b', "", cleaned_for_check)

    is_enemy_cond = (
        any(
            p in cleaned_for_check
            for p in ("category enemy", "category enemies", "class enemy", "class enemies")
        )
        or (
            "when facing" in cleaned_for_check
            and any(k in cleaned_for_check for k in ("enemy", "enemies"))
        )
        or (
            "when there is a" in cleaned_for_check
            and any(k in cleaned_for_check for k in ("enemy", "enemies"))
        )
        or (
            "against" in cleaned_for_check
            and any(k in cleaned_for_check for k in ("enemy", "enemies"))
        )
    )

    req_cats: list[str] = []
    req_classes: list[str] = []
    if not is_enemy_cond:
        return False, req_cats, req_classes

    cats_found = [x.title() for x in re.findall(r'"([^"]+)"', cleaned_for_check)]
    req_cats = [c for c in cats_found if "class" not in c.lower()]
    class_m = re.search(r"(extreme|super)\s+class", cleaned_for_check, re.IGNORECASE)
    if class_m:
        req_classes.append(class_m.group(1).title())
    for c in cats_found:
        if "extreme" in c.lower() and "Extreme" not in req_classes:
            req_classes.append("Extreme")
        elif "super" in c.lower() and "Super" not in req_classes:
            req_classes.append("Super")
    return True, req_cats, req_classes


def parse_defense_mechanics(card: Any) -> dict[str, Any]:
    self = card
    """Parses passive skill and super attack to extract permanent vs timed defense attributes."""
    cached = getattr(self, "_cached_defense_mechanics", None)
    if cached is not None:
        return cached

    passive = self.passive_skill or ""
    sa = self.super_attack or ""

    blocks = re.split(r"\*([^*]+)\*", passive)
    sections = []
    if len(blocks) == 1:
        sections.append(("", blocks[0].lower()))
    else:
        sections.append(("", blocks[0].lower()))
        for i in range(1, len(blocks), 2):
            header = blocks[i].lower().strip()
            content = blocks[i + 1].lower().strip() if i + 1 < len(blocks) else ""
            sections.append((header, content))

    on_hit_patterns = (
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
    once_only_patterns = (
        "{passiveimg:once}",
        "(once only)",
        "once only",
    )
    slot_1_patterns = (
        "as the 1st attacker in a turn",
        "as the 1st attacker",
        "in the 1st slot",
        "1st attacker in a turn",
        "1st slot",
    )
    slot_2_only_patterns = (
        "as the 2nd attacker in a turn",
        "as the 2nd attacker",
        "in the 2nd slot",
        "2nd attacker in a turn",
        "2nd slot",
    )
    slot_3_only_patterns = (
        "as the 3rd attacker in a turn",
        "as the 3rd attacker",
        "in the 3rd slot",
        "3rd attacker in a turn",
        "3rd slot",
    )
    slot_2_and_3_patterns = (
        "as the 2nd or 3rd attacker",
        "in the 2nd or 3rd slot",
        "2nd or 3rd attacker",
        "2nd or 3rd slot",
    )
    slot_2_patterns = slot_2_only_patterns + slot_2_and_3_patterns
    slot_3_patterns = slot_3_only_patterns + slot_2_and_3_patterns
    ally_conditional_patterns = (
        "allies attacking in the same turn",
        "when there are",
        "when there is another",
        "extreme class allies",
        "super class allies",
        "category ally",
        "category allies",
    )
    pre_attack_patterns = (
        "before attacking",
        "before the character attacks",
        "before launching a super attack",
    )

    max_dr = 0
    permanent_dr = 0
    pre_hit_dr = 0
    dr_turn_limits: list[int] = []

    has_guard = False
    is_guard_permanent = False
    is_guard_unconditional = False
    pre_hit_guard = False
    guard_turn_limits: list[int] = []
    has_domain_guard = False
    has_non_domain_perm_guard = False
    has_orb_conditional_defense = False

    has_on_hit_guard = False
    has_on_hit_dr = False
    has_on_hit_def = False
    is_once_only_dr = False
    has_pre_attack_only_dr = False
    pre_attack_dr = 0
    pre_attack_ki_req: int | None = None
    has_pre_attack_only_guard = False
    has_slot_1_buff = False
    has_slot_2_buff = False
    has_slot_3_buff = False
    _has_slot_2_3_buff = False
    has_slot_2_3_guard = False
    has_slot_1_only_guard = False
    has_slot_1_only_dr = False
    is_slot_1_or_3_only = False
    slot_1_dr = 0
    slot_1_dodge = 0
    slot_3_dr = 0
    slot_3_dodge = 0

    has_enemy_conditional_defense = False
    enemy_conditional_categories: list[str] = []
    enemy_conditional_classes: list[str] = []
    enemy_conditional_dr = 0
    enemy_conditional_guard = False
    enemy_conditional_dodge = 0

    has_dodge = False
    base_dodge = 0
    max_dodge = 0
    repeatable_max_dodge = 0
    once_only_dodge = 0
    is_dodge_permanent = True
    dodge_turn_limits: list[int] = []

    for header, content in sections:
        is_timed_header = False
        header_turns = None
        m_ht = re.search(r"for\s+(\d+)\s+turns?", header)
        if m_ht:
            is_timed_header = True
            header_turns = int(m_ht.group(1))
        elif "for 1 turn" in header or "within the character's next attacking turn" in header:
            is_timed_header = True
            header_turns = 1

        is_entrance = "entrance animation" in header or "upon the character's entry" in header

        header_is_on_hit = any(p in header for p in on_hit_patterns)
        header_is_once_only = any(p in header for p in once_only_patterns)
        header_is_slot_1 = any(p in header for p in slot_1_patterns)
        header_is_slot_2 = any(p in header for p in slot_2_patterns)
        header_is_slot_3 = any(p in header for p in slot_3_patterns)
        header_is_slot_2_3 = header_is_slot_2 or header_is_slot_3
        header_is_ally_conditional = any(p in header for p in ally_conditional_patterns)
        header_is_pre_attack = any(p in header for p in pre_attack_patterns)
        header_is_domain = any(p in header for p in DOMAIN_CONDITIONAL_PATTERNS)
        header_is_before_receiving = any(p in header for p in BEFORE_RECEIVING_PATTERNS)
        header_is_buildup = any(p in header for p in BUILDUP_ACTION_PATTERNS)
        is_sphere_header = (
            "ki spheres obtained" in header
            or "sphere" in header
            or "spheres" in header
            or "collecting" in header
        )
        m_hki = re.search(r"(?:with\s+)?(\d+)\s+or\s+more\s+ki", header)
        header_ki_req = int(m_hki.group(1)) if m_hki else None

        header_clean = " ".join(header.split())
        header_is_enemy_conditional, header_req_cats, header_req_classes = (
            extract_enemy_condition_targets(header_clean)
        )

        is_conditional_header = (
            is_sphere_header
            or "when hp is" in header
            or "whenever hp is" in header
            or "when attacking" in header
            or header_is_slot_1
            or header_is_slot_2_3
            or header_is_on_hit
            or header_is_pre_attack
            or header_is_ally_conditional
            or header_is_enemy_conditional
            or header_is_domain
            or header_is_before_receiving
            or header_is_buildup
            or "at the start of each turn" in header
            or "starting from" in header
            or "after the character's" in header
            or is_timed_header
            or is_entrance
        )
        is_basic = "basic effect" in header or header == ""

        raw_lines = [line.strip() for line in content.split("\n") if line.strip()]
        lines: list[str] = []
        for rline in raw_lines:
            if rline.startswith("-") or not lines:
                lines.append(rline)
            else:
                lines[-1] = f"{lines[-1]} {rline}"
        for line in lines:
            line_timed = is_timed_header
            line_turns = header_turns

            m_lt = re.search(r"for\s+(\d+)\s+turns?", line)
            if m_lt:
                line_timed = True
                line_turns = int(m_lt.group(1))
            elif (
                "for 1 turn" in line
                or "within the same turn" in line
                or "within the character's next attacking turn" in line
            ):
                line_timed = True
                line_turns = 1
            elif is_entrance and not line_timed:
                line_timed = True
                line_turns = 4

            line_is_on_hit = header_is_on_hit or any(p in line for p in on_hit_patterns)
            line_is_once_only = header_is_once_only or any(p in line for p in once_only_patterns)
            line_is_slot_1 = header_is_slot_1 or any(p in line for p in slot_1_patterns)
            line_is_slot_2 = header_is_slot_2 or any(p in line for p in slot_2_patterns)
            line_is_slot_3 = header_is_slot_3 or any(p in line for p in slot_3_patterns)
            line_is_slot_2_3 = line_is_slot_2 or line_is_slot_3
            line_is_ally_conditional = header_is_ally_conditional or any(
                p in line for p in ally_conditional_patterns
            )
            line_is_pre_attack = header_is_pre_attack or any(p in line for p in pre_attack_patterns)
            line_is_domain = header_is_domain or any(p in line for p in DOMAIN_CONDITIONAL_PATTERNS)
            line_is_before_receiving = header_is_before_receiving or any(
                p in line for p in BEFORE_RECEIVING_PATTERNS
            )
            line_has_buildup_phrase = any(p in line for p in BUILDUP_ACTION_PATTERNS) or (
                "(up to " in line
                and (
                    "per " in line
                    or "each " in line
                    or "every " in line
                    or "at the start of each turn" in header
                )
            )
            line_is_buildup = header_is_buildup or line_has_buildup_phrase
            line_is_sphere_rel = (
                is_sphere_header
                or "per ki sphere" in line
                or "per rainbow" in line
                or "ki sphere" in line
                or "spheres obtained" in line
            )
            line_ki_req = header_ki_req
            if not line_ki_req:
                m_lki = re.search(r"(?:with\s+)?(\d+)\s+or\s+more\s+ki", line)
                if m_lki:
                    line_ki_req = int(m_lki.group(1))

            if line_is_slot_1:
                has_slot_1_buff = True
            if line_is_slot_2:
                has_slot_2_buff = True
            if line_is_slot_3:
                has_slot_3_buff = True

            line_clean = " ".join(line.split())
            line_is_ally_targeted = is_ally_targeted_defense_line(line_clean)
            line_own_enemy_cond, l_cats, l_classes = extract_enemy_condition_targets(line_clean)
            line_is_enemy_conditional = header_is_enemy_conditional or line_own_enemy_cond
            line_req_cats = list(header_req_cats) if header_req_cats else l_cats
            line_req_classes = list(header_req_classes) if header_req_classes else l_classes

            if line_is_slot_2_3:
                _has_slot_2_3_buff = True

            # Check on-hit DEF
            if line_is_on_hit and re.search(r"def\s*\+?\s*(\d+)%", line):
                has_on_hit_def = True

            # Damage Reduction
            dr_m = re.findall(
                r"(?:damage reduction rate\s*&[^\d%]*|damage reduction (?:rate|of)?|damage received by(?:\s+up to)?|reduces damage(?: received)? by(?:\s+up to)?(?:\s+an additional)?|damage received\s*-\s*)\s*(\d+)%",
                line,
                re.IGNORECASE,
            )
            for d in dr_m:
                if line_is_ally_targeted:
                    continue
                val = int(d)
                max_dr = max(max_dr, val)
                if line_is_sphere_rel:
                    has_orb_conditional_defense = True
                if line_is_on_hit:
                    has_on_hit_dr = True
                if line_is_once_only or line_is_before_receiving:
                    is_once_only_dr = True
                if line_is_enemy_conditional:
                    has_enemy_conditional_defense = True
                    enemy_conditional_dr = max(enemy_conditional_dr, val)
                    for c in line_req_cats:
                        if c not in enemy_conditional_categories:
                            enemy_conditional_categories.append(c)
                    for cl in line_req_classes:
                        if cl not in enemy_conditional_classes:
                            enemy_conditional_classes.append(cl)

                if line_is_pre_attack:
                    has_pre_attack_only_dr = True
                    pre_attack_dr = max(pre_attack_dr, val)
                    if line_ki_req:
                        pre_attack_ki_req = line_ki_req
                if line_is_slot_1:
                    has_slot_1_only_dr = True
                    slot_1_dr = max(slot_1_dr, val)
                if line_is_slot_3 and val > slot_3_dr:
                    slot_3_dr = val

                if line_timed:
                    if line_turns:
                        dr_turn_limits.append(line_turns)
                elif (
                    (is_basic or not is_conditional_header)
                    and not line_is_on_hit
                    and not line_is_once_only
                    and not line_is_before_receiving
                    and not line_is_buildup
                    and not line_is_domain
                    and not line_is_slot_1
                    and not line_is_slot_2_3
                    and not line_is_enemy_conditional
                    and not line_is_pre_attack
                    and not (line_is_sphere_rel and not is_basic)
                ):
                    permanent_dr = max(permanent_dr, val)
                    pre_hit_dr = max(pre_hit_dr, val)

            # Guard
            if (
                not line_is_ally_targeted
                and "guard" in line
                and "chance of guarding" not in line
                and "disables enemy" not in line
                and any(
                    k in line
                    for k in (
                        "guards all attacks",
                        "guards against all attacks",
                        "all attacks guarded",
                        "guaranteed to guard",
                    )
                )
            ):
                has_guard = True
                if line_is_sphere_rel:
                    has_orb_conditional_defense = True
                if line_is_domain:
                    has_domain_guard = True
                if line_is_slot_2_3:
                    has_slot_2_3_guard = True
                if line_is_on_hit:
                    has_on_hit_guard = True
                if line_is_slot_1:
                    has_slot_1_only_guard = True
                if line_is_pre_attack:
                    has_pre_attack_only_guard = True
                if line_is_enemy_conditional:
                    has_enemy_conditional_defense = True
                    enemy_conditional_guard = True
                    for c in line_req_cats:
                        if c not in enemy_conditional_categories:
                            enemy_conditional_categories.append(c)
                    for cl in line_req_classes:
                        if cl not in enemy_conditional_classes:
                            enemy_conditional_classes.append(cl)

                if line_timed:
                    if line_turns:
                        guard_turn_limits.append(line_turns)
                else:
                    if (
                        not line_is_enemy_conditional
                        and not line_is_slot_1
                        and not line_is_slot_2_3
                        and not line_is_pre_attack
                        and not line_is_domain
                        and not line_is_before_receiving
                        and not line_is_buildup
                    ):
                        is_guard_permanent = True
                        has_non_domain_perm_guard = True
                    if (
                        (is_basic or not is_conditional_header)
                        and not line_is_on_hit
                        and not line_is_once_only
                        and not line_is_before_receiving
                        and not line_is_buildup
                        and not line_is_domain
                        and not line_is_ally_conditional
                        and not line_is_slot_1
                        and not line_is_slot_2_3
                        and not line_is_enemy_conditional
                        and not line_is_pre_attack
                    ):
                        is_guard_unconditional = True
                        pre_hit_guard = True

            # Dodge
            if not line_is_ally_targeted and any(k in line for k in ("evad", "evasion", "dodge")):
                line_val = parse_dodge_percentage_from_text(line)
                if line_val > 0:
                    has_dodge = True
                    if line_is_sphere_rel and not is_basic:
                        has_orb_conditional_defense = True
                    if line_is_once_only:
                        once_only_dodge = max(once_only_dodge, line_val)
                    else:
                        repeatable_max_dodge = max(repeatable_max_dodge, line_val)
                        max_dodge = repeatable_max_dodge

                    if line_is_enemy_conditional:
                        has_enemy_conditional_defense = True
                        enemy_conditional_dodge = max(enemy_conditional_dodge, line_val)
                        for c in line_req_cats:
                            if c not in enemy_conditional_categories:
                                enemy_conditional_categories.append(c)
                        for cl in line_req_classes:
                            if cl not in enemy_conditional_classes:
                                enemy_conditional_classes.append(cl)

                    if line_is_slot_1 and line_val > slot_1_dodge:
                        slot_1_dodge = line_val
                    if line_is_slot_3 and line_val > slot_3_dodge:
                        slot_3_dodge = line_val

                    if line_timed:
                        if line_turns:
                            dodge_turn_limits.append(line_turns)
                    elif (
                        (is_basic or not is_conditional_header)
                        and not line_is_once_only
                        and not line_is_before_receiving
                        and not line_is_buildup
                        and not line_is_domain
                        and not line_is_enemy_conditional
                        and line_val > base_dodge
                    ):
                        base_dodge = line_val

    if not has_guard and re.search(r"guard(?:s|ing)?\s+(?:against\s+)?all", sa.lower()):
        has_guard = True
        is_guard_permanent = True
        pre_hit_guard = False

    if has_slot_1_only_guard and has_slot_2_3_guard:
        # Multi-slot guard (e.g. Amond & Rasin 1026771): unit guards across slots,
        # not restricted exclusively to either slot. Falls through to permanent.
        has_slot_1_only_guard = False
        has_slot_2_3_guard = False

    if (
        has_guard
        and not guard_turn_limits
        and not has_on_hit_guard
        and not has_slot_1_only_guard
        and not has_slot_2_3_guard
        and not (has_domain_guard and not has_non_domain_perm_guard)
    ):
        is_guard_permanent = True
    elif (
        has_guard
        and (
            guard_turn_limits
            or has_on_hit_guard
            or has_slot_1_only_guard
            or has_slot_2_3_guard
            or (has_domain_guard and not has_non_domain_perm_guard)
        )
        and not is_guard_permanent
    ):
        is_guard_permanent = False

    if not passive.strip() and self.base_form and self.base_form.passive_tags:
        bt = self.base_form.passive_tags
        if getattr(bt, "has_slot_1_only_guard", False):
            has_slot_1_only_guard = True
        if getattr(bt, "has_slot_2_3_guard", False):
            has_slot_2_3_guard = True
        if getattr(bt, "has_slot_1_only_dr", False):
            has_slot_1_only_dr = True
        if bt.has_guard:
            has_guard = True
        if bt.is_guard_permanent:
            is_guard_permanent = True
        if bt.is_guard_unconditional:
            is_guard_unconditional = True
        if bt.pre_hit_guard:
            pre_hit_guard = True
        permanent_dr = max(permanent_dr, bt.permanent_dr_percent)
        pre_hit_dr = max(pre_hit_dr, bt.pre_hit_dr_percent)
        max_dr = max(max_dr, bt.dr_base_percent)
        if bt.has_on_hit_defense:
            has_on_hit_def = True
        if bt.has_on_hit_guard:
            has_on_hit_guard = True
        if bt.has_on_hit_dr:
            has_on_hit_dr = True
        if bt.has_on_hit_def:
            has_on_hit_def = True
        if bt.is_once_only_dr:
            is_once_only_dr = True
        if getattr(bt, "has_pre_attack_only_dr", False):
            has_pre_attack_only_dr = True
            if getattr(bt, "pre_attack_dr_percent", 0) > pre_attack_dr:
                pre_attack_dr = bt.pre_attack_dr_percent
            if getattr(bt, "pre_attack_dr_ki_req", None):
                pre_attack_ki_req = bt.pre_attack_dr_ki_req
        if getattr(bt, "has_pre_attack_only_guard", False):
            has_pre_attack_only_guard = True
        if getattr(bt, "has_slot_2_3_buff", False):
            _has_slot_2_3_buff = True
        if getattr(bt, "has_slot_1_buff", False):
            has_slot_1_buff = True
        if getattr(bt, "has_slot_2_buff", False):
            has_slot_2_buff = True
        if getattr(bt, "has_slot_3_buff", False):
            has_slot_3_buff = True
        if getattr(bt, "is_slot_1_or_3_only", False):
            is_slot_1_or_3_only = True
        if getattr(bt, "slot_1_dr_percent", 0) > slot_1_dr:
            slot_1_dr = bt.slot_1_dr_percent
        if getattr(bt, "slot_1_dodge_percent", 0) > slot_1_dodge:
            slot_1_dodge = bt.slot_1_dodge_percent
        if getattr(bt, "slot_3_dr_percent", 0) > slot_3_dr:
            slot_3_dr = bt.slot_3_dr_percent
        if getattr(bt, "slot_3_dodge_percent", 0) > slot_3_dodge:
            slot_3_dodge = bt.slot_3_dodge_percent
        if getattr(bt, "has_enemy_conditional_defense", False):
            has_enemy_conditional_defense = True
            for c in getattr(bt, "enemy_conditional_categories", []):
                if c not in enemy_conditional_categories:
                    enemy_conditional_categories.append(c)
            for cl in getattr(bt, "enemy_conditional_classes", []):
                if cl not in enemy_conditional_classes:
                    enemy_conditional_classes.append(cl)
            enemy_conditional_dr = max(enemy_conditional_dr, getattr(bt, "enemy_conditional_dr", 0))
            if getattr(bt, "enemy_conditional_guard", False):
                enemy_conditional_guard = True
            enemy_conditional_dodge = max(
                enemy_conditional_dodge, getattr(bt, "enemy_conditional_dodge", 0)
            )

    if has_slot_1_only_guard and has_slot_2_3_guard:
        has_slot_1_only_guard = False
        has_slot_2_3_guard = False

    _has_slot_2_3_buff = has_slot_2_buff
    is_slot_1_or_3_only = (has_slot_1_buff or has_slot_3_buff) and not has_slot_2_buff
    if has_slot_1_only_dr and slot_3_dr > 0:
        has_slot_1_only_dr = False
    if has_slot_1_only_guard and (
        has_slot_3_buff or has_slot_2_buff or has_slot_2_3_guard or is_guard_unconditional
    ):
        has_slot_1_only_guard = False

    if max_dodge == 0 and once_only_dodge > 0:
        max_dodge = once_only_dodge
    dodge_turns_limit = min(dodge_turn_limits) if dodge_turn_limits else None

    sot_def_pct = extract_sot_def_percent(passive)

    res = {
        "sot_def_pct": sot_def_pct,
        "max_dr": max_dr,
        "permanent_dr": permanent_dr,
        "pre_hit_dr": pre_hit_dr,
        "is_dr_permanent": permanent_dr > 0,
        "dr_turns_limit": min(dr_turn_limits) if dr_turn_limits else None,
        "has_guard": has_guard,
        "pre_hit_guard": pre_hit_guard,
        "is_guard_permanent": is_guard_permanent,
        "guard_turns_limit": min(guard_turn_limits) if guard_turn_limits else None,
        "is_guard_unconditional": is_guard_unconditional,
        "has_domain_guard": has_domain_guard,
        "has_domain_only_guard": bool(
            has_guard
            and has_domain_guard
            and not has_non_domain_perm_guard
            and not is_guard_unconditional
            and not pre_hit_guard
        ),
        "has_orb_conditional_defense": has_orb_conditional_defense
        or has_orb_conditional_defense_clause(passive),
        "has_on_hit_guard": has_on_hit_guard,
        "has_on_hit_dr": has_on_hit_dr,
        "has_on_hit_def": has_on_hit_def,
        "is_once_only_dr": is_once_only_dr,
        "has_pre_attack_only_dr": has_pre_attack_only_dr,
        "pre_attack_dr": pre_attack_dr,
        "pre_attack_ki_req": pre_attack_ki_req,
        "has_pre_attack_only_guard": has_pre_attack_only_guard,
        "has_slot_1_only_guard": has_slot_1_only_guard,
        "has_slot_1_only_dr": has_slot_1_only_dr,
        "has_slot_2_3_guard": has_slot_2_3_guard,
        "has_slot_2_3_buff": has_slot_2_buff,
        "has_slot_1_buff": has_slot_1_buff,
        "has_slot_2_buff": has_slot_2_buff,
        "has_slot_3_buff": has_slot_3_buff,
        "is_slot_1_or_3_only": is_slot_1_or_3_only,
        "slot_1_dr": slot_1_dr,
        "slot_1_dodge": slot_1_dodge,
        "slot_3_dr": slot_3_dr,
        "slot_3_dodge": slot_3_dodge,
        "has_enemy_conditional_defense": has_enemy_conditional_defense,
        "enemy_conditional_categories": enemy_conditional_categories,
        "enemy_conditional_classes": enemy_conditional_classes,
        "enemy_conditional_dr": enemy_conditional_dr,
        "enemy_conditional_guard": enemy_conditional_guard,
        "enemy_conditional_dodge": enemy_conditional_dodge,
        "has_dodge": has_dodge,
        "base_dodge": base_dodge,
        "max_dodge": max_dodge,
        "is_dodge_permanent": bool(
            has_dodge
            and is_dodge_permanent
            and (dodge_turns_limit is None or dodge_turns_limit <= 0)
        ),
        "dodge_turns_limit": dodge_turns_limit,
    }
    self._cached_defense_mechanics = res
    return res


def calculate_team_conditional_defense(card: Any, team: list[Any] | None) -> dict[str, Any]:
    self = card
    """Calculates dynamic DR, Guard, and Dodge activated by team composition (e.g. Extreme/Super allies on team)."""
    # Retrieve parsed team conditional buffs and base defensive values
    buffs: list[TeamConditionalBuff] = []
    if self.base_form and getattr(self.base_form.passive_tags, "team_conditional_buffs", None):
        buffs = list(self.base_form.passive_tags.team_conditional_buffs)
        base_dr = self.base_form.passive_tags.pre_hit_dr_percent
        base_guard = self.base_form.passive_tags.pre_hit_guard
        base_dodge = self.base_form.passive_tags.dodge_chance_percent
    elif self.passive_skill:
        from dokkan_eza_link_farmer.ai.syncer import parse_passive_tags

        pt = parse_passive_tags(self.passive_skill)
        buffs = list(pt.team_conditional_buffs)
        base_dr = pt.pre_hit_dr_percent
        base_guard = pt.pre_hit_guard
        base_dodge = pt.dodge_chance_percent
    else:
        base_dr = self.damage_reduction_percent
        base_guard = self.has_guard
        base_dodge = self.dodge_chance_percent

    if not team:
        return {
            "dr": base_dr,
            "guard": base_guard,
            "dodge": base_dodge,
            "is_slot1_safe": False,
            "bypasses_orb_requirement": False,
        }

    if not buffs:
        is_safe = (
            (base_guard and base_dr >= 30)
            or base_dr >= 50
            or (base_dodge >= 70)
            or (
                base_guard
                and not getattr(self, "has_on_hit_defense", False)
                and not getattr(self, "has_orb_conditional_guard", False)
                and not getattr(self, "has_slot_2_3_guard", False)
            )
        )
        return {
            "dr": base_dr,
            "guard": base_guard,
            "dodge": base_dodge,
            "is_slot1_safe": is_safe,
            "bypasses_orb_requirement": False,
        }

    extreme_count = sum(
        1 for c in team if getattr(c, "is_extreme", False) or getattr(c, "element", 0) >= 20
    )
    super_count = sum(
        1 for c in team if getattr(c, "is_super", False) or (10 <= getattr(c, "element", 0) < 20)
    )
    total_allies = len(team)

    dr = base_dr
    guard = base_guard
    dodge = base_dodge
    bypasses_orbs = False

    for b in buffs:
        c_type = b.condition_type
        satisfied = False

        if c_type in ("class_count", "dual_orb_class"):
            req_c = b.req_class
            cnt = extreme_count if req_c == "Extreme" else super_count
            if cnt >= b.min_allies:
                satisfied = True
                if b.has_orb_alternative:
                    bypasses_orbs = True

        elif c_type == "all_class":
            req_c = b.req_class
            cnt = extreme_count if req_c == "Extreme" else super_count
            req_cats = [x.lower() for x in b.req_categories]
            cat_match = False
            if req_cats:
                cat_match = any(
                    any(
                        rc in [tc.lower() for tc in getattr(c, "categories", [])] for rc in req_cats
                    )
                    for c in team
                    if c is not self and getattr(c, "id", None) != getattr(self, "id", None)
                )
            if (cnt == total_allies and total_allies > 0) or cat_match:
                satisfied = True
                if b.has_orb_alternative:
                    bypasses_orbs = True

        elif c_type == "turn_allies":
            req_c = b.req_class
            req_cats = [x.lower() for x in b.req_categories]
            matching = 0
            for c in team:
                c_elem = getattr(c, "element", 0)
                is_ext = getattr(c, "is_extreme", False) or c_elem >= 20
                is_sup = getattr(c, "is_super", False) or (10 <= c_elem < 20)
                class_ok = True
                if (req_c == "Extreme" and not is_ext) or (req_c == "Super" and not is_sup):
                    class_ok = False
                cat_ok = True
                if req_cats:
                    cat_ok = any(
                        rc in [tc.lower() for tc in getattr(c, "categories", [])] for rc in req_cats
                    )
                if class_ok and cat_ok:
                    matching += 1
            if matching >= b.min_allies:
                satisfied = True
                if b.has_orb_alternative:
                    bypasses_orbs = True

        elif c_type == "category_count":
            req_cats = [x.lower() for x in b.req_categories]
            cnt = sum(
                1
                for c in team
                if any(rc in [tc.lower() for tc in getattr(c, "categories", [])] for rc in req_cats)
            )
            if cnt >= b.min_allies:
                satisfied = True
                if b.has_orb_alternative:
                    bypasses_orbs = True

        elif c_type == "another_category":
            req_cats = [x.lower() for x in b.req_categories]
            cnt = sum(
                1
                for c in team
                if any(rc in [tc.lower() for tc in getattr(c, "categories", [])] for rc in req_cats)
            )
            if cnt >= 2 or (
                cnt >= 1
                and any(
                    rc not in [tc.lower() for tc in getattr(self, "categories", [])]
                    for rc in req_cats
                )
            ):
                satisfied = True
                if b.has_orb_alternative:
                    bypasses_orbs = True

        elif c_type == "per_name":
            substr = (b.name_substr or "").lower()
            name_cnt = sum(1 for c in team if substr in getattr(c, "name", "").lower())
            add_dr = min(b.max_dr or 999, name_cnt * b.per_ally_dr) if b.per_ally_dr else 0
            add_dodge = (
                min(b.max_dodge or 999, name_cnt * b.per_ally_dodge) if b.per_ally_dodge else 0
            )
            dr += add_dr
            dodge += add_dodge

        elif c_type == "per_category":
            req_cats = [x.lower() for x in b.req_categories]
            cat_cnt = sum(
                1
                for c in team
                if any(rc in [tc.lower() for tc in getattr(c, "categories", [])] for rc in req_cats)
            )
            add_dr = min(b.max_dr or 999, cat_cnt * b.per_ally_dr) if b.per_ally_dr else 0
            add_dodge = (
                min(b.max_dodge or 999, cat_cnt * b.per_ally_dodge) if b.per_ally_dodge else 0
            )
            dr += add_dr
            dodge += add_dodge

        if satisfied:
            dr += b.dr_percent
            if b.has_guard:
                guard = True
            dodge += b.dodge_percent

    # Determine Slot 1 safety
    if getattr(self, "has_orb_conditional_defense", False) or getattr(self, "is_orb_hungry", False):
        if not bypasses_orbs:
            is_slot1_safe = False
        else:
            is_slot1_safe = (guard and dr >= 30) or dr >= 50 or (dodge >= 70)
    else:
        is_slot1_safe = (
            (guard and dr >= 30)
            or dr >= 50
            or (dodge >= 70)
            or (
                guard
                and not getattr(self, "has_on_hit_defense", False)
                and not getattr(self, "has_slot_2_3_guard", False)
            )
        )

    return {
        "dr": dr,
        "guard": guard,
        "dodge": dodge,
        "is_slot1_safe": is_slot1_safe,
        "bypasses_orb_requirement": bypasses_orbs,
    }


__all__ = [
    "calculate_team_conditional_defense",
    "extract_enemy_condition_targets",
    "is_ally_targeted_defense_line",
    "parse_defense_mechanics",
    "parse_dodge_percentage_from_text",
]
