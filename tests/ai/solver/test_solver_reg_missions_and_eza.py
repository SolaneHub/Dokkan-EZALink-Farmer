"""Regression tests for EZA/SEZA flags, card enrichment, boss stage parsing, and briefing metadata."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from pathlib import Path
from unittest.mock import patch

from dokkan_scouter.ai.combat.card_heuristics import (
    get_effective_potential_percent,
)
from dokkan_scouter.ai.models.boss_models import (
    BossStage,
)
from dokkan_scouter.ai.models.card_models import DokkanCard
from dokkan_scouter.ai.parsers.dokkandb_parser import infer_eza_seza_flags
from dokkan_scouter.integrations.dokkandb.client import DokkanDBClient


class TestEzaSezaAndEnrichmentRegressions:
    """Fix 1 regressions: step-based SEZA vs EZA distinction, super_attack enrichment, and baseline potential."""

    def test_pre_fields_do_not_misclassify_regular_eza_as_seza(self) -> None:
        reg_eza_ur = {
            "id": 1016031,
            "rarity": 4,
            "step": 7,
            "step_pre": 6,
            "eza_leader_skill": "Super TEQ Type Ki +3 and HP, ATK & DEF +130%",
            "eza_leader_skill_set_id_pre": 1016031,
            "eza_passive_skill_description": "*Basic effect(s)*\n- Damage reduction rate 77%",
            "eza_passive_skill_description_pre": "ATK & DEF 100%",
        }
        has_eza, has_seza = infer_eza_seza_flags(reg_eza_ur)
        assert has_eza is True
        assert has_seza is False

        real_seza_ur = {**reg_eza_ur, "id": 1003211, "step": 8, "step_pre": 7}
        has_eza_seza, has_seza_true = infer_eza_seza_flags(real_seza_ur)
        assert has_eza_seza is True
        assert has_seza_true is True

        reg_eza_lr = {
            "id": 1020001,
            "rarity": 5,
            "step": 3,
            "step_pre": 2,
            "eza_leader_skill": "Pure Saiyans +170%",
            "eza_leader_skill_set_id_pre": 1020001,
        }
        lr_eza, lr_seza = infer_eza_seza_flags(reg_eza_lr)
        assert lr_eza is True
        assert lr_seza is False

        real_seza_lr = {**reg_eza_lr, "step": 4, "step_pre": 3}
        lr_seza_eza, lr_seza_true = infer_eza_seza_flags(real_seza_lr)
        assert lr_seza_eza is True
        assert lr_seza_true is True

    def test_enrich_card_populates_super_attack(self) -> None:
        from dokkan_scouter.core.catalogs.syncer import enrich_card_data

        client = DokkanDBClient()
        sample_api_card = {
            "id": 1016031,
            "name": "Super Saiyan God Goku",
            "rarity": 4,
            "element": 11,
            "category_names": ["Pure Saiyans"],
            "category_ids": [17],
            "link_ids": [1],
            "eza_leader_skill": "Super TEQ +130%",
            "eza_passive_skill_description": "DR 77%",
            "special_descriptions": ["Causes supreme damage"],
            "special_descriptions_eza": ["Raises DEF for 1 turn and causes supreme damage"],
        }
        with (
            patch.object(client, "get_card", return_value=sample_api_card),
            patch.object(client, "get_links", return_value=[{"id": 1, "name": "Super Saiyan"}]),
        ):
            enriched = enrich_card_data(client, {"id": 1016031, "is_eza": True})
        assert enriched["super_attack"] == "Raises DEF for 1 turn and causes supreme damage"

    def test_effective_potential_baseline_on_ur_lr_zero(self) -> None:
        ur_zero = DokkanCard(id=99001, name="UR Zero Pot", rarity=4, potential_percent=0)
        lr_zero = DokkanCard(id=99002, name="LR Zero Pot", rarity=5, potential_percent=0)
        ur_79 = DokkanCard(id=99003, name="UR 79", rarity=4, potential_percent=79)
        sr_zero = DokkanCard(id=99004, name="SR Zero", rarity=3, potential_percent=0)
        assert get_effective_potential_percent(ur_zero) == 55
        assert get_effective_potential_percent(lr_zero) == 55
        assert get_effective_potential_percent(ur_79) == 79
        assert get_effective_potential_percent(sr_zero) == 0


def test_dokkandb_stage_boss_info_detects_aoe_sa_and_high_diff_multiplier(tmp_path: Path) -> None:
    from unittest.mock import MagicMock

    client = DokkanDBClient(cache_dir=str(tmp_path))
    raw_stage_stats = [
        {
            "id": 17370765,
            "name": "Ultimate Red Zone",
            "quest_name": "Pure Saiyans Edition Stage 6",
            "difficulty": 5,
            "enemy_info": {
                "battles": [
                    {
                        "rounds": [
                            {
                                "round_no": 1,
                                "enemies": [
                                    {
                                        "card_id": 9116001,
                                        "hp": 25_000_000,
                                        "attack": 850_000,
                                        "defence": 100_000,
                                        "multi_atk_num": 8,
                                        "enemy_skill_ids": [19420],
                                    }
                                ],
                            }
                        ]
                    }
                ]
            },
        }
    ]
    summary_cards = [{"id": 9116001, "name": "Super Saiyan Broly", "element": 23}]
    full_card = {
        "id": 9116001,
        "category_names": ["Movie Bosses", "Pure Saiyans"],
        "category_ids": [16, 17],
        "special_descriptions": ["Causes immense damage to all enemies"],
    }
    skills = [
        {
            "id": 19420,
            "name": "Guaranteed Hit",
            "description": "Disables Evasion and attacks guaranteed to hit",
        }
    ]

    mock_resp = MagicMock()
    mock_resp.status_code = 200
    mock_resp.json.return_value = raw_stage_stats
    with (
        patch("requests.get", return_value=mock_resp),
        patch.object(client, "get_cards_by_ids", return_value=summary_cards),
        patch.object(client, "get_card", return_value=full_card),
        patch.object(client, "get_enemy_skills_by_ids", return_value=skills),
    ):
        info = client.get_stage_boss_info(1737, 17370765, force_refresh=True)

    assert info is not None
    stage = BossStage.from_dokkandb(info)
    phase = stage.phases[0]
    assert phase.estimated_sa_damage == int(850_000 * 3.5)
    assert phase.has_aoe is True
    assert phase.cancels_dodge is True


def test_briefing_renders_two_line_character_metadata_lr_eza_subname() -> None:
    from types import SimpleNamespace

    from rich.console import Console

    from dokkan_scouter.ui.team_presentation import render_team_presentation

    lr_eza = DokkanCard(
        id=1030571,
        name="Super Saiyan God SS Evolved Vegeta",
        subname="True Warrior Race",
        rarity=5,
        element=13,
        is_eza=True,
    )
    rec = SimpleNamespace(
        leader=lr_eza,
        all_cards=[lr_eza],
        sub_units=[],
        rotation_a=SimpleNamespace(
            slot1=lr_eza, slot2=lr_eza, shared_ki_links=[], shared_links=[], synergy_score=0.0
        ),
        rotation_b=SimpleNamespace(
            slot1=lr_eza, slot2=lr_eza, shared_ki_links=[], shared_links=[], synergy_score=0.0
        ),
        floaters=[lr_eza],
        friend_leader=lr_eza,
        boss_stage=None,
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
    assert "LR · EZA" in out
    assert "True Warrior Race" in out


def test_boss_stage_from_dokkandb_item_slots_and_support_catalog() -> None:
    from dokkan_scouter.ai.catalogs.support_catalog import get_recommended_support_items

    explicit = BossStage.from_dokkandb(
        {"stage_id": 1, "event_id": 1, "event_name": "Red Zone", "max_item_slots": 2}
    )
    assert explicit.max_item_slots == 2

    smb = BossStage.from_dokkandb(
        {"stage_id": 17380143, "event_id": 1738, "event_name": "Supreme Magnificent Battle"}
    )
    assert smb.max_item_slots == 1
    smb_items = get_recommended_support_items(boss_stage=smb)
    assert len(smb_items) == 1
    assert smb_items[0]["name"] == "Whis"

    sbr = BossStage.from_dokkandb({"stage_id": 2, "event_id": 2, "event_name": "Super Battle Road"})
    assert sbr.max_item_slots == 4
    assert len(get_recommended_support_items(boss_stage=sbr)) == 4
    assert get_recommended_support_items(boss_stage=smb, no_items=True) == []
    assert get_recommended_support_items(max_items=0) == []


def test_parse_transformations_enriches_catalog_stub_from_detail_loader() -> None:
    """Catalog `transformation_data` stubs lacking passives/links are hydrated via `cached_detail_loader`."""
    raw_merged = {
        "id": 1031721,
        "name": "Golden Frieza + Gogeta",
        "rarity": 5,
        "element": 21,
        "passive_skill_description": "*Basic effect(s)*\n- Damage reduction rate 70%",
        "link_names": ["Shocking Speed", "Fierce Battle", "Legendary Power"],
        "link_ids": [60, 109, 125],
        "transformation_ids": [4031731],
        "transformation_data": [
            {
                "id": 4031731,
                "name": "Gogeta + Golden Frieza",
                "rarity": 5,
                "element": 21,
                "link_ids": [60, 97, 89, 109, 125],
            }
        ],
    }
    detail_4031731 = {
        "id": 4031731,
        "name": "Gogeta + Golden Frieza",
        "passive_skill_description": (
            "*Basic effect(s)*\n- High chance of evading enemy's attack\n"
            "*When 3 or more Super Class allies are on the team*\n- Damage reduction rate 40%"
        ),
        "special_descriptions": ["Massively raises ATK & DEF for 1 turn"],
        "link_skill_name_1": "Shocking Speed",
        "link_skill_name_2": "Prepared for Battle",
        "link_skill_name_3": "Over in a Flash",
        "link_skill_name_4": "Fierce Battle",
        "link_skill_name_5": "Legendary Power",
        "link_ids": [60, 97, 89, 109, 125],
    }

    from dokkan_scouter.ai.parsers.dokkandb_parser import parse_card_from_dokkandb

    def _loader(fid: int) -> dict[str, Any] | None:
        return detail_4031731 if fid == 4031731 else None

    card = parse_card_from_dokkandb(
        DokkanCard,
        raw_merged,
        cached_detail_loader=_loader,
    )
    assert len(card.transformations) == 1
    form_b = card.transformations[0]
    assert "Damage reduction rate 40%" in form_b.passive_skill_text
    assert "Prepared for Battle" in form_b.links
    assert form_b.passive_tags.dodge_chance_percent == 50
    assert len(form_b.passive_tags.team_conditional_buffs) == 1
