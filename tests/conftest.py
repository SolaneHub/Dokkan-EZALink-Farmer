"""Pytest configuration and automatic test tier classification.

Classifies test items into 'slow' (vision processing, OCR, or multi-round integration)
and 'fast' (purely logical in-memory tests).
"""

from __future__ import annotations

import os
import sys
import types

# Provide stub for audioop to prevent stdlib deprecation in Python 3.11/3.12 and removal in 3.13
if "audioop" not in sys.modules:
    sys.modules["audioop"] = types.ModuleType("audioop")

# Prevent OpenMP and threadpool contention during C++ teardown across runtimes
os.environ.setdefault("OMP_NUM_THREADS", "1")
os.environ.setdefault("OPENBLAS_NUM_THREADS", "1")
os.environ.setdefault("MKL_NUM_THREADS", "1")

from pathlib import Path
from typing import TYPE_CHECKING
from unittest.mock import patch

import pytest
from tests.harness.fake_clock import VirtualClock
from tests.harness.fake_dokkandb import FakeDokkanDBClient, fake_dokkandb_requests_get

if TYPE_CHECKING:
    from collections.abc import Generator

PROJECT_ROOT = Path(__file__).resolve().parent.parent

SLOW_MODULE_NAMES = {
    "test_e2e_farming_slow",
    "test_e2e_scanner_slow",
}


def pytest_collection_modifyitems(config: pytest.Config, items: list[pytest.Item]) -> None:
    """Classifies tests dynamically: any test in tests/e2e/ or slow modules/marks belongs to 'slow'.

    If the user explicitly specifies tests/e2e as an argument and did not specify an explicit custom -m,
    we clear the default 'not slow' markexpr so the slow suite can be run directly with `pytest tests/e2e`.
    """
    slow_mark = pytest.mark.slow
    markexpr = getattr(config.option, "markexpr", "")

    # When tests/e2e is explicitly requested and default addopts ('not slow') is active, allow tests/e2e to run
    if (
        any("tests/e2e" in str(arg).replace("\\", "/") for arg in config.args)
        and markexpr == "not slow"
    ):
        config.option.markexpr = ""

    for item in items:
        # Check if already marked as slow
        item_marks = {m.name for m in item.iter_markers()}
        if "slow" in item_marks:
            continue

        file_path = getattr(item, "path", None)
        fspath_str = ""
        if file_path is not None:
            stem = file_path.stem
            fspath_str = str(file_path).replace("\\", "/")
        elif hasattr(item, "fspath") and item.fspath:
            p = Path(str(item.fspath))
            stem = p.stem
            fspath_str = str(p).replace("\\", "/")
        else:
            stem = ""

        # Any test in tests/e2e/ or in designated slow modules belongs to slow
        if (
            "/tests/e2e/" in fspath_str
            or fspath_str.endswith("/tests/e2e")
            or stem in SLOW_MODULE_NAMES
        ):
            item.add_marker(slow_mark)


@pytest.fixture(scope="session")
def session_fake_dokkandb() -> FakeDokkanDBClient:
    """Provides a session-scoped in-memory FakeDokkanDBClient instance for the static catalog."""
    return FakeDokkanDBClient()


@pytest.fixture
def fake_dokkandb(session_fake_dokkandb: FakeDokkanDBClient) -> FakeDokkanDBClient:
    """Provides an in-memory FakeDokkanDBClient instance backed by the session static catalog."""
    return session_fake_dokkandb


@pytest.fixture(autouse=True)
def isolate_dokkan_farmer_home(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """Isolates all pytest runs from the user's real ~/.dokkan-farmer directory."""
    monkeypatch.setenv("DOKKAN_FARMER_HOME", str(tmp_path / "dokkan_farmer_home"))
    dokkandb_mod = sys.modules.get("dokkan_eza_link_farmer.integrations.dokkandb_client")
    if dokkandb_mod is not None:
        client_cls = getattr(dokkandb_mod, "DokkanDBClient", None)
        if client_cls is not None and hasattr(client_cls, "reset_rate_limit_state"):
            client_cls.reset_rate_limit_state()


@pytest.fixture(autouse=True)
def auto_virtual_clock_suite(
    request: pytest.FixtureRequest,
) -> Generator[VirtualClock | None, None, None]:
    """Automatically applies VirtualClock across the entire suite unless marked with 'real_time'."""
    if request.node.get_closest_marker("real_time"):
        yield None
        return

    clock = VirtualClock()
    with clock:
        yield clock


@pytest.fixture
def virtual_clock(
    auto_virtual_clock_suite: VirtualClock | None,
) -> Generator[VirtualClock, None, None]:
    """Provides the active VirtualClock fixture for time simulation."""
    if auto_virtual_clock_suite is not None:
        yield auto_virtual_clock_suite
    else:
        clock = VirtualClock()
        with clock:
            yield clock


@pytest.fixture
def mock_dokkandb_requests() -> Generator[None, None, None]:
    """Intercepts requests.get to simulate DokkanDB API endpoints completely in-memory."""
    with patch("requests.get", side_effect=fake_dokkandb_requests_get):
        yield


def pytest_unconfigure(config: pytest.Config) -> None:
    """Release cached RapidOCR/ONNXRuntime resources before Python interpreter teardown."""
    _ = config
    import gc

    sys.stdout.flush()
    sys.stderr.flush()

    for mod_name in (
        "dokkan_eza_link_farmer.automation.vision",
        "dokkan_eza_link_farmer.automation.vision.engine",
    ):
        vision_mod = sys.modules.get(mod_name)
        if vision_mod is not None:
            ocr_cache = getattr(vision_mod, "SHARED_OCR_CACHE", None)
            if isinstance(ocr_cache, dict):
                ocr_cache.clear()
    gc.collect()
