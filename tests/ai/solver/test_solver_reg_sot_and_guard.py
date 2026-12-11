"""Regression tests for start-of-turn DEF scaling, conditional guard/DR, and defense profile caching."""

from __future__ import annotations

from typing import Any, ClassVar
from unittest.mock import patch

from dokkan_scouter.ai.models.boss_models import (
    BossPhase,
    BossStage,
)
from dokkan_scouter.ai.models.card_models import DokkanCard
from dokkan_scouter.ai.models.skill_models import LeaderSkillSpec
from dokkan_scouter.ai.parsers.passive_parser import (
    parse_defense_mechanics,
)
from dokkan_scouter.ai.solver.engine import DokkanConstraintSolver


def test_sot_def_pct_and_est_sot_def_scale_realistically() -> None:
    from tests.harness.fake_dokkandb import FakeDokkanDBClient

    from dokkan_scouter.ai.combat.stats_engine import (
        clear_profile_mem_cache,
        register_shared_stats_client,
    )

    clear_profile_mem_cache()
    register_shared_stats_client(None)
    try:
        _run_sot_def_pct_and_est_sot_def_scale_realistically()
    finally:
        clear_profile_mem_cache()

    class _SotScaleFakeClient(FakeDokkanDBClient):
        _STATS: ClassVar[dict[int, dict[str, Any]]] = {
            1034341: {"card_id": 1034341, "def_max": 10500},
            1032881: {"card_id": 1032881, "def_max": 10800},
            1009481: {"card_id": 1009481, "def_max": 7500},
        }
        _PASSIVES: ClassVar[dict[int, dict[str, Any]]] = {
            1034341: {
                "variants": [
                    {
                        "rows": [
                            {
                                "exec_timing_type": 1,
                                "calc_option": 2,
                                "efficacy_type": 3,
                                "eff_value1": 350,
                                "eff_value2": 350,
                                "causality_rows": [],
                            }
                        ]
                    }
                ]
            },
            1032881: {
                "variants": [
                    {
                        "rows": [
                            {
                                "exec_timing_type": 1,
                                "calc_option": 2,
                                "efficacy_type": 3,
                                "eff_value1": 400,
                                "eff_value2": 400,
                                "causality_rows": [],
                            }
                        ]
                    }
                ]
            },
            1009481: {
                "variants": [
                    {
                        "rows": [
                            {
                                "exec_timing_type": 1,
                                "calc_option": 2,
                                "efficacy_type": 3,
                                "eff_value1": 180,
                                "eff_value2": 180,
                                "causality_rows": [],
                            }
                        ]
                    }
                ]
            },
        }

        def get_card(
            self,
            card_id: int,
            region: str = "glb",
            force_refresh: bool = False,
            cache_only: bool = False,
        ) -> dict[str, Any] | None:
            if card_id in self._STATS:
                return {
                    "id": card_id,
                    "rarity": 4 if card_id == 1009481 else 5,
                    "element": 11,
                }
            return super().get_card(
                card_id, region=region, force_refresh=force_refresh, cache_only=cache_only
            )

        def get_card_stats_with_hp(
            self,
            card_id: int,
            region: str = "glb",
            force_refresh: bool = False,
            cache_only: bool = False,
        ) -> dict[str, Any] | None:
            _ = (region, force_refresh, cache_only)
            return self._STATS.get(card_id)

        def get_card_calculator_passive(
            self,
            card_id: int,
            region: str = "glb",
            force_refresh: bool = False,
            cache_only: bool = False,
        ) -> dict[str, Any] | None:
            _ = (region, force_refresh, cache_only)
            return self._PASSIVES.get(card_id)

    leader = DokkanCard(
        id=99700,
        name="Test 220 Lead",
        rarity=5,
        element=12,
        category_ids=[1],
        leader_spec=LeaderSkillSpec(main_category_ids=[1], base_boost_pct=220),
    )
    beast = DokkanCard(id=1034341, name="Gohan (Beast)", rarity=5, element=11, category_ids=[1])
    duo = DokkanCard(
        id=1032881, name="SSJ4 Vegeta + SSJ4 Goku", rarity=5, element=12, category_ids=[1]
    )
    old_tur = DokkanCard(
        id=1009481, name="Great Saiyaman (SS2)", rarity=4, element=14, category_ids=[1]
    )
    subs = [
        DokkanCard(id=99710 + i, name=f"Sub {i}", rarity=5, element=10, category_ids=[1])
        for i in range(2)
    ]
    boss = BossStage(
        stage_id=99701,
        event_id=997,
        event_name="Test Event",
        stage_name="Test Stage",
        phases=[BossPhase(phase_index=1, element=23, atk=300_000, estimated_sa_damage=800_000)],
    )
    fake_client = _SotScaleFakeClient()
    clear_profile_mem_cache()
    register_shared_stats_client(fake_client)
    try:
        res = DokkanConstraintSolver(dokkandb=fake_client).solve(
            [leader, beast, duo, old_tur, *subs], boss_stage=boss
        )
    finally:
        register_shared_stats_client(None)
        clear_profile_mem_cache()

    duo_sot = res.sub_evaluations[1032881].est_sot_def
    beast_sot = res.sub_evaluations[1034341].est_sot_def
    tur_sot = res.sub_evaluations[1009481].est_sot_def
    assert duo_sot is not None
    assert beast_sot is not None
    assert tur_sot is not None
    assert duo_sot > beast_sot > tur_sot


