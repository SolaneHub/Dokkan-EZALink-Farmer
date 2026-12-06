"""CI tests for .github/scripts/release_artifacts.py."""

from __future__ import annotations

import hashlib
import importlib.util
import sys
from pathlib import Path
from typing import TYPE_CHECKING

import pytest

if TYPE_CHECKING:
    from types import ModuleType

pytestmark = pytest.mark.ci

PROJECT_ROOT = Path(__file__).resolve().parents[2]
SCRIPT_PATH = PROJECT_ROOT / ".github" / "scripts" / "release_artifacts.py"


def _load_release_artifacts() -> ModuleType:
    spec = importlib.util.spec_from_file_location("release_artifacts", SCRIPT_PATH)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules["release_artifacts"] = module
    spec.loader.exec_module(module)
    return module


def test_generate_checksums(tmp_path: Path) -> None:
    """generate_checksums hashes existing files and writes SHA256SUMS.txt format."""
    mod = _load_release_artifacts()
    file_a = tmp_path / "dokkan-eza-link-windows.zip"
    file_b = tmp_path / "dokkan-eza-link-macos.zip"
    missing = tmp_path / "missing.bin"
    file_a.write_bytes(b"binary-a")
    file_b.write_bytes(b"zip-b")
    out_file = tmp_path / "SHA256SUMS.txt"

    lines = mod.generate_checksums([file_a, missing, file_b], out_file)

    expected_a = f"{hashlib.sha256(b'binary-a').hexdigest()}  dokkan-eza-link-windows.zip"
    expected_b = f"{hashlib.sha256(b'zip-b').hexdigest()}  dokkan-eza-link-macos.zip"
    assert lines == [expected_a, expected_b]
    assert out_file.read_text(encoding="utf-8") == f"{expected_a}\n{expected_b}\n"


def test_resolve_release_tag_precedence(tmp_path: Path) -> None:
    """resolve_release_tag follows input -> tag ref -> pyproject.toml -> __init__.py."""
    mod = _load_release_artifacts()
    pyproject = tmp_path / "pyproject.toml"
    version_py = tmp_path / "__init__.py"
    pyproject.write_text('[project]\nversion = "2.5.0"\n', encoding="utf-8")
    version_py.write_text('__version__ = "2.4.0"\n', encoding="utf-8")

    assert (
        mod.resolve_release_tag(
            input_tag="v9.9.9",
            ref_name="v1.0.0",
            ref_type="tag",
            pyproject_path=pyproject,
            version_path=version_py,
        )
        == "v9.9.9"
    )
    assert (
        mod.resolve_release_tag(
            ref_name="v1.0.0",
            ref_type="tag",
            pyproject_path=pyproject,
            version_path=version_py,
        )
        == "v1.0.0"
    )
    assert (
        mod.resolve_release_tag(
            ref_name="main",
            ref_type="branch",
            pyproject_path=pyproject,
            version_path=version_py,
        )
        == "v2.5.0"
    )
