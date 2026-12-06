"""Black-box tests for optional LLM advisor integration (--with-llm) and deterministic fallback."""

from __future__ import annotations

import json
from typing import Any

import pytest
import requests

from dokkan_eza_link_farmer.ai.boss_models import BossPhase, BossStage
from dokkan_eza_link_farmer.ai.card_models import DokkanCard
from dokkan_eza_link_farmer.ai.client import DokkanAIClient
from dokkan_eza_link_farmer.ai.llm_advisor import AIConfig, consult_ollama_advisor
from dokkan_eza_link_farmer.ai.solver import CandidateEvaluation


class FakeHTTPResponse:
    def __init__(
        self, status_code: int = 200, json_data: dict[str, Any] | None = None, text: str = ""
    ) -> None:
        self.status_code = status_code
        self._json = json_data or {}
        self.text = text or json.dumps(self._json)

    def json(self) -> dict[str, Any]:
        return self._json

    def raise_for_status(self) -> None:
        if self.status_code >= 400:
            resp = requests.Response()
            resp.status_code = self.status_code
            raise requests.HTTPError(f"HTTP {self.status_code}", response=resp)


class FakeHTTPTransport:
    def __init__(
        self,
        *,
        available: bool = True,
        post_response: FakeHTTPResponse | Exception | None = None,
    ) -> None:
        self.available = available
        self.post_response = post_response
        self.post_calls: list[dict[str, Any]] = []

    def get(self, _url: str, **_kwargs: Any) -> FakeHTTPResponse:
        if not self.available:
            raise requests.ConnectionError("Server offline")
        return FakeHTTPResponse(200, {"models": []})

    def post(self, url: str, **kwargs: Any) -> FakeHTTPResponse:
        self.post_calls.append({"url": url, "json": kwargs.get("json")})
        if isinstance(self.post_response, Exception):
            raise self.post_response
        assert self.post_response is not None
        return self.post_response


def _stage_and_candidates() -> tuple[BossStage, list[DokkanCard], list[CandidateEvaluation]]:
    stage = BossStage(
        stage_id=1,
        event_id=1,
        event_name="Red Zone",
        stage_name="Stage 1",
        phases=[BossPhase(phase_index=1, element=0, element_name="AGL")],
    )
    c1 = DokkanCard(id=101, name="Candidate One", element=10, passive_skill="Guards all attacks")
    c2 = DokkanCard(id=202, name="Candidate Two", element=11, passive_skill="Reduces damage by 70%")
    evals = [
        CandidateEvaluation(card=c1, lead_boost_pct=200.0, base_slot1_viable=True, score=150.0),
        CandidateEvaluation(card=c2, lead_boost_pct=200.0, base_slot1_viable=True, score=145.0),
    ]
    return stage, [c1], evals


class TestLLMAdvisorBlackBox:
    def test_online_ollama_selection_and_think_stripping(self) -> None:
        stage, team, evals = _stage_and_candidates()
        transport = FakeHTTPTransport(
            post_response=FakeHTTPResponse(
                200,
                {
                    "message": {
                        "content": '<think>evaluating</think>{"selected_card_id": 202, "reasoning": "70% DR"}',
                    }
                },
            )
        )
        client = DokkanAIClient(AIConfig(enabled=True), transport=transport)

        chosen, reason = consult_ollama_advisor(evals, team, stage, ai_client=client)
        assert chosen.id == 202
        assert "70% DR" in reason
        assert len(transport.post_calls) == 1
        assert transport.post_calls[0]["url"].endswith("/api/chat")

    def test_openai_compatible_and_fenced_string_id(self) -> None:
        stage, team, evals = _stage_and_candidates()
        transport = FakeHTTPTransport(
            post_response=FakeHTTPResponse(
                200,
                {
                    "choices": [
                        {
                            "message": {
                                "content": '```json\n{"selected_card_id": "202", "reasoning": "String ID"}\n```',
                            }
                        }
                    ]
                },
            )
        )
        cfg = AIConfig(enabled=True, provider="openai", base_url="http://localhost:8000/v1")
        client = DokkanAIClient(cfg, transport=transport)

        chosen, _reason = consult_ollama_advisor(evals, team, stage, ai_client=client)
        assert chosen.id == 202
        assert transport.post_calls[0]["url"].endswith("/v1/chat/completions")

    def test_disabled_config_skips_http_and_returns_candidate_one(self) -> None:
        stage, team, evals = _stage_and_candidates()
        transport = FakeHTTPTransport(available=True)
        client = DokkanAIClient(AIConfig(enabled=False), transport=transport)

        chosen, reason = consult_ollama_advisor(evals, team, stage, ai_client=client)
        assert chosen.id == 101
        assert "Disabled" in reason
        assert transport.post_calls == []

    @pytest.mark.parametrize(
        ("available", "post_response", "expected_marker"),
        [
            (False, None, "Offline"),
            (True, requests.Timeout("timed out"), "Timeout"),
            (True, FakeHTTPResponse(500, text="Internal Error"), "Offline"),
            (True, FakeHTTPResponse(200, {"message": {"content": "not-json"}}), "Malformed"),
            (
                True,
                FakeHTTPResponse(200, {"message": {"content": '{"selected_card_id": null}'}}),
                "Malformed",
            ),
            (
                True,
                FakeHTTPResponse(200, {"message": {"content": '{"selected_card_id": 999999}'}}),
                "Hallucinated",
            ),
        ],
    )
    def test_deterministic_fallback_to_candidate_one(
        self,
        available: bool,
        post_response: FakeHTTPResponse | Exception | None,
        expected_marker: str,
    ) -> None:
        stage, team, evals = _stage_and_candidates()
        transport = FakeHTTPTransport(available=available, post_response=post_response)
        client = DokkanAIClient(AIConfig(enabled=True), transport=transport)

        chosen, reason = consult_ollama_advisor(evals, team, stage, ai_client=client)
        assert chosen.id == 101
        assert expected_marker in reason
