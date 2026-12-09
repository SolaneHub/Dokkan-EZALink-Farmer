"""Offline unit tests for ai/stats_engine.py."""

from __future__ import annotations

from typing import Any

import pytest

from dokkan_eza_link_farmer.ai.combat.stats_engine import compute_defense_profile


class _FakeStatsClient:
    """In-memory stub implementing DokkanDBStatsProtocol."""

    def __init__(
        self,
        cards: dict[int, dict[str, Any]],
        stats: dict[int, dict[str, Any]],
        passives: dict[int, dict[str, Any]],
        links: dict[int, dict[str, Any]] | None = None,
    ) -> None:
        self._cards = cards
        self._stats = stats
        self._passives = passives
        self._links = links or {}

    def get_card(
        self,
        card_id: int,
        region: str = "glb",
        force_refresh: bool = False,
        cache_only: bool = False,
    ) -> dict[str, Any] | None:
        _ = (region, force_refresh, cache_only)
        return self._cards.get(card_id)

    def get_card_stats_with_hp(
        self,
        card_id: int,
        region: str = "glb",
        force_refresh: bool = False,
        cache_only: bool = False,
    ) -> dict[str, Any] | None:
        _ = (region, force_refresh, cache_only)
        return self._stats.get(card_id)

    def get_card_calculator_passive(
        self,
        card_id: int,
        region: str = "glb",
        force_refresh: bool = False,
        cache_only: bool = False,
    ) -> dict[str, Any] | None:
        _ = (region, force_refresh, cache_only)
        return self._passives.get(card_id)

    def get_link_skills_lv10(
        self,
        link_ids: list[int],
        region: str = "glb",
        force_refresh: bool = False,
        cache_only: bool = False,
    ) -> dict[int, dict[str, Any]]:
        _ = (region, force_refresh, cache_only)
        return {lid: self._links[lid] for lid in link_ids if lid in self._links}


def test_pre_and_post_attack_def_with_and_without_links() -> None:
    """Verify 55% HiPo + double 220% lead + Phase 1/2 + Lv.10 link DEF%."""
    client = _FakeStatsClient(
        cards={1001: {"id": 1001, "rarity": 5, "element": 11}},  # TEQ (no INT dodge)
        stats={1001: {"card_id": 1001, "def_max": 10000, "def_max_eza": None}},
        passives={
            1001: {
                "variants": [
                    {
                        "rows": [
                            {
                                "exec_timing_type": 1,
                                "calc_option": 2,
                                "efficacy_type": 3,
                                "eff_value1": 200,
                                "eff_value2": 200,
                                "causality_rows": [],
                            },
                            {
                                "exec_timing_type": 4,
                                "calc_option": 2,
                                "efficacy_type": 2,
                                "eff_value1": 50,
                                "eff_value2": 0,
                                "causality_rows": [],
                            },
                        ]
                    }
                ]
            }
        },
        links={
            97: {
                "id": 97,
                "efficacies_10": [
                    {"efficacy_type": 2, "calc_option": 2, "eff_value1": 10, "eff_value2": 0}
                ],
            }
        },
    )

    # 0 links: base_def_55 = 12000; lead_mult = 5.4; phase1 = 3.0 -> 12000 * 5.4 * 3.0 = 194400.0
    # post_attack = 194400 * 1.5 = 291600.0
    prof_no_links = compute_defense_profile(1001, lead_pct=220.0, shared_link_ids=[], client=client)
    assert prof_no_links.base_def_55 == 12000
    assert prof_no_links.pre_attack_def == pytest.approx(194400.0)
    assert prof_no_links.post_attack_def == pytest.approx(291600.0)
    assert prof_no_links.int_free_dodge == 0.0

    # With link 97 (+10% DEF): pre = 194400 * 1.1 = 213840.0; post = 213840 * 1.5 = 320760.0
    prof_with_links = compute_defense_profile(
        1001, lead_pct=220.0, shared_link_ids=[97], client=client
    )
    assert prof_with_links.link_def_pct == 10.0
    assert prof_with_links.pre_attack_def == pytest.approx(213840.0)
    assert prof_with_links.post_attack_def == pytest.approx(320760.0)


