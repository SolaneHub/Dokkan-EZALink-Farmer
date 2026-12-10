"""Unit tests for structured Active Skill, Domain, Standby, Exchange, and Multi-Form 55% simulation."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    import pytest

from dokkan_eza_link_farmer.ai.combat.stats_engine import (
    StructuredCardMechanics,
    StructuredDefenseProfile,
    compute_multi_form_profiles,
    hydrate_defense_profiles,
)
from dokkan_eza_link_farmer.ai.models.boss_models import BossStage
from dokkan_eza_link_farmer.ai.models.card_models import CardForm, DokkanCard, LeaderSkillSpec
from dokkan_eza_link_farmer.ai.parsers.card_mechanics_parser import (
    infer_form_kind_and_turn,
    parse_active_skill_structured,
    parse_domain_structured,
    parse_standby_structured,
    score_structured_mechanics,
)
from dokkan_eza_link_farmer.ai.solver.engine import DokkanConstraintSolver


class _MultiFormStubClient:
    """Offline stub client implementing DokkanDBStatsProtocol for multi-form testing."""

    def __init__(
        self,
        cards: dict[int, dict[str, Any]],
        stats: dict[int, dict[str, Any]],
        passives: dict[int, dict[str, Any]],
    ) -> None:
        self._cards = cards
        self._stats = stats
        self._passives = passives

    def get_card(
        self,
        card_id: int,
        region: str = "glb",
        force_refresh: bool = False,
        cache_only: bool = False,
    ) -> dict[str, Any] | None:
        _ = (region, force_refresh, cache_only)
        return self._cards.get(card_id)

    def get_card_stats_with_hp(
        self,
        card_id: int,
        region: str = "glb",
        force_refresh: bool = False,
        cache_only: bool = False,
    ) -> dict[str, Any] | None:
        _ = (region, force_refresh, cache_only)
        return self._stats.get(card_id)

    def get_card_calculator_passive(
        self,
        card_id: int,
        region: str = "glb",
        force_refresh: bool = False,
        cache_only: bool = False,
    ) -> dict[str, Any] | None:
        _ = (region, force_refresh, cache_only)
        return self._passives.get(card_id)

    def get_link_skills_lv10(
        self,
        link_ids: list[int],
        region: str = "glb",
        force_refresh: bool = False,
        cache_only: bool = False,
    ) -> dict[int, dict[str, Any]]:
        _ = (link_ids, region, force_refresh, cache_only)
        return {}


def test_parse_active_skill_taunt_survive_ko_cleanse_giant() -> None:
    """Verifies structured Active Skill parsing across Taunt, Survive KO, Cleanse, and Giant Form."""
    frieza_raw = {
        "active_skill_name": "Golden Frieza's Pride",
        "active_skill_turn": 1,
        "active_skill_condition": "Can be activated (once only, be it before or after Reversible Exchange)",
        "active_skill_effect": "Ki +24, DEF +400% and directs enemy's attack towards the character for 1 turn",
        "active_skills_rows": [
            {"efficacy_type": 5, "calc_option": 0, "eff_val1": 24},
            {"efficacy_type": 2, "calc_option": 2, "eff_val1": 400},
            {"efficacy_type": 123, "calc_option": 0, "eff_val1": 0},
        ],
        "active_skill_causality_rows": [{"causality_type": 66, "cau_val1": 1}],
    }
    act_f = parse_active_skill_structured(frieza_raw)
    assert act_f is not None
    assert act_f.has_taunt is True
    assert act_f.def_boost_pct == 400
    assert act_f.is_reversible_exchange is True

    beast_raw = {
        "active_skill_name": "Special Beam Cannon",
        "active_skill_turn": 1,
        "active_skill_condition": "Can be activated starting from the 4th turn from the start of battle",
        "active_skill_effect": "DEF +100% for 1 turn; all allies survive K.O. attacks",
        "active_skills_rows": [
            {"efficacy_type": 2, "calc_option": 2, "eff_val1": 100},
            {"efficacy_type": 52, "calc_option": 0, "eff_val1": 0},
        ],
        "active_skill_causality_rows": [{"causality_type": 5, "cau_val1": 3}],
    }
    act_b = parse_active_skill_structured(beast_raw)
    assert act_b is not None
    assert act_b.min_turn == 4
    assert act_b.def_boost_pct == 100
    assert act_b.has_survive_ko is True

    piccolo_raw = {
        "active_skill_name": "Giant Form",
        "active_skill_turn": 1,
        "active_skill_condition": "Starting from the 3rd turn",
        "active_skill_effect": "Turns into Giant Form",
        "active_skills_rows": [{"efficacy_type": 79, "calc_option": 0, "eff_val1": 4025591}],
        "active_skill_causality_rows": [{"causality_type": 5, "cau_val1": 2}],
    }
    act_p = parse_active_skill_structured(piccolo_raw)
    assert act_p is not None
    assert act_p.is_giant_form is True
    assert act_p.transforms_to_card_id == 4025591
    assert act_p.min_turn == 3


def test_parse_domain_friendly_fire_and_conflict_scoring() -> None:
    """Infinite Zamasu domain penalizes Super Class teams and Domain conflicts."""
    zamasu_raw = {
        "active_skill_name": "Omnipresence",
        "active_skill_turn": 5,
        "active_skill_effect": "Creates the Domain 'Infinite Zamasu' for 5 turns",
        "active_skills_rows": [{"efficacy_type": 103, "calc_option": 0, "eff_val1": 4027231}],
        "active_skill_causality_rows": [
            {"causality_type": 58, "cau_val1": 0},
            {"causality_type": 2, "cau_val1": 70},
            {"causality_type": 55, "cau_val1": 4},
        ],
        "dokkan_field_id": 2,
        "dokkan_field_name": "Infinite Zamasu",
        "dokkan_field_description": "Increases damage received by Super Class enemies and allies by 30%",
    }
    act = parse_active_skill_structured(zamasu_raw)
    dom = parse_domain_structured(zamasu_raw)
    assert act is not None
    assert act.requires_no_domain is True
    assert act.min_turn == 5
    assert act.transforms_to_card_id == 4027231
    assert dom is not None
    assert dom.field_id == 2
    assert dom.duration_turns == 5
    assert dom.enemy_dmg_taken_pct == 30
    assert dom.ally_dmg_taken_pct == 30
    assert dom.affected_ally_class == "Super"

    # Friendly fire on Super Class leader + team Domain conflict
    delta_super, _, pens_super = score_structured_mechanics(
        active=act,
        domain=dom,
        standby=None,
        leader_class="Super",
        has_team_domain_conflict=True,
    )
    assert delta_super == -30.0
    assert any("Domain Friendly Fire" in p for p in pens_super)
    assert any("Domain Conflict" in p for p in pens_super)

    # Pure amplifier on Extreme Class leader without conflict
    delta_ext, cnts_ext, pens_ext = score_structured_mechanics(
        active=act,
        domain=dom,
        standby=None,
        leader_class="Extreme",
        has_team_domain_conflict=False,
    )
    assert delta_ext == 8.0
    assert any("Domain Amplifier" in c for c in cnts_ext)
    assert not pens_ext


def test_parse_standby_and_multi_form_hydration() -> None:
    """Standby + post-Standby transformation forms inherit 55% base stats and hydrate cleanly."""
    jiren_raw = {
        "id": 1029091,
        "name": "Jiren",
        "rarity": 5,
        "element": 10,
        "standby_skill_name": "Enters Standby Mode",
        "standby_skill_condition": "Can be activated starting from the 3rd turn from the character's entry turn",
        "standby_skill_effect": "Stands by for 5 turns, during which charge count increases by 1 per Ki Sphere",
        "transformation_ids": [4029101, 4029111],
    }
    st = parse_standby_structured(jiren_raw, [4029101, 4029111])
    assert st is not None
    assert st.min_turn == 3
    assert st.duration_turns == 5
    assert st.standby_form_id == 4029101
    assert st.has_charge_nuke is True

    kind1, turn1 = infer_form_kind_and_turn(
        form_id=4029101,
        form_index=1,
        form_name="Jiren",
        base_card_name="Jiren",
        active=None,
        domain=None,
        standby=st,
    )
    kind2, turn2 = infer_form_kind_and_turn(
        form_id=4029111,
        form_index=2,
        form_name="Jiren (Full Power)",
        base_card_name="Jiren",
        active=None,
        domain=None,
        standby=st,
    )
    assert (kind1, turn1) == ("standby", 3)
    assert (kind2, turn2) == ("transformation", 5)

    stub = _MultiFormStubClient(
        cards={
            1029091: jiren_raw,
            4029101: {"id": 4029101, "name": "Jiren", "rarity": 5, "element": 10},
            4029111: {"id": 4029111, "name": "Jiren (Full Power)", "rarity": 5, "element": 10},
        },
        stats={
            1029091: {"card_id": 1029091, "def_table_max": {"55": 11_125}},
            # 4029101 intentionally missing stats to verify fallback_base_def_55 inheritance
            4029111: {"card_id": 4029111, "def_table_max": {"55": 11_125}},
        },
        passives={
            1029091: {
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
                                "causality_rows": [],
                            },
                            {
                                "exec_timing_type": 1,
                                "efficacy_type": 13,
                                "calc_option": 2,
                                "eff_value1": 50,
                                "causality_rows": [],
                            },
                        ],
                    }
                ]
            },
            4029101: {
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
                                "causality_rows": [],
                            },
                            {
                                "exec_timing_type": 1,
                                "efficacy_type": 13,
                                "calc_option": 2,
                                "eff_value1": 30,
                                "causality_rows": [],
                            },
                        ],
                    }
                ]
            },
            4029111: {
                "variants": [
                    {
                        "variant": "base",
                        "rows": [
                            {
                                "exec_timing_type": 1,
                                "efficacy_type": 3,
                                "calc_option": 2,
                                "eff_value1": 300,
                                "eff_value2": 300,
                                "causality_rows": [],
                            },
                            {
                                "exec_timing_type": 1,
                                "efficacy_type": 13,
                                "calc_option": 2,
                                "eff_value1": 40,
                                "causality_rows": [],
                            },
                        ],
                    }
                ]
            },
        },
    )
    assert hydrate_defense_profiles([1029091], include_transformations=True, client=stub) == 3
    profs = compute_multi_form_profiles(1029091, lead_pct=200.0, client=stub, cache_only=True)
    assert set(profs.keys()) == {1029091, 4029101, 4029111}
    assert profs[4029101].base_def_55 == 11_125
    assert profs[4029101].pre_hit_dr == 70.0
    assert profs[4029111].pre_hit_dr == 60.0


def test_solver_uses_unlocked_transformed_form_in_late_phases(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """In Phase 3+, solver simulates damage using the unlocked transformed form's 55% profile."""
    base_prof = StructuredDefenseProfile(
        base_def_55=12_000,
        pre_attack_def=200_000.0,
        post_attack_def=300_000.0,
        pre_hit_dr=20.0,
        post_attack_dr=20.0,
        pre_hit_guard=False,
        post_attack_guard=False,
        dodge_chance=0.0,
        int_free_dodge=0.0,
        link_def_pct=0.0,
        temp_guard_turns=0,
        temp_dr_turns=0,
    )
    trans_prof = StructuredDefenseProfile(
        base_def_55=12_000,
        pre_attack_def=400_000.0,
        post_attack_def=800_000.0,
        pre_hit_dr=70.0,
        post_attack_dr=70.0,
        pre_hit_guard=True,
        post_attack_guard=True,
        dodge_chance=0.0,
        int_free_dodge=0.0,
        link_def_pct=0.0,
        temp_guard_turns=0,
        temp_dr_turns=0,
    )

    def _fake_struct(*_a: object, **_kw: object) -> StructuredDefenseProfile:
        return base_prof

    def _fake_mech(*_a: object, **_kw: object) -> StructuredCardMechanics:
        return StructuredCardMechanics(transformation_ids=(4099991,))

    def _fake_multi(*_a: object, **_kw: object) -> dict[int, StructuredDefenseProfile]:
        return {1099991: base_prof, 4099991: trans_prof}

    monkeypatch.setattr(
        "dokkan_eza_link_farmer.ai.solver.scoring._try_structured_profile", _fake_struct
    )
    monkeypatch.setattr("dokkan_eza_link_farmer.ai.solver.scoring._try_card_mechanics", _fake_mech)
    monkeypatch.setattr(
        "dokkan_eza_link_farmer.ai.solver.scoring._try_multi_form_profiles", _fake_multi
    )

    card = DokkanCard(
        id=1099991,
        name="Transforming Hero",
        rarity=5,
        element=10,
        category_ids=[1],
        leader_spec=LeaderSkillSpec(main_category_ids=[1], base_boost_pct=200.0),
        passive_skill="ATK & DEF +200%; reduces damage received by 20%",
        transformations=[
            CardForm(form_id=4099991, form_index=1, form_name="Transformed Hero", min_turn=5)
        ],
    )
    stage = BossStage.from_dict(
        {
            "stage_id": 1,
            "event_id": 1,
            "stage_name": "3-Phase Boss",
            "event_name": "SMB",
            "phases": [
                {"phase_index": 1, "element": 10, "atk": 300_000, "estimated_sa_damage": 800_000},
                {"phase_index": 2, "element": 10, "atk": 500_000, "estimated_sa_damage": 1_200_000},
                {
                    "phase_index": 3,
                    "element": 10,
                    "atk": 1_000_000,
                    "estimated_sa_damage": 4_000_000,
                },
            ],
        }
    )
    ev = DokkanConstraintSolver().evaluate_card(card, card, boss_stage=stage)
    # In F3 (Turn ~5), transformed form (Guard + 70% DR + 400k DEF) takes [(4M * 0.8 * 0.3) - 400k] * 0.5 = 280k!
    # Without multi-form, base form (20% DR, no Guard, 200k DEF) would have taken 3.0M!
    assert ev.estimated_damage_taken is not None
    assert ev.estimated_damage_taken < 800_000


