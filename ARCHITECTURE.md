# Architecture & System Design: Dokkan-Scouter

This document defines the architectural mental model, module hierarchy, state machine invariants, and frozen contracts of `dokkan-scouter`.

---

## 1. 5-Minute Mental Model

<p align="center">
  <img src="docs/architecture_pipeline.svg" alt="Dokkan-Scouter 5-Layer Architecture Pipeline" width="100%">
</p>

The application operates as a deterministic, 5-layer automation and team-building pipeline:

1. **Interactive UI (`ui/`)**: CLI menus, Rich status panels, and setup wizards (`ui/cli.py`, `ui/wizards/`, `ui/panels.py`, `ui/briefing.py`) capture user intent and dispatch commands to `core/BotEngine` without touching ADB, OpenCV, OCR, or internal AI parsers.
2. **Core Lifecycle (`core/`)**: `BotEngine` (`core/bot_engine.py`) orchestrates task execution, `core/catalogs/` (`boss_catalog.py`, `category_catalog.py`, `syncer.py`) and `core/storage/` (`ownership_store.py`, `memory.py`) own catalog sync and JSON persistence, `core/system_tools.py` provides shared atomic I/O and path primitives, `core/i18n.py` handles localization, and `core/updater.py` checks GitHub releases.
3. **Automation & Perception (`automation/`)**: Stateless-per-tick farming tasks (`automation/tasks/`), the character box scanner (`automation/scanner/`), and the autonomous endgame runner (`automation/endgame/`) capture frames via `ADBClient` and detect `GameState` via `StateDetector` + `Vision` (`automation/vision/`).
4. **Deterministic AI Solver (`ai/`)**: 100% pure, I/O-free domain engine (`ai/models/`, `ai/parsers/`, `ai/catalogs/`, `ai/combat/`, `ai/solver/`, `ai/endgame/telemetry.py`) that parses card/boss mechanics, simulates turn-level combat damage/defense, and solves optimal teams against `BossStage` gimmicks and `ChallengeMission` constraints.
5. **External Integrations (`integrations/`)**: `ADBClient` (`integrations/adb_client.py`) handles low-latency persistent shell I/O and screencaps, `adb_discovery.py` handles emulator/wireless QR pairing and `scrcpy` launching, and `integrations/dokkandb/` provides DokkanDB/DokkanInfo stage queries with local caching and offline fallback.

---

## 2. Unified Modular Architecture (SSOT)

All source code lives under `src/dokkan_scouter/`. This structure is the project's single source of truth:

