"""Black-box contract tests for modular synergy and TeamBuilder architecture.

Validates that:
- ai/synergy.py functions are pure, deterministic, and compute link and rotation synergy correctly.
- TeamBuilder delegates build_team to solver + synergy cleanly.
"""

from __future__ import annotations

from unittest.mock import patch

import pytest

from dokkan_eza_link_farmer.ai.combat.rotations import (
    evaluate_rotation_pair,
    optimize_rotations_for_team,
)
from dokkan_eza_link_farmer.ai.combat.synergy import calculate_link_synergy, check_type_matchup
from dokkan_eza_link_farmer.ai.models.boss_models import BossPhase, BossStage
from dokkan_eza_link_farmer.ai.models.card_models import (
    CardForm,
    DokkanCard,
    LeaderSkillSpec,
    PassiveTags,
    SATags,
)
from dokkan_eza_link_farmer.ai.models.team_models import RotationPair, TeamRecommendation
from dokkan_eza_link_farmer.ai.solver.team_builder import TeamBuilder, build_team


@pytest.fixture
def sample_cards() -> list[DokkanCard]:
    spec = LeaderSkillSpec(
        main_category_ids=[17],
        base_boost_pct=170.0,
        extra_boost_pct=30.0,
    )
    c1 = DokkanCard(
        id=101,
        name="Goku",
        element=10,
        leader_skill="Pure Saiyans Ki +3, Stats +170%",
        leader_spec=spec,
        links=["Super Saiyan", "Prepared for Battle", "Fierce Battle"],
        categories=["Pure Saiyans"],
        category_ids=[17],
        base_form=CardForm(
            form_id=101,
            form_name="Goku",
            element=10,
            passive_tags=PassiveTags(slot1_viable=True, has_guard=True, dr_base_percent=50),
            sa_tags=SATags(stacks_def=True),
        ),
    )
    c2 = DokkanCard(
        id=102,
        name="Vegeta",
        element=11,
        links=["Super Saiyan", "Prepared for Battle", "Royal Lineage"],
        categories=["Pure Saiyans"],
        category_ids=[17],
        base_form=CardForm(
            form_id=102,
            form_name="Vegeta",
            element=11,
            passive_tags=PassiveTags(slot1_viable=False, dr_base_percent=30),
            sa_tags=SATags(raise_def_turns=1),
        ),
    )
    c3 = DokkanCard(
        id=103,
        name="Gohan",
        element=12,
        links=["Super Saiyan", "Fierce Battle"],
        categories=["Pure Saiyans"],
        category_ids=[17],
    )
    c4 = DokkanCard(
        id=104,
        name="Trunks",
        element=13,
        links=["Super Saiyan", "Prepared for Battle"],
        categories=["Pure Saiyans"],
        category_ids=[17],
    )
    c5 = DokkanCard(
        id=105,
        name="Piccolo",
        element=14,
        links=["Fierce Battle"],
        categories=["Pure Saiyans"],
        category_ids=[17],
    )
    c6 = DokkanCard(
        id=106,
        name="Krillin",
        element=10,
        links=["Fierce Battle"],
        categories=["Pure Saiyans"],
        category_ids=[17],
    )
    return [c1, c2, c3, c4, c5, c6]


class TestSynergyPureEngine:
    def test_calculate_link_synergy_pure_and_deterministic(
        self, sample_cards: list[DokkanCard]
    ) -> None:
        c1, c2 = sample_cards[0], sample_cards[1]
        score1, shared1, ki1 = calculate_link_synergy(c1, c2)
        score2, shared2, ki2 = calculate_link_synergy(c1, c2)

        assert score1 == score2
        assert shared1 == shared2 == ["Prepared for Battle", "Super Saiyan"]
        assert ki1 == ki2 == ["Prepared for Battle"]
        assert score1 > 0.0

    def test_same_card_or_same_name_returns_zero(self, sample_cards: list[DokkanCard]) -> None:
        c1 = sample_cards[0]
        c1_clone = DokkanCard(id=999, name="Goku", element=10)
        assert calculate_link_synergy(c1, c1) == (0.0, [], [])
        assert calculate_link_synergy(c1, c1_clone) == (0.0, [], [])

    def test_evaluate_rotation_pair_places_tank_in_slot1(
        self, sample_cards: list[DokkanCard]
    ) -> None:
        c1, c2 = sample_cards[0], sample_cards[1]
        rot = evaluate_rotation_pair(c2, c1)
        assert isinstance(rot, RotationPair)
        assert rot.slot1.id == c1.id
        assert rot.slot2.id == c2.id
        assert rot.synergy_score > 0.0

    def test_optimize_rotations_for_team(self, sample_cards: list[DokkanCard]) -> None:
        rot_a, rot_b, floaters = optimize_rotations_for_team(sample_cards)
        assert isinstance(rot_a, RotationPair)
        assert isinstance(rot_b, RotationPair)
        assert len(floaters) == 2
        rot_ids = {rot_a.slot1.id, rot_a.slot2.id, rot_b.slot1.id, rot_b.slot2.id}
        floater_ids = {f.id for f in floaters}
        assert rot_ids.isdisjoint(floater_ids)
        assert len(rot_ids | floater_ids) == 6

    def test_check_type_matchup(self) -> None:
        assert check_type_matchup(0, 3) == 1  # AGL vs STR
        assert check_type_matchup(0, 1) == -1  # AGL vs TEQ
        assert check_type_matchup(0, 0) == 0  # AGL vs AGL


