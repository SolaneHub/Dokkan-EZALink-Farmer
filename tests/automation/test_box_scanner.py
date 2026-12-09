"""Fast in-memory unit tests for box scanner components.

Tests:
1. Card deduplication and anti-collision logic (adjacent vs non-adjacent copies).
2. Title and subname normalization, including Growth prefix stripping.
3. Rainbow star recognition via HSV facet detection.
4. DokkanSyncer caching, chunk processing, and lazy box detail syncing completely in-memory.
"""

from __future__ import annotations

import json
import os
import tempfile
from types import SimpleNamespace
from typing import TYPE_CHECKING, Any, cast
from unittest.mock import patch

if TYPE_CHECKING:
    from pathlib import Path

import numpy as np
from tests.harness.fake_adb import FakeADBClient
from tests.harness.fake_clock import VirtualClock
from tests.harness.fake_dokkandb import FakeDokkanDBClient
from tests.harness.fake_vision_frames import create_synthetic_card_detail_frame
from tests.harness.scenario_runner import FakeVision, FastSyntheticFrame

from dokkan_eza_link_farmer.ai.catalogs.syncer import DokkanSyncer
from dokkan_eza_link_farmer.automation.scanner.card_registry import register_card
from dokkan_eza_link_farmer.automation.scanner.catalog_matcher import (
    CatalogMatcher,
    normalize_title,
)
from dokkan_eza_link_farmer.automation.scanner.detail_evaluator import detect_rainbow_star
from dokkan_eza_link_farmer.automation.tasks.box_scanner import BoxScannerTask
from dokkan_eza_link_farmer.automation.vision.game_state import GameState


def _empty_ocr(_img: Any) -> tuple[list[Any], float]:
    return [], 0.0


def _make_fast_frame(
    meta: dict[str, Any],
    width: int = 1080,
    height: int = 2400,
) -> FastSyntheticFrame:
    frame = np.zeros((height, width, 3), dtype=np.uint8).view(FastSyntheticFrame)
    frame.state = GameState.UNKNOWN
    frame.meta_lookup = meta
    return frame


class _FakeHTTPResponse:
    def __init__(
        self,
        status_code: int,
        payload: Any = None,
        headers: dict[str, str] | None = None,
    ) -> None:
        self.status_code = status_code
        self._payload = payload
        self.headers = headers or {}

    def json(self) -> Any:
        return self._payload

    def raise_for_status(self) -> None:
        if self.status_code >= 400:
            raise RuntimeError(f"HTTP {self.status_code}")


class TestTitleNormalizationAndTextMatching:
    """Validates title normalization and OCR prefix stripping."""

    def test_normalize_title(self) -> None:
        assert normalize_title("Risky Covering Fire") == "riskycoveringfire"
        assert normalize_title("Time's Guidance!") == "timesguidance"
        assert normalize_title("Power-Taken  From Others") == "powertakenfromothers"
        assert normalize_title("Super Saiyan Goku (Angel)") == "supersaiyangokuangel"

    def test_growth_prefix_cleanup(self) -> None:
        matcher = CatalogMatcher()
        matcher.subname_index = {
            normalize_title("Inescapable Justice"): [
                {
                    "id": 1020011,
                    "name": "Toppo",
                    "subname": "Inescapable Justice",
                }
            ],
            normalize_title("Courage to Confront Evil"): [
                {
                    "id": 1029621,
                    "name": "Videl",
                    "subname": "Courage to Confront Evil",
                }
            ],
        }

        # Stripping Growth variants
        m1 = matcher.match_card_by_text("Growth Inescapable Justice")
        assert m1 is not None
        assert m1["id"] == 1020011

        m2 = matcher.match_card_by_text("owth - Courage to Confront Evil")
        assert m2 is not None
        assert m2["id"] == 1029621

        m3 = matcher.match_card_by_text("wth. Inescapable Justice")
        assert m3 is not None
        assert m3["id"] == 1020011


