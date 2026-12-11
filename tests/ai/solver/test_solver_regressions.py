"""Targeted regression tests for EZA/SEZA parsing, Glorio multi-branch leader skills,
anchored dodge & ally-guard passive parsing, and Slot 1 endgame survival checks.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any, ClassVar
from unittest.mock import patch

from dokkan_scouter.ai.combat.card_heuristics import (
    evaluate_kit_power,
    get_effective_potential_percent,
    is_covered_by_leader,
)
from dokkan_scouter.ai.combat.rotations import optimize_rotations_for_team
from dokkan_scouter.ai.models.boss_models import (
    BossEnemy,
    BossPhase,
    BossStage,
)
from dokkan_scouter.ai.models.card_models import CardForm, DokkanCard
from dokkan_scouter.ai.models.skill_models import LeaderSkillSpec, PassiveTags
from dokkan_scouter.ai.parsers.dokkandb_parser import infer_eza_seza_flags
from dokkan_scouter.ai.parsers.passive_parser import (
    parse_defense_mechanics,
    parse_dodge_percentage_from_text,
)
from dokkan_scouter.ai.solver.engine import DokkanConstraintSolver
from dokkan_scouter.core.catalogs.syncer import parse_leader_spec, parse_passive_tags
from dokkan_scouter.integrations.dokkandb.client import DokkanDBClient


class TestEzaSezaAndEnrichmentRegressions:
    """Fix 1 regressions: step-based SEZA vs EZA distinction, super_attack enrichment, and baseline potential."""

    def test_pre_fields_do_not_misclassify_regular_eza_as_seza(self) -> None:
        reg_eza_ur = {
            "id": 1016031,
            "rarity": 4,
            "step": 7,
            "step_pre": 6,
            "eza_leader_skill": "Super TEQ Type Ki +3 and HP, ATK & DEF +130%",
            "eza_leader_skill_set_id_pre": 1016031,
            "eza_passive_skill_description": "*Basic effect(s)*\n- Damage reduction rate 77%",
            "eza_passive_skill_description_pre": "ATK & DEF 100%",
        }
        has_eza, has_seza = infer_eza_seza_flags(reg_eza_ur)
        assert has_eza is True
        assert has_seza is False

        real_seza_ur = {**reg_eza_ur, "id": 1003211, "step": 8, "step_pre": 7}
        has_eza_seza, has_seza_true = infer_eza_seza_flags(real_seza_ur)
        assert has_eza_seza is True
        assert has_seza_true is True

        reg_eza_lr = {
            "id": 1020001,
            "rarity": 5,
            "step": 3,
            "step_pre": 2,
            "eza_leader_skill": "Pure Saiyans +170%",
            "eza_leader_skill_set_id_pre": 1020001,
        }
        lr_eza, lr_seza = infer_eza_seza_flags(reg_eza_lr)
        assert lr_eza is True
        assert lr_seza is False

        real_seza_lr = {**reg_eza_lr, "step": 4, "step_pre": 3}
        lr_seza_eza, lr_seza_true = infer_eza_seza_flags(real_seza_lr)
        assert lr_seza_eza is True
        assert lr_seza_true is True

    def test_enrich_card_populates_super_attack(self) -> None:
        from dokkan_scouter.core.catalogs.syncer import enrich_card_data

        client = DokkanDBClient()
        sample_api_card = {
            "id": 1016031,
            "name": "Super Saiyan God Goku",
            "rarity": 4,
            "element": 11,
            "category_names": ["Pure Saiyans"],
            "category_ids": [17],
            "link_ids": [1],
            "eza_leader_skill": "Super TEQ +130%",
            "eza_passive_skill_description": "DR 77%",
            "special_descriptions": ["Causes supreme damage"],
            "special_descriptions_eza": ["Raises DEF for 1 turn and causes supreme damage"],
        }
        with (
            patch.object(client, "get_card", return_value=sample_api_card),
            patch.object(client, "get_links", return_value=[{"id": 1, "name": "Super Saiyan"}]),
        ):
            enriched = enrich_card_data(client, {"id": 1016031, "is_eza": True})
        assert enriched["super_attack"] == "Raises DEF for 1 turn and causes supreme damage"

    def test_effective_potential_baseline_on_ur_lr_zero(self) -> None:
        ur_zero = DokkanCard(id=99001, name="UR Zero Pot", rarity=4, potential_percent=0)
        lr_zero = DokkanCard(id=99002, name="LR Zero Pot", rarity=5, potential_percent=0)
        ur_79 = DokkanCard(id=99003, name="UR 79", rarity=4, potential_percent=79)
        sr_zero = DokkanCard(id=99004, name="SR Zero", rarity=3, potential_percent=0)
        assert get_effective_potential_percent(ur_zero) == 55
        assert get_effective_potential_percent(lr_zero) == 55
        assert get_effective_potential_percent(ur_79) == 79
        assert get_effective_potential_percent(sr_zero) == 0


class TestLeaderSpecAndSuicidalLeaderRegressions:
    """Fix 2 regressions: Glorio multi-branch excluded leader parsing & suicidal leader penalty."""

    def test_glorio_multi_branch_leader_excludes_demonic_power_from_extra(self) -> None:
        cats = [
            {"id": 93, "name": "Demonic Power"},
            {"id": 58, "name": "Battle of Wits"},
            {"id": 80, "name": "Accelerated Battle"},
            {"id": 25, "name": "Dragon Ball Seekers"},
        ]
        glorio_ls = (
            '"Demonic Power" Category \n'
            "Ki +3 and HP, ATK & DEF +200%; \n"
            '"Battle of Wits" or "Accelerated Battle" Category \n'
            "Ki +3 and HP, ATK & DEF +170%, \n"
            "plus an additional HP, ATK & DEF +30% \n"
            "for characters who also belong to \n"
            'the "Dragon Ball Seekers" Category \n'
            '("Demonic Power" Category characters excluded)'
        )
        spec = parse_leader_spec(glorio_ls, categories_catalog=cats)

        assert set(spec.main_category_ids) == {93, 58, 80}
        assert spec.extra_category_ids == [25]
        assert 93 not in spec.extra_category_ids
        assert spec.base_boost_pct + spec.extra_boost_pct == 200.0

        glorio = DokkanCard(id=1030641, name="Glorio", category_ids=[93, 25], leader_spec=spec)
        demonic_and_dbs = DokkanCard(id=101, name="Demon + DBS", category_ids=[93, 25])
        wits_only = DokkanCard(id=102, name="Wits Only", category_ids=[58])
        wits_and_dbs = DokkanCard(id=103, name="Wits + DBS", category_ids=[58, 25])

        assert is_covered_by_leader(demonic_and_dbs, glorio)[1] == 200.0
        assert is_covered_by_leader(wits_only, glorio)[1] == 170.0
        assert is_covered_by_leader(wits_and_dbs, glorio)[1] == 200.0

    def test_non_stat_leader_does_not_default_to_170(self) -> None:
        spec = parse_leader_spec(
            "Recovers 5555 HP per Ki Sphere of character's Type obtained",
            categories_catalog=[],
        )
        assert spec.base_boost_pct == 0
        assert spec.main_category_ids == []
        assert spec.sub_elements_classes == []

    def test_select_leader_penalizes_suicidal_leader(self) -> None:
        boss = BossStage(
            stage_id=10103,
            event_id=103,
            stage_name="Stage 4: Fusion Zamasu",
            event_name="Red Zone",
            phases=[
                BossPhase(phase_index=1, element=22, has_aoe=True, atk=550_000),
                BossPhase(phase_index=2, element=24, locks_slots=True, atk=900_000),
            ],
        )
        suicidal_lead = DokkanCard(
            id=1030641,
            name="Squishy Dodge Lead",
            element=14,
            category_ids=[93, 58],
            categories=["Demonic Power", "Battle of Wits"],
            passive_skill="Great chance of evading enemy's attack",
            leader_spec=LeaderSkillSpec(
                main_category_ids=[93],
                extra_category_ids=[93],
                base_boost_pct=170,
                extra_boost_pct=30,
            ),
        )
        tank_lead = DokkanCard(
            id=1034341,
            name="Tanky Guard Lead",
            element=11,
            category_ids=[93],
            categories=["Demonic Power"],
            passive_skill="Guards all attacks; reduces damage received by 60%",
            leader_spec=LeaderSkillSpec(
                main_category_ids=[93],
                extra_category_ids=[93],
                base_boost_pct=170,
                extra_boost_pct=30,
            ),
        )
        subs = [
            DokkanCard(
                id=7000 + i,
                name=f"Tank Sub {i}",
                element=10 + (i % 5),
                category_ids=[93],
                categories=["Demonic Power"],
                passive_skill="Guards all attacks; reduces damage received by 50%",
            )
            for i in range(1, 6)
        ]

        res = DokkanConstraintSolver().solve([suicidal_lead, tank_lead, *subs], boss_stage=boss)
        assert res.leader.id == 1034341


class TestPassiveParserHallucinationRegressions:
    """Fix 3 regressions: anchored dodge, Beerus & Whis HP conditional, and Saibaiman ally guard."""

    def test_anchored_dodge_ignores_great_chance_of_sa_and_crit(self) -> None:
        int_ssb_passive = (
            "*Activates the Entrance Animation upon the character's entry*\n"
            "- {passiveImg:once}Ki +3, ATK & DEF 150%, launches 2 additional attacks,\n"
            "each of which has a great chance of becoming a Super Attack,\n"
            "medium chance of performing a critical hit and high chance of\n"
            "evading enemy's attack for 3 turns\n"
            "*Basic effect(s)*\n"
            "- ATK & DEF 250%\n"
            "- Damage reduction rate 59%"
        )
        card_1024441 = DokkanCard(
            id=1024441,
            name="SSB Goku / SSB Vegeta",
            element=12,
            passive_skill=int_ssb_passive,
        )
        assert parse_dodge_percentage_from_text(int_ssb_passive) == 50
        assert card_1024441.dodge_chance_percent == 50
        assert card_1024441.damage_reduction_percent == 59
        assert parse_passive_tags(int_ssb_passive).dodge_chance_percent in (0, 50)

        beerus_whis_passive = (
            "*Basic effect(s)*\n"
            "- High chance of evading enemy's attack\n"
            "- Launches an additional attack that has a great chance of becoming a Super Attack\n"
            "- Guards all attacks\n"
            "*When attacking*\n"
            "- {passiveImg:once}Damage reduction rate 50% and chance of evading enemy's attack 20% for 4 turns\n"
            "*Whenever HP is 90% or more at the end of a turn*\n"
            "- {passiveImg:forever}Damage reduction rate 20% (up to 40%)"
        )
        bw = DokkanCard(
            id=1013771,
            name="Beerus & Whis",
            rarity=5,
            element=13,
            passive_skill=beerus_whis_passive,
        )
        mech_bw = parse_defense_mechanics(bw)
        assert bw.dodge_chance_percent == 50
        assert mech_bw["dodge_turns_limit"] == 4
        assert mech_bw["is_dodge_permanent"] is False
        assert bw.is_dodge_permanent is False
        assert mech_bw["permanent_dr"] == 0
        kit_bw, bd_bw = evaluate_kit_power(bw)
        assert "composite_god_tank_guard_dr" not in bd_bw
        assert kit_bw < 100.0

    def test_saibaiman_ally_guard_and_count_header_not_personal_god_tank(self) -> None:
        saibaiman_passive = (
            "*Basic effect(s)*\n"
            '- Chance of performing a critical hit 50% and guards all attacks for allies whose names include "Saibaiman"\n'
            "*When facing 3 or less enemies*\n"
            "- ATK & DEF 181%, chance of evading enemy's attack 70% "
            'and damage reduction rate 50% for "Saibaiman" when receiving an attack'
        )
        saibaiman = DokkanCard(
            id=1034391,
            name="Saibaiman",
            element=23,
            passive_skill=saibaiman_passive,
        )
        mech = parse_defense_mechanics(saibaiman)
        tags = parse_passive_tags(saibaiman_passive)
        assert mech["has_guard"] is False
        assert mech["is_guard_unconditional"] is False
        assert mech["enemy_conditional_categories"] == []
        assert tags.has_guard is False
        assert tags.enemy_conditional_categories == []
        kit, bd = evaluate_kit_power(saibaiman)
        assert "guard" not in bd
        assert "composite_god_tank_guard_dr" not in bd
        assert kit < 50.0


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


class TestDomainExchangeAndRotationRegressions:
    """Regressions for Domain-gated guard, Exchange/Before-receiving/build-up DR, and rotation priority."""

    def test_domain_guard_not_permanent_or_unconditional_on_1029441(self) -> None:
        int_broly_passive = (
            "*Basic effect(s)*\n"
            "- ATK & DEF 260%\n"
            "- Damage reduction rate 60%\n"
            '*When the Domain "Molten Lava of Natade Village" is active*\n'
            "- Guards all attacks\n"
            "- {passiveImg:forever}Attacks are effective against all Types if the character "
            "performs an attack when the Domain is active\n"
            "*After the character's or an ally's Revival Skill is activated*\n"
            "- DEF 60% when receiving an attack\n"
        )
        broly = DokkanCard(
            id=1029441,
            name="Legendary Super Saiyan Broly",
            rarity=5,
            element=22,
            passive_skill=int_broly_passive,
            super_attack="Massively raises ATK & DEF for 1 turn",
        )
        mech = parse_defense_mechanics(broly)
        tags = parse_passive_tags(int_broly_passive)

        assert mech["has_domain_only_guard"] is True
        assert mech["is_guard_unconditional"] is False
        assert mech["pre_hit_guard"] is False
        assert mech["is_guard_permanent"] is False
        assert tags.pre_hit_guard is False
        assert broly.permanent_damage_reduction_percent == 60

        endgame_stage = BossStage(
            stage_id=10101,
            event_id=101,
            stage_name="Stage 7: Broly",
            event_name="Red Zone",
            phases=[
                BossPhase(phase_index=1, element=22, atk=500_000),
                BossPhase(phase_index=2, element=21, atk=700_000),
                BossPhase(phase_index=3, element=20, atk=900_000, estimated_sa_damage=2_500_000),
            ],
        )
        leader = DokkanCard(id=1032881, name="SSJ4 Duo", rarity=5, element=12)
        solver = DokkanConstraintSolver()

        ev = solver.evaluate_card(broly, leader, endgame_stage)
        assert ev.guard_type != "passive_guard"
        assert "God Tank" not in ev.defensive_tier
        # Without active Domain guard, 60% naked DR (< 75%) is not endgame Slot 1 viable
        assert solver.is_slot1_viable(broly, endgame_stage) is False

    def test_reversible_exchange_before_receiving_and_buildup_dr_not_turn1_permanent(
        self,
    ) -> None:
        ui_passive = (
            "*Basic effect(s)*\n"
            "- ATK & DEF 300%\n"
            "- Great chance of evading enemy's attack\n"
            "*With a Ki Sphere obtained*\n"
            "- {passiveImg:once}Evades enemy's attack\n"
            "*Before receiving an attack within the turn*\n"
            "- Damage reduction rate 60%\n"
            '*When there is another "Realm of Gods" Category ally on the team*\n'
            "- Meets up with Super Saiyan God SS Evolved Vegeta and can perform Reversible Exchange\n"
        )
        ui_ssbe = DokkanCard(
            id=1032921,
            name="Goku (UI -Sign-) + SSBE Vegeta",
            rarity=5,
            element=14,
            passive_skill=ui_passive,
            super_attack=(
                "Greatly raises ATK & DEF for 3 turns and causes mega-colossal damage to enemy | "
                "Greatly raises ATK & DEF for 3 turns and causes ultimate damage to enemy; "
                "evades enemy's attack for 1 turn (including Super Attack)"
            ),
            active_skill_effect="Performs Reversible Exchange",
            base_form=CardForm(
                form_id=1032921,
                form_index=0,
                min_turn=1,
                # Simulate stale cached base tags to confirm passive_skill stays authoritative
                passive_tags=PassiveTags(permanent_dr_percent=60, dr_base_percent=60),
            ),
            transformations=[
                CardForm(
                    form_id=4032931,
                    form_index=1,
                    form_name="SSBE Vegeta + UI Goku",
                    min_turn=3,
                    passive_tags=PassiveTags(
                        has_guard=True, permanent_dr_percent=60, dr_base_percent=60
                    ),
                )
            ],
        )
        mech = parse_defense_mechanics(ui_ssbe)
        tags = parse_passive_tags(ui_passive)

        assert mech["permanent_dr"] == 0
        assert mech["pre_hit_dr"] == 0
        assert mech["is_dr_permanent"] is False
        assert mech["is_once_only_dr"] is True
        assert ui_ssbe.permanent_damage_reduction_percent == 0
        assert ui_ssbe.pre_hit_dr_percent == 0
        assert ui_ssbe.dodge_chance_percent == 70
        assert tags.pre_hit_dr_percent == 0
        assert tags.is_once_only_dr is True

        endgame_broly = BossStage(
            stage_id=10101,
            event_id=101,
            stage_name="Stage 7: Broly",
            event_name="Red Zone",
            phases=[
                BossPhase(phase_index=1, element=22, atk=500_000),
                BossPhase(phase_index=2, element=21, atk=700_000),
                BossPhase(phase_index=3, element=20, atk=900_000, estimated_sa_damage=2_500_000),
            ],
        )
        solver = DokkanConstraintSolver()
        assert solver.is_slot1_viable(ui_ssbe, endgame_broly) is False
        leader = DokkanCard(id=1032881, name="SSJ4 Duo", rarity=5, element=12)
        ev = solver.evaluate_card(ui_ssbe, leader, endgame_broly)
        assert ev.guard_type != "passive_guard"
        assert "God Tank" not in ev.defensive_tier
        assert "Heavy DR Tank" not in ev.defensive_tier

        buildup_passive = (
            "*Basic effect(s)*\n"
            "- ATK & DEF 200%\n"
            "*For every Super Attack performed*\n"
            "- Damage reduction rate 20% within the turn (up to 60%)\n"
            "*For every attack received*\n"
            "- {passiveImg:forever}Damage reduction rate 10% (up to 50%)\n"
        )
        buildup_card = DokkanCard(id=99010, name="Buildup Unit", passive_skill=buildup_passive)
        buildup_mech = parse_defense_mechanics(buildup_card)
        assert buildup_mech["permanent_dr"] == 0
        assert buildup_mech["pre_hit_dr"] == 0
        assert parse_passive_tags(buildup_passive).pre_hit_dr_percent == 0

    def test_rotation_optimizer_prefers_ssj4_gogeta_over_gotenks_with_ssj4_duo(self) -> None:
        links_duo = [
            "Super Saiyan",
            "Royal Lineage",
            "Saiyan Roar",
            "Shocking Speed",
            "GT",
            "Fierce Battle",
            "Legendary Power",
        ]
        ssj4_duo = DokkanCard(
            id=1032881,
            name="Super Saiyan 4 Vegeta + Super Saiyan 4 Goku",
            rarity=5,
            element=12,
            links=links_duo,
            passive_skill=(
                "*Basic effect(s)*\n"
                "- Guards all attacks\n"
                "- Damage reduction rate 40%\n"
                "*3 or more Rainbow Ki Spheres obtained*\n"
                "- Damage reduction rate 25%\n"
            ),
            super_attack="Raises ATK & DEF",
        )
        ssj4_duo_friend = DokkanCard(
            id=1032881,
            name="Super Saiyan 4 Vegeta + Super Saiyan 4 Goku",
            rarity=5,
            element=12,
            links=links_duo,
            passive_skill=ssj4_duo.passive_skill,
            super_attack=ssj4_duo.super_attack,
            is_friend_leader=True,
        )
        ssj4_gogeta = DokkanCard(
            id=1031471,
            name="Super Saiyan 4 Gogeta",
            rarity=5,
            element=10,
            links=[
                "Super Saiyan",
                "Kamehameha",
                "Saiyan Roar",
                "Shocking Speed",
                "GT",
                "Fierce Battle",
                "Legendary Power",
            ],
            passive_skill=(
                "*Basic effect(s)*\n"
                "- Receives an additional Ki +1 per Ki Sphere obtained\n"
                "- Guards all attacks\n"
                "- Damage reduction rate 50%\n"
                "*When receiving an attack*\n"
                "- DEF 200%\n"
            ),
            super_attack="Greatly raises ATK for 4 turns",
        )
        ssj3_gotenks = DokkanCard(
            id=1030021,
            name="Super Saiyan 3 Gotenks",
            rarity=5,
            element=11,
            links=[
                "Super Saiyan",
                "Over in a Flash",
                "Fused Fighter",
                "Fierce Battle",
                "Legendary Power",
            ],
            passive_skill=(
                "*Basic effect(s)*\n"
                "- Randomly changes Ki Spheres of a certain Type to Rainbow Ki Spheres\n"
                "- Receives an additional Ki +1 per Ki Sphere obtained\n"
                "*When receiving an attack*\n"
                "- DEF 77%\n"
                "*For 5 turn(s) from the character's entry turn*\n"
                "- Damage reduction rate 22%\n"
            ),
            super_attack="Greatly raises ATK & DEF for 1 turn",
        )
        int_broly = DokkanCard(
            id=1029441,
            name="Legendary Super Saiyan Broly",
            rarity=5,
            element=22,
            links=[
                "Prepared for Battle",
                "Shocking Speed",
                "Super Saiyan",
                "Fierce Battle",
                "Legendary Power",
            ],
            passive_skill="*Basic effect(s)*\n- Damage reduction rate 60%\n",
            super_attack="Massively raises ATK & DEF for 1 turn",
        )
        god_goku = DokkanCard(
            id=1016031,
            name="Super Saiyan God Goku",
            rarity=4,
            element=11,
            links=["Prepared for Battle", "Over in a Flash", "Fierce Battle"],
            passive_skill="*Basic effect(s)*\n- Damage reduction rate 77%\n",
            super_attack="Raises ATK & DEF for 1 turn",
        )
        gohan_teen = DokkanCard(
            id=1020091,
            name="Gohan (Teen)",
            rarity=4,
            element=11,
            links=["Fierce Battle", "Saiyan Lineage"],
            passive_skill="*Basic effect(s)*\n- Guards all attacks\n- Damage reduction rate 30%\n",
            super_attack="Greatly raises ATK & DEF",
        )

        assert ssj4_duo.has_orb_conditional_defense is True
        assert ssj4_gogeta.has_orb_conditional_defense is False
        assert ssj3_gotenks.has_orb_conditional_defense is False

        broly_stage = BossStage(
            stage_id=10101,
            event_id=101,
            stage_name="Stage 7: Broly",
            event_name="Red Zone",
            phases=[
                BossPhase(phase_index=1, element=22, atk=400_000),
                BossPhase(phase_index=2, element=21, atk=500_000),
                BossPhase(phase_index=3, element=20, atk=650_000, estimated_sa_damage=1_900_000),
            ],
        )

        team = [
            ssj4_duo,
            god_goku,
            int_broly,
            ssj4_gogeta,
            gohan_teen,
            ssj3_gotenks,
            ssj4_duo_friend,
        ]
        rot_a, rot_b, floaters = optimize_rotations_for_team(team, boss_stage=broly_stage)
        main_ids = {rot_a.slot1.id, rot_a.slot2.id, rot_b.slot1.id, rot_b.slot2.id}
        floater_ids = {c.id for c in floaters}

        # Two identical Leader + Friend copies must never stack in the same rotation
        assert rot_a.slot1.id != rot_a.slot2.id
        assert rot_b.slot1.id != rot_b.slot2.id
        assert 1031471 in main_ids
        assert 1030021 in floater_ids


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

    def test_dokkandb_stage_boss_info_detects_aoe_sa_and_high_diff_multiplier(
        self, tmp_path: Path
    ) -> None:
        from unittest.mock import MagicMock

        from dokkan_scouter.ai.models.boss_models import BossStage

        client = DokkanDBClient(cache_dir=str(tmp_path))
        raw_stage_stats = [
            {
                "id": 17370765,
                "name": "Ultimate Red Zone",
                "quest_name": "Pure Saiyans Edition Stage 6",
                "difficulty": 5,
                "enemy_info": {
                    "battles": [
                        {
                            "rounds": [
                                {
                                    "round_no": 1,
                                    "enemies": [
                                        {
                                            "card_id": 9116001,
                                            "hp": 25_000_000,
                                            "attack": 850_000,
                                            "defence": 100_000,
                                            "multi_atk_num": 8,
                                            "enemy_skill_ids": [19420],
                                        }
                                    ],
                                }
                            ]
                        }
                    ]
                },
            }
        ]
        summary_cards = [{"id": 9116001, "name": "Super Saiyan Broly", "element": 23}]
        full_card = {
            "id": 9116001,
            "category_names": ["Movie Bosses", "Pure Saiyans"],
            "category_ids": [16, 17],
            "special_descriptions": ["Causes immense damage to all enemies"],
        }
        skills = [
            {
                "id": 19420,
                "name": "Guaranteed Hit",
                "description": "Disables Evasion and attacks guaranteed to hit",
            }
        ]

        mock_resp = MagicMock()
        mock_resp.status_code = 200
        mock_resp.json.return_value = raw_stage_stats
        with (
            patch("requests.get", return_value=mock_resp),
            patch.object(client, "get_cards_by_ids", return_value=summary_cards),
            patch.object(client, "get_card", return_value=full_card),
            patch.object(client, "get_enemy_skills_by_ids", return_value=skills),
        ):
            info = client.get_stage_boss_info(1737, 17370765, force_refresh=True)

        assert info is not None
        stage = BossStage.from_dokkandb(info)
        phase = stage.phases[0]
        assert phase.estimated_sa_damage == int(850_000 * 3.5)
        assert phase.has_aoe is True
        assert phase.cancels_dodge is True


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


class TestModernGeneralizationRegressions:
    """Regressions for progressive multi-million SA penalties, monotonic leader selection,

    Coercion-free rotation prioritization (Gogeta over Buu Duo), and orb-conditional Slot 1 locks.
    """

    def test_progressive_sa_penalty_and_naked_guard_scaling_above_1m(self) -> None:
        leader = DokkanCard(
            id=99100,
            name="Test Leader",
            rarity=5,
            element=12,
            category_ids=[1],
            leader_spec=LeaderSkillSpec(main_category_ids=[1], base_boost_pct=220),
        )
        ultra_boss = BossStage(
            stage_id=17460015,
            event_id=1746,
            stage_name="Vs. Fighters of Universe 7",
            event_name="SMB USS",
            phases=[
                BossPhase(phase_index=1, element=12, atk=1_600_000, estimated_sa_damage=5_600_000),
                BossPhase(phase_index=2, element=11, atk=2_400_000, estimated_sa_damage=8_400_000),
                BossPhase(
                    phase_index=3,
                    element=14,
                    atk=6_650_000,
                    estimated_sa_damage=23_275_000,
                    cancels_dodge=True,
                ),
            ],
        )

        god_tank = DokkanCard(
            id=99101,
            name="God Tank 50DR",
            rarity=5,
            element=10,
            category_ids=[1],
            passive_skill="*Basic effect(s)*\n- Guards all attacks\n- Damage reduction rate 50%\n",
        )
        naked_guard = DokkanCard(
            id=99102,
            name="Naked Guard 0DR",
            rarity=5,
            element=13,
            category_ids=[1],
            passive_skill="*Basic effect(s)*\n- Guards all attacks\n",
        )
        unshielded = DokkanCard(
            id=99103,
            name="Fragile 0DR",
            rarity=5,
            element=14,
            category_ids=[1],
            passive_skill="*Basic effect(s)*\n- ATK & DEF 300%\n",
        )

        solver = DokkanConstraintSolver()
        ev_god = solver.evaluate_card(god_tank, leader, ultra_boss)
        ev_naked = solver.evaluate_card(naked_guard, leader, ultra_boss)
        ev_fragile = solver.evaluate_card(unshielded, leader, ultra_boss)

        assert ev_god.estimated_damage_taken is not None
        assert ev_naked.estimated_damage_taken is not None
        assert ev_fragile.estimated_damage_taken is not None
        assert (
            ev_god.estimated_damage_taken
            < ev_naked.estimated_damage_taken
            < ev_fragile.estimated_damage_taken
        )
        assert ev_god.score > ev_naked.score > ev_fragile.score
        assert ev_god.score - ev_naked.score >= 30.0
        assert any("Naked Guard Multi-Million Vulnerability" in p for p in ev_naked.penalty_points)
        assert any("Lethal SA Vulnerability" in p for p in ev_fragile.penalty_points)

    def test_select_leader_is_monotonic_on_self_ev_and_avoids_s1_false_inversion(self) -> None:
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

        lead_spec = LeaderSkillSpec(main_category_ids=[1], base_boost_pct=220)
        frieza_gogeta = DokkanCard(
            id=1031721,
            name="Golden Frieza + Gogeta",
            rarity=5,
            element=21,
            card_class="Extreme",
            category_ids=[1],
            leader_spec=lead_spec,
            passive_skill=(
                "*Basic effect(s)*\n"
                "- ATK & DEF 250%\n"
                "- Damage reduction rate 70%\n"
                "- Guards all attacks for 5 turn(s) from the character's entry turn\n"
            ),
        )
        ssj4_duo = DokkanCard(
            id=1032881,
            name="SSJ4 Vegeta + SSJ4 Goku",
            rarity=5,
            element=12,
            card_class="Super",
            category_ids=[1],
            leader_spec=lead_spec,
            passive_skill=(
                "*Basic effect(s)*\n"
                "- ATK & DEF 400%\n"
                "- Guards all attacks\n"
                "- Damage reduction rate 40%\n"
            ),
            super_attack="Raises ATK & DEF",
        )
        subs = [
            DokkanCard(
                id=99200 + i,
                name=f"Safe Sub {i}",
                rarity=5,
                element=14,
                card_class="Super",
                category_ids=[1],
                passive_skill="*Basic effect(s)*\n- Guards all attacks\n- Damage reduction rate 50%\n",
            )
            for i in range(6)
        ]

        solver = DokkanConstraintSolver()
        ev_frieza = solver.evaluate_card(frieza_gogeta, frieza_gogeta, stage_a_like)
        ev_ssj4 = solver.evaluate_card(ssj4_duo, ssj4_duo, stage_a_like)
        assert ev_ssj4.score > ev_frieza.score
        assert solver.is_slot1_viable(frieza_gogeta, stage_a_like) is False
        assert solver.is_slot1_viable(ssj4_duo, stage_a_like) is True

        res = solver.solve(candidate_pool=[frieza_gogeta, ssj4_duo, *subs], boss_stage=stage_a_like)
        assert res.leader.id == 1032881

    def test_rotation_optimizer_keeps_ssj4_gogeta_over_fragile_buu_duo_on_stage_b(self) -> None:
        stage_b_like = BossStage(
            stage_id=17460015,
            event_id=1746,
            stage_name="Vs. Fighters of Universe 7",
            event_name="SMB USS",
            phases=[
                BossPhase(phase_index=1, element=12, atk=1_600_000, estimated_sa_damage=5_600_000),
                BossPhase(phase_index=2, element=11, atk=2_400_000, estimated_sa_damage=8_400_000),
                BossPhase(
                    phase_index=3,
                    element=14,
                    atk=6_650_000,
                    estimated_sa_damage=23_275_000,
                    cancels_dodge=True,
                ),
            ],
        )

        lead_spec = LeaderSkillSpec(main_category_ids=[1], base_boost_pct=220)
        ssj4_duo = DokkanCard(
            id=1032881,
            name="SSJ4 Vegeta + SSJ4 Goku",
            rarity=5,
            element=12,
            category_ids=[1],
            links=[
                "Super Saiyan",
                "Royal Lineage",
                "Saiyan Roar",
                "Shocking Speed",
                "GT",
                "Fierce Battle",
                "Legendary Power",
            ],
            leader_spec=lead_spec,
            passive_skill="*Basic effect(s)*\n- Guards all attacks\n- Damage reduction rate 40%\n",
            super_attack="Raises ATK & DEF",
        )
        ssj4_duo_friend = DokkanCard(
            id=1032881,
            name="SSJ4 Vegeta + SSJ4 Goku",
            rarity=5,
            element=12,
            category_ids=[1],
            links=list(ssj4_duo.links),
            leader_spec=lead_spec,
            passive_skill=ssj4_duo.passive_skill,
            super_attack=ssj4_duo.super_attack,
            is_friend_leader=True,
        )
        ssj4_gogeta = DokkanCard(
            id=1031471,
            name="Super Saiyan 4 Gogeta",
            rarity=5,
            element=10,
            category_ids=[1],
            links=[
                "Super Saiyan",
                "Kamehameha",
                "Saiyan Roar",
                "Shocking Speed",
                "GT",
                "Fierce Battle",
                "Legendary Power",
            ],
            passive_skill="*Basic effect(s)*\n- Guards all attacks\n- Damage reduction rate 50%\n",
            super_attack="Raises ATK & DEF for 1 turn",
        )
        buu_duo = DokkanCard(
            id=1025731,
            name="SSJ3 Goku & SSJ2 Vegeta",
            rarity=5,
            element=14,
            category_ids=[1],
            links=["Experienced Fighters", "Golden Warrior", "Fierce Battle", "Legendary Power"],
            passive_skill=(
                "*Basic effect(s)*\n- ATK & DEF 300%\n*For every attack received*\n- DEF +20%\n"
            ),
            super_attack="Raises DEF",
        )
        broly = DokkanCard(
            id=1029441,
            name="Legendary Super Saiyan Broly",
            rarity=5,
            element=22,
            category_ids=[1],
            links=["Super Saiyan", "Shocking Speed", "Fierce Battle", "Legendary Power"],
            passive_skill="*Basic effect(s)*\n- Damage reduction rate 60%\n",
            super_attack="Raises ATK & DEF for 1 turn",
        )
        tank_partner = DokkanCard(
            id=1034341,
            name="Gohan (Beast)",
            rarity=5,
            element=11,
            category_ids=[1],
            links=["Shocking Speed", "Prepared for Battle", "Fierce Battle", "Legendary Power"],
            passive_skill="*Basic effect(s)*\n- Guards all attacks\n- Damage reduction rate 58%\n",
            super_attack="Raises ATK & DEF for 1 turn",
        )
        floater_unit = DokkanCard(
            id=1026611,
            name="Bulma (Youth)",
            rarity=5,
            element=13,
            category_ids=[1],
            links=["Fierce Battle", "Legendary Power"],
            passive_skill="*Basic effect(s)*\n- Guards all attacks\n",
            super_attack="Raises DEF for 1 turn",
        )

        rot_a, rot_b, floaters = optimize_rotations_for_team(
            [ssj4_duo, ssj4_gogeta, tank_partner, broly, floater_unit, buu_duo, ssj4_duo_friend],
            boss_stage=stage_b_like,
        )
        main_ids = {rot_a.slot1.id, rot_a.slot2.id, rot_b.slot1.id, rot_b.slot2.id}
        floater_ids = {c.id for c in floaters}
        assert 1031471 in main_ids
        assert 1025731 not in main_ids
        assert 1025731 in floater_ids

    def test_orb_conditional_unit_like_broly_trio_is_not_slot1_viable_against_lethal_sa(
        self,
    ) -> None:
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


class TestMultiPhaseWorstCaseAndSotDefRegressions:
    """Regressions for multi-phase worst-case damage evaluation and SOT DEF% passive scaling."""

    def test_multiphase_worst_case_catches_phase2_over_final_natural_guard(self) -> None:
        stage_a_like = BossStage(
            stage_id=17370805,
            event_id=1737,
            stage_name="Artificial Life Forms Edition Stage 1",
            event_name="Red Zone",
            phases=[
                BossPhase(
                    phase_index=1,
                    element=20,
                    atk=1_000_000,
                    estimated_sa_damage=3_500_000,
                    bosses=[
                        BossEnemy(
                            card_id=9205921, name="General Rilldo", element=20, card_class="Extreme"
                        )
                    ],
                ),
                BossPhase(
                    phase_index=2,
                    element=24,
                    atk=1_100_000,
                    estimated_sa_damage=3_850_000,
                    bosses=[
                        BossEnemy(
                            card_id=9305931,
                            name="Hyper Meta-Rilldo",
                            element=24,
                            card_class="Extreme",
                        )
                    ],
                ),
                BossPhase(
                    phase_index=3,
                    element=22,
                    atk=2_000_000,
                    estimated_sa_damage=7_000_000,
                    bosses=[
                        BossEnemy(
                            card_id=9005941, name="Meta-Rilldo", element=22, card_class="Extreme"
                        )
                    ],
                ),
            ],
        )
        leader = DokkanCard(
            id=1032881,
            name="SSJ4 Duo",
            rarity=5,
            element=12,
            category_ids=[1],
            leader_spec=LeaderSkillSpec(main_category_ids=[1], base_boost_pct=220),
        )
        great_saiyaman = DokkanCard(
            id=1009481,
            name="Great Saiyaman (SS2)",
            rarity=4,
            element=14,
            card_class="Super",
            is_eza=True,
            potential_percent=100,
            category_ids=[1],
            passive_skill=(
                "*Basic effect(s)*\n"
                "- ATK & DEF 180%\n"
                "*When there is an Extreme Class enemy*\n"
                "- ATK 180%\n"
                "- Damage reduction rate 30%\n"
            ),
            super_attack="Raises ATK & DEF for 1 turn",
        )

        # Also test INT Broly (Extreme INT, 60% DR) against an earlier Extreme PHY phase vs final TEQ advantage
        stage_phy_trap = BossStage(
            stage_id=99801,
            event_id=998,
            stage_name="PHY Trap",
            event_name="Red Zone",
            phases=[
                BossPhase(
                    phase_index=1,
                    element=20,
                    atk=1_000_000,
                    estimated_sa_damage=3_500_000,
                    bosses=[
                        BossEnemy(card_id=901, name="Boss AGL", element=20, card_class="Extreme")
                    ],
                ),
                BossPhase(
                    phase_index=2,
                    element=24,
                    atk=1_300_000,
                    estimated_sa_damage=4_500_000,
                    bosses=[
                        BossEnemy(card_id=902, name="Boss PHY", element=24, card_class="Extreme")
                    ],
                ),
                BossPhase(
                    phase_index=3,
                    element=21,
                    atk=1_300_000,
                    estimated_sa_damage=4_500_000,
                    bosses=[
                        BossEnemy(card_id=903, name="Boss TEQ", element=21, card_class="Extreme")
                    ],
                ),
            ],
        )
        int_broly = DokkanCard(
            id=1029441,
            name="Legendary Super Saiyan Broly",
            rarity=5,
            element=22,
            card_class="Extreme",
            potential_percent=79,
            category_ids=[1],
            passive_skill=(
                "*Activates the Entrance Animation upon the character's entry*\n"
                "- Extreme Class allies' DEF 40% for 4 turns\n"
                "*Basic effect(s)*\n"
                "- ATK & DEF 260%\n"
                "- Damage reduction rate 60%\n"
                "*When attacking*\n"
                "- ATK 100%\n"
                '*When the Domain "Molten Lava of Natade Village" is active*\n'
                "- Guards all attacks\n"
            ),
        )

        solver = DokkanConstraintSolver()
        ev_gs = solver.evaluate_card(great_saiyaman, leader, stage_a_like)
        assert ev_gs.worst_phase_index == 2
        assert ev_gs.estimated_damage_taken is not None
        assert ev_gs.estimated_damage_taken > 2_500_000
        assert ev_gs.guard_type != "natural_guard"
        assert "Natural Guard Tank" not in ev_gs.defensive_tier
        assert any("Lethal Normal Attack Vulnerability" in p for p in ev_gs.penalty_points)

        ev_broly_trap = solver.evaluate_card(int_broly, leader, stage_phy_trap)
        assert ev_broly_trap.worst_phase_index == 2
        assert ev_broly_trap.estimated_damage_taken is not None
        assert ev_broly_trap.estimated_damage_taken > 1_800_000
        assert "Natural Guard Tank" not in ev_broly_trap.defensive_tier
        assert ev_broly_trap.guard_type == "none"
        assert parse_defense_mechanics(int_broly)["has_domain_only_guard"] is True

    def test_sot_def_pct_and_est_sot_def_scale_realistically(self) -> None:
        from tests.harness.fake_dokkandb import FakeDokkanDBClient

        from dokkan_scouter.ai.combat.stats_engine import (
            clear_profile_mem_cache,
            register_shared_stats_client,
        )

        clear_profile_mem_cache()
        register_shared_stats_client(None)
        try:
            self._run_sot_def_pct_and_est_sot_def_scale_realistically()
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

    def _run_sot_def_pct_and_est_sot_def_scale_realistically(self) -> None:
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

    def test_cancels_dodge_monotonicity_dodge_unit_never_scores_worse_than_identical_no_dodge(
        self,
    ) -> None:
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

    def test_conditional_guard_without_pre_hit_or_unconditional_does_not_halve_damage(
        self,
    ) -> None:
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

    def test_naked_guard_low_def_receives_normal_penalty_while_guard_50dr_stays_safe(self) -> None:
        leader = DokkanCard(
            id=99800,
            name="Test Leader",
            rarity=5,
            element=12,
            category_ids=[6],
            leader_spec=LeaderSkillSpec(main_category_ids=[6], base_boost_pct=220),
        )
        naked_guard = DokkanCard(
            id=99801,
            name="Naked Guard Low DEF",
            rarity=4,
            element=13,
            category_ids=[6],
            passive_skill="*Basic effect(s)*\n- ATK & DEF 100%\n- Guards all attacks\n*For every attack received*\n- ATK & DEF 30%\n",
        )
        real_tank = DokkanCard(
            id=99802,
            name="Real Tank Guard 50DR",
            rarity=5,
            element=11,
            category_ids=[6],
            passive_skill="*Basic effect(s)*\n- ATK & DEF 300%\n- Guards all attacks\n- Damage reduction rate 50%\n",
        )
        stage = BossStage(
            stage_id=17380123,
            event_id=1738,
            stage_name="SMB USS Stage 4",
            event_name="Supreme Magnificent Battle",
            phases=[
                BossPhase(phase_index=1, element=14, atk=770_000, estimated_sa_damage=2_464_000),
            ],
        )
        solver = DokkanConstraintSolver()
        ev_naked = solver.evaluate_card(naked_guard, leader, stage)
        ev_tank = solver.evaluate_card(real_tank, leader, stage)
        assert ev_naked.worst_normal_damage is not None
        assert ev_naked.worst_normal_damage >= 180_000
        assert any("Heavy Normal Vulnerability" in p for p in ev_naked.penalty_points)
        assert not any("Heavy Normal Vulnerability" in p for p in ev_tank.penalty_points)

    def test_slot1_fallback_prefers_f1_dodge_over_on_hit_defense_when_both_s1_false(self) -> None:
        from dokkan_scouter.ai.combat.rotations import evaluate_rotation_pair

        teq_ui = DokkanCard(
            id=1029051,
            name="Goku (Ultra Instinct -Sign-)",
            rarity=5,
            element=11,
            passive_skill="*Basic effect(s)*\n- Great chance of evading enemy's attack\n",
        )
        str_ssbkk = DokkanCard(
            id=1018541,
            name="Super Saiyan God SS Goku (Kaioken)",
            rarity=4,
            element=13,
            passive_skill="*Basic effect(s)*\n- Guards all attacks\n*For every attack received*\n- ATK & DEF 30%\n",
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
        rot = evaluate_rotation_pair(teq_ui, str_ssbkk, boss_stage=stage)
        assert rot.slot1.id == 1029051
        assert rot.slot2.id == 1018541

    def test_reversible_exchange_tag_switch_plan_renders_in_briefing(self) -> None:
        from types import SimpleNamespace

        from rich.console import Console

        from dokkan_scouter.ui.team_presentation import render_team_presentation

        ui_ssbe = DokkanCard(
            id=1032921,
            name="Goku (Ultra Instinct -Sign-) + Super Saiyan God SS Evolved Vegeta",
            rarity=5,
            element=14,
            passive_skill="*Basic effect(s)*\n- Great chance of evading enemy's attack\n",
            active_skill_condition="Can be activated starting from the 4th turn from the start of battle",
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
        rec = SimpleNamespace(
            leader=ui_ssbe,
            all_cards=[ui_ssbe],
            sub_units=[ui_ssbe],
            rotation_a=SimpleNamespace(
                slot1=ui_ssbe, slot2=ui_ssbe, shared_ki_links=[], shared_links=[], synergy_score=0.0
            ),
            rotation_b=SimpleNamespace(
                slot1=ui_ssbe, slot2=ui_ssbe, shared_ki_links=[], shared_links=[], synergy_score=0.0
            ),
            floaters=[ui_ssbe],
            friend_leader=ui_ssbe,
            boss_stage=stage,
            tactical_summary="",
            ai_reasoning="",
            tactical_analysis="",
            leader_skill_coverage_pct=220.0,
            avg_links_per_rotation=3.0,
            synergy_score=0.0,
        )
        console = Console(record=True, width=140)
        render_team_presentation(rec, console=console)
        out = console.export_text()
        assert "TACTICAL NOTES" in out
        assert "Switch to" in out
        assert "Cancels Dodge" in out

    def test_post_attack_dr_1030571_slot1_order_and_briefing_badge(self) -> None:
        from types import SimpleNamespace
        from unittest.mock import patch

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

    def test_transformation_ids_resolution_and_math_side_a_vs_side_b_plan(self) -> None:
        from types import SimpleNamespace
        from unittest.mock import patch

        from rich.console import Console

        from dokkan_scouter.ai.models.card_models import CardForm
        from dokkan_scouter.ai.models.skill_models import PassiveTags
        from dokkan_scouter.core.catalogs.syncer import parse_transformation_ids
        from dokkan_scouter.ui.team_presentation import render_team_presentation

        assert parse_transformation_ids("[4032931]") == [4032931]
        assert parse_transformation_ids(None) == []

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

        # Case 1: Side B has Guard -> recommend Tag Switch -> Side B
        side_b_tank = DokkanCard(
            id=1032921,
            name="Goku (UI -Sign-) + SSBE Vegeta",
            rarity=5,
            element=14,
            passive_skill="*Basic effect(s)*\n- Great chance of evading enemy's attack\n",
            transformations=[
                CardForm(
                    form_id=4032931,
                    form_index=1,
                    form_name="SSBE Vegeta + Goku (UI -Sign-)",
                    element=14,
                    min_turn=4,
                    passive_tags=PassiveTags(
                        has_guard=True, is_guard_unconditional=True, pre_hit_dr_percent=30
                    ),
                )
            ],
        )
        assert side_b_tank.defense_profile.pre_hit_guard is False

        # Case 2: Side A is Tank (Guard + 50% DR), Side B is fragile -> recommend Mantieni Side A
        side_a_tank = DokkanCard(
            id=1039991,
            name="Tank Side A + Glass Side B",
            rarity=5,
            element=10,
            passive_skill="*Basic effect(s)*\n- Guards all attacks\n- Damage reduction rate 50%\n",
            transformations=[
                CardForm(
                    form_id=4039991,
                    form_index=1,
                    form_name="Glass Side B + Tank Side A",
                    element=10,
                    min_turn=4,
                    passive_tags=PassiveTags(has_guard=False, pre_hit_dr_percent=0),
                )
            ],
        )

        rec = SimpleNamespace(
            leader=side_b_tank,
            all_cards=[side_b_tank, side_a_tank],
            sub_units=[side_a_tank],
            rotation_a=SimpleNamespace(
                slot1=side_b_tank,
                slot2=side_a_tank,
                shared_ki_links=[],
                shared_links=[],
                synergy_score=0.0,
            ),
            rotation_b=SimpleNamespace(
                slot1=side_a_tank,
                slot2=side_b_tank,
                shared_ki_links=[],
                shared_links=[],
                synergy_score=0.0,
            ),
            floaters=[side_b_tank],
            friend_leader=side_b_tank,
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
        assert "Switch to SSBE Vegeta" in out
        assert "Keep Tank Side A" in out

    def test_briefing_renders_two_line_character_metadata_lr_eza_subname(self) -> None:
        from types import SimpleNamespace

        from rich.console import Console

        from dokkan_scouter.ui.team_presentation import render_team_presentation

        lr_eza = DokkanCard(
            id=1030571,
            name="Super Saiyan God SS Evolved Vegeta",
            subname="True Warrior Race",
            rarity=5,
            element=13,
            is_eza=True,
        )
        rec = SimpleNamespace(
            leader=lr_eza,
            all_cards=[lr_eza],
            sub_units=[],
            rotation_a=SimpleNamespace(
                slot1=lr_eza, slot2=lr_eza, shared_ki_links=[], shared_links=[], synergy_score=0.0
            ),
            rotation_b=SimpleNamespace(
                slot1=lr_eza, slot2=lr_eza, shared_ki_links=[], shared_links=[], synergy_score=0.0
            ),
            floaters=[lr_eza],
            friend_leader=lr_eza,
            boss_stage=None,
            tactical_summary="",
            ai_reasoning="",
            tactical_analysis="",
            leader_skill_coverage_pct=220.0,
            avg_links_per_rotation=3.0,
            synergy_score=0.0,
        )
        console = Console(record=True, width=140)
        render_team_presentation(rec, console=console)
        out = console.export_text()
        assert "LR · EZA" in out
        assert "True Warrior Race" in out

    def test_str_lr_ssbe_vegeta_1030571_parses_30_pct_pre_hit_and_permanent_dr(self) -> None:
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

    def test_select_leader_prefers_solid_6_plus_1_team_over_high_self_ev_with_negative_subs(
        self,
    ) -> None:
        stage = BossStage(
            stage_id=17380123,
            event_id=1738,
            stage_name="SMB USS Stage 4",
            event_name="Supreme Magnificent Battle",
            phases=[
                BossPhase(phase_index=1, element=12, atk=1_100_000, estimated_sa_damage=3_360_000),
            ],
        )
        # Leader A: high self_ev, leads cat 101 (only 2 good subs + 3 terrible subs)
        lead_a = DokkanCard(
            id=99501,
            name="Selfish Lead A",
            rarity=5,
            element=11,
            category_ids=[6, 101],
            categories=["Universe Survival Saga", "CatA"],
            leader_spec=LeaderSkillSpec(main_category_ids=[101], base_boost_pct=220),
            passive_skill="*Basic effect(s)*\n- Guards all attacks\n- Damage reduction rate 50%\n",
            super_attack="Raises ATK & DEF",
        )
        # Leader B: slightly lower self_ev, leads cat 102 (5 solid subs)
        lead_b = DokkanCard(
            id=99502,
            name="Team Lead B",
            rarity=5,
            element=13,
            category_ids=[6, 102],
            categories=["Universe Survival Saga", "CatB"],
            leader_spec=LeaderSkillSpec(main_category_ids=[102], base_boost_pct=220),
            passive_skill="*Basic effect(s)*\n- Guards all attacks\n- Damage reduction rate 40%\n",
            super_attack="Raises ATK & DEF",
        )
        good_a = [
            DokkanCard(
                id=99510 + i,
                name=f"Good A {i}",
                rarity=5,
                element=10,
                category_ids=[6, 101],
                categories=["Universe Survival Saga", "CatA"],
                passive_skill="*Basic effect(s)*\n- Guards all attacks\n- Damage reduction rate 40%\n",
            )
            for i in range(2)
        ]
        bad_a = [
            DokkanCard(
                id=99520 + i,
                name=f"Bad A {i}",
                rarity=4,
                element=14,
                category_ids=[6, 101],
                categories=["Universe Survival Saga", "CatA"],
                passive_skill="*Basic effect(s)*\n- ATK & DEF 50%\n",
            )
            for i in range(3)
        ]
        good_b = [
            DokkanCard(
                id=99530 + i,
                name=f"Good B {i}",
                rarity=5,
                element=10,
                category_ids=[6, 102],
                categories=["Universe Survival Saga", "CatB"],
                passive_skill="*Basic effect(s)*\n- Guards all attacks\n- Damage reduction rate 50%\n",
            )
            for i in range(5)
        ]
        res = DokkanConstraintSolver().solve(
            candidate_pool=[lead_a, lead_b, *good_a, *bad_a, *good_b],
            boss_stage=stage,
        )
        assert res.leader.id == 99502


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


def test_solver_counts_leader_2x_and_penalizes_dead_rotation_synergy() -> None:
    """Solver counts leader 2x (Lead + Friend) and penalizes <=1 link / 0 Ki rotations."""
    stage = BossStage(
        stage_id=99600,
        event_id=996,
        stage_name="Test Stage",
        event_name="Test Event",
        phases=[BossPhase(phase=1, element=20, atk=800_000)],
    )
    fragile_lead = DokkanCard(
        id=99611,
        name="Fragile Lead",
        rarity=4,
        element=23,
        category_ids=[6],
        categories=["Universe Survival Saga"],
        leader_skill='"Universe Survival Saga" Category Ki +3 and HP, ATK & DEF +200%',
        passive_skill="*Basic effect(s)*\n- ATK & DEF 100%\n",
        links=["LinkA"],
    )
    solid_lead = DokkanCard(
        id=99612,
        name="Solid Lead",
        rarity=5,
        element=11,
        category_ids=[6],
        categories=["Universe Survival Saga"],
        leader_skill='"Universe Survival Saga" Category Ki +3 and HP, ATK & DEF +200%',
        passive_skill="*Basic effect(s)*\n- ATK & DEF 200%\n- Guards all attacks\n- Damage reduction rate 50%\n",
        links=["Prepared for Battle", "Fierce Battle", "Shocking Speed"],
    )
    subs = [
        DokkanCard(
            id=99620 + i,
            name=f"Sub {i}",
            rarity=5,
            element=11,
            category_ids=[6],
            categories=["Universe Survival Saga"],
            passive_skill="*Basic effect(s)*\n- ATK & DEF 200%\n- Guards all attacks\n- Damage reduction rate 40%\n",
            links=["Prepared for Battle", "Fierce Battle", "Shocking Speed"],
        )
        for i in range(5)
    ]
    res = DokkanConstraintSolver().solve(
        candidate_pool=[fragile_lead, solid_lead, *subs],
        boss_stage=stage,
    )
    assert res.leader.id == 99612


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


def test_revive_only_unit_without_dr_not_slot1_viable_against_lethal_sa() -> None:
    from dokkan_scouter.ai.combat.card_heuristics import is_slot1_viable
    from dokkan_scouter.ai.models.boss_models import BossPhase, BossStage
    from dokkan_scouter.ai.models.card_models import CardForm, DokkanCard
    from dokkan_scouter.ai.models.skill_models import PassiveTags

    revive_card = DokkanCard(
        id=999101,
        name="Revive Only Unit",
        element=10,
        card_class="Super",
        passive_skill="",
        base_form=CardForm(
            form_id=999101,
            form_index=0,
            form_name="Revive Only Unit",
            element=10,
            passive_tags=PassiveTags(
                has_guard=True,
                is_guard_unconditional=False,
                guard_turns_limit=5,
                has_revive=True,
            ),
        ),
    )
    lethal_boss = BossStage(
        stage_id=1,
        event_id=1,
        stage_name="Lethal",
        event_name="Red Zone",
        phases=[BossPhase(phase_index=1, element=4, estimated_sa_damage=2_500_000)],
    )
    assert is_slot1_viable(revive_card, lethal_boss) is False


def test_temp_entrance_dr_guard_does_not_leak_and_caches_non_empty() -> None:

    from dokkan_scouter.ai.combat import stats_engine

    stats_engine._PROFILE_MEM_CACHE.clear()  # pyright: ignore[reportPrivateUsage]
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


def test_boss_stage_from_dokkandb_item_slots_and_support_catalog() -> None:
    from dokkan_scouter.ai.catalogs.support_catalog import get_recommended_support_items
    from dokkan_scouter.ai.models.boss_models import BossStage

    explicit = BossStage.from_dokkandb(
        {"stage_id": 1, "event_id": 1, "event_name": "Red Zone", "max_item_slots": 2}
    )
    assert explicit.max_item_slots == 2

    smb = BossStage.from_dokkandb(
        {"stage_id": 17380143, "event_id": 1738, "event_name": "Supreme Magnificent Battle"}
    )
    assert smb.max_item_slots == 1
    smb_items = get_recommended_support_items(boss_stage=smb)
    assert len(smb_items) == 1
    assert smb_items[0]["name"] == "Whis"

    sbr = BossStage.from_dokkandb({"stage_id": 2, "event_id": 2, "event_name": "Super Battle Road"})
    assert sbr.max_item_slots == 4
    assert len(get_recommended_support_items(boss_stage=sbr)) == 4
    assert get_recommended_support_items(boss_stage=smb, no_items=True) == []
    assert get_recommended_support_items(max_items=0) == []


def test_team_def_reduces_damage_in_evaluate_card(monkeypatch: object) -> None:

    from dokkan_scouter.ai.models.boss_models import BossPhase, BossStage
    from dokkan_scouter.ai.models.card_models import CardForm, DokkanCard, TeamConditionalBuff
    from dokkan_scouter.ai.models.skill_models import LeaderSkillSpec, PassiveTags
    from dokkan_scouter.ai.solver import scoring as solver_scoring
    from dokkan_scouter.ai.solver.scoring import evaluate_card

    lead = DokkanCard(
        id=999201,
        name="U7 Lead",
        element=11,
        card_class="Super",
        categories=["Representatives of Universe 7"],
        category_ids=[22],
        leader_spec=LeaderSkillSpec(
            main_category_ids=[22],
            base_boost_pct=200,
            hp_stat_pct=200.0,
            atk_stat_pct=200.0,
            def_stat_pct=200.0,
        ),
    )
    u7_ally = DokkanCard(
        id=999202,
        name="U7 Ally",
        element=10,
        card_class="Super",
        categories=["Representatives of Universe 7"],
        category_ids=[22],
    )
    cond_unit = DokkanCard(
        id=999203,
        name="Team U7 Unit",
        element=12,
        card_class="Super",
        categories=["Representatives of Universe 7"],
        category_ids=[22],
        passive_skill=(
            '*When there are 2 or more "Representatives of Universe 7" Category allies on the team*\n'
            "- Damage reduction rate 50%\n"
            "- Guards all attacks"
        ),
        base_form=CardForm(
            form_id=999203,
            form_index=0,
            form_name="Team U7 Unit",
            element=12,
            passive_tags=PassiveTags(
                team_conditional_buffs=[
                    TeamConditionalBuff(
                        req_categories=["Representatives of Universe 7"],
                        min_allies=2,
                        dr_percent=50,
                        has_guard=True,
                    )
                ]
            ),
        ),
    )
    boss = BossStage(
        stage_id=1,
        event_id=1,
        stage_name="Test",
        event_name="Red Zone",
        phases=[BossPhase(phase_index=1, element=4, estimated_sa_damage=2_000_000)],
    )
    ev_no_team = evaluate_card(cond_unit, lead, boss, selected_team=[])

    def _fake_team_def(*_a: Any, **_kw: Any) -> dict[str, Any]:
        return {
            "dr": 50,
            "guard": True,
            "dodge": 0,
            "is_slot1_safe": True,
            "bypasses_orb_requirement": False,
        }

    monkeypatch.setattr(  # type: ignore[attr-defined]
        solver_scoring,
        "calculate_team_conditional_defense",
        _fake_team_def,
    )
    ev_with_team = evaluate_card(cond_unit, lead, boss, selected_team=[lead, u7_ally])
    assert ev_with_team.estimated_damage_taken is not None
    assert ev_no_team.estimated_damage_taken is not None
    assert ev_with_team.estimated_damage_taken < ev_no_team.estimated_damage_taken


def test_reversible_exchange_uses_switch_form_on_late_phases() -> None:
    from dokkan_scouter.ai.models.boss_models import BossPhase, BossStage
    from dokkan_scouter.ai.models.card_models import CardForm, DokkanCard
    from dokkan_scouter.ai.models.skill_models import LeaderSkillSpec, PassiveTags
    from dokkan_scouter.ai.solver.scoring import evaluate_card

    lead = DokkanCard(
        id=999301,
        name="Lead",
        element=11,
        card_class="Super",
        category_ids=[1],
        leader_spec=LeaderSkillSpec(
            main_category_ids=[1],
            base_boost_pct=200,
            hp_stat_pct=200.0,
            atk_stat_pct=200.0,
            def_stat_pct=200.0,
        ),
    )
    rev_card = DokkanCard(
        id=999302,
        name="Rev Base + Switch",
        element=12,
        card_class="Super",
        category_ids=[1],
        passive_skill="Reversible Exchange",
        base_form=CardForm(
            form_id=999302,
            form_index=0,
            form_name="Rev Base",
            element=12,
            passive_tags=PassiveTags(permanent_dr_percent=0, has_guard=False),
        ),
        transformations=[
            CardForm(
                form_id=999303,
                form_index=1,
                form_name="Rev Switch",
                element=12,
                min_turn=6,
                passive_tags=PassiveTags(permanent_dr_percent=70, has_guard=True),
            )
        ],
    )
    boss = BossStage(
        stage_id=1,
        event_id=1,
        stage_name="4-Phase",
        event_name="Red Zone",
        phases=[
            BossPhase(phase_index=1, element=4, estimated_sa_damage=1_000_000),
            BossPhase(phase_index=2, element=4, estimated_sa_damage=1_000_000),
            BossPhase(phase_index=3, element=4, estimated_sa_damage=3_000_000),
            BossPhase(phase_index=4, element=4, estimated_sa_damage=3_000_000),
        ],
    )
    ev = evaluate_card(rev_card, lead, boss)
    assert ev.estimated_damage_taken is not None
    assert ev.estimated_damage_taken < 1_500_000


def test_reversible_exchange_disjunctive_unlock_and_turn1_phase_selection() -> None:
    from dokkan_scouter.ai.combat.defense_profile import resolve_exchange_unlock_turn
    from dokkan_scouter.ai.models.boss_models import BossPhase, BossStage
    from dokkan_scouter.ai.models.card_models import CardForm, DokkanCard
    from dokkan_scouter.ai.models.skill_models import LeaderSkillSpec, PassiveTags
    from dokkan_scouter.ai.parsers.passive_parser import get_defense_profile
    from dokkan_scouter.ai.parsers.skill_parser import parse_passive_snapshot
    from dokkan_scouter.ai.solver.scoring import evaluate_card

    passive_txt = (
        '*When there is another "Realm of Gods" or "Power Beyond Super Saiyan" '
        "Category ally on the team, or starting from the 3rd turn from the character's entry turn*\n"
        "- Meets up with Super Saiyan God SS Evolved Vegeta and can perform Reversible Exchange"
    )
    snap = parse_passive_snapshot(passive_txt)
    assert snap.has_reversible_exchange is True
    assert snap.exchange_unlock_categories == ("Realm of Gods", "Power Beyond Super Saiyan")
    assert snap.exchange_unlock_turn == 3
    assert snap.exchange_from_entry_turn is True

    lead = DokkanCard(
        id=999301,
        name="RoG Lead",
        element=11,
        card_class="Super",
        categories=["Realm of Gods"],
        category_ids=[8],
        leader_spec=LeaderSkillSpec(
            main_category_ids=[8],
            base_boost_pct=200,
            hp_stat_pct=200.0,
            atk_stat_pct=200.0,
            def_stat_pct=200.0,
        ),
    )
    rev_card = DokkanCard(
        id=999302,
        name="UI + SSBE",
        element=12,
        card_class="Super",
        categories=["Realm of Gods"],
        category_ids=[8],
        passive_skill=passive_txt,
        transformations=[
            CardForm(
                form_id=9993021,
                form_index=1,
                form_name="SSBE + UI",
                element=14,
                min_turn=3,
                passive_tags=PassiveTags(has_guard=True, permanent_dr_percent=60),
            )
        ],
    )
    prof = get_defense_profile(rev_card)
    assert resolve_exchange_unlock_turn(rev_card, prof, [lead, rev_card]) == 1
    assert resolve_exchange_unlock_turn(rev_card, prof, [rev_card]) == 3

    boss = BossStage(
        stage_id=1,
        event_id=1,
        stage_name="1-Phase",
        event_name="Red Zone",
        phases=[BossPhase(phase_index=1, element=4, estimated_sa_damage=2_500_000)],
    )
    ev_no_ally = evaluate_card(rev_card, lead, boss, selected_team=[])
    ev_with_ally = evaluate_card(rev_card, lead, boss, selected_team=[lead, rev_card])
    assert ev_with_ally.estimated_damage_taken is not None
    assert ev_no_ally.estimated_damage_taken is not None
    assert ev_with_ally.estimated_damage_taken < ev_no_ally.estimated_damage_taken


def test_reversible_exchange_compound_or_buff_and_class_unlock_turn() -> None:
    """Golden Frieza + Gogeta style multiline class-count unlock (T3 vs T5) and OR DR without double-counting."""
    from dokkan_scouter.ai.combat.defense_profile import resolve_exchange_unlock_turn
    from dokkan_scouter.ai.parsers.passive_parser import (
        calculate_team_conditional_defense,
        get_defense_profile,
    )

    frieza_passive = (
        "*Basic effect(s)*\n"
        "- ATK & DEF 250%\n"
        "- Damage reduction rate 70%\n"
        "*For 5 turns from the character's entry turn*\n"
        "- Guards all attacks\n"
        "*When 3 or more Super Class allies are on the team starting\n"
        "from the 3rd turn from the character's entry turn, or starting\n"
        "from the 5th turn from the start of battle*\n"
        "- Meets up with Gogeta and can perform Reversible Exchange\n"
    )
    gogeta_passive = (
        "*Basic effect(s)*\n"
        "- Can perform Reversible Exchange with Golden Frieza\n"
        "- Ki +6 and ATK & DEF 250%\n"
        "- High chance of evading enemy's attack\n"
        "*When 3 or more Super Class allies are on the team, or\n"
        'when there is another "Movie Heroes" or "Movie Bosses"\n'
        "Category ally attacking in the same turn*\n"
        "- Damage reduction rate 40%\n"
    )
    frieza_card = DokkanCard(
        id=1031721,
        name="Golden Frieza + Gogeta",
        element=21,
        card_class="Extreme",
        categories=["Movie Bosses", "Movie Heroes", "Full Power"],
        passive_skill=frieza_passive,
    )
    gogeta_card = DokkanCard(
        id=4031731,
        name="Gogeta + Golden Frieza",
        element=21,
        card_class="Extreme",
        categories=["Movie Bosses", "Movie Heroes", "Full Power"],
        passive_skill=gogeta_passive,
    )

    super_allies = [
        DokkanCard(
            id=100 + i,
            name=f"Super Hero {i}",
            element=11,
            card_class="Super",
            categories=["Movie Heroes"],
        )
        for i in range(3)
    ]
    extreme_boss_allies = [
        DokkanCard(
            id=200 + i,
            name=f"Movie Boss {i}",
            element=22,
            card_class="Extreme",
            categories=["Movie Bosses"],
        )
        for i in range(3)
    ]

    prof_f = get_defense_profile(frieza_card)
    assert resolve_exchange_unlock_turn(frieza_card, prof_f, [frieza_card, *super_allies]) == 3
    assert (
        resolve_exchange_unlock_turn(frieza_card, prof_f, [frieza_card, *extreme_boss_allies]) == 5
    )

    # Super + Movie Heroes satisfies BOTH branches of the OR -> must still yield 40% DR (no 80% double-count)
    super_def = calculate_team_conditional_defense(gogeta_card, [gogeta_card, *super_allies])
    assert super_def["dr"] == 40
    # Extreme Movie Bosses satisfies the second branch of the OR -> must also yield 40% DR
    ext_def = calculate_team_conditional_defense(gogeta_card, [gogeta_card, *extreme_boss_allies])
    assert ext_def["dr"] == 40


def test_parse_transformations_enriches_catalog_stub_from_detail_loader() -> None:
    """Catalog `transformation_data` stubs lacking passives/links are hydrated via `cached_detail_loader`."""
    raw_merged = {
        "id": 1031721,
        "name": "Golden Frieza + Gogeta",
        "rarity": 5,
        "element": 21,
        "passive_skill_description": "*Basic effect(s)*\n- Damage reduction rate 70%",
        "link_names": ["Shocking Speed", "Fierce Battle", "Legendary Power"],
        "link_ids": [60, 109, 125],
        "transformation_ids": [4031731],
        "transformation_data": [
            {
                "id": 4031731,
                "name": "Gogeta + Golden Frieza",
                "rarity": 5,
                "element": 21,
                "link_ids": [60, 97, 89, 109, 125],
            }
        ],
    }
    detail_4031731 = {
        "id": 4031731,
        "name": "Gogeta + Golden Frieza",
        "passive_skill_description": (
            "*Basic effect(s)*\n- High chance of evading enemy's attack\n"
            "*When 3 or more Super Class allies are on the team*\n- Damage reduction rate 40%"
        ),
        "special_descriptions": ["Massively raises ATK & DEF for 1 turn"],
        "link_skill_name_1": "Shocking Speed",
        "link_skill_name_2": "Prepared for Battle",
        "link_skill_name_3": "Over in a Flash",
        "link_skill_name_4": "Fierce Battle",
        "link_skill_name_5": "Legendary Power",
        "link_ids": [60, 97, 89, 109, 125],
    }

    from dokkan_scouter.ai.parsers.dokkandb_parser import parse_card_from_dokkandb

    def _loader(fid: int) -> dict[str, Any] | None:
        return detail_4031731 if fid == 4031731 else None

    card = parse_card_from_dokkandb(
        DokkanCard,
        raw_merged,
        cached_detail_loader=_loader,
    )
    assert len(card.transformations) == 1
    form_b = card.transformations[0]
    assert "Damage reduction rate 40%" in form_b.passive_skill_text
    assert "Prepared for Battle" in form_b.links
    assert form_b.passive_tags.dodge_chance_percent == 50
    assert len(form_b.passive_tags.team_conditional_buffs) == 1


def test_rotation_ki_links_and_symmetric_team_conditional_leader_preference() -> None:
    """Expanded Ki links are recognized and owned 220% team-conditional Slot 1 leaders win symmetrically."""
    from dokkan_scouter.ai.combat.rotations import optimize_rotations_for_team
    from dokkan_scouter.ai.combat.synergy import calculate_link_synergy
    from dokkan_scouter.ai.parsers.passive_parser import get_defense_profile
    from dokkan_scouter.ai.solver.engine import DokkanConstraintSolver

    db_a = DokkanCard(
        id=1, name="Bulma (Youth)", links=["The Incredible Adventure", "Fierce Battle"]
    )
    db_b = DokkanCard(
        id=2, name="Goku (Youth)", links=["The Incredible Adventure", "Fierce Battle"]
    )
    _, _, shared_ki = calculate_link_synergy(db_a, db_b)
    assert "The Incredible Adventure" in shared_ki

    # Pure support with 1 non-Ki link floats while 3-link/1-Ki tank pair stays on main rotation
    lead = DokkanCard(
        id=901,
        name="Boss Lead",
        element=21,
        card_class="Extreme",
        rarity=5,
        categories=["Movie Bosses"],
        category_ids=[16],
        links=["Shocking Speed", "Fierce Battle", "Legendary Power"],
        passive_skill="*Basic effect(s)*\n- ATK & DEF 250%\n- Guards all attacks\n- Damage reduction rate 70%",
        leader_spec=LeaderSkillSpec(
            main_category_ids=[16],
            extra_category_ids=[16],
            base_boost_pct=170.0,
            extra_boost_pct=50.0,
        ),
    )
    broly = DokkanCard(
        id=902,
        name="Tank Broly",
        element=22,
        card_class="Extreme",
        rarity=5,
        categories=["Movie Bosses"],
        category_ids=[16],
        links=["Shocking Speed", "Fierce Battle", "Legendary Power"],
        passive_skill="*Basic effect(s)*\n- ATK & DEF 250%\n- Guards all attacks\n- Damage reduction rate 60%",
        leader_spec=LeaderSkillSpec(
            main_category_ids=[16], base_boost_pct=200.0, extra_boost_pct=0.0
        ),
    )
    janemba_sup = DokkanCard(
        id=903,
        name="Support Janemba",
        element=21,
        card_class="Extreme",
        rarity=4,
        categories=["Movie Bosses"],
        category_ids=[16],
        links=["Fierce Battle"],
        passive_skill=(
            "*Basic effect(s)*\n- DEF 200%\n- Guards all attacks\n"
            "- Extreme Class allies' Ki +2 and ATK & DEF 30%\n"
            "*When receiving an attack*\n- Damage reduction rate 30%"
        ),
    )
    other_subs = [
        DokkanCard(
            id=910 + i,
            name=f"Boss Sub {i}",
            element=24,
            card_class="Extreme",
            rarity=5,
            categories=["Movie Bosses"],
            category_ids=[16],
            links=["Fear and Faith", "Big Bad Bosses", "Fierce Battle"],
            passive_skill="*Basic effect(s)*\n- ATK & DEF 220%\n- Guards all attacks\n- Damage reduction rate 50%",
        )
        for i in range(3)
    ]
    boss = BossStage(
        stage_id=17380213,
        event_id=1738,
        stage_name="Stage 21",
        event_name="SMB",
        phases=[BossPhase(phase_index=1, element=11, atk=400_000, estimated_sa_damage=1_200_000)],
    )
    friend_copy = DokkanCard.from_dict(lead.to_dict())
    friend_copy.is_friend_leader = True
    rot_a, rot_b, floaters = optimize_rotations_for_team(
        [lead, broly, janemba_sup, *other_subs, friend_copy], boss_stage=boss
    )
    assert any(fl.id == 903 for fl in floaters)
    assert len(rot_a.shared_ki_links) >= 1
    assert len(rot_b.shared_ki_links) >= 1

    # Owned 220% team-conditional Slot 1 leader beats asymmetric (200% Domain Broly + 220% Friend)
    cond_lead_220 = DokkanCard(
        id=950,
        name="MV + SSJ2 Goku",
        element=24,
        card_class="Extreme",
        rarity=5,
        categories=["Movie Bosses"],
        category_ids=[16],
        links=["Shocking Speed", "Fierce Battle", "Legendary Power"],
        passive_skill=(
            "*Basic effect(s)*\n- ATK & DEF 200%\n- Guards all attacks\n- Damage reduction rate 18%\n"
            "*3 or more Ki Spheres obtained, or when 3 or more Extreme Class allies are on the team*\n"
            "- Damage reduction rate 36%"
        ),
        leader_spec=LeaderSkillSpec(
            main_category_ids=[16],
            extra_category_ids=[16],
            base_boost_pct=170.0,
            extra_boost_pct=50.0,
        ),
    )
    broly.active_skill_effect = 'Creates the Domain "Volcano" for 4 turns'
    broly.defense_profile = get_defense_profile(broly)
    pool = [broly, cond_lead_220, janemba_sup, *other_subs]
    res = DokkanConstraintSolver().solve(pool, boss_stage=boss, friend_pool=pool)
    assert res.leader.id == 950
    assert res.effective_friend_leader.id == 950
