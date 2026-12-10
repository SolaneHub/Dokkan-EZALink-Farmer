"""Structured parser for DokkanDB Active Skills, Domains, Standby/Finish, and Transformations."""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any, cast

from dokkan_eza_link_farmer.ai.parsers._coerce import safe_int, safe_str

_TURN_ORDINAL_RE = re.compile(
    r"starting\s+from\s+the\s+(\d+)(?:st|nd|rd|th)\s+turn",
    re.IGNORECASE,
)
_DURATION_TURNS_RE = re.compile(r"for\s+(\d+)\s+turn", re.IGNORECASE)
_DOMAIN_DMG_INC_RE = re.compile(
    r"increases\s+damage\s+received\s+by\s+([^.;\n]+?)\s+by\s+(\d+)%",
    re.IGNORECASE,
)
_DOMAIN_STAT_BOOST_RE = re.compile(
    r"(?:allies'|allies)\s+(?:ki\s*\+\d+\s+and\s+)?(?:atk\s*&\s*def|def)\s*\+?(\d+)%",
    re.IGNORECASE,
)
_DOMAIN_ATK_BOOST_RE = re.compile(
    r"(?:allies'|allies)\s+(?:ki\s*\+\d+\s+and\s+)?atk(?:\s*&\s*def)?\s*\+?(\d+)%",
    re.IGNORECASE,
)
_ALLY_SUPPORT_PCT_RE = re.compile(
    r"allies'[^.;\n]*?(?:atk\s*&\s*def|def|atk|chance of performing a critical hit)\s*(?:by\s*)?\+?(\d+)%",
    re.IGNORECASE,
)
_HEAL_HP_PCT_RE = re.compile(r"recovers\s+(\d+)%\s*hp", re.IGNORECASE)
_EXCLUDED_PAREN_RE = re.compile(r"\(([^)]*?)\bexcluded\b[^)]*\)", re.IGNORECASE)
_CAT_ALLY_CLAUSE_RE = re.compile(
    r'((?:"[^"]+"(?:\s*(?:,|or)\s*)?)+)\s+Category\b',
    re.IGNORECASE,
)
_SA_TEMP_TURN_STRIP_RE = re.compile(
    r"(?:greatly|massively)?\s*raises\s+(?:atk\s*(?:and|&)\s*def|def\s*(?:and|&)\s*atk|def|atk)(?:\s+by\s+\d+%)?\s+for\s+\d+\s+turns?",
    re.IGNORECASE,
)
_SA_PERM_DEF_RE = re.compile(
    r"raises\s+(?:atk\s*(?:and|&)\s*def|def\s*(?:and|&)\s*atk|def)\b",
    re.IGNORECASE,
)


@dataclass(frozen=True, slots=True)
class ParsedActiveSkill:
    """Structured Active Skill metadata parsed from DokkanDB rows + text."""

    name: str = ""
    min_turn: int = 1
    hp_threshold_pct: int | None = None
    duration_turns: int = 1
    atk_boost_pct: int = 0
    def_boost_pct: int = 0
    dr_boost_pct: int = 0
    has_guard: bool = False
    has_taunt: bool = False
    has_survive_ko: bool = False
    has_ghost_usher: bool = False
    has_cleanse: bool = False
    hp_recovery_pct: int = 0
    transforms_to_card_id: int = 0
    is_giant_form: bool = False
    requires_no_domain: bool = False
    is_reversible_exchange: bool = False
    has_action_break: bool = False
    changes_ki_spheres: bool = False
    ally_support_pct: int = 0
    ally_support_turns: int = 1
    is_permanent_battle_support: bool = False
    guaranteed_crit: bool = False
    guaranteed_hit: bool = False


@dataclass(frozen=True, slots=True)
class ParsedDomain:
    """Structured Dokkan Field (Domain) metadata parsed from DokkanDB `dokkan_field_*`."""

    field_id: int = 0
    name: str = ""
    description: str = ""
    duration_turns: int = 3
    enemy_dmg_taken_pct: int = 0
    ally_dmg_taken_pct: int = 0
    affected_enemy_class: str = ""  # "Super", "Extreme", "All", or ""
    affected_ally_class: str = ""  # "Super", "Extreme", "All", or ""
    ally_def_boost_pct: int = 0
    ally_atk_boost_pct: int = 0


