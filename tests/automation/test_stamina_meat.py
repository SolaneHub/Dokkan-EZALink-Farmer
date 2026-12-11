from __future__ import annotations

from typing import Any

import numpy as np
import pytest
from tests.harness.fake_adb import FakeADBClient
from tests.harness.fake_clock import VirtualClock
from tests.harness.fake_vision_frames import paste_template_on_canvas
from tests.harness.scenario_runner import FakeVision

from dokkan_scouter.automation.stamina_meat import (
    AGED_MEAT_STA_VALUES,
    AgedMeatPlanner,
    MeatItemDetection,
    RestoreStaInspection,
    inspect_restore_sta_screen,
)
from dokkan_scouter.automation.tasks.base_task import BaseTask
from dokkan_scouter.automation.tasks.stage_farm import StageFarmTask
from dokkan_scouter.automation.vision import SHARED_OCR_CACHE, Vision


@pytest.fixture(scope="module")
def shared_vision() -> Vision:
    """Module-scoped Vision instance reusing loaded templates and pyramids."""
    return Vision()


class TestHomogeneousAgedMeatRefill:
    """Verifies balanced/homogeneous S (20), M (60), L (100) Aged Meat consumption and meat flag."""

    def test_stamina_refill_never_uses_dragon_stones(self, shared_vision: Vision) -> None:
        fake_adb = FakeADBClient()
        vision = FakeVision(fallback=shared_vision)

        # Case 1: Refill mode disabled -> Cancel
        config1 = {"farming": {"stamina_refill_mode": "none"}}
        task1 = BaseTask(adb=fake_adb, vision=vision, config=config1)
        res1 = task1.handle_stamina_refill(1080, 2400, {"cancel_button": (324, 1440)})
        assert res1 is False
        assert fake_adb.tap_history[-1]["x"] == 324
        assert fake_adb.tap_history[-1]["y"] == 1440

        # Case 2: Refill mode meat, but no meat available -> Cancel, NEVER Dragon Stones
        config2 = {"farming": {"stamina_refill_mode": "meat"}}
        task2 = BaseTask(adb=fake_adb, vision=vision, config=config2)
        fake_adb.set_current_frame(np.zeros((2400, 1080, 3), dtype=np.uint8))
        res2 = task2.handle_stamina_refill(1080, 2400, {"cancel_button": (324, 1440)})
        assert res2 is False
        assert fake_adb.tap_history[-1]["x"] == 324
        assert fake_adb.tap_history[-1]["y"] == 1440

    def test_equal_stocks_rotate_homogeneously_without_draining_l_or_m(self) -> None:
        planner = AgedMeatPlanner()
        counts = {"S": 5, "M": 5, "L": 5}
        seq: list[str] = []
        for _ in range(9):
            sz = planner.choose_next_size(counts)
            assert sz is not None
            seq.append(sz)
            counts[sz] -= 1
            planner.record_usage(sz)

        # Must rotate uniformly S -> M -> L -> S -> M -> L -> S -> M -> L
        assert seq == ["S", "M", "L", "S", "M", "L", "S", "M", "L"]
        assert counts == {"S": 2, "M": 2, "L": 2}

    def test_unequal_stocks_equalize_from_highest_inventory_first(self) -> None:
        planner = AgedMeatPlanner()
        counts = {"S": 10, "M": 7, "L": 4}
        seq: list[str] = []
        for _ in range(9):
            sz = planner.choose_next_size(counts)
            assert sz is not None
            seq.append(sz)
            counts[sz] -= 1
            planner.record_usage(sz)

        # L must remain untouched until S and M drop down to 4
        assert counts["L"] == 4
        assert counts == {"S": 4, "M": 4, "L": 4}

    def test_final_run_small_needed_sta_prefers_s_to_avoid_waste(self) -> None:
        planner = AgedMeatPlanner()
        counts = {"S": 5, "M": 10, "L": 10}
        assert planner.choose_next_size(counts, needed_sta=15, runs_remaining=1) == "S"

    def test_plan_accumulates_needed_sta_homogeneously(self) -> None:
        planner = AgedMeatPlanner()
        counts = {"S": 8, "M": 8, "L": 8}
        plan = planner.choose_refill_plan(counts, needed_sta=27)
        total_sta = sum(AGED_MEAT_STA_VALUES[s] for s in plan)
        assert total_sta >= 27
        assert plan == ["S", "M"]

    def test_ocr_inspection_ignores_dragon_stone_and_parses_meat_counts(
        self, shared_vision: Vision
    ) -> None:
        vision = shared_vision
        screen = np.full((2400, 1080, 3), 20, dtype=np.uint8)
        paste_template_on_canvas(screen, "button_ok", 720, 1650, vision=vision)
        fake_ocr_results = [
            ([[100, 600], [500, 600], [500, 640], [100, 640]], "Dragon Stone"),
            ([[700, 600], [850, 600], [850, 640], [700, 640]], "x608"),
            ([[100, 900], [500, 900], [500, 940], [100, 940]], "Aged Meat (S)"),
            ([[550, 900], [680, 900], [680, 940], [550, 940]], "x12"),
            ([[820, 900], [880, 900], [880, 940], [820, 940]], "+"),
            ([[100, 1100], [500, 1100], [500, 1140], [100, 1140]], "Aged Meat (M)"),
            ([[550, 1100], [680, 1100], [680, 1140], [550, 1140]], "x8"),
            ([[820, 1100], [880, 1100], [880, 1140], [820, 1140]], "+"),
            ([[100, 1300], [500, 1300], [500, 1340], [100, 1340]], "Aged Meat (L)"),
            ([[550, 1300], [680, 1300], [680, 1340], [550, 1340]], "x3"),
            ([[820, 1300], [880, 1300], [880, 1340], [820, 1340]], "+"),
        ]

        def _fake_ocr(_img: Any) -> tuple[list[Any], None]:
            return (fake_ocr_results, None)

        insp = inspect_restore_sta_screen(screen, vision, ocr=_fake_ocr)
        assert insp.counts == {"S": 12, "M": 8, "L": 3}
        assert insp.items["S"].tap_coords == (850, 920)
        assert insp.items["M"].tap_coords == (850, 1120)
        assert insp.items["L"].tap_coords == (850, 1320)

    def test_use_meat_flag_overrides_config_and_selects_highest_stock_meat(
        self, shared_vision: Vision, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        fake_adb = FakeADBClient()
        vision = shared_vision
        # Even though config has stamina_refill_mode='none', use_meat=True enables meat refill
        config = {"farming": {"stamina_refill_mode": "none"}}
        task = StageFarmTask(adb=fake_adb, vision=vision, config=config, use_meat=True)
        assert task.get_stamina_refill_mode() == "meat"

        fake_ocr_results = [
            ([[100, 900], [500, 900], [500, 940], [100, 940]], "Aged Meat (S)"),
            ([[550, 900], [680, 900], [680, 940], [550, 940]], "x20"),
            ([[820, 900], [880, 900], [880, 940], [820, 940]], "+"),
            ([[100, 1100], [500, 1100], [500, 1140], [100, 1140]], "Aged Meat (M)"),
            ([[550, 1100], [680, 1100], [680, 1140], [550, 1140]], "x5"),
            ([[820, 1100], [880, 1100], [880, 1140], [820, 1140]], "+"),
            ([[100, 1300], [500, 1300], [500, 1340], [100, 1340]], "Aged Meat (L)"),
            ([[550, 1300], [680, 1300], [680, 1340], [550, 1340]], "x2"),
            ([[820, 1300], [880, 1300], [880, 1340], [820, 1340]], "+"),
        ]

        def _fake_ocr(_img: Any) -> tuple[list[Any], None]:
            return (fake_ocr_results, None)

        non_blank = np.full((2400, 1080, 3), 25, dtype=np.uint8)
        paste_template_on_canvas(non_blank, "button_ok", 720, 1650, vision=vision)
        fake_adb.set_current_frame(non_blank)
        monkeypatch.setitem(SHARED_OCR_CACHE, "instance", _fake_ocr)

        ok = task.handle_stamina_refill(1080, 2400, {"cancel_button": (324, 1440)})
        assert ok is True
        # Must tap S (+ button at 850, 920) then OK (near 720, 1650)
        assert fake_adb.tap_history[0]["x"] == 850
        assert fake_adb.tap_history[0]["y"] == 920
        assert abs(fake_adb.tap_history[1]["x"] - 720) <= 15
        assert abs(fake_adb.tap_history[1]["y"] - 1650) <= 15
        assert task.meat_planner.session_used == {"S": 1, "M": 0, "L": 0}

    def test_zero_overflow_never_exceeds_max_sta(self) -> None:
        planner = AgedMeatPlanner()
        counts = {"S": 10, "M": 10, "L": 10}
        # Headroom = 42 (380/422): L (100) and M (60) would exceed 422 -> ONLY S allowed
        assert planner.choose_next_size(counts, current_sta=380, max_sta=422) == "S"
        assert (
            AgedMeatPlanner.compute_safe_quantity("S", current_sta=380, max_sta=422, needed_sta=40)
            == 2
        )
        assert AgedMeatPlanner.compute_safe_quantity("M", current_sta=380, max_sta=422) == 0

        # Headroom = 12 (410/422): even S (20) would exceed 422 -> must return None (no extra)
        assert planner.choose_next_size(counts, current_sta=410, max_sta=422) is None
        assert AgedMeatPlanner.compute_safe_quantity("S", current_sta=410, max_sta=422) == 0

    def test_real_3screen_flow_switches_from_l_to_s_and_clamps_quantity_under_max_sta(
        self, shared_vision: Vision, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        fake_adb = FakeADBClient()
        vision = shared_vision
        task = BaseTask(adb=fake_adb, vision=vision, config={}, use_meat=True)
        task.last_sta_required = 54  # e.g. Boosted Area 39-3

        seq = iter(
            [
                RestoreStaInspection(
                    modal_kind="choice",
                    generic_meat_button=(847, 1381),
                    cancel_button=(538, 1770),
                    current_sta=23,
                    max_sta=422,
                ),
                RestoreStaInspection(
                    modal_kind="confirm_item",
                    selected_size="L",
                    qty_to_use=5,
                    current_sta=23,
                    max_sta=422,
                    after_sta=523,
                    change_button=(845, 1026),
                    minus_button=(329, 1275),
                    plus_button=(751, 1274),
                    ok_button=(778, 1582),
                    cancel_button=(303, 1575),
                ),
                RestoreStaInspection(
                    modal_kind="select_item",
                    items={
                        "S": MeatItemDetection(size="S", tap_coords=(215, 1055), owned_count=225),
                        "M": MeatItemDetection(size="M", tap_coords=(430, 1055), owned_count=143),
                        "L": MeatItemDetection(size="L", tap_coords=(634, 1056), owned_count=68),
                    },
                    back_button=(153, 1692),
                ),
                RestoreStaInspection(
                    modal_kind="confirm_item",
                    selected_size="S",
                    qty_to_use=5,
                    current_sta=23,
                    max_sta=422,
                    after_sta=123,
                    change_button=(845, 1026),
                    minus_button=(329, 1275),
                    plus_button=(751, 1274),
                    ok_button=(778, 1582),
                    cancel_button=(303, 1575),
                ),
                RestoreStaInspection(
                    modal_kind="confirm_item",
                    selected_size="S",
                    qty_to_use=2,
                    current_sta=23,
                    max_sta=422,
                    after_sta=63,
                    change_button=(845, 1026),
                    minus_button=(329, 1275),
                    plus_button=(751, 1274),
                    ok_button=(778, 1582),
                    cancel_button=(303, 1575),
                ),
                RestoreStaInspection(
                    modal_kind="confirm_use",
                    after_sta=63,
                    max_sta=422,
                    ok_button=(776, 1457),
                    cancel_button=(302, 1450),
                ),
                RestoreStaInspection(
                    modal_kind="restored",
                    ok_button=(542, 1335),
                ),
            ]
        )

        select_item_frame = np.zeros((2400, 1080, 3), dtype=np.uint8)
        paste_template_on_canvas(
            select_item_frame, "header_select_sta_item", 550, 765, vision=vision
        )
        blank_frame = np.zeros((2400, 1080, 3), dtype=np.uint8)
        fake_adb.set_current_frame(blank_frame)
        fake_adb.add_transition(845, 1026, radius=40, next_frame=select_item_frame)
        fake_adb.add_transition(153, 1692, radius=40, next_frame=blank_frame)

        def _next_inspection(*_args: Any, **_kwargs: Any) -> RestoreStaInspection:
            return next(seq)

        monkeypatch.setattr(
            "dokkan_scouter.automation.tasks.base_task.inspect_restore_sta_screen",
            _next_inspection,
        )

        with VirtualClock():
            ok = task.handle_stamina_refill(1080, 2400, {"cancel_button": (538, 1770)})

        assert ok is True
        taps = [(t["x"], t["y"]) for t in fake_adb.tap_history]
        assert taps == [
            (847, 1381),
            (845, 1026),
            (215, 1055),
            (153, 1692),
            (329, 1275),
            (329, 1275),
            (329, 1275),
            (778, 1582),
            (776, 1457),
            (542, 1335),
        ]
        assert task.meat_planner.session_used == {"S": 2, "M": 0, "L": 0}

    def test_crop_ocr_reads_missing_qty_and_distinguishes_confirm_use_and_restored(
        self, shared_vision: Vision
    ) -> None:
        vision = shared_vision
        screen = np.full((2400, 1080, 3), 25, dtype=np.uint8)

        def fake_ocr(img: np.ndarray) -> tuple[list[Any], None]:
            # Crop region has height < 150px
            if img.shape[0] < 150:
                return ([([[10, 10], [40, 10], [40, 40], [10, 40]], "7", 0.99)], None)
            return (
                [
                    ([[450, 750], [650, 750], [650, 790], [450, 790]], "Restore STA", 0.99),
                    ([[350, 890], [520, 890], [520, 920], [350, 920]], "Aged Meat (M)", 0.99),
                    ([[400, 1010], [470, 1010], [470, 1040], [400, 1040]], "Owned", 0.99),
                    ([[590, 1010], [650, 1010], [650, 1040], [590, 1040]], "143", 0.99),
                    ([[800, 1010], [890, 1010], [890, 1040], [800, 1040]], "Change", 0.99),
                    ([[460, 1180], [620, 1180], [620, 1205], [460, 1205]], "Item(s) to Use", 0.99),
                    ([[810, 1405], [900, 1405], [900, 1435], [810, 1435]], "442/422", 0.99),
                ],
                None,
            )

        insp_confirm = inspect_restore_sta_screen(screen, vision, ocr=fake_ocr)
        assert insp_confirm.modal_kind == "confirm_item"
        assert insp_confirm.selected_size == "M"
        assert insp_confirm.qty_to_use == 7
        assert insp_confirm.after_sta == 442
        assert insp_confirm.max_sta == 422

        def fake_ocr_confirm_use(_img: np.ndarray) -> tuple[list[Any], None]:
            return (
                [
                    ([[450, 890], [650, 890], [650, 920], [450, 920]], "Restore STA", 0.99),
                    (
                        [[360, 1005], [720, 1005], [720, 1030], [360, 1030]],
                        "Use item(s) to restore STA?",
                        0.99,
                    ),
                    ([[840, 1210], [910, 1210], [910, 1240], [840, 1240]], "63/422", 0.99),
                ],
                None,
            )

        insp_use = inspect_restore_sta_screen(screen, vision, ocr=fake_ocr_confirm_use)
        assert insp_use.modal_kind == "confirm_use"
        assert insp_use.after_sta == 63
        assert insp_use.max_sta == 422
        assert insp_use.change_button is None

        def fake_ocr_restored(_img: np.ndarray) -> tuple[list[Any], None]:
            return (
                [
                    ([[450, 1030], [650, 1030], [650, 1060], [450, 1060]], "Restore STA", 0.99),
                    (
                        [[410, 1165], [670, 1165], [670, 1190], [410, 1190]],
                        "STA has been restored.",
                        0.99,
                    ),
                ],
                None,
            )

        insp_done = inspect_restore_sta_screen(screen, vision, ocr=fake_ocr_restored)
        assert insp_done.modal_kind == "restored"
        assert insp_done.ok_button == (540, int(2400 * 0.556))

    def test_record_stage_sta_avoids_double_boost_and_refreshes_please_confirm(
        self, shared_vision: Vision, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        fake_adb = FakeADBClient()
        vision = shared_vision
        task = BaseTask(adb=fake_adb, vision=vision, config={}, use_meat=True)
        task.use_boost = True
        screen = np.full((2400, 1080, 3), 25, dtype=np.uint8)

        def _ocr_54(_s: Any) -> tuple[list[Any], None]:
            return ([(None, "STA 54", 0.99)], None)

        def _ocr_27(_s: Any) -> tuple[list[Any], None]:
            return ([(None, "STA 27", 0.99)], None)

        # Case 1: Boost already ON (no button_boost_off on screen), banner already shows 54 -> must NOT double to 108
        monkeypatch.setitem(SHARED_OCR_CACHE, "instance", _ocr_54)
        task.record_stage_sta_from_row(screen, 800, 1080, 2400)
        assert task.last_sta_required == 54

        # Case 2: Boost OFF on screen (button_boost_off visible), banner shows 27 -> doubles to 54
        screen_boost_off = np.full((2400, 1080, 3), 25, dtype=np.uint8)
        paste_template_on_canvas(screen_boost_off, "button_boost_off", 700, 1850, vision=vision)
        monkeypatch.setitem(SHARED_OCR_CACHE, "instance", _ocr_27)
        task.record_stage_sta_from_row(screen_boost_off, 800, 1080, 2400)
        assert task.last_sta_required == 54

        # Case 3: Attempt Again modal dismiss refreshes screencap after toggling Boost ON before parsing STA Required
        before_screen = np.zeros((2400, 1080, 3), dtype=np.uint8)
        after_screen = np.full((2400, 1080, 3), 25, dtype=np.uint8)
        fake_adb.set_current_frame(before_screen)
        fake_adb.add_transition(685, 1310, radius=40, next_frame=after_screen)
        seen_pixels: list[int] = []

        def fake_confirm_ocr(sc: np.ndarray) -> tuple[list[Any], None]:
            seen_pixels.append(int(sc[0, 0, 0]))
            return (
                [
                    ([[100, 900], [400, 900], [400, 940], [100, 940]], "STA Required 54", 0.99),
                    ([[100, 1000], [300, 1000], [300, 1040], [100, 1040]], "22/422", 0.99),
                ],
                None,
            )

        monkeypatch.setitem(SHARED_OCR_CACHE, "instance", fake_confirm_ocr)
        task.dismiss_results_and_popups(
            1080,
            2400,
            {"ok_button": (776, 1671), "cancel_button": (304, 1672), "boost_off": (685, 1310)},
            screen=before_screen,
        )

        assert seen_pixels == [25]
        assert task.last_sta_required == 54
        assert task.last_sta_current == 22
        assert task.last_sta_max == 422
