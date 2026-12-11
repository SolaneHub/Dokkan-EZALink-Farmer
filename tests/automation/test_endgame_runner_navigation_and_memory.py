"""Tests for subsystem isolation, banner navigation, boss catalog loading, and deterministic tactical notes."""

from __future__ import annotations

import ast
import inspect
from pathlib import Path
from typing import Any, Literal
from unittest.mock import patch

import pytest
from tests.harness.fake_adb import FakeADBClient
from tests.harness.fake_clock import VirtualClock
from tests.harness.fake_dokkandb import FakeDokkanDBClient
from tests.harness.scenario_runner import FakeVision

from dokkan_scouter.ai.endgame import CombatRingBuffer
from dokkan_scouter.ai.endgame.telemetry import (
    CombatFrame,
    TurnSnapshot,
)
from dokkan_scouter.ai.models.boss_models import (
    BossPhase,
    BossStage,
)
from dokkan_scouter.ai.models.card_models import CardForm, DokkanCard
from dokkan_scouter.ai.models.skill_models import PassiveTags
from dokkan_scouter.automation.endgame import (
    EndgameRunner,
)
from dokkan_scouter.automation.tasks import (
    box_scanner,
    eza_farm,
    link_level_farm,
    stage_farm,
)
from dokkan_scouter.core import bot_engine
from dokkan_scouter.core.bot_engine import BotEngine
from dokkan_scouter.core.catalogs.boss_catalog import (
    get_boss_stage,
    list_boss_stages,
    resolve_stage_input,
)

_BOSS_FIXTURE_PATH = (
    Path(__file__).resolve().parent.parent / "fixtures" / "boss_stages_fixture.json"
)


