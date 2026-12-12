"""CI tests validating architectural invariants across src/dokkan_scouter."""

from __future__ import annotations

import ast
from pathlib import Path
from typing import Any

import pytest
import yaml

pytestmark = pytest.mark.ci

SRC_DIR = Path(__file__).resolve().parents[2] / "src" / "dokkan_scouter"


def _extract_imported_modules(py_file: Path) -> set[str]:
    """Return all imported module names from a Python source file, resolving relative imports."""
    tree = ast.parse(py_file.read_text(encoding="utf-8"), filename=str(py_file))
    package_parts = py_file.relative_to(SRC_DIR.parent).with_suffix("").parts[:-1]
    imported: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                imported.add(alias.name)
        elif isinstance(node, ast.ImportFrom):
            if node.level > 0:
                up = node.level - 1
                if up <= len(package_parts):
                    base_parts = package_parts[: len(package_parts) - up]
                    if node.module:
                        imported.add(".".join((*base_parts, node.module)))
                    else:
                        for alias in node.names:
                            imported.add(".".join((*base_parts, alias.name)))
            elif node.module:
                imported.add(node.module)
    return imported


def test_all_src_files_ast_parseable() -> None:
    """Verify that every Python file in src/dokkan_scouter can be parsed via ast.parse."""
    py_files = list(SRC_DIR.rglob("*.py"))
    assert py_files, "No python files found in src/dokkan_scouter"
    for py_file in py_files:
        tree = ast.parse(py_file.read_text(encoding="utf-8"), filename=str(py_file))
        assert isinstance(tree, ast.Module)


def test_pure_ai_layer_isolation() -> None:
    """Verify ai/ never imports automation/, integrations.adb_client, or cv2."""
    ai_dir = SRC_DIR / "ai"
    for py_file in ai_dir.rglob("*.py"):
        imported = _extract_imported_modules(py_file)
        forbidden = [
            mod
            for mod in imported
            if mod == "cv2"
            or mod.startswith(
                (
                    "cv2.",
                    "dokkan_scouter.automation",
                    "dokkan_scouter.integrations.adb_client",
                )
            )
            or "adb_client" in mod
        ]
        rel = py_file.relative_to(SRC_DIR)
        assert not forbidden, f"{rel} must remain pure, found forbidden imports: {forbidden}"


def test_integrations_layer_isolation() -> None:
    """Verify integrations/ does not import ui/, automation/, ai/, or core.updater.

    Only core.system_tools is allowed across integrations/.
    """
    integrations_dir = SRC_DIR / "integrations"
    for py_file in integrations_dir.rglob("*.py"):
        imported = _extract_imported_modules(py_file)
        forbidden: list[str] = []
        for mod in imported:
            if mod.startswith(
                (
                    "dokkan_scouter.ui",
                    "dokkan_scouter.automation",
                    "dokkan_scouter.ai",
                    "dokkan_scouter.core.updater",
                )
            ):
                forbidden.append(mod)
            elif mod.startswith("dokkan_scouter.core"):
                allowed_core = ("dokkan_scouter.core.system_tools",)
                if not mod.startswith(allowed_core):
                    forbidden.append(mod)
        assert not forbidden, f"{py_file.name} violates integrations/ boundary: {forbidden}"
        if py_file.as_posix().endswith("integrations/dokkandb/client.py"):
            source = py_file.read_text(encoding="utf-8")
            assert "get_user_box_path" not in source, (
                "integrations/dokkandb/client.py must not reference get_user_box_path"
            )


def test_core_layer_does_not_import_ui() -> None:
    """Verify core/ does not depend on ui/."""
    core_dir = SRC_DIR / "core"
    for py_file in core_dir.rglob("*.py"):
        imported = _extract_imported_modules(py_file)
        forbidden = [mod for mod in imported if mod.startswith("dokkan_scouter.ui")]
        assert not forbidden, f"{py_file.name} imports UI modules: {forbidden}"


def test_core_layer_does_not_import_cv2() -> None:
    """Verify core/ never imports cv2 directly (image I/O belongs in automation/vision.py)."""
    core_dir = SRC_DIR / "core"
    for py_file in core_dir.rglob("*.py"):
        imported = _extract_imported_modules(py_file)
        forbidden = [mod for mod in imported if mod == "cv2" or mod.startswith("cv2.")]
        assert not forbidden, f"{py_file.name} imports forbidden cv2 module: {forbidden}"