```text
src/dokkan_scouter/
├── __init__.py                        # Package exports and metadata
├── __main__.py                        # CLI entrypoint (`python -m dokkan_scouter` / `dokkan-scouter`)
├── _version.py                        # Canonical application version metadata (`__version__`)
│
├── ui/                                # Interactive CLI menus, Rich panels & wizards
│   ├── briefing.py                    # Pre-run configuration and stage briefing panels
│   ├── cli.py                         # Main interactive terminal CLI loop and command dispatch
│   ├── formatters.py                  # Rich table formatters for teams and solver summaries
│   ├── panels.py                      # Live status, telemetry, and summary panels
│   ├── report_formatters.py           # Deterministic tactical guide & combat report rendering
│   ├── team_presentation.py           # Solver team explanation, rotation & synergy presentation
│   └── wizards/                       # Interactive workflows: common.py, farming.py, challenge.py, ai.py
│
├── core/                              # Application lifecycle, catalogs, storage, primitives, i18n & updater
│   ├── bot_engine.py                  # Central BotEngine and task dispatch
│   ├── catalogs/                      # Catalog sync & loaders: boss_catalog.py, category_catalog.py, syncer.py
│   ├── storage/                       # Atomic JSON persistence: box_store.py, ownership_store.py, memory.py (EpisodicMemory)
│   ├── i18n.py                        # YAML locale loader and translation lookup (`en.yaml`)
│   ├── system_tools.py                # Shared primitive: atomic_write_{json,yaml,bytes}, AppPaths resolution & OS helpers
│   └── updater.py                     # GitHub Releases version check & update notification client
│
├── ai/                                # 100% pure, I/O-free deterministic team solving, combat sim & telemetry
│   ├── models/                        # `slots=True` domain models: card_models.py, skill_models.py, defense_profile.py, art_variants.py, boss_models.py, boss_heuristics.py, team_models.py
│   ├── parsers/                       # Skill & mechanics parsers: dokkandb_parser.py, card_mechanics_parser.py, passive_parser.py, passive_text_rules.py, skill_parser.py, skill_parser_state.py, skill_tag_parser.py, mechanics_extractor.py, _coerce.py
│   ├── catalogs/                      # Pure domain catalogs: support_catalog.py, tactical_dictionary.py
│   ├── combat/                        # Turn-level simulation: damage_engine.py, stats_engine.py, card_heuristics.py, leader_coverage.py, rotations.py, synergy.py
│   ├── solver/                        # Constraint solver: engine.py, team_builder.py, leader_selection.py, scoring.py, scoring_profiles.py, mechanics_scoring.py, damage_sim.py, gimmicks.py, gimmick_rules.py, mission_solver.py, pool.py
│   └── endgame/                       # Pure endgame retry telemetry: telemetry.py (FailureReport, PostDefeatDecision, TurnSnapshot)
│
├── automation/                        # Screen state machine, OCR, box scanner, stateless tasks & endgame runner
│   ├── stamina_meat.py                # Aged Meat stamina restoration planner & screen inspector
│   ├── team_formation.py              # Automated in-game team-slot selection and confirmation
│   ├── vision/                        # engine.py (Vision, frame_context, SHARED_OCR_CACHE), game_state.py (StateDetector, GameState), screen_finders.py
│   ├── scanner/                       # Box scanner pipeline: filter_manager.py, swipe_controller.py, banner_extractor.py, catalog_matcher.py, detail_evaluator.py, card_registry.py, session_context.py
│   ├── tasks/                         # Stateless-per-tick tasks: base_task.py, eza_farm.py, link_level_farm.py, link_level_deck.py, stage_farm.py, box_scanner.py
│   └── endgame/                       # Live endgame execution: runner.py (EndgameRunner), navigation.py, retry_policy.py
│
├── integrations/                      # External I/O boundaries: ADB & DokkanDB/DokkanInfo
│   ├── adb_client.py                  # ADBProtocol & ADBClient: persistent shell, screencap, low-latency input
│   ├── adb_discovery.py               # Emulator auto-discovery, mDNS, wireless QR pairing (`segno`) & `scrcpy` launcher
│   └── dokkandb/                      # client.py, stage_queries.py, stage_parser.py, dokkaninfo_fallback.py, cache.py
│
└── assets/                            # Bundled static configuration, locales & vision templates
    ├── config/settings.yaml           # Default user configuration and normalized coordinates
    ├── locales/                       # English interface strings (`en.yaml`)
    └── templates/glb/                 # Resolution-normalized OpenCV match templates

build_exe.py                           # Standalone PyInstaller build SSOT (no manual .spec files)

tools/
├── run_matrix.py                      # Cross-OS 4-tier verification matrix orchestrator (`fast`, `pr`, `release`, `soak`)
├── bench_solver.py                    # Deterministic solver latency & damage throughput benchmark
├── bench_vision.py                    # Deterministic Vision / StateDetector frame latency benchmark
├── audit_dokkandb_mechanics.py        # Mechanics parser coverage & accuracy auditor (`soak`)
├── fuzz_team_solver.py                # Seeded deterministic solver fuzzer (`soak`)
├── fuzz_dokkandb_offline.py           # Seeded offline DokkanDB parser fuzzer (`soak`)
├── generate_diagrams.py               # Architecture SVG generator (`docs/architecture_pipeline.svg`)
└── template_helper.py                 # Template capture and crop helper utility
```

