"""Generalized passive and Super Attack mechanics extractor for heuristic teambuilding."""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any, cast

from dokkan_eza_link_farmer.ai.parsers._coerce import safe_bool, safe_int

_PASSIVE_MARKER_RE = re.compile(r"\{passiveImg:[^}]+\}")

_SCOUTER_RE = re.compile(r"foresees?\s+enemy(?:'s|s')?\s+super\s+attack", re.IGNORECASE)
_SCOUTER_TURNS_RE = re.compile(
    r"foresees?\s+enemy(?:'s|s')?\s+super\s+attack[^.\n]*?for\s+(\d+)\s+turns?",
    re.IGNORECASE,
)
_ALLY_COVER_RE = re.compile(r"temporarily\s+covers\s+and\s+takes\s+damage\s+for", re.IGNORECASE)
_COUNTER_RE = re.compile(
    r"counter(?:s|ing)?\s+with\s+(?:tremendous|ferocious|enormous)\s+power", re.IGNORECASE
)
_SA_NULLIFY_RE = re.compile(
    r"nullif(?:y|ies|ying)\s+(?:(?:the\s+)?(?:enemy(?:'s|s')?\s+)?(?:unarmed|ki\s+blast|melee|other)?\s*super\s+attack|\bit\b)",
    re.IGNORECASE,
)
_KI_ABSORB_RE = re.compile(r"absorbs?\s+(?:it|ki\s+blast[^.\n]*)\s+and\s+recovers", re.IGNORECASE)
_SURVIVE_KO_RE = re.compile(r"survives?\s+k\.?o\.?", re.IGNORECASE)
_ACTION_BREAK_RE = re.compile(
    r"disables?\s+(?:an\s+)?(?:the\s+)?(?:targeted\s+)?enemy(?:'s|s')?\s+action|interrupts?\s+the\s+(?:targeted|attacked)\s+enemy",
    re.IGNORECASE,
)
_HEAL_PCT_RE = re.compile(r"recovers?\s+(\d+)%\s*hp", re.IGNORECASE)
_FULL_HEAL_RE = re.compile(r"fully\s+recovers?\s+hp", re.IGNORECASE)
_CANDY_HEAL_RE = re.compile(r"recovers?\s+hp\s+with\s+sweet\s+treats", re.IGNORECASE)
_GIANT_FORM_RE = re.compile(
    r"turns?\s+into\s+(?:a\s+)?giant|giant\s+form|rage\s+mode", re.IGNORECASE
)
_GUARANTEED_HIT_RE = re.compile(r"guaranteed\s+to\s+hit", re.IGNORECASE)
_CANCEL_EVASION_RE = re.compile(
    r"cancels?\s+(?:the\s+)?enemy(?:'s|s')?\s+evasion|ignores?\s+evasion", re.IGNORECASE
)
_DISABLE_GUARD_RE = re.compile(
    r"disables?\s+(?:the\s+)?(?:target|enemy)(?:'s|s')?\s+guard", re.IGNORECASE
)
_EFFECTIVE_ALL_RE = re.compile(
    r"attacks?\s+(?:are\s+)?effective\s+against\s+all\s+types", re.IGNORECASE
)
_PER_ORB_RE = re.compile(
    r"(?:per|for\s+every|for\s+each)\s+(?:type\s+|rainbow\s+|non-)?ki\s+sphere", re.IGNORECASE
)
_CANNOT_ATTACK_RE = re.compile(r"\bunable\s+to\s+attack\b", re.IGNORECASE)
_SEAL_SA_RE = re.compile(
    r"seals?\s+(?:the\s+)?(?:attacked\s+)?enemy(?:'s|s')?\s+super\s+attack|seals?\s+super\s+attack",
    re.IGNORECASE,
)
_STUN_ENEMY_RE = re.compile(
    r"stuns?\s+(?:the\s+|all\s+|a\s+single\s+targeted\s+)?(?:attacked\s+)?enem|chance\s+of\s+stunning",
    re.IGNORECASE,
)
_LOWER_ENEMY_DEF_RE = re.compile(
    r"(?:lowers?\s+(?:the\s+)?(?:attacked\s+)?(?:enemy|enemies)(?:'s|s')?\s+(?:atk\s*&\s*)?def|enemy(?:'s|s')?\s+(?:atk\s*&\s*)?def\s+\d+%\s*down|\b(?:greatly\s+|massively\s+)?lowers\s+(?:atk\s*(?:&|and)\s*)?def\b)",
    re.IGNORECASE,
)
_STACKS_HIT_RE = re.compile(
    r"(?:for\s+every|each)\s+attack\s+received|for\s+every\s+attack\s+received\s+or\s+evaded",
    re.IGNORECASE,
)
_STACKS_ATK_RE = re.compile(r"(?:for\s+every|each)\s+attack\s+performed", re.IGNORECASE)
_STACKS_DODGE_RE = re.compile(
    r"(?:for\s+every|each)\s+attack\s+evaded|after\s+evading\s+an\s+attack", re.IGNORECASE
)
_TURN_DECAY_RE = re.compile(r"for\s+every\s+turn\s+passed.*?(?:down|-\d+%)", re.IGNORECASE)
_HP_COND_RE = re.compile(r"when\s+hp\s+is\s+\d+%\s+or\s+(?:more|less)", re.IGNORECASE)

