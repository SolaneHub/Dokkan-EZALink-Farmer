from __future__ import annotations

from unittest.mock import MagicMock

from dokkan_scouter.ai.models.boss_models import BossPhase, BossStage
from dokkan_scouter.ai.models.card_models import DokkanCard
from dokkan_scouter.ai.models.skill_models import LeaderSkillSpec
from dokkan_scouter.ai.solver.engine import DokkanConstraintSolver
from dokkan_scouter.ai.solver.mission_solver import ChallengeMission, MissionBatch


def _make_dummy_card(
    cid: int,
    name: str,
    categories: list[str],
    cat_ids: list[int],
    leader_spec: LeaderSkillSpec | None = None,
    leader_skill: str = "",
    element: int = 10,
    passive_skill: str = "Guards all attacks; damage reduction rate 50%",
) -> DokkanCard:
    c = DokkanCard(
        id=cid,
        name=name,
        subname=f"Title {name}",
        element=element,
        rarity=5,
        leader_skill=leader_skill,
        passive_skill=passive_skill,
        categories=categories,
        category_ids=cat_ids,
    )
    c.leader_spec = leader_spec
    return c


def test_leader_selection_disqualifies_leader_unable_to_cover_mission_categories() -> None:
    """Verify that a leader cannot be selected if the leader + its covered subs lack sufficient mission category cards."""
    # 220% leader leading category 1 ("Pure Saiyans"), but having 0 cards in category 2 ("Target: Goku")
    lead_spec_unrelated = LeaderSkillSpec(
        base_boost_pct=170.0,
        extra_boost_pct=50.0,
        main_category_ids=[1],
        extra_category_ids=[1],
    )
    unrelated_220_lead = _make_dummy_card(
        cid=1001,
        name="Unrelated 220% Leader",
        categories=["Pure Saiyans"],
        cat_ids=[1],
        leader_spec=lead_spec_unrelated,
    )

    # 5 subs covered by unrelated leader, all Pure Saiyans only
    unrelated_subs = [
        _make_dummy_card(
            cid=1010 + i,
            name=f"Pure Saiyan Sub {i}",
            categories=["Pure Saiyans"],
            cat_ids=[1],
        )
        for i in range(5)
    ]

    # 170% leader leading category 2 ("Target: Goku")
    lead_spec_tg = LeaderSkillSpec(
        base_boost_pct=170.0,
        extra_boost_pct=0.0,
        main_category_ids=[2],
        extra_category_ids=[],
    )
    tg_lead = _make_dummy_card(
        cid=2001,
        name="Target Goku Leader",
        categories=["Target: Goku"],
        cat_ids=[2],
        leader_spec=lead_spec_tg,
    )

    # 5 subs covered by Target: Goku leader
    tg_subs = [
        _make_dummy_card(
            cid=2010 + i,
            name=f"Target Goku Sub {i}",
            categories=["Target: Goku"],
            cat_ids=[2],
        )
        for i in range(5)
    ]

    pool = [unrelated_220_lead, *unrelated_subs, tg_lead, *tg_subs]

    # Mission requires 3 Target: Goku cards
    mission = ChallengeMission(
        id=999,
        name="Target Goku Mission",
        description='Clear once with at least 3 "Target: Goku" Category characters on your team!',
        categories=[(3, "Target: Goku")],
    )
    batch = MissionBatch(missions=[mission], required_categories=[(3, "Target: Goku")])

    mock_db = MagicMock()
    mock_db.get_category_leaders_map.return_value = {}
    mock_db.get_categories.return_value = [
        {"id": 1, "name": "Pure Saiyans"},
        {"id": 2, "name": "Target: Goku"},
    ]

    solver = DokkanConstraintSolver(dokkandb=mock_db)
    boss = BossStage(
        stage_id=1,
        event_id=1,
        stage_name="Boss",
        event_name="Event",
        phases=[BossPhase(atk=100000, estimated_sa_damage=500000)],
    )

    res = solver.solve(candidate_pool=pool, boss_stage=boss, mission_batch=batch)

    # Must select Target Goku Leader (2001), NOT the unrelated 220% leader (1001)
    assert res.team_cards[0].id == 2001
    tg_count = sum(1 for c in res.team_cards if "Target: Goku" in c.categories)
    assert tg_count >= 3


def test_leader_selection_prioritizes_200pct_category_lead_over_generic_220pct() -> None:
    """Verify that a 200% leader whose main category skill matches the mission category takes priority over a generic 220% leader."""
    # Generic 220% leader
    gen_spec = LeaderSkillSpec(
        base_boost_pct=170.0,
        extra_boost_pct=50.0,
        main_category_ids=[10],
        extra_category_ids=[],
    )
    gen_lead = _make_dummy_card(
        cid=3001,
        name="Generic 220 Lead",
        categories=["Category 10", "Androids/Cell Saga"],
        cat_ids=[10, 41],
        leader_spec=gen_spec,
    )

    # 200% Androids/Cell Saga leader (Category ID 41)
    android_spec = LeaderSkillSpec(
        base_boost_pct=170.0,
        extra_boost_pct=30.0,
        main_category_ids=[41],
        extra_category_ids=[41],
    )
    android_lead = _make_dummy_card(
        cid=4001,
        name="Androids/Cell Saga 200 Lead",
        categories=["Androids/Cell Saga"],
        cat_ids=[41],
        leader_spec=android_spec,
    )

    # 5 Androids/Cell Saga subs covered by BOTH leaders (belonging to 41 and 10)
    subs = [
        _make_dummy_card(
            cid=5010 + i,
            name=f"Android Sub {i}",
            categories=["Androids/Cell Saga", "Category 10"],
            cat_ids=[41, 10],
        )
        for i in range(5)
    ]

    pool = [gen_lead, android_lead, *subs]

    mission = ChallengeMission(
        id=998,
        name="Androids Mission",
        description='Clear with 6 "Androids/Cell Saga" Category characters on your team!',
        categories=[(6, "Androids/Cell Saga")],
    )
    batch = MissionBatch(missions=[mission], required_categories=[(6, "Androids/Cell Saga")])

    mock_db = MagicMock()
    mock_db.get_category_leaders_map.return_value = {}
    mock_db.get_categories.return_value = [
        {"id": 41, "name": "Androids/Cell Saga"},
        {"id": 10, "name": "Category 10"},
    ]

    solver = DokkanConstraintSolver(dokkandb=mock_db)
    boss = BossStage(
        stage_id=1,
        event_id=1,
        stage_name="Boss",
        event_name="Event",
        phases=[BossPhase(atk=100000, estimated_sa_damage=500000)],
    )

    res = solver.solve(candidate_pool=pool, boss_stage=boss, mission_batch=batch)

    # The 200% Androids/Cell Saga lead (4001) must be preferred because its main category skill leads Androids/Cell Saga
    assert res.team_cards[0].id == 4001