> [!NOTE]
> **Complete Elimination of Legacy Shims & Schema Versioning**: All `schema_version` boilerplate (`CURRENT_SCHEMA_VERSION`, `validate_schema_version`), `LEGACY_STAGE_ALIASES`, deprecated `ai`/`discord` config sections, manual PyInstaller `.spec` files, and `ai/endgame/` I/O carve-outs have been permanently eliminated from the repository and are enforced by CI AST gatekeepers.

### 2.1. Strict 5-Layer Dependency Hierarchy

The internal module hierarchy strictly conforms to a 5-layer architecture enforced by AST analysis in CI (`tests/ci/test_architectural_invariants.py`). Lower layers never depend on disallowed upper layers:

| Tier | Layer Name | Modules | Responsibilities & Invariants |
| :---: | :--- | :--- | :--- |
| **Tier 0** | **External I/O Integrations** | `integrations/adb_client.py`, `integrations/adb_discovery.py`, `integrations/dokkandb/` | ADB transport/discovery, DokkanDB/DokkanInfo API, caching & fallback. Must NOT import `ui/`, `automation/`, `ai/`, `core.updater`, or `user_box.json` (only `core.system_tools` allowed). |
| **Tier 1** | **Pure Deterministic AI** | `ai/models/` (`skill_models.py`, …), `ai/parsers/`, `ai/catalogs/` (`support_catalog.py`, `tactical_dictionary.py`), `ai/combat/` (`leader_coverage.py`, …), `ai/solver/` (`leader_selection.py`, …), `ai/endgame/telemetry.py` | 100% pure, I/O-free team solving, combat simulation, mechanics parsing, and retry telemetry. Internal sublayers are strictly acyclic (`ai/models/` → `ai/combat/` → `ai/solver/`). Must NOT import `automation/`, `adb_client`, `cv2`, `core.i18n`, HTTP clients, perform file/network I/O, define global client singletons, or use lazy imports in `ai/combat/` or `ai/solver/`. |
| **Tier 2** | **Automation & Perception** | `automation/vision/`, `automation/scanner/`, `automation/tasks/`, `automation/endgame/`, `automation/stamina_meat.py`, `automation/team_formation.py` | OpenCV/RapidOCR screen state machine, box scanner, stateless farming tasks, and live endgame runner. `automation/tasks/` must never import `cv2`; `automation/` only imports leaf `core/` primitives (`core.system_tools`, `core.i18n`, never `core.bot_engine`, `core.catalogs`, `core.storage`, or `core.updater`) and whitelisted `ai/` DTOs/parsers (plus `ai/solver/` and `ai/endgame/` exclusively in `automation/endgame/`). |
| **Tier 3** | **Core Lifecycle & Primitives** | `core/bot_engine.py`, `core/catalogs/`, `core/storage/`, `core/system_tools.py`, `core/i18n.py`, `core/updater.py` | Task lifecycle, catalog sync (`core/catalogs/`), atomic JSON storage (`core/storage/`), update checks, and acyclic shared leaf primitives (`core/system_tools.py`, `core/i18n.py` — zero upward or sibling `core/` imports). Must NOT import `ui/` or `cv2`. |
| **Tier 4** | **Interactive Presentation** | `ui/cli.py`, `ui/wizards/`, `ui/panels.py`, `ui/briefing.py`, `ui/formatters.py`, `ui/report_formatters.py`, `ui/team_presentation.py` | Terminal CLI menus, Rich panels, and wizards. Must NOT import `integrations/`, ADB, `vision`, `game_state`, `cv2`, or internal `ai/parsers/`. |

---

## 3. Stateless Tick Loop & Invariant Guarantees

The application runtime maintains resilient execution across emulator freezes, app crashes, and network hiccups through strict invariant handling:

### Critical Invariants:
1. **Stateless-Per-Tick Farming Loop**:
   - `BotEngine` instantiates a stateless `BaseTask` (`eza_farm.py`, `link_level_farm.py` + `link_level_deck.py`, `stage_farm.py`).
   - Each tick captures a fresh frame via `ADBClient`, derives `GameState` via `StateDetector` + `screen_finders.py`, and executes the state handler without relying on fragile multi-tick assumptions.
