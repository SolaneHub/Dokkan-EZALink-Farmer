"""Tests for EndgameRunner full lifecycle, edge cases, CLI integration, and BotEngine wiring."""

from __future__ import annotations

import json
from pathlib import Path
from typing import TYPE_CHECKING, Any, Literal

import pytest
from tests.harness.fake_adb import FakeADBClient
from tests.harness.fake_dokkandb import FakeDokkanDBClient

from dokkan_scouter.ai.endgame.telemetry import (
    CombatFrame,
    CombatTelemetryTracker,
    TurnSnapshot,
)
from dokkan_scouter.automation.endgame import (
    EndgameResult,
    EndgameRunner,
    EndgameRunnerState,
)
from dokkan_scouter.core.bot_engine import BotEngine
from dokkan_scouter.core.catalogs.boss_catalog import (
    get_boss_stage,
)
from dokkan_scouter.core.storage.box_store import get_user_box_card_ids, load_user_box_data
from dokkan_scouter.core.storage.memory import EpisodicMemory

if TYPE_CHECKING:
    from dokkan_scouter.ai.models.boss_models import BossStage
    from dokkan_scouter.ai.models.card_models import DokkanCard

_BOSS_FIXTURE_PATH = (
    Path(__file__).resolve().parent.parent / "fixtures" / "boss_stages_fixture.json"
)


class TestEndgameRunnerFullLifecycle:
    """Simulates the 3-Run End-to-End Orchestrator Loop."""

    def test_endgame_runner_3_run_lifecycle(
        self,
        test_box_and_stage: tuple[list[DokkanCard], BossStage, Path, Path],
        fake_dokkandb: FakeDokkanDBClient,
    ) -> None:
        _cards, stage, box_path, memory_path = test_box_and_stage

        status_logs: list[str] = []
        recorded_culprit_id: list[int] = []

        def battle_simulator(
            attempt_num: int, current_team: list[DokkanCard], _target_stage: BossStage
        ) -> tuple[Literal["victory", "defeat"], TurnSnapshot, list[CombatFrame]]:
            if attempt_num == 1:
                culprit_card = current_team[4]
                recorded_culprit_id.append(culprit_card.id)
                snap = TurnSnapshot(
                    turn_number=3,
                    boss_phase_index=2,
                    boss_element=22,
                    boss_element_name="Extreme INT",
                    boss_hp_percent=60.0,
                    player_hp_percent=15.0,
                    active_rotation=[current_team[0], current_team[1], culprit_card],
                )
                frames = [
                    CombatFrame(
                        frame_id=1,
                        active_slot=1,
                        target_card_id=current_team[0].id,
                        incoming_damage=20000,
                        player_hp_after=80.0,
                    ),
                    CombatFrame(
                        frame_id=2,
                        active_slot=2,
                        target_card_id=current_team[1].id,
                        incoming_damage=15000,
                        player_hp_after=65.0,
                    ),
                    CombatFrame(
                        frame_id=3,
                        active_slot=3,
                        target_card_id=culprit_card.id,
                        incoming_damage=500000,
                        player_hp_after=0.0,
                        is_lethal=True,
                    ),
                ]
                return ("defeat", snap, frames)

            if attempt_num == 2:
                snap = TurnSnapshot(
                    turn_number=6,
                    boss_phase_index=3,
                    boss_element=21,
                    boss_element_name="Extreme TEQ",
                    boss_hp_percent=12.0,
                    player_hp_percent=5.0,
                    active_rotation=[current_team[0], current_team[1], current_team[2]],
                )
                frames = [
                    CombatFrame(
                        frame_id=1,
                        active_slot=1,
                        target_card_id=current_team[0].id,
                        incoming_damage=500000,
                        player_hp_after=0.0,
                        is_lethal=True,
                    )
                ]
                return ("defeat", snap, frames)

            if attempt_num == 3:
                snap = TurnSnapshot(
                    turn_number=7,
                    boss_phase_index=3,
                    boss_element=21,
                    boss_element_name="Extreme TEQ",
                    boss_hp_percent=0.0,
                    player_hp_percent=45.0,
                    active_rotation=[current_team[0], current_team[1], current_team[2]],
                )
                return ("victory", snap, [])

            raise AssertionError(f"Unexpected attempt number: {attempt_num}")

        memory = EpisodicMemory(cache_path=memory_path)
        tracker = CombatTelemetryTracker(episodic_memory=memory)

        runner = EndgameRunner(
            user_box_path=box_path,
            box_data_loader=load_user_box_data,
            memory_path=memory_path,
            memory=memory,
            telemetry_tracker=tracker,
            dokkandb=fake_dokkandb,
            boss_stage=stage,
            max_attempts=10,
            dry_run=True,
            battle_simulator=battle_simulator,
            on_status=status_logs.append,
        )

        result: EndgameResult = runner.run(stage)

        assert result.success is True
        assert result.attempts == 3
        assert len(result.winning_team) == 6

        assert len(result.decisions) == 2
        decision_run1 = result.decisions[0]
        assert decision_run1.action == "SurgicalReplace"
        assert recorded_culprit_id[0] in decision_run1.replaced_card_ids
        assert len(decision_run1.new_card_ids) == 1

        decision_run2 = result.decisions[1]
        assert decision_run2.action == "InstantRetry"
        assert decision_run2.replaced_card_ids == []
        assert "Final Phase Boss HP < 20%" in decision_run2.reason

        formation_logs = [m for m in status_logs if "[Step B] Team modified" in m]
        assert len(formation_logs) == 2
        assert "target_slot=None" in formation_logs[0]
        assert "target_slot=5" in formation_logs[1]
        assert runner.equipped_team_ids == [c.id for c in result.winning_team]

        assert memory_path.exists()
        saved_memory = json.loads(memory_path.read_text(encoding="utf-8"))
        stage_data = saved_memory["stages"][str(stage.stage_id)]
        assert stage_data["cleared"] is True
        assert stage_data["winning_team"] == [c.id for c in result.winning_team]
        assert stage_data["attempts"] == 3
        assert stage_data["victories"] == 1
        assert len(stage_data["history"]) == 3