def _run_sot_def_pct_and_est_sot_def_scale_realistically() -> None:
    beast = DokkanCard(
        id=1034341,
        name="Gohan (Beast)",
        rarity=5,
        element=11,
        potential_percent=55,
        category_ids=[1],
        passive_skill=(
            "*Basic effect(s)*\n"
            "- Ki +7 and ATK & DEF 350%\n"
            "- Damage reduction rate 58%\n"
            "- Guards all attacks\n"
            '- ATK & DEF 58% and damage reduction rate 10% for allies whose names include "Piccolo"\n'
            "*When activating the Active Skill or when attacking with 18 or more Ki*\n"
            "- ATK & DEF 350%\n"
            "*For every attack performed*\n"
            "- Ki +2 (up to +16)\n"
        ),
    )
    ssj4_duo = DokkanCard(
        id=1032881,
        name="SSJ4 Vegeta + SSJ4 Goku",
        rarity=5,
        element=12,
        potential_percent=55,
        category_ids=[1],
        passive_skill=(
            "*Basic effect(s)*\n"
            "- ATK & DEF 400%\n"
            "- Guards all attacks\n"
            "- Damage reduction rate 40%\n"
            "*After receiving or evading an attack*\n"
            "- All allies' Ki +2 and DEF 20% (self excluded)\n"
            "*When attacking with 24 Ki*\n"
            "- ATK & DEF 100%\n"
        ),
    )
    old_tur = DokkanCard(
        id=1009481,
        name="Great Saiyaman (SS2)",
        rarity=4,
        element=14,
        is_eza=True,
        potential_percent=100,
        category_ids=[1],
        passive_skill="*Basic effect(s)*\n- ATK & DEF 180%\n",
    )

    beast_mech = parse_defense_mechanics(beast)
    duo_mech = parse_defense_mechanics(ssj4_duo)
    tur_mech = parse_defense_mechanics(old_tur)

    assert beast_mech["sot_def_pct"] == 350
    assert duo_mech["sot_def_pct"] == 400
    assert tur_mech["sot_def_pct"] == 180

    solver = DokkanConstraintSolver()
    beast_def_220 = solver.estimate_sot_defense(beast, lead_pct=220.0)
    beast_def_170 = solver.estimate_sot_defense(beast, lead_pct=170.0)
    duo_def_220 = solver.estimate_sot_defense(ssj4_duo, lead_pct=220.0)
    tur_def_220 = solver.estimate_sot_defense(old_tur, lead_pct=220.0)

    assert 250_000 <= beast_def_220 <= 450_000
    assert 250_000 <= duo_def_220 <= 450_000
    assert beast_def_220 > beast_def_170
    assert beast_def_220 - tur_def_220 >= 100_000
    assert duo_def_220 > beast_def_220 > tur_def_220


