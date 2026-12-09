"""Unit tests for asymmetric Friend Leader selection, Domain Clash penalty, UI & Lazy Box."""

from __future__ import annotations

from io import StringIO
from typing import Any

import pytest
from rich.console import Console

from dokkan_eza_link_farmer.ai.models.boss_models import BossPhase, BossStage
from dokkan_eza_link_farmer.ai.models.card_models import (
    CardForm,
    DokkanCard,
    LeaderSkillSpec,
    PassiveTags,
)
from dokkan_eza_link_farmer.ai.models.team_models import RotationPair
from dokkan_eza_link_farmer.ai.solver.engine import (
    DokkanConstraintSolver,
    compute_domain_clash_penalty,
)
from dokkan_eza_link_farmer.ai.solver.mission_solver import MissionBatch
from dokkan_eza_link_farmer.ai.solver.scoring import (
    compute_combined_lead_boost,
    evaluate_card,
    has_sufficient_combined_lead,
)
from dokkan_eza_link_farmer.ai.solver.team_builder import TeamRecommendation
from dokkan_eza_link_farmer.ui.team_presentation import render_team_presentation
from dokkan_eza_link_farmer.ui.wizards import extract_six_team_cards


def _make_card(
    cid: int,
    name: str,
    *,
    cats: list[str],
    cat_ids: list[int],
    lead_boost: int = 0,
    lead_cat_ids: list[int] | None = None,
    dr: int = 40,
    guard: bool = True,
    domain: bool = False,
    links: list[str] | None = None,
    defense: int = 13000,
) -> DokkanCard:
    ls = (
        LeaderSkillSpec(
            main_category_ids=lead_cat_ids if lead_cat_ids is not None else list(cat_ids),
            base_boost_pct=lead_boost,
            hp_stat_pct=float(lead_boost),
            atk_stat_pct=float(lead_boost),
            def_stat_pct=float(lead_boost),
        )
        if lead_boost > 0
        else None
    )
    passive = f"DEF +200%; reduces damage received by {dr}%"
    if guard:
        passive += "; Guards all attacks"
    if domain:
        passive += "; Creates a Domain"
    return DokkanCard(
        id=cid,
        name=name,
        rarity=5,
        element=10 + (cid % 5),
        card_class="Super",
        categories=cats,
        category_ids=cat_ids,
        links=links or ["Fierce Battle", "Prepared for Battle", "Kamehameha"],
        defense=defense,
        leader_spec=ls,
        passive_skill=passive,
        base_form=CardForm(
            form_id=cid,
            form_index=0,
            form_name=name,
            element=10 + (cid % 5),
            passive_skill_text=passive,
            passive_tags=PassiveTags(
                has_guard=guard,
                is_guard_permanent=guard,
                is_guard_unconditional=guard,
                permanent_dr_percent=dr,
                dr_base_percent=dr,
                has_domain=domain,
            ),
        ),
    )


def _endgame_stage() -> BossStage:
    return BossStage(
        stage_id=9001,
        event_id=900,
        stage_name="Asymmetric Test Stage",
        event_name="Red Zone",
        phases=[
            BossPhase(phase_index=1, element=3, estimated_sa_damage=1_400_000),
            BossPhase(phase_index=2, element=1, estimated_sa_damage=2_000_000),
            BossPhase(phase_index=3, element=4, estimated_sa_damage=2_500_000),
            BossPhase(phase_index=4, element=3, estimated_sa_damage=2_800_000),
        ],
    )


def test_combined_lead_boost_and_coverage_threshold() -> None:
    lead_150 = _make_card(1, "Lead 150", cats=["Cat A"], cat_ids=[10], lead_boost=150)
    lead_170 = _make_card(2, "Lead 170", cats=["Cat A"], cat_ids=[10], lead_boost=170)
    lead_200 = _make_card(3, "Lead 200", cats=["Cat A"], cat_ids=[10], lead_boost=200)
    lead_220 = _make_card(4, "Lead 220", cats=["Cat A"], cat_ids=[10], lead_boost=220)
    sub = _make_card(5, "Sub Unit", cats=["Cat A"], cat_ids=[10])

    assert compute_combined_lead_boost(sub, lead_150, lead_200) == (150.0, 200.0, 175.0)
    assert compute_combined_lead_boost(sub, lead_170, lead_220) == (170.0, 220.0, 195.0)
    assert has_sufficient_combined_lead(150.0, 200.0) is True
    assert has_sufficient_combined_lead(170.0, 220.0) is True
    assert has_sufficient_combined_lead(170.0, 170.0) is True
    assert has_sufficient_combined_lead(150.0, 150.0) is False
    assert has_sufficient_combined_lead(130.0, 220.0) is False

    ev_ok = evaluate_card(sub, lead_150, _endgame_stage(), friend_leader=lead_200)
    ev_bad = evaluate_card(sub, lead_150, _endgame_stage(), friend_leader=lead_150)
    assert ev_ok.score > -1000.0
    assert ev_ok.lead_boost_l == 150.0
    assert ev_ok.lead_boost_f == 200.0
    assert ev_bad.score == -1000.0


