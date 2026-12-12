"""Slow pre-release synthetic visual OCR box scanner integration test.

Verifies end-to-end scanning of simulated cards with swipe transitions using FastSyntheticOCR,
ensuring BoxScannerTask.run() output schema conforms without flakiness.
"""

from __future__ import annotations

import json
import tempfile
import time
from collections import deque
from pathlib import Path
from typing import Any

import pytest
from tests.harness.fake_adb import FakeADBClient
from tests.harness.fake_clock import VirtualClock
from tests.harness.fake_vision_frames import create_synthetic_card_detail_frame

from dokkan_scouter.automation.scanner.detail_evaluator import get_detail_dots_y_ratio
from dokkan_scouter.automation.tasks.box_scanner import BoxScannerTask
from dokkan_scouter.automation.vision import Vision
from dokkan_scouter.core.catalogs.syncer import DokkanSyncer
from dokkan_scouter.core.storage.box_store import load_existing_box, save_box
from dokkan_scouter.integrations.dokkandb.client import DokkanDBClient

pytestmark = pytest.mark.slow


class FastSyntheticOCR:
    """Ultra-fast deterministic OCR engine matching synthetic frame metadata without ONNX latency."""

    def __init__(self, card_defs: list[dict[str, Any]]) -> None:
        self.card_map = {c["tag"]: c for c in card_defs}

    def __call__(self, crop: Any) -> tuple[list[Any] | None, float]:
        if crop is None or getattr(crop, "size", 0) == 0:
            return None, 0.0

        h, w = crop.shape[:2]

        # 1. Rotated banner crop (h=264, w=1207)
        if h == 264 and w == 1207:
            px = crop[6, 1203]
            if px[1] == 42 and px[2] == 99:
                c = self.card_map.get(int(px[0]))
                if c:
                    return [
                        [
                            [[50.0, 100.0], [200.0, 100.0], [200.0, 140.0], [50.0, 140.0]],
                            c["subname"],
                            0.99,
                        ],
                        [
                            [[50.0, 200.0], [300.0, 200.0], [300.0, 250.0], [50.0, 250.0]],
                            c["name"],
                            0.99,
                        ],
                    ], 0.0

        # 2. Badge crop: 100..150 height, 100..200 width
        if 100 <= h <= 150 and 100 <= w <= 200:
            px = crop[3, 4]
            if px[1] == 42 and px[2] == 99:
                c = self.card_map.get(int(px[0]))
                if c:
                    return [
                        [
                            [[10.0, 20.0], [80.0, 20.0], [80.0, 45.0], [10.0, 45.0]],
                            c["class"],
                            0.99,
                        ],
                        [
                            [[10.0, 60.0], [80.0, 60.0], [80.0, 95.0], [10.0, 95.0]],
                            c["element"],
                            0.99,
                        ],
                    ], 0.0

        # 3. Super Attack crop: around 84 height, 151 width
        if 50 <= h <= 100 and 100 <= w <= 200:
            return [[[[10.0, 10.0], [80.0, 10.0], [80.0, 30.0], [10.0, 30.0]], "20/20", 0.99]], 0.0

        # 4. Level crop: around 108 height, 324 width
        if 80 <= h <= 130 and 250 <= w <= 380:
            return [
                [[[10.0, 10.0], [80.0, 10.0], [80.0, 30.0], [10.0, 30.0]], "150/150", 0.99]
            ], 0.0

        # 5. Card details screen top crop (20% height of 1080x2400)
        if h == 480 and w == 1080:
            return [
                [[[10.0, 10.0], [120.0, 10.0], [120.0, 40.0], [10.0, 40.0]], "Growth", 0.99]
            ], 0.0

        return None, 0.0


class FakeDokkanDBClient(DokkanDBClient):
    """In-memory DokkanDBClient stub returning a fixed catalog without network/disk I/O."""

    def __init__(self, catalog: list[dict[str, Any]], cache_dir: str) -> None:
        super().__init__(cache_dir=cache_dir)
        self._fixed_catalog = catalog

    def get_cards_catalog(
        self, region: str = "glb", force_refresh: bool = False
    ) -> list[dict[str, Any]]:
        _ = (region, force_refresh)
        return list(self._fixed_catalog)


