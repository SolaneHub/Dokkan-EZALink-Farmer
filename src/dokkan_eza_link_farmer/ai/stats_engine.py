"""Deterministic 55% Hidden Potential / Link Lv.10 defense & survival stats engine."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Protocol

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


def _to_int(val: Any, default: int = 0) -> int:
    try:
        return int(val)
    except (TypeError, ValueError):
        return default


def _to_float(val: Any, default: float = 0.0) -> float:
    try:
        return float(val)
    except (TypeError, ValueError):
        return default


def _is_unconditional_or_entrance(row: dict[str, Any]) -> bool:
    """Return True if row is unconditional or an Entrance-turn (causality_type=34) buff."""
    causality_rows = row.get("causality_rows") or []
    if not causality_rows:
        return True
    for c in causality_rows:
        ctype = _to_int(c.get("causality_type"), -1)
        if ctype in _CONDITIONAL_CAUSALITY_TYPES:
            return False
    return all(_to_int(c.get("causality_type"), -1) == 34 for c in causality_rows)


def _is_phase2_attack_eligible(row: dict[str, Any]) -> bool:
    """Return True if a Phase 2 row is unconditional or triggered by attacking/SA."""
    causality_rows = row.get("causality_rows") or []
    if not causality_rows:
        return True
    return all(
        _to_int(c.get("causality_type"), -1) in _PHASE_2_ATTACK_CAUSALITY_TYPES
        for c in causality_rows
    )


def _extract_def_pct(row: dict[str, Any]) -> float:
    eff = _to_int(row.get("efficacy_type"), -1)
    calc = _to_int(row.get("calc_option"), -1)
    if calc != 2:
        return 0.0
    if eff == 2:
        return _to_float(row.get("eff_value1"))
    if eff == 3:
        return _to_float(row.get("eff_value2"))
    return 0.0


def _extract_dr_pct(row: dict[str, Any]) -> float:
    eff = _to_int(row.get("efficacy_type"), -1)
    calc = _to_int(row.get("calc_option"), -1)
    prob = _to_int(row.get("probability"), 100)
    if prob < 100:
        return 0.0
    if eff == 13 and calc == 2:
        # In DokkanDB, efficacy_type=13 stores residual damage taken % (e.g. 60 => 40% DR).
        return max(0.0, 100.0 - _to_float(row.get("eff_value1")))
    return 0.0


def _extract_dodge_pct(row: dict[str, Any]) -> float:
    eff = _to_int(row.get("efficacy_type"), -1)
    calc = _to_int(row.get("calc_option"), -1)
    if eff == 91 and (calc == 2 or (calc == 0 and _to_int(row.get("eff_value1")) == 100)):
        return _to_float(row.get("eff_value1"))
    return 0.0


def _is_guard_row(row: dict[str, Any]) -> bool:
    return _to_int(row.get("efficacy_type"), -1) == 78 and _to_int(row.get("calc_option"), -1) == 0


def _compute_base_def_55(card: dict[str, Any], stats: dict[str, Any]) -> int:
    eza_def = _to_int(stats.get("def_max_eza"))
    base_def = eza_def if eza_def > 0 else _to_int(stats.get("def_max"))
    rarity = _to_int(card.get("rarity"))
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
        for eff in link_data.get("efficacies_10") or []:
            if not isinstance(eff, dict):
                continue
            link_def_pct += _extract_def_pct(eff)
            link_dr_pct += _extract_dr_pct(eff)
            link_dodge_pct += _extract_dodge_pct(eff)
    return link_def_pct, link_dr_pct, link_dodge_pct


_SHARED_STATS_CLIENT: list[DokkanDBStatsProtocol] = []
_PROFILE_MEM_CACHE: dict[tuple[int, float, tuple[int, ...], str], StructuredDefenseProfile] = {}


def _get_shared_stats_client() -> DokkanDBStatsProtocol:
    if not _SHARED_STATS_CLIENT:
        from dokkan_eza_link_farmer.integrations.dokkandb_client import DokkanDBClient

        _SHARED_STATS_CLIENT.append(DokkanDBClient())
    return _SHARED_STATS_CLIENT[0]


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
) -> StructuredDefenseProfile:
    """Compute 55% HiPo / Link Lv.10 / 0 Skill Orb defense & survival profile for a card."""
    link_ids = [int(x) for x in (shared_link_ids or []) if int(x) > 0]
    cache_key = (int(card_id), float(lead_pct), tuple(link_ids), region.lower())
    if cache_only and client is None and cache_key in _PROFILE_MEM_CACHE:
        return _PROFILE_MEM_CACHE[cache_key]

    if client is None:
        client = _get_shared_stats_client()

    if cache_only:
        card = (
            client.get_card(card_id, region=region, cache_only=True)
            if hasattr(client, "get_card")
            else None
        ) or {}
        if not card:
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
            _PROFILE_MEM_CACHE[cache_key] = empty_prof
            return empty_prof
        stats = client.get_card_stats_with_hp(card_id, region=region, cache_only=True) or {}
        passive_data = (
            client.get_card_calculator_passive(card_id, region=region, cache_only=True) or {}
        )
    else:
        card = client.get_card(card_id, region=region) or {}
        stats = client.get_card_stats_with_hp(card_id, region=region) or {}
        passive_data = client.get_card_calculator_passive(card_id, region=region) or {}

    base_def_55 = _compute_base_def_55(card, stats)
    element = _to_int(card.get("element"), -1)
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

    variants = passive_data.get("variants") or []
    active_variant = _select_active_variant(variants) if variants else {}
    rows: list[dict[str, Any]] = active_variant.get("rows", []) if active_variant else []

    phase1_def_pct = 0.0
    phase2_def_pct = 0.0
    pre_hit_dr = link_dr_pct
    post_attack_dr_add = 0.0
    pre_hit_guard = False
    post_attack_guard = False
    dodge_chance = int_free_dodge + link_dodge_pct
    temp_guard_turns = 0
    temp_dr_turns = 0

    for row in rows:
        timing = _to_int(row.get("exec_timing_type"), -1)
        turn = _to_int(row.get("turn"), 1)
        is_once = _to_int(row.get("is_once"), 0)

        if timing in PHASE_1_TIMINGS and _is_unconditional_or_entrance(row):
            raw_turn = row.get("turn")
            is_t1_only = is_once == 1 and raw_turn is not None and _to_int(raw_turn, 0) <= 1
            phase1_def_pct += _extract_def_pct(row)
            dr = _extract_dr_pct(row)
            if dr > 0:
                if is_t1_only:
                    temp_dr_turns = max(temp_dr_turns, 1)
                else:
                    # Avoid summing multiple mutually-exclusive/duplicate once-only DR rows
                    if is_once == 1 and turn >= 99:
                        pre_hit_dr = max(pre_hit_dr, dr)
                    else:
                        pre_hit_dr += dr
                    if is_once == 1 and 1 <= turn < 99:
                        temp_dr_turns = max(temp_dr_turns, turn)
            if _is_guard_row(row):
                if is_t1_only:
                    temp_guard_turns = max(temp_guard_turns, 1)
                else:
                    pre_hit_guard = True
                    if is_once == 1 and 1 <= turn < 99:
                        temp_guard_turns = max(temp_guard_turns, turn)
            if timing == 1 and not is_t1_only:
                dodge_chance += _extract_dodge_pct(row)
        elif timing in PHASE_2_TIMINGS and _is_phase2_attack_eligible(row):
            phase2_def_pct += _extract_def_pct(row)
            post_attack_dr_add += _extract_dr_pct(row)
            # Incremental within-the-turn DR per attack (efficacy_type=98, eff_value3=4, turn=1)
            if (
                _to_int(row.get("efficacy_type"), -1) == 98
                and _to_int(row.get("eff_value3"), -1) == 4
                and turn == 1
            ):
                step = _to_float(row.get("eff_value1"))
                cap = _to_float(row.get("eff_value2"))
                post_attack_dr_add += min(cap, step * 3.0) if cap > 0 else step * 3.0
            if _is_guard_row(row):
                post_attack_guard = True

    lead_mult = 1.0 + (2.0 * lead_pct / 100.0)
    pre_attack_def = (
        base_def_55 * lead_mult * (1.0 + phase1_def_pct / 100.0) * (1.0 + link_def_pct / 100.0)
    )
    post_attack_def = pre_attack_def * (1.0 + phase2_def_pct / 100.0)

    return StructuredDefenseProfile(
        base_def_55=base_def_55,
        pre_attack_def=round(pre_attack_def, 1),
        post_attack_def=round(post_attack_def, 1),
        pre_hit_dr=min(100.0, pre_hit_dr),
        post_attack_dr=min(100.0, pre_hit_dr + post_attack_dr_add),
        pre_hit_guard=pre_hit_guard,
        post_attack_guard=pre_hit_guard or post_attack_guard,
        dodge_chance=min(100.0, dodge_chance),
        int_free_dodge=int_free_dodge,
        link_def_pct=link_def_pct,
        temp_guard_turns=temp_guard_turns,
        temp_dr_turns=temp_dr_turns,
    )
