from __future__ import annotations

import contextlib
import copy
import logging
import os
import sys
import threading
from typing import TYPE_CHECKING, Any, Protocol, cast, runtime_checkable

import yaml

from dokkan_scouter.ai.solver.team_builder import TeamBuilder
from dokkan_scouter.automation.tasks.base_task import BaseTask
from dokkan_scouter.automation.tasks.box_scanner import BoxScannerTask
from dokkan_scouter.automation.tasks.eza_farm import EZAFarmTask
from dokkan_scouter.automation.tasks.link_level_farm import LinkLevelFarmTask
from dokkan_scouter.automation.tasks.stage_farm import StageFarmTask
from dokkan_scouter.automation.vision import Vision
from dokkan_scouter.automation.vision.game_state import GameState, StateDetector
from dokkan_scouter.core.i18n import set_language, t
from dokkan_scouter.core.system_tools import (
    ToolLocator,
    atomic_write_yaml,
    get_config_path,
    get_resource_path,
)
from dokkan_scouter.integrations.adb_client import ADBClient
from dokkan_scouter.integrations.dokkandb.client import DokkanDBClient

if TYPE_CHECKING:
    from collections.abc import Callable

    import numpy as np

logger = logging.getLogger(__name__)


def _deep_merge_dicts(base: dict[str, Any], override: dict[str, Any]) -> dict[str, Any]:
    """Recursively merges ``override`` onto a copy of ``base``."""
    merged: dict[str, Any] = copy.deepcopy(base)
    for key, value in override.items():
        if key in merged and isinstance(merged[key], dict) and isinstance(value, dict):
            merged[key] = _deep_merge_dicts(
                cast("dict[str, Any]", merged[key]),
                cast("dict[str, Any]", value),
            )
        else:
            merged[key] = copy.deepcopy(value)
    return merged


@runtime_checkable
class BotEngineProtocol(Protocol):
    """Structural protocol for BotEngine consumed by CLI, wizards, and test fakes."""

    config: dict[str, Any]
    adb: Any
    dokkandb: Any
    team_builder: Any

    def save_config(self) -> None: ...

    def register_log_callback(self, cb: Callable[[str], None]) -> None: ...

    def register_run_callback(self, cb: Callable[[int, int], None]) -> None: ...

    def connect(self, serial: str | None = None) -> str: ...

    def list_devices(self) -> list[dict[str, Any]]: ...

    def diagnose_environment(self) -> dict[str, Any]: ...

    def start_scrcpy(self) -> bool: ...

    def stop_scrcpy(self) -> None: ...

    def get_screenshot(self) -> np.ndarray: ...

    def save_screenshot_to_file(self, output_path: str) -> str: ...

    def inspect_current_state(self) -> GameState: ...

    def is_task_running(self) -> bool: ...

    def get_status_summary(self) -> dict[str, Any]: ...

    def start_eza_farm(
        self, target_level: int = 999, target_eza: dict[str, Any] | None = None
    ) -> bool: ...

    def start_link_level_farm(
        self,
        runs: int | None = None,
        target_event: dict[str, Any] | None = None,
        use_boost: bool | None = None,
        use_meat: bool | None = None,
        filter_ur: bool = False,
        filter_lr: bool = False,
        target_stage: str | None = None,
        stage_name: str | None = None,
    ) -> bool: ...

    def start_stage_farm(
        self,
        runs: int | None = None,
        use_boost: bool | None = None,
        use_meat: bool | None = None,
        preferred_difficulty: str | None = None,
    ) -> bool: ...

    def start_box_scanner(
        self,
        output_file: str | None = None,
        max_cards_to_scan: int | None = None,
        log_file: str | None = None,
        fresh_scan: bool = False,
    ) -> bool: ...

    def start_ai_endgame(
        self,
        stage_identifier: int | str | Any = 10101,
        max_attempts: int | None = None,
        dry_run: bool = False,
        force_solve: bool = False,
        mission_batch: Any | None = None,
        enable_telemetry: bool = False,
        mission_batches: list[Any] | None = None,
        auto_bundle_missions: bool = False,
        target_event: dict[str, Any] | None = None,
        stage_num: int | None = None,
        preferred_difficulty: str | None = None,
        difficulty: int | None = None,
    ) -> bool: ...

    def run_ai_endgame_sync(
        self,
        stage_identifier: int | str | Any = 10101,
        max_attempts: int | None = None,
        dry_run: bool = False,
        force_solve: bool = False,
        mission_batch: Any | None = None,
        enable_telemetry: bool = False,
        mission_batches: list[Any] | None = None,
        auto_bundle_missions: bool = False,
        target_event: dict[str, Any] | None = None,
        stage_num: int | None = None,
        preferred_difficulty: str | None = None,
        difficulty: int | None = None,
    ) -> Any: ...

    def load_user_box(self, box_path: str | None = None) -> list[Any]: ...

    def load_catalog_pool(
        self,
        dokkandb: Any | None = None,
        category_ids: list[int] | set[int] | None = None,
        required_category_names: list[str] | None = None,
        excluded_ids: set[int] | None = None,
        max_unfiltered_candidates: int = 180,
        region: str = "glb",
        *,
        strict_category_filter: bool = True,
    ) -> list[Any]: ...

    def stop_task(self) -> None: ...

    def pause_task(self) -> None: ...

    def resume_task(self) -> None: ...