def test_asymmetric_unowned_friend_exempt_from_mission_and_allows_same_name() -> None:
    # Owned pool: 150% lead + 5 subs, all in "Mission Cat" (6x mission)
    owned_lead = _make_card(
        101,
        "Old 150 Lead",
        cats=["Shared Cat", "Mission Cat"],
        cat_ids=[10, 20],
        lead_boost=150,
        lead_cat_ids=[10],
    )
    subs = [
        _make_card(
            102 + i,
            f"Sub {i}",
            cats=["Shared Cat", "Mission Cat"],
            cat_ids=[10, 20],
            dr=55,
            guard=True,
        )
        for i in range(5)
    ]
    # Make Sub 0 share the exact name with the Friend Leader to verify Dokkan's friend same-name rule
    subs[0] = _make_card(
        102, "Hero Goku", cats=["Shared Cat", "Mission Cat"], cat_ids=[10, 20], dr=55, guard=True
    )
    owned_pool = [owned_lead, *subs]

    # Unowned Friend: 200% lead, NOT in "Mission Cat", shares name "Hero Goku" with Sub 0
    unowned_friend = _make_card(
        900,
        "Hero Goku",
        cats=["Shared Cat"],
        cat_ids=[10],
        lead_boost=200,
        lead_cat_ids=[10],
        dr=65,
        guard=True,
    )
    full_friend_pool = [*owned_pool, unowned_friend]

    batch = MissionBatch(missions=[], required_categories=[(6, "Mission Cat")])
    solver = DokkanConstraintSolver()
    res = solver.solve(
        owned_pool, _endgame_stage(), mission_batch=batch, friend_pool=full_friend_pool
    )

    assert res.leader.id == 101
    assert res.friend_leader is not None
    assert res.friend_leader.id == 900
    assert len(res.team_cards) == 6
    assert all("Mission Cat" in c.categories for c in res.team_cards)
    assert any(c.name == "Hero Goku" for c in res.team_cards)


def test_domain_clash_penalty_prefers_non_domain_friend() -> None:
    domain_lead = _make_card(
        201,
        "Domain Lead",
        cats=["Shared Cat"],
        cat_ids=[10],
        lead_boost=200,
        dr=55,
        guard=True,
        domain=True,
    )
    non_domain_friend = _make_card(
        202,
        "Non-Domain Friend",
        cats=["Shared Cat"],
        cat_ids=[10],
        lead_boost=200,
        dr=55,
        guard=True,
        domain=False,
    )
    subs = [
        _make_card(210 + i, f"Tank Sub {i}", cats=["Shared Cat"], cat_ids=[10], dr=55, guard=True)
        for i in range(5)
    ]
    pool = [domain_lead, non_domain_friend, *subs]

    assert (
        compute_domain_clash_penalty([domain_lead, domain_lead, *subs], domain_lead, domain_lead)
        == 40.0
    )
    assert (
        compute_domain_clash_penalty(
            [domain_lead, non_domain_friend, *subs], domain_lead, non_domain_friend
        )
        == 0.0
    )

    solver = DokkanConstraintSolver()
    res = solver.solve(pool, _endgame_stage(), forced_leader=None, friend_pool=pool)
    # Non-domain pair avoids the -40.0 double-domain penalty
    assert not (res.leader.id == 201 and res.effective_friend_leader.id == 201)


def test_briefing_renders_asymmetric_friend_boost_and_domain_warning_and_lazy_box_excludes_friend() -> (
    None
):
    lead_150 = _make_card(
        301,
        "Owned 150 Domain Lead",
        cats=["Shared Cat"],
        cat_ids=[10],
        lead_boost=150,
        dr=55,
        guard=True,
        domain=True,
    )
    friend_200 = _make_card(
        302,
        "Friend 200 Domain Carry",
        cats=["Shared Cat"],
        cat_ids=[10],
        lead_boost=200,
        dr=60,
        guard=True,
        domain=True,
    )
    friend_200.is_friend_leader = True
    subs = [
        _make_card(310 + i, f"Sub {i}", cats=["Shared Cat"], cat_ids=[10], dr=55, guard=True)
        for i in range(5)
    ]

    rot_a = RotationPair(
        slot1=lead_150,
        slot2=subs[0],
        shared_links=["Fierce Battle"],
        shared_ki_links=[],
        synergy_score=10.0,
    )
    rot_b = RotationPair(
        slot1=friend_200,
        slot2=subs[1],
        shared_links=["Fierce Battle"],
        shared_ki_links=[],
        synergy_score=10.0,
    )
    rec = TeamRecommendation(
        leader=lead_150,
        friend_leader=friend_200,
        rotation_a=rot_a,
        rotation_b=rot_b,
        floaters=subs[2:5],
        all_cards=[lead_150, *subs],
        tactical_analysis="Test",
        recommended_items=["Whis"],
        boss_stage=_endgame_stage(),
    )

    # Lazy Box must NEVER prompt ownership confirmation for friend_leader
    six_cards = extract_six_team_cards(rec)
    assert len(six_cards) == 6
    assert all(c.card_id != 302 for c in six_cards)

    buf = StringIO()
    con = Console(file=buf, width=160, force_terminal=False)
    render_team_presentation(rec, console=con)
    out = buf.getvalue()
    assert "Friend 200 Domain Carry" in out
    assert "[Friend]" in out
    assert "150+200%" in out
    assert "Domain" in out
    assert "blocks the second unit's Domain" in out


