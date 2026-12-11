"""End-to-end behavioral tests for EndgameRunner using FakeADBClient, VirtualClock, FakeDokkanDBClient, and synthetic frames.

Covers:
- Scenario A (Victory): deterministic solve -> team formation -> stage execution -> victory detection -> ai_memory.json persistence.
- Scenario B (Defeat + Retry): first run defeat -> post-defeat decision tree (InstantRetry / SurgicalReplace / DemoteLeader) -> second attempt to victory.
"""

from __future__ import annotations

import json
import time
from typing import TYPE_CHECKING, Any

import numpy as np
import pytest
from tests.harness.fake_adb import FakeADBClient
from tests.harness.fake_clock import VirtualClock
from tests.harness.fake_dokkandb import FakeDokkanDBClient
from tests.harness.fake_vision_frames import (
    create_synthetic_battle_frame,
    create_synthetic_difficulty_frame,
    create_synthetic_friend_select_frame,
    create_synthetic_results_frame,
    create_synthetic_team_confirm_frame,
    create_synthetic_team_edit_frame,
)
from tests.harness.scenario_runner import FakeVision, FastSyntheticFrame

from dokkan_scouter.ai.models.boss_models import BossPhase, BossStage
from dokkan_scouter.ai.models.card_models import DokkanCard
from dokkan_scouter.ai.models.skill_models import LeaderSkillSpec
from dokkan_scouter.automation.endgame import (
    EndgameResult,
    EndgameRunner,
    EndgameRunnerState,
)
from dokkan_scouter.automation.vision.game_state import GameState, StateDetector
from dokkan_scouter.core.storage.memory import EpisodicMemory

if TYPE_CHECKING:
    from pathlib import Path

pytestmark = pytest.mark.slow


def _as_fast_frame(
    canvas: np.ndarray,
    state: GameState | str,
    meta: dict[str, Any],
) -> FastSyntheticFrame:
    frame = canvas.view(FastSyntheticFrame)
    frame.state = state
    frame.meta_lookup = meta
    return frame


def _make_fast_frame(
    state: GameState | str,
    meta: dict[str, Any],
    width: int = 1080,
    height: int = 2400,
) -> FastSyntheticFrame:
    return _as_fast_frame(np.zeros((height, width, 3), dtype=np.uint8), state, meta)


