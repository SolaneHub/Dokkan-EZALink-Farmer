"""Deterministic 55% Hidden Potential / Link Lv.10 defense & survival stats engine."""

from __future__ import annotations

import contextlib
import re
from collections import OrderedDict
from dataclasses import dataclass
from typing import Any, Protocol, cast
from weakref import WeakKeyDictionary

from dokkan_scouter.ai.parsers._coerce import safe_float, safe_int
from dokkan_scouter.ai.parsers.card_mechanics_parser import (
    ParsedActiveSkill,
    ParsedDomain,
    ParsedExSuperAttack,
    ParsedStandby,
    ParsedUnitSuperAttack,
    parse_active_skill_structured,
    parse_domain_structured,
    parse_standby_structured,
    partition_super_attacks,
)
from dokkan_scouter.ai.parsers.passive_text_rules import BEFORE_RECEIVING_PATTERNS
from dokkan_scouter.ai.parsers.skill_parser import parse_passive_snapshot

PHASE_1_TIMINGS = frozenset({1, 15})
PHASE_2_TIMINGS = frozenset({4, 5, 7})
# Dokkan element IDs: 0/10/20=AGL, 1/11/21=TEQ, 2/12/22=INT, 3/13/23=STR, 4/14/24=PHY
INT_ELEMENTS = frozenset({2, 12, 22})

# Causality types that represent conditional triggers (HP, hits, attacks, Ki, etc.)
# rather than unconditional or Entrance-turn (34) buffs.
_CONDITIONAL_CAUSALITY_TYPES = frozenset({3, 5, 19, 24, 40, 41, 42, 43, 44, 51, 55})
_PHASE_2_ATTACK_CAUSALITY_TYPES = frozenset({24, 41, 42, 43})


class DokkanDBStatsProtocol(Protocol):
    """Minimal protocol for fetching structured card stats, passives, and links."""

    def get_card(
        self,
        card_id: int,
        region: str = "glb",
        force_refresh: bool = False,
        cache_only: bool = False,
    ) -> dict[str, Any] | None: ...

    def get_card_stats_with_hp(
        self,
        card_id: int,
        region: str = "glb",
        force_refresh: bool = False,
        cache_only: bool = False,
    ) -> dict[str, Any] | None: ...

    def get_card_calculator_passive(
        self,
        card_id: int,
        region: str = "glb",
        force_refresh: bool = False,
        cache_only: bool = False,
    ) -> dict[str, Any] | None: ...

    def get_link_skills_lv10(
        self,
        link_ids: list[int],
        region: str = "glb",
        force_refresh: bool = False,
        cache_only: bool = False,
    ) -> dict[int, dict[str, Any]]: ...


@dataclass(frozen=True, slots=True)
class StructuredDefenseProfile:
    """Computed 55% HiPo / Link Lv.10 / 0 Skill Orb defense & survival profile."""

    base_def_55: int
    pre_attack_def: float
    post_attack_def: float
    pre_hit_dr: float
    post_attack_dr: float
    pre_hit_guard: bool
    post_attack_guard: bool
    dodge_chance: float
    int_free_dodge: float
    link_def_pct: float
    temp_guard_turns: int
    temp_dr_turns: int
    sa_def_raise_pct: float = 0.0
    temp_pre_hit_dr: float = 0.0
    temp_pre_hit_guard: bool = False


def _is_unconditional_or_entrance(row: dict[str, Any]) -> bool:
    """Return True if row is unconditional or an Entrance-turn (causality_type=34) buff."""
    causality_rows = cast("list[dict[str, Any]]", row.get("causality_rows") or [])
    if not causality_rows:
        return True
    for c in causality_rows:
        ctype = safe_int(c.get("causality_type"), -1)
        if ctype in _CONDITIONAL_CAUSALITY_TYPES:
            return False
    return all(safe_int(c.get("causality_type"), -1) == 34 for c in causality_rows)