class TestSubsystemIsolation:
    """Verifies that core bot startup and farming tasks are completely decoupled from endgame subsystem."""

    def test_core_bot_startup_zero_endgame_telemetry_imports(self) -> None:
        """Verifies through AST and runtime inspection that BotEngine does not eagerly import or allocate endgame telemetry."""
        source = inspect.getsource(bot_engine)
        tree = ast.parse(source)

        for stmt in tree.body:
            if isinstance(stmt, ast.Import):
                for alias in stmt.names:
                    assert "telemetry" not in alias.name
                    assert "endgame" not in alias.name
            elif isinstance(stmt, ast.ImportFrom):
                mod_name = stmt.module or ""
                assert "telemetry" not in mod_name
                assert "endgame" not in mod_name

        engine = BotEngine()
        assert not hasattr(engine, "telemetry_tracker")
        assert not hasattr(engine, "ring_buffer")
        assert not hasattr(engine, "episodic_memory")

    def test_farming_tasks_zero_endgame_imports(self) -> None:
        """Verifies through AST analysis that farming tasks have zero imports of telemetry or endgame."""
        for mod in (eza_farm, stage_farm, link_level_farm, box_scanner):
            source = inspect.getsource(mod)
            tree = ast.parse(source)
            for node in ast.walk(tree):
                if isinstance(node, ast.Import):
                    for alias in node.names:
                        assert "telemetry" not in alias.name
                        assert "endgame" not in alias.name
                elif isinstance(node, ast.ImportFrom):
                    mod_name = node.module or ""
                    assert "telemetry" not in mod_name
                    assert "endgame" not in mod_name

    def test_canonical_endgame_modules(self) -> None:
        """Verifies that ai.endgame (pure) and automation.endgame (runner) remain operational."""
        from dokkan_scouter.ai import endgame as ai_endgame
        from dokkan_scouter.ai.endgame.telemetry import (
            CombatRingBuffer as CanonicalRingBuffer,
        )
        from dokkan_scouter.automation import endgame as automation_endgame
        from dokkan_scouter.automation.endgame.runner import (
            EndgameRunner as CanonicalRunner,
        )
        from dokkan_scouter.core import storage as core_storage

        assert CanonicalRunner is EndgameRunner
        assert CanonicalRingBuffer is CombatRingBuffer
        assert automation_endgame.runner.EndgameRunner is EndgameRunner
        assert ai_endgame.telemetry.CombatRingBuffer is CombatRingBuffer
        assert "runner" in automation_endgame.__all__
        assert "telemetry" in ai_endgame.__all__
        assert "EpisodicMemory" in core_storage.__all__
        assert "memory" not in ai_endgame.__all__
        assert "runner" not in ai_endgame.__all__

    def test_ai_package_contains_zero_rich_imports(self) -> None:
        """Verifies via AST that no module in dokkan_scouter.ai imports rich."""
        ai_dir = Path(__file__).resolve().parents[2] / "src" / "dokkan_scouter" / "ai"
        for py_file in ai_dir.rglob("*.py"):
            tree = ast.parse(py_file.read_text(encoding="utf-8"))
            for node in ast.walk(tree):
                if isinstance(node, ast.Import):
                    for alias in node.names:
                        assert not alias.name.startswith("rich"), f"{py_file} imports {alias.name}"
                elif isinstance(node, ast.ImportFrom):
                    mod = node.module or ""
                    assert not mod.startswith("rich"), f"{py_file} imports from {mod}"

    def test_single_orchestrator_no_duplicate_challenge_farm(self) -> None:
        """Verifies BotEngine exposes unified start_ai_endgame/run_ai_endgame_sync without legacy duplicate orchestrators."""
        assert not hasattr(BotEngine, "start_challenge_farm")

    def test_endgame_runner_multi_batch_missions_and_banner_navigation(
        self,
        test_box_and_stage: tuple[list[DokkanCard], BossStage, Path, Path],
        fake_dokkandb: FakeDokkanDBClient,
    ) -> None:
        """Verifies multi-MissionBatch execution and Challenge banner navigation in EndgameRunner."""
        import numpy as np

        from dokkan_scouter.ai.solver.mission_solver import ChallengeMission, MissionBatch

        _cards, stage, box_path, memory_path = test_box_and_stage
        m1 = ChallengeMission(id=1, name="Pure Saiyans", description="6 Pure Saiyans")
        m2 = ChallengeMission(id=2, name="Rainbow", description="All 5 Types")
        batch1 = MissionBatch(missions=[m1])
        batch2 = MissionBatch(missions=[m2])

        seen_batches: list[str] = []

        def sim_win(
            _attempt: int, team: list[DokkanCard], _st: BossStage
        ) -> tuple[Literal["victory"], TurnSnapshot, list[CombatFrame]]:
            seen_batches.append(runner.mission_batch.summary if runner.mission_batch else "")
            snap = TurnSnapshot(
                turn_number=2,
                boss_phase_index=1,
                boss_element=24,
                boss_element_name="Extreme PHY",
                boss_hp_percent=0.0,
                player_hp_percent=100.0,
                active_rotation=team[:3],
            )
            return ("victory", snap, [])

        runner = EndgameRunner(
            user_box_path=box_path,
            memory_path=memory_path,
            dokkandb=fake_dokkandb,
            boss_stage=stage,
            max_attempts=2,
            dry_run=True,
            mission_batches=[batch1, batch2],
            battle_simulator=sim_win,
        )

        res = runner.run(stage)

        assert res.success is True
        assert res.cleared_batches == 2
        assert res.total_batches == 2
        assert res.cleared_missions == 2
        assert m1.is_completed is True
        assert m2.is_completed is True
        assert len(seen_batches) == 2

        # Also test Challenge banner scanning & tap
        class _BannerFakeVision(FakeVision):
            def __init__(self) -> None:
                super().__init__()
                self._calls = 0

            def find_banner_on_screen(
                self,
                screen: np.ndarray | None,
                banner_img: np.ndarray | None,
                threshold: float = 0.72,
                scales: list[float] | None = None,
            ) -> tuple[int, int, float] | None:
                _ = (screen, banner_img, threshold, scales)
                self._calls += 1
                if self._calls == 1:
                    return None
                return (540, 800, 0.92)

        adb = FakeADBClient(screen_size=(1080, 1920))
        adb.set_current_frame(np.zeros((1920, 1080, 3), dtype=np.uint8))
        nav_runner = EndgameRunner(
            adb=adb,
            vision=_BannerFakeVision(),
            dokkandb=FakeDokkanDBClient(),
            target_event={"id": 1779, "name": "Alternate Art Clash"},
        )
        nav_runner.target_banner_img = np.zeros((100, 300, 3), dtype=np.uint8)
        with VirtualClock():
            found = nav_runner.navigate_to_challenge_banner(1080, 1920)
        assert found is True
        assert nav_runner.banner_selected is True
        assert len(adb.swipe_history) == 1
        assert adb.tap_history == [{"x": 540, "y": 800, "delay_after": 2.5}]

    def test_start_ai_endgame_run_contract_and_alias(
        self,
        test_box_and_stage: tuple[list[DokkanCard], BossStage, Path, Path],
        fake_dokkandb: FakeDokkanDBClient,
    ) -> None:
        """Verifies start_ai_endgame_run public contract and on-demand initialization."""
        _cards, fake_stage, box_path, memory_path = test_box_and_stage

        def win_sim(
            _attempt_num: int, current_team: list[DokkanCard], _target_stage: BossStage
        ) -> tuple[Literal["victory"], TurnSnapshot, list[CombatFrame]]:
            snap = TurnSnapshot(
                turn_number=1,
                boss_phase_index=1,
                boss_element=1,
                boss_element_name="Super TEQ",
                boss_hp_percent=0.0,
                player_hp_percent=100.0,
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
                    memory_path=memory_path,
                    boss_stage=fake_stage,
                    max_attempts=max_attempts or 2,
                    dry_run=dry_run,
                    battle_simulator=win_sim,
                )

        engine = _HarnessBotEngine()
        assert hasattr(engine, "start_ai_endgame_run")
        assert engine.start_ai_endgame_run == engine.start_ai_endgame

        started = engine.start_ai_endgame_run(stage_identifier=fake_stage, dry_run=True)
        assert started is True
        assert engine.current_task is not None
        engine.stop_task()


