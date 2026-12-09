# Architecture Overview

**Dokkan-EZALink-Farmer** is a modular desktop automation & deterministic team-building suite for *DBZ Dokkan Battle*. It pairs OpenCV/RapidOCR screen perception over ADB with a constraint-based team solver and an autonomous trial-and-error endgame runner.

## Mental Model

```mermaid
flowchart LR
    UI["ui/ (CLI, wizards/, Panels)"] --> Core["core/ (BotEngine, Paths, i18n)"]
    Core --> Tasks["automation/tasks/ (EZA, Link, Stage, BoxScanner)"]
    Core --> Endgame["ai/endgame/ (EndgameRunner, navigation, memory)"]
    Tasks --> Vision["automation/vision/ (Vision, StateDetector, screen_finders)"]
    Endgame --> Solver["ai/solver/ (TeamBuilder, DokkanConstraintSolver, scoring)"]
    Endgame --> Vision
    Solver --> Integrations["integrations/dokkandb/ (DokkanDBClient, stage_parser, fallback)"]
    Vision --> ADB["integrations/adb_client.py"]
```

The system is split into **five strict layers** under `src/dokkan_eza_link_farmer/`:

| Layer | Responsibility | Key Modules | Must NOT Depend On |
| :--- | :--- | :--- | :--- |
| **`ui/`** | Interactive CLI menus, Rich panels, wizards | `ui/cli.py`, `ui/wizards/` (`common.py`, `farming.py`, `challenge.py`, `ai.py`), `ui/panels.py`, `ui/briefing.py`, `ui/team_presentation.py` | `integrations/`, ADB, `vision`, `game_state`, `cv2` |
| **`core/`** | Lifecycle, task dispatch, config/paths, i18n, updater | `core/bot_engine.py`, `core/system_tools.py`, `core/i18n.py` | `ui/`, `cv2` |
| **`ai/`** | Deterministic team solving, damage/defense sim, mechanics parsing, endgame retry | `ai/models/`, `ai/parsers/`, `ai/catalogs/`, `ai/combat/` (`damage_engine.py`, `defense_profile.py`, `synergy.py`, `rotations.py`), `ai/solver/` (`engine.py`, `team_builder.py`, `scoring.py`, `damage_sim.py`), `ai/endgame/` (`runner.py`, `navigation.py`, `memory.py`, `telemetry.py`) | `core.i18n`, HTTP clients (`requests`/`httpx`/`urllib`); `automation/` or `adb_client` (except `ai/endgame/`) |
| **`automation/`** | Screen state machine, template matching, OCR, box scanner, tasks | `automation/vision/` (`engine.py`, `game_state.py`, `screen_finders.py`), `automation/scanner/`, `automation/tasks/` (`link_level_farm.py`, `link_level_deck.py`, `eza_farm.py`, `stage_farm.py`, `box_scanner.py`) | `ai/` (except whitelisted DTOs/parsers: `ai/models/card_models.py`, `ai/models/art_variants.py`, `ai/parsers/dokkandb_parser.py`, `ai/catalogs/syncer.py`) |
| **`integrations/`** | External I/O: ADB shell/screencap, DokkanDB/DokkanInfo API & cache | `integrations/adb_client.py`, `integrations/dokkandb/` (`client.py`, `stage_queries.py`, `stage_parser.py`, `dokkaninfo_fallback.py`, `cache.py`) | `ui/`, `automation/`, `ai/`, `core.updater`, `user_box.json` (only `core.system_tools` allowed) |

## Critical Flows & Persistence

