"""Micro-benchmark standalone CLI tool for Vision / StateDetector frame latency.

Measures median per-frame latency of ``StateDetector.detect(frame)`` wrapped in
``Vision.frame_context(frame)`` on synthetic 1080x2400 in-memory frames:
1. Critical interrupt state (``STAMINA_EMPTY``).
2. Standard gameplay states (``RESULTS_SCREEN`` and ``BATTLE_SCREEN``).

Zero network or ADB I/O. Total runtime is kept strictly under 2 seconds.
Exits with code 0 if all latency & accuracy targets are met, 1 otherwise.
"""

from __future__ import annotations

import os
import statistics
import sys
import time
from pathlib import Path
from typing import TYPE_CHECKING

from rich.console import Console
from rich.panel import Panel
from rich.table import Table

_REPO_ROOT = Path(__file__).resolve().parent.parent
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from tests.harness.fake_vision_frames import (  # noqa: E402
    create_synthetic_battle_frame,
    create_synthetic_results_frame,
    create_synthetic_stamina_empty_frame,
)

from dokkan_eza_link_farmer.automation.vision import Vision  # noqa: E402
from dokkan_eza_link_farmer.automation.vision.game_state import (  # noqa: E402
    GameState,
    StateDetector,
)

if TYPE_CHECKING:
    import numpy as np

_IS_CI = bool(os.environ.get("CI"))
TARGET_CRITICAL_MS = 1200.0 if _IS_CI else 350.0
TARGET_STANDARD_MS = 1500.0 if _IS_CI else 750.0


def _measure_detect(
    vision: Vision,
    detector: StateDetector,
    frame: np.ndarray,
    *,
    warmup: int = 1,
    iterations: int = 1,
) -> tuple[float, float, float, GameState]:
    """Measures median/min/max latency in milliseconds for StateDetector.detect(frame)."""
    detected = GameState.UNKNOWN
    for _ in range(warmup):
        with vision.frame_context(frame):
            detected, _ = detector.detect(frame)

    samples: list[float] = []
    for _ in range(iterations):
        t0 = time.perf_counter()
        with vision.frame_context(frame):
            detected, _ = detector.detect(frame)
        samples.append((time.perf_counter() - t0) * 1000.0)

    return statistics.median(samples), min(samples), max(samples), detected


def run_benchmark() -> int:
    """Executes deterministic Vision / StateDetector micro-benchmarks."""
    console = Console()
    console.print(
        Panel.fit(
            "[bold cyan]Dokkan Battle Vision & StateDetector Micro-Benchmark[/bold cyan]\n"
            "[dim]Measures synthetic 1080x2400 frame detection latency with Vision.frame_context[/dim]",
            border_style="cyan",
        )
    )

    vision = Vision()
    detector = StateDetector(vision)

    scenarios: list[tuple[str, np.ndarray, GameState, float]] = [
        (
            "Critical Interrupt (STAMINA_EMPTY)",
            create_synthetic_stamina_empty_frame(width=1080, height=2400, vision=vision),
            GameState.STAMINA_EMPTY,
            TARGET_CRITICAL_MS,
        ),
        (
            "Standard State (RESULTS_SCREEN)",
            create_synthetic_results_frame(width=1080, height=2400, vision=vision),
            GameState.RESULTS_SCREEN,
            TARGET_STANDARD_MS,
        ),
        (
            "Standard State (BATTLE_SCREEN)",
            create_synthetic_battle_frame(width=1080, height=2400, vision=vision),
            GameState.BATTLE_SCREEN,
            TARGET_STANDARD_MS,
        ),
    ]

    table = Table(title="Vision / StateDetector Performance Metrics", border_style="blue")
    table.add_column("Scenario (1080x2400)", style="bold white")
    table.add_column("Target Spec", justify="right")
    table.add_column("Measured Median", justify="right")
    table.add_column("Detected", justify="center")
    table.add_column("Status", justify="center")

    all_passed = True
    for label, frame, expected_state, target_ms in scenarios:
        median_ms, min_ms, max_ms, detected_state = _measure_detect(vision, detector, frame)
        passed = median_ms < target_ms and detected_state is expected_state
        if not passed:
            all_passed = False

        table.add_row(
            label,
            f"< {target_ms:.1f} ms",
            f"{median_ms:.2f} ms [dim](min: {min_ms:.2f}ms, max: {max_ms:.2f}ms)[/dim]",
            detected_state.value,
            "[bold green]PASS[/bold green]" if passed else "[bold red]FAIL[/bold red]",
        )

    console.print(table)

    if all_passed:
        console.print(
            "\n[bold green][PASS] All Vision / StateDetector latency targets satisfied.[/bold green]\n"
        )
        return 0
    console.print(
        "\n[bold red][FAIL] Vision / StateDetector latency or accuracy target breached.[/bold red]\n"
    )
    return 1


def main() -> None:
    sys.exit(run_benchmark())


if __name__ == "__main__":
    main()