def test_mutually_exclusive_before_receiving_dr_and_after_receiving_guard_never_stack() -> None:
    """Pre-hit-only DR ('before receiving') and post-hit Guard ('after receiving') never stack."""
    from dokkan_eza_link_farmer.ai.combat.card_heuristics import get_defense_profile
    from dokkan_eza_link_farmer.ai.combat.damage_engine import calculate_damage_taken
    from dokkan_eza_link_farmer.ai.combat.stats_engine import compute_defense_profile
    from dokkan_eza_link_farmer.ai.solver.scoring import estimate_sot_defense

    passive_text = (
        "*Basic effect(s)*\n"
        "- ATK & DEF 200%\n"
        "- Great chance of evading enemy's attack\n"
        "- Damage reduction rate 15%\n"
        "*Before receiving an attack within the turn*\n"
        "- Damage reduction rate 35%\n"
        "*After receiving an attack*\n"
        "- Guards all attacks\n"
    )
    active_text = 'Awakens; creates the Domain "Illuminated World of Void" for 3 turns'

    class _FakeStatsClient:
        def get_card(
            self,
            card_id: int,
            region: str = "glb",
            force_refresh: bool = False,
            cache_only: bool = False,
        ) -> dict[str, Any] | None:
            _ = (region, force_refresh, cache_only)
            return {
                "id": card_id,
                "element": 11,
                "rarity": 5,
                "def_max": 8913,
                "passive_skill_description": passive_text,
            }

        def get_card_stats_with_hp(
            self,
            card_id: int,
            region: str = "glb",
            force_refresh: bool = False,
            cache_only: bool = False,
        ) -> dict[str, Any] | None:
            _ = (card_id, region, force_refresh, cache_only)
            return {"potential_def_55": 2000}

        def get_card_calculator_passive(
            self,
            card_id: int,
            region: str = "glb",
            force_refresh: bool = False,
            cache_only: bool = False,
        ) -> dict[str, Any] | None:
            _ = (card_id, region, force_refresh, cache_only)
            return {
                "variants": [
                    {
                        "variant": "base",
                        "rows": [
                            {
                                "exec_timing_type": 1,
                                "efficacy_type": 3,
                                "calc_option": 2,
                                "eff_value1": 200,
                                "eff_value2": 200,
                                "probability": 100,
                                "causality_rows": [],
                            },
                            {
                                "exec_timing_type": 1,
                                "efficacy_type": 13,
                                "calc_option": 2,
                                "eff_value1": 85,
                                "probability": 100,
                                "causality_rows": [],
                            },
                            {
                                "exec_timing_type": 1,
                                "efficacy_type": 13,
                                "calc_option": 2,
                                "eff_value1": 65,
                                "probability": 100,
                                "causality_rows": [],
                            },
                            {
                                "exec_timing_type": 7,
                                "efficacy_type": 78,
                                "calc_option": 0,
                                "eff_value1": 0,
                                "probability": 100,
                                "causality_rows": [{"causality_type": 24}],
                            },
                        ],
                    }
                ]
            }

        def get_link_skills_lv10(
            self,
            link_ids: list[int],
            region: str = "glb",
            force_refresh: bool = False,
            cache_only: bool = False,
        ) -> dict[int, dict[str, Any]]:
            _ = (link_ids, region, force_refresh, cache_only)
            return {}

    sp = compute_defense_profile(999051, lead_pct=200.0, client=_FakeStatsClient())
    assert sp.pre_hit_dr == 50.0
    assert sp.post_attack_dr == 15.0
    assert sp.pre_hit_guard is False
    assert sp.post_attack_guard is True

    ui_card = DokkanCard(
        id=999051,
        name="Goku (Ultra Instinct -Sign-)",
        element=11,
        element_name="Super TEQ",
        card_class="Super",
        rarity=5,
        defense=10913,
        categories=["Shared Cat"],
        category_ids=[10],
        passive_skill=passive_text,
        active_skill_effect=active_text,
        leader_spec=LeaderSkillSpec(
            main_category_ids=[10],
            extra_category_ids=[],
            base_boost_pct=200.0,
            extra_boost_pct=0.0,
        ),
    )
    prof = get_defense_profile(ui_card)
    assert prof.has_domain is True
    assert prof.permanent_dr == 15
    assert prof.permanent_dr_percent == 15
    assert prof.is_once_only_dr is True
    assert prof.has_on_hit_guard is True

    # Mirrored active-Domain leader triggers the elevated -55.0 clash penalty
    subs = [_make_card(800 + i, f"Sub {i}", cats=["Shared Cat"], cat_ids=[10]) for i in range(5)]
    assert compute_domain_clash_penalty([ui_card, *subs, ui_card], ui_card, ui_card) == 55.0

    # Verify simulated SA damage never stacks 50% DR with Guard on the same hit
    stage = BossStage(
        stage_id=9002,
        event_id=900,
        stage_name="Hard Single Phase",
        event_name="Red Zone",
        phases=[BossPhase(phase_index=1, element=23, estimated_sa_damage=3_000_000)],
    )
    ev = evaluate_card(ui_card, ui_card, stage)
    sot_def = estimate_sot_defense(ui_card, lead_pct=200.0)
    invalid_stacked_dmg = calculate_damage_taken(
        enemy_atk=3_000_000,
        type_matchup=0,
        has_passive_guard=True,
        dr_pct=50,
        def_stat=sot_def,
        is_super_vs_extreme=True,
    )
    assert ev.estimated_damage_taken is not None
    assert ev.estimated_damage_taken > invalid_stacked_dmg


def test_stage14_domain_leader_prefers_asymmetric_non_domain_friend() -> None:
    """Active-Domain leader with mutually exclusive DR/Guard pairs with a non-Domain Friend."""
    domain_lead = DokkanCard(
        id=901051,
        name="Domain UI Lead",
        element=11,
        element_name="Super TEQ",
        card_class="Super",
        rarity=5,
        defense=10913,
        categories=["Tournament Participants", "Shared Cat"],
        category_ids=[10, 91],
        passive_skill=(
            "*Basic effect(s)*\n"
            "- ATK & DEF 200%\n"
            "- Damage reduction rate 15%\n"
            "*Before receiving an attack within the turn*\n"
            "- Damage reduction rate 35%\n"
            "*After receiving an attack*\n"
            "- Guards all attacks\n"
        ),
        active_skill_effect='Awakens; creates the Domain "Void" for 3 turns',
        leader_spec=LeaderSkillSpec(
            main_category_ids=[10],
            extra_category_ids=[],
            base_boost_pct=200.0,
            extra_boost_pct=0.0,
        ),
    )
    strong_friend = _make_card(
        904071,
        "Unowned 220 Friend",
        cats=["Shared Cat"],
        cat_ids=[10],
        lead_boost=220,
        lead_cat_ids=[10],
        dr=50,
        guard=True,
        domain=False,
    )
    subs = [
        _make_card(
            902000 + i,
            f"TP Sub {i}",
            cats=["Tournament Participants", "Shared Cat"],
            cat_ids=[10, 91],
            dr=55,
            guard=True,
        )
        for i in range(5)
    ]
    owned_pool = [domain_lead, *subs]
    full_pool = [*owned_pool, strong_friend]
    batch = MissionBatch(missions=[], required_categories=[(6, "Tournament Participants")])

    solver = DokkanConstraintSolver()
    res = solver.solve(owned_pool, _endgame_stage(), mission_batch=batch, friend_pool=full_pool)
    assert res.leader.id == 901051
    assert res.effective_friend_leader.id == 904071


