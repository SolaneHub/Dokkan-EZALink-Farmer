"""Regression tests for passive parsing, domains, transformations, and reversible exchange mechanics."""

from __future__ import annotations

from unittest.mock import patch

from dokkan_scouter.ai.combat.card_heuristics import (
    evaluate_kit_power,
)
from dokkan_scouter.ai.models.boss_models import (
    BossPhase,
    BossStage,
)
from dokkan_scouter.ai.models.card_models import CardForm, DokkanCard
from dokkan_scouter.ai.models.skill_models import LeaderSkillSpec, PassiveTags
from dokkan_scouter.ai.parsers.passive_parser import (
    parse_defense_mechanics,
    parse_dodge_percentage_from_text,
)
from dokkan_scouter.ai.solver.engine import DokkanConstraintSolver
from dokkan_scouter.core.catalogs.syncer import parse_passive_tags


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


def test_domain_guard_not_permanent_or_unconditional_on_1029441() -> None:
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


def test_reversible_exchange_before_receiving_and_buildup_dr_not_turn1_permanent() -> None:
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


def test_reversible_exchange_tag_switch_plan_renders_in_briefing() -> None:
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


def test_transformation_ids_resolution_and_math_side_a_vs_side_b_plan() -> None:
    from types import SimpleNamespace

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


def test_reversible_exchange_uses_switch_form_on_late_phases() -> None:
    from dokkan_scouter.ai.models.boss_models import BossPhase, BossStage
    from dokkan_scouter.ai.models.card_models import CardForm, DokkanCard
    from dokkan_scouter.ai.models.skill_models import PassiveTags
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
    from dokkan_scouter.ai.models.skill_models import PassiveTags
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
