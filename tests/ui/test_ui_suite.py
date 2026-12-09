from __future__ import annotations

import copy
import io
from types import SimpleNamespace
from typing import TYPE_CHECKING, Any, ClassVar

import numpy as np
import questionary
from rich.console import Console
from rich.prompt import Prompt
from tests.harness.fake_adb import FakeADBClient
from tests.harness.fake_dokkandb import FakeDokkanDBClient

from dokkan_eza_link_farmer.ai.models.boss_models import BossPhase, BossStage
from dokkan_eza_link_farmer.ai.models.card_models import DokkanCard
from dokkan_eza_link_farmer.ai.models.team_models import RotationPair, TeamRecommendation
from dokkan_eza_link_farmer.ai.solver.mission_solver import MissionParser
from dokkan_eza_link_farmer.automation.vision.game_state import GameState
from dokkan_eza_link_farmer.ui import briefing, panels, team_presentation, wizards
from dokkan_eza_link_farmer.ui.cli import TerminalCLI

if TYPE_CHECKING:
    from collections.abc import Callable

    import pytest


def _create_test_console() -> tuple[Console, io.StringIO]:
    buf = io.StringIO()
    return Console(file=buf, width=120, record=True), buf


class _FakePromptHandle:
    """In-memory questionary prompt handle returning a scripted value or raising."""

    def __init__(self, value: Any = None) -> None:
        self._value = value

    def ask(self) -> Any:
        if isinstance(self._value, BaseException):
            raise self._value
        if isinstance(self._value, type) and issubclass(self._value, BaseException):
            raise self._value()
        return self._value


class _ScriptedPrompts:
    """Deterministic input provider replacing questionary.select/text/checkbox/confirm."""

    def __init__(self, responses: list[Any]) -> None:
        self._iter = iter(responses)
        self.calls: list[tuple[str, Any]] = []

    def __call__(self, *args: Any, **kwargs: Any) -> _FakePromptHandle:
        self.calls.append((args[0] if args else "", kwargs))
        return _FakePromptHandle(next(self._iter))


class FakeUIDokkanDB(FakeDokkanDBClient):
    """In-memory DokkanDB stub for UI wizard tests."""

    def __init__(self) -> None:
        super().__init__()
        self.challenge_events: list[dict[str, Any]] = []
        self.event_details: dict[str, Any] = {"quests": []}
        self.stage_boss_info: dict[str, Any] = {"phases": []}
        self.event_missions: list[dict[str, Any]] = []
        self.challenge_missions: list[dict[str, Any]] = []
        self.zbattles: list[dict[str, Any]] = []

    def get_challenge_events(self, *_args: Any, **_kwargs: Any) -> list[dict[str, Any]]:
        return self.challenge_events

    def get_event_details(self, *_args: Any, **_kwargs: Any) -> dict[str, Any]:
        return self.event_details

    def get_stage_boss_info(self, *_args: Any, **_kwargs: Any) -> dict[str, Any]:
        return self.stage_boss_info

    def get_event_missions(self, *_args: Any, **_kwargs: Any) -> list[dict[str, Any]]:
        return self.event_missions

    def get_challenge_missions(self, *_args: Any, **_kwargs: Any) -> list[dict[str, Any]]:
        return self.challenge_missions

    def get_zbattles(self, *_args: Any, **_kwargs: Any) -> list[dict[str, Any]]:
        return self.zbattles


class FakeUITeamBuilder:
    """In-memory TeamBuilder stub recording select_best_team_for_boss and catalog calls."""

    def __init__(self) -> None:
        self.calls: list[dict[str, Any]] = []
        self.catalog_calls: list[dict[str, Any]] = []
        self.result: tuple[Any, list[Any]] = (None, [])
        self.user_box: list[DokkanCard] = []
        self.catalog_pool: list[DokkanCard] = []
        self.catalog_error: Exception | None = None
        self.solve_fn: Callable[..., tuple[Any, list[Any]]] | None = None

    def load_user_box(self, *_args: Any, **_kwargs: Any) -> list[DokkanCard]:
        return self.user_box

    def load_catalog_pool(self, dokkandb: Any, **kwargs: Any) -> list[DokkanCard]:
        self.catalog_calls.append({"dokkandb": dokkandb, **kwargs})
        if self.catalog_error is not None:
            raise self.catalog_error
        return self.catalog_pool

    def select_best_team_for_boss(self, **kwargs: Any) -> tuple[Any, list[Any]]:
        self.calls.append(kwargs)
        if self.solve_fn is not None:
            return self.solve_fn(**kwargs)
        return self.result


class FakeBotEngine:
    """Recording fake BotEngine for CLI and wizard behavioral tests."""

    def __init__(self) -> None:
        self.calls: list[tuple[str, dict[str, Any]]] = []
        self.dokkandb = FakeUIDokkanDB()
        self.team_builder = FakeUITeamBuilder()
        self.adb = FakeADBClient()
        self.config: dict[str, Any] = {}
        self.running_fn: Callable[[], bool] = lambda: False
        self.log_callbacks: list[Callable[[str], None]] = []
        self.run_callbacks: list[Callable[[int, int], None]] = []

    def save_config(self) -> None:
        self.calls.append(("save_config", {}))

    def connect(self, serial: str | None = None) -> str:
        self.calls.append(("connect", {"serial": serial}))
        return serial or "fake_device"

    def list_devices(self) -> list[dict[str, Any]]:
        return []

    def diagnose_environment(self) -> dict[str, Any]:
        return {}

    def start_scrcpy(self) -> bool:
        return True

    def stop_scrcpy(self) -> None:
        pass

    def get_screenshot(self) -> np.ndarray:
        return np.zeros((10, 10, 3), dtype=np.uint8)

    def save_screenshot_to_file(self, output_path: str) -> str:
        return output_path

    def inspect_current_state(self) -> GameState:
        return GameState.UNKNOWN

    def get_status_summary(self) -> dict[str, Any]:
        return {}

    def run_ai_endgame_sync(self, *_args: Any, **kwargs: Any) -> Any:
        self.calls.append(("run_ai_endgame_sync", kwargs))
        return None

    def pause_task(self) -> None:
        self.calls.append(("pause_task", {}))

    def resume_task(self) -> None:
        self.calls.append(("resume_task", {}))

    def register_log_callback(self, cb: Callable[[str], None]) -> None:
        self.log_callbacks.append(cb)

    def register_run_callback(self, cb: Callable[[int, int], None]) -> None:
        self.run_callbacks.append(cb)

    def reset(self) -> None:
        self.calls.clear()

    def calls_for(self, method: str) -> list[dict[str, Any]]:
        return [kw for name, kw in self.calls if name == method]

    def is_task_running(self) -> bool:
        return self.running_fn()

    def start_stage_farm(self, *_args: Any, **kwargs: Any) -> bool:
        self.calls.append(("start_stage_farm", kwargs))
        return True

    def start_link_level_farm(self, *_args: Any, **kwargs: Any) -> bool:
        self.calls.append(("start_link_level_farm", kwargs))
        return True

    def start_eza_farm(self, *_args: Any, **kwargs: Any) -> bool:
        self.calls.append(("start_eza_farm", kwargs))
        return True

    def start_box_scanner(self, *_args: Any, **kwargs: Any) -> bool:
        self.calls.append(("start_box_scanner", kwargs))
        return True

    def start_ai_endgame(self, *_args: Any, **kwargs: Any) -> bool:
        self.calls.append(("start_ai_endgame", kwargs))
        return True

    def stop_task(self) -> None:
        self.calls.append(("stop_task", {}))


