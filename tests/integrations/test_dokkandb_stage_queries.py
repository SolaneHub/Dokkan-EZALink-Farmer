from __future__ import annotations

import json
from typing import TYPE_CHECKING, Any

import pytest
import requests

from dokkan_scouter.integrations.dokkandb.client import DokkanDBClient
from dokkan_scouter.integrations.dokkandb.stage_queries import (
    enrich_boss_cards,
    fetch_challenge_missions,
    fetch_stage_boss_info,
    parse_stage_battles,
)

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path


class _StubResponse:
    """In-memory requests.Response double for DokkanDB transport tests."""

    def __init__(self, status_code: int, payload: Any) -> None:
        self.status_code = status_code
        self._payload = payload
        self.headers: dict[str, str] = {}

    def raise_for_status(self) -> None:
        if self.status_code >= 400:
            raise requests.HTTPError(f"HTTP {self.status_code}")

    def json(self) -> Any:
        if isinstance(self._payload, Exception):
            raise self._payload
        return self._payload


def _install_transport(
    monkeypatch: pytest.MonkeyPatch,
    router: Callable[[str], tuple[int, Any]],
) -> list[str]:
    calls: list[str] = []

    def fake_get(url: str, *args: Any, **kwargs: Any) -> _StubResponse:
        _ = (args, kwargs)
        calls.append(url)
        status, payload = router(url)
        return _StubResponse(status, payload)

    monkeypatch.setattr(requests, "get", fake_get)
    return calls


class TestParseStageBattles:
    """Tests battle/round extraction from sugoroku events and enemy_info fallback."""

    def test_parses_sugoroku_type_301_sorted_numerically_and_wraps_dict_enemies(self) -> None:
        stage_data: dict[str, Any] = {
            "payload": {
                "sugoroku": {
                    "events": {
                        "10": {"type": 301, "content": {"enemies": [[{"card_id": 200}]]}},
                        "2": {"type": 301, "content": {"enemies": [{"card_id": 100}]}},
                        "1": {"type": 100, "content": {}},
                    }
                }
            }
        }
        battles = parse_stage_battles(stage_data, {"battles": []})
        assert len(battles) == 2
        assert battles[0]["battle_no"] == 1
        assert battles[0]["rounds"] == [{"round_no": 1, "enemies": [{"card_id": 100}]}]
        assert battles[1]["battle_no"] == 2
        assert battles[1]["rounds"] == [{"round_no": 1, "enemies": [{"card_id": 200}]}]

    def test_falls_back_to_enemy_info_battles_when_no_sugoroku_301(self) -> None:
        stage_data: dict[str, Any] = {"payload": "malformed"}
        enemy_info: dict[str, Any] = {
            "battles": [
                {"rounds": [{"round_no": 2, "enemies": [{"card_id": 300}]}]},
            ]
        }
        battles = parse_stage_battles(stage_data, enemy_info)
        assert battles == [
            {
                "battle_no": 1,
                "rounds": [{"round_no": 2, "enemies": [{"card_id": 300}]}],
            }
        ]