@dataclass(frozen=True, slots=True)
class ParsedStandby:
    """Structured Standby Skill & Finish Skill metadata parsed from DokkanDB."""

    name: str = ""
    condition: str = ""
    effect: str = ""
    min_turn: int = 3
    duration_turns: int = 5
    standby_form_id: int = 0
    finish_skill_names: tuple[str, ...] = ()
    finish_skill_effects: tuple[str, ...] = ()
    has_revive_counter: bool = False
    has_charge_nuke: bool = False
    finish_support_pct: int = 0
    finish_heals_hp_pct: int = 0
    finish_has_action_break_or_usher: bool = False
    transforms_on_finish: bool = False


@dataclass(frozen=True, slots=True)
class ParsedUnitSuperAttack:
    """Structured Unit Super Attack condition & bonus metadata."""

    name: str = ""
    effect: str = ""
    condition: str = ""
    required_ally_names: tuple[str, ...] = ()
    excluded_ally_names: tuple[str, ...] = ()
    required_categories: tuple[str, ...] = ()
    same_turn: bool = True
    stacks_def: bool = False
    raises_def_temp: bool = False
    ally_support_pct: int = 0
    has_action_break: bool = False
    lowers_enemy_atk: bool = False
    seals_or_stuns: bool = False
    is_aoe: bool = False


@dataclass(frozen=True, slots=True)
class ParsedExSuperAttack:
    """Structured EX Super Attack ('causes ultimate damage' in special_descriptions) metadata."""

    name: str = ""
    effect: str = ""
    stacks_def: bool = False
    raises_def_temp: bool = False
    has_guaranteed_dodge_turn: bool = False
    has_action_break: bool = False
    is_aoe: bool = False
    ally_support_pct: int = 0
    is_permanent_battle_support: bool = False
    full_heal: bool = False


def _extract_min_turn_from_text(text: str, default: int = 1) -> int:
    turns = [int(m.group(1)) for m in _TURN_ORDINAL_RE.finditer(text)]
    return min(turns) if turns else default


def _extract_duration_from_text(text: str, default: int = 1) -> int:
    m = _DURATION_TURNS_RE.search(text)
    return int(m.group(1)) if m else default