class EndgameRunnerTask(BaseTask):
    """Automation task wrapper executing an EndgameRunner instance in background."""

    def __init__(self, runner: Any, engine: BotEngine) -> None:
        super().__init__(engine.adb, engine.vision, engine.config, engine.emit_log, engine.emit_run)
        self.runner = runner
        self.runs_target = getattr(runner, "max_attempts", 0)

    def run(self) -> None:
        self.is_running = True
        try:
            self.runner.run()
        finally:
            self.runs_completed = getattr(self.runner, "current_attempt", self.runs_completed)
            self.is_running = False

    def stop(self) -> None:
        self.runner.stop()
        super().stop()

    def pause(self) -> None:
        if hasattr(self.runner, "pause"):
            self.runner.pause()
        super().pause()

    def resume(self) -> None:
        if hasattr(self.runner, "resume"):
            self.runner.resume()
        super().resume()


class BotEngine:
    """Central coordinator for Dokkan Battle automation."""

    def __init__(self, config_path: str = "config/settings.yaml") -> None:
        self.config_path = get_config_path(config_path)
        self.config = self.load_config()

        # Initialize UI language from configuration
        set_language(self.config.get("language", "en"))

        self.adb = ADBClient(
            serial=self.config.get("device", {}).get("serial") or None,
            adb_path=self.config.get("device", {}).get("adb_path", "adb"),
        )
        self.vision = Vision(
            template_dir=self.config.get("vision", {}).get("template_dir", "templates/glb"),
            default_threshold=self.config.get("vision", {}).get("confidence_threshold", 0.78),
        )
        self.detector = StateDetector(self.vision)
        self.dokkandb = DokkanDBClient()

        # Initialize deterministic TeamBuilder
        self.team_builder = TeamBuilder(dokkandb=self.dokkandb)

        self.current_task: BaseTask | None = None
        self._task_thread: threading.Thread | None = None

        self.log_callbacks: list[Callable[[str], None]] = []
        self.run_callbacks: list[Callable[[int, int], None]] = []

    def load_config(self) -> dict[str, Any]:
        """Loads configuration from YAML, deep-merging onto packaged defaults."""
        defaults: dict[str, Any] = {}
        default_path = get_resource_path("config/settings.yaml")
        if os.path.exists(default_path):
            try:
                with open(default_path, encoding="utf-8") as f:
                    loaded_defaults = yaml.safe_load(f)
                if isinstance(loaded_defaults, dict):
                    defaults = cast("dict[str, Any]", loaded_defaults)
            except (yaml.YAMLError, OSError) as exc:
                logger.warning("Failed to load default settings from %s: %s", default_path, exc)

        user_cfg: dict[str, Any] = {}
        if os.path.exists(self.config_path):
            try:
                with open(self.config_path, encoding="utf-8") as f:
                    loaded_user = yaml.safe_load(f)
                if isinstance(loaded_user, dict):
                    user_cfg = cast("dict[str, Any]", loaded_user)
                elif loaded_user is not None:
                    logger.warning(
                        "Invalid config format in %s (expected mapping); backing up and using defaults.",
                        self.config_path,
                    )
                    with contextlib.suppress(OSError):
                        os.replace(self.config_path, f"{self.config_path}.bak")
            except (yaml.YAMLError, OSError) as exc:
                logger.warning(
                    "Failed to parse config %s (%s); backing up and falling back to defaults.",
                    self.config_path,
                    exc,
                )
                with contextlib.suppress(OSError):
                    os.replace(self.config_path, f"{self.config_path}.bak")

        return _deep_merge_dicts(defaults, user_cfg)

    def save_config(self) -> None:
        """Saves current configuration to YAML file atomically."""
        target_path = self.config_path
        meipass = getattr(sys, "_MEIPASS", None)
        if getattr(sys, "frozen", False) and meipass and str(meipass) in target_path:
            exe_dir = os.path.dirname(sys.executable)
            target_path = os.path.join(exe_dir, "config", "settings.yaml")
            self.config_path = target_path

        atomic_write_yaml(target_path, self.config)

    def register_log_callback(self, cb: Callable[[str], None]) -> None:
        """Registers a callback for text log messages."""
        self.log_callbacks.append(cb)

    def register_run_callback(self, cb: Callable[[int, int], None]) -> None:
        """Registers a callback for run completion counters."""
        self.run_callbacks.append(cb)

    def emit_log(self, msg: str) -> None:
        """Dispatches log message to all registered listeners."""
        for cb in self.log_callbacks:
            with contextlib.suppress(Exception):
                cb(msg)

    def emit_run(self, curr: int, tot: int) -> None:
        """Dispatches run progress to all registered listeners."""
        for cb in self.run_callbacks:
            with contextlib.suppress(Exception):
                cb(curr, tot)

    def connect(self, serial: str | None = None) -> str:
        """Connects to a specific Android device or auto-detects first available."""
        active_serial = self.adb.connect_device(serial) if serial else self.adb.auto_connect()
        self.emit_log(
            t("tasks.device_connected", serial=active_serial, res=str(self.adb.get_screen_size()))
        )
        return active_serial

    def list_devices(self) -> list[dict[str, Any]]:
        """Queries ADB for connected devices (auto-discovering Wi-Fi devices on the same LAN)."""
        return self.adb.list_devices(discover_wireless=True)

    def diagnose_environment(self) -> dict[str, Any]:
        """Runs complete system check for Python, ADB, scrcpy, and connected devices."""
        configured_adb = self.config.get("device", {}).get("adb_path")
        configured_scrcpy = self.config.get("device", {}).get("scrcpy_path")
        report = ToolLocator.diagnose_system(
            configured_adb=configured_adb, configured_scrcpy=configured_scrcpy
        )
        try:
            report["devices"] = self.list_devices()
        except Exception as e:
            report["devices"] = []
            report["device_error"] = str(e)
        return report

    def start_scrcpy(self) -> bool:
        """Launches scrcpy mirror window."""
        scrcpy_path = self.config.get("device", {}).get("scrcpy_path", "scrcpy")
        ok = self.adb.start_scrcpy(scrcpy_path=scrcpy_path)
        if ok:
            self.emit_log(t("tasks.scrcpy_started"))
        else:
            self.emit_log(t("tasks.scrcpy_failed"))
        return ok

    def stop_scrcpy(self) -> None:
        """Terminates scrcpy mirror process."""
        self.adb.stop_scrcpy()
        self.emit_log(t("tasks.scrcpy_stopped"))

    def get_screenshot(self) -> np.ndarray:
        """Captures screen as OpenCV BGR image."""
        return self.adb.screencap()

    def save_screenshot_to_file(self, output_path: str) -> str:
        """Saves current screenshot to specified file path."""
        img = self.get_screenshot()
        return self.vision.save_frame(img, output_path)

    def inspect_current_state(self) -> GameState:
        """Takes screenshot and identifies current GameState."""
        screen = self.get_screenshot()
        state, _ = self.detector.detect(screen)
        return state

    def start_eza_farm(
        self, target_level: int = 999, target_eza: dict[str, Any] | None = None
    ) -> bool:
        """Starts EZA continuous battle climbing task."""
        if self.is_task_running():
            self.emit_log(t("tasks.task_already_running"))
            return False

        self.current_task = EZAFarmTask(
            self.adb,
            self.vision,
            self.config,
            target_level=target_level,
            target_eza=target_eza,
            on_status=self.emit_log,
            on_run_complete=self.emit_run,
        )
        self._start_task_thread()
        return True

    def start_link_level_farm(
        self,
        runs: int | None = None,
        target_event: dict[str, Any] | None = None,
        use_boost: bool | None = None,
        use_meat: bool | None = None,
        filter_ur: bool = False,
        filter_lr: bool = False,
        target_stage: str | None = None,
        stage_name: str | None = None,
    ) -> bool:
        """Starts Link Level farming with stage selection, rarity filtering, and auto-swap."""
        if self.is_task_running():
            self.emit_log(t("tasks.task_already_running"))
            return False

        self.current_task = LinkLevelFarmTask(
            self.adb,
            self.vision,
            self.config,
            runs=runs,
            target_event=target_event,
            dokkandb=self.dokkandb,
            use_boost=use_boost,
            use_meat=use_meat,
            filter_ur=filter_ur,
            filter_lr=filter_lr,
            target_stage=target_stage,
            stage_name=stage_name,
            on_status=self.emit_log,
            on_run_complete=self.emit_run,
        )
        self._start_task_thread()
        return True

    def start_stage_farm(
        self,
        runs: int | None = None,
        use_boost: bool | None = None,
        use_meat: bool | None = None,
        preferred_difficulty: str | None = None,
    ) -> bool:
        """Starts repeated clearing of currently selected stage until stamina runs out."""
        if self.is_task_running():
            self.emit_log(t("tasks.task_already_running"))
            return False

        self.current_task = StageFarmTask(
            self.adb,
            self.vision,
            self.config,
            runs=runs,
            use_boost=use_boost,
            use_meat=use_meat,
            preferred_difficulty=preferred_difficulty,
            on_status=self.emit_log,
            on_run_complete=self.emit_run,
        )
        self._start_task_thread()
        return True

    def start_box_scanner(
        self,
        output_file: str | None = None,
        max_cards_to_scan: int | None = None,
        log_file: str | None = None,
        fresh_scan: bool = False,
    ) -> bool:
        """Starts autonomous Character Box scanner with DokkanDB enrichment and debug logging."""
        if self.is_task_running():
            self.emit_log(t("tasks.task_already_running"))
            return False

        from dokkan_scouter.core.catalogs.syncer import DokkanSyncer, enrich_box_cards
        from dokkan_scouter.core.storage.box_store import load_existing_box, save_box
        from dokkan_scouter.core.system_tools import AppPaths

        target_out = output_file if output_file is not None else AppPaths.get_user_box_path()
        target_log = log_file if log_file is not None else AppPaths.get_box_scan_log_path()
        db_cache = getattr(self.dokkandb, "cache_dir", None)
        syncer_cache = db_cache if isinstance(db_cache, str) else None
        self.current_task = BoxScannerTask(
            self.adb,
            self.vision,
            self.config,
            dokkandb=self.dokkandb,
            syncer=DokkanSyncer(cache_dir=syncer_cache),
            enrich_fn=enrich_box_cards,
            load_box_fn=load_existing_box,
            save_box_fn=save_box,
            output_file=target_out,
            max_cards_to_scan=max_cards_to_scan,
            log_file=target_log,
            fresh_scan=fresh_scan,
            on_status=self.emit_log,
            on_run_complete=self.emit_run,
        )
        self._start_task_thread()
        return True

    def load_user_box(self, box_path: str | None = None) -> list[Any]:
        """Loads and parses `user_box.json` via `core.storage`."""
        from dokkan_scouter.core.storage import load_user_box

        return load_user_box(box_path=box_path)

    def load_catalog_pool(
        self,
        dokkandb: Any | None = None,
        category_ids: list[int] | set[int] | None = None,
        required_category_names: list[str] | None = None,
        excluded_ids: set[int] | None = None,
        max_unfiltered_candidates: int = 180,
        region: str = "glb",
        *,
        strict_category_filter: bool = True,
    ) -> list[Any]:
        """Pre-filters and hydrates DokkanDB catalog candidates via `core.catalogs`."""
        from dokkan_scouter.core.catalogs import load_catalog_pool

        return load_catalog_pool(
            dokkandb or self.dokkandb,
            category_ids=category_ids,
            required_category_names=required_category_names,
            excluded_ids=excluded_ids,
            max_unfiltered_candidates=max_unfiltered_candidates,
            region=region,
            strict_category_filter=strict_category_filter,
        )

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
    ) -> Any:
        from dokkan_scouter.ai.models.boss_models import BossStage
        from dokkan_scouter.automation.endgame import EndgameRunner
        from dokkan_scouter.core.catalogs.boss_catalog import (
            get_boss_stage,
            resolve_stage_input,
        )
        from dokkan_scouter.core.catalogs.syncer import DokkanSyncer
        from dokkan_scouter.core.storage.box_store import load_user_box_data
        from dokkan_scouter.core.storage.memory import EpisodicMemory
        from dokkan_scouter.core.system_tools import AppPaths

        diff_arg = difficulty if difficulty is not None else preferred_difficulty
        target_stage = (
            stage_identifier
            if isinstance(stage_identifier, BossStage)
            else resolve_stage_input(
                stage_identifier,
                dokkandb=self.dokkandb,
                difficulty=diff_arg,
            )
        )
        attempts = max_attempts or self.config.get("endgame", {}).get("max_attempts", 5)
        memory = EpisodicMemory(
            cache_path=AppPaths.get_ai_memory_path(),
            ephemeral=dry_run or not enable_telemetry,
        )
        box_syncer = DokkanSyncer(cache_dir=AppPaths.get_cache_dir())

        def _stage_loader(stage_ref: int | str) -> BossStage:
            return get_boss_stage(stage_ref, dokkandb=self.dokkandb)

        return EndgameRunner(
            adb=self.adb,
            vision=self.vision,
            detector=self.detector,
            dokkandb=self.dokkandb,
            team_builder=self.team_builder,
            memory=memory,
            stage_loader=_stage_loader,
            box_syncer=box_syncer,
            box_data_loader=load_user_box_data,
            boss_stage=target_stage,
            max_attempts=attempts,
            dry_run=dry_run,
            force_solve=force_solve,
            mission_batch=mission_batch,
            mission_batches=mission_batches,
            auto_bundle_missions=auto_bundle_missions,
            enable_telemetry=enable_telemetry,
            target_event=target_event,
            stage_num=stage_num,
            preferred_difficulty=preferred_difficulty,
            difficulty=difficulty,
            config=self.config,
            on_status=self.emit_log,
            on_run_complete=self.emit_run,
        )

    def start_ai_endgame(
        self,
        stage_identifier: int | str | Any = 10101,
        max_attempts: int | None = None,
        dry_run: bool = False,
        force_solve: bool = False,
        mission_batch: Any | None = None,
        enable_telemetry: bool = False,
        mission_batches: list[Any] | None = None,
        auto_bundle_missions: bool = False,
        target_event: dict[str, Any] | None = None,
        stage_num: int | None = None,
        preferred_difficulty: str | None = None,
        difficulty: int | None = None,
    ) -> bool:
        """Starts autonomous AI Endgame & Challenge Trial & Error runner task in background."""
        if self.is_task_running():
            self.emit_log(t("tasks.task_already_running"))
            return False

        try:
            runner = self._create_endgame_runner(
                stage_identifier=stage_identifier,
                max_attempts=max_attempts,
                dry_run=dry_run,
                force_solve=force_solve,
                mission_batch=mission_batch,
                mission_batches=mission_batches,
                auto_bundle_missions=auto_bundle_missions,
                enable_telemetry=enable_telemetry,
                target_event=target_event,
                stage_num=stage_num,
                preferred_difficulty=preferred_difficulty,
                difficulty=difficulty,
            )
        except Exception as e:
            self.emit_log(f"Stage '{stage_identifier}' not found in cache or DokkanDB: {e}")
            return False

        self.current_task = EndgameRunnerTask(runner, self)
        self._start_task_thread()
        return True

    # Public contract alias for start_ai_endgame
    start_ai_endgame_run = start_ai_endgame

    def run_ai_endgame_sync(
        self,
        stage_identifier: int | str | Any = 10101,
        max_attempts: int | None = None,
        dry_run: bool = False,
        force_solve: bool = False,
        mission_batch: Any | None = None,
        enable_telemetry: bool = False,
        mission_batches: list[Any] | None = None,
        auto_bundle_missions: bool = False,
        target_event: dict[str, Any] | None = None,
        stage_num: int | None = None,
        preferred_difficulty: str | None = None,
        difficulty: int | None = None,
    ) -> Any:
        """Runs AI Endgame & Challenge Trial & Error synchronously (for direct CLI execution)."""
        runner = self._create_endgame_runner(
            stage_identifier=stage_identifier,
            max_attempts=max_attempts,
            dry_run=dry_run,
            force_solve=force_solve,
            mission_batch=mission_batch,
            mission_batches=mission_batches,
            auto_bundle_missions=auto_bundle_missions,
            enable_telemetry=enable_telemetry,
            target_event=target_event,
            stage_num=stage_num,
            preferred_difficulty=preferred_difficulty,
            difficulty=difficulty,
        )
        return runner.run()

    def stop_task(self) -> None:
        """Stops active automation task."""
        if self.current_task:
            self.current_task.stop()
            self.current_task.is_running = False
            self.emit_log(t("tasks.stopping_task"))
        else:
            self.emit_log(t("tasks.no_task_running"))

    def wait_for_task(self, timeout: float = 5.0) -> bool:
        """Waits for the background task thread to finish, returning True if stopped."""
        thread = self._task_thread
        if thread is None:
            return True
        thread.join(timeout=timeout)
        return not thread.is_alive()

    def pause_task(self) -> None:
        """Pauses active automation task."""
        if self.current_task and self.current_task.is_running:
            self.current_task.pause()
            self.emit_log(t("tasks.task_paused"))

    def resume_task(self) -> None:
        """Resumes paused automation task."""
        if self.current_task and self.current_task.is_running:
            self.current_task.resume()
            self.emit_log(t("tasks.task_resumed"))

    def is_task_running(self) -> bool:
        """Returns True if a task is currently executing."""
        return bool(self.current_task is not None and self.current_task.is_running)

    def get_status_summary(self) -> dict[str, Any]:
        """Provides status dictionary for UI and Discord reporting."""
        running = self.is_task_running()
        return {
            "device_serial": self.adb.serial,
            "task_running": running,
            "task_type": type(self.current_task).__name__ if running else t("cli.status.none"),
            "runs_completed": self.current_task.runs_completed if self.current_task else 0,
            "runs_target": getattr(self.current_task, "runs_target", None)
            if self.current_task
            else 0,
            "current_state": self.current_task.current_state.value if self.current_task else "IDLE",
        }

    def _start_task_thread(self) -> None:
        """Spawns daemon thread for running task loop."""
        if self.current_task is not None:
            self.current_task.is_running = True
            self._task_thread = threading.Thread(target=self.current_task.run, daemon=True)
            self._task_thread.start()