def _build_enriched_test_box(path: Path) -> Path:
    """Writes a schema v3 enriched user_box.json with 8 Pure Saiyans / Super Class cards."""
    raw_cards = [
        {
            "id": 1001,
            "name": "LR Super Saiyan Goku",
            "subname": "Pinnacle of Fury",
            "rarity": 5,
            "element": 13,
            "leader_skill": "Pure Saiyans Category Ki +3 and HP, ATK & DEF +170%",
            "category_ids": [1, 18],
            "category_names": ["Pure Saiyans", "Movie Heroes"],
            "link_ids": [1, 2, 3, 5, 6],
            "link_names": [
                "Super Saiyan",
                "Kamehameha",
                "Prepared for Battle",
                "Fierce Battle",
                "Legendary Power",
            ],
            "passive_skill_description": "ATK & DEF +180%; Guards all attacks; reduces damage received by 40%",
            "special_descriptions": ["Causes mega-colossal damage and raises DEF"],
            "is_eza": True,
            "is_rainbow": True,
        },
        {
            "id": 1002,
            "name": "LR Super Saiyan Vegeta",
            "subname": "Proud Prince",
            "rarity": 5,
            "element": 10,
            "leader_skill": "Pure Saiyans Category Ki +3 and HP, ATK & DEF +150%",
            "category_ids": [1],
            "category_names": ["Pure Saiyans"],
            "link_ids": [1, 3, 5, 6],
            "link_names": [
                "Super Saiyan",
                "Prepared for Battle",
                "Fierce Battle",
                "Legendary Power",
            ],
            "passive_skill_description": "ATK & DEF +150%; reduces damage received by 30%",
            "special_descriptions": ["Causes mega-colossal damage and raises DEF"],
            "is_eza": True,
            "is_rainbow": True,
        },
        {
            "id": 1003,
            "name": "UR Super Saiyan 3 Goku",
            "subname": "Golden Fist",
            "rarity": 4,
            "element": 11,
            "category_ids": [1, 18],
            "category_names": ["Pure Saiyans", "Movie Heroes"],
            "link_ids": [1, 2, 4, 5],
            "link_names": ["Super Saiyan", "Kamehameha", "Over in a Flash", "Fierce Battle"],
            "passive_skill_description": "ATK & DEF +150%; great chance of evading enemy's attack",
            "special_descriptions": ["Causes immense damage to enemy"],
            "is_eza": True,
        },
        {
            "id": 1004,
            "name": "UR Bardock",
            "subname": "Battle Against Fate",
            "rarity": 4,
            "element": 12,
            "category_ids": [1],
            "category_names": ["Pure Saiyans"],
            "link_ids": [1, 3, 5],
            "link_names": ["Super Saiyan", "Prepared for Battle", "Fierce Battle"],
            "passive_skill_description": "ATK & DEF +140%; Guards all attacks when HP is 50% or more",
            "special_descriptions": ["Causes immense damage and raises DEF"],
            "is_eza": True,
        },
        {
            "id": 1005,
            "name": "UR Broly (Wrathful)",
            "subname": "Unstoppable Fury",
            "rarity": 4,
            "element": 20,
            "category_ids": [1],
            "category_names": ["Pure Saiyans"],
            "link_ids": [1, 3, 5],
            "link_names": ["Super Saiyan", "Prepared for Battle", "Fierce Battle"],
            "passive_skill_description": "ATK & DEF +130%",
            "special_descriptions": ["Causes supreme damage to enemy"],
        },
        {
            "id": 1006,
            "name": "UR God Goku",
            "subname": "Fierce God",
            "rarity": 4,
            "element": 14,
            "category_ids": [1, 18],
            "category_names": ["Pure Saiyans", "Movie Heroes"],
            "link_ids": [1, 3, 4, 5],
            "link_names": [
                "Super Saiyan",
                "Prepared for Battle",
                "Over in a Flash",
                "Fierce Battle",
            ],
            "passive_skill_description": "ATK & DEF +160%; Guards all attacks; 50% chance to evade",
            "special_descriptions": ["Causes immense damage and raises ATK & DEF"],
            "is_eza": True,
        },
        {
            "id": 1007,
            "name": "UR Raditz",
            "subname": "Ruthless Invader",
            "rarity": 4,
            "element": 24,
            "category_ids": [1],
            "category_names": ["Pure Saiyans"],
            "link_ids": [3, 5],
            "link_names": ["Prepared for Battle", "Fierce Battle"],
            "passive_skill_description": "ATK & DEF +80%",
            "special_descriptions": ["Causes supreme damage to enemy"],
        },
        {
            "id": 1008,
            "name": "LR Super Saiyan God Goku & Vegeta",
            "subname": "Infinite Power",
            "rarity": 5,
            "element": 11,
            "leader_skill": "Movie Heroes Category Ki +3 and HP, ATK & DEF +170%",
            "category_ids": [1, 18],
            "category_names": ["Pure Saiyans", "Movie Heroes"],
            "link_ids": [1, 2, 3, 4, 5, 6],
            "link_names": [
                "Super Saiyan",
                "Kamehameha",
                "Prepared for Battle",
                "Over in a Flash",
                "Fierce Battle",
                "Legendary Power",
            ],
            "passive_skill_description": "ATK & DEF +200%; Guards all attacks for 1 turn; reduces damage received by 30%",
            "special_descriptions": ["Causes mega-colossal damage and raises ATK & DEF"],
            "is_rainbow": True,
        },
    ]
    cards = [DokkanCard.from_dokkandb(raw) for raw in raw_cards]
    cards[0].leader_spec = LeaderSkillSpec(
        base_boost_pct=170,
        extra_boost_pct=30,
        main_category_ids=[1],
        extra_category_ids=[18],
    )
    cards[1].leader_spec = LeaderSkillSpec(
        base_boost_pct=150,
        main_category_ids=[1],
    )
    cards[7].leader_spec = LeaderSkillSpec(
        base_boost_pct=170,
        main_category_ids=[1, 18],
    )
    payload = {
        "cards": [c.to_dict() for c in cards],
    }
    path.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    return path


def _build_test_stage() -> BossStage:
    return BossStage(
        stage_id=60101,
        event_id=601,
        event_name="Red Zone [Movie Edition]",
        stage_name="Stage 1: Ledgic",
        phases=[
            BossPhase(
                phase_index=1,
                element=23,
                element_name="Extreme STR",
                hp=25_000_000,
                atk=450_000,
                estimated_sa_damage=1_100_000,
            )
        ],
    )


