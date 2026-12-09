"""Persistence contract tests for all schema-v3 persisted files."""

from __future__ import annotations

import json
from typing import TYPE_CHECKING

import pytest
import yaml

from dokkan_eza_link_farmer.ai.catalogs.ownership_store import OwnershipStore
from dokkan_eza_link_farmer.ai.endgame.memory import EpisodicMemory
from dokkan_eza_link_farmer.automation.scanner.box_storage import (
    load_user_box_data,
    save_box,
)
from dokkan_eza_link_farmer.core.bot_engine import BotEngine
from dokkan_eza_link_farmer.core.system_tools import CURRENT_SCHEMA_VERSION

if TYPE_CHECKING:
    from pathlib import Path

pytestmark = pytest.mark.ci


def test_user_box_v3_roundtrip_and_invalid_inputs(tmp_path: Path) -> None:
    box_path = tmp_path / "user_box.json"
    cards = {101: {"card_id": 101, "name": "Goku", "rarity": "LR"}}
    save_box(str(box_path), cards, enrich=False)

    loaded = load_user_box_data(str(box_path))
    assert loaded["schema_version"] == CURRENT_SCHEMA_VERSION
    assert loaded["cards"][0]["card_id"] == 101

    bad_ver_path = tmp_path / "user_box_v2.json"
    bad_ver_path.write_text(
        json.dumps({"schema_version": 2, "cards": []}),
        encoding="utf-8",
    )
    with pytest.raises(ValueError, match="schema_version"):
        load_user_box_data(str(bad_ver_path))

    malformed_path = tmp_path / "user_box_bad.json"
    malformed_path.write_text("{not valid json", encoding="utf-8")
    with pytest.raises(ValueError, match="Corrupted JSON"):
        load_user_box_data(str(malformed_path))


def test_ownership_v3_roundtrip_and_invalid_inputs(tmp_path: Path) -> None:
    ownership_path = tmp_path / "ownership.json"
    store = OwnershipStore(path=ownership_path)
    store.mark_owned([1001])
    store.save()

    reloaded = OwnershipStore(path=ownership_path)
    assert reloaded.is_owned(1001)

    ownership_path.write_text(
        json.dumps({"schema_version": 2, "owned": [1001]}),
        encoding="utf-8",
    )
    mismatch_store = OwnershipStore(path=ownership_path)
    assert not mismatch_store.is_owned(1001)
    assert (tmp_path / "ownership.json.bak").exists()

    ownership_path.write_text("{corrupted", encoding="utf-8")
    corrupt_store = OwnershipStore(path=ownership_path)
    assert not corrupt_store.is_owned(1001)
    assert (tmp_path / "ownership.json.bak").exists()


def test_ai_memory_v3_roundtrip_and_invalid_inputs(tmp_path: Path) -> None:
    mem_path = tmp_path / "ai_memory.json"
    mem = EpisodicMemory(cache_path=mem_path)
    stage_data = mem.get_stage_data(999)
    stage_data["attempts"] = 3
    mem.save()

    reloaded = EpisodicMemory(cache_path=mem_path)
    assert reloaded.schema_version == CURRENT_SCHEMA_VERSION
    assert reloaded.get_stage_data(999)["attempts"] == 3

    mem_path.write_text(
        json.dumps({"schema_version": 2, "stages": {"999": {"attempts": 3}}}),
        encoding="utf-8",
    )
    mismatch = EpisodicMemory(cache_path=mem_path)
    assert mismatch.schema_version == CURRENT_SCHEMA_VERSION
    assert mismatch.get_stage_data(999)["attempts"] == 0
    assert (tmp_path / "ai_memory.json.bak").exists()

    mem_path.write_text("{not json", encoding="utf-8")
    corrupt = EpisodicMemory(cache_path=mem_path)
    assert corrupt.schema_version == CURRENT_SCHEMA_VERSION
    assert corrupt.get_stage_data(999)["attempts"] == 0
    assert (tmp_path / "ai_memory.json.bak").exists()


def test_settings_yaml_v3_roundtrip_and_invalid_inputs(tmp_path: Path) -> None:
    settings_path = tmp_path / "settings.yaml"
    settings_path.write_text(
        yaml.safe_dump({"schema_version": CURRENT_SCHEMA_VERSION, "language": "en"}),
        encoding="utf-8",
    )
    cfg = BotEngine(config_path=str(settings_path))
    assert cfg.config["schema_version"] == CURRENT_SCHEMA_VERSION
    assert cfg.config["language"] == "en"

    settings_path.write_text(
        yaml.safe_dump({"schema_version": 1, "language": "it"}),
        encoding="utf-8",
    )
    cfg_mismatch = BotEngine(config_path=str(settings_path))
    assert cfg_mismatch.config["schema_version"] == CURRENT_SCHEMA_VERSION
    assert (tmp_path / "settings.yaml.bak").exists()

    settings_path.write_text(":::\n\t- [invalid yaml", encoding="utf-8")
    cfg_corrupt = BotEngine(config_path=str(settings_path))
    assert cfg_corrupt.config["schema_version"] == CURRENT_SCHEMA_VERSION
    assert (tmp_path / "settings.yaml.bak").exists()
