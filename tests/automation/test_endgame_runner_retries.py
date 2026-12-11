"""Tests for culprit attribution, friend leader immunity, and EpisodicMemory post-defeat decision tree."""

from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING

import pytest
from tests.automation._endgame_helpers import make_card

from dokkan_scouter.ai.endgame import CombatRingBuffer
from dokkan_scouter.ai.endgame.telemetry import (
    CombatFrame,
    CulpritAttribution,
    TurnSnapshot,
    attribute_culprit,
    create_failure_report,
)
from dokkan_scouter.ai.models.boss_models import (
    BossPhase,
)
from dokkan_scouter.ai.models.skill_models import LeaderSkillSpec
from dokkan_scouter.ai.solver.engine import DokkanConstraintSolver
from dokkan_scouter.core.storage.memory import EpisodicMemory

if TYPE_CHECKING:
    from dokkan_scouter.ai.models.card_models import DokkanCard

_BOSS_FIXTURE_PATH = (
    Path(__file__).resolve().parent.parent / "fixtures" / "boss_stages_fixture.json"
)


class TestCulpritAttribution:
    """Tests direct culprit identification, friend leader immunity, and vulnerability sharing."""

    def test_direct_culprit_attribution(self) -> None:
        c1 = make_card(101, "Slot 1 Unit")
        c2 = make_card(102, "Slot 2 Unit (Vulnerable)")
        c3 = make_card(103, "Slot 3 Unit")
        snapshot = TurnSnapshot(
            turn_number=4,
            boss_phase_index=1,
            boss_element=3,
            boss_element_name="STR",
            boss_hp_percent=50.0,
            player_hp_percent=0.0,
            active_rotation=[c1, c2, c3],
        )

        ring = CombatRingBuffer(capacity=4)
        ring.record_frame(CombatFrame(frame_id=1, active_slot=1, player_hp_after=80.0))
        ring.record_frame(
            CombatFrame(
                frame_id=2,
                active_slot=2,
                target_card_id=102,
                incoming_damage=550000,
                player_hp_after=0.0,
                is_lethal=True,
            )
        )

        attribution = attribute_culprit(ring, snapshot)
        assert attribution.direct_culprit_slot == 2
        assert attribution.direct_culprit_id == 102
        assert attribution.is_friend_leader is False
        assert attribution.is_ambiguous is False
        assert attribution.vulnerability_shares == {102: 1.0}

    def test_vulnerability_sharing_ambiguous(self) -> None:
        c1 = make_card(101, "Slot 1 Neutral", element=0)
        c2 = make_card(102, "Slot 2 Neutral", element=0)
        c3 = make_card(103, "Slot 3 Neutral", element=0)
        snapshot = TurnSnapshot(
            turn_number=3,
            boss_phase_index=1,
            boss_element=0,
            boss_element_name="AGL",
            boss_hp_percent=70.0,
            player_hp_percent=0.0,
            active_rotation=[c1, c2, c3],
        )

        ring = CombatRingBuffer(capacity=4)
        ring.record_frame(
            CombatFrame(
                frame_id=1,
                active_slot=None,
                action_type="aoe",
                incoming_damage=400000,
                player_hp_after=0.0,
                is_lethal=True,
            )
        )

        attribution = attribute_culprit(ring, snapshot)
        assert attribution.is_ambiguous is True
        assert attribution.direct_culprit_id is None
        assert attribution.direct_culprit_slot is None
        assert len(attribution.vulnerability_shares) == 3
        for card_id in (101, 102, 103):
            assert attribution.vulnerability_shares[card_id] == pytest.approx(0.33, abs=0.01)

    def test_elemental_weighting_ambiguous(self) -> None:
        c1 = make_card(101, "AGL Tank", element=0, has_guard=True)
        c2 = make_card(102, "AGL Sub", element=0)
        c3 = make_card(103, "PHY Fragile", element=4, dr_pct=0, has_guard=False)

        snapshot = TurnSnapshot(
            turn_number=3,
            boss_phase_index=1,
            boss_element=3,
            boss_element_name="STR",
            boss_hp_percent=60.0,
            player_hp_percent=0.0,
            active_rotation=[c1, c2, c3],
        )

        ring = CombatRingBuffer(capacity=4)
        ring.record_frame(
            CombatFrame(
                frame_id=1,
                active_slot=None,
                action_type="aoe",
                player_hp_after=0.0,
                is_lethal=True,
            )
        )

        boss_phase = BossPhase(phase_index=1, element=3, element_name="STR", has_aoe=True)
        attribution = attribute_culprit(ring, snapshot, boss_phase=boss_phase)
        assert attribution.is_ambiguous is True
        assert attribution.vulnerability_shares[103] == pytest.approx(0.60, abs=0.01)
        assert attribution.vulnerability_shares[101] == pytest.approx(0.20, abs=0.01)
        assert attribution.vulnerability_shares[102] == pytest.approx(0.20, abs=0.01)

    def test_friend_leader_immunity_slot7(self, tmp_path: Path) -> None:
        friend = make_card(999, "Friend Lead", element=0)
        c1 = make_card(101, "Player Unit 1")
        c2 = make_card(102, "Player Unit 2")
        c3 = make_card(103, "Player Unit 3")

        snapshot = TurnSnapshot(
            turn_number=2,
            boss_phase_index=1,
            boss_element=1,
            boss_element_name="TEQ",
            boss_hp_percent=85.0,
            player_hp_percent=0.0,
            active_rotation=[c1, c2, c3],
        )

        ring = CombatRingBuffer(capacity=4)
        ring.record_frame(
            CombatFrame(
                frame_id=1,
                active_slot=7,
                target_card_id=999,
                incoming_damage=700000,
                player_hp_after=0.0,
                is_lethal=True,
            )
        )

        attribution = attribute_culprit(ring, snapshot, friend_leader=friend)
        assert attribution.is_friend_leader is True
        assert attribution.direct_culprit_slot == 7
        assert attribution.direct_culprit_id == 999
        assert attribution.vulnerability_shares == {}

        mem_file = tmp_path / "test_ai_memory.json"
        memory = EpisodicMemory(cache_path=mem_file)
        player_team = [c1, c2, c3, make_card(104, "P4"), make_card(105, "P5"), make_card(106, "P6")]

        decision = memory.evaluate_post_defeat(
            stage_id=101,
            snapshot=snapshot,
            attribution=attribution,
            current_team=player_team,
            user_box=player_team,
        )

        assert decision.action == "InstantRetry"
        assert decision.team == player_team
        assert decision.replaced_card_ids == []
        assert "Friend Leader (Slot 7)" in decision.reason
        assert "Bad RNG" in decision.reason
        penalties = memory.get_death_penalties(101)
        assert len(penalties) == 0