2. **Frame Context Caching & Short-Circuit State Detection**:
   - Every detection tick runs inside `with vision.frame_context(screen):`, caching grayscale conversions and scaled image pyramids per frame to avoid redundant OpenCV work.
   - `StateDetector.detect()` evaluates critical interrupts (`STAMINA_EMPTY`, `NETWORK_ERROR`, `DATA_DOWNLOAD`, etc.) first and short-circuits along `_DEFAULT_ORDER`.
   - Latency is gated in `pr` and `release` by `tools/bench_vision.py` (synthetic 1080×2400 frames).
3. **Lazy RapidOCR Singleton (`SHARED_OCR_CACHE`)**:
   - RapidOCR ONNX Runtime sessions are lazily initialized once per process via `get_shared_ocr()` (`SHARED_OCR_CACHE`), preventing repeated model load overhead and memory bloat across scanner and farming ticks.
4. **Low-Latency Persistent ADB Shell & Discovery Separation**:
   - `ADBClient` maintains a persistent `adb shell` pipe for hot-path `tap_fast`, `tap_burst`, and `swipe` commands, falling back transparently to one-shot `adb` commands on `BrokenPipeError` / pipe failure.
   - Emulator auto-discovery, mDNS, wireless QR pairing (`segno`), and `scrcpy` launching are isolated in `integrations/adb_discovery.py` so transport hot paths remain lean and free of discovery overhead.
5. **Deterministic Solver Precomputation & `slots=True` Models**:
   - All domain dataclasses across `src/` use `slots=True` to minimize memory footprint and attribute lookup cost.
   - `DokkanConstraintSolver` precomputes `StageContext` and `SolveEvalCache` once per solve, turning leader-skill coverage checks (`LeaderSkillSpec`) into $O(1)$ set operations.
   - Latency and throughput are gated in `pr` and `release` by `tools/bench_solver.py` (synthetic box, rich-passive multi-phase boss box, and `calculate_damage_taken` throughput > 100,000 calcs/s).
6. **Pure `ai/` Layer & `automation/endgame/` Execution Boundary**:
   - `ai/` contains zero I/O, zero ADB/Vision imports, zero `BLE001` exemptions, and zero mutable global client singletons (`register_shared_*`/`get_shared_*` banned; `stats_engine.py` uses a bounded `OrderedDict` LRU cache with explicit `DokkanDBStatsProtocol` client injection). Internal sublayers are AST-acyclic (`ai/models/` → `ai/combat/` → `ai/solver/`) with zero lazy imports in `ai/combat/` and `ai/solver/` hot paths.
   - `automation/endgame/runner.py` (`EndgameRunner`), `navigation.py`, and `retry_policy.py` bridge the solver with live stage navigation and `automation/team_formation.py`, executing a deterministic post-defeat retry tree backed by `core/storage/memory.py` (`EpisodicMemory`) and `ai/endgame/telemetry.py`.
7. **Atomic Persistence & Corruption Safety**:
   - All persisted JSON, YAML, and binary files are written atomically via SSOT helpers (`atomic_write_json`, `atomic_write_yaml`, `atomic_write_bytes`) in `core/system_tools.py` (zero hand-rolled atomic writes outside `core/system_tools.py`).
   - Malformed JSON/YAML or invalid root structures never crash the engine silently: `OwnershipStore`, `EpisodicMemory`, and `BotEngine` back up corrupted files to `.bak` and reset cleanly, while `core/storage/box_store.py` enforces fail-fast `ValueError`/`TypeError` on corrupted box JSON.
8. **Automated AST, Hygiene & Size-Cap Enforcement (`test_architectural_invariants.py`)**:
   - Every Python module under `src/dokkan_scouter/` is statically gated in CI (`fast` tier): 5-layer import rules, leaf `core/` primitive isolation (`core/system_tools.py`, `core/i18n.py` zero upward/sibling imports; `automation/` banned from `core.bot_engine`, `core.catalogs`, `core.storage`, `core.updater`), `ai/` zero-I/O & internal acyclicity (`ai/models/` → `ai/combat/` → `ai/solver/`), zero `ai/` global client singletons or `ai/combat/`/`ai/solver/` lazy imports, zero hand-rolled atomic writes outside `core/system_tools.py`, mandatory `from __future__ import annotations`, `slots=True` on all `@dataclass` definitions, zero `# type: ignore` in `src/`, Pyright `reportUnknown*` strict on `ai/`, `core/`, and `integrations/`, `<= 1,000` LOC/file, `<= 350` LOC/function, global `S110`, zero `formatters.py` under `ai/`, zero `LEGACY_STAGE_ALIASES`, and AST-verified zero unused keys in `settings.yaml`.

