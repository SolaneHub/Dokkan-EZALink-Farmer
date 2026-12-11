"""
Dokkan-Scouter: Automated EZA Climbing & Link Level Grinder.

Specialized endgame automation for DBZ Dokkan Battle:
- Extreme Z-Battle (EZA 999 Zeni Farming)
- Chamber of Spirit and Time (Link Leveling Deck Rotation)
"""

from __future__ import annotations

import importlib
from typing import TYPE_CHECKING, Any

from dokkan_scouter._version import __version__

if TYPE_CHECKING:
    from dokkan_scouter.automation.vision import Vision
    from dokkan_scouter.automation.vision.game_state import GameState, StateDetector
    from dokkan_scouter.core.bot_engine import BotEngine
    from dokkan_scouter.core.system_tools import AppPaths, SingleInstanceMutex, ToolLocator
    from dokkan_scouter.integrations.adb_client import ADBClient
    from dokkan_scouter.integrations.dokkandb.client import DokkanDBClient
    from dokkan_scouter.ui.cli import TerminalCLI

__author__ = "SolaneHub"

_LAZY_EXPORTS: dict[str, tuple[str, str]] = {
    "ADBClient": ("dokkan_scouter.integrations.adb_client", "ADBClient"),
    "AppPaths": ("dokkan_scouter.core.system_tools", "AppPaths"),
    "BotEngine": ("dokkan_scouter.core.bot_engine", "BotEngine"),
    "DokkanDBClient": ("dokkan_scouter.integrations.dokkandb.client", "DokkanDBClient"),
    "GameState": ("dokkan_scouter.automation.vision.game_state", "GameState"),
    "SingleInstanceMutex": ("dokkan_scouter.core.system_tools", "SingleInstanceMutex"),
    "StateDetector": ("dokkan_scouter.automation.vision.game_state", "StateDetector"),
    "TerminalCLI": ("dokkan_scouter.ui.cli", "TerminalCLI"),
    "ToolLocator": ("dokkan_scouter.core.system_tools", "ToolLocator"),
    "Vision": ("dokkan_scouter.automation.vision", "Vision"),
}


def __getattr__(name: str) -> Any:
    target = _LAZY_EXPORTS.get(name)
    if target is not None:
        module_path, attr_name = target
        return getattr(importlib.import_module(module_path), attr_name)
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