def test_ai_layer_does_not_import_http_clients() -> None:
    """Verify ai/ never imports HTTP client libraries (requests, urllib.request, httpx, aiohttp)."""
    ai_dir = SRC_DIR / "ai"
    forbidden_roots = ("requests", "urllib.request", "httpx", "aiohttp")
    for py_file in ai_dir.rglob("*.py"):
        imported = _extract_imported_modules(py_file)
        forbidden = [
            mod
            for mod in imported
            if mod == "urllib"
            or any(mod == root or mod.startswith(f"{root}.") for root in forbidden_roots)
        ]
        rel = py_file.relative_to(SRC_DIR)
        assert not forbidden, f"{rel} imports forbidden HTTP client modules: {forbidden}"


def test_automation_tasks_do_not_import_cv2() -> None:
    """Verify automation/tasks/*.py never imports cv2 directly."""
    tasks_dir = SRC_DIR / "automation" / "tasks"
    for py_file in tasks_dir.glob("*.py"):
        imported = _extract_imported_modules(py_file)
        forbidden = [mod for mod in imported if mod == "cv2" or mod.startswith("cv2.")]
        rel = py_file.relative_to(SRC_DIR)
        assert not forbidden, f"{rel} imports forbidden cv2 module: {forbidden}"


def test_ui_layer_does_not_import_low_level_internals() -> None:
    """Verify ui/ does not import adb_client, vision, game_state, or cv2."""
    ui_dir = SRC_DIR / "ui"
    for py_file in ui_dir.rglob("*.py"):
        imported = _extract_imported_modules(py_file)
        forbidden = [
            mod
            for mod in imported
            if mod == "cv2"
            or mod.startswith(
                (
                    "dokkan_scouter.integrations.adb_client",
                    "dokkan_scouter.automation.vision",
                    "dokkan_scouter.automation.vision.game_state",
                )
            )
        ]
        assert not forbidden, f"{py_file.name} imports forbidden low-level modules: {forbidden}"


def test_ui_layer_does_not_import_integrations() -> None:
    """Verify ui/ never imports any dokkan_scouter.integrations.* module."""
    ui_dir = SRC_DIR / "ui"
    for py_file in ui_dir.rglob("*.py"):
        imported = _extract_imported_modules(py_file)
        forbidden = [
            mod
            for mod in imported
            if mod == "dokkan_scouter.integrations"
            or mod.startswith("dokkan_scouter.integrations.")
        ]
        assert not forbidden, f"{py_file.name} imports integrations modules: {forbidden}"


def test_ui_layer_does_not_import_ai_parsers_and_no_ai_formatters() -> None:
    """Verify ui/ never imports low-level AI parsers and no formatters.py exists under ai/."""
    ai_formatters = [
        p.relative_to(SRC_DIR).as_posix() for p in (SRC_DIR / "ai").rglob("formatters.py")
    ]
    assert not ai_formatters, (
        f"formatters.py must not exist in ai/; presentation formatting belongs in ui/: {ai_formatters}"
    )
    forbidden_prefixes = ("dokkan_scouter.ai.parsers",)
    ui_dir = SRC_DIR / "ui"
    for py_file in ui_dir.rglob("*.py"):
        imported = _extract_imported_modules(py_file)
        forbidden = [
            mod
            for mod in imported
            if any(mod == prefix or mod.startswith(f"{prefix}.") for prefix in forbidden_prefixes)
        ]
        rel = py_file.relative_to(SRC_DIR)
        assert not forbidden, f"{rel} imports forbidden AI parser modules: {forbidden}"


def test_no_i18n_layer_or_locales() -> None:
    """Verify core/i18n.py, assets/locales/, and any dokkan_scouter.core.i18n imports are absent."""
    assert not (SRC_DIR / "core" / "i18n.py").exists(), "core/i18n.py must be removed"
    assert not (SRC_DIR / "assets" / "locales").exists(), "assets/locales/ must be removed"
    for py_file in SRC_DIR.rglob("*.py"):
        imported = _extract_imported_modules(py_file)
        forbidden = [
            mod
            for mod in imported
            if mod == "dokkan_scouter.core.i18n" or mod.startswith("dokkan_scouter.core.i18n.")
        ]
        rel = py_file.relative_to(SRC_DIR)
        assert not forbidden, f"{rel} imports forbidden i18n module: {forbidden}"


