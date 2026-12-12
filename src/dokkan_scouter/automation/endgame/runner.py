"""Autonomous End-to-End Orchestrator for Endgame Red Zone and Blue Zone challenge events.

Coordinates the 4-step live gameplay and trial-and-error state machine:
- Step A: Load ~/.dokkan-scouter/cache/user_box.json and ai_memory.json;
          generate optimal initial team via TeamBuilder & DokkanConstraintSolver.
- Step B: Check equipped team; if modified, invoke team_formation.py to apply in-game.
- Step C: Select Friend Leader (with refresh if needed), tap start, ensure Auto-Battle is active,
          and start observation telemetry loop (Ki spheres + 4-frame ring buffer).
- Step D: Detect outcome:
          * Stage Clear (button_ok.png / results): record Winning Team in ai_memory.json and exit.
          * Game Over (button_attempt_again.png): generate FailureReport, execute decision tree
            (InstantRetry, SurgicalReplace / SurgicalSwap, DemoteLeader / LeaderSwitch),
            and adapt team for next attempt up to max_attempts.
"""

from __future__ import annotations

import contextlib
import logging
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from enum import StrEnum
from pathlib import Path
from typing import TYPE_CHECKING, Any, Protocol

from dokkan_scouter.ai.endgame.telemetry import (
    CombatFrame,
    CombatRingBuffer,
    CombatTelemetryTracker,
    EpisodicMemoryProtocol,
    FailureReport,
    PostDefeatDecision,
    TurnSnapshot,
)
from dokkan_scouter.ai.models.boss_models import BossStage
from dokkan_scouter.ai.models.card_models import DokkanCard
from dokkan_scouter.ai.solver.engine import DokkanConstraintSolver
from dokkan_scouter.ai.solver.mission_solver import (
    ChallengeMission,
    MissionBatch,
)
from dokkan_scouter.ai.solver.team_builder import TeamBuilder
from dokkan_scouter.automation.endgame import navigation as _nav
from dokkan_scouter.automation.endgame import retry_policy as _policy
from dokkan_scouter.automation.team_formation import apply_team_in_game
from dokkan_scouter.automation.vision.game_state import StateDetector
from dokkan_scouter.integrations.dokkandb.client import DokkanDBClient

if TYPE_CHECKING:
    from dokkan_scouter.ai.models.team_models import TeamRecommendation
    from dokkan_scouter.automation.endgame.retry_policy import (
        BoxDataLoaderFn,
        BoxSyncerProtocol,
        StageLoaderFn,
    )
    from dokkan_scouter.automation.tasks.base_task import BaseTask
    from dokkan_scouter.automation.vision import VisionProtocol
    from dokkan_scouter.integrations.adb_client import ADBProtocol


class EndgameMemoryProtocol(EpisodicMemoryProtocol, Protocol):
    """Protocol for episodic memory injected into EndgameRunner."""

    def load(self) -> dict[str, Any]: ...

    def get_winning_team(self, stage_id: int) -> list[int] | None: ...


logger = logging.getLogger(__name__)


class EndgameStageOutcome(StrEnum):
    """Outcome of a single combat run."""

    VICTORY = "victory"
    DEFEAT = "defeat"
    ABORTED = "aborted"


class EndgameRunnerState(StrEnum):
    """Internal state machine states for EndgameRunner."""

    IDLE = "IDLE"
    STEP_A_INIT = "STEP_A_INIT"
    STEP_B_FORMATION = "STEP_B_FORMATION"
    STEP_C_START = "STEP_C_START"
    STEP_C_OBSERVE = "STEP_C_OBSERVE"
    STEP_D_OUTCOME = "STEP_D_OUTCOME"
    COMPLETED = "COMPLETED"
    MAX_ATTEMPTS_REACHED = "MAX_ATTEMPTS_REACHED"
    STOPPED = "STOPPED"


@dataclass(slots=True)
class EndgameResult:
    """Summary result of an autonomous EndgameRunner session."""

    success: bool
    attempts: int
    winning_team: list[DokkanCard] = field(default_factory=list[DokkanCard])
    stage: BossStage | None = None
    decisions: list[PostDefeatDecision] = field(default_factory=list[PostDefeatDecision])
    failure_reports: list[FailureReport] = field(default_factory=list[FailureReport])
    message: str = ""
    cleared_batches: int = 0
    total_batches: int = 0
    cleared_missions: int = 0

    def to_dict(self) -> dict[str, Any]:
        return {
            "success": self.success,
            "attempts": self.attempts,
            "winning_team_ids": [c.id for c in self.winning_team],
            "stage_id": self.stage.stage_id if self.stage else None,
            "stage_name": self.stage.stage_name if self.stage else "",
            "decisions": [d.to_dict() for d in self.decisions],
            "failure_reports": [r.to_dict() for r in self.failure_reports],
            "message": self.message,
            "cleared_batches": self.cleared_batches,
            "total_batches": self.total_batches,
            "cleared_missions": self.cleared_missions,
        }


