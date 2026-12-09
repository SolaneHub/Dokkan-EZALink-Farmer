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
