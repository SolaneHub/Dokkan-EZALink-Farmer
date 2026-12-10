"""Offline DokkanDB mechanics audit & cross-validation CLI tool.

Default execution reads only from the local DokkanDB disk cache (zero network
requests). Opt-in ``--fetch-categories`` can seed the local cache with playable
UR/LR cards from specified categories before running the four audit sections:
  A. stats_engine.py enum & row coverage census
  B. Passive text keyword coverage audit vs DefenseProfile
  C. Oracle cross-validation (get_defense_profile vs compute_defense_profile)
  D. Archetype inventory & metamorphic scoring invariants
"""

from __future__ import annotations

import argparse
import json
import logging
import os
import re
import sys
import time
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any

from dokkan_eza_link_farmer.ai.catalogs.category_catalog import get_category_id_by_name
from dokkan_eza_link_farmer.ai.combat.card_heuristics import get_defense_profile
from dokkan_eza_link_farmer.ai.combat.stats_engine import (
    PHASE_1_TIMINGS,
    PHASE_2_TIMINGS,
    StructuredDefenseProfile,
    _is_phase2_attack_eligible,  # pyright: ignore[reportPrivateUsage]
    _is_slot23_position_row,  # pyright: ignore[reportPrivateUsage]
    _is_unconditional_or_entrance,  # pyright: ignore[reportPrivateUsage]
    _select_active_variant,  # pyright: ignore[reportPrivateUsage]
    compute_defense_profile,
)
from dokkan_eza_link_farmer.ai.models.boss_models import BossPhase, BossStage
from dokkan_eza_link_farmer.ai.models.card_models import DokkanCard, LeaderSkillSpec
from dokkan_eza_link_farmer.ai.parsers.passive_text_rules import (
    is_ally_targeted_defense_line,
    join_continuation_lines,
    split_sections_lower,
)
from dokkan_eza_link_farmer.ai.solver.gimmicks import build_stage_context
from dokkan_eza_link_farmer.ai.solver.scoring import evaluate_card
from dokkan_eza_link_farmer.integrations.dokkandb.cache import DokkanDBCache
from dokkan_eza_link_farmer.integrations.dokkandb.client import DokkanDBClient

if TYPE_CHECKING:
    from collections.abc import Sequence

    from dokkan_eza_link_farmer.ai.combat.defense_profile import DefenseProfile

logger = logging.getLogger(__name__)

# Explicit enum classification sets aligned with stats_engine.py
DEFENSIVE_EFFICACY_TYPES: frozenset[int] = frozenset({2, 3, 13, 78, 91, 98})
HANDLED_EFFICACY_TYPES: frozenset[int] = DEFENSIVE_EFFICACY_TYPES
KNOWN_NON_DEFENSIVE_EFFICACY_TYPES: frozenset[int] = frozenset(
    {
        1,  # ATK boost
        4,  # Ki boost
        5,  # HP recovery
        6,  # Enemy ATK down
        7,  # Enemy DEF down
        8,  # Stun
        9,  # Seal
        11,  # Disable guard
        12,  # Effective against all types
        14,  # Crit
        15,  # Additional attack
        16,  # Counter
        18,  # Change Ki spheres
        22,  # Survive KO
        31,  # Foresee enemy SA
        45,  # Attack all enemies
        48,  # Scouter / foresee enemy SA
        51,  # Ki sphere color / type change
        61,  # Link / orb bonus / utility
        67,  # Category / transformation / utility trigger
        68,  # Support / Ki+ATK+DEF per sphere / ally
        76,  # Effective / crit / special
        79,  # Critical hit chance
        81,  # Guaranteed crit / effective
        82,  # Additional SA
        84,  # Nullify / absorb
        90,  # Damage cap / nullification
        96,  # Special passive trigger
        101,  # Conditional utility / status
        103,  # Domain / standby / special
        105,  # Reversible exchange / special
        109,  # Revive / revival skill trigger
        110,  # Special skill / animation trigger
        111,  # Special attack / status utility
        83,  # Category/class enemy debuff / ally support
        92,  # Ally/self stat & utility
        97,  # Ki Blast / Super Attack absorption
        114,  # Unable to attack (standby / pure support)
        115,  # Finish / standby charge / special
        117,  # Standby mode / charge
        119,  # Transformation / Ki sphere / special
        120,  # Full HP recovery / special
        129,  # Guaranteed hit / stun / special
        131,  # Reversible Exchange (2026)
        1009,  # Once-only evasion / special
        1011,  # Ally Cover / Protect (2026)
    }
)

HANDLED_TIMING_TYPES: frozenset[int] = PHASE_1_TIMINGS | PHASE_2_TIMINGS | frozenset({6, 11})
KNOWN_NON_DEFENSIVE_TIMING_TYPES: frozenset[int] = frozenset({2, 3, 8, 9, 10, 12, 13, 14, 20})
UNKNOWN_EFF_SAMPLE_TIMINGS: frozenset[int] = frozenset({1, 4, 5, 6, 7, 15})

HANDLED_CAUSALITY_TYPES: frozenset[int] = frozenset({3, 19, 24, 34, 41, 42, 43})
KNOWN_NON_DEFENSIVE_CAUSALITY_TYPES: frozenset[int] = frozenset(
    {
        1,
        2,
        4,
        5,
        6,
        7,
        8,
        9,
        10,
        11,
        12,
        13,
        14,
        15,
        16,
        17,
        18,
        20,
        21,
        22,
        23,
        25,
        26,
        27,
        28,
        29,
        30,
        31,
        32,
        33,
        35,
        36,
        37,
        38,
        39,
        40,
        44,
        45,
        46,
        47,
        48,
        49,
        50,
        51,
        52,
        53,
        54,
        55,
        56,
        57,
        58,
        59,
        60,
        61,
        65,
        67,
        68,
        1000,
        1002,
    }
)