def test_finish_skill_parsed_and_scored_from_standby_form_json() -> None:
    """Finish Skill fields stored on the Standby 40xxxxx form JSON are hydrated and scored."""
    from dokkan_eza_link_farmer.ai.combat.stats_engine import compute_card_mechanics

    gt_duo_base = {
        "id": 1025771,
        "name": "Goku (GT) & Super Saiyan 4 Vegeta",
        "rarity": 5,
        "element": 13,
        "standby_skill_name": "Enters Standby Mode",
        "standby_skill_condition": "Starting from the 4th turn from the start of battle",
        "standby_skill_effect": "Stands by for 5 turns",
        "transformation_ids": [4025781],
    }
    standby_vegeta_form = {
        "id": 4025781,
        "name": "Super Saiyan Vegeta (GT)",
        "finish_skill_names": ["Super Ultra Spirit Bomb"],
        "finish_skill_conditions": [
            "Activated when the character's Revival Skill is activated (once only)"
        ],
        "finish_skill_effects": [
            (
                "Counters with super-intense power against the enemy who KO'd the character; "
                "raises allies' ATK & DEF by 30% for 2 turns"
            )
        ],
    }
    stub = _MultiFormStubClient(
        cards={1025771: gt_duo_base, 4025781: standby_vegeta_form},
        stats={},
        passives={},
    )
    mech = compute_card_mechanics(1025771, client=stub, cache_only=True)
    assert mech is not None
    assert mech.standby is not None
    assert mech.standby.finish_skill_names == ("Super Ultra Spirit Bomb",)
    assert mech.standby.has_revive_counter is True
    assert mech.standby.finish_support_pct == 30

    delta, counters, _ = score_structured_mechanics(
        active=None,
        domain=None,
        standby=mech.standby,
        leader_class="Super",
        standby_dr=50.0,
    )
    assert delta == 22.0
    assert any("Finish Skill Revive Counter" in c for c in counters)