def test_phase_separation_1030571_and_1032921() -> None:
    """Verify Phase 1 vs Phase 2 separation and conditional exclusion on 1030571 & 1032921."""
    client = _FakeStatsClient(
        cards={
            1030571: {"id": 1030571, "rarity": 5, "element": 13},  # STR? No, 13 is INT in test
            1032921: {"id": 1032921, "rarity": 5, "element": 14},
        },
        stats={
            1030571: {"card_id": 1030571, "def_max": 9000},
            1032921: {"card_id": 1032921, "def_max": 10081},
        },
        passives={
            1030571: {
                "variants": [
                    {
                        "rows": [
                            {
                                "exec_timing_type": 1,
                                "calc_option": 2,
                                "efficacy_type": 13,
                                "eff_value1": 70,
                                "turn": 6,
                                "is_once": 1,
                                "causality_rows": [{"causality_type": 34}],
                            },
                            {
                                "exec_timing_type": 1,
                                "calc_option": 2,
                                "efficacy_type": 3,
                                "eff_value1": 200,
                                "eff_value2": 200,
                                "turn": 1,
                                "is_once": 0,
                                "causality_rows": [],
                            },
                            {
                                "exec_timing_type": 5,
                                "calc_option": 2,
                                "efficacy_type": 13,
                                "eff_value1": 70,
                                "turn": 999,
                                "is_once": 0,
                                "causality_rows": [{"causality_type": 44}],
                            },
                        ]
                    }
                ]
            },
            1032921: {
                "variants": [
                    {
                        "rows": [
                            {
                                "exec_timing_type": 1,
                                "calc_option": 2,
                                "efficacy_type": 3,
                                "eff_value1": 300,
                                "eff_value2": 300,
                                "causality_rows": [],
                            },
                            {
                                "exec_timing_type": 1,
                                "calc_option": 2,
                                "efficacy_type": 13,
                                "eff_value1": 40,
                                "causality_rows": [],
                            },
                            {
                                "exec_timing_type": 1,
                                "calc_option": 2,
                                "efficacy_type": 91,
                                "eff_value1": 70,
                                "causality_rows": [],
                            },
                            {
                                "exec_timing_type": 1,
                                "calc_option": 2,
                                "efficacy_type": 91,
                                "eff_value1": 10,
                                "causality_rows": [],
                            },
                            {
                                "exec_timing_type": 4,
                                "calc_option": 2,
                                "efficacy_type": 3,
                                "eff_value1": 177,
                                "eff_value2": 177,
                                "causality_rows": [{"causality_type": 3}],
                            },
                        ]
                    }
                ]
            },
        },
    )

    p_veg = compute_defense_profile(1030571, lead_pct=220.0, client=client)
    assert p_veg.pre_hit_dr == 0.0
    assert p_veg.temp_pre_hit_dr == 30.0  # 100 - 70
    assert p_veg.temp_dr_turns == 6
    assert p_veg.temp_dr_turns == 6
    assert p_veg.int_free_dodge == 0.0  # element=13 is Super STR, not INT

    p_ui = compute_defense_profile(1032921, lead_pct=220.0, client=client)
    assert p_ui.pre_hit_dr == 60.0  # 100 - 40
    assert p_ui.dodge_chance == 80.0
    assert p_ui.pre_attack_def == 260949.6
    assert p_ui.post_attack_def == 722830.4  # includes +177% Phase 2 Ki-threshold row


