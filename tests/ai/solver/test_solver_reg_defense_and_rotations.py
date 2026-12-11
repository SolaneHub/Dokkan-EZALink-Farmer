"""Regression tests for rotation optimization, multi-phase worst-case scoring, and Slot 1 survival."""

from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    import pytest

from dokkan_scouter.ai.combat.rotations import optimize_rotations_for_team
from dokkan_scouter.ai.models.boss_models import (
    BossEnemy,
    BossPhase,
    BossStage,
)
from dokkan_scouter.ai.models.card_models import CardForm, DokkanCard
from dokkan_scouter.ai.models.skill_models import LeaderSkillSpec, PassiveTags
from dokkan_scouter.ai.parsers.passive_parser import (
    parse_defense_mechanics,
)
from dokkan_scouter.ai.solver.engine import DokkanConstraintSolver


def test_rotation_optimizer_prefers_ssj4_gogeta_over_gotenks_with_ssj4_duo() -> None:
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


def test_progressive_sa_penalty_and_naked_guard_scaling_above_1m() -> None:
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


def test_rotation_optimizer_keeps_ssj4_gogeta_over_fragile_buu_duo_on_stage_b() -> None:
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


def test_multiphase_worst_case_catches_phase2_over_final_natural_guard() -> None:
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
                    BossEnemy(card_id=9005941, name="Meta-Rilldo", element=22, card_class="Extreme")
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
                bosses=[BossEnemy(card_id=901, name="Boss AGL", element=20, card_class="Extreme")],
            ),
            BossPhase(
                phase_index=2,
                element=24,
                atk=1_300_000,
                estimated_sa_damage=4_500_000,
                bosses=[BossEnemy(card_id=902, name="Boss PHY", element=24, card_class="Extreme")],
            ),
            BossPhase(
                phase_index=3,
                element=21,
                atk=1_300_000,
                estimated_sa_damage=4_500_000,
                bosses=[BossEnemy(card_id=903, name="Boss TEQ", element=21, card_class="Extreme")],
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


def test_naked_guard_low_def_receives_normal_penalty_while_guard_50dr_stays_safe() -> None:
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


def test_slot1_fallback_prefers_f1_dodge_over_on_hit_defense_when_both_s1_false() -> None:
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


def test_revive_only_unit_without_dr_not_slot1_viable_against_lethal_sa() -> None:
    from dokkan_scouter.ai.combat.card_heuristics import is_slot1_viable
    from dokkan_scouter.ai.models.boss_models import BossPhase, BossStage
    from dokkan_scouter.ai.models.card_models import DokkanCard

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


def test_team_def_reduces_damage_in_evaluate_card(monkeypatch: pytest.MonkeyPatch) -> None:

    from dokkan_scouter.ai.models.boss_models import BossPhase, BossStage
    from dokkan_scouter.ai.models.card_models import DokkanCard, TeamConditionalBuff
    from dokkan_scouter.ai.models.skill_models import LeaderSkillSpec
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

    monkeypatch.setattr(
        solver_scoring,
        "calculate_team_conditional_defense",
        _fake_team_def,
    )
    ev_with_team = evaluate_card(cond_unit, lead, boss, selected_team=[lead, u7_ally])
    assert ev_with_team.estimated_damage_taken is not None
    assert ev_no_team.estimated_damage_taken is not None
    assert ev_with_team.estimated_damage_taken < ev_no_team.estimated_damage_taken
