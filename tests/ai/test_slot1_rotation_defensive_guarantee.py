from dokkan_eza_link_farmer.ai.combat.rotations import (
    evaluate_rotation_pair,
    optimize_rotations_for_team,
)
from dokkan_eza_link_farmer.ai.models.boss_models import BossPhase, BossStage
from dokkan_eza_link_farmer.ai.models.card_models import DokkanCard
from dokkan_eza_link_farmer.ai.solver.engine import DokkanConstraintSolver
from dokkan_eza_link_farmer.ai.solver.formatters import generate_deterministic_tactical_guide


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
