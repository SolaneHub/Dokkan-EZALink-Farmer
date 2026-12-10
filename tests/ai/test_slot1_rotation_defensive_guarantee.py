from dokkan_eza_link_farmer.ai.combat.rotations import (
    evaluate_rotation_pair,
    optimize_rotations_for_team,
)
from dokkan_eza_link_farmer.ai.models.boss_models import BossPhase, BossStage
from dokkan_eza_link_farmer.ai.models.card_models import DokkanCard
from dokkan_eza_link_farmer.ai.solver.engine import DokkanConstraintSolver
from dokkan_eza_link_farmer.ui.report_formatters import generate_deterministic_tactical_guide


def test_evaluate_rotation_pair_prioritizes_slot1_viable_unit() -> None:
    # Card A: True Slot 1 Tank (e.g. permanent guard + 58% DR)
    card_a = DokkanCard(
        id=101,
        name="Tank Card",
        subname="True Tank",
        element=11,
        rarity=5,
        passive_skill="Guards all attacks; damage reduction rate 58%",
        categories=["Hybrid Saiyans"],
        category_ids=[5],
        links=["Super Saiyan", "Fierce Battle"],
    )
    # Card B: Slot 2 Stacker (permanent guard, but 0% DR and relies on SA stacking)
    card_b = DokkanCard(
        id=102,
        name="Stacker Card",
        subname="Slot 2 DPS",
        element=11,
        rarity=4,
        passive_skill="Guards all attacks; ATK & DEF +158%",
        super_attack="Greatly raises DEF and causes immense damage",
        categories=["Hybrid Saiyans"],
        category_ids=[5],
        links=["Super Saiyan", "Fierce Battle"],
    )

    stage = BossStage(
        stage_id=999,
        event_id=999,
        stage_name="Broly",
        event_name="Red Zone",
        phases=[
            BossPhase(phase=1, element=20, estimated_sa_damage=2_500_000),
            BossPhase(phase=2, element=20, estimated_sa_damage=3_000_000),
            BossPhase(phase=3, element=20, estimated_sa_damage=3_500_000),
        ],
    )

    # Card A is viable in slot 1 against 3M SA, Card B is not
    assert DokkanConstraintSolver.is_slot1_viable(card_a, stage) is True
    assert DokkanConstraintSolver.is_slot1_viable(card_b, stage) is False

    # evaluate_rotation_pair should strictly place card_a in slot1
    rot = evaluate_rotation_pair(card_b, card_a, boss_stage=stage)
    assert rot.slot1.id == card_a.id
    assert rot.slot2.id == card_b.id


def test_optimize_rotations_balances_two_slot1_tanks() -> None:
    stage = BossStage(
        stage_id=999,
        event_id=999,
        stage_name="Broly",
        event_name="Red Zone",
        phases=[
            BossPhase(phase=1, element=20, estimated_sa_damage=3_000_000),
            BossPhase(phase=2, element=20, estimated_sa_damage=3_000_000),
            BossPhase(phase=3, element=20, estimated_sa_damage=3_000_000),
        ],
    )

    tank1 = DokkanCard(
        id=1,
        name="Tank 1",
        element=11,
        rarity=5,
        passive_skill="Guards all attacks; damage reduction rate 60%",
        categories=["Hybrid Saiyans"],
        category_ids=[5],
        links=["Super Saiyan", "Fierce Battle"],
    )
    tank2 = DokkanCard(
        id=2,
        name="Tank 2",
        element=12,
        rarity=5,
        passive_skill="Guards all attacks; damage reduction rate 50%",
        categories=["Hybrid Saiyans"],
        category_ids=[5],
        links=["Super Saiyan", "Fierce Battle"],
    )
    sub1 = DokkanCard(
        id=3,
        name="Sub 1",
        element=11,
        rarity=4,
        passive_skill="ATK & DEF +150%",
        categories=["Hybrid Saiyans"],
        category_ids=[5],
        links=["Super Saiyan", "Fierce Battle"],
    )
    sub2 = DokkanCard(
        id=4,
        name="Sub 2",
        element=14,
        rarity=4,
        passive_skill="ATK & DEF +150%",
        categories=["Hybrid Saiyans"],
        category_ids=[5],
        links=["Super Saiyan", "Fierce Battle"],
    )
    floater1 = DokkanCard(
        id=5,
        name="Floater 1",
        element=14,
        rarity=4,
        passive_skill="All allies ATK & DEF +40%",
        categories=["Hybrid Saiyans"],
        category_ids=[5],
        links=["Fierce Battle"],
    )
    floater2 = DokkanCard(
        id=6,
        name="Floater 2",
        element=24,
        rarity=4,
        passive_skill="All allies Ki +3 and DEF +30%",
        categories=["Hybrid Saiyans"],
        category_ids=[5],
        links=["Fierce Battle"],
    )

    team = [tank1, tank2, sub1, sub2, floater1, floater2]

    rot_a, rot_b, _floaters = optimize_rotations_for_team(team, boss_stage=stage)

    # Both rotations must have a Slot 1 viable tank
    assert DokkanConstraintSolver.is_slot1_viable(rot_a.slot1, stage) is True
    assert DokkanConstraintSolver.is_slot1_viable(rot_b.slot1, stage) is True
    # The two tanks must not be stacked together in the same rotation
    assert {rot_a.slot1.id, rot_b.slot1.id} == {1, 2}


