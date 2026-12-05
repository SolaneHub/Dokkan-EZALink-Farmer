"""Targeted regression tests for EZA/SEZA parsing, Glorio multi-branch leader skills,
anchored dodge & ally-guard passive parsing, and Slot 1 endgame survival checks.
"""

from __future__ import annotations

from unittest.mock import patch

from dokkan_eza_link_farmer.ai.card_heuristics import get_effective_potential_percent
from dokkan_eza_link_farmer.ai.dokkandb_parser import infer_eza_seza_flags
from dokkan_eza_link_farmer.ai.models import (
    BossPhase,
    BossStage,
    CardForm,
    DokkanCard,
    LeaderSkillSpec,
    PassiveTags,
)
from dokkan_eza_link_farmer.ai.passive_parser import (
    parse_defense_mechanics,
    parse_dodge_percentage_from_text,
)
from dokkan_eza_link_farmer.ai.solver import DokkanConstraintSolver
from dokkan_eza_link_farmer.ai.syncer import parse_leader_spec, parse_passive_tags
from dokkan_eza_link_farmer.ai.synergy import optimize_rotations_for_team
from dokkan_eza_link_farmer.integrations.dokkandb_client import DokkanDBClient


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
            enriched = client.enrich_card({"id": 1016031, "is_eza": True})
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

        assert demonic_and_dbs.is_covered_by_leader(glorio)[1] == 200.0
        assert wits_only.is_covered_by_leader(glorio)[1] == 170.0
        assert wits_and_dbs.is_covered_by_leader(glorio)[1] == 200.0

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
        kit_bw, bd_bw = bw.evaluate_kit_power()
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
        kit, bd = saibaiman.evaluate_kit_power()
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
