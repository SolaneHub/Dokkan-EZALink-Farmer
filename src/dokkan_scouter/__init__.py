"""
Dokkan-Scouter: Automated EZA Climbing & Link Level Grinder.

Specialized endgame automation for DBZ Dokkan Battle:
- Extreme Z-Battle (EZA 999 Zeni Farming)
- Chamber of Spirit and Time (Link Leveling Deck Rotation)
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from dokkan_scouter._version import __version__
from dokkan_scouter.automation.vision import Vision
from dokkan_scouter.automation.vision.game_state import GameState, StateDetector
from dokkan_scouter.core.bot_engine import BotEngine
from dokkan_scouter.core.system_tools import AppPaths, SingleInstanceMutex, ToolLocator
from dokkan_scouter.integrations.adb_client import ADBClient
from dokkan_scouter.integrations.dokkandb.client import DokkanDBClient

if TYPE_CHECKING:
    from dokkan_scouter.ui.cli import TerminalCLI

__author__ = "SolaneHub"


def __getattr__(name: str) -> Any:
    if name == "TerminalCLI":
        from dokkan_scouter.ui.cli import TerminalCLI

        return TerminalCLI
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


__all__ = [
    "ADBClient",
    "AppPaths",
    "BotEngine",
    "DokkanDBClient",
    "GameState",
    "SingleInstanceMutex",
    "StateDetector",
    "TerminalCLI",
    "ToolLocator",
    "Vision",
    "__version__",
]