1. **Farming Loop (`automation/tasks/` — EZA, Link Level, Stage)**: `BotEngine` instantiates a stateless `BaseTask` (`eza_farm.py`, `link_level_farm.py` + `link_level_deck.py`, `stage_farm.py`). Each tick captures a frame via `ADBClient`, detects `GameState` via `StateDetector` + `automation/vision/screen_finders.py`, and runs the state handler.
2. **Box Scan (`automation/tasks/box_scanner.py` + `automation/scanner/`)**: Navigates to `CHARACTER_BOX`, applies filters (`filter_manager.py`), scrolls (`swipe_controller.py`), extracts/matches cards (`banner_extractor.py`, `catalog_matcher.py`), and persists the inventory.
3. **Deterministic Team Solver + Endgame Retry (`ai/solver/engine.py` + `ai/endgame/runner.py`)**: `TeamBuilder` + `DokkanConstraintSolver` score candidate teams (`ai/models/team_models.py`) from `user_box.json` against `BossStage` phases/gimmicks (`ai/catalogs/boss_catalog.py`), turn-level damage/defense simulation (`ai/combat/damage_engine.py`, `ai/solver/damage_sim.py`, `ai/parsers/card_mechanics_parser.py`), and optional `ChallengeMission` constraints (`ai/solver/mission_solver.py`). `EndgameRunner` applies the team (`automation/team_formation.py`), navigates live stages (`ai/endgame/navigation.py`), runs with telemetry (`ai/endgame/telemetry.py`), and executes a deterministic post-defeat retry tree backed by `ai/endgame/memory.py`.
4. **Unified Persistence Model** (`schema_version: 3` across all persisted files, validated and atomically written via `core/system_tools.py`):
   - `user_box.json` via `automation/scanner/box_storage.py`
   - `ownership.json` via `OwnershipStore` (`ai/catalogs/ownership_store.py`)
   - `ai_memory.json` via `ai/endgame/memory.py` (endgame episodic winning-team memory)
   - `settings.yaml` (user configuration, normalized coordinates, solver/app settings)

## Performance-Critical Paths

- **`StateDetector` & `Vision` (`automation/vision/game_state.py`, `automation/vision/engine.py`)**: `Vision.frame_context(screen)` caches grayscale conversions and scaled pyramids per frame; `StateDetector` checks critical interrupts first and short-circuits on `_DEFAULT_ORDER`; RapidOCR is lazily initialized once via `get_shared_ocr()` (`SHARED_OCR_CACHE`).
- **`DokkanConstraintSolver` (`ai/solver/engine.py`, `ai/solver/scoring.py`)**: Precomputes `StageContext` and `SolveEvalCache` once per solve, turning leader-skill coverage checks (`LeaderSkillSpec`) into O(1) set operations.

## Current Tradeoffs & Tensions

- **Strict LOC caps**: Every Python module under `src/dokkan_eza_link_farmer/` obeys a 1,000-LOC cap and every function/method obeys a 350-LOC cap (`tests/ci/test_architectural_invariants.py`).
- **UI template & coordinate fragility**: `automation/` relies on normalized coordinates (`settings.yaml`) and resolution-specific templates (`assets/templates/glb`); `Vision.frame_context(screen)` and `get_shared_ocr()` keep per-tick latency bounded, but game UI updates still require template refreshes.
- **Scoped `BLE001` at I/O & automation boundaries**: Broad `except Exception` (`BLE001`) is restricted in `pyproject.toml` to I/O, automation, UI, and lifecycle boundaries (`automation/`, `integrations/`, `ai/endgame/`, `ui/`, `core/bot_engine.py`, `core/updater.py`, `__main__.py`) so transient emulator/network glitches recover via `auto_restart_app` without masking bugs in pure `ai/` logic.
- **EndgameRunner coupling**: `ai/endgame/runner.py` bridges `ai/` and `automation/` directly, requiring `VisionProtocol` / ADB fakes for testing.

## Invariant Rules & Testing

- **AST & Hygiene Gates (`tests/ci/test_architectural_invariants.py`)**: Enforces all 5-layer boundaries (including banning `ui/` imports of internal `ai/` parsers and `formatters.py` in `ai/**`), strict LOC caps across `src/` (<= 1,000 LOC/file, <= 350 LOC/function), global `S110` enforcement in `src/` (no silent `try/except: pass`), and zero `cv2` exceptions in `automation/tasks/`.
- **Persistence, Mechanics & Release Gates**: `test_persistence_contracts.py` validates the unified `schema_version: 3` atomic-write contract; `audit_dokkandb_mechanics.py` runs in `soak`; `.github/workflows/release.yml` runs a PyInstaller binary smoke-test.
- **Keep `tasks/` stateless across ticks**: Derive the next action from the current `GameState` so `auto_restart_app` recovers cleanly.
- **Harness-First Testing (`tests/harness/`)**: Observable contracts are verified via `FakeADBClient`, `VirtualClock`, `FakeDokkanDBClient`, `fake_vision_frames`, and `scenario_runner`.
- **4-Tier Verification Matrix (`tools/run_matrix.py`)**: `fast` (`< 20s`: ruff, pyright, AST invariants & version parity, fast unit tests), `pr` (`< 25s`: + solver benchmark & packaging smoke), `release` (`< 60s`: + `-m ci` & `slow` E2E), `soak` (slow E2E, mechanics audit, fuzz/soak). Non-benchmark steps run in parallel; CPU-sensitive benchmarks (`bench_solver.py`) execute sequentially in isolation.