def _is_phase2_attack_eligible(row: dict[str, Any]) -> bool:
    """Return True if a Phase 2 row is unconditional, SA-triggered, or <=18 Ki on attack."""
    if safe_int(row.get("probability"), 100) < 100:
        return False
    causality_rows = cast("list[dict[str, Any]]", row.get("causality_rows") or [])
    if not causality_rows:
        return True
    timing = safe_int(row.get("exec_timing_type"), -1)
    for c in causality_rows:
        ctype = safe_int(c.get("causality_type"), -1)
        if ctype in _PHASE_2_ATTACK_CAUSALITY_TYPES:
            continue
        # DokkanDB Ki-meter SA trigger (causality_type=3, <=18 Ki => cau_val1 in [0, 600])
        if ctype == 3 and timing in (4, 7) and 0 <= safe_int(c.get("cau_val1"), 0) <= 600:
            continue
        return False
    return True


def _is_filtered_ally_support_row(row: dict[str, Any]) -> bool:
    """Return True for category/ally-filtered support rows (`target_type=2` + `sub_target_type_set_id>0`).

    DokkanDB's stats calculator does not unconditionally credit filtered ally support rows to self.
    """
    return (
        safe_int(row.get("target_type"), 0) == 2
        and safe_int(row.get("sub_target_type_set_id"), 0) > 0
    )


def _is_slot23_position_row(row: dict[str, Any]) -> bool:
    """Return True if a timing=11 row targets Slot 2 or Slot 3 (causality_type=19, cau_val1 in {1, 2})."""
    if safe_int(row.get("probability"), 100) < 100:
        return False
    causality_rows = cast("list[dict[str, Any]]", row.get("causality_rows") or [])
    if not causality_rows:
        return False
    if not all(safe_int(c.get("causality_type"), -1) == 19 for c in causality_rows):
        return False
    return any(safe_int(c.get("cau_val1"), -1) in (1, 2) for c in causality_rows)


_SA_DEF_EXPLICIT_RE = re.compile(
    r"raises\s+(?:atk\s*&\s*)?def\s+by\s+(\d+)%",
    re.IGNORECASE,
)


def _extract_sa_def_raise_pct(card: dict[str, Any]) -> float:
    """Extracts the single-SA DEF raise percentage from guaranteed base SAs (EZA > Base)."""
    has_eza_sa = bool(card.get("special_descriptions_eza"))
    base_descs, _, _ = partition_super_attacks(card, card_is_eza=has_eza_sa)
    descs: Any = (
        base_descs or card.get("special_descriptions_eza") or card.get("special_descriptions") or []
    )
    if not isinstance(descs, list):
        return 0.0
    best = 0.0
    for raw in cast("list[Any]", descs):
        text = " ".join(str(raw or "").split()).lower()
        if "def" not in text or "raises" not in text:
            continue
        # Ignore ally-only raises (e.g., "raises allies' ATK by 30%")
        if "allies'" in text and "raises atk & def" not in text and "raises def" not in text:
            continue
        explicit = _SA_DEF_EXPLICIT_RE.search(text)
        if explicit:
            best = max(best, float(int(explicit.group(1))))
            continue
        if "massively raises" in text and (
            "def" in text.split("causes")[0] or "raises def" in text or "atk & def" in text
        ):
            best = max(best, 100.0)
        elif "greatly raises" in text and (
            "def" in text.split("causes")[0] or "raises def" in text or "atk & def" in text
        ):
            best = max(best, 50.0)
        elif "raises atk & def" in text or "raises def" in text:
            best = max(best, 30.0)
    return best


def _extract_def_pct(row: dict[str, Any]) -> float:
    eff = safe_int(row.get("efficacy_type"), -1)
    calc = safe_int(row.get("calc_option"), -1)
    if calc != 2:
        return 0.0
    if eff == 2:
        return safe_float(row.get("eff_value1"))
    if eff == 3:
        return safe_float(row.get("eff_value2"))
    return 0.0


def _extract_dr_pct(row: dict[str, Any]) -> float:
    eff = safe_int(row.get("efficacy_type"), -1)
    calc = safe_int(row.get("calc_option"), -1)
    prob = safe_int(row.get("probability"), 100)
    if prob < 100:
        return 0.0
    if eff == 13 and calc in (0, 2):
        # In DokkanDB, efficacy_type=13 stores residual damage taken % (e.g. 60 => 40% DR).
        return max(0.0, 100.0 - safe_float(row.get("eff_value1")))
    return 0.0


def _extract_dodge_pct(row: dict[str, Any]) -> float:
    eff = safe_int(row.get("efficacy_type"), -1)
    calc = safe_int(row.get("calc_option"), -1)
    if eff == 91 and (calc == 2 or (calc == 0 and safe_int(row.get("eff_value1")) == 100)):
        return safe_float(row.get("eff_value1"))
    return 0.0