_CARD_FILE_RE = re.compile(r"^card_(\d+)_([a-z]+)\.json$")
_ATTACK_DEF_CLAUSE_RE = re.compile(
    r"(?:when attacking|when performing a super attack|upon launching a super attack)[^.\n]*?\bdef\s*(?:\+|\d+%)",
    re.IGNORECASE,
)

# Section D archetype regexes
_HP_THRESHOLD_RE = re.compile(r"\b(?:when hp is|the more hp|the less hp)\b", re.IGNORECASE)
_DEF_EFFECT_RE = re.compile(
    r"\b(?:guard(?:s|ing)?|damage reduction|reduces damage|evad(?:e|es|ing)|dodge)\b",
    re.IGNORECASE,
)
_NULLIFY_COUNTER_RE = re.compile(
    r"(?:\bnullif\w*[^.\n]*\bsuper attack\b|\bsuper attack\b[^.\n]*\bnullif\w*|\bcounters with\b)",
    re.IGNORECASE,
)
_ACTIVE_DELAY_RE = re.compile(
    r"\bdelays (?:a targeted enemy|all enemies|the attacked enemy)\b", re.IGNORECASE
)
_GIANT_RAGE_RE = re.compile(r"\b(?:giant form|rage|great ape)\b", re.IGNORECASE)
_SCOUTER_RE = re.compile(r"\bforesees? enemy\b", re.IGNORECASE)
_DECAYING_PRE_DR_RE = re.compile(
    r"(?:reduces damage received by[^.\n]*\bless\b|damage reduction[^.\n]*\bbefore attacking\b|reduces damage received[^.\n]*\bbefore attacking\b)",
    re.IGNORECASE,
)
_ALLY_DEF_SUPPORT_RE = re.compile(
    r"\b(?:def\s*(?:\+|\d+%)|guard|damage reduction|reduces damage|evad(?:e|es|ing)|dodge)\b",
    re.IGNORECASE,
)

KEYWORD_SPECS: tuple[tuple[str, re.Pattern[str], str], ...] = (
    ("guard", re.compile(r"\bguard(?:s|ing)?\b", re.IGNORECASE), "has_guard"),
    (
        "damage_reduction",
        re.compile(r"\b(?:damage reduction|reduces damage)\b", re.IGNORECASE),
        "has_dr",
    ),
    ("dodge", re.compile(r"\b(?:evad(?:e|es|ing)|dodge)\b", re.IGNORECASE), "has_dodge"),
    (
        "reversible_exchange",
        re.compile(r"\breversible exchange\b", re.IGNORECASE),
        "has_reversible_exchange",
    ),
    ("standby", re.compile(r"\bstandby\b", re.IGNORECASE), "has_standby"),
    ("domain", re.compile(r"\bdomain\b", re.IGNORECASE), "has_domain"),
    (
        "taunt",
        re.compile(r"\b(?:taunt|directs enemy|target of enemy)\b", re.IGNORECASE),
        "has_taunt",
    ),
    ("revive", re.compile(r"\breviv(?:e|al|es|ing)\b", re.IGNORECASE), "has_revive"),
    ("giant_form", re.compile(r"\bgiant form\b", re.IGNORECASE), "has_giant_or_rage"),
    ("rage", re.compile(r"\brage\b", re.IGNORECASE), "has_giant_or_rage"),
)


@dataclass
class AuditSample:
    """Compact sample entry for a reported anomaly bucket."""

    card_id: int
    name: str
    detail: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {"card_id": self.card_id, "name": self.name, "detail": self.detail}


@dataclass
class AuditReport:
    """Full structured output of the offline DokkanDB mechanics audit."""

    cards_scanned: int = 0
    calc_passive_cards: int = 0
    section_a: dict[str, Any] = field(default_factory=dict)
    section_b: dict[str, Any] = field(default_factory=dict)
    section_c: dict[str, Any] = field(default_factory=dict)
    section_d: dict[str, Any] = field(default_factory=dict)
    unknown_defensive_rows: int = 0
    critical_invariant_violations: int = 0

    def to_dict(self) -> dict[str, Any]:
        return {
            "cards_scanned": self.cards_scanned,
            "calc_passive_cards": self.calc_passive_cards,
            "unknown_defensive_rows": self.unknown_defensive_rows,
            "critical_invariant_violations": self.critical_invariant_violations,
            "section_a": self.section_a,
            "section_b": self.section_b,
            "section_c": self.section_c,
            "section_d": self.section_d,
        }


def _short_name(name: str) -> str:
    return " ".join((name or "").split())


def _snippet(text: str, max_len: int = 90) -> str:
    flat = " ".join((text or "").split())
    return flat if len(flat) <= max_len else flat[: max_len - 1] + "…"


def _to_int(val: Any, default: int = -1) -> int:
    try:
        return int(val)
    except (TypeError, ValueError):
        return default


def _is_card_fully_cached(cache: DokkanDBCache, card_id: int, region: str = "glb") -> bool:
    reg = region.lower()
    return (
        os.path.exists(cache.card_path_for(f"card_{card_id}_{reg}.json"))
        and os.path.exists(cache.card_path_for(f"card_stats_{card_id}_{reg}.json"))
        and os.path.exists(cache.card_path_for(f"card_calc_passive_{card_id}_{reg}.json"))
    )


@dataclass
class SeedResult:
    """Summary of opt-in category seeding into the local DokkanDB cache."""

    newly_fetched: int = 0
    already_cached: int = 0
    failed: int = 0
    failure_reasons: dict[str, int] = field(default_factory=dict)
    aborted_early: bool = False
    aborted_reason: str = ""

    def format_summary(self) -> str:
        base = (
            f"Seeded categories: {self.newly_fetched} newly fetched, "
            f"{self.already_cached} already cached, {self.failed} failed/skipped"
        )
        details: list[str] = []
        if self.failure_reasons:
            top3 = sorted(self.failure_reasons.items(), key=lambda kv: (-kv[1], kv[0]))[:3]
            details.append("reasons: " + ", ".join(f"{k}={v}" for k, v in top3))
        if self.aborted_early and self.aborted_reason:
            details.append(f"aborted early ({self.aborted_reason})")
        return f"{base} ({'; '.join(details)})" if details else base


