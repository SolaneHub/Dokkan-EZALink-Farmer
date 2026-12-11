"""Tests for Challenge Stage Difficulty selection, parsing, DokkanDB integration and UI wizards.

Verifies multi-difficulty stages (e.g. Event 1779 'Alternate Art Clash' with Hard & Super3),
declarative CLI flags, default fallback to highest difficulty, single-difficulty bypass,
and EndgameRunner difficulty selection.
"""

from __future__ import annotations

import io
from typing import TYPE_CHECKING, Any, ClassVar, cast

import numpy as np
import pytest
import questionary
from rich.console import Console
from tests.harness.fake_adb import FakeADBClient
from tests.harness.fake_clock import VirtualClock
from tests.harness.fake_dokkandb import FakeDokkanDBClient
from tests.harness.scenario_runner import FakeVision, FastSyntheticFrame

from dokkan_scouter.ai.models.boss_models import (
    BossStage,
    infer_difficulty_from_stage_id,
    parse_difficulty_code,
)
from dokkan_scouter.automation.endgame import EndgameRunner
from dokkan_scouter.core.bot_engine import BotEngine, EndgameRunnerTask
from dokkan_scouter.ui import wizards
from dokkan_scouter.ui.cli import TerminalCLI

if TYPE_CHECKING:
    from collections.abc import Iterator


class _ChallengeFakeDokkanDB(FakeDokkanDBClient):
    """In-memory DokkanDB catalog with multi-difficulty (1779) and single-difficulty (1728) events."""

    EVENT_1779: ClassVar[dict[str, Any]] = {
        "id": 1779,
        "name": "Alternate Art Clash",
        "category": 20,
        "is_currently_open": True,
    }
    EVENT_1728: ClassVar[dict[str, Any]] = {
        "id": 1728,
        "name": "Union Master",
        "category": 20,
        "is_currently_open": True,
    }
    EVENT_OTHER: ClassVar[dict[str, Any]] = {
        "id": 100,
        "name": "Cell Max",
        "category": 20,
        "is_currently_open": True,
    }

    def __init__(self) -> None:
        super().__init__()
        self.events = [dict(self.EVENT_1779), dict(self.EVENT_1728), dict(self.EVENT_OTHER)]

    def get_event_details(
        self, event_id: int, region: str = "glb", force_refresh: bool = False
    ) -> dict[str, Any] | None:
        self.calls_log.append(f"get_event_details_{event_id}")
        if event_id == 1779:
            return {
                "id": 1779,
                "quests": [
                    {
                        "quest_id": 1779001,
                        "quest_name": "Vs. Super Vegito",
                        "stages": [
                            {"stage_id": 17790011, "difficulty": 1, "act": 20},
                            {"stage_id": 17790015, "difficulty": 5, "act": 25},
                        ],
                    },
                    {
                        "quest_id": 1779002,
                        "quest_name": "Vs. Super Gogeta",
                        "stages": [
                            {"stage_id": 17790021, "difficulty": 1, "act": 20},
                            {"stage_id": 17790025, "difficulty": 5, "act": 25},
                        ],
                    },
                ],
            }
        if event_id == 1728:
            return {
                "id": 1728,
                "quests": [
                    {
                        "quest_id": 1728020,
                        "quest_name": "Stage 20",
                        "stages": [{"stage_id": 17280205, "difficulty": 5, "act": 0}],
                    }
                ],
            }
        return super().get_event_details(event_id, region=region, force_refresh=force_refresh)

    def get_stage_boss_info(
        self, event_id: int, stage_id: int, region: str = "glb", force_refresh: bool = False
    ) -> dict[str, Any] | None:
        self.calls_log.append(f"get_stage_boss_info_{stage_id}")
        if event_id == 1779:
            return {
                "phases": [
                    {
                        "phase": 1,
                        "bosses": [
                            {"name": "Super Gogeta", "type_name": "Super STR", "mechanics": []}
                        ],
                    }
                ]
            }
        if event_id == 1728:
            return {"phases": []}
        return super().get_stage_boss_info(
            event_id, stage_id, region=region, force_refresh=force_refresh
        )


