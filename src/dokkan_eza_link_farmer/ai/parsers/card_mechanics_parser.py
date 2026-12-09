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
    has_revive_counter: bool = False
    has_charge_nuke: bool = False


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
    hp_recovery = 0
    transforms_to = 0
    is_giant = "giant form" in eff_low or "giant ape" in eff_low or "rage" in eff_low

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
) -> ParsedStandby | None:
    """Parses DokkanDB `standby_skill_*` and `finish_skill_*` metadata."""
    name = safe_str(data.get("standby_skill_name"), "").strip()
    cond = " ".join(safe_str(data.get("standby_skill_condition"), "").split())
    eff = " ".join(safe_str(data.get("standby_skill_effect"), "").split())
    raw_finish_names = cast("list[Any]", data.get("finish_skill_names") or [])
    finish_names = tuple(str(n).strip() for n in raw_finish_names if n)

    if not name and not eff and not finish_names:
        return None

    tids = list(transformation_ids or [])
    standby_form_id = tids[0] if (name and tids) else 0
    min_turn = _extract_min_turn_from_text(cond, default=3)
    duration = _extract_duration_from_text(eff, default=5)
    eff_low = (
        f"{eff} {' '.join(str(x) for x in cast('list[Any]', data.get('finish_skill_effects') or []))}"
    ).lower()

    return ParsedStandby(
        name=name,
        condition=cond,
        effect=eff,
        min_turn=min_turn,
        duration_turns=duration,
        standby_form_id=standby_form_id,
        finish_skill_names=finish_names,
        has_revive_counter="reviv" in eff_low or "counter" in eff_low,
        has_charge_nuke="charge count" in eff_low or bool(finish_names),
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
) -> tuple[float, list[str], list[str]]:
    """Computes deterministic score delta, counter points, and penalties for Active/Domain/Standby."""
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

    if standby is not None and (standby_dr >= 50.0 or standby_guard):
        delta += 10.0
        guard_tag = " + Guard" if standby_guard else ""
        counters.append(
            f"Standby Tank Mode (T{standby.min_turn}+): {round(standby_dr)}% DR{guard_tag} (+10.0)"
        )

    return delta, counters, penalties


__all__ = [
    "ParsedActiveSkill",
    "ParsedDomain",
    "ParsedStandby",
    "infer_form_kind_and_turn",
    "parse_active_skill_structured",
    "parse_domain_structured",
    "parse_standby_structured",
    "score_structured_mechanics",
]