class TestRainbowStarDetection:
    """Validates HSV sparkling facet mask detection for rainbow 100% potential."""

    def test_rainbow_star_detection(self) -> None:
        # Blank non-rainbow crop
        black_crop = np.zeros((200, 200, 3), dtype=np.uint8)
        assert detect_rainbow_star(black_crop) is False

        # Cyan facets placed in bottom-right star corner (y: 100..160, x: 130..190)
        rainbow_crop = np.zeros((200, 200, 3), dtype=np.uint8)
        rainbow_crop[100:160, 130:190] = [255, 255, 0]  # Cyan in BGR
        assert detect_rainbow_star(rainbow_crop) is True


class TestCardDeduplicationAndAntiCollision:
    """Validates duplicate card registration and distance-based anti-collision."""

    def test_overlap_duplicate_protection(self) -> None:
        scanner = BoxScannerTask(
            adb=FakeADBClient(),
            vision=FakeVision(),
            config={},
            ocr_engine=_empty_ocr,
        )
        scanner.session_ctx.recently_scanned_positions.clear()
        scanner.scanned_cards = {}

        cand = {"card_id": 1020281, "name": "Tien", "subname": "Risky Covering Fire", "rarity": 4}
        crop = np.zeros((100, 100, 3), dtype=np.uint8)

        # Initial scan at row cy=858
        register_card(scanner.session_ctx, cand, score=0.92, crop=crop, cy=858.0, cx=325)
        assert scanner.scanned_cards[1020281]["copies"] == 1

        # Re-scan at overlapping row cy=870 (distance < 180px) -> copies remain 1
        register_card(scanner.session_ctx, cand, score=0.91, crop=crop, cy=870.0, cx=325)
        assert scanner.scanned_cards[1020281]["copies"] == 1

        # Scan distinct separate copy at bottom row cy=1626 (distance > 180px) -> copies = 2
        register_card(scanner.session_ctx, cand, score=0.89, crop=crop, cy=1626.0, cx=325)
        assert scanner.scanned_cards[1020281]["copies"] == 2

    def test_anti_collision_dupe_mandatory_adjacency(self) -> None:
        scanner = BoxScannerTask(
            adb=FakeADBClient(),
            vision=FakeVision(),
            config={"pure_grid_mode": False},
            ocr_engine=_empty_ocr,
        )
        crop = np.zeros((100, 100, 3), dtype=np.uint8)

        card_a = {"card_id": 1001, "name": "Goku A", "rarity": 4}
        card_b = {"card_id": 2002, "name": "Vegeta B", "rarity": 4}

        # Slot 1 registers Card A (New)
        assert (
            register_card(scanner.session_ctx, card_a, score=0.90, crop=crop, cy=600.0, cx=110)
            is True
        )
        assert scanner.scanned_cards[1001]["copies"] == 1

        # Slot 2 adjacent registers Card A (Dupe)
        assert (
            register_card(scanner.session_ctx, card_a, score=0.88, crop=crop, cy=600.0, cx=325)
            is True
        )
        assert scanner.scanned_cards[1001]["copies"] == 2

        # Slot 3 is Card B (New)
        assert (
            register_card(scanner.session_ctx, card_b, score=0.91, crop=crop, cy=600.0, cx=540)
            is True
        )
        assert scanner.scanned_cards[2002]["copies"] == 1

        # Slot 4 non-adjacent duplicate of Card A is rejected
        assert (
            register_card(scanner.session_ctx, card_a, score=0.89, crop=crop, cy=600.0, cx=755)
            is False
        )
        assert scanner.scanned_cards[1001]["copies"] == 2

    def test_wrap_around_cycle_detection_stops_scan(self, tmp_path: Path) -> None:
        cards_catalog: list[dict[str, Any]] = [
            {
                "id": 1000 + i,
                "name": f"Card {i}",
                "subname": f"Subname {i}",
                "rarity": 4,
                "element": 10,
                "category_ids": [1],
                "link_ids": [1, 2],
            }
            for i in range(20)
        ]

        dokkandb = FakeDokkanDBClient(cache_dir=str(tmp_path))
        dokkandb.catalog = list(cards_catalog)

        class _InMemorySyncer:
            def sync_catalog(self, include_ssr: bool = False) -> list[dict[str, Any]]:
                _ = include_ssr
                return list(cards_catalog)

        def _build_card_frame(idx: int) -> FastSyntheticFrame:
            raw = create_synthetic_card_detail_frame(
                subname=f"Subname {idx}",
                name=f"Card {idx}",
                card_class="SUPER",
                card_element="AGL",
                is_rainbow=False,
                curr_level=120,
                max_level=120,
                curr_sa=10,
                max_sa=10,
                has_right_arrow=True,
                has_back_button=True,
                detail_page=3,
                art_seed=idx + 1,
            )
            tagged = raw.view(FastSyntheticFrame)
            tagged.state = GameState.UNKNOWN
            tagged.meta_lookup = {"card_idx": idx}
            return tagged

        adb = FakeADBClient(screen_size=(1080, 2400), max_taps=100)
        frames: list[np.ndarray] = [_build_card_frame(i) for i in range(20)]
        frames.append(_build_card_frame(0))
        adb.set_current_frame(frames[0])
        adb.queue_frames(frames[1:])

        def _frame_aware_ocr(crop: np.ndarray) -> tuple[list[Any], float]:
            current = adb.current_frame
            meta = getattr(current, "meta_lookup", None) or {}
            idx = int(meta.get("card_idx", 0))
            h_c, w_c = crop.shape[:2]
            if h_c == 480 and w_c == 1080:
                return [([[10, 10], [100, 10], [100, 40], [10, 40]], "GROWTH", 0.99)], 0.99
            if w_c > 1000 and h_c < 300:
                return [
                    ([[10, 100], [200, 100], [200, 130], [10, 130]], f"Subname {idx}", 0.99)
                ], 0.99
            return [], 0.0

        box_file = tmp_path / "user_box.json"
        log_file = tmp_path / "box_scan.log"
        scanner = BoxScannerTask(
            adb=adb,
            vision=FakeVision(),
            config={"pure_grid_mode": False},
            dokkandb=dokkandb,
            syncer=cast("Any", _InMemorySyncer()),
            output_file=str(box_file),
            log_file=str(log_file),
            fresh_scan=True,
            ocr_engine=_frame_aware_ocr,
        )

        with VirtualClock():
            scanner.run()

        assert len(scanner.scanned_cards) == 20
        assert scanner.is_running is False
        assert box_file.exists()
        assert len(adb.tap_history) >= 20