class _PromptStub:
    """Minimal questionary prompt stub returning a preconfigured answer."""

    def __init__(self, answer: Any) -> None:
        self._answer = answer

    def ask(self) -> Any:
        return self._answer


def _stub_questionary(
    monkeypatch: pytest.MonkeyPatch,
    select_answers: list[Any],
    confirm_answer: bool = True,
) -> list[str]:
    """Stubs interactive questionary.select/confirm and records prompted messages."""
    prompted: list[str] = []
    answers = iter(select_answers)

    def _fake_select(message: str, **_kwargs: Any) -> _PromptStub:
        prompted.append(message)
        return _PromptStub(next(answers))

    def _fake_confirm(_message: str, **_kwargs: Any) -> _PromptStub:
        return _PromptStub(confirm_answer)

    monkeypatch.setattr(questionary, "select", _fake_select)
    monkeypatch.setattr(questionary, "confirm", _fake_confirm)
    return prompted


def _create_test_console() -> tuple[Console, io.StringIO]:
    stream = io.StringIO()
    console = Console(file=stream, force_terminal=False, color_system=None, width=120)
    return console, stream


@pytest.fixture(scope="module")
def _module_bot_engine(tmp_path_factory: pytest.TempPathFactory) -> BotEngine:
    """Module-scoped real BotEngine backed by FakeADBClient and _ChallengeFakeDokkanDB."""
    cfg_dir = tmp_path_factory.mktemp("challenge_cfg")
    engine = BotEngine(config_path=str(cfg_dir / "settings.yaml"))
    cast("Any", engine).adb = FakeADBClient()
    engine.dokkandb = _ChallengeFakeDokkanDB()
    engine.team_builder.dokkandb = engine.dokkandb
    return engine


@pytest.fixture
def challenge_engine(
    _module_bot_engine: BotEngine, monkeypatch: pytest.MonkeyPatch
) -> Iterator[BotEngine]:
    """Resets task/ADB state around each test without spawning background runner threads."""
    _module_bot_engine.current_task = None
    cast("FakeADBClient", _module_bot_engine.adb).clear_history()
    monkeypatch.setattr(_module_bot_engine, "_start_task_thread", lambda: None)
    yield _module_bot_engine
    _module_bot_engine.current_task = None


class TestDifficultyParsingAndDomain:
    """Tests domain model parsing and difficulty inference."""

    def test_parse_difficulty_code(self) -> None:
        assert parse_difficulty_code(0) == 0
        assert parse_difficulty_code(1) == 1
        assert parse_difficulty_code(5) == 5
        assert parse_difficulty_code("hard") == 1
        assert parse_difficulty_code("Super3") == 5
        assert parse_difficulty_code("--super3") == 5
        assert parse_difficulty_code("z-hard") == 2
        assert parse_difficulty_code("zhard") == 2
        assert parse_difficulty_code("normal") == 0
        assert parse_difficulty_code("super2") == 4
        assert parse_difficulty_code(99) is None
        assert parse_difficulty_code("invalid") is None
        assert parse_difficulty_code(None) is None

    def test_infer_difficulty_from_stage_id(self) -> None:
        assert infer_difficulty_from_stage_id(17790021) == 1
        assert infer_difficulty_from_stage_id(17790025) == 5
        assert infer_difficulty_from_stage_id("7950035") == 5
        assert infer_difficulty_from_stage_id(None) is None
        assert infer_difficulty_from_stage_id("") is None
        assert infer_difficulty_from_stage_id("abc") is None

    def test_boss_stage_difficulty_model(self) -> None:
        stage = BossStage(
            stage_id=17790025,
            event_id=1779,
            stage_name="Vs. Super Gogeta",
            event_name="Alternate Art Clash",
            difficulty=5,
            total_battles=1,
            phases=[],
        )
        assert stage.difficulty == 5
        assert stage.difficulty_name == "Super3"

        stage_explicit = BossStage.from_dokkandb(
            {
                "stage_id": 17790021,
                "event_id": 1779,
                "stage_name": "Vs. Super Gogeta",
                "event_name": "Alternate Art Clash",
                "difficulty": 1,
                "phases": [],
            }
        )
        assert stage_explicit.difficulty == 1
        assert stage_explicit.difficulty_name == "Hard"

        stage_inferred = BossStage.from_dokkandb(
            {
                "stage_id": 17790025,
                "event_id": 1779,
                "stage_name": "Vs. Super Gogeta",
                "event_name": "Alternate Art Clash",
                "phases": [],
            }
        )
        assert stage_inferred.difficulty == 5
        assert stage_inferred.difficulty_name == "Super3"