def parse_active_skill_structured(data: dict[str, Any]) -> ParsedActiveSkill | None:
    """Parses DokkanDB `active_skills_rows`, `active_skill_causality_rows`, and text."""
    name = safe_str(data.get("active_skill_name"), "").strip()
    cond = " ".join(safe_str(data.get("active_skill_condition"), "").split())
    eff = " ".join(safe_str(data.get("active_skill_effect"), "").split())
    rows = cast("list[Any]", data.get("active_skills_rows") or [])
    cau_rows = cast("list[Any]", data.get("active_skill_causality_rows") or [])

    if not name and not eff and not rows:
        return None

    eff_low = eff.lower()
    cond_low = cond.lower()

    turn_candidates: list[int] = []
    hp_threshold: int | None = None
    requires_no_domain = False
    is_reversible_exchange = "reversible exchange" in cond_low

    for raw_c in cau_rows:
        if not isinstance(raw_c, dict):
            continue
        c = cast("dict[str, Any]", raw_c)
        ctype = safe_int(c.get("causality_type"), -1)
        v1 = safe_int(c.get("cau_val1"), 0)
        if ctype in (5, 55) and v1 >= 0:
            turn_candidates.append(v1 + 1)
        elif ctype == 2 and v1 > 0:
            hp_threshold = v1 if hp_threshold is None else max(hp_threshold, v1)
        elif ctype == 58:
            requires_no_domain = True
        elif ctype == 66:
            is_reversible_exchange = True

    min_turn = (
        min(turn_candidates) if turn_candidates else _extract_min_turn_from_text(cond, default=1)
    )
    raw_turn = safe_int(data.get("active_skill_turn"), 0)
    duration = raw_turn if raw_turn > 0 else _extract_duration_from_text(eff, default=1)

    atk_boost = 0
    def_boost = 0
    dr_boost = 0
    has_guard = False
    has_taunt = "directs enemy" in eff_low and "attack" in eff_low
    has_survive_ko = "survive k.o" in eff_low or "survive ko" in eff_low
    has_ghost_usher = "delays" in eff_low or "cannot attack" in eff_low
    has_cleanse = "negative effect" in eff_low
    has_action_break = "disables an action" in eff_low or "disables enemy's action" in eff_low
    changes_ki_spheres = "changes" in eff_low and "ki spheres" in eff_low
    guaranteed_crit = "all attacks become critical hits" in eff_low
    guaranteed_hit = "attacks guaranteed to hit" in eff_low
    is_permanent_battle_support = "in battle" in eff_low and "allies" in eff_low
    sup_m = _ALLY_SUPPORT_PCT_RE.search(eff)
    ally_sup_pct = int(sup_m.group(1)) if sup_m else 0
    ally_sup_turns = _extract_duration_from_text(eff, default=1)
    hp_recovery = 0
    if m_heal := _HEAL_HP_PCT_RE.search(eff):
        hp_recovery = max(hp_recovery, int(m_heal.group(1)))
    if "fully recovers hp" in eff_low:
        hp_recovery = 100
    transforms_to = 0
    is_giant = (
        "giant form" in eff_low
        or "giant ape" in eff_low
        or "rage" in eff_low
        or eff_low.strip() == "rages"
    )

    for raw_r in rows:
        if not isinstance(raw_r, dict):
            continue
        r = cast("dict[str, Any]", raw_r)
        etype = safe_int(r.get("efficacy_type"), -1)
        calc = safe_int(r.get("calc_option"), -1)
        v1 = safe_int(r.get("eff_val1"), 0)
        v2 = safe_int(r.get("eff_val2"), 0)

        if etype == 1 and calc == 2:
            atk_boost += v1
        elif etype == 2 and calc == 2:
            def_boost += v1
        elif etype == 3 and calc == 2:
            atk_boost += v1
            def_boost += v2 or v1
        elif etype == 4 and calc == 2:
            hp_recovery = max(hp_recovery, v1)
        elif etype == 13 and calc == 2:
            dr_boost = max(dr_boost, 0, 100 - v1)
        elif etype == 22:
            has_cleanse = True
        elif etype == 52:
            has_survive_ko = True
        elif etype == 78:
            has_guard = True
        elif etype == 79 and v1 > 0:
            transforms_to = v1
            is_giant = True
        elif etype == 103 and v1 > 0:
            transforms_to = v1
        elif etype == 105:
            has_ghost_usher = True
        elif etype == 123:
            has_taunt = True
        elif etype == 131:
            is_reversible_exchange = True

    return ParsedActiveSkill(
        name=name,
        min_turn=min_turn,
        hp_threshold_pct=hp_threshold,
        duration_turns=duration,
        atk_boost_pct=atk_boost,
        def_boost_pct=def_boost,
        dr_boost_pct=dr_boost,
        has_guard=has_guard,
        has_taunt=has_taunt,
        has_survive_ko=has_survive_ko,
        has_ghost_usher=has_ghost_usher,
        has_cleanse=has_cleanse,
        hp_recovery_pct=hp_recovery,
        transforms_to_card_id=transforms_to,
        is_giant_form=is_giant,
        requires_no_domain=requires_no_domain,
        is_reversible_exchange=is_reversible_exchange,
        has_action_break=has_action_break,
        changes_ki_spheres=changes_ki_spheres,
        ally_support_pct=ally_sup_pct,
        ally_support_turns=ally_sup_turns,
        is_permanent_battle_support=is_permanent_battle_support,
        guaranteed_crit=guaranteed_crit,
        guaranteed_hit=guaranteed_hit,
    )