_CRIT_EXACT_RE = re.compile(
    r"chance\s+of\s+performing\s+a\s+critical\s+hit(?:[^.\n]*?)(\d+)%", re.IGNORECASE
)
_CRIT_PHRASE_RE = re.compile(
    r"(great|high|medium|rare)\s+chance\s+of\s+performing\s+a\s+critical\s+hit", re.IGNORECASE
)
_CRIT_GUARANTEED_RE = re.compile(
    r"performs?\s+a\s+critical\s+hit|all\s+attacks\s+become\s+critical\s+hits", re.IGNORECASE
)
_ADD_SA_COUNT_RE = re.compile(
    r"launches?\s+(?:(\d+)\s+)?additional\s+super\s+attacks?", re.IGNORECASE
)

_ALLY_LINE_RE = re.compile(r"allies['\u2019]?[^.\n]+", re.IGNORECASE)
_ALLY_KI_RE = re.compile(r"ki\s*\+(\d+)", re.IGNORECASE)
_ALLY_ATK_DEF_RE = re.compile(r"atk\s*(?:&|and)\s*def\s*\+?(\d+)%", re.IGNORECASE)
_ALLY_ATK_RE = re.compile(r"\batk\s*\+?(\d+)%", re.IGNORECASE)
_ALLY_DEF_RE = re.compile(r"\bdef\s*\+?(\d+)%", re.IGNORECASE)
_ALLY_DR_RE = re.compile(r"damage\s+reduction\s+rate\s*\+?(\d+)%", re.IGNORECASE)
_ALLY_CRIT_RE = re.compile(
    r"chance\s+of\s+performing\s+a\s+critical\s+hit\s*\+?(\d+)%", re.IGNORECASE
)
_ALLY_TURNS_RE = re.compile(r"for\s+(\d+)\s+turns?", re.IGNORECASE)

_KI_PER_SPHERE_RE = re.compile(
    r"(?:receives\s+an\s+additional\s+)?ki\s*\+(\d+)\s+per\s+ki\s+sphere\s+obtained",
    re.IGNORECASE,
)
_KI_PER_RBW_RE = re.compile(
    r"(?:receives\s+an\s+additional\s+)?ki\s*\+(\d+)\s+per\s+rainbow\s+ki\s+sphere\s+obtained",
    re.IGNORECASE,
)
_KI_PER_TYPE_RE = re.compile(
    r"(?:receives\s+an\s+additional\s+)?ki\s*\+(\d+)\s+per\s+(?:type|agl|teq|int|str|phy)\s+ki\s+sphere\s+obtained",
    re.IGNORECASE,
)
_KI_BUILDUP_RE = re.compile(r"ki\s*\+\d+\s*\(up\s+to\s*\+(\d+)\)", re.IGNORECASE)
_KI_SOT_RE = re.compile(r"(?<!allies' )(?<!up to )\bki\s*\+(\d+)\b", re.IGNORECASE)
_KI_ATK_REQ_RE = re.compile(
    r"(?:attacking|activating\s+the\s+active\s+skill(?:\s+or\s+when\s+attacking)?)\s+with\s+(\d+)(?:\s+or\s+more)?\s+ki",
    re.IGNORECASE,
)
_KI_RECV_REQ_RE = re.compile(
    r"receiving\s+an\s+attack\s+with\s+(\d+)(?:\s+or\s+more)?\s+ki", re.IGNORECASE
)
_MIN_SPHERES_REQ_RE = re.compile(
    r"(\d+)\s+or\s+more\s+(?:rainbow\s+|type\s+|agl\s+|teq\s+|int\s+|str\s+|phy\s+)?ki\s+spheres?\s+obtained",
    re.IGNORECASE,
)
_ON_HIT_OR_GUARD_SECTION_RE = re.compile(
    r"\*([^*]*(?:when receiving|after receiving|after guard is activated|when guard is activated)[^*]*)\*([^*]+)",
    re.IGNORECASE,
)
_ON_EVADE_SECTION_RE = re.compile(
    r"\*([^*]*(?:after evading|every attack evaded|each attack evaded)[^*]*)\*([^*]+)",
    re.IGNORECASE,
)
_SLOT_2_3_SECTION_RE = re.compile(
    r"\*([^*]*(?:as the 2nd or 3rd attacker|as the 3rd attacker)[^*]*)\*([^*]+)",
    re.IGNORECASE,
)

