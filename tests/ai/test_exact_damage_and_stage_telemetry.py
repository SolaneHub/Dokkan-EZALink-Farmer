"""Unit tests for DokkanDB exact stage telemetry, 55% HiPo stats, and incoming damage math."""

from __future__ import annotations

from typing import Any

import pytest

from dokkan_eza_link_farmer.ai.combat.damage_engine import (
    calculate_damage_range,
    calculate_damage_taken,
    calculate_max_tankable_atk,
)
from dokkan_eza_link_farmer.ai.combat.stats_engine import (
    StructuredDefenseProfile,
    compute_defense_profile,
)
from dokkan_eza_link_farmer.ai.models.boss_models import BossStage
from dokkan_eza_link_farmer.ai.models.card_models import DokkanCard, LeaderSkillSpec
from dokkan_eza_link_farmer.ai.solver.engine import DokkanConstraintSolver
from dokkan_eza_link_farmer.integrations.dokkandb.stage_parser import assemble_stage_boss_summary


class _StubStatsClient:
    """Offline stub implementing DokkanDBStatsProtocol."""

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


def test_assemble_stage_boss_summary_exact_sa_ai_actions_and_skills() -> None:
    """Verifies exact SA multiplier, Slot 0 SA, HP<=50% ATK+100%, DR, and Damage Negation."""
    parsed_battles = [
        {
            "battle_no": 1,
            "rounds": [
                {
                    "round_no": 1,
                    "enemies": [
                        {
                            "card_id": 9114971,
                            "hp": 100_000_000,
                            "attack": 950_000,
                            "defence": 2_000_000,
                            "multi_atk_num": 12,
                            "ai_type": 50501,
                            "enemy_skill_ids": [39720, 39850, 39860],
                        }
                    ],
                }
            ],
        }
    ]
    cards_map = {
        9114971: {
            "id": 9114971,
            "name": "Goku & Frieza (Final Form) (Angel)",
            "element": 13,
            "special_names": ["Miracle of Universe 7"],
            "special_descriptions": ["Causes colossal damage to enemy and greatly lowers ATK"],
            "special_types": ["Unarmed"],
            "special_increase_rates": [200],
            "special_ids": [14912],
            "specials_rows": [
                {
                    "card_special_id": 14912,
                    "efficacy_type": 1,
                    "calc_option": 3,
                    "target_type": 3,
                    "eff_value1": 30,
                }
            ],
        }
    }
    skills_map = {
        39720: {
            "id": 39720,
            "name": "Damage Reduction",
            "description": "Reduces damage received",
            "efficacy_type": 7,
            "eff_value1": 65,
            "calc_option": 0,
            "probability": 100,
            "turn": 0,
            "causality_rows": [],
        },
        39850: {
            "id": 39850,
            "name": "ATK Boost",
            "description": "ATK +100% when HP is 50% or less",
            "efficacy_type": 23,
            "eff_value1": 100,
            "eff_value2": 0,
            "calc_option": 2,
            "probability": 100,
            "turn": 1,
            "causality_rows": [{"causality_type": 2, "cau_val1": 50}],
        },
        39860: {
            "id": 39860,
            "name": "Damage Negation",
            "description": "Reduces damage below a certain amount to 0",
            "efficacy_type": 20,
            "eff_value1": 3,
            "eff_value2": 10_000_000,
            "calc_option": 0,
            "probability": 100,
            "turn": 1,
            "causality_rows": [],
        },
    }
    ai_map = {
        50501: [
            {
                "ai_type": 50501,
                "action_type": 1,
                "weight": 100,
                "max_num_per_turn": 11,
                "min_interval": 0,
                "attack_order": -1,
                "atk_rate_1": 100,
            },
            {
                "ai_type": 50501,
                "action_type": 2,
                "weight": 100,
                "max_num_per_turn": 1,
                "min_interval": 0,
                "attack_order": 0,
                "atk_rate_1": 100,
            },
        ]
    }
    summary = assemble_stage_boss_summary(
        event_id=1738,
        stage_id=17380143,
        stage_data={"name": "SMB", "quest_name": "USS Stage 6", "difficulty": 3},
        parsed_battles=parsed_battles,
        cards_map=cards_map,
        skills_map=skills_map,
        ai_map=ai_map,
        element_names={13: "Super STR"},
    )
    stage = BossStage.from_dokkandb(summary)
    roundtrip = BossStage.from_dict(stage.to_dict())
    phase = roundtrip.phases[0]

    assert phase.atk == 950_000
    assert phase.estimated_sa_damage == 2_850_000
    assert phase.peak_atk == 1_900_000
    assert phase.peak_sa_damage == 5_700_000
    assert phase.damage_reduction_pct == 65
    assert phase.damage_negation_threshold == 10_000_000
    assert phase.sa_guaranteed_slot0 is True
    assert phase.sa_chance_pct == 50.0
    assert phase.sa_max_per_turn == 1
    assert len(phase.bosses[0].action_summary) == 2
    assert len(phase.bosses[0].super_attacks) == 1
    assert phase.bosses[0].super_attacks[0].damage == 2_850_000