def test_automation_layer_isolation() -> None:
    """Verify automation/ only imports whitelisted ai/ modules."""
    allowed_ai = (
        "dokkan_scouter.ai.models.card_models",
        "dokkan_scouter.ai.models.art_variants",
        "dokkan_scouter.ai.parsers.dokkandb_parser",
    )
    allowed_endgame_ai = (
        "dokkan_scouter.ai.solver",
        "dokkan_scouter.ai.models",
        "dokkan_scouter.ai.catalogs",
        "dokkan_scouter.ai.endgame",
    )
    automation_dir = SRC_DIR / "automation"
    endgame_dir = automation_dir / "endgame"
    for py_file in automation_dir.rglob("*.py"):
        imported = _extract_imported_modules(py_file)
        whitelist = allowed_endgame_ai if endgame_dir in py_file.parents else allowed_ai
        forbidden = [
            mod
            for mod in imported
            if mod.startswith("dokkan_scouter.ai") and not mod.startswith(whitelist)
        ]
        rel = py_file.relative_to(SRC_DIR)
        assert not forbidden, f"{rel} imports non-whitelisted ai/ modules: {forbidden}"


def _flatten_yaml_keys(data: dict[str, Any], prefix: str = "") -> set[str]:
    """Flatten nested dictionary keys into dot-separated strings."""
    keys: set[str] = set()
    for key, value in data.items():
        full_key = f"{prefix}.{key}" if prefix else str(key)
        if isinstance(value, dict):
            keys.update(_flatten_yaml_keys(value, full_key))
        else:
            keys.add(full_key)
    return keys


def test_settings_yaml_contract() -> None:
    """Verify assets/config/settings.yaml is valid YAML with expected sections and no removed ones."""
    settings_path = SRC_DIR / "assets" / "config" / "settings.yaml"
    data = yaml.safe_load(settings_path.read_text(encoding="utf-8"))
    assert isinstance(data, dict), "settings.yaml must be a mapping"
    expected_sections = {
        "bot",
        "device",
        "farming",
        "link_leveling",
        "vision",
        "endgame",
    }
    missing = sorted(expected_sections - data.keys())
    assert not missing, f"settings.yaml missing expected sections: {missing}"
    removed_sections = {"ai", "discord", "language"}
    present_removed = sorted(removed_sections & data.keys())
    assert not present_removed, f"settings.yaml contains removed sections: {present_removed}"


_DEFAULT_MAX_LOC = 1000
_MAX_FUNCTION_LOC = 350


def test_no_unbounded_god_modules() -> None:
    """Enforce a hard 1000-LOC cap on all src/dokkan_scouter modules."""
    py_files = sorted(SRC_DIR.rglob("*.py"))
    assert py_files, "No python files found in src/dokkan_scouter"

    violations: list[str] = []
    for py_file in py_files:
        rel = py_file.relative_to(SRC_DIR).as_posix()
        loc = len(py_file.read_text(encoding="utf-8").splitlines())
        if loc > _DEFAULT_MAX_LOC:
            violations.append(f"{rel}: {loc} LOC > ceiling {_DEFAULT_MAX_LOC}")

    assert not violations, "Unbounded god-module LOC violations:\n" + "\n".join(violations)


def test_no_unbounded_god_functions() -> None:
    """Enforce a hard 350-LOC cap on every function in src/dokkan_scouter."""
    py_files = sorted(SRC_DIR.rglob("*.py"))
    assert py_files, "No python files found in src/dokkan_scouter"

    violations: list[str] = []
    for py_file in py_files:
        rel = py_file.relative_to(SRC_DIR).as_posix()
        tree = ast.parse(py_file.read_text(encoding="utf-8"), filename=str(py_file))
        for node in ast.walk(tree):
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.end_lineno:
                loc = node.end_lineno - node.lineno + 1
                if loc > _MAX_FUNCTION_LOC:
                    violations.append(
                        f"{rel}:{node.lineno} {node.name}(): {loc} LOC > ceiling {_MAX_FUNCTION_LOC}"
                    )

    assert not violations, "Unbounded god-function LOC violations:\n" + "\n".join(violations)


