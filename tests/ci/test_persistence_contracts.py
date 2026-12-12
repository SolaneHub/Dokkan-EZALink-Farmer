"""Persistence contract tests for all persisted JSON and YAML files."""

from __future__ import annotations

import json
from typing import TYPE_CHECKING

import pytest
import yaml

from dokkan_scouter.core.bot_engine import BotEngine
from dokkan_scouter.core.storage.box_store import (
    load_user_box_data,
    save_box,
)
from dokkan_scouter.core.storage.memory import EpisodicMemory
from dokkan_scouter.core.storage.ownership_store import OwnershipStore

if TYPE_CHECKING:
    from pathlib import Path

pytestmark = pytest.mark.ci


def test_user_box_roundtrip_and_invalid_inputs(tmp_path: Path) -> None:
    box_path = tmp_path / "user_box.json"
    cards = {101: {"card_id": 101, "name": "Goku", "rarity": "LR"}}
    save_box(str(box_path), cards, enrich=False)

    loaded = load_user_box_data(str(box_path))
    assert loaded["cards"][0]["card_id"] == 101

    non_dict_path = tmp_path / "user_box_list.json"
    non_dict_path.write_text(
        json.dumps([1, 2, 3]),
        encoding="utf-8",
    )
    with pytest.raises(TypeError, match="expected JSON object"):
        load_user_box_data(str(non_dict_path))

    malformed_path = tmp_path / "user_box_bad.json"
    malformed_path.write_text("{not valid json", encoding="utf-8")
    with pytest.raises(ValueError, match="Corrupted JSON"):
        load_user_box_data(str(malformed_path))


def test_ownership_roundtrip_and_invalid_inputs(tmp_path: Path) -> None:
    ownership_path = tmp_path / "ownership.json"
    store = OwnershipStore(path=ownership_path)
    store.mark_owned([1001])
    store.save()

    reloaded = OwnershipStore(path=ownership_path)
    assert reloaded.is_owned(1001)

    ownership_path.write_text(
        json.dumps([1001]),
        encoding="utf-8",
    )
    non_dict_store = OwnershipStore(path=ownership_path)
    assert not non_dict_store.is_owned(1001)
    assert (tmp_path / "ownership.json.bak").exists()

    (tmp_path / "ownership.json.bak").unlink()
    ownership_path.write_text("{corrupted", encoding="utf-8")
    corrupt_store = OwnershipStore(path=ownership_path)
    assert not corrupt_store.is_owned(1001)
    assert (tmp_path / "ownership.json.bak").exists()


def test_ai_memory_roundtrip_and_invalid_inputs(tmp_path: Path) -> None:
    mem_path = tmp_path / "ai_memory.json"
    mem = EpisodicMemory(cache_path=mem_path)
    stage_data = mem.get_stage_data(999)
    stage_data["attempts"] = 3
    mem.save()

    reloaded = EpisodicMemory(cache_path=mem_path)
    assert reloaded.get_stage_data(999)["attempts"] == 3

    mem_path.write_text(
        json.dumps(["not", "a", "dict"]),
        encoding="utf-8",
    )
    non_dict = EpisodicMemory(cache_path=mem_path)
    assert non_dict.get_stage_data(999)["attempts"] == 0
    assert (tmp_path / "ai_memory.json.bak").exists()

    (tmp_path / "ai_memory.json.bak").unlink()
    mem_path.write_text("{not json", encoding="utf-8")
    corrupt = EpisodicMemory(cache_path=mem_path)
    assert corrupt.get_stage_data(999)["attempts"] == 0
    assert (tmp_path / "ai_memory.json.bak").exists()


def test_settings_yaml_roundtrip_and_invalid_inputs(tmp_path: Path) -> None:
    settings_path = tmp_path / "settings.yaml"
    settings_path.write_text(
        yaml.safe_dump({"bot": {"loop_delay": 0.5}}),
        encoding="utf-8",
    )
    cfg = BotEngine(config_path=str(settings_path))
    assert cfg.config["bot"]["loop_delay"] == 0.5

    settings_path.write_text(
        yaml.safe_dump(["not", "a", "mapping"]),
        encoding="utf-8",
    )
    cfg_non_dict = BotEngine(config_path=str(settings_path))
    assert "bot" in cfg_non_dict.config
    assert (tmp_path / "settings.yaml.bak").exists()

    (tmp_path / "settings.yaml.bak").unlink()
    settings_path.write_text(":::\n\t- [invalid yaml", encoding="utf-8")
    cfg_corrupt = BotEngine(config_path=str(settings_path))
    assert "bot" in cfg_corrupt.config
    assert (tmp_path / "settings.yaml.bak").exists()
