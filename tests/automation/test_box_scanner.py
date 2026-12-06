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
from typing import TYPE_CHECKING, Any
from unittest.mock import MagicMock, patch

if TYPE_CHECKING:
    from pathlib import Path

import numpy as np
from tests.harness.fake_adb import FakeADBClient
from tests.harness.fake_dokkandb import fake_dokkandb_requests_get
from tests.harness.scenario_runner import FakeVision

from dokkan_eza_link_farmer.ai.syncer import DokkanSyncer
from dokkan_eza_link_farmer.automation.scanner.card_registry import register_card
from dokkan_eza_link_farmer.automation.scanner.catalog_matcher import (
    CatalogMatcher,
    normalize_title,
)
from dokkan_eza_link_farmer.automation.scanner.detail_evaluator import detect_rainbow_star
from dokkan_eza_link_farmer.automation.tasks.box_scanner import BoxScannerTask


def _empty_ocr(_img: Any) -> tuple[list[Any], float]:
    return [], 0.0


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

    def test_wrap_around_cycle_detection_stops_scan(self) -> None:
        adb = FakeADBClient(screen_size=(1080, 1920))
        adb.set_current_frame(np.zeros((1920, 1080, 3), dtype=np.uint8))
        scanner = BoxScannerTask(
            adb=adb,
            vision=FakeVision(),
            config={"pure_grid_mode": False},
            fresh_scan=True,
            ocr_engine=_empty_ocr,
        )

        # Mock scan_detail_screen to return 20 distinct cards, then loop back to card 1000
        cards_sequence = [
            ({"id": 1000 + i, "name": f"Card {i}", "rarity": 4}, 0.95, False, False, 100)
            for i in range(20)
        ]
        cards_sequence.append(
            ({"id": 1000, "name": "Card 0", "rarity": 4}, 0.95, False, False, 100)
        )

        seq_iter = iter(cards_sequence)

        def mock_scan(*_args: Any, **_kwargs: Any) -> tuple[dict[str, Any], float, bool, bool, int]:
            return next(seq_iter)

        with (
            patch(
                "dokkan_eza_link_farmer.automation.tasks.box_scanner.scan_detail_screen",
                side_effect=mock_scan,
            ),
            patch(
                "dokkan_eza_link_farmer.automation.tasks.box_scanner.advance_to_next_card",
                return_value=(np.zeros((1920, 1080, 3), dtype=np.uint8), True),
            ),
            patch.object(scanner, "is_card_details_screen", return_value=True),
            patch(
                "dokkan_eza_link_farmer.automation.tasks.box_scanner.ensure_detail_page_3",
                return_value=np.zeros((1920, 1080, 3), dtype=np.uint8),
            ),
            patch.object(scanner, "_save_box"),
        ):
            scanner.run()

        # Should have scanned exactly 20 cards and stopped at wrap-around to card 1000
        assert len(scanner.scanned_cards) == 20
        assert scanner.is_running is False