def _is_guard_row(row: dict[str, Any]) -> bool:
    return (
        safe_int(row.get("efficacy_type"), -1) == 78 and safe_int(row.get("calc_option"), -1) == 0
    )


def _compute_base_def_55(card: dict[str, Any], stats: dict[str, Any]) -> int:
    if not stats:
        return 0
    for table_key in ("def_table_eza", "def_table_max"):
        tbl = stats.get(table_key)
        if isinstance(tbl, dict):
            tbl_dict = cast("dict[Any, Any]", tbl)
            val_55 = safe_int(tbl_dict.get("55") if "55" in tbl_dict else tbl_dict.get(55), 0)
            if val_55 > 0:
                return val_55
    eza_def = safe_int(stats.get("def_max_eza"))
    base_def = (
        eza_def
        if eza_def > 0
        else (safe_int(stats.get("def_max")) or safe_int(card.get("def_max")))
    )
    if base_def <= 0:
        return 0
    rarity = safe_int(card.get("rarity"))
    # Standard DFE/LR/summonable UR receive +2000 DEF at 55%; F2P/lower-rarity receive +1200.
    hipo_bonus = 2000 if rarity >= 4 else 1200
    return base_def + hipo_bonus


def sum_link_def_and_survival(
    link_map: dict[int, dict[str, Any]], shared_link_ids: list[int]
) -> tuple[float, float, float]:
    link_def_pct = 0.0
    link_dr_pct = 0.0
    link_dodge_pct = 0.0
    for lid in shared_link_ids:
        link_data = link_map.get(lid)
        if not link_data:
            continue
        for raw_eff in cast("list[Any]", link_data.get("efficacies_10") or []):
            if not isinstance(raw_eff, dict):
                continue
            eff = cast("dict[str, Any]", raw_eff)
            link_def_pct += _extract_def_pct(eff)
            link_dr_pct += _extract_dr_pct(eff)
            link_dodge_pct += _extract_dodge_pct(eff)
    return link_def_pct, link_dr_pct, link_dodge_pct


_MAX_MEM_CACHE_ENTRIES = 2048
type _ProfileCacheKey = tuple[int, float, tuple[int, ...], str]
type _MechanicsCacheKey = tuple[int, str]
_PROFILE_MEM_CACHES: WeakKeyDictionary[
    object, OrderedDict[_ProfileCacheKey, StructuredDefenseProfile]
] = WeakKeyDictionary()
_MECHANICS_MEM_CACHES: WeakKeyDictionary[
    object, OrderedDict[_MechanicsCacheKey, StructuredCardMechanics | None]
] = WeakKeyDictionary()


def _get_client_cache[K, V](
    store: WeakKeyDictionary[object, OrderedDict[K, V]],
    client: object,
) -> OrderedDict[K, V] | None:
    try:
        cache = store.get(client)
        if cache is None:
            new_cache: OrderedDict[K, V] = OrderedDict()
            store[client] = new_cache
            return new_cache
    except TypeError:
        return None
    return cache


def _lru_get[K, V](cache: OrderedDict[K, V], key: K) -> tuple[bool, V | None]:
    if key in cache:
        cache.move_to_end(key)
        return True, cache[key]
    return False, None


def _lru_set[K, V](cache: OrderedDict[K, V], key: K, value: V) -> None:
    cache[key] = value
    cache.move_to_end(key)
    if len(cache) > _MAX_MEM_CACHE_ENTRIES:
        cache.popitem(last=False)


@dataclass(frozen=True, slots=True)
class StructuredCardMechanics:
    """Cached structured Active Skill, Domain, Standby/Finish, Unit SA, EX SA, and Transform IDs."""

    active: ParsedActiveSkill | None = None
    domain: ParsedDomain | None = None
    standby: ParsedStandby | None = None
    unit_super_attacks: tuple[ParsedUnitSuperAttack, ...] = ()
    ex_super_attack: ParsedExSuperAttack | None = None
    transformation_ids: tuple[int, ...] = ()