def parse_domain_structured(data: dict[str, Any]) -> ParsedDomain | None:
    """Parses DokkanDB `dokkan_field_*` Domain definitions into structured buffs & penalties."""
    field_id = safe_int(data.get("dokkan_field_id"), 0)
    name = safe_str(data.get("dokkan_field_name"), "").strip()
    desc = " ".join(safe_str(data.get("dokkan_field_description"), "").split())
    if not field_id and not name and not desc:
        return None

    active_eff = " ".join(safe_str(data.get("active_skill_effect"), "").split())
    raw_turn = safe_int(data.get("active_skill_turn"), 0)
    duration = (
        raw_turn if raw_turn > 1 else _extract_duration_from_text(active_eff or desc, default=3)
    )

    enemy_dmg_taken = 0
    ally_dmg_taken = 0
    affected_enemy_cls = ""
    affected_ally_cls = ""

    for m in _DOMAIN_DMG_INC_RE.finditer(desc):
        target_phrase = m.group(1).lower()
        pct = int(m.group(2))
        cls_label = (
            "Super"
            if "super class" in target_phrase
            else ("Extreme" if "extreme class" in target_phrase else "All")
        )
        if "enem" in target_phrase:
            enemy_dmg_taken = max(enemy_dmg_taken, pct)
            affected_enemy_cls = cls_label
        if "allies" in target_phrase or "ally" in target_phrase:
            ally_dmg_taken = max(ally_dmg_taken, pct)
            affected_ally_cls = cls_label

    def_m = _DOMAIN_STAT_BOOST_RE.search(desc)
    atk_m = _DOMAIN_ATK_BOOST_RE.search(desc)
    ally_def_boost = int(def_m.group(1)) if def_m else 0
    ally_atk_boost = int(atk_m.group(1)) if atk_m else 0

    return ParsedDomain(
        field_id=field_id,
        name=name,
        description=desc,
        duration_turns=duration,
        enemy_dmg_taken_pct=enemy_dmg_taken,
        ally_dmg_taken_pct=ally_dmg_taken,
        affected_enemy_class=affected_enemy_cls,
        affected_ally_class=affected_ally_cls,
        ally_def_boost_pct=ally_def_boost,
        ally_atk_boost_pct=ally_atk_boost,
    )


def parse_standby_structured(
    data: dict[str, Any],
    transformation_ids: list[int] | None = None,
    standby_form_data: dict[str, Any] | None = None,
) -> ParsedStandby | None:
    """Parses DokkanDB `standby_skill_*` and `finish_skill_*` (from base or Standby `40xxxxx` form)."""
    name = safe_str(data.get("standby_skill_name"), "").strip()
    cond = " ".join(safe_str(data.get("standby_skill_condition"), "").split())
    eff = " ".join(safe_str(data.get("standby_skill_effect"), "").split())
    st_dict = standby_form_data if isinstance(standby_form_data, dict) else {}
    raw_finish_names = cast(
        "list[Any]", data.get("finish_skill_names") or st_dict.get("finish_skill_names") or []
    )
    raw_finish_effects = cast(
        "list[Any]", data.get("finish_skill_effects") or st_dict.get("finish_skill_effects") or []
    )
    raw_finish_conds = cast(
        "list[Any]",
        data.get("finish_skill_conditions") or st_dict.get("finish_skill_conditions") or [],
    )
    finish_names = tuple(str(n).strip() for n in raw_finish_names if n)
    finish_effects = tuple(" ".join(str(x).split()) for x in raw_finish_effects if x)
    finish_conds = tuple(" ".join(str(x).split()) for x in raw_finish_conds if x)

    if not name and not eff and not finish_names and not finish_effects:
        return None

    tids = list(transformation_ids or [])
    standby_form_id = tids[0] if (name and tids) else 0
    min_turn = _extract_min_turn_from_text(cond, default=3)
    duration = _extract_duration_from_text(eff, default=5)
    finish_joined = " ".join((*finish_effects, *finish_conds)).lower()
    eff_low = f"{eff} {finish_joined}".lower()

    sup_pct = max(
        (int(m.group(1)) for m in _ALLY_SUPPORT_PCT_RE.finditer(finish_joined)), default=0
    )
    if "fully recovers hp" in finish_joined:
        heal_pct = 100
    else:
        heal_pct = max(
            (int(m.group(1)) for m in _HEAL_HP_PCT_RE.finditer(finish_joined)), default=0
        )

    return ParsedStandby(
        name=name,
        condition=cond,
        effect=eff,
        min_turn=min_turn,
        duration_turns=duration,
        standby_form_id=standby_form_id,
        finish_skill_names=finish_names,
        finish_skill_effects=finish_effects,
        has_revive_counter=(
            "reviv" in eff_low or "counter" in finish_joined or "ko'd" in finish_joined
        ),
        has_charge_nuke=(
            "charge count" in eff_low
            or "super-intense" in finish_joined
            or "ultimate damage" in finish_joined
            or bool(finish_names)
        ),
        finish_support_pct=sup_pct,
        finish_heals_hp_pct=heal_pct,
        finish_has_action_break_or_usher=(
            "disables enemy" in finish_joined or "delays" in finish_joined
        ),
        transforms_on_finish="awakens into" in finish_joined,
    )