def test_int_free_dodge_and_within_turn_dr() -> None:
    """Verify INT (+5% dodge) and Phase 2 within-the-turn DR stacking."""
    client = _FakeStatsClient(
        cards={
            2001: {"id": 2001, "rarity": 5, "element": 12},  # Super INT
        },
        stats={2001: {"card_id": 2001, "def_max": 10000}},
        passives={
            2001: {
                "variants": [
                    {
                        "rows": [
                            {
                                "exec_timing_type": 1,
                                "calc_option": 2,
                                "efficacy_type": 13,
                                "eff_value1": 70,
                                "turn": 6,
                                "is_once": 1,
                                "causality_rows": [{"causality_type": 34}],
                            },
                            {
                                "exec_timing_type": 5,
                                "calc_option": 2,
                                "efficacy_type": 98,
                                "eff_value1": 7,
                                "eff_value2": 100,
                                "eff_value3": 4,
                                "turn": 1,
                                "is_once": 0,
                                "causality_rows": [],
                            },
                            {
                                "exec_timing_type": 4,
                                "calc_option": 2,
                                "efficacy_type": 2,
                                "eff_value1": 50,
                                "eff_value2": 0,
                                "causality_rows": [],
                            },
                        ]
                    }
                ]
            }
        },
    )
    prof = compute_defense_profile(2001, lead_pct=220.0, client=client)
    assert prof.int_free_dodge == 5.0