class TestDokkanSyncerInMemory:
    """Validates in-memory DokkanSyncer synchronization and caching."""

    def test_syncer_catalog_and_lazy_box_details(self, tmp_path: Path) -> None:
        base_db = FakeDokkanDBClient(cache_dir=str(tmp_path))

        class _SyncFakeClient:
            def fetch_all_catalog_chunks(self, **_kwargs: Any) -> list[dict[str, Any]]:
                return list(base_db.SAMPLE_CARDS_CATALOG)

            def fetch_card_detail_with_retry(
                self, card_id: int, **_kwargs: Any
            ) -> dict[str, Any] | None:
                return base_db.get_card(card_id)

            def get_categories(self, force_refresh: bool = False) -> list[dict[str, Any]]:
                return base_db.get_categories(force_refresh=force_refresh)

            def get_links(self, force_refresh: bool = False) -> list[dict[str, Any]]:
                return base_db.get_links(force_refresh=force_refresh)

        syncer = DokkanSyncer(cache_dir=str(tmp_path), client=cast("Any", _SyncFakeClient()))

        catalog = syncer.sync_catalog(force=True)
        assert len(catalog) == 6
        ids = [c["id"] for c in catalog]
        assert 1001 in ids
        assert 1002 in ids

        box_file = tmp_path / "user_box.json"
        box_file.write_text(
            json.dumps(
                {
                    "schema_version": 3,
                    "cards": [{"id": 1001, "is_rainbow": True, "is_eza": True}],
                }
            ),
            encoding="utf-8",
        )

        cards = syncer.sync_user_box_details(user_box_file=str(box_file), concurrency=1)
        assert len(cards) == 1
        assert cards[0].id == 1001
        assert cards[0].is_rainbow is True
        assert cards[0].is_eza is True

    def test_syncer_delegates_http_to_injected_client(self, tmp_path: Path) -> None:
        """Validates that DokkanSyncer delegates catalog, detail, and thumbnail fetches to its injected client."""

        class _RecordingSyncClient:
            def __init__(self) -> None:
                self.catalog_calls = 0
                self.detail_calls: list[tuple[int, str, bool]] = []
                self.thumb_calls: list[tuple[str, str]] = []

            def fetch_all_catalog_chunks(self, **_kwargs: Any) -> list[dict[str, Any]]:
                self.catalog_calls += 1
                return [{"id": 1001, "name": "Injected Goku", "rarity": 5}]

            def fetch_card_detail_with_retry(
                self,
                card_id: int,
                region: str = "glb",
                has_cached_fallback: bool = False,
            ) -> dict[str, Any]:
                self.detail_calls.append((card_id, region, has_cached_fallback))
                return {"id": card_id, "name": "Injected Goku", "element": 1}

            def download_thumbnail(self, url: str, target_path: str, **_kwargs: Any) -> bool:
                self.thumb_calls.append((url, target_path))
                return True

        fake_client = _RecordingSyncClient()
        syncer = DokkanSyncer(cache_dir=str(tmp_path), client=cast("Any", fake_client))
        catalog = syncer.sync_catalog(force=True)
        assert len(catalog) == 1
        assert fake_client.catalog_calls == 1

        detail = syncer.fetch_card_detail_sync(1001, force=True)
        assert detail is not None
        assert detail["name"] == "Injected Goku"
        assert fake_client.detail_calls == [(1001, "glb", False)]

        downloaded = syncer.sync_thumbnails(cards=catalog, max_workers=1)
        assert downloaded == 1
        assert len(fake_client.thumb_calls) == 1

    def test_syncer_429_retry_and_backoff(self, tmp_path: Path) -> None:
        """Validates that HTTP 429 rate-limiting triggers exponential backoff and retries."""
        from dokkan_eza_link_farmer.integrations.dokkandb.client import DokkanDBClient

        syncer = DokkanSyncer(
            cache_dir=str(tmp_path), client=DokkanDBClient(cache_dir=str(tmp_path))
        )
        call_count = 0

        def mock_get(_url: str, **_kwargs: Any) -> _FakeHTTPResponse:
            nonlocal call_count
            call_count += 1
            if call_count < 3:
                return _FakeHTTPResponse(status_code=429, headers={"Retry-After": "0"})
            return _FakeHTTPResponse(
                status_code=200,
                payload=[{"id": 5001, "name": "Recovered Goku", "element": 1}],
            )

        with (
            patch(
                "dokkan_eza_link_farmer.integrations.dokkandb.client.requests.get",
                side_effect=mock_get,
            ),
            VirtualClock(),
        ):
            card = syncer.fetch_card_detail_sync(5001, force=True)
            assert card is not None
            assert card["id"] == 5001
            assert call_count == 3

    def test_syncer_429_exhausted_falls_back_to_cache(self, tmp_path: Path) -> None:
        """Validates that if retries are exhausted on 429, it gracefully falls back to existing cache."""
        from dokkan_eza_link_farmer.integrations.dokkandb.client import DokkanDBClient

        syncer = DokkanSyncer(
            cache_dir=str(tmp_path), client=DokkanDBClient(cache_dir=str(tmp_path))
        )
        cache_file = os.path.join(syncer.cards_dir, "card_5002_glb.json")
        with open(cache_file, "w", encoding="utf-8") as f:
            json.dump({"id": 5002, "name": "Cached Vegeta", "element": 2}, f)

        def mock_get_429(_url: str, **_kwargs: Any) -> _FakeHTTPResponse:
            return _FakeHTTPResponse(status_code=429, headers={"Retry-After": "0"})

        with (
            patch(
                "dokkan_eza_link_farmer.integrations.dokkandb.client.requests.get",
                side_effect=mock_get_429,
            ),
            VirtualClock(),
        ):
            card = syncer.fetch_card_detail_sync(5002, force=True)
            assert card is not None
            assert card["id"] == 5002
            assert card["name"] == "Cached Vegeta"

    def test_dokkandb_corrupted_json_cache_logs_warning_and_falls_back(
        self, tmp_path: Path, caplog: Any
    ) -> None:
        """Validates corrupted JSON caches log diagnostics and fall back cleanly."""
        import requests

        from dokkan_eza_link_farmer.integrations.dokkandb.client import DokkanDBClient

        catalog_cache = tmp_path / "dokkandb_cards_catalog_glb.json"
        catalog_cache.write_text("{corrupted", encoding="utf-8")
        events_cache = tmp_path / "dokkandb_events_glb.json"
        events_cache.write_text("{corrupted", encoding="utf-8")

        def _offline_get(*_args: Any, **_kwargs: Any) -> Any:
            raise requests.exceptions.ConnectionError("offline")

        client = DokkanDBClient(cache_dir=str(tmp_path))
        with (
            patch(
                "dokkan_eza_link_farmer.integrations.dokkandb.client.requests.get",
                side_effect=_offline_get,
            ),
            caplog.at_level("WARNING"),
        ):
            catalog = client.get_cards_catalog(region="glb", force_refresh=True)
            events = client.get_events(region="glb")

        assert catalog == []
        assert events == []
        assert any("Failed reading cached catalog" in rec.message for rec in caplog.records)
        assert any("Failed reading DokkanDB cache" in rec.message for rec in caplog.records)