def _classify_seed_error(exc: Exception) -> str:
    msg = str(exc)
    for code in ("403", "429", "404"):
        if f" {code}" in msg or f"HTTP {code}" in msg or msg.startswith(code):
            return f"HTTP {code}"
    return f"{type(exc).__name__}: {msg[:60]}" if msg else type(exc).__name__


def seed_categories_cache(
    category_names: Sequence[str],
    *,
    client: Any,
    cache: DokkanDBCache,
    max_new: int = 350,
    delay: float = 0.05,
    region: str = "glb",
) -> SeedResult:
    """Opt-in seeding of playable UR/LR cards from specified categories into local disk cache."""
    resolved_ids: set[int] = set()
    for cat_name in category_names:
        cid = get_category_id_by_name(cat_name, dokkandb=client)
        if cid is None:
            resolved_fallback = client.resolve_category_ids([cat_name], region=region)
            if resolved_fallback:
                resolved_ids.update(resolved_fallback)
            else:
                logger.warning("Could not resolve category name: %s", cat_name)
                continue
        else:
            resolved_ids.add(cid)

    if not resolved_ids:
        return SeedResult()

    catalog = client.get_playable_catalog(category_ids=resolved_ids, region=region)
    candidate_ids: set[int] = set()
    for entry in catalog:
        if not isinstance(entry, dict):
            continue
        rarity = _to_int(entry.get("rarity"), 0)
        if rarity < 4:
            continue
        raw_id = entry.get("id") or entry.get("card_id")
        cid = _to_int(raw_id, 0)
        if cid > 0:
            candidate_ids.add(cid)

    # Prioritize modern/high card IDs first so recent mechanics are captured within max_new
    sorted_ids = sorted(candidate_ids, reverse=True)

    newly_fetched = 0
    already_cached = 0
    failed = 0
    failure_counts: Counter[str] = Counter()
    consec_block_reason = ""
    consec_block_count = 0
    aborted_early = False
    aborted_reason = ""

    for cid in sorted_ids:
        if _is_card_fully_cached(cache, cid, region=region):
            already_cached += 1
            continue
        if max_new > 0 and newly_fetched >= max_new:
            break
        reason: str | None = None
        try:
            card_data = client.get_card(cid, region=region, cache_only=False)
            if card_data is None:
                status = getattr(client, "last_http_status", None)
                reason = f"HTTP {status}" if status is not None else "empty payload"
            else:
                client.get_card_stats_with_hp(cid, region=region, cache_only=False)
                client.get_card_calculator_passive(cid, region=region, cache_only=False)
                newly_fetched += 1
                consec_block_reason = ""
                consec_block_count = 0
                if delay > 0:
                    time.sleep(delay)
        except Exception as exc:
            logger.debug("Failed seeding card %s: %s", cid, exc)
            reason = _classify_seed_error(exc)

        if reason is not None:
            failed += 1
            failure_counts[reason] += 1
            if reason in ("HTTP 403", "HTTP 429"):
                if reason == consec_block_reason:
                    consec_block_count += 1
                else:
                    consec_block_reason = reason
                    consec_block_count = 1
                if consec_block_count >= 5:
                    aborted_early = True
                    aborted_reason = f"5 consecutive {reason} responses"
                    break
            else:
                consec_block_reason = ""
                consec_block_count = 0

    return SeedResult(
        newly_fetched=newly_fetched,
        already_cached=already_cached,
        failed=failed,
        failure_reasons=dict(failure_counts),
        aborted_early=aborted_early,
        aborted_reason=aborted_reason,
    )


def load_cached_cards(
    cache_dir: str | None = None,
    *,
    limit: int | None = None,
) -> tuple[list[tuple[DokkanCard, dict[str, Any] | None]], DokkanDBClient]:
    """Loads all locally cached DokkanDB cards and their calculator passives offline."""
    cache = DokkanDBCache(cache_dir=cache_dir)
    client = DokkanDBClient(cache_dir=cache.cache_dir)
    if not os.path.isdir(cache.cards_dir):
        return [], client

    card_entries: list[tuple[int, str, str]] = []
    for fname in sorted(os.listdir(cache.cards_dir)):
        m = _CARD_FILE_RE.match(fname)
        if not m:
            continue
        card_entries.append((int(m.group(1)), m.group(2), fname))

    if limit is not None and limit > 0:
        card_entries = card_entries[:limit]

    loaded: list[tuple[DokkanCard, dict[str, Any] | None]] = []
    for cid, region, fname in card_entries:
        raw_card = cache.read_json(cache.card_path_for(fname), ignore_ttl=True)
        if not isinstance(raw_card, dict):
            continue
        try:
            card = DokkanCard.from_dokkandb(raw_card)
        except Exception as exc:
            logger.debug("Skipping malformed cached card %s: %s", cid, exc)
            continue
        calc_path = cache.card_path_for(f"card_calc_passive_{cid}_{region}.json")
        calc_raw = cache.read_json(calc_path, ignore_ttl=True)
        loaded.append((card, calc_raw if isinstance(calc_raw, dict) else None))
    return loaded, client


def _is_conditional_by_design(timing: int, ctypes: Sequence[int]) -> bool:
    if any(ct in {40, 41} for ct in ctypes):
        return True
    if timing == 1 and 15 in ctypes:
        return True
    return timing == 15 and 42 in ctypes