---

## 4. The 4 Frozen Contracts

These four contracts are stable boundaries. Modifications require explicit compatibility verification and corresponding CI test updates.

### 4.1. Unified Atomic Persistence (`user_box.json`, `ownership.json`, `ai_memory.json`)
All persisted data files are resolved through `AppPaths` (`core/system_tools.py`), written atomically, and validated in the `fast`/`pr` tiers by `tests/ci/test_persistence_contracts.py`:

| File | Owner Module | Responsibility | Corruption Policy |
| :--- | :--- | :--- | :--- |
| **`user_box.json`** | `core/storage/box_store.py` | Scanned character inventory (`cards` list/metadata) | Fail-fast `ValueError`/`TypeError` on malformed JSON |
| **`ownership.json`** | `core/storage/ownership_store.py` | Owned card ID set for lazy box & solver filtering | Backs up to `.bak` and resets to empty store |
| **`ai_memory.json`** | `core/storage/memory.py` | Episodic winning-team & post-defeat retry history | Backs up to `.bak` and resets to empty memory |
| **`settings.yaml`** | `core/bot_engine.py` | User preferences, device config & normalized coords | Backs up to `.bak` and merges defaults cleanly |

### 4.2. User Configuration Contract (`assets/config/settings.yaml`)
Validated on every `fast` run by `test_settings_yaml_contract()`:
- **Required top-level sections**: `bot`, `device`, `farming`, `link_leveling`, `vision`, `endgame`.
- **Permanently pruned keys/sections**: `schema_version`, `ai`, `discord` (must never be reintroduced).
- **Normalized coordinates**: Touch coordinates (`box_confirm_coords`) are stored as `[0.0..1.0, 0.0..1.0]` ratios independent of screen resolution.

### 4.3. Localization & Vision Asset Contracts (`assets/locales/`, `assets/templates/glb/`)
- **English-Only Locale**: `assets/locales/en.yaml` is the sole interface locale.
- **Template Assets**: OpenCV templates under `assets/templates/glb/` are packaged into standalone distributions by `build_exe.py` and smoke-tested on Windows and macOS in `.github/workflows/release.yml`.

### 4.4. Standalone Packaging SSOT (`build_exe.py`) & Version Parity
- **`build_exe.py`**: Exclusive Single Source of Truth for PyInstaller standalone builds (`Dokkan-Scouter`); manual `.spec` files are forbidden. Release builds gate on `needs: [verify]` (`run_matrix.py --tier release --strict-sla`) before packaging and run binary `--help` + asset directory (`templates`, `locales`, `config`) smoke tests across Windows and macOS.
- **4-Way Version Parity**: `pyproject.toml`, `src/dokkan_scouter/_version.py` (`__version__`), `README.md` release badge, and `CHANGELOG.md` latest header must always match, enforced on every `fast` run by `tests/ci/test_version_parity.py`.

---

## 5. Dry-Run Test Harness & 4-Tier Testing Architecture

The codebase decouples domain logic and automation flows from physical Android emulators, wall-clock sleeps, and live HTTP APIs through a unified test harness in `tests/harness/`:

- **`FakeADBClient`**: In-memory `ADBProtocol` implementation recording taps, swipes, key events, and serving scripted frames without invoking `adb`.
- **`VirtualClock`**: Deterministic injectable clock eliminating real `time.sleep` delays in multi-tick farming, scanner, and endgame loops.
- **`FakeDokkanDBClient`**: Offline DokkanDB/DokkanInfo stub serving deterministic card, event, and multi-phase boss stage payloads with zero network I/O.
- **`fake_vision_frames`**: Synthetic 1080×2400 OpenCV frame builders (`create_synthetic_stamina_empty_frame`, `create_synthetic_results_frame`, `create_synthetic_battle_frame`, `create_synthetic_team_confirm_frame`, `paste_template_on_canvas`) for deterministic `Vision` / `StateDetector` verification.
- **`scenario_runner` (`FakeVision`, `FastSyntheticFrame`)**: High-level scenario harness driving multi-tick state transitions for farming tasks and `EndgameRunner` end-to-end flows.

### The 4-Tier Test Pyramid (`tools/run_matrix.py`)

To guarantee fast developer iteration alongside cross-OS CI stability, test execution is structured into four deterministic tiers orchestrated by `tools/run_matrix.py` (with non-benchmark steps running in parallel and CPU-sensitive benchmarks executing sequentially in isolation):

| Tier | Marker / Profile | Scope & Constraints | SLA (Local / CI) | Command |
| :--- | :--- | :--- | :---: | :--- |
| **Tier 1: Fast Track** | `fast` (`not slow and not ci`) | Ruff lint/format, Pyright `strict`, AST/version/persistence gates, and fast logical tests; zero network/ADB I/O. | **< 20s** / 60s | `uv run python tools/run_matrix.py --tier fast` |
| **Tier 2: PR Gate** | `pr` | `fast` + `bench_solver.py` + `bench_vision.py` + `build_exe.py --help` (run across Windows & macOS in CI). | **< 25s** / 90s | `uv run python tools/run_matrix.py --tier pr` |
| **Tier 3: Release Gate** | `release` (`ci` + `slow`) | `pr` + remaining `-m ci` release/artifact tests + `-m slow` multi-cycle E2E tests (run across Windows & macOS in CI and `.github/workflows/release.yml`). | **< 60s** / 180s | `uv run python tools/run_matrix.py --tier release` |
| **Tier 4: Soak (Opt-in)** | `soak` | Full pytest suite + seeded `fuzz_team_solver.py` + `fuzz_dokkandb_offline.py` + `audit_dokkandb_mechanics.py --strict`. | *Opt-in* | `uv run python tools/run_matrix.py --tier soak` |

---

## 6. Open Architectural Tensions & Trade-offs

1. **UI Template & Coordinate Fragility**: `automation/` relies on normalized coordinates (`settings.yaml`) and GLB OpenCV templates (`assets/templates/glb/`). While `Vision.frame_context(screen)` and `get_shared_ocr()` bound per-tick latency, major game UI updates still require refreshing template crops via `tools/template_helper.py`.
2. **External DokkanDB / DokkanInfo Upstream Drift**: Stage and card metadata depend on third-party JSON endpoints (`integrations/dokkandb/`). Local caching, `dokkaninfo_fallback.py`, and the `soak` mechanics auditor (`audit_dokkandb_mechanics.py --strict`) mitigate upstream changes without eliminating external schema risk.
3. **Scoped `BLE001` at I/O & Automation Boundaries**: Broad `except Exception` (`BLE001`) is restricted in `pyproject.toml` to I/O, automation, UI, and lifecycle boundaries (`automation/`, `integrations/`, `ui/`, `core/bot_engine.py`, `core/updater.py`, `__main__.py`) so transient emulator or network glitches are handled cleanly without masking bugs, while pure `ai/` enforces zero `BLE001`.
4. **Strict LOC Caps (`1,000` LOC/file, `350` LOC/function)**: Hard AST caps in `test_architectural_invariants.py` prevent unbounded god-modules and god-functions, trading occasional targeted helper extraction for predictable AI-friendly context windows.
5. **CLI/TUI Scope & Minimal Dependencies (`8` runtime + `4` dev)**: The application is intentionally scoped to a Rich/Questionary terminal interface with zero embedded web server or GUI framework, keeping the standalone PyInstaller bundle compact and dependencies minimal (`numpy`, `pyyaml`, `rich`, `opencv-python-headless`, `requests`, `questionary`, `rapidocr-onnxruntime`, `segno`).