def _parse_unit_sa_entry(name: str, desc: str, cond_raw: str) -> ParsedUnitSuperAttack:
    cond = " ".join(cond_raw.split())
    excluded: list[str] = []
    for m_ex in _EXCLUDED_PAREN_RE.finditer(cond):
        for tok in re.split(r",|\band\b|\bor\b", m_ex.group(1), flags=re.IGNORECASE):
            cleaned = tok.replace("etc.", "").replace('"', "").strip()
            if cleaned:
                excluded.append(cleaned)
    cond_no_excl = _EXCLUDED_PAREN_RE.sub("", cond)
    req_cats: list[str] = []
    for m_cat in _CAT_ALLY_CLAUSE_RE.finditer(cond_no_excl):
        req_cats.extend(re.findall(r'"([^"]+)"', m_cat.group(1)))
    cond_for_names = _CAT_ALLY_CLAUSE_RE.sub("", cond_no_excl)
    req_names = tuple(dict.fromkeys(re.findall(r'"([^"]+)"', cond_for_names)))

    eff_norm = " ".join(desc.split())
    eff_low = eff_norm.lower()
    stripped = _SA_TEMP_TURN_STRIP_RE.sub("", eff_low)
    stacks_def = bool(_SA_PERM_DEF_RE.search(stripped))
    raises_def_temp = not stacks_def and "def" in eff_low and "raises" in eff_low
    sup_pct = max((int(m.group(1)) for m in _ALLY_SUPPORT_PCT_RE.finditer(eff_low)), default=0)

    return ParsedUnitSuperAttack(
        name=name,
        effect=eff_norm,
        condition=cond,
        required_ally_names=req_names,
        excluded_ally_names=tuple(dict.fromkeys(excluded)),
        required_categories=tuple(dict.fromkeys(req_cats)),
        same_turn="same turn" in cond.lower() or not cond,
        stacks_def=stacks_def,
        raises_def_temp=raises_def_temp,
        ally_support_pct=sup_pct,
        has_action_break="disables enemy's action" in eff_low or "disables enemy" in eff_low,
        lowers_enemy_atk="lowers atk" in eff_low,
        seals_or_stuns="seals super attack" in eff_low or "stuns" in eff_low,
        is_aoe="all enemies" in eff_low,
    )


def _parse_ex_sa_entry(name: str, desc: str) -> ParsedExSuperAttack:
    eff_norm = " ".join(desc.split())
    eff_low = eff_norm.lower()
    stripped = _SA_TEMP_TURN_STRIP_RE.sub("", eff_low)
    stacks_def = bool(_SA_PERM_DEF_RE.search(stripped))
    raises_def_temp = not stacks_def and "def" in eff_low and "raises" in eff_low
    sup_pct = max((int(m.group(1)) for m in _ALLY_SUPPORT_PCT_RE.finditer(eff_low)), default=0)
    return ParsedExSuperAttack(
        name=name,
        effect=eff_norm,
        stacks_def=stacks_def,
        raises_def_temp=raises_def_temp,
        has_guaranteed_dodge_turn="evades enemy's attack" in eff_low and "for 1 turn" in eff_low,
        has_action_break="disables enemy's action" in eff_low or "disables enemy" in eff_low,
        is_aoe="all enemies" in eff_low,
        ally_support_pct=sup_pct,
        is_permanent_battle_support="allies'" in eff_low and "in battle" in eff_low,
        full_heal="fully recovers hp" in eff_low,
    )