def audit_section_a(
    records: Sequence[tuple[DokkanCard, dict[str, Any] | None]],
    *,
    max_examples: int = 3,
) -> tuple[dict[str, Any], int]:
    """Section A: stats_engine.py enum & row coverage census."""
    triple_counts: Counter[tuple[int, int, int]] = Counter()
    causality_counts: Counter[int] = Counter()
    causality_vals: dict[int, list[int]] = defaultdict(list)

    efficacy_seen: set[int] = set()
    timing_seen: set[int] = set()
    causality_seen: set[int] = set()

    cond_design_counts: Counter[tuple[int, int, tuple[int, ...]]] = Counter()
    cond_design_samples: dict[tuple[int, int, tuple[int, ...]], list[AuditSample]] = defaultdict(
        list
    )
    actionable_counts: Counter[tuple[int, int, tuple[int, ...]]] = Counter()
    actionable_samples: dict[tuple[int, int, tuple[int, ...]], list[AuditSample]] = defaultdict(
        list
    )

    known_all_eff = HANDLED_EFFICACY_TYPES | KNOWN_NON_DEFENSIVE_EFFICACY_TYPES
    known_all_cau = HANDLED_CAUSALITY_TYPES | KNOWN_NON_DEFENSIVE_CAUSALITY_TYPES
    unknown_cau_samples: dict[int, list[dict[str, Any]]] = defaultdict(list)
    unknown_eff_counts: Counter[int] = Counter()
    unknown_eff_samples: dict[int, list[dict[str, Any]]] = defaultdict(list)

    unknown_def_rows = 0
    calc_cards = 0

    for card, calc_passive in records:
        if not calc_passive:
            continue
        calc_cards += 1
        variants = calc_passive.get("variants")
        if not isinstance(variants, list) or not variants:
            continue
        active_var = _select_active_variant(variants)
        if not active_var:
            continue
        rows = active_var.get("rows") or []
        for row in rows:
            timing = _to_int(row.get("exec_timing_type"))
            eff = _to_int(row.get("efficacy_type"))
            calc_opt = _to_int(row.get("calc_option"))
            triple_counts[(timing, eff, calc_opt)] += 1
            efficacy_seen.add(eff)
            timing_seen.add(timing)

            c_rows = row.get("causality_rows") or []
            ctypes: list[int] = []
            for c in c_rows:
                ctype = _to_int(c.get("causality_type"))
                ctypes.append(ctype)
                causality_counts[ctype] += 1
                causality_seen.add(ctype)
                causality_vals[ctype].append(_to_int(c.get("cau_val1"), 0))
                if ctype not in known_all_cau and len(unknown_cau_samples[ctype]) < 2:
                    unknown_cau_samples[ctype].append(
                        {
                            "card_id": card.id,
                            "name": _short_name(card.name),
                            "timing": timing,
                            "efficacy": eff,
                            "calc_option": calc_opt,
                            "vals": (
                                row.get("eff_value1"),
                                row.get("eff_value2"),
                                row.get("eff_value3"),
                            ),
                            "causality_rows": c_rows,
                        }
                    )

            if eff not in known_all_eff and timing in UNKNOWN_EFF_SAMPLE_TIMINGS:
                unknown_eff_counts[eff] += 1
                if len(unknown_eff_samples[eff]) < 2:
                    unknown_eff_samples[eff].append(
                        {
                            "card_id": card.id,
                            "name": _short_name(card.name),
                            "timing": timing,
                            "efficacy": eff,
                            "calc_option": calc_opt,
                            "vals": (
                                row.get("eff_value1"),
                                row.get("eff_value2"),
                                row.get("eff_value3"),
                            ),
                            "causality_rows": c_rows,
                        }
                    )

            if eff in DEFENSIVE_EFFICACY_TYPES:
                handled_p1 = timing in PHASE_1_TIMINGS and _is_unconditional_or_entrance(row)
                handled_p2 = timing in PHASE_2_TIMINGS and _is_phase2_attack_eligible(row)
                handled_t6 = (
                    timing == 6 and not c_rows and _to_int(row.get("probability"), 100) >= 100
                )
                handled_t11 = timing == 11 and _is_slot23_position_row(row)
                if not handled_p1 and not handled_p2 and not handled_t6 and not handled_t11:
                    key = (timing, eff, tuple(sorted(set(ctypes))))
                    sample = AuditSample(
                        card_id=card.id,
                        name=_short_name(card.name),
                        detail=_snippet(card.passive_skill),
                    )
                    if _is_conditional_by_design(timing, ctypes):
                        cond_design_counts[key] += 1
                        if len(cond_design_samples[key]) < max_examples and all(
                            s.card_id != card.id for s in cond_design_samples[key]
                        ):
                            cond_design_samples[key].append(sample)
                    else:
                        actionable_counts[key] += 1
                        if len(actionable_samples[key]) < max_examples and all(
                            s.card_id != card.id for s in actionable_samples[key]
                        ):
                            actionable_samples[key].append(sample)

                    if timing not in HANDLED_TIMING_TYPES | KNOWN_NON_DEFENSIVE_TIMING_TYPES or any(
                        ct not in known_all_cau for ct in ctypes
                    ):
                        unknown_def_rows += 1

    def _classify(
        seen: set[int], handled: frozenset[int], known_non: frozenset[int]
    ) -> dict[str, list[int]]:
        return {
            "HANDLED": sorted(seen & handled),
            "KNOWN_NON_DEFENSIVE": sorted((seen - handled) & known_non),
            "UNKNOWN": sorted(seen - handled - known_non),
        }

    causality_summary: dict[str, dict[str, Any]] = {}
    for ctype, cnt in causality_counts.most_common():
        vals = causality_vals[ctype]
        causality_summary[str(ctype)] = {
            "count": cnt,
            "min_cau_val1": min(vals) if vals else 0,
            "max_cau_val1": max(vals) if vals else 0,
            "sample_cau_val1": sorted(set(vals))[:5],
        }

    def _serialize_buckets(
        counts: Counter[tuple[int, int, tuple[int, ...]]],
        samples: dict[tuple[int, int, tuple[int, ...]], list[AuditSample]],
    ) -> list[dict[str, Any]]:
        return [
            {
                "timing": k[0],
                "efficacy": k[1],
                "causality_types": list(k[2]),
                "count": cnt,
                "examples": [s.to_dict() for s in samples[k]],
            }
            for k, cnt in counts.most_common()
        ]

    cond_buckets = _serialize_buckets(cond_design_counts, cond_design_samples)
    actionable_buckets = _serialize_buckets(actionable_counts, actionable_samples)
    top_unknown_eff = [
        {"efficacy": eff, "count": cnt, "samples": unknown_eff_samples[eff]}
        for eff, cnt in unknown_eff_counts.most_common(10)
    ]

    result = {
        "calc_passive_cards": calc_cards,
        "unique_triples": len(triple_counts),
        "efficacy_classification": _classify(
            efficacy_seen, HANDLED_EFFICACY_TYPES, KNOWN_NON_DEFENSIVE_EFFICACY_TYPES
        ),
        "timing_classification": _classify(
            timing_seen, HANDLED_TIMING_TYPES, KNOWN_NON_DEFENSIVE_TIMING_TYPES
        ),
        "causality_classification": _classify(
            causality_seen, HANDLED_CAUSALITY_TYPES, KNOWN_NON_DEFENSIVE_CAUSALITY_TYPES
        ),
        "causality_summary": causality_summary,
        "conditional_by_design": cond_buckets,
        "dropped_defensive_actionable": actionable_buckets,
        "dropped_defensive": actionable_buckets + cond_buckets,
        "unknown_enum_samples": {
            "causality_types": {str(k): v for k, v in sorted(unknown_cau_samples.items())},
            "top_efficacy_types": top_unknown_eff,
        },
    }
    return result, unknown_def_rows