def test_conditional_guard_without_pre_hit_or_unconditional_does_not_halve_damage() -> None:
    leader = DokkanCard(
        id=99700,
        name="Test Leader",
        rarity=5,
        element=12,
        category_ids=[6],
        leader_spec=LeaderSkillSpec(main_category_ids=[6], base_boost_pct=220),
    )
    cond_guard_unit = DokkanCard(
        id=99701,
        name="Conditional Guard Unit",
        rarity=4,
        element=14,
        category_ids=[6],
        passive_skill=(
            "*Basic effect(s)*\n"
            "- ATK & DEF 150%\n"
            '*When there is an ally whose name includes "Goku" on the team*\n'
            "- Guards all attacks\n"
        ),
    )
    stage = BossStage(
        stage_id=17380123,
        event_id=1738,
        stage_name="SMB USS Stage 4",
        event_name="Supreme Magnificent Battle",
        phases=[
            BossPhase(phase_index=1, element=10, atk=900_000, estimated_sa_damage=2_880_000),
        ],
    )
    ev = DokkanConstraintSolver().evaluate_card(cond_guard_unit, leader, stage)
    assert ev.estimated_damage_taken is not None
    assert ev.estimated_damage_taken > 2_000_000


def test_post_attack_dr_1030571_slot1_order_and_briefing_badge() -> None:
    from types import SimpleNamespace

    from rich.console import Console

    from dokkan_scouter.ai.combat.rotations import evaluate_rotation_pair
    from dokkan_scouter.ui.team_presentation import render_team_presentation

    ssbe = DokkanCard(
        id=1030571,
        name="Super Saiyan God SS Evolved Vegeta",
        rarity=5,
        element=13,
        passive_skill=(
            "*Activates the Entrance Animation when there is another "
            '"Universe Survival Saga" Category ally on the team upon the character\'s entry*\n'
            "- {passiveImg:once}ATK 60% and damage reduction rate 30% for 6 turns\n"
            "*Basic effect(s)*\n"
            "- ATK & DEF 200%\n"
            "*For every attack performed*\n"
            "- Damage reduction rate 7% within the turn\n"
            "*After the character performs 6 or more Super Attacks in battle*\n"
            "- {passiveImg:forever}Damage reduction rate 30%\n"
        ),
    )
    assert ssbe.defense_profile.pre_hit_dr == 30
    assert ssbe.defense_profile.has_post_attack_dr is True
    assert ssbe.defense_profile.post_attack_dr_percent == 60

    teq_ui = DokkanCard(
        id=1029051,
        name="Goku (Ultra Instinct -Sign-)",
        rarity=5,
        element=11,
        passive_skill=(
            "*Basic effect(s)*\n"
            "- Great chance of evading enemy's attack\n"
            "- Damage reduction rate 15%\n"
            "*For every attack evaded*\n"
            "- DEF 30%\n"
        ),
    )
    stage = BossStage(
        stage_id=17380123,
        event_id=1738,
        stage_name="SMB USS Stage 4",
        event_name="Supreme Magnificent Battle",
        phases=[
            BossPhase(
                phase_index=1,
                element=14,
                atk=770_000,
                estimated_sa_damage=2_464_000,
                cancels_dodge=False,
            ),
            BossPhase(
                phase_index=2,
                element=10,
                atk=900_000,
                estimated_sa_damage=2_880_000,
                cancels_dodge=True,
            ),
        ],
    )
    rot = evaluate_rotation_pair(ssbe, teq_ui, boss_stage=stage)
    assert rot.slot1.id == 1029051
    assert rot.slot2.id == 1030571

    rec = SimpleNamespace(
        leader=ssbe,
        all_cards=[ssbe, teq_ui],
        sub_units=[teq_ui],
        rotation_a=rot,
        rotation_b=rot,
        floaters=[ssbe],
        friend_leader=ssbe,
        boss_stage=stage,
        tactical_summary="",
        ai_reasoning="",
        tactical_analysis="",
        leader_skill_coverage_pct=220.0,
        avg_links_per_rotation=3.0,
        synergy_score=0.0,
    )
    console = Console(record=True, width=160)
    with patch(
        "dokkan_scouter.ai.combat.stats_engine.compute_defense_profile",
        side_effect=RuntimeError("isolated"),
    ):
        render_team_presentation(rec, console=console)
    out = console.export_text()
    assert "DR 30% (60% post-SA)" in out