class TestUIPanels:
    """Verifies presentation panels in dokkan_eza_link_farmer.ui.panels."""

    def test_render_banner_and_help(self) -> None:
        console, buf = _create_test_console()
        panels.render_banner(console)
        out = buf.getvalue()
        assert "DOKKAN" in out

        console, buf = _create_test_console()
        panels.render_help(console)
        out = buf.getvalue()
        assert "devices" in out
        assert "connect" in out
        assert "link" in out
        assert "eza" in out

    def test_render_doctor_ok_and_missing(self) -> None:
        report_ok = {
            "os": "Windows",
            "is_frozen": False,
            "python_version": "3.11.0",
            "adb": {"found": True, "version": "1.0.41", "path": "C:\\adb.exe"},
            "scrcpy": {"found": True, "version": "2.1", "path": "C:\\scrcpy.exe"},
            "devices": [{"serial": "127.0.0.1:5555", "model": "Pixel"}],
            "install_help": {},
        }
        console, buf = _create_test_console()
        panels.render_doctor(report_ok, console)
        out = buf.getvalue()
        assert "127.0.0.1:5555" in out

        report_missing = {
            "os": "Windows",
            "is_frozen": False,
            "python_version": "3.11.0",
            "adb": {"found": False, "version": "", "path": ""},
            "scrcpy": {"found": False, "version": "", "path": ""},
            "devices": [],
            "install_help": {"all": "winget install adb scrcpy", "note": "Restart terminal"},
        }
        console, buf = _create_test_console()
        panels.render_doctor(report_missing, console)
        out = buf.getvalue()
        assert "winget install" in out

    def test_render_status_and_ai_status(self) -> None:
        info = {
            "device_serial": "emulator-5554",
            "task_running": True,
            "task_type": "EZAFarmTask",
            "runs_target": 30,
            "runs_completed": 5,
            "current_state": "INGAME_BATTLE",
        }
        console, buf = _create_test_console()
        panels.render_status(info, console)
        out = buf.getvalue()
        assert "emulator-5554" in out
        assert "5 / 30" in out

    def test_render_devices_table(self) -> None:
        console, buf = _create_test_console()
        panels.render_devices_table([], console)
        assert "device" in buf.getvalue().lower() or "dispositiv" in buf.getvalue().lower()

        console, buf = _create_test_console()
        panels.render_devices_table(
            [{"serial": "emulator-5554", "status": "device", "model": "Nexus"}],
            console,
        )
        assert "emulator-5554" in buf.getvalue()

    def test_render_doctor_and_status_empty_partial_dict(self) -> None:
        console, buf = _create_test_console()
        panels.render_doctor({}, console)
        assert "Diagnostics" in buf.getvalue() or "Diagnostica" in buf.getvalue()

        console, buf = _create_test_console()
        panels.render_status({}, console)
        assert "Status" in buf.getvalue() or "Stato" in buf.getvalue()

    def test_render_panels_with_none_values_and_malformed_devices(self) -> None:
        console, buf = _create_test_console()
        panels.render_doctor(
            {"adb": None, "scrcpy": None, "install_help": None, "devices": None},
            console,
        )
        assert (
            "Missing" in buf.getvalue()
            or "Mancante" in buf.getvalue()
            or "Assente" in buf.getvalue()
        )

        console, buf = _create_test_console()
        panels.render_devices_table([{"serial": "emulator-5554"}, "plain_device"], console)
        assert "emulator-5554" in buf.getvalue()
        assert "plain_device" in buf.getvalue()

        console, buf = _create_test_console()
        panels.render_status(
            {"task_type": None, "runs_completed": None, "current_state": None},
            console,
        )
        assert "0 / ∞" in buf.getvalue()


