"""Regression tests for boss gimmicks, enemy-conditional DR, coercion, dodge cancellation, and orb conditionals."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from dokkan_scouter.ai.combat.rotations import optimize_rotations_for_team
from dokkan_scouter.ai.models.boss_models import (
    BossEnemy,
    BossPhase,
    BossStage,
)
from dokkan_scouter.ai.models.card_models import DokkanCard
from dokkan_scouter.ai.models.skill_models import LeaderSkillSpec
from dokkan_scouter.ai.parsers.passive_parser import (
    parse_defense_mechanics,
)
from dokkan_scouter.ai.solver.engine import DokkanConstraintSolver
from dokkan_scouter.core.catalogs.syncer import parse_passive_tags


class TestSlot1EndgameAndPhase1Regressions:
    """Fix 4 regressions: no team-conditional bypass on cancels_dodge / >=1.8M SA, plus Phase 1 guard."""

    def test_team_conditional_does_not_bypass_endgame_slot1_or_cancels_dodge(self) -> None:
        endgame_ui = BossStage(
            stage_id=20103,
            event_id=203,
            stage_name="SMB UI & Evo Vegeta",
            event_name="Supreme Magnificent Battle",
            phases=[
                BossPhase(phase_index=1, element=12, atk=500_000),
                BossPhase(phase_index=2, element=10, atk=750_000),
                BossPhase(
                    phase_index=3,
                    element=11,
                    atk=1_250_000,
                    cancels_dodge=True,
                    locks_slots=True,
                ),
            ],
        )
        naked_60_dodge_card = DokkanCard(
            id=1032921,
            name="UI + SSBE",
            element=14,
            rarity=5,
            passive_skill=(
                "*Basic effect(s)*\n"
                "- Great chance of evading enemy's attack\n"
                "*Before receiving an attack within the turn*\n"
                "- Damage reduction rate 60%"
            ),
        )
        allies = [DokkanCard(id=10 + i, name=f"Ally {i}", element=10 + i) for i in range(5)]

        solver = DokkanConstraintSolver()
        # With 60% naked DR (< 75%), no guard, and cancels_dodge, must NOT bypass to Slot 1 viable
        assert solver.is_slot1_viable(naked_60_dodge_card, endgame_ui, team=allies) is False

    def test_phase1_type_disadvantage_mitigated_by_intro_guard(self) -> None:
        stage = BossStage(
            stage_id=20103,
            event_id=203,
            stage_name="SMB UI & Evo Vegeta",
            event_name="Supreme Magnificent Battle",
            phases=[
                BossPhase(phase_index=1, element=12, atk=500_000),  # INT beats TEQ
                BossPhase(phase_index=2, element=10, atk=750_000),
                BossPhase(phase_index=3, element=11, atk=1_250_000, cancels_dodge=True),
            ],
        )
        teq_intro_guard = DokkanCard(
            id=1032261,
            name="SSJ4 Goku Mini TEQ",
            element=11,
            passive_skill=(
                "*Activates the Entrance Animation*\n"
                "- Guards all attacks for 5 turns\n"
                "*Basic effect(s)*\n"
                "- Damage reduction rate 44%"
            ),
        )
        solver = DokkanConstraintSolver()
        _delta, counters, penalties = solver.evaluate_boss_gimmicks(teq_intro_guard, stage)
        assert not any("Type Disadvantage in Phase 1" in p for p in penalties)
        assert any("Phase 1 mitigated" in c for c in counters)
        assert any("Guard Expiration" in p for p in penalties)


_BOSS_FIXTURE_PATH = Path(__file__).resolve().parents[2] / "fixtures" / "boss_stages_fixture.json"


class TestEnemyConditionalDrRestorationRegressions:
    """Regressions ensuring enemy-conditional DR applies when boss matches without leaking elsewhere."""

    @staticmethod
    def _build_teq_god_goku() -> DokkanCard:
        return DokkanCard(
            id=1016031,
            name="Super Saiyan God Goku",
            rarity=4,
            element=11,
            card_class="Super",
            category_ids=[17, 29],
            categories=["Pure Saiyans", "Movie Heroes"],
            passive_skill=(
                "*Basic effect(s)*\n"
                "- Ki +3\n"
                "- ATK & DEF 150%\n"
                "- Randomly changes Ki Spheres of a certain Type to Rainbow Ki Spheres\n"
                '*When there is a "Movie Bosses" or "Pure Saiyans" Category enemy*\n'
                "- Damage reduction rate 77%\n"
            ),
            super_attack="Raises ATK & DEF for 1 turn",
        )

    def test_teq_god_goku_gets_77_dr_against_matching_bosses_and_zero_against_zamasu(
        self,
    ) -> None:
        from dokkan_scouter.core.catalogs.boss_catalog import get_boss_stage

        god_goku = self._build_teq_god_goku()
        leader = DokkanCard(
            id=1032881,
            name="SSJ4 Duo",
            rarity=5,
            element=12,
            category_ids=[17],
            leader_spec=LeaderSkillSpec(main_category_ids=[17], base_boost_pct=200),
        )
        solver = DokkanConstraintSolver()

        rz_broly = get_boss_stage("10101", file_path=_BOSS_FIXTURE_PATH)
        smb_evo_ui = get_boss_stage("20103", file_path=_BOSS_FIXTURE_PATH)
        rz_zamasu = get_boss_stage("10103", file_path=_BOSS_FIXTURE_PATH)

        ev_broly = solver.evaluate_card(god_goku, leader, rz_broly)
        ev_evo_ui = solver.evaluate_card(god_goku, leader, smb_evo_ui)
        ev_zamasu = solver.evaluate_card(god_goku, leader, rz_zamasu)

        assert "77% DR" in ev_broly.defensive_tier
        assert ev_broly.estimated_damage_taken is not None
        # Multi-phase worst-case catches Phase 3 Extreme STR (Type Neutral, 1.125M SA) with realistic 150% TUR DEF
        assert ev_broly.worst_phase_index == 3
        assert ev_broly.estimated_damage_taken < 250_000
        assert "77% DR" in ev_evo_ui.defensive_tier
        assert not any("Lethal Normal Attack Vulnerability" in p for p in ev_evo_ui.penalty_points)

        assert "77% DR" not in ev_zamasu.defensive_tier
        assert any("Conditional Defense Inactive" in p for p in ev_zamasu.penalty_points)
        assert ev_zamasu.estimated_damage_taken is not None
        assert ev_zamasu.estimated_damage_taken > 1_000_000

    def test_ui_ssbe_remains_0_pre_hit_dr_with_conditional_dr_restored(self) -> None:

        from dokkan_scouter.core.catalogs.boss_catalog import get_boss_stage

        ui_ssbe = DokkanCard(
            id=1032921,
            name="Goku (UI -Sign-) + SSBE Vegeta",
            rarity=5,
            element=14,
            category_ids=[17],
            passive_skill=(
                "*Basic effect(s)*\n"
                "- ATK & DEF 300%\n"
                "- Great chance of evading enemy's attack\n"
                "*Before receiving an attack within the turn*\n"
                "- Damage reduction rate 60%\n"
            ),
        )
        leader = DokkanCard(
            id=1032881,
            name="SSJ4 Duo",
            rarity=5,
            element=12,
            category_ids=[17],
            leader_spec=LeaderSkillSpec(main_category_ids=[17], base_boost_pct=200),
        )
        rz_broly = get_boss_stage("10101", file_path=_BOSS_FIXTURE_PATH)

        from tests.harness.fake_dokkandb import FakeDokkanDBClient

        from dokkan_scouter.ai.combat.stats_engine import (
            clear_profile_mem_cache,
            register_shared_stats_client,
        )

        class _ConditionalDRFakeClient(FakeDokkanDBClient):
            def get_card(
                self,
                card_id: int,
                region: str = "glb",
                force_refresh: bool = False,
                cache_only: bool = False,
            ) -> dict[str, Any] | None:
                if card_id == 1032921:
                    return {
                        "id": 1032921,
                        "rarity": 5,
                        "element": 14,
                        "passive_skill_description": ui_ssbe.passive_skill,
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
                if card_id == 1032921:
                    return {"card_id": 1032921, "def_max": 10081}
                return None

            def get_card_calculator_passive(
                self,
                card_id: int,
                region: str = "glb",
                force_refresh: bool = False,
                cache_only: bool = False,
            ) -> dict[str, Any] | None:
                _ = (region, force_refresh, cache_only)
                if card_id == 1032921:
                    return {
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
                                        "efficacy_type": 91,
                                        "eff_value1": 70,
                                        "causality_rows": [],
                                    },
                                    {
                                        "exec_timing_type": 1,
                                        "calc_option": 2,
                                        "efficacy_type": 13,
                                        "eff_value1": 40,
                                        "causality_rows": [{"causality_type": 40}],
                                    },
                                ]
                            }
                        ]
                    }
                return None

        subs = [
            DokkanCard(
                id=990500 + i,
                name=f"Pure Saiyan Sub {i}",
                rarity=5,
                element=10 + (i % 5),
                category_ids=[17],
                passive_skill="*Basic effect(s)*\n- ATK & DEF 150%\n",
            )
            for i in range(4)
        ]
        fake_client = _ConditionalDRFakeClient()
        clear_profile_mem_cache()
        register_shared_stats_client(fake_client)
        try:
            solver = DokkanConstraintSolver(dokkandb=fake_client)
            ev = solver.evaluate_card(ui_ssbe, leader, rz_broly)
            res = solver.solve([leader, ui_ssbe, *subs], boss_stage=rz_broly)
        finally:
            register_shared_stats_client(None)
            clear_profile_mem_cache()

        assert ui_ssbe.permanent_damage_reduction_percent == 0
        assert ui_ssbe.pre_hit_dr_percent == 0
        assert "60% DR" not in ev.defensive_tier
        assert res.leader.id == leader.id
        ui_eval = res.sub_evaluations.get(ui_ssbe.id)
        assert ui_eval is not None
        assert "60% DR" not in ui_eval.defensive_tier


class TestBeastPassiveAndCoercionRegressions:
    """Regressions for TEQ Beast Gohan (1034341) parsing and Coercion (locks_slots) rotation safety."""

    def test_teq_beast_gohan_1034341_parses_permanent_pre_hit_dr_and_guard_cleanly(self) -> None:
        beast_passive = (
            "*Basic effect(s)*\n"
            "- Ki +7 and ATK & DEF 350%\n"
            "- Damage reduction rate 58%\n"
            "- Guards all attacks\n"
            "*When activating the Active Skill or when attacking with 18 or more Ki*\n"
            "- ATK & DEF 350%\n"
            "- Attacks are effective against all Types\n"
            "- Launches an additional Super Attack\n"
        )
        beast = DokkanCard(
            id=1034341,
            name="Gohan (Beast)",
            rarity=5,
            element=11,
            passive_skill=beast_passive,
            super_attack="Raises ATK for 4 turns | Raises ATK & DEF by 58% for 1 turn",
        )
        mech = parse_defense_mechanics(beast)
        tags = parse_passive_tags(beast_passive)

        assert mech["permanent_dr"] == 58
        assert mech["pre_hit_dr"] == 58
        assert mech["is_dr_permanent"] is True
        assert mech["dr_turns_limit"] is None
        assert mech["has_guard"] is True
        assert mech["pre_hit_guard"] is True
        assert mech["is_guard_permanent"] is True
        assert mech["is_guard_unconditional"] is True
        assert mech["guard_turns_limit"] is None
        assert tags.pre_hit_dr_percent == 58
        assert tags.permanent_dr_percent == 58
        assert beast.permanent_damage_reduction_percent == 58
        assert beast.is_dr_permanent is True
        assert beast.is_guard_permanent is True

    def test_coercion_penalizes_timed_or_brittle_unit_and_floats_out_of_main_rotations(
        self,
    ) -> None:
        broly_enemy = [
            BossEnemy(
                card_id=9628021,
                name="Super Saiyan Broly",
                card_class="Extreme",
                categories=["Movie Bosses", "Pure Saiyans"],
            )
        ]
        stage76_like = BossStage(
            stage_id=17370765,
            event_id=1737,
            stage_name="Stage 76: Broly",
            event_name="Red Zone",
            phases=[
                BossPhase(
                    phase_index=1,
                    element=21,
                    atk=900_000,
                    estimated_sa_damage=3_150_000,
                    bosses=broly_enemy,
                ),
                BossPhase(
                    phase_index=2,
                    element=24,
                    atk=1_050_000,
                    estimated_sa_damage=3_675_000,
                    locks_slots=True,
                    bosses=broly_enemy,
                ),
                BossPhase(
                    phase_index=3,
                    element=20,
                    atk=1_250_000,
                    estimated_sa_damage=4_375_000,
                    bosses=broly_enemy,
                ),
                BossPhase(
                    phase_index=4,
                    element=22,
                    atk=1_200_000,
                    estimated_sa_damage=4_200_000,
                    cancels_dodge=True,
                    bosses=broly_enemy,
                ),
            ],
        )

        saiyan_links = [
            "Super Saiyan",
            "Prepared for Battle",
            "Fused Fighter",
            "Kamehameha",
            "Fierce Battle",
            "Legendary Power",
        ]
        leader = DokkanCard(
            id=1032881,
            name="SSJ4 Vegeta + SSJ4 Goku",
            rarity=5,
            element=12,
            links=saiyan_links,
            passive_skill="*Basic effect(s)*\n- Guards all attacks\n- Damage reduction rate 50%\n",
            super_attack="Raises ATK & DEF",
            leader_spec=LeaderSkillSpec(main_category_ids=[1], base_boost_pct=200),
        )
        friend = DokkanCard(
            id=1032881,
            name="SSJ4 Vegeta + SSJ4 Goku",
            rarity=5,
            element=12,
            links=saiyan_links,
            passive_skill=leader.passive_skill,
            super_attack=leader.super_attack,
            is_friend_leader=True,
        )
        beast = DokkanCard(
            id=1034341,
            name="Gohan (Beast)",
            rarity=5,
            element=11,
            links=["Prepared for Battle", "Shocking Speed", "Fierce Battle", "Legendary Power"],
            passive_skill="*Basic effect(s)*\n- Damage reduction rate 58%\n- Guards all attacks\n",
            super_attack="Raises ATK & DEF by 58% for 1 turn",
        )
        frieza_gogeta = DokkanCard(
            id=1031721,
            name="Golden Frieza + Gogeta",
            rarity=5,
            element=21,
            links=[
                "Super Saiyan",
                "Fused Fighter",
                "Shocking Speed",
                "Fierce Battle",
                "Legendary Power",
            ],
            passive_skill=(
                "*Basic effect(s)*\n"
                "- Damage reduction rate 70%\n"
                "- Guards all attacks for 5 turn(s) from the character's entry turn\n"
            ),
            super_attack="Raises ATK & DEF for 1 turn",
        )
        ssg_goku = DokkanCard(
            id=1016031,
            name="Super Saiyan God Goku",
            rarity=4,
            element=11,
            links=["Prepared for Battle", "Super Saiyan", "Warrior Gods", "Fierce Battle"],
            passive_skill=(
                '*When there is a "Movie Bosses" or "Pure Saiyans" Category enemy*\n'
                "- Damage reduction rate 77%\n"
            ),
            super_attack="Seals Super Attack",
        )
        teq_gods = DokkanCard(
            id=1022381,
            name="SSG Goku & SSG Vegeta",
            rarity=5,
            element=11,
            links=saiyan_links,
            passive_skill=(
                "*For 1 turn from the character's entry turn*\n"
                "- {passiveImg:once}Damage reduction rate 77%\n"
                "*For 7 turn(s) from the character's entry turn*\n"
                "- {passiveImg:once}Guards all attacks\n"
            ),
            super_attack="Raises ATK & DEF",
        )
        filler = DokkanCard(
            id=1022191,
            name="Goku (Angel) & Vegeta (Angel)",
            rarity=5,
            element=11,
            links=["Super Saiyan", "Prepared for Battle", "Fierce Battle"],
            passive_skill="*Basic effect(s)*\n- Damage reduction rate 40%\n",
            super_attack="Raises ATK & DEF for 1 turn",
        )

        solver = DokkanConstraintSolver()
        assert solver.is_slot1_viable(teq_gods, stage76_like) is False
        assert solver.is_slot1_viable(ssg_goku, stage76_like) is True

        gods_gimmick_delta, _, gods_penalties = solver.evaluate_boss_gimmicks(
            teq_gods, stage76_like
        )
        assert gods_gimmick_delta <= -35.0
        assert any("Slot Lock Vulnerability" in p for p in gods_penalties)

        frieza_delta, _, frieza_penalties = solver.evaluate_boss_gimmicks(
            frieza_gogeta, stage76_like
        )
        assert frieza_delta > gods_gimmick_delta
        assert not any("Slot Lock Vulnerability" in p for p in frieza_penalties)

        rot_a, rot_b, floaters = optimize_rotations_for_team(
            [leader, friend, beast, frieza_gogeta, ssg_goku, teq_gods, filler],
            boss_stage=stage76_like,
        )
        main_ids = {rot_a.slot1.id, rot_a.slot2.id, rot_b.slot1.id, rot_b.slot2.id}
        floater_ids = {c.id for c in floaters}
        assert 1022381 not in main_ids
        assert 1022381 in floater_ids


def test_orb_conditional_unit_like_broly_trio_is_not_slot1_viable_against_lethal_sa() -> None:
    stage_a_like = BossStage(
        stage_id=17370805,
        event_id=1737,
        stage_name="Artificial Life Forms Edition Stage 1",
        event_name="Red Zone",
        phases=[
            BossPhase(phase_index=1, element=20, atk=1_000_000, estimated_sa_damage=3_500_000),
            BossPhase(phase_index=2, element=24, atk=1_100_000, estimated_sa_damage=3_850_000),
            BossPhase(phase_index=3, element=22, atk=2_000_000, estimated_sa_damage=7_000_000),
        ],
    )
    broly_trio = DokkanCard(
        id=1019001,
        name="Broly & Cheelai & Lemo",
        rarity=5,
        element=24,
        passive_skill=(
            "*Basic effect(s)*\n"
            "- Receives an additional Ki +2 per Ki Sphere obtained\n"
            "- High chance of evading enemy's attack\n"
            "*For every Ki Sphere obtained*\n"
            "- ATK & DEF 30%\n"
            "*7 or more Ki Spheres obtained*\n"
            "- Evades enemy's attack\n"
        ),
        super_attack="Greatly raises ATK & DEF for 1 turn",
    )
    ssj4_duo = DokkanCard(
        id=1032881,
        name="SSJ4 Vegeta + SSJ4 Goku",
        rarity=5,
        element=12,
        passive_skill=(
            "*Basic effect(s)*\n"
            "- Guards all attacks\n"
            "- Damage reduction rate 40%\n"
            "*3 or more Rainbow Ki Spheres obtained*\n"
            "- Damage reduction rate 25%\n"
        ),
        super_attack="Raises ATK & DEF",
    )

    solver = DokkanConstraintSolver()
    assert broly_trio.has_orb_conditional_defense is True
    assert solver.is_slot1_viable(broly_trio, stage_a_like) is False
    assert solver.is_slot1_viable(ssj4_duo, stage_a_like) is True


def test_cancels_dodge_monotonicity_dodge_unit_never_scores_worse_than_identical_no_dodge() -> None:
    leader = DokkanCard(
        id=99600,
        name="Test Leader",
        rarity=5,
        element=12,
        category_ids=[6],
        leader_spec=LeaderSkillSpec(main_category_ids=[6], base_boost_pct=220),
    )
    no_dodge_card = DokkanCard(
        id=99601,
        name="Base Unit",
        rarity=5,
        element=11,
        category_ids=[6],
        passive_skill="*Basic effect(s)*\n- ATK & DEF 200%\n- Damage reduction rate 30%\n",
        super_attack="Raises ATK & DEF for 1 turn",
    )
    with_dodge_card = DokkanCard(
        id=99602,
        name="Base Unit + 70% Dodge",
        rarity=5,
        element=11,
        category_ids=[6],
        passive_skill=(
            "*Basic effect(s)*\n"
            "- ATK & DEF 200%\n"
            "- Damage reduction rate 30%\n"
            "- Great chance of evading enemy's attack\n"
        ),
        super_attack="Raises ATK & DEF for 1 turn",
    )
    stage_no_dodge = BossStage(
        stage_id=17380123,
        event_id=1738,
        stage_name="SMB USS Stage 4",
        event_name="Supreme Magnificent Battle",
        phases=[
            BossPhase(
                phase_index=1,
                element=12,
                atk=1_100_000,
                estimated_sa_damage=3_360_000,
                cancels_dodge=True,
            )
        ],
    )
    solver = DokkanConstraintSolver()
    ev_no_dodge = solver.evaluate_card(no_dodge_card, leader, stage_no_dodge)
    ev_with_dodge = solver.evaluate_card(with_dodge_card, leader, stage_no_dodge)
    assert ev_with_dodge.score >= ev_no_dodge.score