def test_unit_super_attack_separated_from_base_sa_and_requires_partner() -> None:
    """Unit SA effects do not leak into unconditional base SATags and unlock only with valid partner."""
    from dokkan_eza_link_farmer.ai.combat.synergy import calculate_link_synergy
    from dokkan_eza_link_farmer.ai.parsers.card_mechanics_parser import unit_sa_partner_matches

    raw_unit_card = {
        "id": 1028321,
        "name": "Gohan (Beast)",
        "rarity": 5,
        "element": 13,
        "category_names": ["Super Heroes"],
        "category_ids": [88],
        "link_skill_name_1": "Fierce Battle",
        "link_skill_name_2": "Shocking Speed",
        "passive_skill_description": "*Basic effect(s)*\n- ATK & DEF 250%\n- Guards all attacks",
        "special_styles": ["Normal", "Hyper", "Condition"],
        "special_names": ["Demon Flash", "Blast Wave", "Master and Disciple Special Beam Cannon"],
        "special_descriptions": [
            "Raises ATK for 1 turn and causes colossal damage to enemy",
            "Raises ATK for 1 turn and causes mega-colossal damage to enemy",
            "Raises DEF, causes mega-colossal damage to enemy and raises allies' ATK & DEF by 30% for 1 turn; disables enemy's action once within the turn",
        ],
        "causality_descriptions": [
            None,
            None,
            'Activated when Ki is 18 or more with an ally whose name includes "Piccolo" (Demon King and Majin Buu excluded) attacking in the same turn',
        ],
    }
    beast = DokkanCard.from_dokkandb(raw_unit_card)
    # Permanent DEF stack exists ONLY on the Unit SA, not on 12/18-Ki base SAs
    assert beast.has_stacking_def is False
    assert len(beast.unit_super_attacks) == 1
    usa = beast.unit_super_attacks[0]
    assert usa.stacks_def is True
    assert usa.has_action_break is True
    assert usa.ally_support_pct == 30

    piccolo = DokkanCard(
        id=1025591,
        name="Piccolo (Power Awakening)",
        element=11,
        categories=["Super Heroes"],
        category_ids=[88],
        links=["Fierce Battle", "Shocking Speed"],
    )
    dk_piccolo = DokkanCard(
        id=1017781,
        name="Demon King Piccolo (Elder)",
        element=21,
        categories=["Super Heroes"],
        category_ids=[88],
        links=["Fierce Battle", "Shocking Speed"],
    )
    assert unit_sa_partner_matches(usa, beast, piccolo) is True
    assert unit_sa_partner_matches(usa, beast, dk_piccolo) is False

    syn_valid, _, _ = calculate_link_synergy(beast, piccolo)
    syn_excluded, _, _ = calculate_link_synergy(beast, dk_piccolo)
    assert syn_valid > syn_excluded

    lead = DokkanCard(
        id=9991,
        name="Super Heroes Lead",
        element=10,
        categories=["Super Heroes"],
        category_ids=[88],
        leader_spec=LeaderSkillSpec(main_category_ids=[88], base_boost_pct=200.0),
    )
    solver = DokkanConstraintSolver()
    ev_with_piccolo = solver.evaluate_card(beast, lead, selected_team=[lead, beast, piccolo])
    ev_with_excluded = solver.evaluate_card(beast, lead, selected_team=[lead, beast, dk_piccolo])
    assert ev_with_piccolo.score > ev_with_excluded.score
    assert any("Unit Super Attack" in c for c in ev_with_piccolo.counter_points)