def test_tactical_guide_warns_if_slot1_is_not_viable() -> None:
    card_vulnerable = DokkanCard(
        id=10,
        name="Vulnerable Lead",
        element=11,
        rarity=4,
        passive_skill="ATK & DEF +150%",
        categories=["Hybrid Saiyans"],
        category_ids=[5],
    )
    card_sub = DokkanCard(
        id=11,
        name="Sub DPS",
        element=14,
        rarity=4,
        passive_skill="ATK & DEF +100%",
        categories=["Hybrid Saiyans"],
        category_ids=[5],
    )

    rot_a = evaluate_rotation_pair(card_vulnerable, card_sub)
    rot_b = evaluate_rotation_pair(card_vulnerable, card_sub)

    stage = BossStage(
        stage_id=999,
        event_id=999,
        stage_name="Broly",
        event_name="Red Zone",
        phases=[
            BossPhase(phase=1, element=20, estimated_sa_damage=3_000_000),
            BossPhase(phase=2, element=20, estimated_sa_damage=3_000_000),
            BossPhase(phase=3, element=20, estimated_sa_damage=3_000_000),
        ],
    )

    guide = generate_deterministic_tactical_guide(
        rot_a=rot_a,
        rot_b=rot_b,
        floaters=[],
        leader=card_vulnerable,
        friend=card_vulnerable,
        boss_stage=stage,
        language="it",
    )

    assert "non è un vero tank per questo boss" in guide
    assert "alto rischio di oneshot pre-attacco" in guide