def test_pure_ai_has_zero_io_and_zero_upper_or_integration_imports() -> None:
    """Verify ai/ has zero I/O calls and zero upper-layer or integration imports."""
    ai_dir = SRC_DIR / "ai"
    forbidden_prefixes = (
        "dokkan_scouter.integrations",
        "dokkan_scouter.core",
        "dokkan_scouter.automation",
        "dokkan_scouter.ui",
        "requests",
        "urllib",
        "httpx",
        "aiohttp",
        "shutil",
        "subprocess",
        "socket",
        "sqlite3",
    )
    forbidden_path_methods = frozenset(
        {"open", "read_text", "write_text", "read_bytes", "write_bytes"}
    )
    forbidden_os_methods = frozenset({"system", "popen"})
    violations: list[str] = []
    for py_file in sorted(ai_dir.rglob("*.py")):
        rel = py_file.relative_to(SRC_DIR).as_posix()
        imported = _extract_imported_modules(py_file)
        bad_imports = [
            mod
            for mod in sorted(imported)
            if any(mod == prefix or mod.startswith(f"{prefix}.") for prefix in forbidden_prefixes)
        ]
        if bad_imports:
            violations.append(f"{rel}: forbidden imports {bad_imports}")

        tree = ast.parse(py_file.read_text(encoding="utf-8"), filename=str(py_file))
        for node in ast.walk(tree):
            if not isinstance(node, ast.Call):
                continue
            if isinstance(node.func, ast.Name) and node.func.id == "open":
                violations.append(f"{rel}:{node.lineno}: forbidden open() call")
            elif isinstance(node.func, ast.Attribute):
                if node.func.attr in forbidden_path_methods:
                    violations.append(f"{rel}:{node.lineno}: forbidden .{node.func.attr}() call")
                elif (
                    isinstance(node.func.value, ast.Name)
                    and node.func.value.id == "os"
                    and node.func.attr in forbidden_os_methods
                ):
                    violations.append(f"{rel}:{node.lineno}: forbidden os.{node.func.attr}() call")

    assert not violations, "ai/ purity violations:\n" + "\n".join(violations)


def _is_dataclass_decorator(dec: ast.expr) -> bool:
    if isinstance(dec, ast.Name):
        return dec.id == "dataclass"
    if isinstance(dec, ast.Attribute):
        return dec.attr == "dataclass"
    if isinstance(dec, ast.Call):
        return _is_dataclass_decorator(dec.func)
    return False


def _has_slots_true(dec: ast.expr) -> bool:
    if not isinstance(dec, ast.Call):
        return False
    return any(
        kw.arg == "slots" and isinstance(kw.value, ast.Constant) and kw.value.value is True
        for kw in dec.keywords
    )


def test_all_src_dataclasses_use_slots() -> None:
    """Verify every @dataclass in src/dokkan_scouter/ specifies slots=True."""
    violations: list[str] = []
    for py_file in sorted(SRC_DIR.rglob("*.py")):
        rel = py_file.relative_to(SRC_DIR).as_posix()
        tree = ast.parse(py_file.read_text(encoding="utf-8"), filename=str(py_file))
        for node in ast.walk(tree):
            if isinstance(node, ast.ClassDef):
                violations.extend(
                    f"{rel}:{node.lineno} {node.name} missing slots=True"
                    for dec in node.decorator_list
                    if _is_dataclass_decorator(dec) and not _has_slots_true(dec)
                )

    assert not violations, "Dataclass slots=True violations:\n" + "\n".join(violations)


def test_no_type_ignore_in_src() -> None:
    """Verify no file in src/dokkan_scouter/ contains '# type: ignore'."""
    violations: list[str] = []
    for py_file in sorted(SRC_DIR.rglob("*.py")):
        rel = py_file.relative_to(SRC_DIR).as_posix()
        for lineno, line in enumerate(py_file.read_text(encoding="utf-8").splitlines(), start=1):
            if "# type: ignore" in line:
                violations.append(f"{rel}:{lineno}")

    assert not violations, "Forbidden '# type: ignore' found in src/:\n" + "\n".join(violations)


def test_ui_layer_does_not_import_automation() -> None:
    """Verify ui/ never imports dokkan_scouter.automation."""
    ui_dir = SRC_DIR / "ui"
    violations: list[str] = []
    for py_file in sorted(ui_dir.rglob("*.py")):
        rel = py_file.relative_to(SRC_DIR).as_posix()
        imported = _extract_imported_modules(py_file)
        bad = [
            mod
            for mod in sorted(imported)
            if mod == "dokkan_scouter.automation" or mod.startswith("dokkan_scouter.automation.")
        ]
        if bad:
            violations.append(f"{rel}: {bad}")

    assert not violations, "ui/ imports automation/:\n" + "\n".join(violations)


