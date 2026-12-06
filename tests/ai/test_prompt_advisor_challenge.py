"""Behavioral tests for LLM prompt formatting, <think> stripping, JSON parsing, and anti-hallucination."""

from __future__ import annotations

import json
import re

import pytest

from dokkan_eza_link_farmer.ai.boss_models import BossPhase, BossStage
from dokkan_eza_link_farmer.ai.card_models import DokkanCard
from dokkan_eza_link_farmer.ai.llm_advisor import (
    AIConfig,
    AIModelFamily,
    SupportedAIModel,
    build_advisor_messages,
    build_advisor_payload,
    extract_advisor_candidate,
    parse_advisor_response,
    strip_think_tags,
)
from dokkan_eza_link_farmer.ai.solver import CandidateEvaluation


def _sample_candidates() -> list[CandidateEvaluation]:
    return [
        CandidateEvaluation(
            card=DokkanCard(id=101, name="Alpha Tank", element=10),
            lead_boost_pct=200.0,
            base_slot1_viable=True,
            score=150.0,
        ),
        CandidateEvaluation(
            card=DokkanCard(id=202, name="Beta Striker", element=11),
            lead_boost_pct=200.0,
            base_slot1_viable=False,
            score=140.0,
        ),
    ]


class TestThinkTagStripping:
    @pytest.mark.parametrize(
        ("raw", "expected"),
        [
            ("", ""),
            (
                '<think>internal thoughts</think>{"selected_card_id": 101}',
                '{"selected_card_id": 101}',
            ),
            ("<THINK>outer <think>inner</think> outer</THINK>ok", "ok"),
            ("answer <think>unclosed reasoning...", "answer"),
            ("stray </think> clean", "stray  clean"),
        ],
    )
    def test_strip_think_tags_patterns(self, raw: str, expected: str) -> None:
        assert strip_think_tags(raw) == expected


class TestJsonParsingAndAntiHallucination:
    @pytest.mark.parametrize(
        ("content", "reasoning", "expected_id"),
        [
            ('{"selected_card_id": 202, "reasoning": "Better synergy"}', None, 202),
            ('{"selected_card_id": "101", "reasoning": "String ID"}', None, 101),
            ('```json\n{"best_candidate_id": 202, "reason": "Fenced"}\n```', None, 202),
            ('<think>thinking</think>\n{"selected_card_id": 101, "reasoning": "Tank"}', None, 101),
            ("", '{"selected_card_id": 202, "reasoning": "From reasoning channel"}', 202),
        ],
    )
    def test_extract_valid_candidate_formats(
        self, content: str, reasoning: str | None, expected_id: int
    ) -> None:
        sel_id, reason, err = extract_advisor_candidate(content, reasoning, _sample_candidates())
        assert err is None
        assert sel_id == expected_id
        assert reason
        parsed = parse_advisor_response(content, reasoning, _sample_candidates())
        assert parsed is not None
        assert parsed[0] == expected_id

    def test_hallucinated_id_rejected_by_shortlist_whitelist(self) -> None:
        content = '{"selected_card_id": 999999, "reasoning": "Injected card"}'
        sel_id, _reason, err = extract_advisor_candidate(content, None, _sample_candidates())
        assert sel_id == 999999
        assert err == "hallucinated"
        assert parse_advisor_response(content, None, _sample_candidates()) is None

    def test_malformed_and_empty_responses_flagged(self) -> None:
        for bad in ("", "   ", "not json at all", '{"selected_card_id": null}'):
            sel_id, _reason, err = extract_advisor_candidate(bad, None, _sample_candidates())
            assert sel_id is None
            assert err == "malformed"


class TestPromptMessagesAndConfigNormalization:
    def test_build_advisor_messages_embeds_valid_json_candidates(self) -> None:
        stage = BossStage(
            stage_id=1,
            event_id=1,
            event_name="Red Zone",
            stage_name="Stage 1",
            phases=[BossPhase(phase_index=1, element=0, element_name="AGL")],
        )
        cands = _sample_candidates()
        payload = build_advisor_payload(stage, [cands[0].card], cands)
        messages = build_advisor_messages(stage, [cands[0].card], payload)

        assert len(messages) == 2
        assert messages[0]["role"] == "system"
        assert messages[1]["role"] == "user"
        match = re.search(r"(\[\s*\{[\s\S]*\}\s*\])", messages[1]["content"])
        assert match is not None
        embedded = json.loads(match.group(1))
        assert [item["card_id"] for item in embedded] == [101, 202]

    @pytest.mark.parametrize(
        ("raw", "expected"),
        [
            ("", SupportedAIModel.LLAMA_3_2_3B.value),
            ("granite4:micro-h", SupportedAIModel.GRANITE_4_MICRO_H.value),
            ("granite", SupportedAIModel.GRANITE_4_MICRO_H.value),
            ("qwen3.5:9b", SupportedAIModel.QWEN_3_5_9B.value),
            ("qwen3.5:4b", SupportedAIModel.QWEN_3_5_4B.value),
            ("unknown-model", SupportedAIModel.QWEN_3_5_4B.value),
        ],
    )
    def test_model_normalization_and_config_roundtrip(self, raw: str, expected: str) -> None:
        assert SupportedAIModel.normalize(raw) == expected
        cfg = AIConfig.from_dict(
            {"enabled": False, "model_name": raw, "base_url": "http://localhost:11434"}
        )
        assert cfg.model_name == expected
        assert cfg.base_url == "http://localhost:11434/v1"
        assert isinstance(cfg.model_family, AIModelFamily)
        assert "confidence_threshold" not in cfg.to_dict()
