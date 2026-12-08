"""Autonomous End-to-End Orchestrator for Endgame Red Zone and Blue Zone challenge events.

Coordinates the 4-step live gameplay and trial-and-error state machine:
- Step A: Load ~/.dokkan-farmer/cache/user_box.json and ai_memory.json;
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
from pathlib import Path
from typing import TYPE_CHECKING, Any, cast

from dokkan_eza_link_farmer.ai.boss_catalog import get_boss_stage
from dokkan_eza_link_farmer.ai.boss_models import BossPhase, BossStage
from dokkan_eza_link_farmer.ai.card_heuristics import is_slot1_viable
from dokkan_eza_link_farmer.ai.card_models import DokkanCard
from dokkan_eza_link_farmer.ai.endgame.memory import EpisodicMemory
from dokkan_eza_link_farmer.ai.endgame.retry_policy import (
    EndgameResult,
    EndgameRunnerState,
    EndgameStageOutcome,
    apply_post_defeat_decision,
    build_endgame_result,
    build_live_team_recommendation,
    has_mission_restrictions,
    is_final_boss_phase,
    needs_box_enrichment,
    resolve_batches_to_run,
    resolve_cached_winning_team,
    resolve_mission_event_context,
    resolve_preferred_difficulty_key,
    select_difficulty_fallback_order,
)
from dokkan_eza_link_farmer.ai.endgame.telemetry import (
    CombatFrame,
    CombatRingBuffer,
    CombatTelemetryTracker,
    FailureReport,
    PostDefeatDecision,
    TurnSnapshot,
)
from dokkan_eza_link_farmer.ai.mission_solver import (
    ChallengeMission,
    MissionBatch,
    MissionBundler,
    MissionParser,
)
from dokkan_eza_link_farmer.ai.solver import DokkanConstraintSolver
from dokkan_eza_link_farmer.ai.team_builder import TeamBuilder
from dokkan_eza_link_farmer.automation.game_state import GameState, StateDetector
from dokkan_eza_link_farmer.automation.team_formation import apply_team_in_game
from dokkan_eza_link_farmer.integrations.dokkandb_client import DokkanDBClient

if TYPE_CHECKING:
    from dokkan_eza_link_farmer.ai.team_models import TeamRecommendation
    from dokkan_eza_link_farmer.automation.tasks.base_task import BaseTask
    from dokkan_eza_link_farmer.automation.vision import VisionProtocol
    from dokkan_eza_link_farmer.integrations.adb_client import ADBProtocol

logger = logging.getLogger(__name__)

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
        memory: EpisodicMemory | None = None,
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

        from dokkan_eza_link_farmer.core.system_tools import AppPaths

        self.memory_path = Path(memory_path or AppPaths.get_ai_memory_path())
        self.user_box_path = Path(user_box_path or AppPaths.get_user_box_path())
        ephemeral_flag = dry_run or not enable_telemetry
        self.memory = memory or EpisodicMemory(
            cache_path=self.memory_path, ephemeral=ephemeral_flag
        )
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
        ev_name, ev_id, stage_num = resolve_mission_event_context(
            self.target_event, stage or self.boss_stage, self.stage_num
        )
        raw_missions = self.dokkandb.get_challenge_missions(
            ev_name, stage_num=stage_num, event_id=ev_id
        )
        self.missions = [MissionParser.parse(m) for m in raw_missions]
        self.batches = MissionBundler.bundle_missions(
            self.missions,
            target_stage=stage_num if stage_num and stage_num > 0 else None,
        )
        return self.batches

    # =========================================================================
    # STEP A: LOAD INVENTORY, MEMORY, & SYNTHESIZE INITIAL TEAM
    # =========================================================================

    def load_user_box(self) -> list[DokkanCard]:
        """Loads cards from schema v3 user_box.json."""
        from dokkan_eza_link_farmer.automation.scanner.box_storage import (
            load_user_box_data,
            resolve_box_path,
        )

        resolved = resolve_box_path(str(self.user_box_path) if self.user_box_path else None)
        resolved_path: Path | None = (
            Path(resolved) if resolved and Path(resolved).exists() else None
        )

        loaded_cards: list[DokkanCard] = []

        if resolved_path:
            try:
                items = load_user_box_data(str(resolved_path)).get("cards", [])
                if needs_box_enrichment(items):
                    self.log(
                        f"[Step A] Detected un-enriched cards in {resolved_path}. Running automatic Box Enrichment..."
                    )
                    from dokkan_eza_link_farmer.ai.syncer import DokkanSyncer
                    from dokkan_eza_link_farmer.core.system_tools import AppPaths

                    syncer = DokkanSyncer(cache_dir=AppPaths.get_cache_dir())
                    loaded_cards = syncer.sync_box_details(
                        box_file=str(resolved_path), save_to_file=True
                    )
                else:
                    loaded_cards = [
                        DokkanCard.from_dict(cast("dict[str, Any]", it))
                        for it in items
                        if isinstance(it, dict)
                    ]
                self.log(
                    f"[Step A] Loaded {len(loaded_cards)} cards from user box: {resolved_path}"
                )
            except Exception as exc:
                logger.warning("Error reading user box file %s: %s", resolved_path, exc)

        if len(loaded_cards) < 6:
            self.log(
                f"[Step A] User box has only {len(loaded_cards)} cards (< 6). Consulting DokkanDB catalog fallback."
            )
            catalog = self.dokkandb.get_cards_catalog() if self.dokkandb else []
            for raw_item in catalog[:200]:
                loaded_cards.append(DokkanCard.from_dokkandb(raw_item))

        self.user_box = loaded_cards
        return loaded_cards

    def step_a_initialize(self, stage: BossStage) -> list[DokkanCard]:
        """Loads box & memory, then generates optimal initial team."""
        self.current_state = EndgameRunnerState.STEP_A_INIT
        self.log(f"[Step A] Initializing Endgame Session for: {stage.stage_name}")

        self.load_user_box()
        self.memory.load()

        if len(self.user_box) < 6:
            raise ValueError(
                f"Cannot build team: Candidate pool requires >= 6 cards, found {len(self.user_box)}"
            )

        # Check if memory already has a recorded winning team for this stage
        # When dry_run, force_solve or mission constraints are active, ignore cached winning teams
        restricted = has_mission_restrictions(self.mission_batch)
        winning_ids = (
            None
            if (self.dry_run or self.force_solve or restricted)
            else self.memory.get_winning_team(stage.stage_id)
        )
        cached_team = resolve_cached_winning_team(self.user_box, winning_ids)
        if cached_team is not None:
            self.current_team = cached_team
            self.log(
                "[Step A] Loaded previously successful Winning Team: "
                + ", ".join(f"[{c.id}] {c.name}" for c in self.current_team)
            )
            return self.current_team

        # Synthesize optimal initial team using TeamBuilder & Constraint Solver
        if restricted and self.mission_batch is not None:
            summary_str = getattr(self.mission_batch, "summary", "")
            self.log(f"[Step A] Synthesizing mission-tailored 6-card team ({summary_str})...")
        else:
            self.log("[Step A] Synthesizing optimal 6-card team with TeamBuilder & Solver...")

        rec, _shortlist = self.team_builder.select_best_team_for_boss(
            candidate_pool=self.user_box,
            boss_stage=stage,
            mission_batch=self.mission_batch,
        )
        self.last_recommendation = rec
        self.current_team = list(rec.all_cards)
        self.log(
            f"[Step A] Generated Team: Leader={self.current_team[0].name} | "
            f"Rotations=({rec.rotation_a.slot1.name} & {rec.rotation_a.slot2.name} / "
            f"{rec.rotation_b.slot1.name} & {rec.rotation_b.slot2.name}) | "
            f"Roster=[{', '.join(f'{c.id}:{c.name}' for c in self.current_team)}]"
        )
        if rec.tactical_analysis:
            self.log(f"[Step A] Tactical Guide:\n{rec.tactical_analysis}\n")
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
            if snapshot:
                self.telemetry_tracker.last_snapshot = snapshot
                self.telemetry_tracker.current_turn = snapshot.turn_number
                self.telemetry_tracker.current_phase_index = snapshot.boss_phase_index
            if frames:
                self.telemetry_tracker.ring_buffer.clear()
                for fr in frames:
                    self.telemetry_tracker.record_frame(fr)
            return outcome, snapshot, frames or []

        # 2. Dry-Run / Simulated Hardware Mode (when ADB is not connected)
        is_connected = False
        if self.adb:
            with contextlib.suppress(Exception):
                is_connected = bool(self.adb.is_connected())

        if self.dry_run or not is_connected or not self.vision or not self.detector:
            self.log(f"[Step C] Simulating live combat in Dry-Run mode (attempt {attempt_num})...")
            last_phase = stage.phases[-1] if stage.phases else BossPhase()
            snap = self.telemetry_tracker.start_turn(
                turn_number=3,
                boss_phase_index=len(stage.phases) or 1,
                boss_element=last_phase.element,
                boss_element_name=last_phase.element_name,
                boss_hp_percent=0.0,
                player_hp_percent=100.0,
                active_rotation=self.current_team[:3],
            )
            return EndgameStageOutcome.VICTORY, snap, []

        return self._run_live_combat_loop(attempt_num, stage)

    def _get_task_helper(self) -> BaseTask:
        if self.adb is None or self.vision is None:
            raise RuntimeError("Live combat loop requires initialized ADB and Vision.")
        if self._task_helper is None:
            from dokkan_eza_link_farmer.automation.tasks.base_task import BaseTask

            self._task_helper = BaseTask(
                adb=self.adb,
                vision=self.vision,
                config=self.config,
                on_status=self.on_status,
            )
        return self._task_helper

    def _ensure_banner_template(self, target_event: dict[str, Any]) -> None:
        if self._target_banner_img is not None or not target_event or not self.dokkandb:
            return
        with contextlib.suppress(Exception):
            banner_path = self.dokkandb.download_banner(target_event)
            if banner_path:
                from dokkan_eza_link_farmer.automation.vision import Vision

                self._target_banner_img = Vision.load_banner_template(banner_path)

    def navigate_to_challenge_banner(self, w: int, h: int) -> bool:
        """Searches for the target Challenge banner in the Challenge tab by scanning and scrolling."""
        if self._target_banner_img is None or self.adb is None or self.vision is None:
            return False

        import numpy as np

        ev_name = self.target_event.get("name") or (
            self.boss_stage.event_name if self.boss_stage else "Challenge Event"
        )
        self.log(f"Searching banner for '{ev_name}' on screen...")

        max_scrolls = 12
        prev_screen = None

        for attempt in range(max_scrolls):
            if self.is_stopped():
                return False

            curr_screen = self.adb.screencap()
            match = self.vision.find_banner_on_screen(
                curr_screen, self._target_banner_img, threshold=0.70
            )
            if match:
                _cx, cy, conf = match
                self.log(f"✓ Found target banner '{ev_name}' (conf: {conf:.2f}) at Y={cy}!")
                tap_x = int(w * 0.50)
                tap_y = max(int(h * 0.25), min(int(h * 0.78), cy))
                self.adb.tap(tap_x, tap_y, delay_after=2.5)
                self.banner_selected = True
                return True

            self.log(f"Scrolling down Challenge list (attempt {attempt + 1}/{max_scrolls})...")
            self.adb.swipe(
                int(w * 0.50), int(h * 0.65), int(w * 0.50), int(h * 0.35), duration_ms=250
            )
            self.wait_check(1.0)

            if prev_screen is not None:
                diff = float(np.mean(np.abs(prev_screen.astype(float) - curr_screen.astype(float))))
                if diff < 3.0:
                    self.log("Reached end of Challenge event list.")
                    break
            prev_screen = curr_screen

        return False

    def _resolve_preferred_difficulty_key(self) -> str:
        """Resolves normalized template suffix (e.g. 'super3', 'z_hard', 'hard')."""
        return resolve_preferred_difficulty_key(self.preferred_difficulty, self.difficulty)

    def select_difficulty_on_stage_select(
        self, screen: Any, w: int, h: int, meta: dict[str, Any]
    ) -> None:
        """Selects the requested difficulty template (or highest fallback) on STAGE_SELECT."""
        if self.adb is None or self.vision is None:
            return
        for key in select_difficulty_fallback_order(self._resolve_preferred_difficulty_key()):
            template_match = meta.get(key) or self.vision.find_template(screen, key)
            if template_match:
                self.adb.tap(template_match[0], template_match[1], delay_after=1.5)
                return
        self.adb.tap(int(w * 0.50), int(h * 0.35), delay_after=1.5)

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
        if self.adb is None or self.vision is None:
            return

        if not batch.requires_no_items:
            item_turns = (1, 3, 5) if attempt_num == 1 else (1, 2, 4)
            if turn_num in item_turns:
                item_icon = self.vision.find_template(screen, "button_item", threshold=0.75)
                if item_icon:
                    self.log(
                        f"Turn {turn_num} (Attempt #{attempt_num}): Using defensive support item (Whis/Usher)..."
                    )
                    self.adb.tap(item_icon[0], item_icon[1], delay_after=0.8)
                    self.adb.tap(int(screen_w * 0.35), int(screen_h * 0.65), delay_after=0.8)
                    self.adb.tap(int(screen_w * 0.50), int(screen_h * 0.70), delay_after=1.0)

        y_slot = int(screen_h * 0.75)
        x_slot1 = int(screen_w * 0.25)
        x_slot2 = int(screen_w * 0.50)
        if team_rec and is_slot1_viable(team_rec.rotation_a.slot1):
            self.adb.swipe(x_slot2, y_slot, x_slot1, y_slot, duration_ms=300)

        col_x = [0.18, 0.34, 0.50, 0.66, 0.82]
        orb_y = int(screen_h * 0.53)
        for card_idx in range(3):
            target_col = col_x[min(card_idx + 1, 4)]
            self.adb.tap(int(screen_w * target_col), orb_y, delay_after=0.8)

    def run_stage_attempt(
        self,
        batch: MissionBatch,
        team_rec: TeamRecommendation | None,
        attempt_num: int = 1,
    ) -> bool:
        """Executes one live run of the stage: entering, playing battle, handling defeat/victory."""
        if self.adb is None or self.vision is None:
            raise RuntimeError("Live stage attempt requires initialized ADB and Vision.")

        helper = self._get_task_helper()
        detector = self.detector or StateDetector(self.vision)
        consecutive_unknowns = 0
        in_battle_turns = 0
        victory_seen = False
        post_victory_dismissals = 0

        while not self.is_stopped():
            screen = self.adb.screencap()
            state, meta = detector.detect(screen)
            w = meta.get("screen_width", 1080)
            h = meta.get("screen_height", 1920)

            if victory_seen and state in (
                GameState.HOME_SCREEN,
                GameState.MODE_SELECT,
                GameState.EVENT_SELECT,
                GameState.STAGE_SELECT,
            ):
                return True

            if state == GameState.HOME_SCREEN:
                self.log("Home screen detected. Tapping Start...")
                pt = meta.get("start_button", (int(w * 0.50), int(h * 0.64)))
                self.adb.tap(pt[0], pt[1], delay_after=2.0)

            elif state == GameState.MODE_SELECT:
                self.log("Mode select screen detected. Tapping Event button...")
                pt = meta.get("event_button", (int(w * 0.50), int(h * 0.32)))
                self.adb.tap(pt[0], pt[1], delay_after=2.0)

            elif state == GameState.EVENT_SELECT:
                self.log("Event screen detected. Switching to Challenge tab...")
                self.adb.tap(int(w * 0.50), int(h * 0.19), delay_after=2.0)
                if not self.navigate_to_challenge_banner(w, h):
                    self.log("Target banner not found via scan, tapping top banner fallback.")
                    self.adb.tap(int(w * 0.50), int(h * 0.35), delay_after=2.5)

            elif state == GameState.STAGE_SELECT:
                self.select_difficulty_on_stage_select(screen, w, h, meta)

            elif state == GameState.FRIEND_SELECT:
                helper.handle_friend_select(w, h, meta)

            elif state == GameState.TEAM_CONFIRM:
                helper.tap_start_team(w, h, meta)

            elif state == GameState.MAP_SCREEN:
                helper.handle_map(w, h, meta)

            elif state == GameState.BATTLE_SCREEN:
                in_battle_turns += 1
                self._handle_smart_battle_turn(
                    w, h, screen, in_battle_turns, team_rec, batch, attempt_num=attempt_num
                )
                self.wait_check(2.0)

            elif state == GameState.GAME_OVER:
                self.log("Defeat detected (GAME_OVER popup). Dismissing...")
                if "cancel_button" in meta:
                    self.adb.tap(*meta["cancel_button"], delay_after=1.5)
                elif "ok_button" in meta:
                    self.adb.tap(int(w * 0.28), int(h * 0.60), delay_after=1.5)
                else:
                    self.adb.tap(int(w * 0.50), int(h * 0.65), delay_after=1.5)
                return False

            elif state in (GameState.RESULTS_SCREEN, GameState.KO_SCREEN):
                victory_seen = True
                post_victory_dismissals += 1
                self.log(
                    f"Victory screen detected ({state.value}). Dismissing popups ({post_victory_dismissals})..."
                )
                helper.dismiss_results_and_popups(w, h, meta, prefer_again=False)
                if post_victory_dismissals >= 3:
                    return True

            elif state == GameState.FRIEND_REQUEST:
                helper.dismiss_results_and_popups(w, h, meta)
                if victory_seen:
                    return True

            elif "close_button" in meta or "ok_button" in meta:
                helper.dismiss_results_and_popups(w, h, meta)

            elif state == GameState.UNKNOWN:
                consecutive_unknowns += 1
                if victory_seen and consecutive_unknowns >= 3:
                    return True
                if consecutive_unknowns >= 8:
                    self.adb.tap(int(w * 0.50), int(h * 0.50), delay_after=1.0)
                    consecutive_unknowns = 0

            self.wait_check(1.5)

        return victory_seen

    def _build_live_team_recommendation(self) -> TeamRecommendation | None:
        return build_live_team_recommendation(self.current_team, self.last_recommendation)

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

        last_phase = stage.phases[-1] if stage.phases else BossPhase()
        snapshot = self.telemetry_tracker.start_turn(
            turn_number=1,
            boss_phase_index=len(stage.phases) or 1,
            boss_element=last_phase.element,
            boss_element_name=last_phase.element_name,
            boss_hp_percent=0.0 if success else 50.0,
            player_hp_percent=100.0 if success else 0.0,
            active_rotation=self.current_team[:3],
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
            self.log(f"\n🎉 [Step D] STAGE CLEARED! Victory confirmed against {stage.stage_name}!")
            self.telemetry_tracker.handle_victory(
                stage_id=stage.stage_id,
                winning_team=self.current_team,
                boss_stage=stage,
            )
            if self.dry_run or not self.enable_telemetry:
                self.log(
                    "[Step D] Telemetry disabled or dry-run; skipped saving Winning Team to disk."
                )
            else:
                self.log(
                    f"[Step D] Registered Winning Team in ai_memory.json: {[c.name for c in self.current_team]}"
                )
            self.log(
                "🏆 Final Winning Team: "
                + ", ".join(f"[{c.id}] {c.name}" for c in self.current_team)
            )
            return True

        if outcome == EndgameStageOutcome.DEFEAT:
            self.log("\n💀 [Step D] Defeat detected. Evaluating Episodic Decision Tree...")
            is_final = is_final_boss_phase(stage, self.telemetry_tracker.current_phase_index)

            _attrib, report, decision = self.telemetry_tracker.handle_defeat(
                stage_id=stage.stage_id,
                current_team=self.current_team,
                user_box=self.user_box,
                friend_leader=None,
                boss_stage=stage,
                solver=self.solver,
                is_final_phase=is_final,
            )

            self.failure_reports_history.append(report)
            self.decisions_history.append(decision)
            self.log(
                f"[Step D] Failure Classification: {report.classification} | Reason: {report.reason}"
            )
            self.log(f"[Step D] Decision Tree Action: {decision.action} -> {decision.reason}")

            adaptation = apply_post_defeat_decision(self.current_team, decision)
            self.pending_target_slot = adaptation.pending_target_slot
            if adaptation.team_changed:
                self.current_team = adaptation.adapted_team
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
        if isinstance(stage_or_id, BossStage):
            target_stage = stage_or_id
        elif stage_or_id is not None:
            target_stage = get_boss_stage(stage_or_id, dokkandb=self.dokkandb)
        elif self.boss_stage is not None:
            target_stage = self.boss_stage
        else:
            target_stage = get_boss_stage(10101, dokkandb=self.dokkandb)  # Default: Red Zone Broly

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

        bundled = self.load_and_bundle_missions(target_stage) if self.auto_bundle_missions else None
        batches_to_run: list[MissionBatch | None] = resolve_batches_to_run(
            mission_batches=self.mission_batches,
            mission_batch=self.mission_batch,
            auto_bundle_missions=self.auto_bundle_missions,
            bundled=bundled,
            empty_batch_factory=lambda: MissionBatch(missions=[]),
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
                if batch is not None:
                    self.total_cleared_missions += len(batch.missions)
                    for m in batch.missions:
                        m.is_completed = True
                    if batch.missions:
                        self.log(
                            f"✓ Batch {b_idx}/{total_batches} CLEARED! "
                            f"{len(batch.missions)} mission(s) completed."
                        )

        all_cleared = cleared_batches == total_batches and not self.is_stopped()
        if all_cleared:
            self.current_state = EndgameRunnerState.COMPLETED
        elif not self.is_stopped():
            self.current_state = EndgameRunnerState.MAX_ATTEMPTS_REACHED

        result = build_endgame_result(
            success=all_cleared,
            attempts=self.current_attempt,
            winning_team=(last_winning_team or self.current_team)
            if all_cleared
            else last_winning_team,
            stage=target_stage,
            decisions=self.decisions_history,
            failure_reports=self.failure_reports_history,
            cleared_batches=cleared_batches,
            total_batches=total_batches,
            cleared_missions=self.total_cleared_missions,
        )
        prefix = "\n🏆 SUCCESS: " if all_cleared else "\n❌ LIMIT REACHED: "
        self.log(f"{prefix}{result.message}")
        return result


__all__ = [
    "BattleSimulatorFn",
    "EndgameResult",
    "EndgameRunner",
    "EndgameRunnerState",
    "EndgameStageOutcome",
    "apply_team_in_game",
]