class TestBoxFilterVerification:
    """Validates Character Box filter enforcement and safe modal interaction."""

    def test_filters_already_active_skips_click(self, tmp_path: Path) -> None:
        from dokkan_eza_link_farmer.automation.scanner.filter_manager import (
            verify_and_enforce_filters,
        )

        adb = FakeADBClient(screen_size=(1080, 2400))
        adb.set_current_frame(
            _make_fast_frame(
                {
                    "tag_sort_released": (850, 1825, 0.99),
                    "tag_filter_on": (850, 1825, 0.99),
                }
            )
        )
        task = BoxScannerTask(
            adb=adb,
            vision=FakeVision(),
            config={},
            output_file=str(tmp_path / "box.json"),
            log_file=str(tmp_path / "scan.log"),
            fresh_scan=True,
            ocr_engine=_empty_ocr,
        )

        res = verify_and_enforce_filters(task)
        assert res is True
        assert adb.tap_history == []

    def test_filter_popup_fails_to_open_aborts_without_misclick(self, tmp_path: Path) -> None:
        from dokkan_eza_link_farmer.automation.scanner.filter_manager import (
            verify_and_enforce_filters,
        )

        adb = FakeADBClient(screen_size=(1080, 2400))
        initial = _make_fast_frame({"tag_sort_released": (850, 1825, 0.99)})
        closed_popup = _make_fast_frame({})
        adb.set_current_frame(initial)
        adb.add_transition(850, 1825, radius=20, next_frame=closed_popup)

        task = BoxScannerTask(
            adb=adb,
            vision=FakeVision(),
            config={},
            output_file=str(tmp_path / "box.json"),
            log_file=str(tmp_path / "scan.log"),
            fresh_scan=True,
            ocr_engine=_empty_ocr,
        )

        res = verify_and_enforce_filters(task)
        assert res is False
        assert len(adb.tap_history) >= 1
        assert all((t["x"], t["y"]) == (850, 1825) for t in adb.tap_history)

    def test_filter_popup_opens_and_enforces_ur_lr(self, tmp_path: Path) -> None:
        from dokkan_eza_link_farmer.automation.scanner.filter_manager import (
            verify_and_enforce_filters,
        )

        adb = FakeADBClient(screen_size=(1080, 2400))
        ur_x_min = int(1080 * 0.58)
        lr_x_min = int(1080 * 0.77)

        initial = _make_fast_frame({"tag_sort_released": (850, 1825, 0.99)})
        popup_unselected = _make_fast_frame(
            {
                "btn_released_selected": (500, 1012, 0.95),
                "btn_ur_unselected": (755 - ur_x_min, 1530, 0.95),
                "btn_lr_unselected": (910 - lr_x_min, 1530, 0.95),
                "button_ok": (540, 2020, 0.95),
            }
        )
        popup_ur_selected = _make_fast_frame(
            {
                "btn_released_selected": (500, 1012, 0.95),
                "btn_ur_selected": (755 - ur_x_min, 1530, 0.95),
                "btn_lr_unselected": (910 - lr_x_min, 1530, 0.95),
                "button_ok": (540, 2020, 0.95),
            }
        )
        popup_both_selected = _make_fast_frame(
            {
                "btn_released_selected": (500, 1012, 0.95),
                "btn_ur_selected": (755 - ur_x_min, 1530, 0.95),
                "btn_lr_selected": (910 - lr_x_min, 1530, 0.95),
                "button_ok": (540, 2020, 0.95),
            }
        )

        adb.set_current_frame(initial)
        adb.add_transition(850, 1825, radius=20, next_frame=popup_unselected)
        adb.add_transition(755, 1530, radius=20, next_frame=popup_ur_selected)
        adb.add_transition(910, 1530, radius=20, next_frame=popup_both_selected)

        task = BoxScannerTask(
            adb=adb,
            vision=FakeVision(),
            config={},
            output_file=str(tmp_path / "box.json"),
            log_file=str(tmp_path / "scan.log"),
            fresh_scan=True,
            ocr_engine=_empty_ocr,
        )

        res = verify_and_enforce_filters(task)
        assert res is True
        tapped_coords = [(t["x"], t["y"]) for t in adb.tap_history]
        assert (850, 1825) in tapped_coords
        assert (755, 1530) in tapped_coords
        assert (910, 1530) in tapped_coords
        assert (540, 2020) in tapped_coords