def _empty_defense_profile() -> StructuredDefenseProfile:
    return StructuredDefenseProfile(
        base_def_55=0,
        pre_attack_def=0.0,
        post_attack_def=0.0,
        pre_hit_dr=0.0,
        post_attack_dr=0.0,
        pre_hit_guard=False,
        post_attack_guard=False,
        dodge_chance=0.0,
        int_free_dodge=0.0,
        link_def_pct=0.0,
        temp_guard_turns=0,
        temp_dr_turns=0,
        sa_def_raise_pct=0.0,
    )


def _extract_active_passive_text(card: dict[str, Any]) -> str:
    """Extracts the most advanced passive skill text from a raw DokkanDB card payload."""
    base_text = ""
    reg_key = ""
    for key, rk in (
        ("eza_passive_skill_description", "eza_passive_skill_description_regular"),
        ("passive_skill_description", "passive_skill_description_regular"),
        ("passive_skill", ""),
    ):
        val = card.get(key)
        if isinstance(val, str) and val.strip():
            base_text = val
            reg_key = rk
            break
    if reg_key:
        reg_val = card.get(reg_key) or card.get("passive_skill_description_regular")
        if isinstance(reg_val, str) and reg_val.strip() and reg_val.strip() not in base_text:
            return f"{base_text}\n{reg_val}".strip() if base_text else reg_val.strip()
    return base_text


def _select_active_variant(variants: list[dict[str, Any]]) -> dict[str, Any]:
    """Selects the most advanced passive variant (SEZA > EZA > Base > Pre-EZA)."""
    priority = {"seza": 3, "super-eza": 3, "eza": 2, "base": 1, "pre-eza": 0, "pre_eza": 0}
    return max(
        variants,
        key=lambda v: (
            priority.get(str(v.get("variant") or "").strip().lower(), 1),
            len(v.get("rows") or []),
        ),
    )