class TestEndgameRunnerEdgeCases:
    """Verifies boundary conditions, max attempts limit, and error handling."""

    def test_max_attempts_limit_reached(
        self,
        test_box_and_stage: tuple[list[DokkanCard], BossStage, Path, Path],
        fake_dokkandb: FakeDokkanDBClient,
    ) -> None:
        _cards, stage, box_path, memory_path = test_box_and_stage

        def always_die(
            _attempt_num: int, current_team: list[DokkanCard], _target_stage: BossStage
        ) -> tuple[Literal["defeat"], TurnSnapshot, list[CombatFrame]]:
            snap = TurnSnapshot(
                turn_number=1,
                boss_phase_index=1,
                boss_element=24,
                boss_element_name="Extreme PHY",
                boss_hp_percent=95.0,
                player_hp_percent=0.0,
                active_rotation=[current_team[0], current_team[1], current_team[2]],
            )
            return ("defeat", snap, [])

        runner = EndgameRunner(
            user_box_path=box_path,
            box_data_loader=load_user_box_data,
            memory_path=memory_path,
            memory=EpisodicMemory(cache_path=memory_path, ephemeral=True),
            dokkandb=fake_dokkandb,
            boss_stage=stage,
            max_attempts=3,
            dry_run=True,
            battle_simulator=always_die,
        )

        res = runner.run(stage)

        assert res.success is False
        assert res.attempts == 3
        assert runner.current_state == EndgameRunnerState.MAX_ATTEMPTS_REACHED
        assert "Failed to clear stage" in res.message

    def test_runner_stop_signal(
        self, test_box_and_stage: tuple[list[DokkanCard], BossStage, Path, Path]
    ) -> None:
        _cards, stage, box_path, memory_path = test_box_and_stage
        runner = EndgameRunner(
            user_box_path=box_path,
            memory_path=memory_path,
            boss_stage=stage,
            max_attempts=5,
            dry_run=True,
        )
        runner.stop()
        assert runner.is_stopped() is True
        res = runner.run(stage)
        assert res.success is False
        assert res.attempts == 0

    def test_endgame_runner_with_catalog_stage_broly(
        self,
        test_box_and_stage: tuple[list[DokkanCard], BossStage, Path, Path],
        fake_dokkandb: FakeDokkanDBClient,
    ) -> None:
        _cards, _, box_path, memory_path = test_box_and_stage
        broly_stage = get_boss_stage("rz_broly", file_path=_BOSS_FIXTURE_PATH)

        def instant_win_sim(
            _attempt_num: int, current_team: list[DokkanCard], _target_stage: BossStage
        ) -> tuple[Literal["victory"], TurnSnapshot, list[CombatFrame]]:
            snap = TurnSnapshot(
                turn_number=4,
                boss_phase_index=4,
                boss_element=20,
                boss_element_name="Extreme AGL",
                boss_hp_percent=0.0,
                player_hp_percent=80.0,
                active_rotation=[current_team[0], current_team[1], current_team[2]],
            )
            return ("victory", snap, [])

        adb = FakeADBClient()
        runner = EndgameRunner(
            adb=adb,
            user_box_path=box_path,
            box_data_loader=load_user_box_data,
            memory_path=memory_path,
            dokkandb=fake_dokkandb,
            boss_stage=broly_stage,
            max_attempts=3,
            dry_run=True,
            battle_simulator=instant_win_sim,
        )

        res = runner.run(broly_stage)

        assert res.success is True
        assert res.attempts == 1
        assert len(res.winning_team) == 6
        assert res.stage is not None
        assert res.stage.stage_id == 10101
        assert adb.tap_history == []

    def test_endgame_runner_friend_leader_immunity(
        self,
        test_box_and_stage: tuple[list[DokkanCard], BossStage, Path, Path],
        fake_dokkandb: FakeDokkanDBClient,
    ) -> None:
        _cards, stage, box_path, memory_path = test_box_and_stage

        def friend_death_then_win(
            attempt_num: int, current_team: list[DokkanCard], _target_stage: BossStage
        ) -> tuple[Literal["victory", "defeat"], TurnSnapshot, list[CombatFrame]]:
            if attempt_num == 1:
                snap = TurnSnapshot(
                    turn_number=3,
                    boss_phase_index=2,
                    boss_element=22,
                    boss_element_name="Extreme INT",
                    boss_hp_percent=70.0,
                    player_hp_percent=0.0,
                    active_rotation=[current_team[0], current_team[1], current_team[2]],
                )
                frames = [
                    CombatFrame(
                        frame_id=1,
                        active_slot=7,
                        target_card_id=999,
                        incoming_damage=600000,
                        player_hp_after=0.0,
                        is_lethal=True,
                    )
                ]
                return ("defeat", snap, frames)
            snap = TurnSnapshot(
                turn_number=5,
                boss_phase_index=3,
                boss_element=21,
                boss_element_name="Extreme TEQ",
                boss_hp_percent=0.0,
                player_hp_percent=100.0,
                active_rotation=[current_team[0], current_team[1], current_team[2]],
            )
            return ("victory", snap, [])

        runner = EndgameRunner(
            user_box_path=box_path,
            box_data_loader=load_user_box_data,
            memory_path=memory_path,
            memory=EpisodicMemory(cache_path=memory_path, ephemeral=True),
            dokkandb=fake_dokkandb,
            boss_stage=stage,
            max_attempts=3,
            dry_run=True,
            battle_simulator=friend_death_then_win,
        )

        res = runner.run(stage)

        assert res.success is True
        assert res.attempts == 2
        assert len(res.decisions) == 1
        assert res.decisions[0].action == "InstantRetry"
        assert "Friend Leader (Slot 7)" in res.decisions[0].reason

    def test_bot_engine_run_ai_endgame_sync(
        self,
        test_box_and_stage: tuple[list[DokkanCard], BossStage, Path, Path],
        fake_dokkandb: FakeDokkanDBClient,
    ) -> None:
        _cards, stage, box_path, memory_path = test_box_and_stage

        def win_sim(
            _attempt_num: int, current_team: list[DokkanCard], _target_stage: BossStage
        ) -> tuple[Literal["victory"], TurnSnapshot, list[CombatFrame]]:
            snap = TurnSnapshot(
                turn_number=1,
                boss_phase_index=1,
                boss_element=24,
                boss_element_name="Extreme PHY",
                boss_hp_percent=0.0,
                player_hp_percent=95.0,
                active_rotation=[current_team[0], current_team[1], current_team[2]],
            )
            return ("victory", snap, [])

        class _HarnessBotEngine(BotEngine):
            def _create_endgame_runner(
                self,
                stage_identifier: int | str | Any = 10101,
                max_attempts: int | None = None,
                dry_run: bool = False,
                force_solve: bool = False,
                mission_batch: Any | None = None,
                mission_batches: list[Any] | None = None,
                auto_bundle_missions: bool = False,
                enable_telemetry: bool = False,
                target_event: dict[str, Any] | None = None,
                stage_num: int | None = None,
                preferred_difficulty: str | None = None,
                difficulty: int | None = None,
            ) -> EndgameRunner:
                _ = (
                    stage_identifier,
                    force_solve,
                    mission_batch,
                    mission_batches,
                    auto_bundle_missions,
                    enable_telemetry,
                    target_event,
                    stage_num,
                    preferred_difficulty,
                    difficulty,
                )
                return EndgameRunner(
                    adb=FakeADBClient(),
                    dokkandb=fake_dokkandb,
                    user_box_path=box_path,
                    box_data_loader=load_user_box_data,
                    memory_path=memory_path,
                    boss_stage=stage,
                    max_attempts=max_attempts or 5,
                    dry_run=dry_run,
                    battle_simulator=win_sim,
                )

        engine = _HarnessBotEngine()
        res = engine.run_ai_endgame_sync(10101, dry_run=True, max_attempts=5)
        assert res.success is True
        assert res.attempts == 1
        assert len(res.winning_team) == 6
        assert res.stage is not None
        assert res.stage.stage_id == stage.stage_id

    def test_bot_engine_start_ai_endgame_background(
        self,
        test_box_and_stage: tuple[list[DokkanCard], BossStage, Path, Path],
        fake_dokkandb: FakeDokkanDBClient,
    ) -> None:
        _cards, stage, box_path, memory_path = test_box_and_stage

        def slow_win_sim(
            _attempt_num: int, current_team: list[DokkanCard], _target_stage: BossStage
        ) -> tuple[Literal["victory"], TurnSnapshot, list[CombatFrame]]:
            snap = TurnSnapshot(
                turn_number=1,
                boss_phase_index=1,
                boss_element=24,
                boss_element_name="Extreme PHY",
                boss_hp_percent=0.0,
                player_hp_percent=95.0,
                active_rotation=[current_team[0], current_team[1], current_team[2]],
            )
            return ("victory", snap, [])

        class _HarnessBotEngine(BotEngine):
            def _create_endgame_runner(
                self,
                stage_identifier: int | str | Any = 10101,
                max_attempts: int | None = None,
                dry_run: bool = False,
                force_solve: bool = False,
                mission_batch: Any | None = None,
                mission_batches: list[Any] | None = None,
                auto_bundle_missions: bool = False,
                enable_telemetry: bool = False,
                target_event: dict[str, Any] | None = None,
                stage_num: int | None = None,
                preferred_difficulty: str | None = None,
                difficulty: int | None = None,
            ) -> EndgameRunner:
                _ = (
                    stage_identifier,
                    force_solve,
                    mission_batch,
                    mission_batches,
                    auto_bundle_missions,
                    enable_telemetry,
                    target_event,
                    stage_num,
                    preferred_difficulty,
                    difficulty,
                )
                return EndgameRunner(
                    adb=FakeADBClient(),
                    dokkandb=fake_dokkandb,
                    user_box_path=box_path,
                    box_data_loader=load_user_box_data,
                    memory_path=memory_path,
                    boss_stage=stage,
                    max_attempts=max_attempts or 2,
                    dry_run=dry_run,
                    battle_simulator=slow_win_sim,
                )

        engine = _HarnessBotEngine()
        started = engine.start_ai_endgame(10101, dry_run=True, max_attempts=2)
        assert started is True
        assert engine.current_task is not None
        engine.stop_task()
        assert engine.is_task_running() is False

    @pytest.mark.parametrize(
        ("argv", "expected_stage"),
        [
            (["dokkan-scouter", "ai-run", "--stage", "10101", "--dry-run"], "10101"),
            (["dokkan-scouter", "ai-run", "--dry-run"], None),
        ],
    )
    def test_cli_ai_run_argument_parsing(
        self,
        monkeypatch: pytest.MonkeyPatch,
        argv: list[str],
        expected_stage: str | None,
    ) -> None:
        import sys

        from dokkan_scouter.__main__ import main
        from dokkan_scouter.core.system_tools import SingleInstanceMutex
        from dokkan_scouter.ui.cli import TerminalCLI

        calls: list[tuple[Any, bool, int | None]] = []

        def _record_handle(
            _self: Any,
            target_stage: Any = None,
            *,
            dry_run: bool = False,
            max_attempts: int | None = None,
        ) -> None:
            calls.append((target_stage, dry_run, max_attempts))

        def _acquire(_self: SingleInstanceMutex) -> bool:
            return True

        def _release(_self: SingleInstanceMutex) -> None:
            return None

        monkeypatch.setattr(sys, "argv", argv)
        monkeypatch.setattr(SingleInstanceMutex, "acquire", _acquire)
        monkeypatch.setattr(SingleInstanceMutex, "release", _release)
        monkeypatch.setattr(TerminalCLI, "handle_ai_endgame_run", _record_handle)

        main()
        assert calls == [(expected_stage, True, None)]

    def test_dokkandb_user_box_cache_path_priority(self, tmp_path: Path) -> None:
        test_box = tmp_path / "user_box.json"
        test_payload = {"cards": [{"id": 1099991, "name": "Test Card"}]}
        test_box.write_text(json.dumps(test_payload), encoding="utf-8")

        box_ids = get_user_box_card_ids(path=str(test_box))
        assert 1099991 in box_ids

    def test_get_boss_stage_dokkandb_numeric_stage_id(self) -> None:
        class _StageDokkanDB(FakeDokkanDBClient):
            def __init__(self) -> None:
                super().__init__()
                self.stage_calls: list[tuple[int, int]] = []

            def get_stage_boss_info(
                self,
                event_id: int,
                stage_id: int,
                region: str = "glb",
                force_refresh: bool = False,
            ) -> dict[str, Any] | None:
                _ = (region, force_refresh)
                self.stage_calls.append((event_id, stage_id))
                return {
                    "event_id": 1737,
                    "stage_id": 17370775,
                    "event_name": "Ultimate Red Zone",
                    "stage_name": "DAIMA Edition Stage 1",
                    "difficulty": 5,
                    "phases": [
                        {
                            "phase": 1,
                            "bosses": [
                                {
                                    "name": "Tamagami Number Three",
                                    "element": 10,
                                    "type_name": "Super AGL",
                                    "card_id": 9130881,
                                }
                            ],
                        }
                    ],
                }

        fake_dokkandb = _StageDokkanDB()
        stage = get_boss_stage(17370775, dokkandb=fake_dokkandb)
        assert stage.stage_id == 17370775
        assert stage.event_id == 1737
        assert stage.event_name == "Ultimate Red Zone"
        assert stage.stage_name == "DAIMA Edition Stage 1"
        assert len(stage.phases) == 1
        assert stage.phases[0].element_name == "Super AGL"
        assert fake_dokkandb.stage_calls == [(1737, 17370775)]


# ==============================================================================
# 5. Subsystem Isolation & Zero-Dependency In-Memory Verification
# ==============================================================================