class TestSynergyEdgeCases:
    def test_synergy_none_links_and_same_name_safety(self, sample_cards: list[DokkanCard]) -> None:
        from typing import Any, cast

        c_none1 = DokkanCard(id=201, name="Mock Goku", element=0, links=cast("Any", None))
        c_none2 = DokkanCard(id=202, name="Mock Vegeta", element=1, links=cast("Any", None))
        score, shared, ki = calculate_link_synergy(c_none1, c_none2)
        assert score == 0.0
        assert shared == []
        assert ki == []

        # Same name unit link score with leader is 0.0
        from dokkan_eza_link_farmer.ai.combat.synergy import rate_sub_unit

        lead = sample_cards[0]
        sub_same_name = DokkanCard(
            id=302,
            name="Goku",
            element=10,
            category_ids=[17],
            links=["Super Saiyan", "Prepared for Battle"],
        )
        sub_diff_name = DokkanCard(
            id=303,
            name="Vegeta",
            element=10,
            category_ids=[17],
            links=["Super Saiyan", "Prepared for Battle"],
        )
        rate_same = rate_sub_unit(sub_same_name, lead)
        rate_diff = rate_sub_unit(sub_diff_name, lead)
        assert rate_diff > rate_same


class TestTeamBuilderDelegationContracts:
    def test_team_builder_build_team_contract(self, sample_cards: list[DokkanCard]) -> None:
        boss = BossStage(
            stage_id=1,
            event_id=1,
            stage_name="Test Boss",
            event_name="Test Event",
            phases=[BossPhase(phase_index=1, hp=1000000)],
        )
        tb = TeamBuilder()
        rec, shortlist = tb.build_team(
            candidate_pool=sample_cards,
            boss_stage=boss,
        )
        assert isinstance(rec, TeamRecommendation)
        assert len(rec.all_cards) == 6
        assert isinstance(shortlist, list)

        rec_mod, shortlist_mod = build_team(
            candidate_pool=sample_cards,
            boss_stage=boss,
        )
        assert isinstance(rec_mod, TeamRecommendation)
        assert len(rec_mod.all_cards) == 6
        assert isinstance(shortlist_mod, list)


class TestSynergyAndAdvisorAdversarialHardening:
    def test_evaluate_rotation_pair_symmetric_tiebreaking_between_lrs(self) -> None:
        # Two LRs with identical defense priority (0.0), but different kit power
        lr_low_kit = DokkanCard(id=501, name="LR Low", rarity=5, element=0)
        lr_high_kit = DokkanCard(id=502, name="LR High", rarity=5, element=1)

        # Mock kit power on synergy helper
        def _mock_kit_power(c: DokkanCard) -> tuple[float, dict[str, str]]:
            return (200.0, {}) if c.id == 502 else (50.0, {})

        with patch(
            "dokkan_eza_link_farmer.ai.combat.rotations.evaluate_kit_power",
            side_effect=_mock_kit_power,
        ):
            # Symmetrical test: order of arguments should NOT change who is Slot 1
            rot1 = evaluate_rotation_pair(lr_low_kit, lr_high_kit)
            rot2 = evaluate_rotation_pair(lr_high_kit, lr_low_kit)

        assert rot1.slot1.id == 502
        assert rot1.slot2.id == 501
        assert rot2.slot1.id == 502
        assert rot2.slot2.id == 501

    def test_from_dict_accepts_already_hydrated_instances(
        self, sample_cards: list[DokkanCard]
    ) -> None:
        card = sample_cards[0]
        # DokkanCard.from_dict on existing DokkanCard
        rehydrated = DokkanCard.from_dict(card)
        assert rehydrated is card

        # RotationPair.from_dict on existing RotationPair
        rot = RotationPair(
            slot1=sample_cards[0],
            slot2=sample_cards[1],
            shared_links=["Fierce Battle"],
            shared_ki_links=[],
            synergy_score=5.0,
        )
        rehydrated_rot = RotationPair.from_dict(rot)
        assert rehydrated_rot is rot

        # RotationPair.from_dict with already hydrated slot1 and slot2 objects inside dictionary
        mixed_dict = {
            "slot1": sample_cards[0],
            "slot2": sample_cards[1],
            "shared_links": ["Fierce Battle"],
            "shared_ki_links": [],
            "synergy_score": 5.0,
        }
        rehydrated_mixed = RotationPair.from_dict(mixed_dict)
        assert rehydrated_mixed.slot1.id == sample_cards[0].id
        assert rehydrated_mixed.slot2.id == sample_cards[1].id

    def test_none_and_empty_name_safety(self) -> None:
        c_none_name1 = DokkanCard(id=601, name="", element=0)
        c_none_name2 = DokkanCard(id=602, name="", element=1)
        # Should not falsely trigger same-name rule if both have empty names
        score, _, _ = calculate_link_synergy(c_none_name1, c_none_name2)
        assert isinstance(score, float)