def test_str_lr_ssbe_vegeta_1030571_parses_30_pct_pre_hit_and_permanent_dr() -> None:
    ssbe = DokkanCard(
        id=1030571,
        name="Super Saiyan God SS Evolved Vegeta",
        rarity=5,
        element=13,
        category_ids=[6],
        leader_spec=LeaderSkillSpec(main_category_ids=[6], base_boost_pct=220),
        passive_skill=(
            "*Activates the Entrance Animation when there is another "
            '"Universe Survival Saga" Category ally on the team upon the character\'s entry*\n'
            "- {passiveImg:once}ATK 60% and damage reduction rate 30% for 6 turns\n"
            "*Basic effect(s)*\n"
            "- ATK & DEF 200%\n"
            "*After the character performs 6 or more Super Attacks in battle*\n"
            "- {passiveImg:forever}Damage reduction rate 30%\n"
        ),
        super_attack="Raises ATK & DEF for 1 turn",
    )
    mech = parse_defense_mechanics(ssbe)
    assert mech["pre_hit_dr"] == 30
    assert mech["permanent_dr"] == 30
    assert mech["is_once_only_dr"] is False
    assert mech["dr_turns_limit"] == 6

    stage_2_phase = BossStage(
        stage_id=17380123,
        event_id=1738,
        stage_name="SMB USS Stage 4",
        event_name="Supreme Magnificent Battle",
        phases=[
            BossPhase(phase_index=1, element=12, atk=1_100_000, estimated_sa_damage=3_360_000),
            BossPhase(phase_index=2, element=10, atk=1_200_000, estimated_sa_damage=3_600_000),
        ],
    )
    ev = DokkanConstraintSolver().evaluate_card(ssbe, ssbe, stage_2_phase)
    assert ev.estimated_damage_taken is not None
    assert ev.estimated_damage_taken < 3_100_000


def test_conditional_guard_and_dr_not_unconditional() -> None:
    """Guard/DR under ally/HP/chance blocks must not set is_guard_unconditional or permanent pre_hit_dr."""
    piccolo_like = DokkanCard(
        id=99601,
        name="Piccolo Conditional",
        rarity=4,
        element=11,
        passive_skill=(
            "*Basic effect(s)*\n- DEF 200%\n"
            '*When there is another "Universe Survival Saga" Category ally attacking in the same turn*\n'
            "- Reduces damage received by 70%\n"
            "*When HP is 50% or more*\n"
            "- High chance of guarding all attacks\n"
        ),
    )
    prof = piccolo_like.defense_profile
    assert prof.is_guard_unconditional is False
    assert prof.pre_hit_guard is False
    assert prof.pre_hit_dr == 0