_CHANCE_MAP: dict[str, int] = {
    "great": 70,
    "high": 50,
    "medium": 30,
    "rare": 10,
}


@dataclass(frozen=True, slots=True)
class GeneralizedMechanicsSnapshot:
    """Comprehensive generalized card mechanics extracted from passive + SA text."""

    has_scouter: bool = False
    scouter_turns: int = 0
    has_ally_cover: bool = False
    has_counter: bool = False
    has_sa_nullify: bool = False
    has_ki_blast_absorb: bool = False
    has_survive_ko: bool = False
    has_action_break: bool = False
    has_heal: bool = False
    heal_hp_pct: int = 0
    has_giant_form: bool = False
    crit_chance_percent: int = 0
    is_effective_all_types: bool = False
    additional_sa_count: int = 0
    has_guaranteed_hit: bool = False
    cancels_enemy_evasion: bool = False
    disables_enemy_guard: bool = False
    has_per_orb_scaling: bool = False
    cannot_attack: bool = False
    ally_support_atk_pct: int = 0
    ally_support_def_pct: int = 0
    ally_support_dr_pct: int = 0
    ally_support_crit_pct: int = 0
    ally_support_ki: int = 0
    ally_support_turns: int = 1
    seals_sa: bool = False
    stuns_enemy: bool = False
    lowers_enemy_def: bool = False
    stacks_on_hit: bool = False
    stacks_on_attack: bool = False
    stacks_on_dodge: bool = False
    has_turn_decay: bool = False
    has_hp_conditional_defense: bool = False
    ki_sot: int = 0
    ki_per_sphere: int = 0
    ki_per_rainbow_sphere: int = 0
    ki_per_type_sphere: int = 0
    ki_buildup_max: int = 0
    max_ki_requirement: int = 0
    receive_ki_requirement: int = 0
    min_spheres_required: int = 0
    is_ki_self_sufficient: bool = False
    has_on_hit_offensive_or_support: bool = False
    has_on_evade_buildup: bool = False
    has_slot_2_3_orb_or_support: bool = False

    def to_dict(self) -> dict[str, Any]:
        """Serializes snapshot to a JSON-safe dictionary."""
        return {name: getattr(self, name) for name in self.__slots__}

    @classmethod
    def from_dict(cls, data: dict[str, Any] | Any) -> GeneralizedMechanicsSnapshot:
        """Deserializes snapshot from a dictionary."""
        if isinstance(data, cls):
            return data
        if not isinstance(data, dict):
            return cls()
        raw = cast("dict[str, Any]", data)
        kwargs: dict[str, Any] = {}
        for name, fld in cls.__dataclass_fields__.items():
            if isinstance(fld.default, bool):
                kwargs[name] = safe_bool(raw.get(name), fld.default)
            else:
                kwargs[name] = safe_int(raw.get(name), fld.default)
        return cls(**kwargs)


def _extract_crit_chance(text: str) -> int:
    best = 0
    if _CRIT_GUARANTEED_RE.search(text):
        best = 100
    for m in _CRIT_EXACT_RE.finditer(text):
        best = max(best, min(100, int(m.group(1))))
    for m in _CRIT_PHRASE_RE.finditer(text):
        best = max(best, _CHANCE_MAP.get(m.group(1).lower(), 0))
    return best