def test_sub_link_bonus_cannot_promote_fragile_unit_over_safer_sub() -> None:
    """Raw link count must not promote a lethal/fragile sub over a dramatically safer sub."""
    shared_links = [
        "Fierce Battle",
        "Super Saiyan",
        "Prepared for Battle",
        "Kamehameha",
        "Golden Warrior",
        "Saiyan Warrior Race",
    ]
    lead = _make_card(
        700,
        "Core Lead",
        cats=["Shared Cat"],
        cat_ids=[10],
        lead_boost=200,
        dr=55,
        guard=True,
        links=shared_links,
    )
    core_subs = [
        _make_card(
            701 + i,
            f"Core Tank {i}",
            cats=["Shared Cat"],
            cat_ids=[10],
            dr=55,
            guard=True,
            links=shared_links,
        )
        for i in range(4)
    ]
    fragile_battery = _make_card(
        710,
        "Fragile Link Battery",
        cats=["Shared Cat"],
        cat_ids=[10],
        dr=0,
        guard=False,
        links=shared_links,
    )
    safer_sub = _make_card(
        711,
        "Safe Low-Link Sub",
        cats=["Shared Cat"],
        cat_ids=[10],
        dr=40,
        guard=True,
        links=["Fierce Battle", "Shocking Speed"],
    )
    pool = [lead, *core_subs, fragile_battery, safer_sub]
    solver = DokkanConstraintSolver()
    res = solver.solve(pool, _endgame_stage(), forced_leader=lead, friend_pool=pool)
    team_ids = {c.id for c in res.team_cards}
    assert 711 in team_ids
    assert 710 not in team_ids


def test_optimize_rotations_keeps_forever_entrance_tank_stacker_friend_on_main_rotation() -> None:
    """Permanent Entrance Guard+DR stacker Friend is S1-viable and stays on main rotation."""
    from dokkan_eza_link_farmer.ai.combat.card_heuristics import is_slot1_viable
    from dokkan_eza_link_farmer.ai.combat.rotations import optimize_rotations_for_team

    stage = _endgame_stage()
    lead = _make_card(
        800,
        "Lead Unit",
        cats=["Shared Cat"],
        cat_ids=[10],
        lead_boost=200,
        lead_cat_ids=[10],
        dr=55,
        guard=True,
        links=["Fierce Battle", "Kamehameha", "Prepared for Battle"],
    )
    friend_tank = DokkanCard(
        id=801,
        name="Forever Entrance Tank Friend",
        element=13,
        element_name="Super STR",
        card_class="Super",
        rarity=5,
        defense=12081,
        categories=["Shared Cat", "Extra Cat"],
        category_ids=[10, 20],
        links=["Fierce Battle", "Kamehameha", "Legendary Power"],
        passive_skill=(
            "*Activates the Entrance Animation upon the character's entry*\n"
            "- {passiveImg:once}{passiveImg:forever}ATK & DEF 300%\n"
            "- {passiveImg:once}{passiveImg:forever}Damage reduction rate 30%\n"
            "- {passiveImg:once}{passiveImg:forever}Guards all attacks\n"
            "*Basic effect(s)*\n"
            "- ATK & DEF 258%\n"
        ),
        super_attack="Greatly raises DEF and causes colossal damage",
        leader_spec=LeaderSkillSpec(
            main_category_ids=[10],
            extra_category_ids=[20],
            base_boost_pct=170.0,
            extra_boost_pct=50.0,
        ),
        is_friend_leader=True,
    )
    assert is_slot1_viable(friend_tank, stage) is True

    solid_sub = _make_card(
        802,
        "Solid Partner",
        cats=["Shared Cat"],
        cat_ids=[10],
        dr=50,
        guard=True,
        links=["Fierce Battle", "Kamehameha", "Prepared for Battle"],
    )
    fragile_subs = [
        _make_card(
            810 + i,
            f"Fragile Attacker {i}",
            cats=["Shared Cat"],
            cat_ids=[10],
            dr=0,
            guard=False,
            links=["Fierce Battle", "Kamehameha", "Prepared for Battle", "Super Saiyan"],
        )
        for i in range(4)
    ]
    team_6 = [lead, solid_sub, *fragile_subs]
    rot_a, rot_b, floaters = optimize_rotations_for_team(
        team_6, boss_stage=stage, friend_leader=friend_tank
    )
    main_rot_ids = {rot_a.slot1.id, rot_a.slot2.id, rot_b.slot1.id, rot_b.slot2.id}
    floater_ids = {c.id for c in floaters}
    assert 801 in main_rot_ids
    assert 801 not in floater_ids


