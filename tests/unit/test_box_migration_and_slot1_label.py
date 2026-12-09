from __future__ import annotations

import json
from types import SimpleNamespace
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from pathlib import Path

import pytest
from rich.console import Console

from dokkan_eza_link_farmer.ai.models.card_models import DokkanCard
from dokkan_eza_link_farmer.ai.solver.team_builder import TeamBuilder
from dokkan_eza_link_farmer.automation.scanner.box_storage import load_user_box_data
from dokkan_eza_link_farmer.ui.team_presentation import render_team_presentation


def test_load_user_box_data_accepts_schema_v3(tmp_path: Path) -> None:
    box_file = tmp_path / "user_box.json"
    v3_payload = {
        "schema_version": 3,
        "updated_at": "2026-10-29T15:06:01+00:00",
        "total_cards": 1,
        "unique_cards": 1,
        "cards": [
            {
                "id": 1013391,
                "name": "Great Saiyaman 1 & 2",
                "potential_percent": 100,
                "is_eza": True,
                "is_rainbow": True,
            }
        ],
    }
    box_file.write_text(json.dumps(v3_payload), encoding="utf-8")

    loaded = load_user_box_data(str(box_file))

    assert loaded["schema_version"] == 3
    assert len(loaded["cards"]) == 1
    assert loaded["cards"][0]["id"] == 1013391
    assert loaded["cards"][0]["potential_percent"] == 100
    assert loaded["cards"][0]["is_eza"] is True


def test_load_user_box_data_rejects_non_v3_schema(tmp_path: Path) -> None:
    box_file = tmp_path / "user_box.json"
    box_file.write_text(json.dumps({"schema_version": 2, "cards": []}), encoding="utf-8")

    with pytest.raises(ValueError, match="expected schema_version == 3"):
        load_user_box_data(str(box_file))


def test_load_user_box_data_raises_on_corrupted_json(tmp_path: Path) -> None:
    box_file = tmp_path / "user_box.json"
    box_file.write_text("{not valid json", encoding="utf-8")

    with pytest.raises(ValueError, match="Corrupted JSON"):
        load_user_box_data(str(box_file))


def test_team_builder_load_user_box_fails_fast_on_empty_box(tmp_path: Path) -> None:
    box_file = tmp_path / "empty_box.json"
    box_file.write_text(json.dumps({"schema_version": 3, "cards": []}), encoding="utf-8")

    builder = TeamBuilder()
    with pytest.raises(ValueError, match="0 valid cards"):
        builder.load_user_box(str(box_file))


def test_render_team_presentation_slot1_fragile_label() -> None:
    fragile_card = DokkanCard(
        id=1001,
        name="Glass Cannon",
        subname="No Defense",
        rarity=5,
        element=10,
        is_rainbow=True,
        potential_percent=100,
    )
    rec: Any = SimpleNamespace(
        leader=fragile_card,
        all_cards=[fragile_card],
        sub_units=[fragile_card],
        rotation_a=SimpleNamespace(
            slot1=fragile_card,
            slot2=fragile_card,
            shared_ki_links=[],
            shared_links=[],
            synergy_score=0.0,
        ),
        rotation_b=SimpleNamespace(
            slot1=fragile_card,
            slot2=fragile_card,
            shared_ki_links=[],
            shared_links=[],
            synergy_score=0.0,
        ),
        floaters=[fragile_card],
        friend_leader=fragile_card,
        tactical_summary="",
        ai_reasoning="",
        tactical_analysis="",
        leader_skill_coverage_pct=200.0,
        avg_links_per_rotation=3.0,
        synergy_score=0.0,
    )
    console = Console(record=True, width=120)
    render_team_presentation(rec, console=console)
    output = console.export_text()
    assert "A · 1 !" in output
    assert "✗" in output
    assert "Solid Defense" not in output