def compute_defense_profile(
    card_id: int,
    lead_pct: float,
    shared_link_ids: list[int] | None = None,
    client: DokkanDBStatsProtocol | None = None,
    region: str = "glb",
    cache_only: bool = False,
    fallback_base_def_55: int = 0,
) -> StructuredDefenseProfile:
    """Compute 55% HiPo / Link Lv.10 / 0 Skill Orb defense & survival profile for a card."""
    if client is None:
        return _empty_defense_profile()

    link_ids = [int(x) for x in (shared_link_ids or []) if int(x) > 0]
    cache_key: _ProfileCacheKey = (int(card_id), float(lead_pct), tuple(link_ids), region.lower())
    profile_cache = (
        _get_client_cache(_PROFILE_MEM_CACHES, client)
        if (cache_only and fallback_base_def_55 <= 0)
        else None
    )
    if profile_cache is not None:
        hit, cached_prof = _lru_get(profile_cache, cache_key)
        if hit and cached_prof is not None:
            return cached_prof

    if cache_only:
        card = (
            client.get_card(card_id, region=region, cache_only=True)
            if hasattr(client, "get_card")
            else None
        ) or {}
        stats = (
            client.get_card_stats_with_hp(card_id, region=region, cache_only=True) or {}
            if card
            else {}
        )
        passive_data = (
            client.get_card_calculator_passive(card_id, region=region, cache_only=True) or {}
            if card and (stats or fallback_base_def_55 > 0)
            else {}
        )
        if not card or (not stats and fallback_base_def_55 <= 0) or not passive_data:
            empty_prof = StructuredDefenseProfile(
                base_def_55=0,
                pre_attack_def=0.0,
                post_attack_def=0.0,
                pre_hit_dr=0.0,
                post_attack_dr=0.0,
                pre_hit_guard=False,
                post_attack_guard=False,
                dodge_chance=0.0,
                int_free_dodge=0.0,
                link_def_pct=0.0,
                temp_guard_turns=0,
                temp_dr_turns=0,
                sa_def_raise_pct=0.0,
            )
            if profile_cache is not None:
                _lru_set(profile_cache, cache_key, empty_prof)
            return empty_prof
    else:
        card = client.get_card(card_id, region=region) or {}
        stats = client.get_card_stats_with_hp(card_id, region=region) or {}
        passive_data = client.get_card_calculator_passive(card_id, region=region) or {}

    base_def_55 = _compute_base_def_55(card, stats) or int(fallback_base_def_55)
    if base_def_55 <= 0:
        return StructuredDefenseProfile(
            base_def_55=0,
            pre_attack_def=0.0,
            post_attack_def=0.0,
            pre_hit_dr=0.0,
            post_attack_dr=0.0,
            pre_hit_guard=False,
            post_attack_guard=False,
            dodge_chance=0.0,
            int_free_dodge=0.0,
            link_def_pct=0.0,
            temp_guard_turns=0,
            temp_dr_turns=0,
            sa_def_raise_pct=0.0,
        )
    element = safe_int(card.get("element"), -1)
    int_free_dodge = 5.0 if element in INT_ELEMENTS else 0.0

    if link_ids:
        link_map = (
            client.get_link_skills_lv10(link_ids, region=region, cache_only=True)
            if cache_only
            else client.get_link_skills_lv10(link_ids, region=region)
        )
    else:
        link_map = {}
    link_def_pct, link_dr_pct, link_dodge_pct = sum_link_def_and_survival(link_map, link_ids)

    variants: list[dict[str, Any]] = cast(
        "list[dict[str, Any]]", passive_data.get("variants") or []
    )
    active_variant = _select_active_variant(variants) if variants else {}
    rows: list[dict[str, Any]] = active_variant.get("rows", []) if active_variant else []
    if not rows:
        empty_prof = StructuredDefenseProfile(
            base_def_55=0,
            pre_attack_def=0.0,
            post_attack_def=0.0,
            pre_hit_dr=0.0,
            post_attack_dr=0.0,
            pre_hit_guard=False,
            post_attack_guard=False,
            dodge_chance=0.0,
            int_free_dodge=0.0,
            link_def_pct=0.0,
            temp_guard_turns=0,
            temp_dr_turns=0,
        )
        if profile_cache is not None:
            _lru_set(profile_cache, cache_key, empty_prof)
        return empty_prof

    phase1_def_pct = 0.0
    phase2_def_pct = 0.0
    pre_hit_dr = link_dr_pct
    post_attack_dr_add = 0.0
    pre_hit_guard = False
    post_attack_guard = False
    dodge_chance = int_free_dodge + link_dodge_pct
    temp_guard_turns = 0
    temp_dr_turns = 0
    temp_pre_hit_dr = 0.0
    temp_pre_hit_guard = False

    for row in rows:
        if _is_filtered_ally_support_row(row):
            continue
        timing = safe_int(row.get("exec_timing_type"), -1)
        turn = safe_int(row.get("turn"), 1)
        is_once = safe_int(row.get("is_once"), 0)

        if timing in PHASE_1_TIMINGS and _is_unconditional_or_entrance(row):
            raw_turn = row.get("turn")
            is_t1_only = is_once == 1 and raw_turn is not None and safe_int(raw_turn, 0) <= 1
            phase1_def_pct += _extract_def_pct(row)
            dr = _extract_dr_pct(row)
            if dr > 0:
                if is_t1_only:
                    temp_dr_turns = max(temp_dr_turns, 1)
                elif is_once == 1 and 1 <= turn < 99:
                    temp_pre_hit_dr = max(temp_pre_hit_dr, dr)
                    temp_dr_turns = max(temp_dr_turns, turn)
                elif is_once == 1 and turn >= 99:
                    pre_hit_dr = max(pre_hit_dr, dr)
                else:
                    pre_hit_dr += dr
            if _is_guard_row(row):
                if is_t1_only:
                    temp_guard_turns = max(temp_guard_turns, 1)
                elif is_once == 1 and 1 <= turn < 99:
                    temp_pre_hit_guard = True
                    temp_guard_turns = max(temp_guard_turns, turn)
                else:
                    pre_hit_guard = True
            if timing == 1 and not is_t1_only:
                dodge_chance += _extract_dodge_pct(row)
        elif timing in PHASE_2_TIMINGS and _is_phase2_attack_eligible(row):
            phase2_def_pct += _extract_def_pct(row)
            post_attack_dr_add += _extract_dr_pct(row)
            eff = safe_int(row.get("efficacy_type"), -1)
            v3 = safe_int(row.get("eff_value3"), -1)
            # Incremental DEF per attack performed (efficacy_type=98, eff_value3=1): 1 attack conservative
            if eff == 98 and v3 == 1 and safe_int(row.get("calc_option"), -1) == 2:
                step = safe_float(row.get("eff_value1"))
                cap = safe_float(row.get("eff_value2"))
                phase2_def_pct += min(cap, step) if cap > 0 else step
            # Incremental within-the-turn DR per attack (efficacy_type=98, eff_value3=4, turn=1)
            elif timing == 4 and eff == 98 and v3 == 4 and turn == 1:
                step = safe_float(row.get("eff_value1"))
                cap = safe_float(row.get("eff_value2"))
                post_attack_dr_add += min(cap, step * 3.0) if cap > 0 else step * 3.0
            if _is_guard_row(row):
                post_attack_guard = True
        elif (
            timing == 6
            and not (row.get("causality_rows") or [])
            and safe_int(row.get("probability"), 100) >= 100
        ):
            # Unconditional "when receiving an attack" buffs: DEF multiplies in Phase 2, DR/Guard apply pre-hit.
            phase2_def_pct += _extract_def_pct(row)
            pre_hit_dr += _extract_dr_pct(row)
            if _is_guard_row(row):
                pre_hit_guard = True
        elif timing == 11 and _is_slot23_position_row(row):
            # Slot 2/3 position-restricted buffs: credit only to post-attack/floater stats, never Slot 1 pre-hit.
            phase2_def_pct += _extract_def_pct(row)
            post_attack_dr_add += _extract_dr_pct(row)
            if _is_guard_row(row):
                post_attack_guard = True

    sa_def_raise_pct = _extract_sa_def_raise_pct(card)
    lead_mult = 1.0 + (2.0 * lead_pct / 100.0)
    pre_attack_def = (
        base_def_55 * lead_mult * (1.0 + phase1_def_pct / 100.0) * (1.0 + link_def_pct / 100.0)
    )
    post_attack_def = (
        pre_attack_def * (1.0 + phase2_def_pct / 100.0) * (1.0 + sa_def_raise_pct / 100.0)
    )

    post_attack_dr_base = pre_hit_dr
    passive_text = _extract_active_passive_text(card)
    if passive_text and pre_hit_dr > link_dr_pct:
        passive_low = passive_text.lower()
        has_before_recv = any(p in passive_low for p in BEFORE_RECEIVING_PATTERNS)
        if has_before_recv or (not pre_hit_guard and post_attack_guard):
            snap = parse_passive_snapshot(passive_text)
            if (has_before_recv and snap.is_once_only_dr) or (
                (snap.is_once_only_dr or snap.has_pre_attack_only_dr)
                and (snap.has_on_hit_guard or (not pre_hit_guard and post_attack_guard))
            ):
                post_attack_dr_base = min(pre_hit_dr, float(snap.permanent_dr) + link_dr_pct)

    profile = StructuredDefenseProfile(
        base_def_55=base_def_55,
        pre_attack_def=round(pre_attack_def, 1),
        post_attack_def=round(post_attack_def, 1),
        pre_hit_dr=min(100.0, pre_hit_dr),
        post_attack_dr=min(100.0, post_attack_dr_base + post_attack_dr_add),
        pre_hit_guard=pre_hit_guard,
        post_attack_guard=pre_hit_guard or post_attack_guard,
        dodge_chance=min(100.0, dodge_chance),
        int_free_dodge=int_free_dodge,
        link_def_pct=link_def_pct,
        temp_guard_turns=temp_guard_turns,
        temp_dr_turns=temp_dr_turns,
        sa_def_raise_pct=sa_def_raise_pct,
        temp_pre_hit_dr=min(100.0, temp_pre_hit_dr),
        temp_pre_hit_guard=temp_pre_hit_guard,
    )
    if profile_cache is not None:
        _lru_set(profile_cache, cache_key, profile)
    return profile


