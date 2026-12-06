"""CI tests validating architectural invariants across src/dokkan_eza_link_farmer."""

from __future__ import annotations

import ast
from pathlib import Path

import pytest

pytestmark = pytest.mark.ci

SRC_DIR = Path(__file__).resolve().parents[2] / "src" / "dokkan_eza_link_farmer"


def _extract_imported_modules(py_file: Path) -> set[str]:
    """Return all imported module names from a Python source file."""
    tree = ast.parse(py_file.read_text(encoding="utf-8"), filename=str(py_file))
    imported: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                imported.add(alias.name)
        elif isinstance(node, ast.ImportFrom) and node.module:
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

    Only core.system_tools is allowed across integrations/, plus core.bot_engine/core.i18n
    exclusively in discord_bot.py.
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
                allowed_core = (
                    (
                        "dokkan_eza_link_farmer.core.system_tools",
                        "dokkan_eza_link_farmer.core.bot_engine",
                        "dokkan_eza_link_farmer.core.i18n",
                    )
                    if py_file.name == "discord_bot.py"
                    else ("dokkan_eza_link_farmer.core.system_tools",)
                )
                if not mod.startswith(allowed_core):
                    forbidden.append(mod)
        assert not forbidden, f"{py_file.name} violates integrations/ boundary: {forbidden}"


def test_core_layer_does_not_import_ui() -> None:
    """Verify core/ does not depend on ui/."""
    core_dir = SRC_DIR / "core"
    for py_file in core_dir.rglob("*.py"):
        imported = _extract_imported_modules(py_file)
        forbidden = [mod for mod in imported if mod.startswith("dokkan_eza_link_farmer.ui")]
        assert not forbidden, f"{py_file.name} imports UI modules: {forbidden}"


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
                    "dokkan_eza_link_farmer.automation.game_state",
                )
            )
        ]
        assert not forbidden, f"{py_file.name} imports forbidden low-level modules: {forbidden}"
