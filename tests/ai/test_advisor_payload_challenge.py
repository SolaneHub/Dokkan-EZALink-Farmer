"""Behavioral tests for LLM advisor payload construction and damage simulation contracts."""

from __future__ import annotations

import json
from types import SimpleNamespace

import pytest

from dokkan_eza_link_farmer.ai.boss_models import BossPhase, BossStage
from dokkan_eza_link_farmer.ai.card_models import DokkanCard
from dokkan_eza_link_farmer.ai.llm_advisor import FailureReport, build_advisor_payload
from dokkan_eza_link_farmer.ai.solver import CandidateEvaluation


def _make_stage() -> BossStage:
    return BossStage(
        stage_id=101,
        event_id=10,
        event_name="Red Zone",
        stage_name="Stage 1",
        difficulty=3,
        phases=[
            BossPhase(phase_index=1, element=0, element_name="AGL", estimated_sa_damage=2_500_000),
            BossPhase(
                phase_index=2,
                element=3,
                element_name="STR",
                cancels_dodge=True,
                has_aoe=True,
                estimated_sa_damage=3_500_000,
            ),
        ],
    )


def _make_eval(
    card: DokkanCard, *, score: float = 100.0, slot1: bool = True
) -> CandidateEvaluation:
    return CandidateEvaluation(
        card=card,
        lead_boost_pct=200.0,
        base_slot1_viable=slot1,
        score=score,
        counter_points=[],
        penalty_points=[],
    )


class TestAdvisorPayloadContracts:
    def test_valid_payload_schema_and_json_serializability(self) -> None:
        stage = _make_stage()
        tank = DokkanCard(
            id=4034771,
            name="Super Vegito",
            element=12,
            defense=500_000,
            passive_skill="Guards all attacks; reduces damage received by 60%",
        )
        ev = _make_eval(tank, score=180.0, slot1=True)
        failure = FailureReport(
            defeat_turn=3,
            phase_index=2,
            boss_element=3,
            boss_hp_percent=35.0,
            culprit_card_id=999999,
            reason="Slot 1 super attack",
        )

        payload = build_advisor_payload(
            boss_stage=stage,
            current_team=[tank],
            top_candidates=[ev],
            failure_report=failure,
        )

        serialized = json.dumps(payload)
        assert isinstance(serialized, str)
        assert payload["boss_stage"]["event_name"] == "Red Zone"
        assert len(payload["boss_stage"]["phases"]) == 2
        assert payload["failure_report"]["defeat_turn"] == 3
        assert len(payload["top_5_candidates"]) == 1

        cand = payload["top_5_candidates"][0]
        assert cand["card_id"] == 4034771
        assert cand["slot1_status"] == "VIABLE"
        assert cand["slot_restrictions"] == "SLOT_1_SAFE"
        assert set(cand["damage_simulations"].keys()) == {"2.5M", "3.5M", "4.2M"}

    def test_slot_2_3_locked_unit_disqualified_from_slot1(self) -> None:
        stage = _make_stage()
        gogeta = DokkanCard(
            id=1030481,
            name="Super Saiyan Vegeta (Angel) & Super Saiyan Goku (Angel)",
            element=10,
            passive_skill=(
                "*For 3 turns from the character's entry turn*\n- Guards all attacks\n"
                "*As the 2nd or 3rd attacker in a turn*\n- Guards all attacks\n"
            ),
        )
        ev = _make_eval(gogeta, score=150.0, slot1=True)

        payload = build_advisor_payload(stage, [gogeta], [ev])
        cand = payload["top_5_candidates"][0]

        assert cand["has_slot_2_3_guard"] is True
        assert cand["tactical_guard_type"] == "slot_2_3_locked"
        assert cand["slot1_score"] == 0.0
        assert cand["slot1_status"] == "LETHAL"
        assert cand["slot_restrictions"] == "SLOT_2_LOCKED"
        assert cand["slot_1_penalty"] is not None

    def test_damage_simulations_are_monotonic_across_thresholds(self) -> None:
        stage = _make_stage()
        card = DokkanCard(
            id=200001,
            name="Test Guard Unit",
            element=11,
            defense=300_000,
            passive_skill="Guards all attacks; reduces damage received by 30%",
        )
        payload = build_advisor_payload(stage, [card], [_make_eval(card)])
        sims = payload["top_5_candidates"][0]["damage_simulations"]
        assert sims["2.5M"]["damage_taken"] <= sims["3.5M"]["damage_taken"]
        assert sims["3.5M"]["damage_taken"] <= sims["4.2M"]["damage_taken"]

    def test_candidate_truncation_and_empty_inputs(self) -> None:
        stage = BossStage(stage_id=1, event_id=1, event_name="E", stage_name="S", phases=[])
        assert build_advisor_payload(stage, [], [])["top_5_candidates"] == []

        evals = [
            _make_eval(DokkanCard(id=1000 + i, name=f"Card {i}", element=10), score=100.0 - i)
            for i in range(8)
        ]
        payload = build_advisor_payload(stage, [], evals)
        assert len(payload["top_5_candidates"]) == 5
        assert [c["rank"] for c in payload["top_5_candidates"]] == [1, 2, 3, 4, 5]

    @pytest.mark.parametrize("has_mission", [False, True])
    def test_categories_populated_only_for_category_missions(self, has_mission: bool) -> None:
        stage = _make_stage()
        card = DokkanCard(
            id=300001,
            name="Movie Hero",
            element=10,
            categories=["Movie Heroes", "Pure Saiyans"],
        )
        mission = (
            SimpleNamespace(
                summary="Clear with 4 Movie Heroes",
                required_categories=[(4, "Movie Heroes")],
                requires_rainbow=False,
                requires_all_super=False,
                requires_all_extreme=False,
                requires_no_items=False,
                max_turns=None,
            )
            if has_mission
            else None
        )
        payload = build_advisor_payload(stage, [card], [_make_eval(card)], mission_batch=mission)
        cand = payload["top_5_candidates"][0]
        if has_mission:
            assert cand["matches_mission_categories"] is True
            assert "Movie Heroes" in cand["categories"]
        else:
            assert "matches_mission_categories" not in cand
            assert "categories" not in cand