# Type signature for optional injected battle simulator (used in unit/integration testing)
BattleSimulatorFn = Callable[
    [int, list[DokkanCard], BossStage],
    tuple[str, TurnSnapshot | None, list[CombatFrame] | None],
]


class EndgameRunner:
    """Coordinates autonomous trial-and-error gameplay for Red Zone / Blue Zone events."""

    def __init__(
        self,
        adb: ADBProtocol | None = None,
        vision: VisionProtocol | None = None,
        detector: StateDetector | None = None,
        dokkandb: DokkanDBClient | None = None,
        team_builder: TeamBuilder | None = None,
        memory: EndgameMemoryProtocol | None = None,
        stage_loader: StageLoaderFn | None = None,
        box_syncer: BoxSyncerProtocol | None = None,
        box_data_loader: BoxDataLoaderFn | None = None,
        telemetry_tracker: CombatTelemetryTracker | None = None,
        user_box_path: str | Path | None = None,
        memory_path: str | Path | None = None,
        boss_stage: BossStage | None = None,
        max_attempts: int = 5,
        dry_run: bool = False,
        force_solve: bool = False,
        mission_batch: Any | None = None,
        battle_simulator: BattleSimulatorFn | None = None,
        enable_telemetry: bool = False,
        on_status: Callable[[str], None] | None = None,
        on_run_complete: Callable[[int, int], None] | None = None,
        mission_batches: list[MissionBatch] | None = None,
        auto_bundle_missions: bool = False,
        target_event: dict[str, Any] | None = None,
        stage_num: int | None = None,
        preferred_difficulty: str | None = None,
        difficulty: int | None = None,
        config: dict[str, Any] | None = None,
    ) -> None:
        self.adb = adb
        self.vision = vision
        self.detector = detector
        self.dokkandb = dokkandb or DokkanDBClient()
        self.last_recommendation: Any | None = None
        self.solver = DokkanConstraintSolver()
        self.team_builder = team_builder or TeamBuilder(
            dokkandb=self.dokkandb,
            solver=self.solver,
        )

        self.enable_telemetry = enable_telemetry

        from dokkan_scouter.core.system_tools import AppPaths

        self.memory_path = Path(memory_path or AppPaths.get_ai_memory_path())
        self.user_box_path = Path(user_box_path or AppPaths.get_user_box_path())
        self.memory: EndgameMemoryProtocol | None = memory
        self.stage_loader: StageLoaderFn | None = stage_loader
        self.box_syncer: BoxSyncerProtocol | None = box_syncer
        self.box_data_loader: BoxDataLoaderFn | None = box_data_loader
        self.telemetry_tracker = telemetry_tracker or CombatTelemetryTracker(
            ring_buffer=CombatRingBuffer(capacity=4 if enable_telemetry else 1),
            episodic_memory=self.memory,
            debug_telemetry=enable_telemetry,
        )

        self.boss_stage = boss_stage
        self.max_attempts = max(1, max_attempts)
        self.dry_run = dry_run
        self.force_solve = force_solve
        self.mission_batch = mission_batch
        self.mission_batches = list(mission_batches) if mission_batches else None
        self.auto_bundle_missions = auto_bundle_missions
        self.target_event: dict[str, Any] = dict(target_event) if target_event else {}
        self.stage_num = stage_num
        self.preferred_difficulty = preferred_difficulty.lower() if preferred_difficulty else None
        self.difficulty = difficulty
        self.config: dict[str, Any] = dict(config) if config else {}
        self.battle_simulator = battle_simulator
        self.on_status = on_status
        self.on_run_complete = on_run_complete

        # Runtime session state
        self.current_state = EndgameRunnerState.IDLE
        self.current_attempt = 0
        self.missions: list[ChallengeMission] = []
        self.batches: list[MissionBatch] = list(mission_batches) if mission_batches else []
        self.current_batch_idx = 0
        self.total_cleared_missions = 0
        self.user_box: list[DokkanCard] = []
        self.current_team: list[DokkanCard] = []
        self.equipped_team_ids: list[int] = []
        self.decisions_history: list[PostDefeatDecision] = []
        self.failure_reports_history: list[FailureReport] = []
        self.pending_target_slot: int | None = None
        self._target_banner_img: Any | None = None
        self.banner_selected = False
        self._task_helper: BaseTask | None = None
        self._stop_event = threading.Event()
        self._pause_event = threading.Event()
        self._pause_event.set()
        self._stopped = False

    @property
    def target_banner_img(self) -> Any | None:
        return self._target_banner_img

    @target_banner_img.setter
    def target_banner_img(self, value: Any | None) -> None:
        self._target_banner_img = value

    def log(self, message: str) -> None:
        """Emits message to logger and status callback."""
        logger.info(message)
        if self.on_status:
            with contextlib.suppress(Exception):
                self.on_status(message)

    def stop(self) -> None:
        """Signals graceful termination of the loop."""
        self._stopped = True
        self._stop_event.set()
        self._pause_event.set()
        if self._task_helper is not None:
            self._task_helper.stop()
        self.current_state = EndgameRunnerState.STOPPED

    def pause(self) -> None:
        """Pauses autonomous loop execution."""
        self._pause_event.clear()
        if self._task_helper is not None:
            self._task_helper.pause()

    def resume(self) -> None:
        """Resumes paused autonomous loop execution."""
        self._pause_event.set()
        if self._task_helper is not None:
            self._task_helper.resume()

    def is_stopped(self) -> bool:
        return self._stopped or self._stop_event.is_set()

    def wait_check(self, seconds: float) -> None:
        """Waits for specified duration while honoring stop and pause events."""
        start = time.time()
        while time.time() - start < seconds:
            if self.is_stopped():
                return
            self._pause_event.wait()
            time.sleep(0.1)

    def load_and_bundle_missions(self, stage: BossStage | None = None) -> list[MissionBatch]:
        """Loads all missions for the target event from DokkanDB and bundles them for the stage."""
        self.missions, self.batches = _policy.fetch_and_bundle_missions(
            dokkandb=self.dokkandb,
            target_event=self.target_event,
            target_stage=stage or self.boss_stage,
            stage_num=self.stage_num,
        )
        return self.batches

    # =========================================================================
    # STEP A: LOAD INVENTORY, MEMORY, & SYNTHESIZE INITIAL TEAM
    # =========================================================================

    def load_user_box(self) -> list[DokkanCard]:
        """Loads cards from schema v3 user_box.json."""
        self.user_box = _policy.load_user_box_cards(
            user_box_path=self.user_box_path,
            dokkandb=self.dokkandb,
            log=self.log,
            box_syncer=self.box_syncer,
            box_data_loader=self.box_data_loader,
        )
        return self.user_box

    def step_a_initialize(self, stage: BossStage) -> list[DokkanCard]:
        """Loads box & memory, then generates optimal initial team."""
        self.current_state = EndgameRunnerState.STEP_A_INIT
        self.log(f"[Step A] Initializing Endgame Session for: {stage.stage_name}")

        self.load_user_box()
        if self.memory is not None:
            self.memory.load()

        if len(self.user_box) < 6:
            raise ValueError(
                f"Cannot build team: Candidate pool requires >= 6 cards, found {len(self.user_box)}"
            )

        # Check if memory already has a recorded winning team for this stage
        # When dry_run, force_solve or mission constraints are active, ignore cached winning teams
        has_mission_restrictions = _policy.has_mission_restrictions(self.mission_batch)
        winning_ids = (
            None
            if (self.dry_run or self.force_solve or has_mission_restrictions or self.memory is None)
            else self.memory.get_winning_team(stage.stage_id)
        )
        cached_team = _policy.resolve_cached_winning_team(self.user_box, winning_ids)
        if cached_team is not None:
            self.current_team = cached_team
            self.log(
                f"[Step A] Loaded previously successful Winning Team ({[c.name for c in self.current_team]})."
            )
            return self.current_team

        # Synthesize optimal initial team using TeamBuilder & Constraint Solver
        self.last_recommendation, self.current_team = _policy.synthesize_initial_team(
            team_builder=self.team_builder,
            user_box=self.user_box,
            stage=stage,
            mission_batch=self.mission_batch,
            has_restrictions=has_mission_restrictions,
            log=self.log,
        )
        return self.current_team

    # =========================================================================
    # STEP B: IN-GAME TEAM FORMATION
    # =========================================================================

    def step_b_apply_formation_if_needed(self, target_slot: int | None = None) -> bool:
        """Applies current_team in-game via team_formation.py if different from equipped."""
        self.current_state = EndgameRunnerState.STEP_B_FORMATION
        current_ids = [c.id for c in self.current_team]

        if current_ids == self.equipped_team_ids:
            self.log(
                f"[Step B] Team already equipped in-game ({len(current_ids)} cards). Skipping formation."
            )
            return True

        self.log(
            f"[Step B] Team modified ({[c.name for c in self.current_team]}). Applying team formation in-game (target_slot={target_slot})..."
        )
        ok = apply_team_in_game(
            adb=self.adb,
            vision=self.vision,
            detector=self.detector,
            team_cards=self.current_team,
            user_box_path=str(self.user_box_path),
            dry_run=self.dry_run,
            target_slot=target_slot,
            previous_team_ids=self.equipped_team_ids,
        )
        if ok:
            self.equipped_team_ids = list(current_ids)
            self.log("[Step B] Team formation confirmed successfully.")
        else:
            self.log("[Step B] Team formation returned False; proceeding with caution.")
        return ok

    # =========================================================================
    # STEP C: FRIEND SELECTION, AUTO-BATTLE ON, & OBSERVATION TELEMETRY LOOP
    # =========================================================================

    def step_c_start_and_observe(
        self,
        attempt_num: int,
        stage: BossStage,
    ) -> tuple[EndgameStageOutcome, TurnSnapshot | None, list[CombatFrame]]:
        """Coordinates Friend Leader selection, Auto-Battle check, and telemetry observation."""
        self.current_state = EndgameRunnerState.STEP_C_START
        self.log(
            f"\n--- [Attempt {attempt_num}/{self.max_attempts}] Starting Battle against {stage.stage_name} ---"
        )

        # 1. Custom / Injected Battle Simulator (used in testing & mock scenarios)
        if self.battle_simulator:
            self.log("[Step C] Invoking Battle Simulator...")
            outcome_str, snapshot, frames = self.battle_simulator(
                attempt_num, self.current_team, stage
            )
            outcome = (
                EndgameStageOutcome.VICTORY
                if outcome_str == "victory"
                else EndgameStageOutcome.DEFEAT
            )
            recorded_frames = _policy.record_simulator_telemetry(
                self.telemetry_tracker, snapshot, frames
            )
            return outcome, snapshot, recorded_frames

        # 2. Dry-Run / Simulated Hardware Mode (when ADB is not connected)
        is_connected = False
        if self.adb:
            try:
                is_connected = bool(self.adb.is_connected())
            except Exception:
                is_connected = False

        if self.dry_run or not is_connected or not self.vision or not self.detector:
            snap = _policy.simulate_dry_run_attempt(
                self.telemetry_tracker,
                stage,
                self.current_team,
                attempt_num,
                self.log,
            )
            return EndgameStageOutcome.VICTORY, snap, []

        # 3. Live Hardware Execution Loop via ADB & Vision
        return self._run_live_combat_loop(attempt_num, stage)

    def get_task_helper(self) -> BaseTask:
        if self.adb is None or self.vision is None:
            raise RuntimeError("Live combat loop requires initialized ADB and Vision.")
        if self._task_helper is None:
            from dokkan_scouter.automation.tasks.base_task import BaseTask

            self._task_helper = BaseTask(
                adb=self.adb,
                vision=self.vision,
                config=self.config,
                on_status=self.on_status,
            )
        return self._task_helper

    def _get_task_helper(self) -> BaseTask:
        return self.get_task_helper()

    def _ensure_banner_template(self, target_event: dict[str, Any]) -> None:
        _nav.ensure_banner_template(self, target_event)

    def navigate_to_challenge_banner(self, w: int, h: int) -> bool:
        """Searches for the target Challenge banner in the Challenge tab by scanning and scrolling."""
        return _nav.navigate_to_challenge_banner(self, w, h)

    def _resolve_preferred_difficulty_key(self) -> str:
        """Resolves normalized template suffix (e.g. 'super3', 'z_hard', 'hard')."""
        return _nav.resolve_preferred_difficulty_key(self)

    def select_difficulty_on_stage_select(
        self, screen: Any, w: int, h: int, meta: dict[str, Any]
    ) -> None:
        """Selects the requested difficulty template (or highest fallback) on STAGE_SELECT."""
        _nav.select_difficulty_on_stage_select(self, screen, w, h, meta)

    def _handle_smart_battle_turn(
        self,
        screen_w: int,
        screen_h: int,
        screen: Any,
        turn_num: int,
        team_rec: TeamRecommendation | None,
        batch: MissionBatch,
        attempt_num: int = 1,
    ) -> None:
        """Executes tactical turn logic: rotation positioning, item check, and ki collection."""
        _nav.handle_smart_battle_turn(
            self,
            screen_w,
            screen_h,
            screen,
            turn_num,
            team_rec,
            batch,
            attempt_num=attempt_num,
        )

    def run_stage_attempt(
        self,
        batch: MissionBatch,
        team_rec: TeamRecommendation | None,
        attempt_num: int = 1,
    ) -> bool:
        """Executes one live run of the stage: entering, playing battle, handling defeat/victory."""
        return _nav.run_stage_attempt(self, batch, team_rec, attempt_num=attempt_num)

    def _build_live_team_recommendation(self) -> TeamRecommendation | None:
        return _policy.build_live_team_recommendation(self.current_team, self.last_recommendation)

    def _run_live_combat_loop(
        self,
        attempt_num: int,
        stage: BossStage,
    ) -> tuple[EndgameStageOutcome, TurnSnapshot | None, list[CombatFrame]]:
        """Executes the live combat attempt directly via ADB, Vision, and Challenge navigation."""
        if self.adb is None or self.vision is None:
            raise RuntimeError("Live combat loop requires initialized ADB and Vision.")
        if self.detector is None:
            self.detector = StateDetector(self.vision)

        if not self.target_event:
            self.target_event = {
                "id": stage.event_id,
                "name": stage.event_name or "Endgame Challenge",
            }
        self._ensure_banner_template(self.target_event)

        batch = self.mission_batch or MissionBatch(missions=[])
        team_rec = self._build_live_team_recommendation()

        self.current_state = EndgameRunnerState.STEP_C_OBSERVE
        success = self.run_stage_attempt(batch, team_rec, attempt_num=attempt_num)
        snapshot = _policy.record_stage_snapshot(
            self.telemetry_tracker,
            stage,
            self.current_team,
            turn_number=1,
            success=success,
        )
        outcome = EndgameStageOutcome.VICTORY if success else EndgameStageOutcome.DEFEAT
        return outcome, snapshot, self.telemetry_tracker.ring_buffer.get_pre_ko_frames()

    # =========================================================================
    # STEP D: OUTCOME EVALUATION & ADAPTIVE DECISION TREE
    # =========================================================================

    def step_d_handle_outcome(
        self,
        outcome: EndgameStageOutcome,
        stage: BossStage,
    ) -> bool:
        """Processes victory or defeat. Returns True if stage is cleared and loop should end."""
        self.current_state = EndgameRunnerState.STEP_D_OUTCOME

        if outcome == EndgameStageOutcome.VICTORY:
            _policy.record_victory_and_log(
                self.telemetry_tracker,
                stage,
                self.current_team,
                dry_run=self.dry_run,
                enable_telemetry=self.enable_telemetry,
                log=self.log,
            )
            return True

        if outcome == EndgameStageOutcome.DEFEAT:
            self.log("\n💀 [Step D] Defeat detected. Evaluating Episodic Decision Tree...")
            report, decision, adaptation = _policy.evaluate_defeat_and_adapt(
                telemetry_tracker=self.telemetry_tracker,
                stage=stage,
                current_team=self.current_team,
                user_box=self.user_box,
                solver=self.solver,
            )
            self.failure_reports_history.append(report)
            self.decisions_history.append(decision)
            self.log(
                f"[Step D] Failure Classification: {report.classification} | Reason: {report.reason}"
            )
            self.log(f"[Step D] Decision Tree Action: {decision.action} -> {decision.reason}")

            self.pending_target_slot = adaptation.pending_target_slot
            if adaptation.updated_team is not None:
                self.current_team = adaptation.updated_team
            if adaptation.log_message:
                self.log(adaptation.log_message)
            return False

        # Aborted or stopped
        return False

    # =========================================================================
    # MAIN COORDINATION LOOP
    # =========================================================================

    def _run_batch_attempts(self, target_stage: BossStage) -> bool:
        """Executes Step A -> (Step B -> Step C -> Step D)* for the active mission_batch."""
        self.step_a_initialize(target_stage)
        stage_cleared = False
        batch_attempt = 0

        while not stage_cleared and batch_attempt < self.max_attempts:
            if self.is_stopped():
                self.log("[EndgameRunner] Execution stopped by user.")
                break

            batch_attempt += 1
            self.current_attempt += 1

            # Step B: Apply formation in-game if team changed
            self.step_b_apply_formation_if_needed(target_slot=self.pending_target_slot)
            self.pending_target_slot = None

            # Step C: Select Friend Leader, start, ensure auto-battle, run telemetry
            outcome, _snap, _frames = self.step_c_start_and_observe(
                attempt_num=batch_attempt,
                stage=target_stage,
            )

            if self.on_run_complete:
                with contextlib.suppress(Exception):
                    self.on_run_complete(self.current_attempt, self.max_attempts)

            # Step D: Outcome handling & adaptive decision tree
            stage_cleared = self.step_d_handle_outcome(outcome, target_stage)

        return stage_cleared

    def run(self, stage_or_id: BossStage | int | str | None = None) -> EndgameResult:
        """Main autonomous execution loop running Trial & Error across mission batches."""
        target_stage = _policy.resolve_target_stage(
            stage_or_id,
            self.boss_stage,
            stage_loader=self.stage_loader,
        )

        self.boss_stage = target_stage
        if self.is_stopped():
            msg = "Execution stopped by user."
            self.log(f"[EndgameRunner] {msg}")
            return EndgameResult(
                success=False,
                attempts=0,
                winning_team=[],
                stage=target_stage,
                message=msg,
            )

        self.current_attempt = 0
        self.total_cleared_missions = 0
        self.decisions_history.clear()
        self.failure_reports_history.clear()

        batches_to_run = _policy.resolve_mission_batches(
            self.mission_batches,
            self.mission_batch,
            auto_bundle_missions=self.auto_bundle_missions,
            load_bundled=lambda: self.load_and_bundle_missions(target_stage),
        )

        total_batches = len(batches_to_run)
        self.log(
            f"=== Launching Endgame Autonomous Runner: {target_stage.stage_name} "
            f"(Batches: {total_batches}, Max Attempts: {self.max_attempts}) ==="
        )

        cleared_batches = 0
        last_winning_team: list[DokkanCard] = []

        for b_idx, batch in enumerate(batches_to_run, 1):
            if self.is_stopped():
                break

            self.current_batch_idx = b_idx
            self.mission_batch = batch
            self.pending_target_slot = None

            if batch is not None and (total_batches > 1 or batch.missions):
                self.log(f"\n=== [BATCH {b_idx}/{total_batches}] Target: {batch.summary} ===")
                for m in batch.missions:
                    self.log(f"  * Mission {m.id}: {m.name}")

            batch_cleared = self._run_batch_attempts(target_stage)
            if batch_cleared:
                cleared_batches += 1
                last_winning_team = list(self.current_team)
                self.total_cleared_missions += _policy.mark_batch_cleared(
                    batch, b_idx, total_batches, self.log
                )

        all_cleared = cleared_batches == total_batches and not self.is_stopped()
        msg = _policy.build_final_result_message(
            all_cleared=all_cleared,
            stage_name=target_stage.stage_name,
            cleared_batches=cleared_batches,
            total_batches=total_batches,
            cleared_missions=self.total_cleared_missions,
            attempts=self.current_attempt,
        )
        if all_cleared:
            self.current_state = EndgameRunnerState.COMPLETED
            self.log(f"\n🏆 SUCCESS: {msg}")
        else:
            if not self.is_stopped():
                self.current_state = EndgameRunnerState.MAX_ATTEMPTS_REACHED
            self.log(f"\n❌ LIMIT REACHED: {msg}")
        return EndgameResult(
            success=all_cleared,
            attempts=self.current_attempt,
            winning_team=(last_winning_team or self.current_team)
            if all_cleared
            else last_winning_team,
            stage=target_stage,
            decisions=self.decisions_history,
            failure_reports=self.failure_reports_history,
            message=msg,
            cleared_batches=cleared_batches,
            total_batches=total_batches,
            cleared_missions=self.total_cleared_missions,
        )


__all__ = [
    "BattleSimulatorFn",
    "EndgameMemoryProtocol",
    "EndgameResult",
    "EndgameRunner",
    "EndgameRunnerState",
    "EndgameStageOutcome",
    "apply_team_in_game",
]