def partition_super_attacks(
    data: dict[str, Any],
    *,
    card_is_eza: bool = False,
) -> tuple[list[str], tuple[ParsedUnitSuperAttack, ...], ParsedExSuperAttack | None]:
    """Splits a card's Super Attacks into `(base_sa_descs, unit_super_attacks, ex_super_attack)`."""
    use_eza = bool(card_is_eza and data.get("special_descriptions_eza"))
    raw_descs: Any = (
        data.get("special_descriptions_eza") if use_eza else data.get("special_descriptions")
    ) or []
    if not isinstance(raw_descs, (list, tuple)) or not raw_descs:
        return [], (), None
    descs = [str(s) for s in cast("list[Any] | tuple[Any, ...]", raw_descs)]

    raw_styles: Any = (
        (data.get("special_styles_eza") or data.get("special_styles"))
        if use_eza
        else data.get("special_styles")
    ) or []
    styles = (
        [str(s or "") for s in cast("list[Any]", raw_styles)]
        if isinstance(raw_styles, list)
        else []
    )
    raw_names: Any = (
        (data.get("special_names_eza") or data.get("special_names"))
        if use_eza
        else data.get("special_names")
    ) or []
    names = (
        [str(n or "") for n in cast("list[Any]", raw_names)] if isinstance(raw_names, list) else []
    )
    raw_caus: Any = (
        (data.get("causality_descriptions_eza") or data.get("causality_descriptions"))
        if use_eza
        else data.get("causality_descriptions")
    ) or []
    caus = [str(c or "") for c in cast("list[Any]", raw_caus)] if isinstance(raw_caus, list) else []
    raw_acts: Any = (
        (data.get("special_activation_rows_eza") or data.get("special_activation_rows"))
        if use_eza
        else data.get("special_activation_rows")
    ) or []
    acts = cast("list[Any]", raw_acts) if isinstance(raw_acts, list) else []

    base_descs: list[str] = []
    unit_sas: list[ParsedUnitSuperAttack] = []
    ex_sa: ParsedExSuperAttack | None = None

    for idx, desc in enumerate(descs):
        if not desc.strip():
            continue
        style_i = styles[idx].strip().lower() if idx < len(styles) else ""
        act_style_i = (
            str(cast("dict[str, Any]", acts[idx]).get("style") or "").strip().lower()
            if idx < len(acts) and isinstance(acts[idx], dict)
            else ""
        )
        name_i = names[idx].strip() if idx < len(names) else ""
        caus_i = caus[idx].strip() if idx < len(caus) else ""
        caus_low = caus_i.lower()

        is_unit_sa = (
            style_i == "condition"
            or act_style_i == "condition"
            or (
                bool(caus_i)
                and any(k in caus_low for k in ("ally", "allies", "same turn", "on the team"))
            )
        )
        if is_unit_sa:
            unit_sas.append(_parse_unit_sa_entry(name_i, desc, caus_i))
        elif "causes ultimate damage" in desc.lower():
            if ex_sa is None:
                ex_sa = _parse_ex_sa_entry(name_i, desc)
        else:
            base_descs.append(desc)

    if not base_descs and descs:
        base_descs = [d for d in descs if d.strip()][:1]
    return base_descs, tuple(unit_sas), ex_sa


