"""Leader Skill coverage evaluation and combined leader boost calculations."""

from __future__ import annotations

import re
from typing import TYPE_CHECKING, Any

from dokkan_scouter.ai.models.boss_models import TYPE_NAMES

if TYPE_CHECKING:
    from dokkan_scouter.ai.models.card_models import DokkanCard


def evaluate_leader_spec_coverage(
    card: Any,
    spec: Any,
    allow_sub_elements: bool = True,
) -> tuple[bool, float, str]:
    """Evaluates LeaderSkillSpec coverage supporting per-branch base boosts and extra exclusions."""
    my_cats = set(card.category_ids)
    main_cats = set(spec.main_category_ids)
    extra_cats = set(spec.extra_category_ids)
    shared_main = my_cats & main_cats

    if shared_main:
        has_extra = bool(my_cats & extra_cats)
        cat_base_map: dict[int, float] = dict(getattr(spec, "category_base_boosts", None) or {})
        extra_main_allow = set(getattr(spec, "extra_eligible_main_category_ids", None) or [])

        if cat_base_map or extra_main_allow:
            best_total, best_base, best_extra = 0.0, float(spec.base_boost_pct), 0.0
            for cid in shared_main:
                c_base = float(cat_base_map.get(cid, spec.base_boost_pct) or spec.base_boost_pct)
                can_extra = (not extra_main_allow) or (cid in extra_main_allow)
                c_extra = (
                    float(spec.extra_boost_pct)
                    if (can_extra and has_extra and spec.extra_boost_pct > 0)
                    else 0.0
                )
                if c_base + c_extra > best_total:
                    best_total, best_base, best_extra = c_base + c_extra, c_base, c_extra
            if best_extra > 0:
                label = "200%" if int(best_total) == 200 else f"{int(best_total)}%"
                return True, best_total, f"{label} ({best_base}+{best_extra}%) Leader Spec Match"
            return True, best_base, f"{best_base}% Leader Spec Match"

        if has_extra and spec.extra_boost_pct > 0:
            total_pct = float(spec.base_boost_pct + spec.extra_boost_pct)
            label = "200%" if int(total_pct) == 200 else f"{int(total_pct)}%"
            return (
                True,
                total_pct,
                f"{label} ({spec.base_boost_pct}+{spec.extra_boost_pct}%) Leader Spec Match",
            )
        return True, float(spec.base_boost_pct), f"{spec.base_boost_pct}% Leader Spec Match"

    if (
        allow_sub_elements
        and spec.sub_elements_classes
        and (
            card.element in spec.sub_elements_classes
            or (card.element % 10) in spec.sub_elements_classes
        )
    ):
        boost = (
            float(spec.sub_boost_pct)
            if spec.sub_boost_pct > 0
            else (float(spec.base_boost_pct) if not spec.main_category_ids else 90.0)
        )
        return True, boost, f"{int(boost)}% Sub-Element/Class Leader Spec Match"

    return False, 0.0, "No matching main category or sub-element on Leader Skill"