def test_gamma_2_55_pct_stats_and_dokkandb_damage_range() -> None:
    """Matches DokkanDB's live Stats Calculator for Gamma 2 (1025531) at 55% HiPo."""
    client = _StubStatsClient(
        cards={
            1025531: {
                "id": 1025531,
                "rarity": 4,
                "element": 10,
                "special_descriptions_eza": [
                    "Greatly raises ATK & DEF for 1 turn, causes immense damage to enemy"
                ],
            }
        },
        stats={
            1025531: {
                "card_id": 1025531,
                "def_max": 7875,
                "def_max_eza": 10531,
                "def_table_eza": {"55": 12531, "100": 15931},
            }
        },
        passives={
            1025531: {
                "variants": [
                    {
                        "variant": "eza",
                        "rows": [
                            {
                                "exec_timing_type": 1,
                                "efficacy_type": 2,
                                "calc_option": 2,
                                "eff_value1": 150,
                                "turn": 6,
                                "is_once": 1,
                                "target_type": 1,
                                "sub_target_type_set_id": 0,
                                "causality_rows": [],
                            },
                            {
                                "exec_timing_type": 1,
                                "efficacy_type": 3,
                                "calc_option": 2,
                                "eff_value1": 250,
                                "eff_value2": 250,
                                "turn": 1,
                                "is_once": 0,
                                "target_type": 1,
                                "sub_target_type_set_id": 0,
                                "causality_rows": [],
                            },
                            {
                                "exec_timing_type": 1,
                                "efficacy_type": 13,
                                "calc_option": 2,
                                "eff_value1": 60,
                                "turn": 1,
                                "is_once": 0,
                                "target_type": 1,
                                "sub_target_type_set_id": 0,
                                "causality_rows": [],
                            },
                            # Filtered ally support rows (must NOT inflate self DR/DEF)
                            {
                                "exec_timing_type": 1,
                                "efficacy_type": 3,
                                "calc_option": 2,
                                "eff_value1": 30,
                                "eff_value2": 30,
                                "turn": 1,
                                "is_once": 0,
                                "target_type": 2,
                                "sub_target_type_set_id": 895,
                                "causality_rows": [],
                            },
                            {
                                "exec_timing_type": 1,
                                "efficacy_type": 13,
                                "calc_option": 2,
                                "eff_value1": 90,
                                "turn": 1,
                                "is_once": 0,
                                "target_type": 2,
                                "sub_target_type_set_id": 895,
                                "causality_rows": [],
                            },
                            # +50% DEF per attack performed (up to +200%)
                            {
                                "exec_timing_type": 5,
                                "efficacy_type": 98,
                                "calc_option": 2,
                                "eff_value1": 50,
                                "eff_value2": 200,
                                "eff_value3": 1,
                                "turn": 999,
                                "is_once": 0,
                                "target_type": 1,
                                "sub_target_type_set_id": 0,
                                "causality_rows": [],
                            },
                        ],
                    }
                ]
            }
        },
        links={
            1: {
                "id": 1,
                "efficacies_10": [
                    {"efficacy_type": 2, "calc_option": 2, "eff_value1": 35, "eff_value2": 0}
                ],
            }
        },
    )

    prof = compute_defense_profile(1025531, lead_pct=220.0, shared_link_ids=[1], client=client)
    assert prof.base_def_55 == 12531
    assert prof.pre_hit_dr == 40.0
    assert prof.sa_def_raise_pct == 50.0
    # Matches DokkanDB calculator: 456,752 pre-SA, 1,027,692 post-1st-SA
    assert prof.pre_attack_def == pytest.approx(456_755.0, abs=10.0)
    assert prof.post_attack_def == pytest.approx(1_027_699.0, abs=20.0)

    # Verify DokkanDB's Damage Taken range vs 10M Super AGL (same class, neutral, 40% DR)
    low, high = calculate_damage_range(
        enemy_atk=10_000_000,
        type_matchup=0,
        has_passive_guard=False,
        dr_pct=40,
        def_stat=456_752,
        is_super_vs_extreme=False,
    )
    assert low == 5_543_248
    assert high == 5_723_248

    # Verify DokkanDB's "Tank up to" inverse formula at worst roll (1.03)
    assert (
        calculate_max_tankable_atk(
            damage_limit=0,
            type_matchup=0,
            has_passive_guard=False,
            dr_pct=40,
            def_stat=456_752,
            is_super_vs_extreme=False,
        )
        == 739_080
    )
    assert (
        calculate_max_tankable_atk(
            damage_limit=800_000,
            type_matchup=0,
            has_passive_guard=False,
            dr_pct=40,
            def_stat=456_752,
            is_super_vs_extreme=False,
        )
        == 2_033_579
    )