class TestFetchStageBossInfo:
    """Tests stage boss query resolution, enrichment, malformed payloads, and empty fallbacks."""

    def test_resolves_stage_boss_info_with_enrichment_and_chained_ai(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        enemy_info = {
            "battles": [
                {
                    "rounds": [
                        {
                            "round_no": 1,
                            "enemies": [
                                {
                                    "card_id": 1001,
                                    "hp": 5_000_000,
                                    "attack": 120_000,
                                    "defence": 50_000,
                                    "enemy_skill_ids": [701],
                                    "ai_type": 10,
                                }
                            ],
                        }
                    ]
                }
            ]
        }

        def router(url: str) -> tuple[int, Any]:
            if "event-stats?code=50&code2=501" in url:
                return (
                    200,
                    [
                        {
                            "id": 501,
                            "name": "Stage 1: Ultimate Clash",
                            "enemy_info": json.dumps(enemy_info),
                        }
                    ],
                )
            if "cards-by-ids" in url:
                return (200, [{"id": 1001, "name": "Broly", "element": 23}])
            if "card?code=1001" in url:
                return (
                    200,
                    [
                        {
                            "id": 1001,
                            "name": "Broly",
                            "category_names": ["Movie Bosses"],
                            "category_ids": [16],
                            "special_descriptions": ["Causes immense damage"],
                            "special_increase_rates": [300],
                        }
                    ],
                )
            if "enemy-skills-by-ids" in url:
                return (
                    200,
                    [
                        {
                            "id": 701,
                            "name": "Damage Reduction",
                            "description": "Reduces damage received by 50%",
                        }
                    ],
                )
            if "enemy-ai-conditions-by-ai-types?ai_types=10" in url:
                return (
                    200,
                    [
                        {"ai_type": 10, "action_type": "attack", "next_ai_type": 20},
                        {"ai_type": None, "action_type": "skip"},
                        {"ai_type": 10, "action_type": "super", "next_ai_type": "not_an_int"},
                    ],
                )
            if "enemy-ai-conditions-by-ai-types?ai_types=20" in url:
                return (200, [{"ai_type": 20, "action_type": "super", "next_ai_type": 10}])
            return (404, [])

        calls = _install_transport(monkeypatch, router)
        client = DokkanDBClient(cache_dir=str(tmp_path), cache_ttl_seconds=60)

        summary = fetch_stage_boss_info(client, event_id=50, stage_id=501, region="glb")
        assert summary is not None
        assert summary["event_id"] == 50
        assert summary["stage_id"] == 501
        assert len(summary["phases"]) == 1
        assert summary["phases"][0]["element_name"] == "Extreme STR"
        assert summary["phases"][0]["bosses"][0]["name"] == "Broly"
        assert summary["phases"][0]["bosses"][0]["categories"] == ["Movie Bosses"]
        assert any("ai_types=20" in c for c in calls)

    @pytest.mark.parametrize(
        "stage_payload",
        [
            [],
            [None],
            [{"id": 501, "enemy_info": "{bad json"}],
            [{"id": 501, "enemy_info": 12345}],
            [{"id": 501, "enemy_info": {"battles": []}}],
        ],
    )
    def test_returns_none_on_empty_or_malformed_stage_payloads(
        self,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
        stage_payload: list[Any],
    ) -> None:
        _install_transport(monkeypatch, lambda _url: (200, stage_payload))
        client = DokkanDBClient(cache_dir=str(tmp_path), cache_ttl_seconds=60)

        assert fetch_stage_boss_info(client, event_id=50, stage_id=501) is None

    def test_returns_none_on_http_error(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        _install_transport(monkeypatch, lambda _url: (500, {"error": "server down"}))
        client = DokkanDBClient(cache_dir=str(tmp_path), cache_ttl_seconds=60)

        assert fetch_stage_boss_info(client, event_id=50, stage_id=501) is None

    def test_enrich_boss_cards_resilient_to_transport_errors(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        def failing_get(*args: Any, **kwargs: Any) -> Any:
            _ = (args, kwargs)
            raise requests.RequestException("network timeout")

        monkeypatch.setattr(requests, "get", failing_get)
        client = DokkanDBClient(cache_dir=str(tmp_path), cache_ttl_seconds=60)
        cards_map: dict[Any, dict[str, Any]] = {1001: {"id": 1001, "name": "Goku"}}

        enrich_boss_cards(client, {1001, 9999}, cards_map, region="glb")
        assert cards_map[1001]["name"] == "Goku"


class TestFetchChallengeMissions:
    """Tests event mission resolution, catalog fallback, and empty response handling."""

    def test_resolves_missions_from_event_name_and_filters_stage(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        def router(url: str) -> tuple[int, Any]:
            if "events-all" in url:
                return (200, [{"id": 77, "name": "Ultimate Red Zone [Movie Edition]"}])
            if "event-details?code=77" in url:
                return (
                    200,
                    [
                        {
                            "id": 77,
                            "mission_categories": [
                                {
                                    "missions": [
                                        {
                                            "id": 1,
                                            "name": "Clear Stage 2",
                                            "description": "Stage 2",
                                        },
                                        {
                                            "id": 2,
                                            "name": "Clear Stage 3",
                                            "description": "Stage 3",
                                        },
                                    ]
                                }
                            ],
                        }
                    ],
                )
            return (404, [])

        _install_transport(monkeypatch, router)
        client = DokkanDBClient(cache_dir=str(tmp_path), cache_ttl_seconds=60)

        missions = fetch_challenge_missions(client, "Ultimate Red Zone", stage_num=2)
        assert [m["id"] for m in missions] == [1]

        # Integer event_name is treated directly as event_id
        missions_int = fetch_challenge_missions(client, 77, stage_num=3)
        assert [m["id"] for m in missions_int] == [2]

    def test_falls_back_to_challenge_catalog_and_deduplicates(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        def router(url: str) -> tuple[int, Any]:
            if "events-all" in url:
                return (500, {"error": "unavailable"})
            if "missions-catalog-filtered?p_category=3" in url:
                return (
                    200,
                    [
                        {
                            "missions": [
                                {
                                    "id": 10,
                                    "name": "Movie Edition Clear Stage 1",
                                    "description": "Clear Stage 1 with 6 Pure Saiyans",
                                },
                                {
                                    "id": 10,
                                    "name": "Movie Edition Clear Stage 1",
                                    "description": "Duplicate entry",
                                },
                                {
                                    "id": 11,
                                    "name": "GT Edition Clear Stage 1",
                                    "description": "Clear Stage 1",
                                },
                            ]
                        },
                        "malformed-non-dict-group",
                    ],
                )
            return (404, [])

        _install_transport(monkeypatch, router)
        client = DokkanDBClient(cache_dir=str(tmp_path), cache_ttl_seconds=60)

        missions = fetch_challenge_missions(client, "RE Red Zone [Movie Edition]", stage_num=1)
        assert [m["id"] for m in missions] == [10]

    def test_returns_empty_list_when_catalog_is_empty(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        _install_transport(monkeypatch, lambda _url: (200, []))
        client = DokkanDBClient(cache_dir=str(tmp_path), cache_ttl_seconds=60)

        assert fetch_challenge_missions(client, "Unknown Event") == []
