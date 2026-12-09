"""CI tests validating architectural invariants across src/dokkan_eza_link_farmer."""

from __future__ import annotations

import ast
from pathlib import Path
from typing import Any

import pytest
import yaml

pytestmark = pytest.mark.ci

SRC_DIR = Path(__file__).resolve().parents[2] / "src" / "dokkan_eza_link_farmer"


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
    """Verify that every Python file in src/dokkan_eza_link_farmer can be parsed via ast.parse."""
    py_files = list(SRC_DIR.rglob("*.py"))
    assert py_files, "No python files found in src/dokkan_eza_link_farmer"
    for py_file in py_files:
        tree = ast.parse(py_file.read_text(encoding="utf-8"), filename=str(py_file))
        assert isinstance(tree, ast.Module)


def test_pure_ai_layer_isolation() -> None:
    """Verify ai/ (except ai/endgame/) never imports automation/ or integrations.adb_client."""
    ai_dir = SRC_DIR / "ai"
    endgame_dir = ai_dir / "endgame"
    for py_file in ai_dir.rglob("*.py"):
        if endgame_dir in py_file.parents:
            continue
        imported = _extract_imported_modules(py_file)
        forbidden = [
            mod
            for mod in imported
            if mod.startswith(
                (
                    "dokkan_eza_link_farmer.automation",
                    "dokkan_eza_link_farmer.integrations.adb_client",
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
                    "dokkan_eza_link_farmer.ui",
                    "dokkan_eza_link_farmer.automation",
                    "dokkan_eza_link_farmer.ai",
                    "dokkan_eza_link_farmer.core.updater",
                )
            ):
                forbidden.append(mod)
            elif mod.startswith("dokkan_eza_link_farmer.core"):
                allowed_core = ("dokkan_eza_link_farmer.core.system_tools",)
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
        forbidden = [mod for mod in imported if mod.startswith("dokkan_eza_link_farmer.ui")]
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
                    "dokkan_eza_link_farmer.integrations.adb_client",
                    "dokkan_eza_link_farmer.automation.vision",
                    "dokkan_eza_link_farmer.automation.vision.game_state",
                )
            )
        ]
        assert not forbidden, f"{py_file.name} imports forbidden low-level modules: {forbidden}"


def test_ui_layer_does_not_import_integrations() -> None:
    """Verify ui/ never imports any dokkan_eza_link_farmer.integrations.* module."""
    ui_dir = SRC_DIR / "ui"
    for py_file in ui_dir.rglob("*.py"):
        imported = _extract_imported_modules(py_file)
        forbidden = [
            mod
            for mod in imported
            if mod == "dokkan_eza_link_farmer.integrations"
            or mod.startswith("dokkan_eza_link_farmer.integrations.")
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
    forbidden_prefixes = ("dokkan_eza_link_farmer.ai.parsers",)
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


def test_pure_ai_does_not_import_i18n() -> None:
    """Verify ai/ never imports dokkan_eza_link_farmer.core.i18n."""
    ai_dir = SRC_DIR / "ai"
    for py_file in ai_dir.rglob("*.py"):
        imported = _extract_imported_modules(py_file)
        forbidden = [
            mod
            for mod in imported
            if mod == "dokkan_eza_link_farmer.core.i18n"
            or mod.startswith("dokkan_eza_link_farmer.core.i18n.")
        ]
        rel = py_file.relative_to(SRC_DIR)
        assert not forbidden, f"{rel} imports forbidden i18n module: {forbidden}"


def test_automation_layer_isolation() -> None:
    """Verify automation/ only imports whitelisted ai/ modules."""
    allowed_ai = (
        "dokkan_eza_link_farmer.ai.models.card_models",
        "dokkan_eza_link_farmer.ai.models.art_variants",
        "dokkan_eza_link_farmer.ai.parsers.dokkandb_parser",
        "dokkan_eza_link_farmer.ai.catalogs.syncer",
    )
    automation_dir = SRC_DIR / "automation"
    for py_file in automation_dir.rglob("*.py"):
        imported = _extract_imported_modules(py_file)
        forbidden = [
            mod
            for mod in imported
            if mod.startswith("dokkan_eza_link_farmer.ai") and not mod.startswith(allowed_ai)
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


def test_locale_key_parity() -> None:
    """Verify en.yaml and it.yaml have identical flattened key sets."""
    locales_dir = SRC_DIR / "assets" / "locales"
    en_data = yaml.safe_load((locales_dir / "en.yaml").read_text(encoding="utf-8"))
    it_data = yaml.safe_load((locales_dir / "it.yaml").read_text(encoding="utf-8"))
    assert isinstance(en_data, dict), "en.yaml must be a mapping"
    assert isinstance(it_data, dict), "it.yaml must be a mapping"
    en_keys = _flatten_yaml_keys(en_data)
    it_keys = _flatten_yaml_keys(it_data)
    missing_in_it = sorted(en_keys - it_keys)
    extra_in_it = sorted(it_keys - en_keys)
    assert not missing_in_it, f"Locale key parity mismatch: missing_in_it={missing_in_it}"
    assert not extra_in_it, f"Locale key parity mismatch: extra_in_it={extra_in_it}"


def test_settings_yaml_contract() -> None:
    """Verify assets/config/settings.yaml is valid YAML with expected sections and no removed ones."""
    settings_path = SRC_DIR / "assets" / "config" / "settings.yaml"
    data = yaml.safe_load(settings_path.read_text(encoding="utf-8"))
    assert isinstance(data, dict), "settings.yaml must be a mapping"
    assert "schema_version" in data, "settings.yaml must contain schema_version"
    expected_sections = {
        "bot",
        "device",
        "farming",
        "link_leveling",
        "vision",
        "language",
        "endgame",
    }
    missing = sorted(expected_sections - data.keys())
    assert not missing, f"settings.yaml missing expected sections: {missing}"
    removed_sections = {"ai", "discord"}
    present_removed = sorted(removed_sections & data.keys())
    assert not present_removed, f"settings.yaml contains removed sections: {present_removed}"


_DEFAULT_MAX_LOC = 1000
_MAX_FUNCTION_LOC = 350


def test_no_unbounded_god_modules() -> None:
    """Enforce a hard 1000-LOC cap on all src/dokkan_eza_link_farmer modules."""
    py_files = sorted(SRC_DIR.rglob("*.py"))
    assert py_files, "No python files found in src/dokkan_eza_link_farmer"

    violations: list[str] = []
    for py_file in py_files:
        rel = py_file.relative_to(SRC_DIR).as_posix()
        loc = len(py_file.read_text(encoding="utf-8").splitlines())
        if loc > _DEFAULT_MAX_LOC:
            violations.append(f"{rel}: {loc} LOC > ceiling {_DEFAULT_MAX_LOC}")

    assert not violations, "Unbounded god-module LOC violations:\n" + "\n".join(violations)


def test_no_unbounded_god_functions() -> None:
    """Enforce a hard 350-LOC cap on every function in src/dokkan_eza_link_farmer."""
    py_files = sorted(SRC_DIR.rglob("*.py"))
    assert py_files, "No python files found in src/dokkan_eza_link_farmer"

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