def test_ex_super_attack_separated_from_base_sa_and_scored_structurally() -> None:
    """EX Super Attack ('causes ultimate damage') is separated from base 12/18-Ki tags and scored."""
    from dokkan_eza_link_farmer.ai.combat.stats_engine import compute_defense_profile

    raw_ex_card = {
        "id": 1032811,
        "name": "Tamagami Number One",
        "rarity": 4,
        "element": 14,
        "category_names": ["DAIMA"],
        "category_ids": [99],
        "passive_skill_description": "*Basic effect(s)*\n- ATK & DEF 250%\n- Damage reduction rate 40%",
        "special_names": ["Tamagami Strike", "Ultimate Tamagami Finisher"],
        "special_descriptions": [
            "Greatly raises ATK for 1 turn and causes supreme damage to enemy",
            "Greatly raises DEF, causes ultimate damage to all enemies; evades enemy's attack for 1 turn (including Super Attack)",
        ],
    }
    card = DokkanCard.from_dokkandb(raw_ex_card)
    assert card.has_stacking_def is False
    assert card.has_aoe is False
    stub = _MultiFormStubClient(
        cards={1032811: raw_ex_card},
        stats={1032811: {"def_table_max": {"55": 10_000}}},
        passives={
            1032811: {
                "variants": [
                    {
                        "variant": "base",
                        "rows": [
                            {
                                "exec_timing_type": 1,
                                "efficacy_type": 2,
                                "calc_option": 2,
                                "eff_value1": 250,
                                "causality_rows": [],
                            }
                        ],
                    }
                ]
            }
        },
    )
    assert compute_defense_profile(1032811, lead_pct=200.0, client=stub).sa_def_raise_pct == 0.0
    assert card.ex_super_attack is not None
    assert card.ex_super_attack.stacks_def is True
    assert card.ex_super_attack.is_aoe is True
    assert card.ex_super_attack.has_guaranteed_dodge_turn is True

    lead = DokkanCard(
        id=9992,
        name="DAIMA Lead",
        element=14,
        categories=["DAIMA"],
        category_ids=[99],
        leader_spec=LeaderSkillSpec(main_category_ids=[99], base_boost_pct=200.0),
    )
    ev = DokkanConstraintSolver().evaluate_card(card, lead)
    assert any("EX Super Attack" in c for c in ev.counter_points)