def test_missing_stats_cache_returns_zero_profile_instead_of_bogus_hipo() -> None:
    """When card_stats is missing, base_def_55 must be 0 rather than 2000 (10,800 DEF bug)."""
    client = _StubStatsClient(
        cards={1016031: {"id": 1016031, "rarity": 4, "element": 11}},
        stats={},
        passives={},
    )
    prof = compute_defense_profile(1016031, lead_pct=220.0, client=client, cache_only=True)
    assert prof.base_def_55 == 0
    assert prof.pre_attack_def == 0.0


def test_enemy_def_debuff_and_solver_post_sa_damage(monkeypatch: pytest.MonkeyPatch) -> None:
    """Enemy SA DEF-lowering reduces effective ally DEF and solver records pre & post-SA damage."""
    dmg_no_debuff = calculate_damage_taken(
        enemy_atk=2_000_000,
        type_matchup=0,
        has_passive_guard=False,
        dr_pct=0,
        def_stat=500_000,
        is_super_vs_extreme=False,
    )
    dmg_50_debuff = calculate_damage_taken(
        enemy_atk=2_000_000,
        type_matchup=0,
        has_passive_guard=False,
        dr_pct=0,
        def_stat=500_000,
        is_super_vs_extreme=False,
        enemy_def_debuff_pct=50.0,
    )
    assert dmg_no_debuff == 1_500_000
    assert dmg_50_debuff == 1_750_000

    fake_prof = StructuredDefenseProfile(
        base_def_55=12_531,
        pre_attack_def=300_000.0,
        post_attack_def=900_000.0,
        pre_hit_dr=40.0,
        post_attack_dr=40.0,
        pre_hit_guard=False,
        post_attack_guard=False,
        dodge_chance=50.0,
        int_free_dodge=0.0,
        link_def_pct=0.0,
        temp_guard_turns=0,
        temp_dr_turns=0,
        sa_def_raise_pct=50.0,
    )

    def _fake_prof(*_a: object, **_kw: object) -> StructuredDefenseProfile:
        return fake_prof

    monkeypatch.setattr(
        "dokkan_eza_link_farmer.ai.solver.scoring._try_structured_profile",
        _fake_prof,
    )

    leader = DokkanCard(
        id=1025531,
        name="Gamma 2",
        rarity=4,
        element=10,
        category_ids=[1],
        leader_spec=LeaderSkillSpec(main_category_ids=[1], base_boost_pct=200.0),
        passive_skill="ATK & DEF +250%; reduces damage received by 40%",
    )
    stage = BossStage.from_dict(
        {
            "stage_id": 17380143,
            "event_id": 1738,
            "stage_name": "USS Stage 6",
            "event_name": "SMB",
            "phases": [
                {
                    "phase_index": 4,
                    "element": 13,
                    "atk": 950_000,
                    "estimated_sa_damage": 2_850_000,
                    "peak_atk": 1_900_000,
                    "peak_sa_damage": 5_700_000,
                    "sa_guaranteed_slot0": True,
                }
            ],
        }
    )
    ev = DokkanConstraintSolver().evaluate_card(leader, leader, boss_stage=stage)
    assert ev.est_sot_def == 300_000
    assert ev.est_post_sa_def == 900_000
    assert ev.estimated_damage_taken is not None
    assert ev.estimated_post_sa_damage is not None
    assert ev.estimated_post_sa_damage < ev.estimated_damage_taken


