"""Regression tests for leader skill parsing, leader selection monotonicity, and pool synergy."""

from __future__ import annotations

from dokkan_scouter.ai.combat.card_heuristics import (
    is_covered_by_leader,
)
from dokkan_scouter.ai.combat.rotations import optimize_rotations_for_team
from dokkan_scouter.ai.models.boss_models import (
    BossPhase,
    BossStage,
)
from dokkan_scouter.ai.models.card_models import DokkanCard
from dokkan_scouter.ai.models.skill_models import LeaderSkillSpec
from dokkan_scouter.ai.solver.engine import DokkanConstraintSolver
from dokkan_scouter.core.catalogs.syncer import parse_leader_spec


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


def test_select_leader_is_monotonic_on_self_ev_and_avoids_s1_false_inversion() -> None:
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


def test_select_leader_prefers_solid_6_plus_1_team_over_high_self_ev_with_negative_subs() -> None:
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


def test_rotation_ki_links_and_symmetric_team_conditional_leader_preference() -> None:
    """Expanded Ki links are recognized and owned 220% team-conditional Slot 1 leaders win symmetrically."""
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