class TestUIBriefing:
    """Verifies tactical briefings and visual team presentations in dokkan_eza_link_farmer.ui.briefing."""

    def test_render_stage_boss_info(self) -> None:
        boss_info = {
            "phases": [
                {
                    "phase": 1,
                    "bosses": [
                        {
                            "name": "Super Saiyan Broly",
                            "type_name": "Extreme AGL",
                            "mechanics": [{"name": "Cancels Dodge"}, {"name": "AoE"}],
                        }
                    ],
                }
            ]
        }
        console, buf = _create_test_console()
        briefing.render_stage_boss_info(boss_info, "Wrath of the Saiyan", 1, console)
        out = buf.getvalue()
        assert "Broly" in out
        assert "Extreme AGL" in out
        assert "Cancels Dodge, AoE" in out

    def test_render_mission_batches(self) -> None:
        mission = SimpleNamespace(id=101)
        batch = SimpleNamespace(summary="6 Realm of Gods units", missions=[mission])

        console, buf = _create_test_console()
        briefing.render_mission_batches(
            [batch], "Broly Red Zone", 1, saved=2, total_missions=3, console=console
        )
        out = buf.getvalue()
        assert "6 Realm of Gods units" in out
        assert "#101" in out

    def test_render_endgame_header_and_result(self) -> None:
        stage = BossStage(
            stage_id=101,
            event_id=1,
            stage_name="Final Battle",
            event_name="Red Zone",
            difficulty=4,
            phases=[BossPhase(phase_index=1, element_name="Extreme TEQ")],
        )
        console, buf = _create_test_console()
        briefing.render_endgame_header(stage, dry_run=True, force_solve=True, console=console)
        out = buf.getvalue()
        assert "DRY-RUN" in out
        assert "FORCE-SOLVE" in out
        assert "Red Zone" in out

        card = DokkanCard(id=1, name="Goku", element=11)
        res_ok = SimpleNamespace(success=True, attempts=2, winning_team=[card])

        console, buf = _create_test_console()
        briefing.render_endgame_result(res_ok, console)
        assert "STAGE CLEARED" in buf.getvalue()

        res_fail = SimpleNamespace(success=False, attempts=5)
        console, buf = _create_test_console()
        briefing.render_endgame_result(res_fail, console)
        assert "without clear" in buf.getvalue()

    def test_render_team_presentation(self) -> None:
        lead = DokkanCard(id=101, name="Goku", subname="Supreme", element=44)
        friend = copy.copy(lead)
        friend.is_friend_leader = True
        sub1 = DokkanCard(id=102, name="Vegeta", element=23)
        sub2 = DokkanCard(id=103, name="Trunks", element=11)
        sub3 = DokkanCard(id=104, name="Gohan", element=11)
        sub4 = DokkanCard(id=105, name="Piccolo", element=11)
        sub5 = DokkanCard(id=106, name="Krillin", element=23)

        rec = TeamRecommendation(
            leader=lead,
            friend_leader=friend,
            all_cards=[lead, sub1, sub2, sub3, sub4, sub5],
            rotation_a=RotationPair(
                slot1=sub1,
                slot2=sub2,
                shared_links=["Super Saiyan"],
                shared_ki_links=[],
                synergy_score=8.0,
            ),
            rotation_b=RotationPair(
                slot1=sub3,
                slot2=sub4,
                shared_links=["Kamehameha"],
                shared_ki_links=[],
                synergy_score=7.0,
            ),
            floaters=[lead, sub5, friend],
            tactical_analysis="Focus on slot 1 protection.",
            ai_reasoning="High synergy build.",
        )
        console, buf = _create_test_console()
        team_presentation.render_team_presentation(rec, console=console)
        out = buf.getvalue()
        assert "A · 1" in out
        assert "B · 1" in out
        assert "[Lead]" in out
        assert "[Friend]" in out

    def test_render_endgame_result_empty_winning_team(self) -> None:
        console, buf = _create_test_console()
        res = SimpleNamespace(success=True, attempts=1, winning_team=[])
        briefing.render_endgame_result(res, console=console)
        assert "Team N/A" in buf.getvalue()

    def test_render_linking_partners_plain_objects(self) -> None:
        console, buf = _create_test_console()
        partner_obj = SimpleNamespace(name="Vegeta (Plain)")
        briefing.render_linking_partners(
            target_card="Goku (Target)",
            partners=[(partner_obj, 7.5, ["Super Saiyan"])],
            console=console,
        )
        out = buf.getvalue()
        assert "Goku (Target)" in out
        assert "Vegeta (Plain)" in out

    def test_render_stage_boss_info_none_bosses_and_mixed_mechanics(self) -> None:
        console, buf = _create_test_console()
        boss_info = {
            "phases": [
                {"bosses": None},
                {
                    "bosses": [
                        {
                            "name": "Broly",
                            "type_name": "Extreme AGL",
                            "mechanics": ["Dodge Cancel", {"name": "AoE"}],
                        }
                    ]
                },
            ]
        }
        briefing.render_stage_boss_info(boss_info, "Broly Event", 1, console=console)
        out = buf.getvalue()
        assert "Broly" in out
        assert "Dodge Cancel, AoE" in out

    def test_render_ai_stage_synthesis_header_dict_phases(self) -> None:
        console, buf = _create_test_console()

        class MockStage:
            event_name = "Red Zone"
            stage_name = "Stage 1"
            stage_id = 101
            phases: ClassVar[list[dict[str, Any]]] = [
                {"element_name": "Extreme AGL", "cancels_dodge": True}
            ]

        briefing.render_ai_stage_synthesis_header(MockStage(), console=console)
        out = buf.getvalue()
        assert "Red Zone" in out
        assert "Cancels Dodge" in out

    def test_render_team_presentation_plain_objects_and_shortlist(self) -> None:
        console, buf = _create_test_console()

        class MockRec:
            boss_stage = None
            mission_summary = None
            all_cards: ClassVar[list[Any]] = []
            leader = None
            friend_leader = None

            class Rot:
                slot1 = None
                slot2 = object()
                shared_links: ClassVar[list[Any]] = []
                synergy_score = 5.0

            rotation_a = Rot()
            rotation_b = Rot()
            floaters: ClassVar[list[Any]] = [object()]
            ai_reasoning = None
            tactical_analysis = None

        class MockCand:
            card = object()
            score = 8.5
            reasoning = "Good sub"

        team_presentation.render_team_presentation(
            MockRec(), console=console, shortlist=[MockCand()]
        )
        out = buf.getvalue()
        assert "A · 2" in out
        assert "BENCH (TOP 5)" in out
        assert "8.5" in out

    def test_render_mission_batches_and_endgame_header_none_safety(self) -> None:
        console, buf = _create_test_console()
        fake_batch = SimpleNamespace(missions=None, summary=None)
        briefing.render_mission_batches(
            [fake_batch], "Event", 1, saved=0, total_missions=0, console=console
        )
        assert "Mission Batches" in buf.getvalue()

        console, buf = _create_test_console()
        fake_stage = SimpleNamespace(
            phases=None,
            event_name="Event",
            stage_name="Stage",
            stage_id=1,
            event_id=1,
        )
        briefing.render_endgame_header(
            fake_stage,
            dry_run=False,
            force_solve=False,
            mission_batch=None,
            console=console,
        )
        assert "Endgame Autonomous Runner" in buf.getvalue()