def test_settings_yaml_has_no_unused_keys() -> None:
    """Verify every leaf key in settings.yaml appears in src/dokkan_scouter/ Python sources."""
    settings_path = SRC_DIR / "assets" / "config" / "settings.yaml"
    data = yaml.safe_load(settings_path.read_text(encoding="utf-8"))
    assert isinstance(data, dict), "settings.yaml must be a mapping"

    flattened = _flatten_yaml_keys(data)
    leaf_keys = {k.rsplit(".", 1)[-1] for k in flattened}
    src_str_literals: set[str] = set()
    for py_file in SRC_DIR.rglob("*.py"):
        tree = ast.parse(py_file.read_text(encoding="utf-8"), filename=str(py_file))
        for node in ast.walk(tree):
            if isinstance(node, ast.Constant) and isinstance(node.value, str):
                src_str_literals.add(node.value)
    unused = sorted(key for key in leaf_keys if key not in src_str_literals)
    assert not unused, f"Unused leaf keys in settings.yaml: {unused}"


def test_no_legacy_stage_aliases_in_src() -> None:
    """Verify LEGACY_STAGE_ALIASES is not reintroduced anywhere in src/dokkan_scouter/."""
    violations = [
        str(py_file.relative_to(SRC_DIR))
        for py_file in SRC_DIR.rglob("*.py")
        if "LEGACY_STAGE_ALIASES" in py_file.read_text(encoding="utf-8")
    ]
    assert not violations, f"LEGACY_STAGE_ALIASES reintroduced in: {violations}"


def test_automation_only_imports_leaf_core_primitives() -> None:
    """Verify automation/ only imports core.system_tools from core/."""
    automation_dir = SRC_DIR / "automation"
    allowed_core = ("dokkan_scouter.core.system_tools",)
    violations: list[str] = []
    for py_file in automation_dir.rglob("*.py"):
        imported = _extract_imported_modules(py_file)
        bad = sorted(
            mod
            for mod in imported
            if (mod == "dokkan_scouter.core" or mod.startswith("dokkan_scouter.core."))
            and not any(mod == a or mod.startswith(f"{a}.") for a in allowed_core)
        )
        if bad:
            violations.append(f"{py_file.relative_to(SRC_DIR)}: {bad}")
    assert not violations, "automation/ imports non-leaf core modules:\n" + "\n".join(violations)


def test_core_leaf_primitives_have_zero_upward_imports() -> None:
    """Verify core/system_tools.py has zero upward or sibling core imports."""
    leaf_files = (SRC_DIR / "core" / "system_tools.py",)
    forbidden_prefixes = (
        "dokkan_scouter.automation",
        "dokkan_scouter.ai",
        "dokkan_scouter.integrations",
        "dokkan_scouter.ui",
        "dokkan_scouter.core.bot_engine",
        "dokkan_scouter.core.catalogs",
        "dokkan_scouter.core.storage",
        "dokkan_scouter.core.updater",
    )
    violations: list[str] = []
    for py_file in leaf_files:
        imported = _extract_imported_modules(py_file)
        bad = sorted(
            mod
            for mod in imported
            if any(mod == p or mod.startswith(f"{p}.") for p in forbidden_prefixes)
        )
        if bad:
            violations.append(f"{py_file.relative_to(SRC_DIR)}: {bad}")
    assert not violations, "core leaf primitives have forbidden imports:\n" + "\n".join(violations)


def test_ai_internal_sublayer_acyclic() -> None:
    """Verify ai/ subpackages form a strict DAG: models -> parsers -> catalogs -> combat -> solver -> endgame."""
    rules: tuple[tuple[Path, tuple[str, ...]], ...] = (
        (
            SRC_DIR / "ai" / "models",
            (
                "dokkan_scouter.ai.parsers",
                "dokkan_scouter.ai.catalogs",
                "dokkan_scouter.ai.combat",
                "dokkan_scouter.ai.solver",
                "dokkan_scouter.ai.endgame",
            ),
        ),
        (
            SRC_DIR / "ai" / "parsers",
            (
                "dokkan_scouter.ai.catalogs",
                "dokkan_scouter.ai.combat",
                "dokkan_scouter.ai.solver",
                "dokkan_scouter.ai.endgame",
            ),
        ),
        (
            SRC_DIR / "ai" / "catalogs",
            (
                "dokkan_scouter.ai.combat",
                "dokkan_scouter.ai.solver",
                "dokkan_scouter.ai.endgame",
            ),
        ),
        (
            SRC_DIR / "ai" / "combat",
            (
                "dokkan_scouter.ai.solver",
                "dokkan_scouter.ai.endgame",
            ),
        ),
        (
            SRC_DIR / "ai" / "solver",
            ("dokkan_scouter.ai.endgame",),
        ),
    )
    violations: list[str] = []
    for sub_dir, forbidden_prefixes in rules:
        if not sub_dir.exists():
            continue
        for py_file in sub_dir.rglob("*.py"):
            imported = _extract_imported_modules(py_file)
            bad = sorted(
                mod
                for mod in imported
                if any(mod == p or mod.startswith(f"{p}.") for p in forbidden_prefixes)
            )
            if bad:
                violations.append(f"{py_file.relative_to(SRC_DIR)}: {bad}")
    assert not violations, "ai/ internal sublayer dependency violation:\n" + "\n".join(violations)