def _extract_ally_support(text: str) -> tuple[int, int, int, int, int, int]:
    """Returns (atk_pct, def_pct, dr_pct, crit_pct, ki, turns)."""
    atk_pct = 0
    def_pct = 0
    dr_pct = 0
    crit_pct = 0
    ki = 0
    turns = 1
    for m in _ALLY_LINE_RE.finditer(text):
        line = m.group(0)
        if m_ki := _ALLY_KI_RE.search(line):
            ki = max(ki, int(m_ki.group(1)))
        if m_ad := _ALLY_ATK_DEF_RE.search(line):
            val = int(m_ad.group(1))
            atk_pct = max(atk_pct, val)
            def_pct = max(def_pct, val)
        else:
            if m_a := _ALLY_ATK_RE.search(line):
                atk_pct = max(atk_pct, int(m_a.group(1)))
            if m_d := _ALLY_DEF_RE.search(line):
                def_pct = max(def_pct, int(m_d.group(1)))
        if m_dr := _ALLY_DR_RE.search(line):
            dr_pct = max(dr_pct, int(m_dr.group(1)))
        if m_cr := _ALLY_CRIT_RE.search(line):
            crit_pct = max(crit_pct, int(m_cr.group(1)))
        if m_t := _ALLY_TURNS_RE.search(line):
            turns = max(turns, int(m_t.group(1)))
    return atk_pct, def_pct, dr_pct, crit_pct, ki, turns