class TestUIWizards:
    """Verifies interactive wizard flows and prompt handling in dokkan_eza_link_farmer.ui.wizards."""

    def test_handle_stage_farm_interactive_direct(self) -> None:
        engine = FakeBotEngine()
        console, _ = _create_test_console()
        wizards.handle_stage_farm_interactive(
            engine,
            console,
            ["10", "--boost", "--super2"],
        )
        assert engine.calls_for("start_stage_farm") == [
            {"runs": 10, "use_boost": True, "preferred_difficulty": "super2"}
        ]

        engine.reset()
        wizards.handle_stage_farm_interactive(engine, console, ["5", "meat"])
        assert engine.calls_for("start_stage_farm") == [
            {"runs": 5, "use_boost": None, "use_meat": True, "preferred_difficulty": None}
        ]

    def test_handle_stage_farm_interactive_none_args(self) -> None:
        engine = FakeBotEngine()
        console, _ = _create_test_console()
        wizards.handle_stage_farm_interactive(engine, console, None)
        assert engine.calls_for("start_stage_farm") == [
            {"runs": None, "use_boost": None, "preferred_difficulty": None}
        ]

    def test_handle_link_interactive_none_and_args(self, monkeypatch: pytest.MonkeyPatch) -> None:
        engine = FakeBotEngine()
        console, _ = _create_test_console()
        wizards.handle_link_interactive(
            engine,
            console,
            ["15", "--ur", "--lr", "39-3", "--boost"],
        )
        assert engine.calls_for("start_link_level_farm") == [
            {
                "runs": 15,
                "target_event": None,
                "use_boost": True,
                "filter_ur": True,
                "filter_lr": True,
                "target_stage": "area_39_3",
                "stage_name": "Area 39 Stage 3: Great stamina-friendly option (also drops green gems) | 5 fights",
            }
        ]

        engine.reset()
        monkeypatch.setattr(questionary, "select", _ScriptedPrompts(["cancel"]))
        wizards.handle_link_interactive(engine, console, None)
        assert engine.calls_for("start_link_level_farm") == []

    def test_handle_eza_interactive_direct_and_cancel(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        engine = FakeBotEngine()
        console, _ = _create_test_console()
        wizards.handle_eza_interactive(engine, console, ["45"])
        assert engine.calls_for("start_eza_farm") == [{"target_level": 45}]

        engine.reset()
        monkeypatch.setattr(questionary, "select", _ScriptedPrompts([KeyboardInterrupt()]))
        wizards.handle_eza_interactive(engine, console, None)
        assert engine.calls_for("start_eza_farm") == []

    def test_select_challenge_boss_stage_selection_and_cancellation(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        engine = FakeBotEngine()
        engine.dokkandb.challenge_events = [{"id": 100, "name": "Test Event"}]
        engine.dokkandb.event_details = {
            "quests": [
                {
                    "quest_id": 1,
                    "quest_name": "Stage 1",
                    "stages": [{"stage_id": 1001, "difficulty": 1}],
                }
            ]
        }
        engine.dokkandb.stage_boss_info = {
            "phases": [{"phase_index": 1, "bosses": [{"name": "Test Boss", "type_name": "AGL"}]}]
        }
        console, _ = _create_test_console()
        monkeypatch.setattr(
            questionary,
            "select",
            _ScriptedPrompts(
                [
                    {"id": 100, "name": "Test Event"},
                    {
                        "stage_id": 1001,
                        "quest_name": "Stage 1",
                        "stages": [{"stage_id": 1001}],
                    },
                ]
            ),
        )
        stage = wizards.select_challenge_boss_stage(engine, console)
        assert stage is not None
        assert stage.stage_id == 1001

        monkeypatch.setattr(questionary, "select", _ScriptedPrompts([None]))
        res = wizards.select_challenge_boss_stage(engine, console)
        assert res is None

    def test_select_challenge_boss_stage_dokkandb_cancellation(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        engine = FakeBotEngine()
        engine.dokkandb.challenge_events = [{"id": 100, "name": "Test Event"}]
        engine.dokkandb.event_details = {
            "quests": [{"quest_id": 1, "quest_name": "Stage 1", "stages": [{"stage_id": 1001}]}]
        }
        console, _ = _create_test_console()

        monkeypatch.setattr(
            questionary,
            "select",
            _ScriptedPrompts([{"id": 100, "name": "Test Event"}, KeyboardInterrupt()]),
        )
        res = wizards.select_challenge_boss_stage(engine, console)
        assert res is None

    def test_prompt_stage_missions_cancellation(self, monkeypatch: pytest.MonkeyPatch) -> None:
        stage = BossStage(
            stage_id=10001, event_id=100, stage_name="Stage 1", event_name="Test Event"
        )
        dokkandb = FakeUIDokkanDB()
        dokkandb.event_missions = [
            {"id": 1, "name": "Mission 1", "description": "Clear Stage 1 with Realm of Gods"}
        ]
        console, _ = _create_test_console()

        monkeypatch.setattr(questionary, "checkbox", _ScriptedPrompts([KeyboardInterrupt()]))
        res = wizards.prompt_stage_missions(stage, dokkandb, console)
        assert res is None

    def test_ai_find_partners_and_build_team_cancellation(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        engine = FakeBotEngine()
        console, _ = _create_test_console()

        monkeypatch.setattr(questionary, "text", _ScriptedPrompts([KeyboardInterrupt()]))
        wizards.ai_find_partners(engine, console, query="")

        monkeypatch.setattr(questionary, "select", _ScriptedPrompts([KeyboardInterrupt()]))
        wizards.ai_build_team(engine, console, query="")

        text_prompts = _ScriptedPrompts([])
        monkeypatch.setattr(questionary, "select", _ScriptedPrompts(["cancel"]))
        monkeypatch.setattr(questionary, "text", text_prompts)
        wizards.ai_build_team(engine, console, query="")
        assert text_prompts.calls == []

        monkeypatch.setattr(questionary, "select", _ScriptedPrompts([KeyboardInterrupt()]))
        wizards.handle_ai_interactive(engine, console, args=[])

        monkeypatch.setattr(questionary, "select", _ScriptedPrompts(["cancel"]))
        wizards.handle_ai_interactive(engine, console, args=[])

    def test_handle_box_scan_interactive_cancellation_and_custom_prompt(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        engine = FakeBotEngine()
        console, _ = _create_test_console()

        monkeypatch.setattr(questionary, "select", _ScriptedPrompts([KeyboardInterrupt()]))
        wizards.handle_box_scan_interactive(engine, console)
        assert engine.calls_for("start_box_scanner") == []

        def raise_kb(*_args: Any, **_kwargs: Any) -> str:
            raise KeyboardInterrupt

        monkeypatch.setattr(questionary, "select", _ScriptedPrompts([-1]))
        monkeypatch.setattr(Prompt, "ask", raise_kb)
        wizards.handle_box_scan_interactive(engine, console)
        assert engine.calls_for("start_box_scanner") == []

    def test_handle_challenge_interactive_cancellation_during_stage_and_confirm(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        engine = FakeBotEngine()
        engine.dokkandb.challenge_events = [{"id": 100, "name": "Event 100"}]
        engine.dokkandb.event_details = {
            "quests": [{"quest_id": 1, "quest_name": "Stage 1", "stages": [{"stage_id": 1001}]}]
        }
        engine.dokkandb.challenge_missions = []
        console, _ = _create_test_console()

        monkeypatch.setattr(questionary, "select", _ScriptedPrompts([KeyboardInterrupt()]))
        wizards.handle_challenge_interactive(engine, console)
        assert engine.calls_for("start_ai_endgame") == []

        monkeypatch.setattr(
            questionary,
            "select",
            _ScriptedPrompts([{"stage_num": 1, "stage_id": 1001, "stage_name": "Stage 1"}]),
        )
        monkeypatch.setattr(questionary, "confirm", _ScriptedPrompts([KeyboardInterrupt()]))
        wizards.handle_challenge_interactive(engine, console)
        assert engine.calls_for("start_ai_endgame") == []

    def test_handle_eza_interactive_target_level_cancellation(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        engine = FakeBotEngine()
        console, _ = _create_test_console()

        monkeypatch.setattr(questionary, "select", _ScriptedPrompts(["auto"]))
        monkeypatch.setattr(questionary, "text", _ScriptedPrompts([None]))
        wizards.handle_eza_interactive(engine, console, None)
        assert engine.calls_for("start_eza_farm") == []

        engine.dokkandb.zbattles = [{"id": 1, "name": "EZA Event"}]
        monkeypatch.setattr(
            questionary, "select", _ScriptedPrompts(["select", {"id": 1, "name": "EZA Event"}])
        )
        monkeypatch.setattr(questionary, "text", _ScriptedPrompts([None]))
        wizards.handle_eza_interactive(engine, console, None)
        assert engine.calls_for("start_eza_farm") == []


class TestUITerminalCLI:
    """Verifies TerminalCLI command routing and zero-interaction flag handling."""

    def test_ui_package_exports(self) -> None:
        from dokkan_eza_link_farmer import ui

        assert hasattr(ui, "TerminalCLI")
        assert hasattr(ui, "briefing")
        assert hasattr(ui, "panels")
        assert hasattr(ui, "wizards")

    def test_handle_enrich_box_delegation_and_resilience(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        from dokkan_eza_link_farmer.ai.catalogs.syncer import DokkanSyncer

        engine = FakeBotEngine()
        cli = TerminalCLI(engine)
        sync_calls: list[dict[str, Any]] = []

        def fake_sync(
            _self: DokkanSyncer,
            *,
            box_file: str | None = None,
            force: bool = False,
            save_to_file: bool = True,
        ) -> list[int]:
            sync_calls.append({"box_file": box_file, "force": force, "save_to_file": save_to_file})
            return [101, 102]

        monkeypatch.setattr(DokkanSyncer, "sync_box_details", fake_sync)

        cli.handle_enrich_box(["custom_box.json", "--force"])
        assert sync_calls[-1] == {
            "box_file": "custom_box.json",
            "force": True,
            "save_to_file": True,
        }

        cli.handle_enrich_box(None)
        assert sync_calls[-1] == {"box_file": None, "force": False, "save_to_file": True}

        def failing_sync(_self: DokkanSyncer, **_kwargs: Any) -> list[int]:
            raise RuntimeError("Sync failure")

        monkeypatch.setattr(DokkanSyncer, "sync_box_details", failing_sync)
        cli.handle_enrich_box(["--force"])

    def test_declarative_cli_flags_zero_interaction(
        self, tmp_path: Any, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Verifies that direct declarative CLI flags bypass interactive wizards entirely."""
        from dokkan_eza_link_farmer.ai.catalogs.syncer import DokkanSyncer

        monkeypatch.setattr(
            "dokkan_eza_link_farmer.ai.catalogs.boss_catalog.AppPaths.get_base_dir",
            lambda: str(tmp_path),
        )

        engine = FakeBotEngine()
        engine.dokkandb.challenge_events = [
            {"id": 601, "name": "Broly"},
            {"id": 101, "name": "Red Zone 101"},
        ]
        engine.dokkandb.event_details = {
            "quests": [
                {"quest_id": 1, "quest_name": "Stage 1", "stages": [{"stage_id": 60101}]},
                {"quest_id": 2, "quest_name": "Stage 2", "stages": [{"stage_id": 60102}]},
            ]
        }
        engine.dokkandb.stage_boss_info = {"phases": []}
        engine.dokkandb.event_missions = []
        engine.dokkandb.challenge_missions = []

        # 1. Direct --eza 999 flag
        cli_eza = TerminalCLI(engine, args=["--eza", "999"])
        cli_eza.run()
        assert engine.calls_for("start_eza_farm") == [{"target_level": 999}]

        # 2. Direct --link 39-3 with --boost and --runs
        engine.reset()
        cli_link = TerminalCLI(engine, args=["--link", "39-3", "--boost", "--runs", "10"])
        cli_link.run()
        link_calls = engine.calls_for("start_link_level_farm")
        assert len(link_calls) == 1
        assert link_calls[0]["target_stage"] == "area_39_3"
        assert link_calls[0]["use_boost"] is True
        assert link_calls[0]["runs"] == 10

        # 3. Direct --stage 15 with --super2
        engine.reset()
        cli_stage = TerminalCLI(engine, args=["--stage", "15", "--super2"])
        cli_stage.run()
        assert engine.calls_for("start_stage_farm") == [
            {"runs": 15, "use_boost": None, "preferred_difficulty": "super2"}
        ]

        # 4. Direct --challenge flag with event and stage
        engine.reset()
        cli_chal = TerminalCLI(engine, args=["--challenge", "broly", "1"])
        cli_chal.run()
        chal_calls = engine.calls_for("start_ai_endgame")
        assert len(chal_calls) == 1
        assert chal_calls[0]["stage_num"] == 1
        assert chal_calls[0]["target_event"]["id"] == 601
        assert chal_calls[0]["stage_identifier"].stage_id == 60101

        # 5. Direct --ai-run flag with --stage does not conflict with stage farming
        engine.reset()
        cli_ai = TerminalCLI(engine, args=["--ai-run", "--stage", "10101", "--dry-run"])
        cli_ai.run()
        endgame_calls = engine.calls_for("run_ai_endgame_sync")
        assert len(endgame_calls) == 1
        assert endgame_calls[0]["stage_identifier"].event_id == 10101
        assert endgame_calls[0]["stage_identifier"].stage_id == 60101
        assert endgame_calls[0]["dry_run"] is True
        assert endgame_calls[0]["force_solve"] is False
        assert endgame_calls[0]["max_attempts"] is None
        assert engine.calls_for("start_stage_farm") == []

        # 6. Direct --enrich-box flag
        engine.reset()
        sync_calls: list[dict[str, Any]] = []

        def fake_sync(
            _self: DokkanSyncer,
            *,
            box_file: str | None = None,
            force: bool = False,
            save_to_file: bool = True,
        ) -> list[int]:
            sync_calls.append({"box_file": box_file, "force": force, "save_to_file": save_to_file})
            return [101]

        monkeypatch.setattr(DokkanSyncer, "sync_box_details", fake_sync)
        cli_enrich = TerminalCLI(engine, args=["--enrich-box"])
        cli_enrich.run()
        assert sync_calls == [{"box_file": None, "force": False, "save_to_file": True}]

        # 7. Direct --challenge=broly 1 with = syntax
        engine.reset()
        cli_chal = TerminalCLI(engine, args=["--challenge=broly", "1"])
        cli_chal.run()
        chal_calls = engine.calls_for("start_ai_endgame")
        assert len(chal_calls) == 1
        assert chal_calls[0]["stage_num"] == 1
        assert chal_calls[0]["stage_identifier"].stage_id == 60101

        # 8. Direct --ai-run with intervening flag (--dry-run) before positional stage
        engine.reset()
        cli_ai2 = TerminalCLI(engine, args=["--ai-run", "--dry-run", "10101"])
        cli_ai2.run()
        endgame_calls = engine.calls_for("run_ai_endgame_sync")
        assert len(endgame_calls) == 1
        assert endgame_calls[0]["stage_identifier"].event_id == 10101
        assert endgame_calls[0]["dry_run"] is True

        # 9. Direct --eza with auto and target level
        engine.reset()
        cli_eza_auto = TerminalCLI(engine, args=["--eza", "auto", "50"])
        cli_eza_auto.run()
        assert engine.calls_for("start_eza_farm") == [{"target_level": 50}]

        # 10. Direct --link with = syntax and --runs
        engine.reset()
        cli_link_eq = TerminalCLI(engine, args=["--link=35-1", "--runs=10"])
        cli_link_eq.run()
        link_calls = engine.calls_for("start_link_level_farm")
        assert link_calls[0]["target_stage"] == "area_35_1"
        assert link_calls[0]["runs"] == 10

        # 11. Direct --link with arbitrary positional stage
        engine.reset()
        cli_link_pos = TerminalCLI(engine, args=["--link", "area_12_3"])
        cli_link_pos.run()
        assert engine.calls_for("start_link_level_farm")[0]["target_stage"] == "area_12_3"

        # 12. Direct --challenge with --stage flag bypasses stage farm
        engine.reset()
        cli_chal2 = TerminalCLI(engine, args=["--challenge", "broly", "--stage", "1"])
        cli_chal2.run()
        chal_calls = engine.calls_for("start_ai_endgame")
        assert len(chal_calls) == 1
        assert chal_calls[0]["stage_num"] == 1
        assert engine.calls_for("start_stage_farm") == []

        # 13. Direct --challenge=broly --stage=2 with = syntax
        engine.reset()
        cli_chal3 = TerminalCLI(engine, args=["--challenge=broly", "--stage=2"])
        cli_chal3.run()
        chal_calls = engine.calls_for("start_ai_endgame")
        assert len(chal_calls) == 1
        assert chal_calls[0]["stage_num"] == 2
        assert chal_calls[0]["stage_identifier"].stage_id == 60102
        assert engine.calls_for("start_stage_farm") == []

        # 14. Standalone --challenge without args opens interactive selector
        engine.reset()
        monkeypatch.setattr(questionary, "select", _ScriptedPrompts([KeyboardInterrupt()]))
        cli_chal4 = TerminalCLI(engine, args=["--challenge"])
        cli_chal4.run()
        assert engine.calls_for("start_ai_endgame") == []

        # 15. Direct --ai run --stage 10101
        engine.reset()
        cli_ai_stage = TerminalCLI(engine, args=["--ai", "run", "--stage", "10101"])
        cli_ai_stage.run()
        endgame_calls = engine.calls_for("run_ai_endgame_sync")
        assert len(endgame_calls) == 1
        assert endgame_calls[0]["stage_identifier"].event_id == 10101
        assert engine.calls_for("start_stage_farm") == []

        # 16. Direct --ai run 10101 positional
        engine.reset()
        cli_ai_pos = TerminalCLI(engine, args=["--ai", "run", "10101"])
        cli_ai_pos.run()
        endgame_calls = engine.calls_for("run_ai_endgame_sync")
        assert len(endgame_calls) == 1
        assert endgame_calls[0]["stage_identifier"].event_id == 10101

    def test_handle_challenge_interactive_declarative_stage_and_event_id(self) -> None:
        """Verifies handle_challenge_interactive executes zero-interaction runs for event IDs and stage flags."""
        engine = FakeBotEngine()
        engine.dokkandb.challenge_events = [
            {"id": 100, "name": "Cell Max"},
            {"id": 601, "name": "Broly"},
        ]
        engine.dokkandb.event_details = {
            "quests": [
                {"quest_id": 1, "quest_name": "Stage 1", "stages": [{"stage_id": 60101}]},
                {"quest_id": 2, "quest_name": "Stage 2", "stages": [{"stage_id": 60102}]},
            ]
        }
        engine.dokkandb.challenge_missions = []
        console, _ = _create_test_console()

        # 1. Event ID only -> defaults to Stage 1 without prompt
        engine.reset()
        wizards.handle_challenge_interactive(engine, console, ["601"])
        calls = engine.calls_for("start_ai_endgame")
        assert len(calls) == 1
        assert calls[0]["stage_num"] == 1
        assert calls[0]["target_event"]["id"] == 601
        assert calls[0]["stage_identifier"].stage_id == 60101

        # 2. Event ID + Stage positional
        engine.reset()
        wizards.handle_challenge_interactive(engine, console, ["601", "2"])
        calls = engine.calls_for("start_ai_endgame")
        assert len(calls) == 1
        assert calls[0]["stage_num"] == 2
        assert calls[0]["stage_identifier"].stage_id == 60102

        # 3. Event ID + --stage flag
        engine.reset()
        wizards.handle_challenge_interactive(engine, console, ["601", "--stage", "2"])
        calls = engine.calls_for("start_ai_endgame")
        assert len(calls) == 1
        assert calls[0]["stage_num"] == 2

        # 4. Event name + --stage= flag
        engine.reset()
        wizards.handle_challenge_interactive(
            engine,
            console,
            ["broly", "--stage=2"],
        )
        calls = engine.calls_for("start_ai_endgame")
        assert len(calls) == 1
        assert calls[0]["stage_num"] == 2

    def test_handle_eza_interactive_declarative_flags(self) -> None:
        """Verifies that handle_eza_interactive parses varied declarative level flags without interaction."""
        engine = FakeBotEngine()
        console, _ = _create_test_console()

        for flag_args, expected_lvl in [
            (["--eza", "50"], 50),
            (["--eza=75"], 75),
            (["--level", "100"], 100),
            (["-e", "35"], 35),
            (["auto", "40"], 40),
            (["99"], 99),
            (["--eza"], 999),
            (["-e"], 999),
        ]:
            engine.reset()
            wizards.handle_eza_interactive(engine, console, flag_args)
            assert engine.calls_for("start_eza_farm") == [{"target_level": expected_lvl}]

    def test_handle_link_interactive_declarative_flags(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Verifies that handle_link_interactive parses stage and options with zero secondary prompts."""
        engine = FakeBotEngine()
        console, _ = _create_test_console()

        # Positional stage
        engine.reset()
        wizards.handle_link_interactive(engine, console, ["35-1"])
        assert engine.calls_for("start_link_level_farm")[0]["target_stage"] == "area_35_1"

        # Explicit --stage flag with --runs
        engine.reset()
        wizards.handle_link_interactive(
            engine,
            console,
            ["--stage", "39-3", "--runs", "20", "--no-boost"],
        )
        kw = engine.calls_for("start_link_level_farm")[0]
        assert kw["target_stage"] == "area_39_3"
        assert kw["runs"] == 20
        assert kw["use_boost"] is False

        # Standalone --link flag defaults cleanly
        engine.reset()
        wizards.handle_link_interactive(engine, console, ["--link"])
        assert engine.calls_for("start_link_level_farm")[0]["target_stage"] == "area_39_3"

        engine.reset()
        cli_meat = TerminalCLI(engine, args=["--link", "39-3", "--meat"])
        cli_meat.run()
        assert engine.calls_for("start_link_level_farm")[0]["use_meat"] is True

        # Interactive `link --boost --meat` (without stage) still shows stage menu while keeping flags
        engine.reset()
        select_prompts = _ScriptedPrompts(["area_35_1"])
        monkeypatch.setattr(questionary, "select", select_prompts)
        monkeypatch.setattr(questionary, "text", _ScriptedPrompts([""]))
        monkeypatch.setattr(questionary, "checkbox", _ScriptedPrompts([["lr"]]))
        wizards.handle_link_interactive(engine, console, ["--boost", "--meat"])
        assert len(select_prompts.calls) == 1
        kw_menu = engine.calls_for("start_link_level_farm")[0]
        assert kw_menu["target_stage"] == "area_35_1"
        assert kw_menu["use_boost"] is True
        assert kw_menu["use_meat"] is True
        assert kw_menu["filter_lr"] is True

        # Regex resolution for arbitrary story quest stage
        stage_id, stage_desc = wizards.resolve_link_stage("34-4")
        assert stage_id == "area_34_4"
        assert "34" in stage_desc
        assert "4" in stage_desc

    def test_terminal_cli_monitor_task(self) -> None:
        """Verifies that monitor_task polls while task is running and handles exit safely."""
        engine = FakeBotEngine()
        cli = TerminalCLI(engine)

        call_count = [0]

        def fake_is_running() -> bool:
            call_count[0] += 1
            return call_count[0] < 3

        engine.running_fn = fake_is_running
        cli.monitor_task(poll_interval=0.01)
        assert call_count[0] >= 3

        engine.reset()

        def raise_kb() -> bool:
            raise KeyboardInterrupt

        engine.running_fn = raise_kb
        cli.monitor_task(poll_interval=0.01)
        assert engine.calls_for("stop_task") == [{}]

    def test_handle_ai_interactive_resolves_dokkandb_url_pair_and_llm_opt_in(
        self, tmp_path: Any, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        from dokkan_eza_link_farmer.ai.models.card_models import (
            CardForm,
            LeaderSkillSpec,
            PassiveTags,
        )

        monkeypatch.setattr(
            "dokkan_eza_link_farmer.ai.catalogs.boss_catalog.AppPaths.get_base_dir",
            lambda: str(tmp_path),
        )
        console, buf = _create_test_console()
        engine = FakeBotEngine()
        lead = DokkanCard(
            id=101,
            name="Goku",
            element=10,
            element_name="Super AGL",
            categories=["Pure Saiyans"],
            category_ids=[17],
            leader_skill="Pure Saiyans +200%",
            leader_spec=LeaderSkillSpec(main_category_ids=[17], base_boost_pct=200.0),
            base_form=CardForm(
                form_index=0, form_name="Goku", passive_tags=PassiveTags(slot1_viable=True)
            ),
        )
        pool = [lead] + [
            DokkanCard(
                id=102 + i,
                name=f"Partner {i}",
                element=10 + (i % 5),
                categories=["Pure Saiyans"],
                category_ids=[17],
                base_form=CardForm(
                    form_index=0,
                    form_name=f"Partner {i}",
                    passive_tags=PassiveTags(slot1_viable=(i == 0)),
                ),
            )
            for i in range(6)
        ]
        engine.team_builder.user_box = pool
        stage = BossStage(
            stage_id=17370765,
            event_id=1737,
            event_name="Ultimate Red Zone",
            stage_name="Pure Saiyans Edition Stage 6",
            phases=[BossPhase(phase_index=1, element=24, element_name="Extreme PHY", atk=500_000)],
        )
        engine.dokkandb.stage_boss_info = {
            "event_id": 1737,
            "stage_id": 17370765,
            "event_name": "Ultimate Red Zone",
            "stage_name": "Pure Saiyans Edition Stage 6",
            "difficulty": 5,
            "phases": [
                {
                    "phase_index": 1,
                    "atk": 500_000,
                    "bosses": [{"name": "Boss", "element": 24, "type_name": "Extreme PHY"}],
                }
            ],
        }
        engine.dokkandb.event_missions = []
        engine.dokkandb.challenge_missions = []
        friend = copy.copy(lead)
        friend.is_friend_leader = True
        mock_rec = TeamRecommendation(
            leader=lead,
            friend_leader=friend,
            rotation_a=RotationPair(
                slot1=lead,
                slot2=pool[1],
                shared_links=["Prepared for Battle"],
                shared_ki_links=["Prepared for Battle"],
                synergy_score=10.0,
            ),
            rotation_b=RotationPair(
                slot1=pool[2],
                slot2=pool[3],
                shared_links=["Fierce Battle"],
                shared_ki_links=[],
                synergy_score=6.0,
            ),
            floaters=[pool[4], pool[5], friend],
            all_cards=pool[:6],
            tactical_analysis="### 🛡️ Piano Tattico Deterministico - Rotazioni\n- OK",
            boss_stage=stage,
        )
        engine.team_builder.result = (mock_rec, [])

        wizards.handle_ai_interactive(
            engine,
            console,
            args=["--stage", "https://www.dokkandb.com/events/challenge/1737/17370765"],
        )
        assert len(engine.team_builder.calls) == 1
        assert engine.team_builder.calls[0]["boss_stage"].stage_id == 17370765

        engine.team_builder.calls.clear()
        wizards.handle_ai_interactive(
            engine,
            console,
            args=["build", "1737/17370765"],
        )
        assert len(engine.team_builder.calls) == 1
        assert engine.team_builder.calls[0]["boss_stage"].stage_id == 17370765
        out = buf.getvalue()
        assert "1 link" in out
        assert "(1 Ki)" in out
        assert "Prepared for Battle" in out

    def test_render_team_summary_table_rich_6_plus_1_columns(self) -> None:
        from dokkan_eza_link_farmer.ai.models.card_models import (
            CardForm,
            LeaderSkillSpec,
            PassiveTags,
        )
        from dokkan_eza_link_farmer.ui.formatters import render_team_summary_table_rich

        lead = DokkanCard(
            id=101,
            name="Goku Lead",
            element=10,
            element_name="Super AGL",
            categories=["Pure Saiyans"],
            category_ids=[17],
            leader_skill="Pure Saiyans +200%",
            leader_spec=LeaderSkillSpec(main_category_ids=[17], base_boost_pct=200.0),
            base_form=CardForm(
                form_index=0,
                form_name="Goku Lead",
                passive_tags=PassiveTags(
                    has_guard=True, is_guard_permanent=True, slot1_viable=True
                ),
            ),
        )
        team = [lead] + [
            DokkanCard(
                id=102 + i,
                name=f"Sub {i}",
                element=10 + (i % 5),
                element_name="Super TEQ",
                categories=["Pure Saiyans"],
                category_ids=[17],
            )
            for i in range(5)
        ]
        friend = copy.copy(lead)
        friend.is_friend_leader = True
        stage = BossStage(
            stage_id=17370765,
            event_id=1737,
            stage_name="Stage 6",
            event_name="Red Zone",
            phases=[
                BossPhase(
                    phase_index=1,
                    element=24,
                    element_name="Extreme PHY",
                    atk=500_000,
                    estimated_sa_damage=1_500_000,
                )
            ],
        )

        rich_table = render_team_summary_table_rich(
            team,
            leader=lead,
            boss_stage=stage,
            language="it",
            friend_leader=friend,
        )
        headers = [c.header for c in rich_table.columns]
        assert headers == ["Ruolo", "ID", "Nome", "Tipo", "Lead%", "Score", "Worst SA (Fase)", "S1"]
        assert len(rich_table.rows) == 7

    def test_cli_team_declarative_flags_and_ai_run(
        self, tmp_path: Any, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(
            "dokkan_eza_link_farmer.ai.catalogs.boss_catalog.AppPaths.get_base_dir",
            lambda: str(tmp_path),
        )
        engine = FakeBotEngine()
        lead = DokkanCard(id=101, name="Goku", element=10, category_ids=[17])
        pool = [lead] + [
            DokkanCard(id=102 + i, name=f"Partner {i}", element=10 + (i % 5), category_ids=[17])
            for i in range(6)
        ]
        engine.team_builder.user_box = pool
        friend = copy.copy(lead)
        friend.is_friend_leader = True
        engine.team_builder.result = (
            TeamRecommendation(
                leader=lead,
                friend_leader=friend,
                rotation_a=RotationPair(
                    slot1=lead,
                    slot2=pool[1],
                    shared_links=[],
                    shared_ki_links=[],
                    synergy_score=5.0,
                ),
                rotation_b=RotationPair(
                    slot1=pool[2],
                    slot2=pool[3],
                    shared_links=[],
                    shared_ki_links=[],
                    synergy_score=5.0,
                ),
                floaters=[pool[4], pool[5], friend],
                all_cards=pool[:6],
                tactical_analysis="OK",
            ),
            [],
        )
        engine.dokkandb.stage_boss_info = {
            "event_id": 1737,
            "stage_id": 17370765,
            "event_name": "Ultimate Red Zone",
            "stage_name": "Stage 6",
            "difficulty": 5,
            "phases": [
                {
                    "phase_index": 1,
                    "atk": 500_000,
                    "bosses": [{"name": "Boss", "element": 24, "type_name": "Extreme PHY"}],
                }
            ],
        }
        engine.dokkandb.event_missions = []
        engine.dokkandb.challenge_missions = []

        cli_team = TerminalCLI(
            engine,
            args=[
                "--team",
                "--stage",
                "https://www.dokkandb.com/events/challenge/1737/17370765",
            ],
        )
        cli_team.run()
        assert len(engine.team_builder.calls) == 1
        assert engine.team_builder.calls[0]["boss_stage"].stage_id == 17370765
        assert engine.calls_for("start_stage_farm") == []

        engine.reset()
        cli_run = TerminalCLI(
            engine,
            args=["--ai-run", "--stage", "1737/17370765", "--dry-run"],
        )
        cli_run.run()
        endgame_calls = engine.calls_for("run_ai_endgame_sync")
        assert len(endgame_calls) == 1
        assert endgame_calls[0]["stage_identifier"].stage_id == 17370765
        assert endgame_calls[0]["dry_run"] is True
        assert endgame_calls[0]["force_solve"] is False
        assert endgame_calls[0]["max_attempts"] is None


def test_ai_build_team_for_stage_bis_and_lazy_modes(
    tmp_path: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    pool = [
        DokkanCard(id=2000 + i, name=f"Unit {i}", element=10 + (i % 5), category_ids=[91])
        for i in range(8)
    ]
    stage = BossStage(
        stage_id=17380143,
        event_id=1738,
        event_name="Serious Battle",
        stage_name="Stage 14",
        phases=[BossPhase(phase_index=1, element=24, element_name="Extreme PHY", atk=500_000)],
    )
    engine = FakeBotEngine()
    engine.dokkandb = FakeDokkanDBClient()  # type: ignore[assignment]
    engine.team_builder.catalog_pool = pool

    def _fake_solve(candidate_pool: list[DokkanCard], **_kw: Any) -> tuple[Any, list[Any]]:
        team = candidate_pool[:6]
        return SimpleNamespace(team_cards=team, leader=team[0]), []

    engine.team_builder.solve_fn = _fake_solve

    console, buf = _create_test_console()
    rendered: list[Any] = []

    def _capture(rec: Any, **_kw: Any) -> None:
        rendered.append(rec)

    wizards.ai_build_team_for_stage(
        engine=engine,
        console=console,
        stage=stage,
        on_render=_capture,
        prompt_missions=False,
        pool_mode="bis",
    )
    assert len(rendered) == 1
    assert len(engine.team_builder.catalog_calls) == 1
    assert "Loaded 8 playable candidates" in buf.getvalue()

    engine.team_builder.catalog_calls.clear()
    rendered.clear()
    monkeypatch.setattr(
        "dokkan_eza_link_farmer.ai.catalogs.ownership_store.AppPaths.get_base_dir",
        lambda: str(tmp_path),
    )
    monkeypatch.setattr(
        questionary,
        "checkbox",
        _ScriptedPrompts([[2001, 2002, 2003, 2004, 2005], [2006]]),
    )
    wizards.ai_build_team_for_stage(
        engine=engine,
        console=console,
        stage=stage,
        on_render=_capture,
        prompt_missions=False,
        pool_mode="lazy",
    )
    assert len(engine.team_builder.catalog_calls) == 1
    assert len(rendered) == 1
    assert [c.card_id for c in rendered[0].team_cards] == [2001, 2002, 2003, 2004, 2005, 2006]


def test_ai_build_team_for_stage_catalog_error_prints_message() -> None:
    stage = BossStage(
        stage_id=17380143,
        event_id=1738,
        event_name="Serious Battle",
        stage_name="Stage 14",
        phases=[BossPhase(phase_index=1, element=24, element_name="Extreme PHY", atk=500_000)],
    )
    engine = FakeBotEngine()
    engine.dokkandb = FakeDokkanDBClient()  # type: ignore[assignment]
    engine.team_builder.catalog_error = RuntimeError("network down")
    console, buf = _create_test_console()
    rendered: list[Any] = []

    def _capture(rec: Any, **_kw: Any) -> None:
        rendered.append(rec)

    wizards.ai_build_team_for_stage(
        engine=engine,
        console=console,
        stage=stage,
        on_render=_capture,
        prompt_missions=False,
        pool_mode="bis",
    )
    assert rendered == []
    assert "Failed to load catalog pool: network down" in buf.getvalue()


def test_extract_six_team_cards_and_mission_category_names_real_models(
    tmp_path: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    cards = [
        DokkanCard(id=3000 + i, name=f"Card {i}", element=10 + (i % 5), category_ids=[91])
        for i in range(6)
    ]
    friend = copy.copy(cards[0])
    friend.is_friend_leader = True
    rec = TeamRecommendation(
        leader=cards[0],
        friend_leader=friend,
        rotation_a=RotationPair(
            slot1=cards[0], slot2=cards[1], shared_links=[], shared_ki_links=[], synergy_score=5.0
        ),
        rotation_b=RotationPair(
            slot1=cards[2], slot2=cards[3], shared_links=[], shared_ki_links=[], synergy_score=5.0
        ),
        floaters=[cards[4], cards[5], friend],
        all_cards=cards,
        tactical_analysis="OK",
    )

    stage = BossStage(
        stage_id=17380143,
        event_id=1738,
        event_name="Serious Battle",
        stage_name="Stage 14",
        phases=[BossPhase(phase_index=1, element=24, element_name="Extreme PHY", atk=500_000)],
    )
    mission_raw = {
        "id": 1,
        "name": "Tournament Participants",
        "description": 'Clear Stage 14 with 6 "Tournament Participants" Category characters',
    }
    parsed_mission = MissionParser.parse(mission_raw)

    engine = FakeBotEngine()
    engine.dokkandb.event_missions = [mission_raw]
    engine.team_builder.catalog_pool = cards
    engine.team_builder.result = (rec, [])

    monkeypatch.setattr(
        "dokkan_eza_link_farmer.ai.catalogs.ownership_store.AppPaths.get_base_dir",
        lambda: str(tmp_path),
    )
    console, _buf = _create_test_console()
    checkbox_prompts = _ScriptedPrompts([[parsed_mission], [c.card_id for c in cards]])
    monkeypatch.setattr(questionary, "checkbox", checkbox_prompts)

    rendered: list[Any] = []

    def _capture(rec: Any, **_kw: Any) -> None:
        rendered.append(rec)

    wizards.ai_build_team_for_stage(
        engine=engine,
        console=console,
        stage=stage,
        on_render=_capture,
        prompt_missions=True,
        pool_mode="lazy",
    )
    assert len(checkbox_prompts.calls) == 2
    # First checkbox: mission selection; second checkbox: 6 cards extracted from TeamRecommendation
    card_choices = checkbox_prompts.calls[1][1]["choices"]
    assert [ch.value for ch in card_choices] == [3000 + i for i in range(6)]
    assert engine.team_builder.catalog_calls[0]["required_category_names"] == [
        "Tournament Participants"
    ]
    assert len(rendered) == 1


def test_briefing_mirrored_domain_leader_always_warns_even_when_friend_is_none() -> None:
    """Mirrored Domain leaders (friend_leader=None or same ID) always print the Domain warning."""
    from dokkan_eza_link_farmer.ai.models.boss_models import BossPhase, BossStage
    from dokkan_eza_link_farmer.ai.models.card_models import DokkanCard
    from dokkan_eza_link_farmer.ai.models.team_models import RotationPair, TeamRecommendation
    from dokkan_eza_link_farmer.ui.team_presentation import render_team_presentation

    domain_lead = DokkanCard(
        id=99051,
        name="Goku (Ultra Instinct -Sign-)",
        element=11,
        element_name="Super TEQ",
        card_class="Super",
        rarity=5,
        passive_skill="ATK & DEF +200%; Damage reduction rate 15%",
        active_skill_effect='Awakens; creates the Domain "Illuminated World of Void" for 3 turns',
    )
    subs = [
        DokkanCard(id=99100 + i, name=f"Sub {i}", element=13, element_name="Super STR")
        for i in range(5)
    ]
    stage = BossStage(
        stage_id=17380143,
        event_id=1738,
        event_name="Supreme Magnificent Battle",
        stage_name="Stage 14",
        phases=[BossPhase(phase_index=1, element=24, element_name="Extreme PHY", atk=800_000)],
    )
    for friend_arg in (None, domain_lead):
        rec: Any = TeamRecommendation(
            leader=domain_lead,
            friend_leader=friend_arg if friend_arg is not None else domain_lead,
            rotation_a=RotationPair(
                slot1=domain_lead,
                slot2=subs[0],
                shared_links=[],
                shared_ki_links=[],
                synergy_score=5.0,
            ),
            rotation_b=RotationPair(
                slot1=subs[1],
                slot2=subs[2],
                shared_links=[],
                shared_ki_links=[],
                synergy_score=5.0,
            ),
            floaters=subs[3:5],
            all_cards=[domain_lead, *subs],
            tactical_analysis="OK",
            boss_stage=stage,
        )
        if friend_arg is None:
            rec.friend_leader = None
        console, buf = _create_test_console()
        render_team_presentation(rec, console=console)
        out = buf.getvalue()
        assert "Domain" in out
        assert "blocks the second unit's Domain" in out