def _profile_has_keyword_flag(prof: DefenseProfile, card: DokkanCard, flag_name: str) -> bool:
    if flag_name == "has_dr":
        return bool(
            prof.max_dr > 0
            or prof.permanent_dr > 0
            or prof.pre_hit_dr > 0
            or prof.post_attack_dr_percent > 0
            or prof.has_orb_conditional_defense
            or prof.enemy_conditional_dr > 0
            or any(b.dr_percent > 0 or b.per_ally_dr > 0 for b in prof.team_conditional_buffs)
        )
    if flag_name == "has_dodge":
        return bool(
            prof.dodge_chance_percent > 0
            or prof.has_orb_conditional_defense
            or prof.enemy_conditional_dodge > 0
            or any(b.dodge_percent > 0 or b.per_ally_dodge > 0 for b in prof.team_conditional_buffs)
        )
    if flag_name == "has_taunt":
        return bool(card.base_form and card.base_form.passive_tags.has_taunt)
    if flag_name == "has_giant_or_rage":
        text_low = (
            (card.active_skill_effect or "").lower() + " " + (card.passive_skill or "").lower()
        )
        return bool(card.transformations) or "giant form" in text_low or "rage" in text_low
    return bool(getattr(prof, flag_name, False))


def audit_section_b(
    records: Sequence[tuple[DokkanCard, dict[str, Any] | None]],
    *,
    max_examples: int = 3,
) -> dict[str, Any]:
    """Section B: Passive text keyword coverage audit vs DefenseProfile."""
    bucket_counts: Counter[str] = Counter()
    bucket_samples: dict[str, list[AuditSample]] = defaultdict(list)

    for card, _ in records:
        passive = (card.passive_skill or "").strip()
        if not passive:
            continue
        prof = get_defense_profile(card)

        self_lines: list[str] = []
        for _hdr, content in split_sections_lower(passive):
            for line in join_continuation_lines(content):
                if is_ally_targeted_defense_line(line):
                    continue
                if "disables enemy's guard" in line or "disable enemy's guard" in line:
                    continue
                self_lines.append(line)
        self_text = "\n".join(self_lines)

        for kw_name, pattern, flag_name in KEYWORD_SPECS:
            if pattern.search(self_text) and not _profile_has_keyword_flag(prof, card, flag_name):
                bucket_counts[kw_name] += 1
                if len(bucket_samples[kw_name]) < max_examples:
                    bucket_samples[kw_name].append(
                        AuditSample(
                            card_id=card.id,
                            name=_short_name(card.name),
                            detail=_snippet(self_text),
                        )
                    )

    return {
        kw: {"count": cnt, "examples": [s.to_dict() for s in bucket_samples[kw]]}
        for kw, cnt in bucket_counts.most_common()
    }


def audit_section_c(
    records: Sequence[tuple[DokkanCard, dict[str, Any] | None]],
    *,
    client: DokkanDBClient | None = None,
    struct_profiles: dict[int, StructuredDefenseProfile] | None = None,
    max_examples: int = 3,
) -> dict[str, Any]:
    """Section C: Oracle cross-validation (get_defense_profile vs compute_defense_profile)."""
    bucket_counts: Counter[str] = Counter()
    bucket_samples: dict[str, list[AuditSample]] = defaultdict(list)

    def _record(bucket: str, card: DokkanCard, detail: str) -> None:
        bucket_counts[bucket] += 1
        if len(bucket_samples[bucket]) < max_examples:
            bucket_samples[bucket].append(
                AuditSample(card_id=card.id, name=_short_name(card.name), detail=detail)
            )

    for card, _ in records:
        prof = get_defense_profile(card)
        if struct_profiles is not None and card.id in struct_profiles:
            sprof: StructuredDefenseProfile = struct_profiles[card.id]
        else:
            sprof = compute_defense_profile(card.id, lead_pct=200.0, client=client, cache_only=True)

        if sprof.base_def_55 > 0:
            if (
                prof.guard_turns_limit is None
                and not prof.has_domain_only_guard
                and not prof.team_conditional_buffs
                and prof.is_guard_unconditional
                and bool(prof.pre_hit_guard) != bool(sprof.pre_hit_guard)
            ):
                _record(
                    "GUARD_MISMATCH",
                    card,
                    f"text_guard={prof.pre_hit_guard} vs struct_guard={sprof.pre_hit_guard}",
                )

            if (
                prof.dr_turns_limit is None
                and not prof.team_conditional_buffs
                and not prof.has_enemy_conditional_defense
                and abs(prof.pre_hit_dr - sprof.pre_hit_dr) >= 15
            ):
                _record(
                    "DR_MISMATCH",
                    card,
                    f"text_dr={prof.pre_hit_dr}% vs struct_dr={sprof.pre_hit_dr:.0f}%",
                )

            if sprof.post_attack_def == sprof.pre_attack_def and _ATTACK_DEF_CLAUSE_RE.search(
                card.passive_skill or ""
            ):
                _record(
                    "FLAT_PHASE2_DEF_SUSPECT",
                    card,
                    f"pre_def={sprof.pre_attack_def:.0f} == post_def={sprof.post_attack_def:.0f}",
                )

            if (
                sprof.post_attack_dr > sprof.pre_hit_dr
                and prof.has_on_hit_dr
                and not prof.has_post_attack_dr
            ):
                _record(
                    "POST_SA_DR_SUSPECT",
                    card,
                    f"struct_pre_dr={sprof.pre_hit_dr:.0f}% -> post_dr={sprof.post_attack_dr:.0f}% (on_hit_dr only)",
                )

        if prof.has_reversible_exchange or prof.has_standby or prof.has_domain:
            missing_forms = not card.transformations
            missing_rev_unlock = (
                prof.has_reversible_exchange
                and prof.exchange_unlock_turn is None
                and not prof.exchange_unlock_categories
            )
            if missing_forms or missing_rev_unlock:
                reasons: list[str] = []
                if missing_forms:
                    reasons.append("no_transformations")
                if missing_rev_unlock:
                    reasons.append("exchange_unlock_turn=None")
                _record("ORPHAN_MULTIFORM", card, ", ".join(reasons))

    return {
        bucket: {"count": cnt, "examples": [s.to_dict() for s in bucket_samples[bucket]]}
        for bucket, cnt in bucket_counts.most_common()
    }