def test_no_false_natural_guard_tank_and_post_sa_dr_survives_cancels_dodge() -> None:
    from tests.harness.fake_dokkandb import FakeDokkanDBClient

    from dokkan_scouter.ai.combat.stats_engine import (
        clear_profile_mem_cache,
        register_shared_stats_client,
    )

    cell = DokkanCard(
        id=998001,
        name="Cell Test",
        rarity=4,
        element=13,  # STR vs PHY boss
        category_ids=[91],
        leader_spec=LeaderSkillSpec(main_category_ids=[91], base_boost_pct=200),
        passive_skill="*Basic effect(s)*\n- Guards all attacks",
    )
    caulifla = DokkanCard(
        id=998002,
        name="Caulifla Test",
        rarity=5,
        element=14,
        category_ids=[91],
        passive_skill="*Basic effect(s)*\n- Great chance of evading enemy's attack",
    )
    mui = DokkanCard(
        id=998003,
        name="MUI Test",
        rarity=5,
        element=10,
        category_ids=[91],
        passive_skill="*Basic effect(s)*\n- Great chance of evading enemy's attack",
    )
    boss = BossStage(
        stage_id=17380143,
        event_id=1738,
        event_name="Serious Battle",
        stage_name="Stage 14",
        phases=[
            BossPhase(
                phase_index=1,
                element=24,
                element_name="Extreme PHY",
                atk=920_000,
                estimated_sa_damage=2_940_000,
                cancels_dodge=True,
            )
        ],
    )

    class _StructuredCancelDodgeClient(FakeDokkanDBClient):
        _CARDS: ClassVar[dict[int, dict[str, Any]]] = {
            998001: {"id": 998001, "rarity": 4, "element": 13},
            998002: {"id": 998002, "rarity": 5, "element": 14},
            998003: {"id": 998003, "rarity": 5, "element": 10},
        }
        _STATS: ClassVar[dict[int, dict[str, Any]]] = {
            998001: {"card_id": 998001, "def_max": 8200},
            998002: {"card_id": 998002, "def_max": 8000},
            998003: {"card_id": 998003, "def_max": 8000},
        }
        _PASSIVES: ClassVar[dict[int, dict[str, Any]]] = {
            998001: {
                "variants": [
                    {
                        "rows": [
                            {
                                "exec_timing_type": 1,
                                "calc_option": 2,
                                "efficacy_type": 3,
                                "eff_value1": 250,
                                "eff_value2": 250,
                                "causality_rows": [],
                            },
                            {
                                "exec_timing_type": 1,
                                "calc_option": 2,
                                "efficacy_type": 13,
                                "eff_value1": 80,
                                "causality_rows": [],
                            },
                        ]
                    }
                ]
            },
            998002: {
                "variants": [
                    {
                        "rows": [
                            {
                                "exec_timing_type": 1,
                                "calc_option": 2,
                                "efficacy_type": 3,
                                "eff_value1": 195,
                                "eff_value2": 195,
                                "causality_rows": [],
                            },
                            {
                                "exec_timing_type": 1,
                                "calc_option": 2,
                                "efficacy_type": 13,
                                "eff_value1": 80,
                                "causality_rows": [],
                            },
                            {
                                "exec_timing_type": 1,
                                "calc_option": 2,
                                "efficacy_type": 91,
                                "eff_value1": 100,
                                "causality_rows": [],
                            },
                            {
                                "exec_timing_type": 4,
                                "calc_option": 2,
                                "efficacy_type": 2,
                                "eff_value1": 120,
                                "causality_rows": [],
                            },
                            {
                                "exec_timing_type": 4,
                                "calc_option": 2,
                                "efficacy_type": 13,
                                "eff_value1": 60,
                                "causality_rows": [],
                            },
                        ]
                    }
                ]
            },
            998003: {
                "variants": [
                    {
                        "rows": [
                            {
                                "exec_timing_type": 1,
                                "calc_option": 2,
                                "efficacy_type": 3,
                                "eff_value1": 230,
                                "eff_value2": 230,
                                "causality_rows": [],
                            },
                            {
                                "exec_timing_type": 1,
                                "calc_option": 2,
                                "efficacy_type": 91,
                                "eff_value1": 77,
                                "causality_rows": [],
                            },
                        ]
                    }
                ]
            },
        }

        def get_card(
            self,
            card_id: int,
            region: str = "glb",
            force_refresh: bool = False,
            cache_only: bool = False,
        ) -> dict[str, Any] | None:
            if card_id in self._CARDS:
                return dict(self._CARDS[card_id])
            return super().get_card(
                card_id, region=region, force_refresh=force_refresh, cache_only=cache_only
            )

        def get_card_stats_with_hp(
            self,
            card_id: int,
            region: str = "glb",
            force_refresh: bool = False,
            cache_only: bool = False,
        ) -> dict[str, Any] | None:
            _ = (region, force_refresh, cache_only)
            return self._STATS.get(card_id)

        def get_card_calculator_passive(
            self,
            card_id: int,
            region: str = "glb",
            force_refresh: bool = False,
            cache_only: bool = False,
        ) -> dict[str, Any] | None:
            _ = (region, force_refresh, cache_only)
            return self._PASSIVES.get(card_id)

    subs = [
        DokkanCard(
            id=998100 + i,
            name=f"Category Sub {i}",
            rarity=5,
            element=12,
            category_ids=[91],
            passive_skill="*Basic effect(s)*\n- ATK & DEF 100%\n",
        )
        for i in range(4)
    ]
    fake_client = _StructuredCancelDodgeClient()
    clear_profile_mem_cache()
    register_shared_stats_client(fake_client)
    try:
        solver = DokkanConstraintSolver(dokkandb=fake_client)
        ev_cell = solver.evaluate_card(cell, cell, boss)
        ev_caulifla = solver.evaluate_card(caulifla, cell, boss)
        ev_mui = solver.evaluate_card(mui, cell, boss)
        res = solver.solve([cell, caulifla, mui, *subs], boss_stage=boss)
    finally:
        register_shared_stats_client(None)
        clear_profile_mem_cache()

    assert "Natural Guard Tank" not in ev_cell.defensive_tier
    assert ev_caulifla.score > ev_mui.score
    assert ev_caulifla.score > ev_cell.score
    assert any(c.id == caulifla.id for c in res.team_cards)