# ==============================================================================
# 6. Boss Catalog Loading
# ==============================================================================


class TestBossCatalogLoading:
    """Verifies offline test fixture loading and dynamic DokkanDB stage caching."""

    def test_load_all_catalog_stages(self) -> None:
        stages = list_boss_stages(file_path=_BOSS_FIXTURE_PATH)
        assert len(stages) == 4

        stage_ids = {s.stage_id for s in stages}
        assert 10101 in stage_ids  # Broly
        assert 10103 in stage_ids  # Fusion Zamasu
        assert 20101 in stage_ids  # Beast Gohan
        assert 20103 in stage_ids  # Evo Blue & UI Goku

    def test_get_boss_stage_by_slug_and_id(self) -> None:
        broly = get_boss_stage("rz_broly", file_path=_BOSS_FIXTURE_PATH)
        assert broly.stage_id == 10101
        assert len(broly.phases) == 4
        assert broly.phases[-1].cancels_dodge is True
        assert broly.phases[2].has_aoe is True

        beast = get_boss_stage("smb_beast_gohan", file_path=_BOSS_FIXTURE_PATH)
        assert beast.stage_id == 20101
        assert beast.phases[-1].cancels_dodge is True
        assert beast.phases[-1].locks_slots is True

    def test_get_boss_stage_not_found(self) -> None:
        with pytest.raises(KeyError) as exc_info:
            get_boss_stage("non_existent_stage_xyz", file_path=_BOSS_FIXTURE_PATH)
        assert "not found in catalog" in str(exc_info.value)

    def test_dynamic_stage_cache_and_legacy_alias_persistence(self, tmp_path: Path) -> None:
        class _CachingStageDokkanDB(FakeDokkanDBClient):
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
                    "stage_id": 17370765,
                    "event_name": "Ultimate Red Zone",
                    "stage_name": "Pure Saiyans Edition Stage 6",
                    "difficulty": 5,
                    "phases": [
                        {
                            "phase_index": 1,
                            "atk": 620_000,
                            "estimated_sa_damage": 2_170_000,
                            "bosses": [
                                {
                                    "name": "Broly",
                                    "card_id": 9116061,
                                    "element": 20,
                                    "type_name": "Extreme AGL",
                                    "categories": ["Pure Saiyans", "Movie Bosses"],
                                }
                            ],
                        }
                    ],
                }

        fake_dokkandb = _CachingStageDokkanDB()
        stage_first = get_boss_stage("17370765", dokkandb=fake_dokkandb, cache_dir=tmp_path)
        assert stage_first.stage_id == 17370765
        assert stage_first.stage_name == "Pure Saiyans Edition Stage 6"
        assert (tmp_path / "stage_17370765.json").exists()
        assert fake_dokkandb.stage_calls == [(1737, 17370765)]

        fake_dokkandb.stage_calls.clear()
        stage_cached = get_boss_stage("17370765", dokkandb=fake_dokkandb, cache_dir=tmp_path)
        assert stage_cached.stage_id == 17370765
        assert len(fake_dokkandb.stage_calls) == 0

    def test_resolve_stage_input_urls_and_event_stage_pairs(self, tmp_path: Path) -> None:
        class _ResolveStageDokkanDB(FakeDokkanDBClient):
            def __init__(self) -> None:
                super().__init__()
                self.stage_calls: list[tuple[int, int]] = []

            def get_event_details(self, *_args: Any, **_kwargs: Any) -> dict[str, Any]:
                return {
                    "id": 1737,
                    "name": "Ultimate Red Zone",
                    "quests": [
                        {
                            "quest_id": 76,
                            "quest_name": "Stage 76",
                            "stages": [{"stage_id": 17370765, "difficulty": 5}],
                        }
                    ],
                }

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
                    "stage_id": 17370765,
                    "event_name": "Ultimate Red Zone",
                    "stage_name": "Pure Saiyans Edition Stage 6",
                    "difficulty": 5,
                    "phases": [
                        {
                            "phase_index": 1,
                            "atk": 620_000,
                            "estimated_sa_damage": 2_170_000,
                            "bosses": [
                                {
                                    "name": "Broly",
                                    "card_id": 9116061,
                                    "element": 20,
                                    "type_name": "Extreme AGL",
                                    "categories": ["Pure Saiyans", "Movie Bosses"],
                                }
                            ],
                        }
                    ],
                }

        fake_dokkandb = _ResolveStageDokkanDB()
        url_stage = resolve_stage_input(
            "https://www.dokkandb.com/events/challenge/1737/17370765/",
            dokkandb=fake_dokkandb,
            cache_dir=tmp_path,
        )
        assert url_stage.stage_id == 17370765
        assert len(fake_dokkandb.stage_calls) == 1

        fake_dokkandb.stage_calls.clear()
        for ref in (
            "https://dokkandb.com/events/challenge/1737/17370765?tab=boss",
            "1737/17370765",
            "1737 : 17370765",
            "1737/76",
        ):
            resolved = resolve_stage_input(ref, dokkandb=fake_dokkandb, cache_dir=tmp_path)
            assert resolved.stage_id == 17370765
        assert len(fake_dokkandb.stage_calls) == 0


