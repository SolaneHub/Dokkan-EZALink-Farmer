"""Unit tests for the offline DokkanDB mechanics audit tool."""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path
from typing import Any

from dokkan_eza_link_farmer.ai.combat.card_heuristics import get_defense_profile
from dokkan_eza_link_farmer.ai.combat.stats_engine import StructuredDefenseProfile
from dokkan_eza_link_farmer.ai.models.card_models import (
    CardForm,
    DokkanCard,
    PassiveTags,
)
from dokkan_eza_link_farmer.integrations.dokkandb.cache import DokkanDBCache

_AUDIT_PATH = Path(__file__).resolve().parents[2] / "tools" / "audit_dokkandb_mechanics.py"
_SPEC = importlib.util.spec_from_file_location("audit_dokkandb_mechanics", _AUDIT_PATH)
assert _SPEC is not None
assert _SPEC.loader is not None
audit: Any = importlib.util.module_from_spec(_SPEC)
sys.modules["audit_dokkandb_mechanics"] = audit
_SPEC.loader.exec_module(audit)


def test_dropped_defensive_detects_unhandled_phase2_causality() -> None:
    card = DokkanCard(
        id=900001,
        name="Unhandled Causality Unit",
        element=12,
        card_class="Super",
        passive_skill="*When HP is 50% or less*\n- DEF +150% when attacking",
    )
    calc_passive: dict[str, Any] = {
        "variants": [
            {
                "rows": [
                    {
                        "exec_timing_type": 4,
                        "calc_option": 2,
                        "efficacy_type": 3,
                        "eff_value1": 150,
                        "eff_value2": 150,
                        "probability": 100,
                        "causality_rows": [{"causality_type": 999, "cau_val1": 50}],
                    }
                ]
            }
        ]
    }
    sec_a, unknown_def = audit.audit_section_a([(card, calc_passive)], max_examples=3)
    assert unknown_def == 1
    dropped = sec_a["dropped_defensive_actionable"]
    assert len(dropped) == 1
    assert dropped[0]["timing"] == 4
    assert dropped[0]["efficacy"] == 3
    assert dropped[0]["causality_types"] == [999]
    assert dropped[0]["count"] == 1
    assert "999" in sec_a["unknown_enum_samples"]["causality_types"]