# ==============================================================================
# 3. Episodic Memory Decision Tree & Culprit Replacement
# ==============================================================================


class TestEpisodicMemoryDecisionTree:
    """Tests the 3-tier post-defeat decision tree, leader demotion, and persistence."""

    @pytest.fixture
    def test_team_and_box(self) -> tuple[list[DokkanCard], list[DokkanCard]]:
        spec = LeaderSkillSpec(main_category_ids=[10], base_boost_pct=170)
        leader = make_card(1001, "LR Super Vegito", element=0, leader_spec=spec, category_ids=[10])
        core1 = make_card(
            1002,
            "Super Gogeta",
            element=3,
            category_ids=[10],
            links=["Super Saiyan", "Kamehameha", "Warrior Gods", "Prepared for Battle"],
        )
        core2 = make_card(
            1003,
            "Gotenks",
            element=4,
            category_ids=[10],
            links=["Super Saiyan", "Kamehameha", "Fusion", "Prepared for Battle"],
        )
        floater1 = make_card(1004, "Piccolo", element=1, category_ids=[10])
        floater2 = make_card(1005, "Gohan", element=2, category_ids=[10])
        floater3 = make_card(1006, "Krillin", element=3, category_ids=[10])

        current_team = [leader, core1, core2, floater1, floater2, floater3]

        spec2 = LeaderSkillSpec(main_category_ids=[10], base_boost_pct=170)
        second_lead = make_card(
            2001,
            "LR Beast Gohan",
            element=3,
            leader_spec=spec2,
            category_ids=[10],
            slot1_viable=True,
        )
        sub_agl = make_card(
            2002, "AGL Tank Vegito", element=0, category_ids=[10], has_guard=True, dr_pct=50
        )
        sub_high_link = make_card(
            2003,
            "Gogeta Blue",
            element=0,
            category_ids=[10],
            links=[
                "Super Saiyan",
                "Kamehameha",
                "Warrior Gods",
                "Prepared for Battle",
                "Fierce Battle",
            ],
        )

        box = [*current_team, second_lead, sub_agl, sub_high_link]
        return current_team, box

    def test_decision_tree_instant_retry_low_hp(
        self, tmp_path: Path, test_team_and_box: tuple[list[DokkanCard], list[DokkanCard]]
    ) -> None:
        current_team, box = test_team_and_box
        memory = EpisodicMemory(cache_path=tmp_path / "memory.json")

        snapshot = TurnSnapshot(
            turn_number=6,
            boss_phase_index=3,
            boss_element=0,
            boss_element_name="AGL",
            boss_hp_percent=12.0,
            player_hp_percent=0.0,
            active_rotation=current_team[:3],
        )
        attribution = CulpritAttribution(
            direct_culprit_id=1004,
            direct_culprit_slot=3,
            is_friend_leader=False,
            is_ambiguous=False,
            vulnerability_shares={1004: 1.0},
        )

        decision = memory.evaluate_post_defeat(
            stage_id=2001,
            snapshot=snapshot,
            attribution=attribution,
            current_team=current_team,
            user_box=box,
            is_final_phase=True,
        )

        assert decision.action == "InstantRetry"
        assert decision.team == current_team
        assert decision.replaced_card_ids == []
        assert "Tactical RNG" in decision.reason

    def test_consecutive_turn1_2_defeats_demotes_leader(
        self, tmp_path: Path, test_team_and_box: tuple[list[DokkanCard], list[DokkanCard]]
    ) -> None:
        current_team, box = test_team_and_box
        memory = EpisodicMemory(cache_path=tmp_path / "memory.json")
        solver = DokkanConstraintSolver()

        attribution = CulpritAttribution(
            direct_culprit_id=1004,
            direct_culprit_slot=3,
            is_friend_leader=False,
            is_ambiguous=False,
            vulnerability_shares={1004: 1.0},
        )

        # Defeat 1: Turn 1
        snap1 = TurnSnapshot(
            turn_number=1,
            boss_phase_index=1,
            boss_element=1,
            boss_element_name="TEQ",
            boss_hp_percent=90.0,
            player_hp_percent=0.0,
            active_rotation=current_team[:3],
        )
        d1 = memory.evaluate_post_defeat(100, snap1, attribution, current_team, box, solver)
        assert d1.action == "SurgicalReplace"
        assert memory.get_consecutive_early_defeats(100) == 1

        # Defeat 2: Turn 2
        snap2 = TurnSnapshot(
            turn_number=2,
            boss_phase_index=1,
            boss_element=1,
            boss_element_name="TEQ",
            boss_hp_percent=85.0,
            player_hp_percent=0.0,
            active_rotation=current_team[:3],
        )
        d2 = memory.evaluate_post_defeat(100, snap2, attribution, current_team, box, solver)
        assert d2.action == "SurgicalReplace"
        assert memory.get_consecutive_early_defeats(100) == 2

        # Defeat 3: Turn 1 (Triggers Leader Demotion)
        snap3 = TurnSnapshot(
            turn_number=1,
            boss_phase_index=1,
            boss_element=1,
            boss_element_name="TEQ",
            boss_hp_percent=95.0,
            player_hp_percent=0.0,
            active_rotation=current_team[:3],
        )
        d3 = memory.evaluate_post_defeat(100, snap3, attribution, current_team, box, solver)
        assert d3.action == "DemoteLeader"
        assert d3.demoted_leader_id == 1001
        assert d3.new_leader_id == 2001
        assert d3.team[0].id == 2001
        assert memory.get_consecutive_early_defeats(100) == 0

    def test_consecutive_early_defeat_resets_on_turn3(
        self, tmp_path: Path, test_team_and_box: tuple[list[DokkanCard], list[DokkanCard]]
    ) -> None:
        current_team, box = test_team_and_box
        memory = EpisodicMemory(cache_path=tmp_path / "memory.json")
        solver = DokkanConstraintSolver()

        attribution = CulpritAttribution(
            direct_culprit_id=1004,
            direct_culprit_slot=3,
            is_friend_leader=False,
            is_ambiguous=False,
            vulnerability_shares={1004: 1.0},
        )

        snap1 = TurnSnapshot(
            turn_number=1,
            boss_phase_index=1,
            boss_element=1,
            boss_element_name="TEQ",
            boss_hp_percent=90.0,
            player_hp_percent=0.0,
            active_rotation=current_team[:3],
        )
        memory.evaluate_post_defeat(200, snap1, attribution, current_team, box, solver)
        snap2 = TurnSnapshot(
            turn_number=2,
            boss_phase_index=1,
            boss_element=1,
            boss_element_name="TEQ",
            boss_hp_percent=85.0,
            player_hp_percent=0.0,
            active_rotation=current_team[:3],
        )
        memory.evaluate_post_defeat(200, snap2, attribution, current_team, box, solver)
        assert memory.get_consecutive_early_defeats(200) == 2

        # Defeat on Turn 4 (survived early game) -> streak resets to 0
        snap3 = TurnSnapshot(
            turn_number=4,
            boss_phase_index=2,
            boss_element=1,
            boss_element_name="TEQ",
            boss_hp_percent=60.0,
            player_hp_percent=0.0,
            active_rotation=current_team[:3],
        )
        d3 = memory.evaluate_post_defeat(200, snap3, attribution, current_team, box, solver)
        assert d3.action != "DemoteLeader"
        assert memory.get_consecutive_early_defeats(200) == 0

    def test_surgical_replacement_max_death_penalty(
        self, tmp_path: Path, test_team_and_box: tuple[list[DokkanCard], list[DokkanCard]]
    ) -> None:
        current_team, box = test_team_and_box
        memory = EpisodicMemory(cache_path=tmp_path / "memory.json")

        stage_data = memory.get_stage_data(300)
        stage_data["card_death_penalties"] = {"1004": 1.0, "1005": 2.5}
        memory.save()

        snapshot = TurnSnapshot(
            turn_number=4,
            boss_phase_index=2,
            boss_element=3,
            boss_element_name="STR",
            boss_hp_percent=55.0,
            player_hp_percent=0.0,
            active_rotation=[current_team[3], current_team[4], current_team[5]],
        )
        attribution = CulpritAttribution(
            direct_culprit_id=None,
            is_friend_leader=False,
            is_ambiguous=True,
            vulnerability_shares={1004: 0.33, 1005: 0.33, 1006: 0.33},
        )

        decision = memory.evaluate_post_defeat(
            300, snapshot, attribution, current_team, box, is_final_phase=False
        )

        assert decision.action == "SurgicalReplace"
        assert 1005 in decision.replaced_card_ids
        assert 1004 not in decision.replaced_card_ids

    def test_orphan_partner_link_check_substitute(
        self, tmp_path: Path, test_team_and_box: tuple[list[DokkanCard], list[DokkanCard]]
    ) -> None:
        current_team, _ = test_team_and_box
        memory = EpisodicMemory(cache_path=tmp_path / "memory.json")

        c_culprit = current_team[1]
        p_partner = current_team[2]

        cand_low_link = make_card(
            3001,
            "Generic Tank (Low Synergy)",
            element=0,
            category_ids=[10],
            links=["Super Saiyan", "Shocking Speed", "Fierce Battle"],
            dr_pct=60,
        )
        cand_high_link = make_card(
            3002,
            "Gotenks SS3 (High Synergy Sub)",
            element=0,
            category_ids=[10],
            links=["Super Saiyan", "Kamehameha", "Fusion", "Prepared for Battle"],
            dr_pct=40,
        )

        custom_box = [*current_team, cand_low_link, cand_high_link]

        snapshot = TurnSnapshot(
            turn_number=4,
            boss_phase_index=2,
            boss_element=3,
            boss_element_name="STR",
            boss_hp_percent=60.0,
            player_hp_percent=0.0,
            active_rotation=[c_culprit, p_partner, current_team[3]],
        )
        attribution = CulpritAttribution(
            direct_culprit_id=c_culprit.id,
            direct_culprit_slot=1,
            is_friend_leader=False,
            is_ambiguous=False,
            vulnerability_shares={c_culprit.id: 1.0},
        )

        decision = memory.evaluate_post_defeat(
            400, snapshot, attribution, current_team, custom_box, is_final_phase=False
        )

        assert decision.action == "SurgicalReplace"
        assert decision.replaced_card_ids == [c_culprit.id]
        assert decision.new_card_ids == [cand_high_link.id]
        assert cand_high_link.id in [c.id for c in decision.team]
        assert p_partner.id in [c.id for c in decision.team]

    def test_orphan_partner_pair_swap_fallback(
        self, tmp_path: Path, test_team_and_box: tuple[list[DokkanCard], list[DokkanCard]]
    ) -> None:
        current_team, _ = test_team_and_box
        memory = EpisodicMemory(cache_path=tmp_path / "memory.json")

        c_culprit = current_team[1]
        p_partner = current_team[2]

        cand_isolated_1 = make_card(
            4001,
            "Solo Sub 1",
            element=0,
            category_ids=[10],
            links=["Super Saiyan", "Shocking Speed"],
        )
        cand_isolated_2 = make_card(
            4002,
            "Solo Sub 2",
            element=3,
            category_ids=[10],
            links=["Super Saiyan", "Over in a Flash"],
        )

        pair_u1 = make_card(
            5001,
            "LR SS4 Goku",
            element=0,
            category_ids=[10],
            links=["Super Saiyan", "GT", "Prepared for Battle", "Fierce Battle"],
            slot1_viable=True,
        )
        pair_u2 = make_card(
            5002,
            "LR SS4 Vegeta",
            element=3,
            category_ids=[10],
            links=["Super Saiyan", "GT", "Prepared for Battle", "Fierce Battle"],
        )

        custom_box = [*current_team, cand_isolated_1, cand_isolated_2, pair_u1, pair_u2]

        snapshot = TurnSnapshot(
            turn_number=4,
            boss_phase_index=2,
            boss_element=3,
            boss_element_name="STR",
            boss_hp_percent=60.0,
            player_hp_percent=0.0,
            active_rotation=[c_culprit, p_partner, current_team[3]],
        )
        attribution = CulpritAttribution(
            direct_culprit_id=c_culprit.id,
            direct_culprit_slot=1,
            is_friend_leader=False,
            is_ambiguous=False,
            vulnerability_shares={c_culprit.id: 1.0},
        )

        decision = memory.evaluate_post_defeat(
            500, snapshot, attribution, current_team, custom_box, is_final_phase=False
        )

        assert decision.action == "SurgicalReplace"
        assert set(decision.replaced_card_ids) == {c_culprit.id, p_partner.id}
        assert set(decision.new_card_ids) == {pair_u1.id, pair_u2.id}
        team_ids = [c.id for c in decision.team]
        assert pair_u1.id in team_ids
        assert pair_u2.id in team_ids
        assert c_culprit.id not in team_ids
        assert p_partner.id not in team_ids
        assert len(decision.team) == 6

    def test_ai_memory_json_serialization(self, tmp_path: Path) -> None:
        cache_file = tmp_path / "ai_memory.json"
        mem1 = EpisodicMemory(cache_path=cache_file)

        snap = TurnSnapshot(
            turn_number=5,
            boss_phase_index=4,
            boss_element=0,
            boss_element_name="AGL",
            boss_hp_percent=14.2,
            player_hp_percent=0.0,
            active_rotation=[make_card(1, "A"), make_card(2, "B"), make_card(3, "C")],
        )
        attr = CulpritAttribution(
            direct_culprit_id=1004,
            direct_culprit_slot=2,
            is_friend_leader=False,
            is_ambiguous=False,
            vulnerability_shares={1004: 1.0},
        )
        dec = EpisodicMemory().evaluate_post_defeat(
            1001,
            snap,
            attr,
            [make_card(i, f"C{i}") for i in range(1, 7)],
            [make_card(i, f"C{i}") for i in range(1, 7)],
            is_final_phase=True,
        )

        mem1.record_defeat(1001, snap, attr, dec)
        stage_data = mem1.get_stage_data(1001)
        stage_data["card_death_penalties"] = {"1004": 2.0, "1003": 0.66}
        stage_data["current_leader_id"] = 1012901
        mem1.save()

        mem2 = EpisodicMemory(cache_path=cache_file)
        s_data = mem2.get_stage_data(1001)
        assert s_data["stage_id"] == 1001
        assert s_data["current_leader_id"] == 1012901
        assert mem2.get_death_penalties(1001) == {1004: 2.0, 1003: 0.66}
        assert len(s_data["history"]) == 1
        assert s_data["history"][0]["turn"] == 5
        assert s_data["history"][0]["decision"] == "InstantRetry"
        assert s_data["history"][0]["boss_hp_percent"] == 14.2

    def test_failure_report_generation(self) -> None:
        snap = TurnSnapshot(
            turn_number=4,
            boss_phase_index=2,
            boss_element=3,
            boss_element_name="STR",
            boss_hp_percent=45.0,
            player_hp_percent=0.0,
            active_rotation=[make_card(1, "A"), make_card(2, "B"), make_card(3, "C")],
        )
        attr = CulpritAttribution(
            direct_culprit_id=2,
            direct_culprit_slot=2,
            is_friend_leader=False,
            is_ambiguous=False,
            vulnerability_shares={2: 1.0},
        )
        dec = EpisodicMemory().evaluate_post_defeat(
            10,
            snap,
            attr,
            [make_card(i, f"C{i}") for i in range(1, 7)],
            [make_card(i, f"C{i}") for i in range(1, 7)],
            is_final_phase=False,
        )

        report = create_failure_report(snap, attr, dec)
        assert report.defeat_turn == 4
        assert report.phase_index == 2
        assert report.boss_element == 3
        assert report.culprit_card_id == 2
        assert report.classification == "Card Vulnerability"
        assert "Surgically replaced" in report.reason