class TestDeterministicModeAndTacticalNotes:
    """Verifies zero-Ollama default execution and complete deterministic tactical guides."""

    def test_default_teambuilder_and_endgame_make_zero_ollama_http_calls(
        self, test_box_and_stage: tuple[list[DokkanCard], BossStage, Path, Path]
    ) -> None:
        from dokkan_scouter.ai.solver.team_builder import TeamBuilder

        _cards, stage, box_path, memory_path = test_box_and_stage

        def win_first_try(
            _attempt_num: int, current_team: list[DokkanCard], _target_stage: BossStage
        ) -> tuple[Literal["victory"], TurnSnapshot, list[CombatFrame]]:
            snap = TurnSnapshot(
                turn_number=3,
                boss_phase_index=1,
                boss_element=24,
                boss_element_name="Extreme PHY",
                boss_hp_percent=0.0,
                player_hp_percent=85.0,
                active_rotation=[current_team[0], current_team[1], current_team[2]],
            )
            return ("victory", snap, [])

        with (
            patch("requests.get", side_effect=AssertionError("HTTP GET forbidden")),
            patch("requests.post", side_effect=AssertionError("HTTP POST forbidden")),
        ):
            tb = TeamBuilder()
            rec, _shortlist = tb.select_best_team_for_boss(
                candidate_pool=_cards,
                boss_stage=stage,
            )
            assert len(rec.all_cards) == 6
            assert "Rotation A:" in rec.tactical_analysis
            assert rec.ai_reasoning is None

            adb = FakeADBClient()
            runner = EndgameRunner(
                adb=adb,
                user_box_path=box_path,
                memory_path=memory_path,
                boss_stage=stage,
                max_attempts=3,
                dry_run=True,
                force_solve=True,
                battle_simulator=win_first_try,
            )
            res = runner.run(stage)
            assert res.success is True
            assert adb.tap_history == []
            assert runner.last_recommendation is not None
            assert "Rotation A:" in runner.last_recommendation.tactical_analysis

    def test_deterministic_tactical_notes_include_gimmicks_timers_and_matchup(self) -> None:
        from dokkan_scouter.ai.models.team_models import RotationPair
        from dokkan_scouter.ui.report_formatters import (
            generate_deterministic_tactical_guide,
        )

        lead = DokkanCard(
            id=1,
            name="Beast Lead",
            element=13,
            element_name="Super STR",
            leader_skill="Pure Saiyans Ki +3 and HP, ATK & DEF +200%",
            passive_skill="Guards all attacks; reduces damage received by 80%; DEF +250%",
            links=["Prepared for Battle", "Fierce Battle"],
            base_form=CardForm(
                form_index=0,
                form_name="Beast Lead",
                passive_tags=PassiveTags(
                    has_guard=True,
                    is_guard_permanent=True,
                    dr_base_percent=80,
                    is_dr_permanent=True,
                    slot1_viable=True,
                ),
            ),
        )
        friend = DokkanCard(
            id=1,
            name="Beast Lead",
            element=13,
            element_name="Super STR",
            is_friend_leader=True,
            leader_skill="Pure Saiyans Ki +3 and HP, ATK & DEF +200%",
            passive_skill="Guards all attacks; reduces damage received by 80%; DEF +250%",
            links=["Prepared for Battle", "Fierce Battle"],
            base_form=CardForm(
                form_index=0,
                form_name="Beast Lead",
                passive_tags=PassiveTags(
                    has_guard=True,
                    is_guard_permanent=True,
                    dr_base_percent=80,
                    is_dr_permanent=True,
                    slot1_viable=True,
                ),
            ),
        )
        temp_tank = DokkanCard(
            id=2,
            name="Temp Guard Tank",
            element=10,
            element_name="Super AGL",
            passive_skill="Guards all attacks for 3 turns from start of turn; DEF +200%",
            links=["Prepared for Battle", "Fierce Battle"],
            base_form=CardForm(
                form_index=0,
                form_name="Temp Guard Tank",
                passive_tags=PassiveTags(
                    has_guard=True,
                    guard_turns_limit=3,
                    is_guard_permanent=False,
                    slot1_viable=True,
                ),
            ),
        )
        s2_a = DokkanCard(
            id=3,
            name="Partner A",
            element=11,
            element_name="Super TEQ",
            links=["Prepared for Battle", "Fierce Battle"],
        )
        s2_b = DokkanCard(
            id=4,
            name="Partner B",
            element=13,
            element_name="Super STR",
            links=["Prepared for Battle", "Fierce Battle"],
        )
        fl_int = DokkanCard(
            id=5,
            name="Fragile INT Floater",
            element=12,
            element_name="Super INT",
        )
        fl_str = DokkanCard(
            id=6,
            name="Floater STR",
            element=13,
            element_name="Super STR",
        )

        rot_a = RotationPair(
            slot1=lead,
            slot2=s2_a,
            shared_links=["Prepared for Battle", "Fierce Battle"],
            shared_ki_links=["Prepared for Battle"],
            synergy_score=14.5,
        )
        rot_b = RotationPair(
            slot1=temp_tank,
            slot2=s2_b,
            shared_links=["Prepared for Battle"],
            shared_ki_links=["Prepared for Battle"],
            synergy_score=9.0,
        )
        stage = BossStage(
            stage_id=17370765,
            event_id=1737,
            event_name="Red Zone",
            stage_name="Stage 76",
            phases=[
                BossPhase(phase_index=1, element=23, element_name="Extreme STR", locks_slots=True),
                BossPhase(
                    phase_index=2,
                    element=21,
                    element_name="Extreme TEQ",
                    cancels_dodge=True,
                    has_aoe=True,
                ),
                BossPhase(
                    phase_index=3,
                    element=24,
                    element_name="Extreme PHY",
                    atk=600_000,
                    estimated_sa_damage=2_100_000,
                    locks_slots=True,
                ),
            ],
        )

        guide = generate_deterministic_tactical_guide(
            rot_a=rot_a,
            rot_b=rot_b,
            floaters=[fl_int, fl_str, friend],
            leader=lead,
            friend=friend,
            boss_stage=stage,
            language="it",
        )
        assert "Anchor S1=True" in guide
        assert "syn=14.5" in guide
        assert "Coercion / Lock Slot (Fasi 1, 3)" in guide
        assert "Nullifica Evasione (Fasi 2)" in guide
        assert "Attacchi AoE (Fasi 2)" in guide
        assert "Guard (3T)" in guide
        assert "svantaggio di tipo vs F3" in guide