def test_countdown_next_ai_type_chain_captures_nuke_sa_and_guards_cycles() -> None:
    """Following `next_ai_type` transitions captures delayed Slot 0 Nuke SAs without infinite loops."""
    parsed_battles = [
        {
            "battle_no": 1,
            "rounds": [
                {
                    "round_no": 1,
                    "enemies": [
                        {
                            "card_id": 9999001,
                            "hp": 80_000_000,
                            "attack": 1_000_000,
                            "defence": 500_000,
                            "multi_atk_num": 5,
                            "ai_type": 9001,
                            "enemy_skill_ids": [],
                        }
                    ],
                }
            ],
        }
    ]
    cards_map = {
        9999001: {
            "id": 9999001,
            "name": "Countdown Boss",
            "element": 23,
            "special_names": ["Countdown Charge", "Final Nuke"],
            "special_descriptions": ["Charges up", "Causes mega-colossal damage to enemy"],
            "special_types": ["Other", "Ki Blast"],
            "special_increase_rates": [100, 300],
            "specials_rows": [],
        }
    }
    ai_map = {
        9001: [
            {
                "ai_type": 9001,
                "action_type": 1,
                "weight": 100,
                "max_num_per_turn": 5,
                "min_interval": 0,
                "attack_order": -1,
                "atk_rate_1": 100,
                "next_ai_type": 9002,
            }
        ],
        9002: [
            {
                "ai_type": 9002,
                "action_type": 2,
                "weight": 100,
                "max_num_per_turn": 1,
                "min_interval": 0,
                "attack_order": 0,
                "atk_rate_1": 250,
                "next_ai_type": 9001,  # Intentional cycle back to 9001
            }
        ],
    }
    summary = assemble_stage_boss_summary(
        event_id=9999,
        stage_id=99990015,
        stage_data={"name": "Countdown Event", "quest_name": "Stage 1", "difficulty": 5},
        parsed_battles=parsed_battles,
        cards_map=cards_map,
        skills_map={},
        ai_map=ai_map,
        element_names={23: "Extreme STR"},
    )
    phase = BossStage.from_dokkandb(summary).phases[0]
    assert phase.sa_guaranteed_slot0 is True
    # 1,000,000 * (1 + 300/100) * (250/100) = 10,000,000
    assert phase.estimated_sa_damage == 10_000_000
    assert phase.peak_sa_damage == 10_000_000
    assert len(phase.bosses[0].action_summary) == 2