class TestEvent1779MultiDifficultyFlows:
    """Verifies event 1779 (Hard & Super3) handling in CLI and interactive wizards."""

    @pytest.mark.parametrize(
        ("cli_args", "expected_diff", "expected_pref", "expected_stage_id", "expected_label"),
        [
            (["1779", "2", "--super3", "--dry-run", "-y"], 5, "super3", 17790025, "[Super3]"),
            (["1779", "2", "--hard", "--dry-run", "-y"], 1, "hard", 17790021, "[Hard]"),
            (
                ["1779", "2", "--diff", "super3", "--dry-run", "-y"],
                5,
                "super3",
                17790025,
                "[Super3]",
            ),
            (["1779", "2", "-d", "1", "--dry-run", "-y"], 1, "hard", 17790021, "[Hard]"),
            (
                ["1779", "2", "--difficulty=super3", "--dry-run", "-y"],
                5,
                "super3",
                17790025,
                "[Super3]",
            ),
            (["1779", "2", "--dry-run", "-y"], 5, "super3", 17790025, "[Super3]"),
        ],
    )
    def test_declarative_cli_difficulty_resolution(
        self,
        challenge_engine: BotEngine,
        cli_args: list[str],
        expected_diff: int,
        expected_pref: str,
        expected_stage_id: int,
        expected_label: str,
    ) -> None:
        """Declarative CLI flags (and omitted-difficulty default) resolve stage and difficulty."""
        console, stream = _create_test_console()
        cli = TerminalCLI(challenge_engine)
        cli.console = console

        cli.handle_challenge_interactive(args=cli_args)

        assert isinstance(challenge_engine.current_task, EndgameRunnerTask)
        runner = challenge_engine.current_task.runner
        assert runner.target_event == _ChallengeFakeDokkanDB.EVENT_1779
        assert runner.stage_num == 2
        assert runner.preferred_difficulty == expected_pref
        assert runner.difficulty == expected_diff
        assert isinstance(runner.boss_stage, BossStage)
        assert runner.boss_stage.stage_id == expected_stage_id
        assert runner.boss_stage.stage_name == "Vs. Super Gogeta"

        output = stream.getvalue()
        assert "Alternate Art Clash" in output
        assert "Vs. Super Gogeta" in output
        assert expected_label in output

    def test_interactive_difficulty_prompt_when_multiple_stages(
        self, challenge_engine: BotEngine, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """When interactive (no args), prompts for event, stage, difficulty, and confirmation."""
        console, stream = _create_test_console()
        stage_choice = {
            "stage_num": 2,
            "stage_name": "Vs. Super Gogeta",
            "stages": [
                {"stage_id": 17790021, "difficulty": 1, "act": 20},
                {"stage_id": 17790025, "difficulty": 5, "act": 25},
            ],
        }
        diff_choice = {"stage_id": 17790021, "difficulty": 1, "act": 20}
        prompted = _stub_questionary(
            monkeypatch,
            [_ChallengeFakeDokkanDB.EVENT_1779, stage_choice, diff_choice],
        )

        with VirtualClock():
            wizards.handle_challenge_interactive(challenge_engine, console, [])

        assert len(prompted) == 3
        assert isinstance(challenge_engine.current_task, EndgameRunnerTask)
        runner = challenge_engine.current_task.runner
        assert runner.target_event == _ChallengeFakeDokkanDB.EVENT_1779
        assert runner.stage_num == 2
        assert runner.preferred_difficulty == "hard"
        assert runner.difficulty == 1
        assert runner.boss_stage.stage_id == 17790021
        assert runner.boss_stage.stage_name == "Vs. Super Gogeta"
        assert "[Hard]" in stream.getvalue()

    def test_single_difficulty_event_skips_difficulty_prompt(
        self, challenge_engine: BotEngine, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Single difficulty event (Union Master 1728) does not prompt for difficulty."""
        console, stream = _create_test_console()
        stage_choice = {
            "stage_num": 20,
            "stage_name": "Stage 20",
            "stages": [{"stage_id": 17280205, "difficulty": 5, "act": 0}],
        }
        prompted = _stub_questionary(
            monkeypatch,
            [_ChallengeFakeDokkanDB.EVENT_1728, stage_choice],
        )

        with VirtualClock():
            wizards.handle_challenge_interactive(challenge_engine, console, [])

        assert len(prompted) == 2
        assert isinstance(challenge_engine.current_task, EndgameRunnerTask)
        runner = challenge_engine.current_task.runner
        assert runner.target_event == _ChallengeFakeDokkanDB.EVENT_1728
        assert runner.stage_num == 20
        assert runner.preferred_difficulty == "super3"
        assert runner.difficulty == 5
        assert runner.boss_stage.stage_id == 17280205
        assert runner.boss_stage.stage_name == "Stage 20"
        assert "Union Master" in stream.getvalue()
        assert "[Super3]" in stream.getvalue()

    def test_select_challenge_boss_stage_wizard_with_multi_difficulty(
        self, challenge_engine: BotEngine, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Verifies select_challenge_boss_stage prompts for difficulty and constructs BossStage."""
        console, _ = _create_test_console()
        stage_choice = {
            "stage_num": 2,
            "stage_name": "Vs. Super Gogeta",
            "stages": [
                {"stage_id": 17790021, "difficulty": 1, "act": 20},
                {"stage_id": 17790025, "difficulty": 5, "act": 25},
            ],
        }
        diff_choice = {"stage_id": 17790021, "difficulty": 1, "act": 20}
        prompted = _stub_questionary(
            monkeypatch,
            [_ChallengeFakeDokkanDB.EVENT_1779, stage_choice, diff_choice],
        )

        stage = wizards.select_challenge_boss_stage(challenge_engine, console)

        assert len(prompted) == 3
        assert stage is not None
        assert stage.stage_id == 17790021
        assert stage.difficulty == 1
        assert stage.difficulty_name == "Hard"


class TestEndgameRunnerDifficultyAutomation:
    """Verifies that EndgameRunner stores preferred difficulty and resolves STAGE_SELECT taps."""

    def test_endgame_runner_difficulty_mapping_and_stage_select(self) -> None:
        adb = FakeADBClient(screen_size=(1080, 1920))
        vision = FakeVision()
        screen = np.zeros((1920, 1080, 3), dtype=np.uint8).view(FastSyntheticFrame)
        screen.meta_lookup = {"diff_super3": (540, 1200, 0.99)}

        runner = EndgameRunner(
            adb=adb,
            vision=vision,
            dokkandb=FakeDokkanDBClient(),
            target_event={"id": 1779, "name": "Alternate Art Clash"},
            stage_num=2,
            preferred_difficulty="super3",
            difficulty=5,
        )
        assert runner.preferred_difficulty == "super3"
        assert runner.difficulty == 5
        runner.select_difficulty_on_stage_select(screen, 1080, 1920, {})
        assert adb.tap_history == [{"x": 540, "y": 1200, "delay_after": 1.5}]
