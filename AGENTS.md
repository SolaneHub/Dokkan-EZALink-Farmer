# AI Agent & Developer Directives: Dokkan-EZALink-Farmer

Imperative directives for LLMs and developers modifying this codebase. Zero ambiguity, zero fluff.

## 1. Development & Quality Commands

Always verify changes using [`uv`](https://github.com/astral-sh/uv). Never push unverified code.

- **Verification Matrix (`tools/run_matrix.py`)**:
  - `uv run python tools/run_matrix.py --tier fast` *(Ruff lint, Ruff format, Pyright, fast logical unit tests)*
  - `uv run python tools/run_matrix.py --tier pr` *(fast + `tools/bench_solver.py` + packaging smoke check)*
  - `uv run python tools/run_matrix.py --tier release` *(pr + CI invariant tests + slow E2E tests)*
  - `uv run python tools/run_matrix.py --tier soak` *(Opt-in: slow E2E & fuzz/soak tests)*
  - Add `--strict-sla` to fail the run if any tier exceeds its SLA budget.

## 2. Core Engineering Directives

1. **Radical Feature Parsimony (YAGNI)**: Reject speculative abstractions, unrequested config knobs, and redundant shims. Keep `pyproject.toml` dependencies minimal and justified.
2. **5-Layer Architectural Separation (See `ARCHITECTURE.md`)**:
   - `ui/`: Interactive CLI menus, Rich panels, wizards (`ui/cli.py`, `ui/wizards/`, `ui/panels.py`, `ui/briefing.py`). Must NOT depend on direct ADB taps or OpenCV/OCR internals.
   - `core/`: Lifecycle, task dispatch, config/paths, i18n, updater (`core/bot_engine.py`, `core/system_tools.py`, `core/i18n.py`, `core/updater.py`).
   - `ai/`: Deterministic team solving, passive/skill parsing, endgame retry (`ai/models/`, `ai/parsers/`, `ai/catalogs/`, `ai/combat/`, `ai/solver/`, `ai/endgame/`). Keep all pure `ai/` subpackages 100% pure — never import `ADBClient` or `Vision` outside `ai/endgame/`.
   - `automation/`: Screen state machine, template matching, OCR, box scanner, stateless-per-tick tasks (`automation/vision/`, `automation/scanner/`, `automation/tasks/`).
   - `integrations/`: External I/O (`integrations/adb_client.py`, `integrations/dokkandb/`).
3. **Performance & Resource Protection**:
   - Reuse `Vision.frame_context(screen)` per tick so grayscale conversions and scaled pyramids are cached.
   - Lazily initialize RapidOCR once via `get_shared_ocr()` (`SHARED_OCR_CACHE`).
   - Keep `DokkanConstraintSolver` precomputing `StageContext` and `SolveEvalCache` once per solve.
   - Keep `tasks/` stateless across ticks so `auto_restart_app` recovers cleanly from any `GameState`.
4. **Dry-Run & Harness-First Testing**: Test observable contracts via `tests/harness/` (`FakeADBClient`, `VirtualClock`, `FakeDokkanDBClient`, `fake_vision_frames`, `scenario_runner`).
5. **Zero Suppressed Warnings & Strict Typing**: 100% Pyright `strict` compliance and Ruff `ALL` compliance (as configured in `pyproject.toml`, with `S110` active globally in `src/`). Zero `# type: ignore` in `src/`, and avoid unmotivated `# noqa`.
6. **Size & Boundary Gates**: Enforce `<= 1,000` LOC per file and `<= 350` LOC per function/method across `src/` (`tests/ci/test_architectural_invariants.py`).

## 3. Code Conventions

- **Python 3.12+**: `from __future__ import annotations`, built-in generics (`list[str]`, `dict[str, Any]`), union syntax (`X | None`), and typed `Protocol` interfaces (`VisionProtocol`, `ADBProtocol`, `BotEngineProtocol`).
- **Line Endings**: LF (`\n`) enforced via `.gitattributes`.
- **Version Parity**: `pyproject.toml`, `src/dokkan_eza_link_farmer/_version.py` (`__version__`), `README.md` release badge, and `CHANGELOG.md` latest header must always match (enforced by `tests/ci/test_version_parity.py`).
