"""
Dokkan-Scouter Core Package.

Provides core lifecycle management, configuration persistence, single-instance mutex,
system diagnostics, internationalization, and cryptographic updates.
"""

from __future__ import annotations

from dokkan_scouter.core.i18n import (
    get_available_languages,
    get_language,
    set_language,
    t,
)
from dokkan_scouter.core.system_tools import (
    AppPaths,
    SingleInstanceMutex,
    ToolLocator,
    get_config_path,
    get_resource_path,
)
from dokkan_scouter.core.updater import (
    check_for_updates,
    compute_file_sha256,
    launch_detached_process,
    run_powershell_hidden,
    sanitize_process_env,
    verify_sha256,
)

__all__ = [
    "AppPaths",
    "SingleInstanceMutex",
    "ToolLocator",
    "check_for_updates",
    "compute_file_sha256",
    "get_available_languages",
    "get_config_path",
    "get_language",
    "get_resource_path",
    "launch_detached_process",
    "run_powershell_hidden",
    "sanitize_process_env",
    "set_language",
    "t",
    "verify_sha256",
]
