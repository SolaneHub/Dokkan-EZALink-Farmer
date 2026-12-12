# AI Agent & Developer Directives: Dokkan-Scouter

Imperative directives for LLMs and developers modifying this codebase. Zero ambiguity, zero fluff.

## 1. Development & Quality Commands

Always verify changes using [`uv`](https://github.com/astral-sh/uv). Never push unverified code.

- **4-Tier Verification Matrix (`tools/run_matrix.py`)**:
  - `uv run python tools/run_matrix.py --tier fast` *(SLA < 20.0s: ruff lint/format, pyright, AST/version/persistence gates, fast logical tests)*
  - `uv run python tools/run_matrix.py --tier pr` *(SLA < 25.0s: fast + `bench_solver.py` + `bench_vision.py` + `build_exe.py --help`)*
  - `uv run python tools/run_matrix.py --tier release` *(SLA < 60.0s: pr + CI invariant tests + slow E2E tests)*
  - `uv run python tools/run_matrix.py --tier soak` *(Opt-in: full suite + solver/DokkanDB fuzzers + `audit_dokkandb_mechanics.py --strict`)*
  - Add `--strict-sla` to fail the run if any tier exceeds its SLA budget.
- **Architecture Diagrams**:
  `uv run python tools/generate_diagrams.py` *(regenerates `docs/architecture_pipeline.svg`)*

## 2. Core Engineering Directives

1. **Radical Feature Parsimony (YAGNI)**: Reject speculative abstractions, unrequested config knobs, and legacy compatibility shims (`schema_version`, `LEGACY_STAGE_ALIASES`, and deprecated `ai`/`discord` config sections are permanently pruned).
2. **5-Layer Architectural Hierarchy (AST-Enforced)**: Lower layers never import disallowed upper layers (`tests/ci/test_architectural_invariants.py`):
   - Tier 0 (`integrations/`): `adb_client`, `adb_discovery`, `dokkandb/` (`client`, `stage_queries`, `card_queries`, `stage_parser`, `dokkaninfo_fallback`, `cache`)
   - Tier 1 (`ai/`): `models/` (`skill_models`, …), `parsers/` (`skill_parser_state`, …), `catalogs/` (`support_catalog`, `tactical_dictionary`), `combat/` (`leader_coverage`, …), `solver/` (`leader_selection`, `gimmick_rules`, `scoring_profiles`, …), `endgame/` (`telemetry`) — 100% pure & I/O-free, internally acyclic (`models/` → `parsers/` → `catalogs/` → `combat/` → `solver/` → `endgame/`), zero global client singletons (`stats_engine.py` uses bounded LRU + explicit client injection), zero lazy imports in `combat/` and `solver/`.
   - Tier 2 (`automation/`): `vision/`, `scanner/`, `tasks/`, `endgame/` (`runner`, `navigation`, `retry_policy`), `stamina_meat`, `team_formation` — may only import acyclic leaf `core/` primitive (`core.system_tools`), never `core.bot_engine`/`catalogs`/`storage`/`updater`.
   - Tier 3 (`core/`): `bot_engine`, `catalogs/` (`boss_catalog`, `category_catalog`, `syncer`), `storage/` (`box_store`, `ownership_store`, `memory`), `system_tools`, `updater` (`system_tools` is an acyclic leaf primitive with zero upward/sibling `core/` imports).
   - Tier 4 (`ui/`): `cli`, `wizards/`, `panels`, `briefing`, `formatters`, `report_formatters`, `team_presentation`
3. **Resource-Critical Loop Protection**:
   - *Frame Caching*: Wrap every screen tick in `Vision.frame_context(screen)` so grayscale conversions and scaled pyramids are cached; short-circuit `StateDetector` on critical interrupts and `_DEFAULT_ORDER`.
   - *Zero Global Singletons in `ai/`*: Never define `register_shared_*`/`get_shared_*` in `ai/`; inject clients explicitly (e.g., `DokkanDBStatsProtocol` in `stats_engine.py` with bounded LRU cache) and keep `ai/combat/` and `ai/solver/` free of lazy imports.
   - *Solver Precomputation*: Keep `DokkanConstraintSolver` precomputing `StageContext` and `SolveEvalCache` once per solve (`LeaderSkillSpec` O(1) set operations) with `slots=True` dataclasses.
   - *Stateless Ticks & Persistent Shell*: Keep `automation/tasks/` stateless across ticks so each tick derives `GameState` from a fresh frame; keep `ADBClient` persistent shell hot path (`tap_fast`, `tap_burst`, `swipe`) free of extra wrappers.
4. **Dry-Run & Integration-First**: Test observable contracts via `tests/harness/` (`FakeADBClient`, `VirtualClock`, `FakeDokkanDBClient`, `fake_vision_frames`, `scenario_runner`).
5. **Hard Stop on Semi-Reversible Choices**: Never add dependencies to `pyproject.toml` (8 runtime + 4 dev) without explicit justification, break atomic persistence contracts (`user_box.json`, `ownership.json`, `ai_memory.json`, `settings.yaml`), or diverge version parity (`pyproject.toml`, `_version.py`, `README.md`, `CHANGELOG.md`).
6. **Zero Suppressed Warnings, AST Gates & 2-OS Verification**: 100% Pyright `strict` (`reportUnknown*` strict on all of `src/dokkan_scouter/`) and Ruff `ALL` compliance (`S110` active globally in `src/`). Zero `# type: ignore` in `src/`, avoid unmotivated `# noqa`, no manual `.spec` or re-export shims, enforce `<= 1,000` LOC/file, `<= 350` LOC/function, `ai/` zero-I/O, `ai/` internal DAG acyclicity (`models/` → `parsers/` → `catalogs/` → `combat/` → `solver/` → `endgame/`), zero `ai/` global singletons or `ai/combat/`/`ai/solver/` lazy imports, zero hand-rolled atomic writes outside `core/system_tools.py` (`atomic_write_json`, `atomic_write_yaml`, `atomic_write_bytes`), mandatory `from __future__ import annotations`, leaf-only `core/` imports from `automation/`, `settings.yaml` AST key usage, ban on reintroducing `core/i18n.py` / `assets/locales/`, and zero `LEGACY_STAGE_ALIASES` (`tests/ci/test_architectural_invariants.py`), verified across `windows` and `macos` in CI/Release.

## 3. Code Conventions

- **Python 3.12+**: `from __future__ import annotations`, PEP 695 `type` aliases, built-in generics (`list[str]`, `dict[str, Any]`), union syntax (`X | None`), `slots=True` dataclasses, and typed `Protocol` interfaces (`VisionProtocol`, `ADBProtocol`, `BotEngineProtocol`).
- **Cross-Platform Primitives & Formatting**: Route atomic file writes, path resolution, and OS helpers through `core/system_tools.py`; enforce LF (`\n`) via `.gitattributes` and 100-character max line length via Ruff.