def test_e2e_endgame_victory_persists_winning_team(tmp_path: Path) -> None:
    """Scenario A: deterministic solve -> team formation -> stage execution -> victory -> ai_memory.json."""
    box_path = _build_enriched_test_box(tmp_path / "user_box.json")
    memory_path = tmp_path / "ai_memory.json"
    stage = _build_test_stage()

    adb = FakeADBClient(screen_size=(1080, 2400), max_taps=200)
    vision = FakeVision()
    detector = StateDetector(vision)
    dokkandb = FakeDokkanDBClient()

    f_team_confirm_form = _as_fast_frame(
        create_synthetic_team_confirm_frame(vision=vision),
        GameState.TEAM_CONFIRM,
        {
            "button_start": (810, 2112, 1.0),
            "button_team_formation": (864, 1176, 1.0),
        },
    )
    f_team_edit = _as_fast_frame(
        create_synthetic_team_edit_frame(filled_slots=6, vision=vision),
        GameState.TEAM_EDIT,
        {
            "button_confirm_formation": (950, 2112, 1.0),
            "button_deck_remove_all": (982, 720, 1.0),
        },
    )
    f_stage_select = _as_fast_frame(
        create_synthetic_difficulty_frame(vision=vision),
        GameState.STAGE_SELECT,
        {"diff_super": (540, 960, 1.0), "diff_z_hard": (540, 1320, 1.0)},
    )
    f_friend_select = _as_fast_frame(
        create_synthetic_friend_select_frame(vision=vision),
        GameState.FRIEND_SELECT,
        {
            "header_select_friend": (540, 360, 1.0),
            "button_friend_refresh": (885, 432, 1.0),
        },
    )
    f_team_confirm_start = _as_fast_frame(
        create_synthetic_team_confirm_frame(vision=vision),
        GameState.TEAM_CONFIRM,
        {
            "button_start": (810, 2112, 1.0),
            "button_team_formation": (864, 1176, 1.0),
        },
    )
    f_battle = _as_fast_frame(
        create_synthetic_battle_frame(auto_active=True, vision=vision),
        GameState.BATTLE_SCREEN,
        {
            "button_battle_menu": (162, 240, 1.0),
            "btn_auto_battle_on": (918, 240, 1.0),
            "button_item": (950, 2112, 1.0),
        },
    )
    f_results = _as_fast_frame(
        create_synthetic_results_frame(has_attempt_again=False, vision=vision),
        GameState.RESULTS_SCREEN,
        {
            "header_clear": (540, 360, 1.0),
            "button_ok": (540, 2040, 1.0),
        },
    )

    # Team formation flow: TEAM_CONFIRM -> TEAM_EDIT -> STAGE_SELECT (for stage entry)
    def on_team_formation_tap(_x: int, _y: int) -> None:
        if adb.current_frame is f_team_confirm_form:
            adb.set_current_frame(f_team_edit)

    def on_confirm_formation_tap(_x: int, _y: int) -> None:
        if adb.current_frame is f_team_edit:
            adb.set_current_frame(f_stage_select)

    # Stage entry & battle flow: STAGE_SELECT -> FRIEND_SELECT -> TEAM_CONFIRM -> BATTLE -> RESULTS
    def on_diff_tap(_x: int, _y: int) -> None:
        if adb.current_frame is f_stage_select:
            adb.set_current_frame(f_friend_select)

    def on_friend_tap(_x: int, _y: int) -> None:
        if adb.current_frame is f_friend_select:
            adb.set_current_frame(f_team_confirm_start)

    def on_start_tap(_x: int, _y: int) -> None:
        if adb.current_frame is f_team_confirm_start:
            adb.set_current_frame(f_battle)

    def on_battle_orb_tap(_x: int, _y: int) -> None:
        if adb.current_frame is f_battle:
            adb.set_current_frame(f_results)

    adb.add_box_transition(750, 1050, 1000, 1300, callback=on_team_formation_tap)
    adb.add_box_transition(800, 1950, 1050, 2250, callback=on_confirm_formation_tap)
    adb.add_box_transition(400, 800, 700, 1500, callback=on_diff_tap)
    adb.add_box_transition(400, 650, 700, 900, callback=on_friend_tap)
    adb.add_box_transition(650, 1950, 950, 2250, callback=on_start_tap)
    # Ki orb row in _handle_smart_battle_turn is at y = 0.53 * 2400 = 1272
    adb.add_box_transition(100, 1200, 950, 1350, callback=on_battle_orb_tap)

    adb.set_current_frame(f_team_confirm_form)

    runner = EndgameRunner(
        adb=adb,
        vision=vision,
        detector=detector,
        dokkandb=dokkandb,
        user_box_path=box_path,
        memory_path=memory_path,
        memory=EpisodicMemory(cache_path=memory_path, ephemeral=False),
        boss_stage=stage,
        max_attempts=3,
        dry_run=False,
        enable_telemetry=True,
    )

    start = time.perf_counter()
    with VirtualClock():
        result: EndgameResult = runner.run(stage)
    elapsed = time.perf_counter() - start

    assert elapsed < 30.0
    assert result.success is True
    assert result.attempts == 1
    assert runner.current_state == EndgameRunnerState.COMPLETED
    assert len(result.winning_team) == 6
    assert len(adb.tap_history) >= 5

    # Verify ai_memory.json persisted the winning team in tmp_path
    assert memory_path.exists()
    saved_memory = json.loads(memory_path.read_text(encoding="utf-8"))
    stage_entry = saved_memory["stages"][str(stage.stage_id)]
    assert stage_entry["cleared"] is True
    assert stage_entry["victories"] == 1
    assert stage_entry["winning_team"] == [c.id for c in result.winning_team]