def test_briefing_distinguishes_1st_hit_vs_pre_attack_dr_label(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Briefing labels 'before receiving' DR as 1st-hit and 'before attacking' DR as pre-attack."""
    from dokkan_eza_link_farmer.ai.combat.stats_engine import StructuredDefenseProfile

    before_recv_card = DokkanCard(
        id=951,
        name="Before Recv Unit",
        element=14,
        element_name="Super PHY",
        card_class="Super",
        rarity=5,
        passive_skill="*Before receiving an attack within the turn*\n- Damage reduction rate 60%",
    )
    before_atk_card = DokkanCard(
        id=952,
        name="Before Atk Unit",
        element=13,
        element_name="Super STR",
        card_class="Super",
        rarity=5,
        passive_skill="*Before attacking*\n- Damage reduction rate 40%\n*After receiving an attack*\n- Guards all attacks",
    )
    subs = [_make_card(960 + i, f"Filler {i}", cats=["Shared Cat"], cat_ids=[10]) for i in range(4)]

    def _fake_compute(card_id: int, **_kw: Any) -> StructuredDefenseProfile:
        if card_id == 951:
            return StructuredDefenseProfile(
                base_def_55=10000,
                pre_attack_def=200000.0,
                post_attack_def=200000.0,
                pre_hit_dr=60.0,
                post_attack_dr=0.0,
                pre_hit_guard=False,
                post_attack_guard=False,
                dodge_chance=70.0,
                int_free_dodge=0.0,
                link_def_pct=0.0,
                temp_guard_turns=0,
                temp_dr_turns=0,
            )
        if card_id == 952:
            return StructuredDefenseProfile(
                base_def_55=10000,
                pre_attack_def=200000.0,
                post_attack_def=200000.0,
                pre_hit_dr=40.0,
                post_attack_dr=0.0,
                pre_hit_guard=False,
                post_attack_guard=True,
                dodge_chance=0.0,
                int_free_dodge=0.0,
                link_def_pct=0.0,
                temp_guard_turns=0,
                temp_dr_turns=0,
            )
        return StructuredDefenseProfile(
            base_def_55=0,
            pre_attack_def=0.0,
            post_attack_def=0.0,
            pre_hit_dr=0.0,
            post_attack_dr=0.0,
            pre_hit_guard=False,
            post_attack_guard=False,
            dodge_chance=0.0,
            int_free_dodge=0.0,
            link_def_pct=0.0,
            temp_guard_turns=0,
            temp_dr_turns=0,
        )

    monkeypatch.setattr(
        "dokkan_eza_link_farmer.ai.combat.stats_engine.compute_defense_profile", _fake_compute
    )
    rec = TeamRecommendation(
        leader=before_recv_card,
        friend_leader=before_recv_card,
        rotation_a=RotationPair(
            slot1=before_recv_card,
            slot2=before_atk_card,
            shared_links=[],
            shared_ki_links=[],
            synergy_score=5.0,
        ),
        rotation_b=RotationPair(
            slot1=subs[0], slot2=subs[1], shared_links=[], shared_ki_links=[], synergy_score=5.0
        ),
        floaters=subs[2:4],
        all_cards=[before_recv_card, before_atk_card, *subs],
        tactical_analysis="Test",
        boss_stage=_endgame_stage(),
    )
    buf = StringIO()
    con = Console(file=buf, width=160, force_terminal=False)
    render_team_presentation(rec, console=con)
    out = buf.getvalue()
    assert "DR 60% 1st-hit" in out
    assert "DR 40% pre-attack" in out


def test_weakest_link_scoring_prefers_balanced_team_over_top_heavy_lethal_floaters() -> None:
    """Balanced team cleanly outranks a top-heavy pair carrying lethal floaters, esp. under locks_slots."""
    from dokkan_eza_link_farmer.ai.solver.engine import (
        _compress_unit_surplus,
        compute_weakest_link_penalty,
    )
    from dokkan_eza_link_farmer.ai.solver.scoring import CandidateEvaluation

    dummy = _make_card(990, "Dummy", cats=["Shared Cat"], cat_ids=[10])

    def _ev(score: float, dmg: int) -> CandidateEvaluation:
        return CandidateEvaluation(
            card=dummy,
            score=score,
            lead_boost_pct=200.0,
            base_slot1_viable=dmg < 400_000,
            estimated_damage_taken=dmg,
        )

    balanced = [
        _ev(25.0, 350_000),
        _ev(25.0, 350_000),
        _ev(15.0, 600_000),
        _ev(10.0, 750_000),
        _ev(5.0, 900_000),
        _ev(0.0, 1_100_000),
        _ev(-10.0, 1_400_000),
    ]
    top_heavy = [
        _ev(120.0, 180_000),
        _ev(120.0, 180_000),
        _ev(15.0, 700_000),
        _ev(10.0, 880_000),
        _ev(-15.0, 2_800_000),
        _ev(-25.0, 2_400_000),
        _ev(-70.0, 3_050_000),
    ]

    for locks_slots in (False, True):
        bal_total = sum(
            _compress_unit_surplus(e.score) for e in balanced
        ) - compute_weakest_link_penalty(balanced, locks_slots=locks_slots)
        top_total = sum(
            _compress_unit_surplus(e.score) for e in top_heavy
        ) - compute_weakest_link_penalty(top_heavy, locks_slots=locks_slots)
        assert bal_total > top_total
    assert compute_weakest_link_penalty(top_heavy, locks_slots=True) > compute_weakest_link_penalty(
        top_heavy, locks_slots=False
    )


def test_conditional_forever_entrance_does_not_leak_into_unconditional_defense() -> None:
    """Ally/HP/enemy-gated {passiveImg:once}{passiveImg:forever} Entrance buffs do not leak to unconditional DR/Guard."""
    from dokkan_eza_link_farmer.ai.parsers.skill_parser import parse_passive_snapshot

    conditional_entrance = (
        '*Activates the Entrance Animation when there is another "Androids" Category ally '
        "on the team upon the character's entry*\n"
        "- {passiveImg:once}{passiveImg:forever}Damage reduction rate 30%\n"
        "- {passiveImg:once}{passiveImg:forever}Guards all attacks\n"
    )
    snap_cond = parse_passive_snapshot(conditional_entrance)
    assert snap_cond.permanent_dr == 0
    assert snap_cond.pre_hit_dr == 0
    assert snap_cond.pre_hit_guard is False
    assert snap_cond.is_guard_unconditional is False

    unconditional_entrance = (
        "*Activates the Entrance Animation upon the character's entry*\n"
        "- {passiveImg:once}{passiveImg:forever}Damage reduction rate 30%\n"
        "- {passiveImg:once}{passiveImg:forever}Guards all attacks\n"
    )
    snap_uncond = parse_passive_snapshot(unconditional_entrance)
    assert snap_uncond.permanent_dr == 30
    assert snap_uncond.pre_hit_dr == 30
    assert snap_uncond.pre_hit_guard is True
    assert snap_uncond.is_guard_unconditional is True


def test_no_selection_vs_result_or_briefing_score_divergence() -> None:
    """Sub scores in result.sub_evaluations match team-aware evaluation and briefing display."""
    stage = _endgame_stage()
    lead = _make_card(
        980,
        "TP Lead",
        cats=["Tournament Participants", "Shared Cat"],
        cat_ids=[10, 91],
        lead_boost=200,
        lead_cat_ids=[10],
        dr=50,
        guard=True,
    )
    team_cond_sub = DokkanCard(
        id=981,
        name="Team Cond TP Sub",
        element=11,
        element_name="Super TEQ",
        card_class="Super",
        rarity=5,
        defense=10500,
        categories=["Tournament Participants", "Shared Cat"],
        category_ids=[10, 91],
        links=["Fierce Battle", "Prepared for Battle"],
        passive_skill=(
            "*Basic effect(s)*\n"
            "- ATK & DEF 200%\n"
            '*When 4 or more "Tournament Participants" Category allies are on the team*\n'
            "- ATK & DEF 150%\n"
            "- Damage reduction rate 50%\n"
        ),
    )
    other_subs = [
        _make_card(
            982 + i,
            f"TP Tank {i}",
            cats=["Tournament Participants", "Shared Cat"],
            cat_ids=[10, 91],
            dr=50,
            guard=True,
        )
        for i in range(4)
    ]
    pool = [lead, team_cond_sub, *other_subs]
    solver = DokkanConstraintSolver()
    res = solver.solve(pool, stage, forced_leader=lead, friend_pool=pool)

    roster_7 = [*res.team_cards, res.effective_friend_leader]
    assert set(res.sub_evaluations.keys()) == {c.id for c in res.team_cards[1:]}
    for sub in res.team_cards[1:]:
        expected_ev = evaluate_card(
            sub,
            res.leader,
            stage,
            selected_team=roster_7,
            friend_leader=res.effective_friend_leader,
        )
        assert res.sub_evaluations[sub.id].score == expected_ev.score

    # Briefing renders the same team-aware score for team_cond_sub (not the teamless -90 score)
    teamless_ev = evaluate_card(
        team_cond_sub,
        res.leader,
        stage,
        selected_team=None,
        friend_leader=res.effective_friend_leader,
    )
    team_ev = res.sub_evaluations[team_cond_sub.id]
    assert team_ev.score > teamless_ev.score + 20.0

    rec = TeamRecommendation(
        leader=res.leader,
        friend_leader=res.effective_friend_leader,
        rotation_a=RotationPair(
            slot1=res.leader,
            slot2=team_cond_sub,
            shared_links=[],
            shared_ki_links=[],
            synergy_score=5.0,
        ),
        rotation_b=RotationPair(
            slot1=other_subs[0],
            slot2=other_subs[1],
            shared_links=[],
            shared_ki_links=[],
            synergy_score=5.0,
        ),
        floaters=other_subs[2:4],
        all_cards=res.team_cards,
        tactical_analysis="Test",
        boss_stage=stage,
    )
    buf = StringIO()
    con = Console(file=buf, width=160, force_terminal=False)
    render_team_presentation(rec, console=con)
    out = buf.getvalue()
    assert f"{team_ev.score:.1f}" in out


def test_forever_entrance_guard_dr_with_once_only_basic_dr_is_slot1_and_anchors_slot1() -> None:
    """1034071-like permanent Entrance Guard+30% DR with once-only basic 20% DR is S1=True and anchors Slot 1."""
    from dokkan_eza_link_farmer.ai.combat.card_heuristics import (
        get_defense_profile,
        is_slot1_viable,
    )
    from dokkan_eza_link_farmer.ai.combat.rotations import optimize_rotations_for_team

    stage = _endgame_stage()
    gohan_like = DokkanCard(
        id=99071,
        name="Forever Entrance Gohan",
        element=13,
        element_name="Super STR",
        card_class="Super",
        rarity=5,
        defense=12081,
        categories=["Shared Cat"],
        category_ids=[10],
        links=["Fierce Battle", "Kamehameha", "Legendary Power"],
        passive_skill=(
            "*Activates the Entrance Animation upon the character's entry*\n"
            "- {passiveImg:once}{passiveImg:forever}ATK & DEF 300%\n"
            "- {passiveImg:once}{passiveImg:forever}Damage reduction rate 30%\n"
            "- {passiveImg:once}{passiveImg:forever}Guards all attacks\n"
            "*Basic effect(s)*\n"
            "- ATK & DEF 258%\n"
            "- {passiveImg:once}Damage reduction rate 20%\n"
            "*When receiving an attack*\n"
            "- DEF 258%\n"
        ),
        super_attack="Greatly raises DEF and causes colossal damage",
        leader_spec=LeaderSkillSpec(
            main_category_ids=[10],
            extra_category_ids=[],
            base_boost_pct=220.0,
            extra_boost_pct=0.0,
        ),
        is_friend_leader=True,
    )
    prof = get_defense_profile(gohan_like)
    assert prof.pre_hit_guard is True
    assert prof.pre_hit_dr == 30
    assert prof.has_on_hit_defense is False
    assert prof.slot1_viable_base is True
    assert is_slot1_viable(gohan_like, stage) is True

    lead = _make_card(
        99000,
        "Non-S1 Lead",
        cats=["Shared Cat"],
        cat_ids=[10],
        lead_boost=200,
        dr=15,
        guard=False,
        links=["Fierce Battle", "Kamehameha"],
    )
    subs = [
        _make_card(
            99001 + i,
            f"Sub {i}",
            cats=["Shared Cat"],
            cat_ids=[10],
            dr=20,
            guard=False,
            links=["Fierce Battle", "Kamehameha"],
        )
        for i in range(5)
    ]
    rot_a, rot_b, _floaters = optimize_rotations_for_team(
        [lead, *subs], boss_stage=stage, friend_leader=gohan_like
    )
    assert 99071 in {rot_a.slot1.id, rot_b.slot1.id}


def test_load_catalog_pool_aborts_early_on_consecutive_403_and_raises_clear_error(
    tmp_path: Any,
) -> None:
    """load_catalog_pool aborts after 5 consecutive HTTP 403s instead of returning unhydrated stubs."""
    import os

    from dokkan_eza_link_farmer.ai.solver.team_builder import TeamBuilder
    from dokkan_eza_link_farmer.core.system_tools import AppPaths

    # Verify pytest autouse isolation keeps AppPaths away from real ~/.dokkan-farmer
    assert AppPaths.get_base_dir() != os.path.join(os.path.expanduser("~"), ".dokkan-farmer")

    class _BlockedDokkanDB:
        def __init__(self) -> None:
            self.cache_dir = str(tmp_path)
            self.last_http_status: int | None = None
            self.card_calls = 0

        def get_playable_catalog(self, **_kw: Any) -> list[dict[str, Any]]:
            return [{"id": 1000 + i, "name": f"Stub {i}"} for i in range(20)]

        def resolve_category_ids(self, *_a: Any, **_kw: Any) -> set[int]:
            return set()

        def get_card(self, _cid: int, **_kw: Any) -> dict[str, Any] | None:
            self.card_calls += 1
            self.last_http_status = 403
            return None

        def get_card_stats_with_hp(self, _cid: int, **_kw: Any) -> None:
            return None

        def get_card_calculator_passive(self, _cid: int, **_kw: Any) -> None:
            return None

        def get_link_skills_lv10(self, _ids: list[int], **_kw: Any) -> dict[int, Any]:
            return {}

    fake_db = _BlockedDokkanDB()
    with pytest.raises(RuntimeError, match="HTTP 403"):
        TeamBuilder.load_catalog_pool(fake_db)  # type: ignore[arg-type]
    assert fake_db.card_calls == 5


def test_dokkaninfo_fallback_parses_datajson_and_eza_into_dokkancard() -> None:
    """parse_dokkaninfo_datajson converts Dokkan Info :datajson into a full DokkanCard."""
    from dokkan_eza_link_farmer.ai.combat.card_heuristics import get_defense_profile
    from dokkan_eza_link_farmer.integrations.dokkandb.dokkaninfo_fallback import (
        parse_dokkaninfo_datajson,
    )

    base_data: dict[str, Any] = {
        "rarity": 5,
        "max_eza_step": 0,
        "transformations": [
            {"id": 1029051, "name": "Goku (UI -Sign-)", "element": "11", "def_max": 8913}
        ],
        "leader_skill": {
            "name": "Transcendent Divine Power",
            "description": '"Realm of Gods" Category Ki +3 and HP, ATK & DEF +170%',
        },
        "passive_skill": {
            "itemized_description": "*Basic effect(s)*\n- ATK & DEF 200%\n- Damage reduction rate 15%\n"
        },
        "active_skill": {
            "name": "Awakening",
            "effect_description": 'Awakens; creates the Domain "Illuminated World of Void"',
            "condition_description": "Starting from the 5th turn",
        },
        "links": [{"id": 47, "name": "Kamehameha"}, {"id": 109, "name": "Fierce Battle"}],
        "categories": [
            {"id": 6, "name": "Universe Survival Saga"},
            {"id": 91, "name": "Tournament Participants"},
        ],
        "super_attacks": [
            {"attack": {"description": "Raises DEF for 1 turn and causes colossal damage"}}
        ],
    }
    parsed = parse_dokkaninfo_datajson(1029051, base_data)
    assert parsed is not None
    card = DokkanCard.from_dokkandb(parsed)
    prof = get_defense_profile(card)
    assert card.name == "Goku (UI -Sign-)"
    assert card.element == 11
    assert card.links == ["Kamehameha", "Fierce Battle"]
    assert "Tournament Participants" in card.categories
    assert prof.has_domain is True
    assert prof.permanent_dr == 15


def test_stats_engine_returns_empty_profile_when_calculator_passive_missing() -> None:
    """When calculator_passive has no rows, compute_defense_profile returns empty profile for clean fallback."""
    from dokkan_eza_link_farmer.ai.combat.stats_engine import compute_defense_profile

    class _NoCalcClient:
        def get_card(
            self,
            card_id: int,
            region: str = "glb",
            force_refresh: bool = False,
            cache_only: bool = False,
        ) -> dict[str, Any] | None:
            _ = (region, force_refresh, cache_only)
            return {"id": card_id, "element": 11, "rarity": 5, "def_max": 8913}

        def get_card_stats_with_hp(
            self,
            card_id: int,
            region: str = "glb",
            force_refresh: bool = False,
            cache_only: bool = False,
        ) -> dict[str, Any] | None:
            _ = (card_id, region, force_refresh, cache_only)
            return None

        def get_card_calculator_passive(
            self,
            card_id: int,
            region: str = "glb",
            force_refresh: bool = False,
            cache_only: bool = False,
        ) -> dict[str, Any] | None:
            _ = (card_id, region, force_refresh, cache_only)
            return None

        def get_link_skills_lv10(
            self,
            link_ids: list[int],
            region: str = "glb",
            force_refresh: bool = False,
            cache_only: bool = False,
        ) -> dict[int, dict[str, Any]]:
            _ = (link_ids, region, force_refresh, cache_only)
            return {}

    sp = compute_defense_profile(999501, lead_pct=200.0, client=_NoCalcClient())
    assert sp.base_def_55 == 0
    assert sp.pre_attack_def == 0.0
    assert sp.post_attack_def == 0.0


def test_self_orb_changer_credits_orb_conditional_dr_in_simulation() -> None:
    """A self-orb-changer (e.g. TEQ Goku & Gohan) activates its orb-conditional DR in SA simulation."""
    lead = _make_card(
        99500, "Orb Lead", cats=["Shared Cat"], cat_ids=[10], lead_boost=200, dr=50, guard=True
    )
    common_passive = (
        "*Basic effect(s)*\n"
        "- Ki +3, ATK 259% and DEF 258%\n"
        "*10 or more Ki Spheres obtained*\n"
        "- {passiveImg:once}{passiveImg:forever}DEF 358%\n"
        "- {passiveImg:once}{passiveImg:forever}Damage reduction rate 58%\n"
    )
    changer_card = DokkanCard(
        id=99501,
        name="Full-Board Orb Changer",
        element=11,
        element_name="Super TEQ",
        card_class="Super",
        rarity=5,
        defense=8913,
        categories=["Shared Cat"],
        category_ids=[10],
        passive_skill=common_passive + "*Start of turn*\n- Changes Ki Spheres: All to TEQ & STR\n",
    )
    no_changer_card = DokkanCard(
        id=99502,
        name="No Orb Changer",
        element=11,
        element_name="Super TEQ",
        card_class="Super",
        rarity=5,
        defense=8913,
        categories=["Shared Cat"],
        category_ids=[10],
        passive_skill=common_passive,
    )
    stage = BossStage(
        stage_id=9950,
        event_id=995,
        stage_name="Orb Test Stage",
        event_name="Red Zone",
        phases=[BossPhase(phase_index=1, element=24, estimated_sa_damage=2_940_000)],
    )
    ev_chg = evaluate_card(changer_card, lead, stage)
    ev_no = evaluate_card(no_changer_card, lead, stage)
    assert ev_chg.estimated_damage_taken is not None
    assert ev_no.estimated_damage_taken is not None
    assert ev_chg.estimated_damage_taken < ev_no.estimated_damage_taken - 1_000_000
    assert ev_chg.score > ev_no.score + 30.0


def test_whenever_guard_activated_buildup_dr_is_not_credited_pre_hit() -> None:
    """'Whenever guard is activated: {passiveImg:forever}DR 16% (up to 48%)' is on-hit buildup, not pre-hit DR."""
    from dokkan_eza_link_farmer.ai.parsers.skill_parser import parse_passive_snapshot

    passive = (
        "*Basic effect(s)*\n"
        "- Ki +2 and ATK & DEF 160%\n"
        "- Guards all attacks\n"
        "*Whenever guard is activated*\n"
        "- {passiveImg:forever}Damage reduction rate 16% (up to 48%)\n"
    )
    snap = parse_passive_snapshot(passive)
    assert snap.permanent_dr == 0
    assert snap.pre_hit_dr == 0
    assert snap.has_on_hit_dr is True
    assert snap.has_on_hit_defense is True


def test_multi_enemy_guard_is_not_unconditional_pre_hit_guard() -> None:
    """'When facing 2 or more enemies: Guards all attacks' is enemy-conditional, not unconditional Guard."""
    from dokkan_eza_link_farmer.ai.parsers.skill_parser import parse_passive_snapshot

    passive = (
        "*Basic effect(s)*\n"
        "- Ki +3\n"
        "- ATK & DEF 180%\n"
        "*When facing 2 or more enemies*\n"
        "- Guards all attacks\n"
    )
    snap = parse_passive_snapshot(passive)
    assert snap.pre_hit_guard is False
    assert snap.is_guard_unconditional is False
    assert snap.enemy_conditional_guard is True
    assert snap.has_enemy_conditional_defense is True


def test_partial_category_mission_uses_flex_slots_and_non_strict_catalog_pool(
    tmp_path: Any,
) -> None:
    """A 4x Category mission must pick 4 matching cards + 2 strong flex subs, not 6x category."""
    from types import SimpleNamespace
    from typing import cast

    from dokkan_eza_link_farmer.ai.solver.team_builder import TeamBuilder

    stage = _endgame_stage()
    lead = _make_card(
        99701,
        "Flex USS Leader",
        cats=["Universe 11", "Universe Survival Saga"],
        cat_ids=[62, 6],
        lead_boost=220,
        lead_cat_ids=[6],
        dr=50,
        guard=True,
    )
    u11_subs = [
        _make_card(
            99702 + i,
            f"U11 Unit {i}",
            cats=["Universe 11", "Universe Survival Saga"],
            cat_ids=[62, 6],
            dr=20 if i < 3 else 0,
            guard=i < 3,
            defense=11000 if i < 3 else 5000,
        )
        for i in range(5)
    ]
    flex_tanks = [
        _make_card(
            99720 + i,
            f"Flex Tank {i}",
            cats=["Universe Survival Saga"],
            cat_ids=[6],
            dr=50,
            guard=True,
            defense=14000,
        )
        for i in range(2)
    ]
    mission = SimpleNamespace(
        summary="4x 'Universe 11'",
        required_categories=[(4, "Universe 11")],
        requires_rainbow=False,
        requires_all_super=False,
        requires_all_extreme=False,
    )
    res = DokkanConstraintSolver().solve(
        [lead, *u11_subs, *flex_tanks],
        stage,
        mission_batch=mission,
    )
    ids = {c.id for c in res.team_cards}
    u11_cnt = sum(1 for c in res.team_cards if "Universe 11" in c.categories)
    assert u11_cnt == 4
    assert {99720, 99721}.issubset(ids)

    class _StubDB:
        cache_dir = str(tmp_path)

        def get_playable_catalog(self, **_kw: object) -> list[dict[str, object]]:
            return [
                {"id": 1, "name": "U11 Card", "category_ids": [62], "open_at": "2020-01-01"},
                {"id": 2, "name": "Flex Meta Card", "category_ids": [6], "open_at": "2026-01-01"},
            ]

        def get_card(self, cid: int, **_kw: object) -> dict[str, object]:
            return {"id": cid, "name": f"Card {cid}", "category_ids": [62 if cid == 1 else 6]}

        def get_card_stats_with_hp(self, _cid: int, **_kw: object) -> None:
            return None

        def get_card_calculator_passive(self, _cid: int, **_kw: object) -> None:
            return None

        last_http_status = 200

    stub_db = cast("Any", _StubDB())
    strict_pool = TeamBuilder.load_catalog_pool(
        stub_db, category_ids=[62], strict_category_filter=True
    )
    flex_pool = TeamBuilder.load_catalog_pool(
        stub_db, category_ids=[62], strict_category_filter=False
    )
    assert {c.id for c in strict_pool} == {1}
    assert {c.id for c in flex_pool} == {1, 2}