def test_ai_has_no_global_client_singletons_or_hotpath_lazy_imports() -> None:
    """Verify ai/ has no register_shared_*/get_shared_* functions and ai/combat/ + ai/solver/ have no lazy imports."""
    ai_dir = SRC_DIR / "ai"
    combat_dir = ai_dir / "combat"
    solver_dir = ai_dir / "solver"
    singleton_violations: list[str] = []
    lazy_import_violations: list[str] = []

    for py_file in ai_dir.rglob("*.py"):
        tree = ast.parse(py_file.read_text(encoding="utf-8"), filename=str(py_file))
        rel = py_file.relative_to(SRC_DIR)
        is_hotpath_pkg = py_file.is_relative_to(combat_dir) or py_file.is_relative_to(solver_dir)

        for node in ast.walk(tree):
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                if node.name.startswith(("register_shared_", "get_shared_")):
                    singleton_violations.append(f"{rel}: {node.name}")
                if is_hotpath_pkg:
                    lazy_import_violations.extend(
                        f"{rel}: {node.name} (line {child.lineno})"
                        for child in ast.walk(node)
                        if isinstance(child, (ast.Import, ast.ImportFrom))
                    )

    assert not singleton_violations, "ai/ must not define global client singletons:\n" + "\n".join(
        singleton_violations
    )
    assert not lazy_import_violations, (
        "ai/combat/ and ai/solver/ must not contain lazy imports inside functions:\n"
        + "\n".join(lazy_import_violations)
    )


def test_no_raw_tempfile_writes_outside_system_tools() -> None:
    """Verify tempfile.mkstemp and tempfile.NamedTemporaryFile are only used in core/system_tools.py."""
    allowed_files = {
        (SRC_DIR / "core" / "system_tools.py").resolve(),
        (SRC_DIR / "core" / "updater.py").resolve(),
    }
    forbidden_names = frozenset({"mkstemp", "NamedTemporaryFile"})
    violations: list[str] = []

    for py_file in sorted(SRC_DIR.rglob("*.py")):
        if py_file.resolve() in allowed_files:
            continue
        rel = py_file.relative_to(SRC_DIR).as_posix()
        tree = ast.parse(py_file.read_text(encoding="utf-8"), filename=str(py_file))
        for node in ast.walk(tree):
            if (
                isinstance(node, ast.ImportFrom)
                and node.module == "tempfile"
                and any(alias.name in forbidden_names for alias in node.names)
            ):
                bad_names = [a.name for a in node.names if a.name in forbidden_names]
                violations.append(f"{rel}:{node.lineno}: from tempfile import {bad_names}")
            elif (
                isinstance(node, ast.Attribute)
                and isinstance(node.value, ast.Name)
                and node.value.id == "tempfile"
                and node.attr in forbidden_names
            ):
                violations.append(f"{rel}:{node.lineno}: tempfile.{node.attr}")

    assert not violations, (
        "Raw tempfile atomic-write primitives must live exclusively in core/system_tools.py:\n"
        + "\n".join(violations)
    )


def test_src_modules_import_future_annotations() -> None:
    """Verify all src/dokkan_scouter/**/*.py modules (except __init__.py <= 10 LOC) import future annotations."""
    violations: list[str] = []

    for py_file in sorted(SRC_DIR.rglob("*.py")):
        source = py_file.read_text(encoding="utf-8")
        if py_file.name == "__init__.py" and len(source.splitlines()) <= 10:
            continue
        tree = ast.parse(source, filename=str(py_file))
        has_future_annotations = any(
            isinstance(node, ast.ImportFrom)
            and node.module == "__future__"
            and any(alias.name == "annotations" for alias in node.names)
            for node in tree.body
        )
        if not has_future_annotations:
            violations.append(py_file.relative_to(SRC_DIR).as_posix())

    assert not violations, (
        "All src/dokkan_scouter modules (excluding __init__.py <= 10 LOC) must include "
        "`from __future__ import annotations`:\n" + "\n".join(violations)
    )