def _make_universal_leader(boost_pct: float, cat_ids: list[int]) -> DokkanCard:
    cid_list = cat_ids or [1]
    return DokkanCard(
        id=990000 + int(boost_pct),
        name=f"Audit Universal {int(boost_pct)}% Lead",
        element=10,
        card_class="Super",
        categories=["Audit Universal"],
        category_ids=cid_list,
        leader_spec=LeaderSkillSpec(
            main_category_ids=cid_list,
            base_boost_pct=int(boost_pct),
            hp_stat_pct=boost_pct,
            atk_stat_pct=boost_pct,
            def_stat_pct=boost_pct,
        ),
    )


def build_synthetic_endgame_stage() -> BossStage:
    """Builds the 4-phase synthetic endgame BossStage for Section D invariants."""
    return BossStage(
        stage_id=999901,
        event_id=9999,
        stage_name="Audit Endgame 4-Phase",
        event_name="Red Zone",
        phases=[
            BossPhase(phase_index=1, element=3, estimated_sa_damage=1_400_000),
            BossPhase(phase_index=2, element=1, estimated_sa_damage=2_000_000, locks_slots=True),
            BossPhase(phase_index=3, element=4, estimated_sa_damage=2_500_000, cancels_dodge=True),
            BossPhase(phase_index=4, element=3, estimated_sa_damage=3_000_000),
        ],
    )


def _has_hp_threshold_def(card: DokkanCard, calc_passive: dict[str, Any] | None) -> bool:
    passive = card.passive_skill or ""
    for hdr, content in split_sections_lower(passive):
        if _HP_THRESHOLD_RE.search(hdr) and _DEF_EFFECT_RE.search(content):
            return True
        for line in join_continuation_lines(content):
            if _HP_THRESHOLD_RE.search(line) and _DEF_EFFECT_RE.search(line):
                return True
    if calc_passive:
        variants = calc_passive.get("variants")
        if isinstance(variants, list) and variants:
            active_var = _select_active_variant(variants)
            for row in (active_var or {}).get("rows") or []:
                if _to_int(row.get("efficacy_type")) in DEFENSIVE_EFFICACY_TYPES:
                    c_rows = row.get("causality_rows") or []
                    if any(_to_int(c.get("causality_type")) == 2 for c in c_rows):
                        return True
    return False


def _has_defensive_rotation_support(card: DokkanCard) -> bool:
    passive = card.passive_skill or ""
    for _hdr, content in split_sections_lower(passive):
        for line in join_continuation_lines(content):
            if (
                is_ally_targeted_defense_line(line) or "allies'" in line
            ) and _ALLY_DEF_SUPPORT_RE.search(line):
                return True
    return False


def classify_card_archetypes(
    card: DokkanCard,
    prof: DefenseProfile,
    calc_passive: dict[str, Any] | None = None,
) -> list[str]:
    """Classifies a card into all matching endgame archetypes."""
    tags: list[str] = []
    passive = card.passive_skill or ""
    active_eff = card.active_skill_effect or ""
    active_name = card.active_skill_name or ""
    standby_eff = card.standby_skill_effect or ""
    super_atk = card.super_attack or ""
    combined_all = f"{passive}\n{active_name}\n{active_eff}\n{standby_eff}\n{super_atk}"
    combined_ap = f"{passive}\n{active_eff}"

    if card.transformations:
        tags.append("Transformation")
    if prof.has_reversible_exchange:
        tags.append("Reversible Exchange")
    if prof.has_domain:
        tags.append("Domain")
    if prof.has_standby:
        tags.append("Standby")
    if prof.has_revive:
        tags.append("Revive")
    if card.base_form and card.base_form.passive_tags.has_taunt:
        tags.append("Taunt")
    if prof.team_conditional_buffs:
        tags.append("Team-Conditional")
    if prof.has_enemy_conditional_defense:
        tags.append("Enemy-Conditional")
    if prof.has_orb_conditional_defense:
        tags.append("Orb-Conditional")
    if prof.dr_turns_limit is not None or prof.guard_turns_limit is not None:
        tags.append("Timed/Entrance")
    if prof.has_on_hit_defense or prof.has_on_hit_dr:
        tags.append("On-Hit")
    if prof.has_slot_1_only_guard or prof.has_slot_1_only_dr or prof.has_slot_2_3_buff:
        tags.append("Slot-Restricted")

    # Expanded endgame archetypes
    if _has_hp_threshold_def(card, calc_passive):
        tags.append("HP-Threshold Defense")
    if _NULLIFY_COUNTER_RE.search(combined_all):
        tags.append("SA Nullification / Counter")
    if _ACTIVE_DELAY_RE.search(combined_ap):
        tags.append("Active Delay (Usher)")
    if _GIANT_RAGE_RE.search(combined_all):
        tags.append("Giant / Rage")
    if _SCOUTER_RE.search(combined_all):
        tags.append("Scouter / Foresight")
    if _has_defensive_rotation_support(card):
        tags.append("Defensive Rotation Support")
    if not prof.has_reversible_exchange and (
        "exchange" in active_eff.lower()
        or "exchange" in active_name.lower()
        or "exchange" in passive.lower()
        or any("exchange" in (t.form_name or "").lower() for t in card.transformations)
    ):
        tags.append("One-Way Exchange")
    if (
        prof.has_pre_attack_only_dr
        or prof.is_once_only_dr
        or bool(_DECAYING_PRE_DR_RE.search(passive))
    ):
        tags.append("Pre-Attack-Only / First-Hit DR")

    if not tags:
        tags.append("Standard")
    return tags


