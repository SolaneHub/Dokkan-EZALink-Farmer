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


def test_pure_ai_solver_and_team_builder_isolation() -> None:
    """Verify ai/solver.py and ai/team_builder.py never import ADBClient or Vision."""
    for rel_path in ("ai/solver.py", "ai/team_builder.py"):
        target = SRC_DIR / rel_path
        assert target.exists(), f"Missing expected module: {target}"
        imported = _extract_imported_modules(target)
        forbidden = [
            mod
            for mod in imported
            if "adb_client" in mod
            or mod.startswith(
                (
                    "dokkan_eza_link_farmer.automation.vision",
                    "dokkan_eza_link_farmer.automation.game_state",
                    "dokkan_eza_link_farmer.automation.tasks",
                )
            )
        ]
        assert not forbidden, f"{rel_path} must remain pure, found forbidden imports: {forbidden}"


def test_integrations_layer_does_not_import_ui() -> None:
    """Verify integrations/ does not depend on ui/."""
    integrations_dir = SRC_DIR / "integrations"
    for py_file in integrations_dir.rglob("*.py"):
        imported = _extract_imported_modules(py_file)
        forbidden = [mod for mod in imported if mod.startswith("dokkan_eza_link_farmer.ui")]
        assert not forbidden, f"{py_file.name} imports UI modules: {forbidden}"