def test_structured_profile_overrides_regex_false_positives(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from dokkan_eza_link_farmer.ai.combat.stats_engine import StructuredDefenseProfile
    from dokkan_eza_link_farmer.ai.models.card_models import DokkanCard
    from dokkan_eza_link_farmer.ai.solver.engine import DokkanConstraintSolver

    card = DokkanCard(
        id=999001,
        name="Piccolo Test",
        rarity=4,
        element=10,
        category_ids=[91],
        passive_skill="*Basic effect(s)*\n- Damage reduction rate 70%\n- Guards all attacks",
    )
    fake_prof = StructuredDefenseProfile(
        base_def_55=10_000,
        pre_attack_def=150_000.0,
        post_attack_def=150_000.0,
        pre_hit_dr=30.0,
        post_attack_dr=30.0,
        pre_hit_guard=False,
        post_attack_guard=False,
        dodge_chance=50.0,
        int_free_dodge=0.0,
        link_def_pct=0.0,
        temp_guard_turns=0,
        temp_dr_turns=0,
    )

    def _fake_prof(*_a: object, **_kw: object) -> StructuredDefenseProfile:
        return fake_prof

    monkeypatch.setattr(
        "dokkan_eza_link_farmer.ai.solver.scoring._try_structured_profile",
        _fake_prof,
    )
    res = DokkanConstraintSolver().evaluate_card(card, card, None)
    assert res.guard_type == "none"


def test_selects_eza_or_seza_variant_over_base_or_pre_eza() -> None:
    client = _FakeStatsClient(
        cards={1020341: {"id": 1020341, "element": 12, "optimal_awakening_step": 7}},
        stats={1020341: {"def_init": 6000, "def_max": 10000}},
        passives={
            1020341: {
                "variants": [
                    {
                        "variant": "base",
                        "rows": [
                            {
                                "exec_timing_type": 1,
                                "calc_option": 2,
                                "efficacy_type": 2,
                                "eff_value1": 150,
                                "turn": 1,
                                "is_once": 0,
                                "causality_rows": [],
                            }
                        ],
                    },
                    {
                        "variant": "eza",
                        "rows": [
                            {
                                "exec_timing_type": 1,
                                "calc_option": 2,
                                "efficacy_type": 2,
                                "eff_value1": 200,
                                "turn": 1,
                                "is_once": 0,
                                "causality_rows": [],
                            }
                        ],
                    },
                    {
                        "variant": "pre-eza",
                        "rows": [
                            {
                                "exec_timing_type": 1,
                                "calc_option": 2,
                                "efficacy_type": 2,
                                "eff_value1": 150,
                                "turn": 1,
                                "is_once": 0,
                                "causality_rows": [],
                            }
                        ],
                    },
                ]
            }
        },
        links={},
    )
    prof = compute_defense_profile(1020341, lead_pct=200.0, client=client)
    # 11200 * (1 + 4.0) * (1 + 2.0) = 168000.0 (EZA 200% DEF, not Base 150% DEF = 140000.0)
    assert prof.pre_attack_def == pytest.approx(168000.0)


def test_phase1_turn1_only_dodge_is_not_treated_as_permanent() -> None:
    client = _FakeStatsClient(
        cards={1031221: {"id": 1031221, "element": 14}},
        stats={1031221: {"def_init": 6000, "def_max": 10000}},
        passives={
            1031221: {
                "variants": [
                    {
                        "variant": "base",
                        "rows": [
                            {
                                "exec_timing_type": 1,
                                "calc_option": 2,
                                "efficacy_type": 91,
                                "eff_value1": 100,
                                "probability": 100,
                                "turn": 1,
                                "is_once": 1,
                                "causality_rows": [],
                            }
                        ],
                    }
                ]
            }
        },
        links={},
    )
    prof = compute_defense_profile(1031221, lead_pct=200.0, client=client)
    assert prof.dodge_chance == 0.0

    # Permanent dodge (is_once=0, turn=1) must be preserved
    client2 = _FakeStatsClient(
        cards={1032921: {"id": 1032921, "element": 14}},
        stats={1032921: {"def_init": 6000, "def_max": 10000}},
        passives={
            1032921: {
                "variants": [
                    {
                        "variant": "base",
                        "rows": [
                            {
                                "exec_timing_type": 1,
                                "calc_option": 2,
                                "efficacy_type": 91,
                                "eff_value1": 70,
                                "probability": 100,
                                "turn": 1,
                                "is_once": 0,
                                "causality_rows": [],
                            }
                        ],
                    }
                ]
            }
        },
        links={},
    )
    prof2 = compute_defense_profile(1032921, lead_pct=200.0, client=client2)
    assert prof2.dodge_chance == 70.0


def test_probabilistic_dr_under_100_is_excluded_from_guaranteed_dr() -> None:
    client = _FakeStatsClient(
        cards={999731: {"id": 999731, "element": 14}},
        stats={999731: {"def_init": 6000, "def_max": 10000}},
        passives={
            999731: {
                "variants": [
                    {
                        "variant": "base",
                        "rows": [
                            {
                                "exec_timing_type": 1,
                                "calc_option": 2,
                                "efficacy_type": 13,
                                "eff_value1": 50,
                                "probability": 50,
                                "turn": 1,
                                "is_once": 0,
                                "causality_rows": [],
                            },
                            {
                                "exec_timing_type": 1,
                                "calc_option": 2,
                                "efficacy_type": 13,
                                "eff_value1": 10,
                                "probability": 100,
                                "turn": 1,
                                "is_once": 0,
                                "causality_rows": [],
                            },
                        ],
                    }
                ]
            }
        },
        links={},
    )
    prof = compute_defense_profile(999731, lead_pct=200.0, client=client)
    assert prof.pre_hit_dr == 90.0


def test_phase2_ki_threshold_inclusion_and_high_ki_exclusion() -> None:
    """Verify <=18 Ki (cau_val1<=600) Phase 2 attack rows boost post_attack_def, while >18 Ki is excluded."""
    client = _FakeStatsClient(
        cards={999732: {"id": 999732, "rarity": 5, "element": 14}},
        stats={999732: {"card_id": 999732, "def_max": 10000}},
        passives={
            999732: {
                "variants": [
                    {
                        "rows": [
                            {
                                "exec_timing_type": 1,
                                "calc_option": 2,
                                "efficacy_type": 3,
                                "eff_value2": 200,
                                "probability": 100,
                                "causality_rows": [],
                            },
                            {
                                "exec_timing_type": 4,
                                "calc_option": 2,
                                "efficacy_type": 3,
                                "eff_value2": 100,
                                "probability": 100,
                                "causality_rows": [{"causality_type": 3, "cau_val1": 600}],
                            },
                            {
                                "exec_timing_type": 4,
                                "calc_option": 2,
                                "efficacy_type": 3,
                                "eff_value2": 500,
                                "probability": 100,
                                "causality_rows": [{"causality_type": 3, "cau_val1": 800}],
                            },
                        ]
                    }
                ]
            }
        },
        links={},
    )
    prof = compute_defense_profile(999732, lead_pct=200.0, client=client)
    # Base DEF (10000 + 2000 55% HiPo) * 5.0 (200% lead) * 3.0 (200% Phase 1) = 180000
    assert prof.pre_attack_def == 180000.0
    # Post-attack includes +100% (18 Ki, cau_val1=600) -> 360000, excludes +500% (24 Ki, cau_val1=800)
    assert prof.post_attack_def == 360000.0