def audit_section_d(
    records: Sequence[tuple[DokkanCard, dict[str, Any] | None]],
    *,
    max_examples: int = 3,
) -> tuple[dict[str, Any], int]:
    """Section D: Archetype inventory & metamorphic scoring invariants."""
    archetypes: Counter[str] = Counter()
    mono_violations: list[AuditSample] = []
    mono_count = 0
    slot1_violations: list[AuditSample] = []
    slot1_count = 0

    stage = build_synthetic_endgame_stage()
    stage_ctx = build_stage_context(stage)

    for card, calc_passive in records:
        prof = get_defense_profile(card)
        for tag in classify_card_archetypes(card, prof, calc_passive):
            archetypes[tag] += 1

        # Metamorphic invariants
        cat_ids = card.category_ids or [1]
        eval_card = card
        if not card.category_ids:
            eval_card = DokkanCard(
                id=card.id,
                name=card.name,
                rarity=card.rarity,
                element=card.element,
                card_class=card.card_class,
                passive_skill=card.passive_skill,
                super_attack=card.super_attack,
                categories=card.categories or ["Audit Universal"],
                category_ids=[1],
                defense=card.defense,
                base_form=card.base_form,
                transformations=card.transformations,
            )

        lead_170 = _make_universal_leader(170.0, cat_ids)
        lead_200 = _make_universal_leader(200.0, cat_ids)
        lead_220 = _make_universal_leader(220.0, cat_ids)

        ev_170 = evaluate_card(eval_card, lead_170, stage, stage_ctx=stage_ctx)
        ev_200 = evaluate_card(eval_card, lead_200, stage, stage_ctx=stage_ctx)
        ev_220 = evaluate_card(eval_card, lead_220, stage, stage_ctx=stage_ctx)

        d170 = ev_170.estimated_damage_taken
        d200 = ev_200.estimated_damage_taken
        d220 = ev_220.estimated_damage_taken
        if (
            d170 is not None
            and d200 is not None
            and d220 is not None
            and not (d220 <= d200 <= d170)
        ):
            mono_count += 1
            if len(mono_violations) < max_examples:
                mono_violations.append(
                    AuditSample(
                        card_id=card.id,
                        name=_short_name(card.name),
                        detail=f"dmg(220)={d220:,}, dmg(200)={d200:,}, dmg(170)={d170:,}",
                    )
                )

        if ev_200.base_slot1_viable and d200 is not None and d200 >= 800_000:
            slot1_count += 1
            if len(slot1_violations) < max_examples:
                slot1_violations.append(
                    AuditSample(
                        card_id=card.id,
                        name=_short_name(card.name),
                        detail=f"base_slot1_viable=True with dmg(200)={d200:,} >= 800,000",
                    )
                )

    result = {
        "archetypes": dict(archetypes.most_common()),
        "invariants": {
            "lead_boost_monotonicity": {
                "violations": mono_count,
                "examples": [s.to_dict() for s in mono_violations],
            },
            "slot1_lethality": {
                "violations": slot1_count,
                "examples": [s.to_dict() for s in slot1_violations],
            },
        },
    }
    return result, mono_count + slot1_count


def run_audit(
    records: Sequence[tuple[DokkanCard, dict[str, Any] | None]],
    *,
    client: DokkanDBClient | None = None,
    struct_profiles: dict[int, StructuredDefenseProfile] | None = None,
    max_examples: int = 3,
) -> AuditReport:
    """Executes all four offline audit sections and returns an AuditReport."""
    sec_a, unknown_def = audit_section_a(records, max_examples=max_examples)
    sec_b = audit_section_b(records, max_examples=max_examples)
    sec_c = audit_section_c(
        records, client=client, struct_profiles=struct_profiles, max_examples=max_examples
    )
    sec_d, crit_violations = audit_section_d(records, max_examples=max_examples)
    return AuditReport(
        cards_scanned=len(records),
        calc_passive_cards=int(sec_a.get("calc_passive_cards", 0)),
        section_a=sec_a,
        section_b=sec_b,
        section_c=sec_c,
        section_d=sec_d,
        unknown_defensive_rows=unknown_def,
        critical_invariant_violations=crit_violations,
    )