def is_covered_by_leader(card: Any, leader: Any) -> tuple[bool, float, str]:
    """Determines if `card` falls under `leader`'s Leader Skill and returns `(covered, boost_pct, desc)`."""
    if leader.leader_spec and (
        leader.leader_spec.main_category_ids
        or leader.leader_spec.extra_category_ids
        or leader.leader_spec.sub_elements_classes
    ):
        return evaluate_leader_spec_coverage(card, leader.leader_spec, allow_sub_elements=True)

    lead_text = (leader.leader_skill or "").strip()
    if not lead_text:
        return False, 0.0, "No leader skill"

    lead_lower = lead_text.lower()
    parts = re.split(r"plus an (?:additional|extra)", lead_text, flags=re.IGNORECASE)
    base_part = parts[0]
    extra_part = (
        re.sub(r"\([^)]*\bexcluded\b[^)]*\)", "", parts[1], flags=re.IGNORECASE)
        if len(parts) > 1
        else ""
    )

    matched_base_cat = next((c for c in card.categories if c.lower() in base_part.lower()), None)
    if matched_base_cat:
        matched_extra_cat = next(
            (c for c in card.categories if c.lower() in extra_part.lower()), None
        )
        if "200%" in base_part:
            return True, 200.0, f"Flat 200% on '{matched_base_cat}'"
        if matched_extra_cat:
            extra_pct = 50.0 if "50%" in extra_part else 30.0
            total_pct = 170.0 + extra_pct
            return (
                True,
                total_pct,
                f"170%+{int(extra_pct)}% ({int(total_pct)}%) on '{matched_base_cat}' & '{matched_extra_cat}'",
            )
        for pct_tok, pct_val in (("170%", 170.0), ("150%", 150.0), ("130%", 130.0)):
            if pct_tok in base_part:
                return True, pct_val, f"{int(pct_val)}% on '{matched_base_cat}'"
        return True, 120.0, f"Category lead on '{matched_base_cat}'"

    is_super = 10 <= card.element < 20
    is_extreme = card.element >= 20
    if "all types" in lead_lower:
        pct = 150.0 if "150%" in lead_lower else (130.0 if "130%" in lead_lower else 100.0)
        return True, pct, "All Types Leader"
    if ("super class" in lead_lower or "super type" in lead_lower) and is_super:
        pct = 150.0 if "150%" in lead_lower else (130.0 if "130%" in lead_lower else 120.0)
        return True, pct, "Super Class Leader"
    if ("extreme class" in lead_lower or "extreme type" in lead_lower) and is_extreme:
        pct = 150.0 if "150%" in lead_lower else (130.0 if "130%" in lead_lower else 120.0)
        return True, pct, "Extreme Class Leader"

    card_type_name = TYPE_NAMES.get(card.element % 10, "").lower()
    if card_type_name and f"{card_type_name} type" in lead_lower:
        pct = 130.0 if "130%" in lead_lower else (120.0 if "120%" in lead_lower else 100.0)
        return True, pct, f"Mono-{card_type_name.upper()} Type Leader"

    return False, 0.0, "No matching category or type on Leader Skill"


def compute_combined_lead_boost(
    card: DokkanCard,
    leader: DokkanCard,
    friend_leader: DokkanCard | None = None,
    *,
    eval_cache: Any = None,
) -> tuple[float, float, float]:
    """Return (boost_L, boost_F, avg_lead_pct) for a card under (leader, friend_leader)."""
    eff_friend = friend_leader if friend_leader is not None else leader
    if eval_cache is not None:
        l_key = (id(card), id(leader))
        boost_l_cached = eval_cache.lead_boost_by_pair.get(l_key)
        if boost_l_cached is None:
            c_cats = set(card.category_ids or [])
            l_main: set[int] = (
                set(leader.leader_spec.main_category_ids) if leader.leader_spec else set()
            )
            if c_cats & l_main:
                cov_l, pct_l, _ = is_covered_by_leader(card, leader)
                boost_l_cached = float(pct_l) if cov_l else 0.0
            else:
                boost_l_cached = 0.0
            eval_cache.lead_boost_by_pair[l_key] = boost_l_cached
        boost_l = boost_l_cached
        if eff_friend is leader:
            boost_f = boost_l
        else:
            f_key = (id(card), id(eff_friend))
            boost_f_cached = eval_cache.lead_boost_by_pair.get(f_key)
            if boost_f_cached is None:
                c_cats = set(card.category_ids or [])
                f_main: set[int] = (
                    set(eff_friend.leader_spec.main_category_ids)
                    if eff_friend.leader_spec
                    else set()
                )
                if c_cats & f_main:
                    cov_f, pct_f, _ = is_covered_by_leader(card, eff_friend)
                    boost_f_cached = float(pct_f) if cov_f else 0.0
                else:
                    boost_f_cached = 0.0
                eval_cache.lead_boost_by_pair[f_key] = boost_f_cached
            boost_f = boost_f_cached
        return boost_l, boost_f, (boost_l + boost_f) / 2.0

    c_cats = set(card.category_ids or [])
    l_main = set(leader.leader_spec.main_category_ids) if leader.leader_spec else set()
    cov_l, pct_l, _ = is_covered_by_leader(card, leader)
    boost_l = float(pct_l) if (cov_l and (c_cats & l_main)) else 0.0
    if eff_friend is leader:
        boost_f = boost_l
    else:
        f_main = set(eff_friend.leader_spec.main_category_ids) if eff_friend.leader_spec else set()
        cov_f, pct_f, _ = is_covered_by_leader(card, eff_friend)
        boost_f = float(pct_f) if (cov_f and (c_cats & f_main)) else 0.0
    return boost_l, boost_f, (boost_l + boost_f) / 2.0


__all__ = [
    "compute_combined_lead_boost",
    "evaluate_leader_spec_coverage",
    "is_covered_by_leader",
]