class TestFreshScanFlag:
    """Validates the --fresh scan flag across BoxScannerTask, engine, and wizards."""

    def test_box_scanner_fresh_scan_discards_existing_box(self) -> None:
        with tempfile.NamedTemporaryFile("w+", suffix=".json", delete=False) as tf:
            payload = {
                "schema_version": 3,
                "total_cards": 2,
                "unique_cards": 2,
                "cards": [
                    {"id": 1001, "name": "Goku A"},
                    {"id": 2002, "name": "Vegeta B"},
                ],
            }
            json.dump(payload, tf)
            tf_path = tf.name

        try:
            # 1. Normal incremental scan: loads existing box
            scanner_incr = BoxScannerTask(
                adb=FakeADBClient(),
                vision=FakeVision(),
                config={},
                output_file=tf_path,
                fresh_scan=False,
                ocr_engine=_empty_ocr,
            )
            assert 1001 in scanner_incr.scanned_cards
            assert len(scanner_incr.scanned_cards) == 2

            # 2. Fresh scan: discards existing box, starts from 0
            scanner_fresh = BoxScannerTask(
                adb=FakeADBClient(),
                vision=FakeVision(),
                config={},
                output_file=tf_path,
                fresh_scan=True,
                ocr_engine=_empty_ocr,
            )
            assert len(scanner_fresh.scanned_cards) == 0
            assert scanner_fresh.fresh_scan is True
        finally:
            if os.path.exists(tf_path):
                os.remove(tf_path)

    def test_wizards_parses_fresh_flags(self) -> None:
        from io import StringIO

        from rich.console import Console

        from dokkan_eza_link_farmer.ui.wizards import handle_box_scan_interactive

        for flag in ("--fresh", "--clean", "--reset", "-f", "--from-scratch"):
            recorded: list[dict[str, Any]] = []

            def _record_scan(rec: list[dict[str, Any]] = recorded, **kw: Any) -> bool:
                rec.append(kw)
                return True

            engine = SimpleNamespace(
                adb=SimpleNamespace(is_connected=lambda: True),
                dokkandb=SimpleNamespace(),
                start_box_scanner=_record_scan,
            )
            console = Console(file=StringIO())

            handle_box_scan_interactive(cast("Any", engine), console, args=["scan-box", flag, "20"])
            assert len(recorded) == 1
            assert recorded[0].get("fresh_scan") is True
            assert recorded[0].get("max_cards_to_scan") == 20