def format_report(report: AuditReport) -> str:
    """Formats the AuditReport into a concise, readable terminal summary."""
    sec_a = report.section_a
    lines: list[str] = [
        "========================================================================",
        f"DokkanDB Offline Mechanics Audit | Cards: {report.cards_scanned} | Calc-Passive: {report.calc_passive_cards}",
        "========================================================================",
        "",
        "[Section A] stats_engine.py Enum & Row Coverage Census",
        f"  Unique (timing, efficacy, calc_option) triples: {sec_a.get('unique_triples', 0)}",
        f"  Efficacy types  : {sec_a.get('efficacy_classification', {})}",
        f"  Timing types    : {sec_a.get('timing_classification', {})}",
        f"  Causality types : {sec_a.get('causality_classification', {})}",
        f"  Unknown defensive enum rows: {report.unknown_defensive_rows}",
    ]

    cond_design = sec_a.get("conditional_by_design", [])
    cond_total = sum(int(b["count"]) for b in cond_design)
    lines.append(f"  CONDITIONAL_BY_DESIGN: {len(cond_design)} buckets ({cond_total} rows; top 5):")
    lines.extend(
        f"    - timing={b['timing']} eff={b['efficacy']} causality={b['causality_types']} -> {b['count']} rows"
        for b in cond_design[:5]
    )

    actionable = sec_a.get("dropped_defensive_actionable", [])
    lines.append(f"  DROPPED_DEFENSIVE_ACTIONABLE buckets: {len(actionable)} (top 15):")
    for b in actionable[:15]:
        lines.append(
            f"    - timing={b['timing']} eff={b['efficacy']} causality={b['causality_types']} -> {b['count']} rows"
        )
        lines.extend(
            f"        * {ex['card_id']} ({ex['name']}): {ex['detail']}" for ex in b["examples"]
        )

    unk_samples = sec_a.get("unknown_enum_samples", {})
    unk_cau = unk_samples.get("causality_types", {})
    unk_eff = unk_samples.get("top_efficacy_types", [])
    lines.append("  UNKNOWN_ENUM_SAMPLES:")
    if unk_cau:
        lines.append("    Unknown causality_types:")
        for ct, samples in unk_cau.items():
            lines.append(f"      - causality_type={ct}:")
            lines.extend(
                f"          * {s['card_id']} ({s['name']}) t={s['timing']} eff={s['efficacy']} opt={s['calc_option']} vals={s['vals']} cau={s['causality_rows']}"
                for s in samples
            )
    else:
        lines.append("    Unknown causality_types: none")

    if unk_eff:
        lines.append("    Top 10 unknown efficacy_types (timing in {1,4,5,6,7,15}):")
        for item in unk_eff:
            lines.append(f"      - efficacy_type={item['efficacy']} ({item['count']} rows):")
            lines.extend(
                f"          * {s['card_id']} ({s['name']}) t={s['timing']} opt={s['calc_option']} vals={s['vals']} cau={s['causality_rows']}"
                for s in item["samples"]
            )

    lines.append("")
    lines.append("[Section B] Passive Text Keyword Coverage Audit")
    if not report.section_b:
        lines.append("  No keyword coverage gaps detected.")
    else:
        for kw, info in report.section_b.items():
            lines.append(f"  - {kw}: {info['count']} cards")
            lines.extend(
                f"      * {ex['card_id']} ({ex['name']}): {ex['detail']}" for ex in info["examples"]
            )

    lines.append("")
    lines.append("[Section C] Oracle Cross-Validation (Text vs Structured)")
    if not report.section_c:
        lines.append("  No cross-validation mismatches detected.")
    else:
        for bucket, info in report.section_c.items():
            lines.append(f"  - {bucket}: {info['count']} cards")
            lines.extend(
                f"      * {ex['card_id']} ({ex['name']}): {ex['detail']}" for ex in info["examples"]
            )

    lines.append("")
    lines.append("[Section D] Archetype Inventory & Metamorphic Invariants")
    lines.append(f"  Archetypes: {report.section_d.get('archetypes', {})}")
    invs = report.section_d.get("invariants", {})
    for inv_name, info in invs.items():
        lines.append(f"  - Invariant '{inv_name}': {info['violations']} violations")
        lines.extend(
            f"      * {ex['card_id']} ({ex['name']}): {ex['detail']}" for ex in info["examples"]
        )

    return "\n".join(lines)


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Offline DokkanDB mechanics audit tool.")
    parser.add_argument(
        "--examples",
        type=int,
        default=3,
        help="Max sample card IDs/names shown per anomaly bucket (default: 3).",
    )
    parser.add_argument(
        "--limit",
        type=int,
        default=None,
        help="Optional limit on number of cached cards scanned.",
    )
    parser.add_argument(
        "--json",
        dest="json_path",
        type=str,
        default=None,
        help="Optional path to write full structured JSON audit report.",
    )
    parser.add_argument(
        "--strict",
        action="store_true",
        help="Exit with code 1 if any critical invariant fails or unknown defensive enum rows exist.",
    )
    parser.add_argument(
        "--fetch-categories",
        nargs="+",
        default=None,
        help="Opt-in category names to seed playable UR/LR cards into the local cache before auditing.",
    )
    parser.add_argument(
        "--fetch-max-new",
        type=int,
        default=350,
        help="Cap on newly fetched cards during --fetch-categories (default: 350; 0 = unlimited).",
    )
    parser.add_argument(
        "--fetch-delay",
        type=float,
        default=0.05,
        help="Brief sleep in seconds between uncached card fetches (default: 0.05).",
    )
    args = parser.parse_args(list(argv) if argv is not None else None)

    if args.fetch_categories:
        cache = DokkanDBCache()
        seed_client = DokkanDBClient(cache_dir=cache.cache_dir)
        seed_res = seed_categories_cache(
            args.fetch_categories,
            client=seed_client,
            cache=cache,
            max_new=max(0, args.fetch_max_new),
            delay=max(0.0, args.fetch_delay),
        )
        print(seed_res.format_summary())

    records, client = load_cached_cards(limit=args.limit)
    report = run_audit(records, client=client, max_examples=max(1, args.examples))
    print(format_report(report))

    if args.json_path:
        out_path = Path(args.json_path)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(json.dumps(report.to_dict(), indent=2), encoding="utf-8")

    if args.strict and (
        report.critical_invariant_violations > 0 or report.unknown_defensive_rows > 0
    ):
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