def test_e2e_endgame_defeat_then_retry_to_victory(tmp_path: Path) -> None:
    """Scenario B: first run defeat -> post-defeat decision tree -> second attempt to victory."""
    box_path = _build_enriched_test_box(tmp_path / "user_box.json")
    memory_path = tmp_path / "ai_memory.json"
    stage = _build_test_stage()

    adb = FakeADBClient(screen_size=(1080, 2400), max_taps=300)
    vision = FakeVision()
    detector = StateDetector(vision)
    dokkandb = FakeDokkanDBClient()

    f_team_confirm_form = _as_fast_frame(
        create_synthetic_team_confirm_frame(vision=vision),
        GameState.TEAM_CONFIRM,
        {
            "button_start": (810, 2112, 1.0),
            "button_team_formation": (864, 1176, 1.0),
        },
    )
    f_team_edit = _as_fast_frame(
        create_synthetic_team_edit_frame(filled_slots=6, vision=vision),
        GameState.TEAM_EDIT,
        {
            "button_confirm_formation": (950, 2112, 1.0),
            "button_deck_remove_all": (982, 720, 1.0),
        },
    )

    # Attempt 1 frames (ends in GAME_OVER)
    f_stage_1 = _as_fast_frame(
        create_synthetic_difficulty_frame(vision=vision),
        GameState.STAGE_SELECT,
        {"diff_super": (540, 960, 1.0), "diff_z_hard": (540, 1320, 1.0)},
    )
    f_friend_1 = _as_fast_frame(
        create_synthetic_friend_select_frame(vision=vision),
        GameState.FRIEND_SELECT,
        {
            "header_select_friend": (540, 360, 1.0),
            "button_friend_refresh": (885, 432, 1.0),
        },
    )
    f_confirm_1 = _as_fast_frame(
        create_synthetic_team_confirm_frame(vision=vision),
        GameState.TEAM_CONFIRM,
        {
            "button_start": (810, 2112, 1.0),
            "button_team_formation": (864, 1176, 1.0),
        },
    )
    f_battle_1 = _as_fast_frame(
        create_synthetic_battle_frame(auto_active=True, vision=vision),
        GameState.BATTLE_SCREEN,
        {
            "button_battle_menu": (162, 240, 1.0),
            "btn_auto_battle_on": (918, 240, 1.0),
            "button_item": (950, 2112, 1.0),
        },
    )
    f_game_over = _make_fast_frame(
        GameState.GAME_OVER,
        {
            "popup_game_over": (540, 1000, 1.0),
            "button_cancel": (540, 1560, 1.0),
        },
    )

    # Attempt 2 frames (ends in RESULTS_SCREEN -> victory)
    f_stage_2 = _as_fast_frame(
        create_synthetic_difficulty_frame(vision=vision),
        GameState.STAGE_SELECT,
        {"diff_super": (540, 960, 1.0), "diff_z_hard": (540, 1320, 1.0)},
    )
    f_friend_2 = _as_fast_frame(
        create_synthetic_friend_select_frame(vision=vision),
        GameState.FRIEND_SELECT,
        {
            "header_select_friend": (540, 360, 1.0),
            "button_friend_refresh": (885, 432, 1.0),
        },
    )
    f_confirm_2 = _as_fast_frame(
        create_synthetic_team_confirm_frame(vision=vision),
        GameState.TEAM_CONFIRM,
        {
            "button_start": (810, 2112, 1.0),
            "button_team_formation": (864, 1176, 1.0),
        },
    )
    f_battle_2 = _as_fast_frame(
        create_synthetic_battle_frame(auto_active=True, vision=vision),
        GameState.BATTLE_SCREEN,
        {
            "button_battle_menu": (162, 240, 1.0),
            "btn_auto_battle_on": (918, 240, 1.0),
            "button_item": (950, 2112, 1.0),
        },
    )
    f_results_2 = _as_fast_frame(
        create_synthetic_results_frame(has_attempt_again=False, vision=vision),
        GameState.RESULTS_SCREEN,
        {
            "header_clear": (540, 360, 1.0),
            "button_ok": (540, 2040, 1.0),
        },
    )

    attempt_state = {"num": 1}

    def on_team_formation_tap(_x: int, _y: int) -> None:
        if adb.current_frame is f_team_confirm_form:
            adb.set_current_frame(f_team_edit)

    def on_confirm_formation_tap(_x: int, _y: int) -> None:
        if adb.current_frame is f_team_edit:
            adb.set_current_frame(f_stage_1 if attempt_state["num"] == 1 else f_stage_2)

    def on_diff_tap(_x: int, _y: int) -> None:
        if adb.current_frame is f_stage_1:
            adb.set_current_frame(f_friend_1)
        elif adb.current_frame is f_stage_2:
            adb.set_current_frame(f_friend_2)

    def on_friend_tap(_x: int, _y: int) -> None:
        if adb.current_frame is f_friend_1:
            adb.set_current_frame(f_confirm_1)
        elif adb.current_frame is f_friend_2:
            adb.set_current_frame(f_confirm_2)

    def on_start_tap(_x: int, _y: int) -> None:
        if adb.current_frame is f_confirm_1:
            adb.set_current_frame(f_battle_1)
        elif adb.current_frame is f_confirm_2:
            adb.set_current_frame(f_battle_2)

    def on_battle_orb_tap(_x: int, _y: int) -> None:
        if adb.current_frame is f_battle_1:
            adb.set_current_frame(f_game_over)
        elif adb.current_frame is f_battle_2:
            adb.set_current_frame(f_results_2)

    def on_game_over_cancel(_x: int, _y: int) -> None:
        if adb.current_frame is f_game_over:
            attempt_state["num"] = 2
            # Next attempt starts from STAGE_SELECT (or TEAM_CONFIRM if team adapted)
            adb.set_current_frame(f_stage_2)

    adb.add_box_transition(750, 1050, 1000, 1300, callback=on_team_formation_tap)
    adb.add_box_transition(800, 1950, 1050, 2250, callback=on_confirm_formation_tap)
    adb.add_box_transition(400, 800, 700, 1500, callback=on_diff_tap)
    adb.add_box_transition(400, 650, 700, 900, callback=on_friend_tap)
    adb.add_box_transition(650, 1950, 950, 2250, callback=on_start_tap)
    adb.add_box_transition(100, 1200, 950, 1350, callback=on_battle_orb_tap)
    adb.add_box_transition(400, 1450, 700, 1650, callback=on_game_over_cancel)

    adb.set_current_frame(f_team_confirm_form)

    runner = EndgameRunner(
        adb=adb,
        vision=vision,
        detector=detector,
        dokkandb=dokkandb,
        user_box_path=box_path,
        memory_path=memory_path,
        memory=EpisodicMemory(cache_path=memory_path, ephemeral=False),
        boss_stage=stage,
        max_attempts=3,
        dry_run=False,
        enable_telemetry=True,
    )

    start = time.perf_counter()
    with VirtualClock():
        result: EndgameResult = runner.run(stage)
    elapsed = time.perf_counter() - start

    assert elapsed < 30.0
    assert result.success is True
    assert result.attempts == 2
    assert runner.current_state == EndgameRunnerState.COMPLETED
    assert len(result.failure_reports) == 1
    assert len(result.decisions) == 1
    assert result.decisions[0].action in (
        "InstantRetry",
        "SurgicalReplace",
        "SurgicalSwap",
        "DemoteLeader",
        "LeaderSwitch",
    )
    assert len(adb.tap_history) >= 8

    # Verify ai_memory.json recorded both the defeat and the subsequent victory
    assert memory_path.exists()
    saved_memory = json.loads(memory_path.read_text(encoding="utf-8"))
    stage_entry = saved_memory["stages"][str(stage.stage_id)]
    assert stage_entry["cleared"] is True
    assert stage_entry["attempts"] == 2
    assert stage_entry["victories"] == 1
    assert len(stage_entry["history"]) == 2