def extract_generalized_mechanics(
    passive_text: str,
    sa_text: str = "",
) -> GeneralizedMechanicsSnapshot:
    """Extracts all generalized tactical mechanics from passive and Super Attack text."""
    p_clean = " ".join(_PASSIVE_MARKER_RE.sub("", passive_text or "").split())
    sa_clean = " ".join(_PASSIVE_MARKER_RE.sub("", sa_text or "").split())
    combined = f"{p_clean}\n{sa_clean}".strip()
    if not combined:
        return GeneralizedMechanicsSnapshot()

    has_scouter = bool(_SCOUTER_RE.search(p_clean))
    scouter_turns = 0
    if has_scouter and (m_sc := _SCOUTER_TURNS_RE.search(p_clean)):
        scouter_turns = int(m_sc.group(1))

    heal_pct = 100 if _FULL_HEAL_RE.search(p_clean) else 0
    for m_h in _HEAL_PCT_RE.finditer(p_clean):
        heal_pct = max(heal_pct, min(100, int(m_h.group(1))))
    if heal_pct == 0 and _CANDY_HEAL_RE.search(p_clean):
        heal_pct = 5

    add_sa_count = 0
    for m_sa in _ADD_SA_COUNT_RE.finditer(p_clean):
        add_sa_count += int(m_sa.group(1)) if m_sa.group(1) else 1

    sup_atk, sup_def, sup_dr, sup_crit, sup_ki, sup_turns = _extract_ally_support(p_clean)

    ki_per_sphere = max((int(m.group(1)) for m in _KI_PER_SPHERE_RE.finditer(p_clean)), default=0)
    ki_per_rbw = max((int(m.group(1)) for m in _KI_PER_RBW_RE.finditer(p_clean)), default=0)
    ki_per_type = max((int(m.group(1)) for m in _KI_PER_TYPE_RE.finditer(p_clean)), default=0)
    ki_buildup = max((int(m.group(1)) for m in _KI_BUILDUP_RE.finditer(p_clean)), default=0)
    p_no_sphere_ki = _KI_PER_SPHERE_RE.sub(
        "", _KI_PER_RBW_RE.sub("", _KI_PER_TYPE_RE.sub("", _KI_BUILDUP_RE.sub("", p_clean)))
    )
    ki_sot = max((int(m.group(1)) for m in _KI_SOT_RE.finditer(p_no_sphere_ki)), default=0)
    max_ki_req = max((int(m.group(1)) for m in _KI_ATK_REQ_RE.finditer(p_clean)), default=0)
    recv_ki_req = max((int(m.group(1)) for m in _KI_RECV_REQ_RE.finditer(p_clean)), default=0)
    max_ki_req = max(max_ki_req, recv_ki_req)
    min_spheres = max((int(m.group(1)) for m in _MIN_SPHERES_REQ_RE.finditer(p_clean)), default=0)
    # Typical dual-leader Ki (+6) + 4 spheres (~4 base Ki + passive Ki/sphere)
    est_ki_budget = (
        6 + 4 + ki_sot + (ki_per_sphere * 4) + (ki_per_rbw * 2) + (ki_per_type * 2) + ki_buildup
    )
    is_ki_ok = max_ki_req == 0 or est_ki_budget >= max_ki_req

    has_on_hit_off = any(
        bool(
            re.search(
                r"\batk\b|critical hit|additional super attack|allies'|ki\s*\+|counters? with",
                m.group(2),
                re.IGNORECASE,
            )
        )
        for m in _ON_HIT_OR_GUARD_SECTION_RE.finditer(p_clean)
    )
    has_on_evade = bool(_ON_EVADE_SECTION_RE.search(p_clean))
    has_s23_orb_sup = any(
        bool(re.search(r"changes?\s+ki\s+spheres?|allies'", m.group(2), re.IGNORECASE))
        for m in _SLOT_2_3_SECTION_RE.finditer(p_clean)
    )

    return GeneralizedMechanicsSnapshot(
        has_scouter=has_scouter,
        scouter_turns=scouter_turns,
        has_ally_cover=bool(_ALLY_COVER_RE.search(p_clean)),
        has_counter=bool(_COUNTER_RE.search(p_clean)),
        has_sa_nullify=bool(_SA_NULLIFY_RE.search(p_clean)),
        has_ki_blast_absorb=bool(_KI_ABSORB_RE.search(p_clean)),
        has_survive_ko=bool(_SURVIVE_KO_RE.search(p_clean)),
        has_action_break=bool(_ACTION_BREAK_RE.search(combined)),
        has_heal=heal_pct > 0,
        heal_hp_pct=heal_pct,
        has_giant_form=bool(_GIANT_FORM_RE.search(p_clean)),
        crit_chance_percent=_extract_crit_chance(combined),
        is_effective_all_types=bool(_EFFECTIVE_ALL_RE.search(combined)),
        additional_sa_count=add_sa_count,
        has_guaranteed_hit=bool(_GUARANTEED_HIT_RE.search(combined)),
        cancels_enemy_evasion=bool(_CANCEL_EVASION_RE.search(combined)),
        disables_enemy_guard=bool(_DISABLE_GUARD_RE.search(combined)),
        has_per_orb_scaling=bool(_PER_ORB_RE.search(p_clean)),
        cannot_attack=bool(_CANNOT_ATTACK_RE.search(p_clean)),
        ally_support_atk_pct=sup_atk,
        ally_support_def_pct=sup_def,
        ally_support_dr_pct=sup_dr,
        ally_support_crit_pct=sup_crit,
        ally_support_ki=sup_ki,
        ally_support_turns=sup_turns,
        seals_sa=bool(_SEAL_SA_RE.search(combined)),
        stuns_enemy=bool(_STUN_ENEMY_RE.search(combined)),
        lowers_enemy_def=bool(_LOWER_ENEMY_DEF_RE.search(combined)),
        stacks_on_hit=bool(_STACKS_HIT_RE.search(p_clean)),
        stacks_on_attack=bool(_STACKS_ATK_RE.search(p_clean)),
        stacks_on_dodge=bool(_STACKS_DODGE_RE.search(p_clean)),
        has_turn_decay=bool(_TURN_DECAY_RE.search(p_clean)),
        has_hp_conditional_defense=bool(_HP_COND_RE.search(p_clean)),
        ki_sot=ki_sot,
        ki_per_sphere=ki_per_sphere,
        ki_per_rainbow_sphere=ki_per_rbw,
        ki_per_type_sphere=ki_per_type,
        ki_buildup_max=ki_buildup,
        max_ki_requirement=max_ki_req,
        receive_ki_requirement=recv_ki_req,
        min_spheres_required=min_spheres,
        is_ki_self_sufficient=is_ki_ok,
        has_on_hit_offensive_or_support=has_on_hit_off,
        has_on_evade_buildup=has_on_evade,
        has_slot_2_3_orb_or_support=has_s23_orb_sup,
    )
