# Architecture Overview

**Dokkan-EZALink-Farmer** is a modular desktop automation & deterministic team-building suite for *DBZ Dokkan Battle*. It pairs OpenCV/RapidOCR screen perception over ADB with a constraint-based team solver and an autonomous trial-and-error endgame runner.

## Mental Model

```mermaid
flowchart LR
    UI["ui/ (CLI, Wizards, Panels)"] --> Core["core/ (BotEngine, Paths, i18n)"]
    Core --> Tasks["automation/tasks/ (EZA, Link, Stage, BoxScanner)"]
    Core --> Endgame["ai/endgame/ (EndgameRunner)"]
    Tasks --> Vision["automation/ (StateDetector, Vision)"]
    Endgame --> Solver["ai/ (TeamBuilder, DokkanConstraintSolver)"]
    Endgame --> Vision
    Solver --> Integrations["integrations/ (DokkanDBClient)"]
    Vision --> ADB["integrations/adb_client.py"]
```

The system is split into **five strict layers** under `src/dokkan_eza_link_farmer/`:

| Layer | Responsibility | Key Modules | Must NOT Depend On |
| :--- | :--- | :--- | :--- |
| **`ui/`** | Interactive CLI menus, Rich panels, wizards | `ui/cli.py`, `ui/wizards.py`, `ui/wizards_farming.py`, `ui/wizards_challenge.py`, `ui/panels.py` | `integrations/`, ADB, `vision`, `game_state`, `cv2` |
| **`core/`** | Lifecycle, task dispatch, config/paths, i18n, updater | `core/bot_engine.py`, `core/system_tools.py`, `core/i18n.py` | `ui/`, `cv2` |
| **`ai/`** | Deterministic team solving, passive/defense parsing, endgame retry | `ai/solver.py`, `ai/team_builder.py`, `ai/defense_profile.py`, `ai/endgame/runner.py` | `core.i18n`, HTTP clients (`requests`/`httpx`/`urllib`); `automation/` or `adb_client` (except `ai/endgame/`) |
| **`automation/`** | Screen state machine, template matching, OCR, box scanner, tasks | `automation/game_state.py`, `automation/vision.py`, `automation/scanner/`, `automation/tasks/` | `ai/` (except whitelisted DTOs/parsers: `card_models.py`, `art_variants.py`, `dokkandb_parser.py`, `syncer.py`) |
| **`integrations/`** | External I/O: ADB shell/screencap, DokkanDB API & cache | `integrations/adb_client.py`, `integrations/dokkandb_client.py`, `integrations/dokkandb_cache.py` | `ui/`, `automation/`, `ai/`, `core.updater`, `user_box.json` (only `core.system_tools` allowed) |

## Critical Flows & Persistence

1. **Farming Loop (`automation/tasks/` — EZA, Link Level, Stage)**: `BotEngine` instantiates a stateless `BaseTask` (`eza_farm.py`, `link_level_farm.py`, `stage_farm.py`). Each tick captures a frame via `ADBClient`, detects `GameState` via `StateDetector`, and runs the state handler.
2. **Box Scan (`automation/tasks/box_scanner.py` + `automation/scanner/`)**: Navigates to `CHARACTER_BOX`, applies filters (`filter_manager.py`), scrolls (`swipe_controller.py`), extracts/matches cards (`banner_extractor.py`, `catalog_matcher.py`), and persists the inventory.
3. **Deterministic Team Solver + Endgame Retry (`ai/solver.py` + `ai/endgame/runner.py`)**: `TeamBuilder` + `DokkanConstraintSolver` score candidate teams from `user_box.json` against `BossStage` phases/gimmicks (`ai/boss_catalog.py`) and optional `ChallengeMission` constraints (`ai/mission_solver.py`). `EndgameRunner` applies the team (`automation/team_formation.py`), runs with telemetry (`ai/endgame/telemetry.py`), and executes a deterministic post-defeat retry tree.
4. **Unified Persistence Model** (`schema_version: 3` across all persisted files, validated and atomically written via `core/system_tools.py`):
   - `user_box.json` via `automation/scanner/box_storage.py`
   - `ownership.json` via `OwnershipStore` (`ai/ownership_store.py`)
   - `ai_memory.json` (endgame episodic winning-team memory)
   - `settings.yaml` (user configuration, normalized coordinates, solver/app settings)

## Performance-Critical Paths

- **`StateDetector` & `Vision` (`automation/game_state.py`, `automation/vision.py`)**: `Vision.frame_context(screen)` caches grayscale conversions and scaled pyramids per frame; `StateDetector` checks critical interrupts first and short-circuits on `_DEFAULT_ORDER`; RapidOCR is lazily initialized once via `get_shared_ocr()` (`SHARED_OCR_CACHE`).
- **`DokkanConstraintSolver` (`ai/solver.py`, `ai/solver_scoring.py`)**: Precomputes `StageContext` and `SolveEvalCache` once per solve, turning leader-skill coverage checks (`LeaderSkillSpec`) into O(1) set operations.

## Current Tradeoffs & Tensions

- **Residual god-modules (`automation/vision.py`, `ai/endgame/runner.py`, plus legacy-capped modules)**: Remaining size/complexity debt after splitting `ui/wizards.py`, `ai/card_models.py`, and `integrations/dokkandb_client.py`; guarded by the 1,000-LOC gate (`_LEGACY_LOC_CEILINGS`) in `tests/ci/test_architectural_invariants.py`.
- **UI template & coordinate fragility**: `automation/` relies on normalized coordinates (`settings.yaml`) and resolution-specific templates (`assets/templates/glb`); game UI updates require template refreshes.
- **Broad `except Exception` in resilient loops**: ADB/OCR/automation loops intentionally catch `Exception` (`BLE001`) to survive transient emulator/screencap glitches and recover via `auto_restart_app`, which can mask unexpected bugs if not logged.
- **EndgameRunner coupling**: `ai/endgame/runner.py` bridges `ai/` and `automation/` directly, requiring `VisionProtocol` / ADB fakes for testing.

## Invariant Rules & Testing

- **AST & Hygiene Gates (`tests/ci/test_architectural_invariants.py`)**: Enforces all 5-layer boundaries, the 1,000-LOC cap (`_LEGACY_LOC_CEILINGS`), and the `cv2` ban in `automation/tasks/`.
- **Keep `tasks/` stateless across ticks**: Derive the next action from the current `GameState` so `auto_restart_app` recovers cleanly.
- **4-Tier Verification Matrix (`tools/run_matrix.py`)**: `fast` (`< 20s`: ruff, pyright, AST invariants & version parity, fast unit tests), `pr` (`< 25s`: + solver & vision benchmarks, packaging smoke), `release` (`< 60s`: + `-m ci` & `slow` E2E), `soak` (slow E2E & fuzz/soak).
