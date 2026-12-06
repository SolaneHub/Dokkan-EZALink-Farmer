# Architecture Overview

**Dokkan-EZALink-Farmer** is a modular desktop automation & deterministic team-building suite for *DBZ Dokkan Battle*. It pairs OpenCV/RapidOCR screen perception over ADB with a constraint-based team solver and an autonomous trial-and-error endgame runner.

## Mental Model

```mermaid
flowchart LR
    UI["ui/ (CLI, Wizards, Discord)"] --> Core["core/ (BotEngine, Paths, i18n)"]
    Core --> Tasks["automation/tasks/ (EZA, Link, Stage, BoxScanner)"]
    Core --> Endgame["ai/endgame/ (EndgameRunner)"]
    Tasks --> Vision["automation/ (StateDetector, Vision, ADB)"]
    Endgame --> Solver["ai/ (TeamBuilder, DokkanConstraintSolver)"]
    Endgame --> Vision
    Solver --> Integrations["integrations/ (DokkanDBClient)"]
    Vision --> ADB["integrations/adb_client.py"]
```

The system is split into **five strict layers** under `src/dokkan_eza_link_farmer/`:

| Layer | Responsibility | Key Modules | Must NOT Depend On |
| :--- | :--- | :--- | :--- |
| **`ui/`** | Interactive CLI menus, Rich panels, wizards, Discord bot | `ui/cli.py`, `ui/wizards.py`, `ui/panels.py`, `integrations/discord_bot.py` | Direct ADB taps or OpenCV/OCR internals |
| **`core/`** | Lifecycle, task dispatch, config/paths, i18n, updater | `core/bot_engine.py`, `core/system_tools.py`, `core/i18n.py` | UI rendering specifics |
| **`ai/`** | Deterministic team solving, passive/skill parsing, endgame retry | `ai/solver.py`, `ai/team_builder.py`, `ai/endgame/runner.py`, `ai/client.py` | Live ADB/device state (except `ai/endgame/runner.py` orchestrator) |
| **`automation/`** | Screen state machine, template matching, OCR, box scanner, tasks | `automation/game_state.py`, `automation/vision.py`, `automation/scanner/`, `automation/tasks/` | LLM/AI solver logic (tasks are pure state-driven loops) |
| **`integrations/`** | External I/O: ADB shell/screencap, DokkanDB API, Discord | `integrations/adb_client.py`, `integrations/dokkandb_client.py`, `integrations/discord_bot.py` | Business logic or game-state decisions |

## Critical Flows

1. **Farming Loop (`automation/tasks/` — EZA, Link Level, Stage)**
   - `BotEngine` instantiates a `BaseTask` subclass (`eza_farm.py`, `link_level_farm.py`, `stage_farm.py`).
   - Each tick captures a screenshot via `ADBClient`, detects `GameState` via `StateDetector`, and executes the state handler (tap friend, confirm team, toggle auto-battle/map, handle `STAMINA_EMPTY` via `stamina_meat.py`, or recover from `GAME_OVER`).

2. **Box Scan (`automation/tasks/box_scanner.py` + `automation/scanner/`)**
   - Navigates to `CHARACTER_BOX`, applies filters (`filter_manager.py`), and scrolls (`swipe_controller.py`).
   - Extracts card banners (`banner_extractor.py`), matches against the catalog (`catalog_matcher.py`), optionally inspects details (`detail_evaluator.py`), and persists the user's box to `~/.dokkan-farmer/cache/user_box.json` (`box_storage.py`).

3. **Deterministic Team Solver + Endgame Retry (`ai/solver.py` + `ai/endgame/runner.py`)**
   - **Default 100% deterministic**: `TeamBuilder` + `DokkanConstraintSolver` score candidate teams from `user_box.json` against `BossStage` phases/gimmicks (`ai/boss_catalog.py`) and optional `ChallengeMission` constraints (`ai/mission_solver.py`).
   - **Opt-in LLM (`--with-llm`)**: `DokkanAIClient` (`ai/client.py`) / `llm_advisor.py` can be enabled for natural-language tactical advice via local Ollama (`settings.yaml` -> `ai.enabled: false` by default).
   - **Endgame Runner (`ai/endgame/runner.py`)**: Applies the solved team in-game (`automation/team_formation.py`), runs the stage with telemetry (`ai/endgame/telemetry.py` 4-frame ring buffer), records winning teams in `ai_memory.json`, or executes a deterministic post-defeat decision tree (`InstantRetry`, `SurgicalReplace`/`SurgicalSwap`, `DemoteLeader`/`LeaderSwitch`) up to `max_attempts`.

## Performance-Critical Paths

- **`StateDetector` & `Vision` (`automation/game_state.py`, `automation/vision.py`)**:
  - `Vision.frame_context(screen)` caches grayscale conversions and scaled image pyramids per frame so multiple template checks reuse the same buffers.
  - `StateDetector` checks critical interrupts first (`FRIEND_REQUEST`, `STAMINA_EMPTY`, `GAME_OVER`) and orders remaining states by frequency (`_DEFAULT_ORDER`), short-circuiting on the first match.
  - RapidOCR is lazily initialized once via `get_shared_ocr()` (`SHARED_OCR_CACHE`) to avoid repeated ONNX runtime startup overhead.
- **`DokkanConstraintSolver` (`ai/solver.py`, `ai/solver_scoring.py`)**:
  - Precomputes `StageContext` and `SolveEvalCache` once per solve, turning leader-skill coverage checks (`LeaderSkillSpec`) into O(1) set operations and avoiding repeated passive/category parsing during combinatorial team search.

## Current Tradeoffs & Tensions

- **EndgameRunner coupling**: `ai/endgame/runner.py` bridges `ai/` and `automation/` directly (driving `ADBClient`, `Vision`, and `team_formation.py`), which is pragmatic for the 4-step retry loop but means endgame orchestration cannot be tested without `VisionProtocol` / ADB fakes.
- **Coordinate/Template fragility**: `automation/` relies on normalized coordinates (`settings.yaml`) and resolution-specific templates (`assets/templates/glb`); game UI updates require template refreshes.
- **Optional LLM latency**: Local Ollama inference (`ai/client.py`) is slow and non-deterministic compared to `DokkanConstraintSolver`, hence disabled by default and gated behind `--with-llm`.

## Invariant Rules & Testing

- **Keep `ai/solver.py` pure**: Never import `ADBClient` or `Vision` into `ai/solver.py` or `ai/team_builder.py`; all solver inputs must be in-memory models (`DokkanCard`, `BossStage`).
- **Keep `tasks/` stateless across ticks**: Task loops must derive their next action from the current `GameState` so app restarts (`auto_restart_app`) recover cleanly.
- **4-Tier Verification Matrix (`tools/run_matrix.py`)**:
  - **Fast (`--tier fast`)**: `ruff check`, `ruff format --check`, `pyright`, and fast in-memory `pytest` tests (SLA `< 20s`).
  - **Release (`--tier release`)**: adds `tools/bench_solver.py`, packaging smoke check (`build_exe.py`), CI invariant tests, and `slow` end-to-end vision/OCR tests.