class FakeDokkanSyncer(DokkanSyncer):
    """In-memory DokkanSyncer stub returning a fixed catalog without network calls."""

    def __init__(self, catalog: list[dict[str, Any]], cache_dir: str) -> None:
        super().__init__(cache_dir=cache_dir)
        self._fixed_catalog = catalog

    def sync_catalog(
        self,
        force: bool = False,
        include_ssr: bool = False,
        rarities: tuple[int, ...] | None = None,
    ) -> list[dict[str, Any]]:
        _ = (force, include_ssr, rarities)
        return list(self._fixed_catalog)


def test_box_scanner_synthetic_integration_end_to_end() -> None:
    """Verifies end-to-end scanning of 3 consecutive simulated cards with swipe transition."""
    card_defs: list[dict[str, Any]] = [
        {
            "id": 1001,
            "name": "Super Saiyan Goku",
            "subname": "Warrior Awakening",
            "class": "SUPER",
            "element": "AGL",
            "element_num": 0,
            "rarity": 5,
            "is_rainbow": True,
            "tag": 101,
        },
        {
            "id": 1001,
            "name": "Super Saiyan Goku",
            "subname": "Warrior Awakening",
            "class": "SUPER",
            "element": "AGL",
            "element_num": 0,
            "rarity": 5,
            "is_rainbow": True,
            "tag": 101,
        },
        {
            "id": 1002,
            "name": "Super Saiyan Vegeta",
            "subname": "Proud Prince",
            "class": "SUPER",
            "element": "TEQ",
            "element_num": 1,
            "rarity": 4,
            "is_rainbow": False,
            "tag": 102,
        },
    ]

    dots_y = int(2400 * get_detail_dots_y_ratio(2400 / 1080))
    dot_x = int(1080 * 0.50)

    frames: list[Any] = []
    for idx_frame, c in enumerate(card_defs):
        f = create_synthetic_card_detail_frame(
            subname=c["subname"],
            name=c["name"],
            card_class=c["class"],
            card_element=c["element"],
            is_rainbow=c["is_rainbow"],
        )
        f[15, 805] = [c["tag"], 42, 99]
        f[495, 25] = [c["tag"], 42, 99]
        f[1536:1680, 54:972] = [int((idx_frame + 1) * 80) % 256, 120, 200]
        # Highlight pagination dot #3 (orange in BGR) so ensure_detail_page_3 stays on Page 3
        f[dots_y - 6 : dots_y + 6, dot_x - 6 : dot_x + 6] = [20, 140, 240]
        frames.append(f)

    catalog = [
        {
            "id": 1001,
            "name": "Super Saiyan Goku",
            "subname": "Warrior Awakening",
            "rarity": 5,
            "element": 0,
        },
        {
            "id": 1002,
            "name": "Super Saiyan Vegeta",
            "subname": "Proud Prince",
            "rarity": 4,
            "element": 1,
        },
    ]

    with tempfile.TemporaryDirectory() as tmpdir:
        out_file = str(Path(tmpdir) / "box.json")
        adb = FakeADBClient()

        queue = deque([frames[1], frames[2]])
        adb.set_current_frame(frames[0])

        def on_right_arrow_tap(x: int, y: int) -> None:
            _ = (x, y)
            if queue:
                adb.set_current_frame(queue.popleft())

        adb.add_box_transition(1000, 1000, 1080, 1150, callback=on_right_arrow_tap)

        dokkandb = FakeDokkanDBClient(catalog, cache_dir=tmpdir)
        syncer = FakeDokkanSyncer(catalog, cache_dir=tmpdir)

        scanner = BoxScannerTask(
            adb=adb,
            vision=Vision(),
            config={},
            dokkandb=dokkandb,
            syncer=syncer,
            load_box_fn=load_existing_box,
            save_box_fn=save_box,
            output_file=out_file,
            log_file=str(Path(tmpdir) / "box_scan.log"),
            max_cards_to_scan=3,
            fresh_scan=True,
            ocr_engine=FastSyntheticOCR(card_defs),
        )

        start_time = time.time()
        with VirtualClock():
            scanner.run()

        duration = time.time() - start_time
        assert duration < 10.0

        assert Path(out_file).exists()
        with open(out_file, encoding="utf-8") as f:
            box_data = json.load(f)

        assert "updated_at" in box_data
        assert box_data["total_cards"] == 3
        assert box_data["unique_cards"] == 2

        cards = box_data["cards"]
        assert len(cards) == 2