def test_temp_entrance_dr_guard_does_not_leak_and_caches_non_empty() -> None:

    from dokkan_scouter.ai.combat import stats_engine

    stats_engine.clear_profile_mem_cache()
    fake_rows = [
        {
            "exec_timing_type": 1,
            "calc_option": 2,
            "efficacy_type": 13,
            "eff_value1": 50,
            "turn": 5,
            "is_once": 1,
            "causality_rows": [{"causality_type": 34}],
        },
        {
            "exec_timing_type": 1,
            "calc_option": 0,
            "efficacy_type": 78,
            "eff_value1": 1,
            "turn": 5,
            "is_once": 1,
            "causality_rows": [{"causality_type": 34}],
        },
    ]

    class _FakeClient:
        def get_card(self, card_id: int, **_kwargs: Any) -> dict[str, Any]:
            return {"id": card_id, "rarity": 5, "element": 13}

        def get_card_stats_with_hp(self, card_id: int, **_kwargs: Any) -> dict[str, Any]:
            return {"card_id": card_id, "def_max": 10000}

        def get_card_calculator_passive(self, *_args: Any, **_kwargs: Any) -> dict[str, Any]:
            return {"variants": [{"rows": fake_rows}]}

        def get_link_skills_lv10(self, *_args: Any, **_kwargs: Any) -> dict[int, Any]:
            return {}

    prof = stats_engine.compute_defense_profile(999102, lead_pct=200.0, client=_FakeClient())  # type: ignore[arg-type]
    assert prof.pre_hit_dr == 0.0
    assert prof.pre_hit_guard is False
    assert prof.temp_pre_hit_dr == 50.0
    assert prof.temp_pre_hit_guard is True
    assert prof.temp_dr_turns == 5
    assert prof.temp_guard_turns == 5
