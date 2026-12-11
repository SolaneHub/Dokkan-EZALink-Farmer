"""Pytest fixtures shared across automation tests."""

from __future__ import annotations

from typing import TYPE_CHECKING

import pytest
from tests.automation._endgame_helpers import build_box_and_stage

if TYPE_CHECKING:
    from pathlib import Path

    from dokkan_scouter.ai.models.boss_models import BossStage
    from dokkan_scouter.ai.models.card_models import DokkanCard


@pytest.fixture
def test_box_and_stage(
    tmp_path: Path,
) -> tuple[list[DokkanCard], BossStage, Path, Path]:
    """Fixture providing user box cards, a 3-phase challenge stage, and file paths."""
    return build_box_and_stage(tmp_path)
