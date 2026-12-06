"""Shared safe coercion utilities for deserializing Dokkan domain models."""

from __future__ import annotations

from typing import Any


def safe_int(val: Any, default: int = 0) -> int:
    if val is None:
        return default
    try:
        return int(val)
    except (ValueError, TypeError):
        return default


def safe_float(val: Any, default: float = 0.0) -> float:
    if val is None:
        return default
    try:
        return float(val)
    except (ValueError, TypeError):
        return default


def safe_str(val: Any, default: str = "") -> str:
    if val is None:
        return default
    return str(val)


def safe_bool(val: Any, default: bool = False) -> bool:
    if val is None:
        return default
    if isinstance(val, str):
        return val.strip().lower() in ("true", "1")
    return bool(val)


__all__ = ["safe_bool", "safe_float", "safe_int", "safe_str"]