def unit_sa_partner_matches(
    unit_sa: ParsedUnitSuperAttack,
    self_card: Any,
    ally: Any,
) -> bool:
    """Returns True if `ally` satisfies the partner requirement of `unit_sa`."""
    if ally is self_card:
        return False
    self_id = int(getattr(self_card, "id", 0) or 0)
    ally_id = int(getattr(ally, "id", 0) or 0)
    if self_id > 0 and ally_id == self_id:
        return False
    if not unit_sa.required_ally_names and not unit_sa.required_categories:
        return False
    ally_name_low = str(getattr(ally, "name", "") or "").lower()
    if any(ex.lower() in ally_name_low for ex in unit_sa.excluded_ally_names):
        return False
    if unit_sa.required_categories:
        ally_cats = {str(c).lower() for c in (getattr(ally, "categories", None) or ())}
        if not any(rc.lower() in ally_cats for rc in unit_sa.required_categories):
            return False
    return not unit_sa.required_ally_names or any(
        rn.lower() in ally_name_low for rn in unit_sa.required_ally_names
    )


def infer_form_kind_and_turn(
    *,
    form_id: int,
    form_index: int,
    form_name: str,
    base_card_name: str,
    active: ParsedActiveSkill | None,
    domain: ParsedDomain | None,
    standby: ParsedStandby | None,
) -> tuple[str, int]:
    """Determines `(form_kind, min_turn)` for a transformed/standby/exchange `CardForm`."""
    fname_low = form_name.lower()
    if " + " in base_card_name or (active is not None and active.is_reversible_exchange):
        return "exchange", (active.min_turn if active and active.min_turn > 1 else 4)
    if active is not None and active.transforms_to_card_id == form_id:
        if active.is_giant_form or "giant" in fname_low or "rage" in fname_low:
            return "giant", max(1, active.min_turn)
        if domain is not None:
            return "domain", max(1, active.min_turn)
        return "transformation", max(1, active.min_turn)
    if standby is not None:
        if standby.standby_form_id == form_id or form_index == 1:
            return "standby", max(1, standby.min_turn)
        # Post-standby final form (e.g. Jiren Full Power after Standby Finish)
        return "transformation", max(standby.min_turn + 2, 5)
    if "giant" in fname_low or "rage" in fname_low:
        return "giant", 3
    if active is not None and active.min_turn > 1:
        return "transformation", active.min_turn
    return "transformation", form_index + 3