def clear_profile_mem_cache() -> None:
    """Clears the in-memory structured defense profile & mechanics caches."""
    _PROFILE_MEM_CACHES.clear()
    _MECHANICS_MEM_CACHES.clear()


def compute_card_mechanics(
    card_id: int,
    *,
    client: DokkanDBStatsProtocol | None = None,
    region: str = "glb",
    cache_only: bool = True,
) -> StructuredCardMechanics | None:
    """Returns cached structured Active Skill, Domain, Standby, and transformation IDs."""
    cid = int(card_id)
    if cid <= 0 or client is None:
        return None
    mkey: _MechanicsCacheKey = (cid, region.lower())
    mech_cache = _get_client_cache(_MECHANICS_MEM_CACHES, client) if cache_only else None
    if mech_cache is not None:
        hit, cached_mech = _lru_get(mech_cache, mkey)
        if hit:
            return cached_mech

    card = client.get_card(cid, region=region, cache_only=cache_only)
    if not isinstance(card, dict) or not card:
        if mech_cache is not None:
            _lru_set(mech_cache, mkey, None)
        return None

    raw_tids: Any = card.get("transformation_ids") or []
    tids = tuple(
        t
        for x in (cast("list[Any]", raw_tids) if isinstance(raw_tids, list) else [])
        if (t := safe_int(x, 0)) > 0
    )
    standby_form_card = (
        client.get_card(tids[0], region=region, cache_only=cache_only)
        if (tids and (card.get("standby_skill_name") or card.get("standby_skill_effect")))
        else None
    )
    _, unit_sas, ex_sa = partition_super_attacks(
        card,
        card_is_eza=bool(
            card.get("special_descriptions_eza") or card.get("eza_passive_skill_description")
        ),
    )
    mech = StructuredCardMechanics(
        active=parse_active_skill_structured(card),
        domain=parse_domain_structured(card),
        standby=parse_standby_structured(card, list(tids), standby_form_data=standby_form_card),
        unit_super_attacks=unit_sas,
        ex_super_attack=ex_sa,
        transformation_ids=tids,
    )
    if mech_cache is not None:
        _lru_set(mech_cache, mkey, mech)
    return mech