class TestDokkanSyncerInMemory:
    """Validates in-memory DokkanSyncer synchronization and caching."""

    def test_syncer_catalog_and_lazy_box_details(self) -> None:
        from dokkan_eza_link_farmer.integrations.dokkandb_client import DokkanDBClient

        with tempfile.TemporaryDirectory() as tmpdir:
            client = DokkanDBClient(cache_dir=tmpdir)
            syncer = DokkanSyncer(cache_dir=tmpdir, client=client)

            with patch(
                "dokkan_eza_link_farmer.integrations.dokkandb_client.requests.get",
                side_effect=fake_dokkandb_requests_get,
            ):
                catalog = syncer.sync_catalog(force=True)
                assert len(catalog) == 4
                ids = [c["id"] for c in catalog]
                assert 1001 in ids
                assert 1002 in ids

                # Lazy details fetching for box
                box_file = os.path.join(tmpdir, "user_box.json")
                with open(box_file, "w", encoding="utf-8") as f:
                    json.dump(
                        {
                            "schema_version": 3,
                            "cards": [{"id": 1001, "is_rainbow": True, "is_eza": True}],
                        },
                        f,
                    )

                cards = syncer.sync_user_box_details(user_box_file=box_file, concurrency=1)
                assert len(cards) == 1
                assert cards[0].id == 1001
                assert cards[0].is_rainbow is True
                assert cards[0].is_eza is True

    def test_syncer_delegates_http_to_injected_client(self) -> None:
        """Validates that DokkanSyncer delegates catalog, detail, and thumbnail fetches to its injected client."""
        with tempfile.TemporaryDirectory() as tmpdir:
            mock_client = MagicMock()
            mock_client.fetch_all_catalog_chunks.return_value = [
                {"id": 1001, "name": "Injected Goku", "rarity": 5}
            ]
            mock_client.fetch_card_detail_with_retry.return_value = {
                "id": 1001,
                "name": "Injected Goku",
                "element": 1,
            }
            mock_client.download_thumbnail.return_value = True

            syncer = DokkanSyncer(cache_dir=tmpdir, client=mock_client)
            catalog = syncer.sync_catalog(force=True)
            assert len(catalog) == 1
            mock_client.fetch_all_catalog_chunks.assert_called_once()

            detail = syncer.fetch_card_detail_sync(1001, force=True)
            assert detail is not None
            assert detail["name"] == "Injected Goku"
            mock_client.fetch_card_detail_with_retry.assert_called_once_with(
                1001, region="glb", has_cached_fallback=False
            )

            downloaded = syncer.sync_thumbnails(cards=catalog, max_workers=1)
            assert downloaded == 1
            mock_client.download_thumbnail.assert_called_once()

    def test_syncer_429_retry_and_backoff(self) -> None:
        """Validates that HTTP 429 rate-limiting triggers exponential backoff and retries."""
        from dokkan_eza_link_farmer.integrations.dokkandb_client import DokkanDBClient

        with tempfile.TemporaryDirectory() as tmpdir:
            syncer = DokkanSyncer(cache_dir=tmpdir, client=DokkanDBClient(cache_dir=tmpdir))
            call_count = 0

            def mock_get(_url: str, **_kwargs: Any) -> MagicMock:
                nonlocal call_count
                call_count += 1
                mock_resp = MagicMock()
                if call_count < 3:
                    mock_resp.status_code = 429
                    mock_resp.headers = {"Retry-After": "0"}
                    return mock_resp
                mock_resp.status_code = 200
                mock_resp.json.return_value = [{"id": 5001, "name": "Recovered Goku", "element": 1}]
                return mock_resp

            with (
                patch(
                    "dokkan_eza_link_farmer.integrations.dokkandb_client.requests.get",
                    side_effect=mock_get,
                ),
                patch("time.sleep") as mock_sleep,
            ):
                card = syncer.fetch_card_detail_sync(5001, force=True)
                assert card is not None
                assert card["id"] == 5001
                assert call_count == 3
                assert mock_sleep.call_count >= 2

    def test_syncer_429_exhausted_falls_back_to_cache(self) -> None:
        """Validates that if retries are exhausted on 429, it gracefully falls back to existing cache."""
        from dokkan_eza_link_farmer.integrations.dokkandb_client import DokkanDBClient

        with tempfile.TemporaryDirectory() as tmpdir:
            syncer = DokkanSyncer(cache_dir=tmpdir, client=DokkanDBClient(cache_dir=tmpdir))
            cache_file = os.path.join(syncer.cards_dir, "card_5002_glb.json")
            with open(cache_file, "w", encoding="utf-8") as f:
                json.dump({"id": 5002, "name": "Cached Vegeta", "element": 2}, f)

            def mock_get_429(_url: str, **_kwargs: Any) -> MagicMock:
                mock_resp = MagicMock()
                mock_resp.status_code = 429
                mock_resp.headers = {"Retry-After": "0"}
                return mock_resp

            with (
                patch(
                    "dokkan_eza_link_farmer.integrations.dokkandb_client.requests.get",
                    side_effect=mock_get_429,
                ),
                patch("time.sleep"),
            ):
                # force=True would normally try network, but should smoothly fallback to cache on 429
                card = syncer.fetch_card_detail_sync(5002, force=True)
                assert card is not None
                assert card["id"] == 5002
                assert card["name"] == "Cached Vegeta"

    def test_dokkandb_corrupted_json_cache_logs_warning_and_falls_back(
        self, tmp_path: Path, caplog: Any
    ) -> None:
        """Validates corrupted JSON caches log diagnostics and fall back cleanly."""
        import requests

        from dokkan_eza_link_farmer.integrations.dokkandb_client import DokkanDBClient

        catalog_cache = tmp_path / "dokkandb_cards_catalog_glb.json"
        catalog_cache.write_text("{corrupted", encoding="utf-8")
        events_cache = tmp_path / "dokkandb_events_glb.json"
        events_cache.write_text("{corrupted", encoding="utf-8")

        def _offline_get(*_args: Any, **_kwargs: Any) -> Any:
            raise requests.exceptions.ConnectionError("offline")

        client = DokkanDBClient(cache_dir=str(tmp_path))
        with (
            patch(
                "dokkan_eza_link_farmer.integrations.dokkandb_client.requests.get",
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

    def test_filters_already_active_skips_click(self) -> None:
        from dokkan_eza_link_farmer.automation.scanner.filter_manager import (
            verify_and_enforce_filters,
        )

        task = MagicMock()
        task.adb.screencap.return_value = np.zeros((2400, 1080, 3), dtype=np.uint8)
        task.adb.get_screen_size.return_value = (1080, 2400)

        def _find_tag(_s: Any, t: str, **_kw: Any) -> tuple[int, int, float] | None:
            return (850, 1825, 0.99) if "tag_" in t else None

        task.vision.find_template.side_effect = _find_tag

        res = verify_and_enforce_filters(task)
        assert res is True
        task.adb.tap.assert_not_called()

    def test_filter_popup_fails_to_open_aborts_without_misclick(self) -> None:
        from dokkan_eza_link_farmer.automation.scanner.filter_manager import (
            verify_and_enforce_filters,
        )

        task = MagicMock()
        task.adb.screencap.return_value = np.zeros((2400, 1080, 3), dtype=np.uint8)
        task.adb.get_screen_size.return_value = (1080, 2400)
        task.vision.find_template.return_value = None
        task.vision.find_yellow_sort_button.return_value = (850, 1825)
        task.vision.is_filter_dialog_open.return_value = False

        res = verify_and_enforce_filters(task)
        assert res is False
        for call_args in task.adb.tap.call_args_list:
            x, y = call_args[0][0], call_args[0][1]
            assert (x, y) == (850, 1825)

    def test_filter_popup_opens_and_enforces_ur_lr(self) -> None:
        from dokkan_eza_link_farmer.automation.scanner.filter_manager import (
            verify_and_enforce_filters,
        )

        task = MagicMock()
        task.adb.screencap.return_value = np.zeros((2400, 1080, 3), dtype=np.uint8)
        task.adb.get_screen_size.return_value = (1080, 2400)
        task.vision.find_yellow_sort_button.return_value = (850, 1825)
        task.vision.is_filter_dialog_open.return_value = True

        def mock_find_template(_s: Any, name: str, **_kw: Any) -> tuple[int, int, float] | None:
            if "button_ok" in name:
                return (540, 2020, 0.95)
            if "btn_ur_unselected" in name:
                return (755, 1530, 0.95)
            if "btn_lr_unselected" in name:
                return (910, 1530, 0.95)
            return None

        task.vision.find_template.side_effect = mock_find_template
        task.vision.is_filter_ur_selected.return_value = False
        task.vision.is_filter_lr_selected.return_value = False
        task.vision.is_filter_released_selected.return_value = True
        task.vision.get_filter_ur_coords.return_value = (755, 1530)
        task.vision.get_filter_lr_coords.return_value = (910, 1530)

        res = verify_and_enforce_filters(task)
        assert res is True
        tapped_coords = [(c[0][0], c[0][1]) for c in task.adb.tap.call_args_list]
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

            from typing import cast
            from unittest.mock import patch

            with patch(
                "dokkan_eza_link_farmer.automation.scanner.box_storage.get_user_box_card_ids",
                return_value=[1001, 1002],
            ):
                handle_box_scan_interactive(
                    cast("Any", engine), console, args=["scan-box", flag, "20"]
                )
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