def score_structured_mechanics(
    *,
    active: ParsedActiveSkill | None,
    domain: ParsedDomain | None,
    standby: ParsedStandby | None,
    leader_class: str,
    standby_dr: float = 0.0,
    standby_guard: bool = False,
    has_team_domain_conflict: bool = False,
    unit_super_attacks: tuple[ParsedUnitSuperAttack, ...] = (),
    ex_super_attack: ParsedExSuperAttack | None = None,
    self_card: Any = None,
    selected_team: Any = None,
    base_stacks_def: bool = False,
    has_multi_enemy_phase: bool = False,
) -> tuple[float, list[str], list[str]]:
    """Computes deterministic score delta, counter points, and penalties for structured mechanics."""
    delta = 0.0
    counters: list[str] = []
    penalties: list[str] = []

    if active is not None:
        if active.has_taunt:
            delta += 14.0
            counters.append(
                f"Active Skill Target Focus ('{active.name}'): directs all enemy attacks for 1 turn (+14.0)"
            )
        if active.has_survive_ko:
            delta += 10.0
            counters.append(
                f"Active Skill Survive K.O. ('{active.name}'): 1-turn lethal safety net (+10.0)"
            )
        if active.has_ghost_usher:
            delta += 12.0
            counters.append(
                f"Active Skill Ghost Usher ('{active.name}'): delays enemy attacks for 1 turn (+12.0)"
            )
        if active.is_giant_form:
            delta += 10.0
            counters.append(
                f"Giant Form Active Skill ('{active.name}'): absorbs Super Attacks & cancels AoE/Locks (+10.0)"
            )
        if active.has_cleanse and active.hp_recovery_pct >= 40:
            delta += 6.0
            counters.append(
                f"Active Skill Cleanse & {active.hp_recovery_pct}% Heal ('{active.name}') (+6.0)"
            )

    if domain is not None:
        if domain.ally_dmg_taken_pct > 0 and domain.affected_ally_class in (leader_class, "All"):
            delta -= 18.0
            penalties.append(
                f"Domain Friendly Fire ('{domain.name}'): increases {domain.affected_ally_class} Class allies' damage received by {domain.ally_dmg_taken_pct}% (-18.0)"
            )
        elif domain.enemy_dmg_taken_pct > 0:
            delta += 8.0
            counters.append(
                f"Domain Amplifier ('{domain.name}'): increases enemy damage received by {domain.enemy_dmg_taken_pct}% (+8.0)"
            )
        if has_team_domain_conflict:
            delta -= 12.0
            penalties.append(
                f"Domain Conflict ('{domain.name}'): overlaps with another Domain unit on the team (-12.0)"
            )

    if standby is not None:
        if standby_dr >= 50.0 or standby_guard:
            delta += 10.0
            guard_tag = " + Guard" if standby_guard else ""
            counters.append(
                f"Standby Tank Mode (T{standby.min_turn}+): {round(standby_dr)}% DR{guard_tag} (+10.0)"
            )
        f_label = standby.finish_skill_names[0] if standby.finish_skill_names else standby.name
        if standby.has_revive_counter and standby.finish_skill_names:
            delta += 12.0
            counters.append(
                f"Finish Skill Revive Counter ('{f_label}'): K.O. revival + counterattack (+12.0)"
            )
        elif standby.finish_skill_names:
            f_bonus = 4.0 if standby.has_charge_nuke else 2.0
            if standby.finish_support_pct >= 25 or standby.finish_heals_hp_pct >= 50:
                f_bonus += 4.0
            if standby.finish_has_action_break_or_usher:
                f_bonus += 4.0
            delta += f_bonus
            counters.append(f"Finish Skill ('{f_label}') tactical payoff (+{f_bonus:.1f})")

    if unit_super_attacks and selected_team and self_card is not None:
        for usa in unit_super_attacks:
            partner = next(
                (m for m in selected_team if unit_sa_partner_matches(usa, self_card, m)),
                None,
            )
            if partner is not None:
                u_bonus = 5.0
                if usa.stacks_def and not base_stacks_def:
                    u_bonus += 4.0
                if usa.has_action_break or usa.seals_or_stuns or usa.lowers_enemy_atk:
                    u_bonus += 2.0
                if usa.ally_support_pct >= 20:
                    u_bonus += 3.0
                if usa.is_aoe and has_multi_enemy_phase:
                    u_bonus += 2.0
                u_bonus = min(10.0, u_bonus)
                delta += u_bonus
                p_name = str(getattr(partner, "name", "ally")).replace("\n", " ").strip()
                u_label = usa.name or "Unit SA"
                counters.append(
                    f"Unit Super Attack ('{u_label}') unlocked by {p_name} (+{u_bonus:.1f})"
                )
                break

    if ex_super_attack is not None:
        ex_bonus = 3.5
        if ex_super_attack.has_guaranteed_dodge_turn:
            ex_bonus += 4.0
        if ex_super_attack.stacks_def and not base_stacks_def:
            ex_bonus += 3.5
        if (
            ex_super_attack.has_action_break
            or ex_super_attack.full_heal
            or ex_super_attack.is_permanent_battle_support
            or ex_super_attack.ally_support_pct >= 30
        ):
            ex_bonus += 3.0
        if ex_super_attack.is_aoe and has_multi_enemy_phase:
            ex_bonus += 2.0
        ex_bonus = min(10.0, ex_bonus)
        delta += ex_bonus
        ex_label = ex_super_attack.name or "Ultimate SA"
        counters.append(
            f"EX Super Attack ('{ex_label}'): ultimate damage trigger (+{ex_bonus:.1f})"
        )

    return delta, counters, penalties


__all__ = [
    "ParsedActiveSkill",
    "ParsedDomain",
    "ParsedExSuperAttack",
    "ParsedStandby",
    "ParsedUnitSuperAttack",
    "infer_form_kind_and_turn",
    "parse_active_skill_structured",
    "parse_domain_structured",
    "parse_standby_structured",
    "partition_super_attacks",
    "score_structured_mechanics",
    "unit_sa_partner_matches",
]