class TestDynamicResolutionScaling:
    """Validates dynamic coordinates scaling across 16:9 (1080x1920) and 20:9 (1080x2400)."""

    def test_dynamic_crop_and_coordinate_helpers(self) -> None:
        from dokkan_eza_link_farmer.automation.scanner.detail_evaluator import (
            get_badge_crop_y,
            get_detail_arrow_l_coords,
            get_detail_arrow_r_coords,
            get_detail_dots_y_ratio,
            get_level_crop_y,
            get_potential_page3_crop_y,
            get_sa_crop_y,
        )
        from dokkan_eza_link_farmer.automation.scanner.swipe_controller import get_counter_crop_y

        # Standard 16:9 (1080x1920)
        aspect_16_9 = 1920 / 1080.0  # 1.7778
        assert get_badge_crop_y(aspect_16_9) == (0.130, 0.200)
        assert get_level_crop_y(aspect_16_9) == (0.765, 0.815)
        assert get_sa_crop_y(aspect_16_9) == (0.880, 0.925)
        assert get_potential_page3_crop_y(aspect_16_9) == (0.650, 0.710)
        assert get_counter_crop_y(aspect_16_9) == (0.80, 0.85)
        assert abs(get_detail_dots_y_ratio(aspect_16_9) - (1840 / 1920.0)) < 1e-4

        rx_16_9, ry_16_9 = get_detail_arrow_r_coords(1080, 1920)
        lx_16_9, ly_16_9 = get_detail_arrow_l_coords(1080, 1920)
        assert rx_16_9 == 687
        assert ry_16_9 == 1840
        assert lx_16_9 == 364
        assert ly_16_9 == 1840

        # Tall 20:9 (1080x2400)
        aspect_20_9 = 2400 / 1080.0  # 2.2222
        assert get_badge_crop_y(aspect_20_9) == (0.205, 0.255)
        assert get_level_crop_y(aspect_20_9) == (0.710, 0.755)
        assert get_sa_crop_y(aspect_20_9) == (0.805, 0.840)
        assert get_potential_page3_crop_y(aspect_20_9) == (0.615, 0.670)
        assert get_counter_crop_y(aspect_20_9) == (0.74, 0.79)
        assert abs(get_detail_dots_y_ratio(aspect_20_9) - (2078 / 2400.0)) < 1e-4

        rx_20_9, ry_20_9 = get_detail_arrow_r_coords(1080, 2400)
        lx_20_9, ly_20_9 = get_detail_arrow_l_coords(1080, 2400)
        assert rx_20_9 == 687
        assert ry_20_9 == 2080
        assert lx_20_9 == 364
        assert ly_20_9 == 2080