def test_flat_phase2_def_suspect_and_orphan_multiform() -> None:
    flat_card = DokkanCard(
        id=900002,
        name="Flat Phase 2 DEF Unit",
        element=11,
        card_class="Super",
        passive_skill="When attacking; DEF +150%",
    )
    rev_orphan = DokkanCard(
        id=900003,
        name="Orphan Exchange Unit",
        element=14,
        card_class="Super",
        passive_skill="Meets up with Partner and can perform Reversible Exchange",
        transformations=[],
    )
    sprof_flat = StructuredDefenseProfile(
        base_def_55=12000,
        pre_attack_def=200000.0,
        post_attack_def=200000.0,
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
    sec_c = audit.audit_section_c(
        [(flat_card, None), (rev_orphan, None)],
        struct_profiles={900002: sprof_flat},
        max_examples=3,
    )
    assert sec_c["FLAT_PHASE2_DEF_SUSPECT"]["count"] == 1
    assert sec_c["FLAT_PHASE2_DEF_SUSPECT"]["examples"][0]["card_id"] == 900002
    assert sec_c["ORPHAN_MULTIFORM"]["count"] == 1
    assert sec_c["ORPHAN_MULTIFORM"]["examples"][0]["card_id"] == 900003


def test_metamorphic_invariants_pass_and_catch_injected_violation(
    monkeypatch: Any,
) -> None:
    tank = DokkanCard(
        id=900004,
        name="Compliant Tank",
        element=10,
        card_class="Super",
        categories=["Audit Universal"],
        category_ids=[1],
        defense=14000,
        passive_skill="DEF +200%; Guards all attacks; reduces damage received by 60%",
        base_form=CardForm(
            form_id=900004,
            form_index=0,
            form_name="Compliant Tank",
            element=10,
            passive_tags=PassiveTags(
                has_guard=True,
                is_guard_permanent=True,
                is_guard_unconditional=True,
                permanent_dr_percent=60,
                dr_base_percent=60,
            ),
        ),
    )
    sec_d_ok, viol_ok = audit.audit_section_d([(tank, None)], max_examples=3)
    assert viol_ok == 0
    assert sec_d_ok["invariants"]["lead_boost_monotonicity"]["violations"] == 0
    assert sec_d_ok["invariants"]["slot1_lethality"]["violations"] == 0

    real_eval = audit.evaluate_card

    def _bad_eval(card: DokkanCard, leader: DokkanCard, *args: Any, **kwargs: Any) -> Any:
        ev = real_eval(card, leader, *args, **kwargs)
        if leader.id == 990220:
            ev.estimated_damage_taken = 950_000
        elif leader.id == 990200:
            ev.estimated_damage_taken = 900_000
            ev.base_slot1_viable = True
        else:
            ev.estimated_damage_taken = 850_000
        return ev

    monkeypatch.setattr(audit, "evaluate_card", _bad_eval)
    sec_d_bad, viol_bad = audit.audit_section_d([(tank, None)], max_examples=3)
    assert viol_bad == 2
    assert sec_d_bad["invariants"]["lead_boost_monotonicity"]["violations"] == 1
    assert sec_d_bad["invariants"]["slot1_lethality"]["violations"] == 1


def test_default_main_without_fetch_categories_makes_zero_network_calls(
    monkeypatch: Any,
    tmp_path: Path,
) -> None:
    fetch_calls: list[Any] = []

    def _forbid_seed(*args: Any, **kwargs: Any) -> tuple[int, int, int]:
        fetch_calls.append((args, kwargs))
        return (0, 0, 0)

    def _empty_loader(*_args: Any, **_kwargs: Any) -> tuple[list[Any], None]:
        return ([], None)

    monkeypatch.setattr(audit, "seed_categories_cache", _forbid_seed)
    monkeypatch.setattr(audit, "load_cached_cards", _empty_loader)
    rc = audit.main(["--examples", "2", "--json", str(tmp_path / "out.json")])
    assert rc == 0
    assert fetch_calls == []


def test_seed_categories_skips_cached_respects_cap_and_survives_errors(
    tmp_path: Path,
) -> None:
    cache = DokkanDBCache(cache_dir=str(tmp_path))
    # Pre-populate card 100005 as already fully cached
    for prefix in ("card", "card_stats", "card_calc_passive"):
        cache.write_json(cache.card_path_for(f"{prefix}_100005_glb.json"), {"id": 100005})

    fetched_ids: list[int] = []

    class _FakeClient:
        def resolve_category_ids(self, names: list[str], **_kwargs: Any) -> set[int]:
            return {83} if any("battle of fate" in n.lower() for n in names) else set()

        def get_categories(self, **_kwargs: Any) -> list[dict[str, Any]]:
            return [{"id": 83, "name": "Battle of Fate"}]

        def get_playable_catalog(self, **_kwargs: Any) -> list[dict[str, Any]]:
            return [
                {"id": 100005, "rarity": 5},  # already cached
                {"id": 100004, "rarity": 5},  # will fail with 403
                {"id": 100003, "rarity": 5},  # fetched (#1)
                {"id": 100002, "rarity": 4},  # fetched (#2, hits cap)
                {"id": 100001, "rarity": 4},  # skipped by max_new=2
                {"id": 100000, "rarity": 3},  # ignored (rarity < 4)
            ]

        def get_card(self, cid: int, **_kwargs: Any) -> dict[str, Any] | None:
            if cid == 100004:
                raise RuntimeError("HTTP 403 Forbidden")
            fetched_ids.append(cid)
            return {"id": cid}

        def get_card_stats_with_hp(self, cid: int, **_kwargs: Any) -> dict[str, Any]:
            return {"card_id": cid}

        def get_card_calculator_passive(self, *_args: Any, **_kwargs: Any) -> dict[str, Any]:
            return {"variants": []}

    res = audit.seed_categories_cache(
        ["Battle of Fate"],
        client=_FakeClient(),
        cache=cache,
        max_new=2,
        delay=0.0,
    )
    assert res.newly_fetched == 2
    assert res.already_cached == 1
    assert res.failed == 1
    assert res.failure_reasons == {"HTTP 403": 1}
    assert res.aborted_early is False
    assert "HTTP 403=1" in res.format_summary()
    assert fetched_ids == [100003, 100002]


def test_seed_categories_aborts_early_after_5_consecutive_403(
    tmp_path: Path,
) -> None:
    cache = DokkanDBCache(cache_dir=str(tmp_path))
    attempted: list[int] = []

    class _BlockedClient:
        last_http_status: int | None = None

        def resolve_category_ids(self, names: list[str], **_kwargs: Any) -> set[int]:
            return {83} if names else set()

        def get_categories(self, **_kwargs: Any) -> list[dict[str, Any]]:
            return [{"id": 83, "name": "Battle of Fate"}]

        def get_playable_catalog(self, **_kwargs: Any) -> list[dict[str, Any]]:
            return [{"id": 100010 - i, "rarity": 5} for i in range(12)]

        def get_card(self, cid: int, **_kwargs: Any) -> dict[str, Any] | None:
            attempted.append(cid)
            self.last_http_status = 403
            return None

    res = audit.seed_categories_cache(
        ["Battle of Fate"],
        client=_BlockedClient(),
        cache=cache,
        max_new=12,
        delay=0.0,
    )
    assert res.newly_fetched == 0
    assert res.failed == 5
    assert len(attempted) == 5
    assert res.aborted_early is True
    assert res.failure_reasons == {"HTTP 403": 5}
    summary = res.format_summary()
    assert "HTTP 403=5" in summary
    assert "aborted early" in summary


def test_expanded_archetype_detectors_tag_synthetic_cards() -> None:
    cases: list[tuple[DokkanCard, str]] = [
        (
            DokkanCard(
                id=910001,
                name="HP Guard Unit",
                element=10,
                passive_skill="*When HP is 50% or more*\n- Guards all attacks",
            ),
            "HP-Threshold Defense",
        ),
        (
            DokkanCard(
                id=910002,
                name="Counter Unit",
                element=11,
                passive_skill="High chance of nullifying Unarmed Super Attacks and counters with tremendous power",
            ),
            "SA Nullification / Counter",
        ),
        (
            DokkanCard(
                id=910003,
                name="Usher Unit",
                element=12,
                active_skill_effect="Delays a targeted enemy's attack for 1 turn",
            ),
            "Active Delay (Usher)",
        ),
        (
            DokkanCard(
                id=910004,
                name="Giant Unit",
                element=13,
                active_skill_effect="Transforms into Giant Form for 2 turns",
            ),
            "Giant / Rage",
        ),
        (
            DokkanCard(
                id=910005,
                name="Scouter Unit",
                element=14,
                passive_skill="Foresees enemy's Super Attack for 5 turns",
            ),
            "Scouter / Foresight",
        ),
        (
            DokkanCard(
                id=910006,
                name="Def Support Unit",
                element=10,
                passive_skill="*Basic effect(s)*\n- All allies' Ki +2 and DEF +50%",
            ),
            "Defensive Rotation Support",
        ),
        (
            DokkanCard(
                id=910007,
                name="One-Way Exchange Unit",
                element=11,
                active_skill_name="Exchange",
                active_skill_effect="Exchanges with Gohan",
            ),
            "One-Way Exchange",
        ),
        (
            DokkanCard(
                id=910008,
                name="Pre-Attack DR Unit",
                element=12,
                passive_skill="Reduces damage received by 50% before attacking",
            ),
            "Pre-Attack-Only / First-Hit DR",
        ),
    ]
    for card, expected_tag in cases:
        prof = get_defense_profile(card)
        tags = audit.classify_card_archetypes(card, prof)
        assert expected_tag in tags, f"Expected {expected_tag!r} in {tags} for {card.name}"