def test_turn1_guard_and_higher_dr_outranks_domain_only_guard_revive_in_slot1_without_taunt_bias() -> (
    None
):
    """Any Turn-1 Guard + higher-DR tank outranks a Domain-only-Guard + lower-DR + Revive tank in Slot 1, independent of Taunt."""
    turn1_guard_tank = DokkanCard(
        id=501,
        name="Turn1 Guard 70DR Tank",
        element=21,
        rarity=5,
        passive_skill=(
            "*Basic effect(s)*\n- ATK & DEF 250%\n- Damage reduction rate 70%\n"
            "*For 5 turns from the character's entry turn*\n- Guards all attacks\n"
            "*Whenever guard is activated*\n- DEF 20% (up to 100%)"
        ),
        active_skill_effect="Ki +24, DEF +400% and directs enemy's attack towards the character for 1 turn",
        links=["Shocking Speed", "Fierce Battle", "Legendary Power"],
    )
    turn1_guard_no_taunt = DokkanCard(
        id=503,
        name="Turn1 Guard 70DR No-Taunt Tank",
        element=21,
        rarity=5,
        passive_skill=turn1_guard_tank.passive_skill,
        links=["Shocking Speed", "Fierce Battle", "Legendary Power"],
    )
    domain_guard_revive_tank = DokkanCard(
        id=502,
        name="Domain Guard 60DR Revive Tank",
        element=22,
        rarity=5,
        passive_skill=(
            "*Basic effect(s)*\n- ATK & DEF 260%\n- Damage reduction rate 60%\n"
            '*When the Domain "Lava Field" is active*\n- Guards all attacks\n'
            "*After the character's Revival Skill is activated*\n- DEF 60% when receiving an attack"
        ),
        active_skill_effect='Creates the Domain "Lava Field" for 3 turns',
        links=["Shocking Speed", "Fierce Battle", "Legendary Power"],
    )
    from dokkan_eza_link_farmer.ai.combat.synergy import (
        calculate_slot1_anchor_weight,
        calculate_slot1_def_priority,
    )

    assert turn1_guard_tank.has_target_taunt is True
    assert turn1_guard_no_taunt.has_target_taunt is False
    assert domain_guard_revive_tank.defense_profile.has_domain_only_guard is True

    for num_phases in (1, 3):
        stage = BossStage(
            stage_id=900 + num_phases,
            event_id=900,
            stage_name=f"{num_phases}-Phase Stage",
            event_name="SMB",
            phases=[
                BossPhase(phase=i + 1, element=11, estimated_sa_damage=2_000_000)
                for i in range(num_phases)
            ],
        )
        # Taunt is slot-agnostic (usable in Slot 1, 2, or 3) and must add 0 points to Slot 1 positioning
        assert calculate_slot1_def_priority(
            turn1_guard_tank, stage
        ) == calculate_slot1_def_priority(turn1_guard_no_taunt, stage)
        assert calculate_slot1_anchor_weight(
            turn1_guard_tank, stage
        ) == calculate_slot1_anchor_weight(turn1_guard_no_taunt, stage)

        rot = evaluate_rotation_pair(
            domain_guard_revive_tank, turn1_guard_no_taunt, boss_stage=stage
        )
        assert rot.slot1.id == 503
        assert rot.slot2.id == 502