def compute_multi_form_profiles(
    card_id: int,
    lead_pct: float,
    *,
    transformation_ids: list[int] | None = None,
    shared_link_ids: list[int] | None = None,
    client: DokkanDBStatsProtocol | None = None,
    region: str = "glb",
    cache_only: bool = True,
) -> dict[int, StructuredDefenseProfile]:
    """Computes 55% HiPo profiles for base `card_id` and all its transformed/standby/exchange forms."""
    profiles: dict[int, StructuredDefenseProfile] = {}
    base_prof = compute_defense_profile(
        card_id,
        lead_pct=lead_pct,
        shared_link_ids=shared_link_ids,
        client=client,
        region=region,
        cache_only=cache_only,
    )
    if base_prof.base_def_55 > 0:
        profiles[int(card_id)] = base_prof

    tids: list[int] = [int(t) for t in (transformation_ids or []) if int(t) > 0]
    if not tids:
        mech = compute_card_mechanics(card_id, client=client, region=region, cache_only=cache_only)
        if mech is not None:
            tids = list(mech.transformation_ids)

    for tid in tids:
        f_prof = compute_defense_profile(
            tid,
            lead_pct=lead_pct,
            shared_link_ids=shared_link_ids,
            client=client,
            region=region,
            cache_only=cache_only,
            fallback_base_def_55=base_prof.base_def_55,
        )
        if f_prof.base_def_55 > 0:
            profiles[tid] = f_prof
    return profiles


def hydrate_defense_profiles(
    card_ids: list[int],
    *,
    include_transformations: bool = True,
    client: DokkanDBStatsProtocol | None = None,
    region: str = "glb",
) -> int:
    """Ensures 55% HiPo stats and calculator passive rows are cached on disk for `card_ids` (and transforms)."""
    if client is None:
        return 0
    hydrated = 0
    seen: set[int] = set()
    queue: list[int] = sorted({int(x) for x in card_ids if int(x) > 0})
    while queue:
        cid = queue.pop(0)
        if cid in seen:
            continue
        seen.add(cid)
        with contextlib.suppress(KeyError, ValueError, TypeError, OSError, RuntimeError):
            card = client.get_card(cid, region=region)
            stats = client.get_card_stats_with_hp(cid, region=region)
            passive = client.get_card_calculator_passive(cid, region=region)
            if card and (stats or cid >= 4_000_000) and passive:
                hydrated += 1
            if include_transformations and isinstance(card, dict):
                raw_tids: Any = card.get("transformation_ids") or []
                if isinstance(raw_tids, list):
                    for raw_tid in cast("list[Any]", raw_tids):
                        tid = safe_int(raw_tid, 0)
                        if tid > 0 and tid not in seen:
                            queue.append(tid)
    if hydrated > 0:
        clear_profile_mem_cache()
    return hydrated