def test_hp_threshold_dodge_and_team_conditional_dr_slot1_anchor_and_inactive_guard() -> None:
    """HP-gated dodge is not Slot 1 viable; 80% team-DR anchors Slot 1; inactive team Guard is not credited."""
    from rich.console import Console

    from dokkan_eza_link_farmer.ai.combat.card_heuristics import is_slot1_viable
    from dokkan_eza_link_farmer.ai.combat.synergy import calculate_slot1_anchor_weight
    from dokkan_eza_link_farmer.ai.solver.team_builder import TeamBuilder
    from dokkan_eza_link_farmer.ui.team_presentation import render_team_presentation

    hp_dodge_nuker = DokkanCard(
        id=601,
        name="HP Threshold Dodger",
        element=21,
        rarity=4,
        passive_skill=(
            "*For every Ki Sphere obtained*\n- ATK & DEF 18%\n"
            "*When HP is 18% or less*\n- Evades enemy's attack\n"
        ),
        categories=["Mission Execution"],
        category_ids=[97],
    )
    from dokkan_eza_link_farmer.ai.models.card_models import LeaderSkillSpec

    team_dr_tank = DokkanCard(
        id=602,
        name="Team DR 80 Tank",
        element=24,
        rarity=4,
        leader_spec=LeaderSkillSpec(main_category_ids=[97], base_boost_pct=220),
        passive_skill=(
            '*Activates the Entrance Animation when there is another "Mission Execution" Category ally on the team*\n'
            "- {passiveImg:once}{passiveImg:forever}Damage reduction rate 50%\n"
            "*Basic effect(s)*\n- ATK & DEF 200%\n- Damage reduction rate 30%\n"
            "*When receiving an attack*\n- DEF 200%\n"
        ),
        categories=["Mission Execution"],
        category_ids=[97],
        links=["Fierce Battle", "Brutal Beatdown"],
    )
    team_cond_guard_unit = DokkanCard(
        id=603,
        name="Cond Shield Specialist",
        element=24,
        rarity=4,
        passive_skill=(
            "*Basic effect(s)*\n- ATK & DEF 100%\n"
            "*As the 1st attacker in a turn*\n- Damage reduction rate & chance of evading enemy's attack 40%\n"
            '*When 4 or more "Majin Buu Saga" Category allies are on the team, '
            "or when all allies are Extreme Class characters*\n- Guards all attacks\n"
        ),
        categories=["Mission Execution"],
        category_ids=[97],
        links=["Fierce Battle", "Brutal Beatdown"],
    )
    super_ally = DokkanCard(
        id=604,
        name="Super Class Ally",
        element=14,
        rarity=4,
        passive_skill="*Basic effect(s)*\n- ATK & DEF 200%\n- Damage reduction rate 50%\n",
        categories=["Mission Execution"],
        category_ids=[97],
        links=["Fierce Battle"],
    )
    filler_a = DokkanCard(
        id=605, name="Filler A", element=22, categories=["Mission Execution"], category_ids=[97]
    )
    filler_b = DokkanCard(
        id=606, name="Filler B", element=20, categories=["Mission Execution"], category_ids=[97]
    )
    team = [team_dr_tank, team_cond_guard_unit, hp_dodge_nuker, super_ally, filler_a, filler_b]
    stage = BossStage(
        stage_id=17510034,
        event_id=1751,
        stage_name="Stage 3",
        event_name="All-Out",
        phases=[BossPhase(phase=1, element=20, estimated_sa_damage=4_200_000)],
    )

    assert is_slot1_viable(hp_dodge_nuker, stage, team=team) is False
    assert is_slot1_viable(team_cond_guard_unit, stage, team=team) is False
    assert is_slot1_viable(team_dr_tank, stage, team=team) is True
    assert calculate_slot1_anchor_weight(team_dr_tank, stage, team=team) > 0.0
    assert calculate_slot1_anchor_weight(team_cond_guard_unit, stage, team=team) == 0.0

    rec = TeamBuilder().build_team_plan(team, boss_stage=stage, friend_leader=team_dr_tank)
    assert rec.rotation_a.slot1.id == 602
    assert rec.rotation_b.slot1.id == 602
    con = Console(record=True, width=180)
    render_team_presentation(rec, console=con)
    for line in con.export_text().splitlines():
        if "Cond Shield Specialist" in line:
            assert "Guard" not in line

    extreme_stage = BossStage(
        stage_id=17510035,
        event_id=1751,
        stage_name="Extreme SA Stage",
        event_name="All-Out",
        phases=[BossPhase(phase=1, element=20, estimated_sa_damage=7_900_000)],
    )
    assert is_slot1_viable(team_dr_tank, extreme_stage, team=team) is False
    rec_ext = TeamBuilder().build_team_plan(
        team, boss_stage=extreme_stage, friend_leader=team_dr_tank
    )
    con_warn = Console(record=True, width=180)
    render_team_presentation(rec_ext, console=con_warn)
    assert "Slot 1 cannot tank peak SA itemless" in con_warn.export_text()

    ss_stage = BossStage.from_dict(
        {
            "stage_id": 17510034,
            "event_id": 1751,
            "stage_name": "Stage 3",
            "event_name": "Seriously Serious! All-Out Battles 2",
            "phases": [{"phase_index": 1, "element": 20, "estimated_sa_damage": 7_900_000}],
        }
    )
    assert ss_stage.max_item_slots == 0
    assert ss_stage.allow_support_memory is False
    rec_ss = TeamBuilder().build_team_plan(team, boss_stage=ss_stage, friend_leader=team_dr_tank)
    assert rec_ss.recommended_items == []
    con_ss = Console(record=True, width=180)
    render_team_presentation(rec_ss, console=con_ss)
    ss_txt = con_ss.export_text()
    assert "Disabled (Support Memory not allowed)" in ss_txt
    assert "Disabled (No-Item stage)" in ss_txt
    assert "no items allowed" in ss_txt

    revive_no_dr = DokkanCard(
        id=607,
        name="Guard Revive ZeroDR",
        element=22,
        rarity=4,
        passive_skill=(
            "*When HP is 50% or more*\n- Guards all attacks\n"
            "*When the character is KO'd*\n- Revives with HP fully recovered\n"
        ),
        categories=["Mission Execution"],
        category_ids=[97],
    )
    assert is_slot1_viable(revive_no_dr, extreme_stage, team=team) is False
