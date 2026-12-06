from __future__ import annotations

import os
import stat
import sys
from typing import TYPE_CHECKING, Any

import pytest

if TYPE_CHECKING:
    from collections.abc import Iterator
    from pathlib import Path
from tests.harness.fake_adb import FakeADBClient
from tests.harness.fake_dokkandb import (
    FakeDokkanDBClient,
    fake_dokkandb_requests_get,
)

from dokkan_eza_link_farmer.core.i18n import get_available_languages, get_language, set_language, t
from dokkan_eza_link_farmer.core.system_tools import (
    AppPaths,
    ToolLocator,
    get_config_path,
    get_resource_path,
)


class TestI18n:
    @pytest.fixture(autouse=True)
    def reset_language(self) -> Iterator[None]:
        set_language("en")
        yield
        set_language("en")

    def test_available_languages(self) -> None:
        langs = get_available_languages()
        assert "en" in langs
        assert "it" in langs

    def test_set_and_get_language(self) -> None:
        assert set_language("it")
        assert get_language() == "it"

        assert set_language("en")
        assert get_language() == "en"

    def test_invalid_language_fallback(self) -> None:
        res = set_language("nonexistent_lang_code")
        assert not res
        assert get_language() == "en"

    def test_translation_lookup(self) -> None:
        set_language("en")
        en_val = t("cli.banner_subtitle")
        assert "CLI & Discord" in en_val
        assert "Chamber of Spirit and Time" in en_val

        set_language("it")
        it_val = t("cli.banner_subtitle")
        assert "CLI & Discord" in it_val
        assert "Stanza dello Spirito e del Tempo" in it_val
        assert en_val != it_val

    def test_parameter_interpolation(self) -> None:
        set_language("en")
        interpolated = t("tasks.device_connected", serial="TEST_DEVICE", res="1080x1920")
        assert "TEST_DEVICE" in interpolated
        assert "1080x1920" in interpolated

    def test_missing_key_fallback_to_raw_key(self) -> None:
        unknown_key = "some.completely.unknown.nested.key"
        result = t(unknown_key)
        assert result == unknown_key


class TestFakeDokkanDBHarness:
    """Verifies that FakeDokkanDBClient satisfies all interface and catalog requirements in-memory."""

    def test_zbattles_in_memory(self, fake_dokkandb: FakeDokkanDBClient) -> None:
        zbattles = fake_dokkandb.get_zbattles()
        assert len(zbattles) > 0
        assert all("name" in z for z in zbattles)
        assert all(z.get("is_currently_open") for z in zbattles)

    def test_events_and_growth_chamber(self, fake_dokkandb: FakeDokkanDBClient) -> None:
        events = fake_dokkandb.get_events()
        assert len(events) > 0
        chamber = fake_dokkandb.get_chamber_of_spirit_and_time()
        assert chamber is not None
        assert "chamber of spirit and time" in chamber.get("name", "").lower()
        assert chamber.get("banner_local_path") is not None

    def test_categories_and_links(self, fake_dokkandb: FakeDokkanDBClient) -> None:
        cats = fake_dokkandb.get_categories()
        links = fake_dokkandb.get_links()
        assert len(cats) > 0
        assert len(links) > 0
        pure_saiyans = next((c for c in cats if c.get("id") == 1), None)
        assert pure_saiyans is not None

    def test_cards_catalog_and_card_details(self, fake_dokkandb: FakeDokkanDBClient) -> None:
        catalog = fake_dokkandb.get_cards_catalog()
        assert len(catalog) > 0
        card_1001 = fake_dokkandb.get_card(1001)
        assert card_1001 is not None
        assert card_1001["id"] == 1001
        assert "Guards" in card_1001.get("passive_skill_description", "")

    def test_search_and_linking_partners(self, fake_dokkandb: FakeDokkanDBClient) -> None:
        from dokkan_eza_link_farmer.ai.syncer import find_best_linking_partners

        goku_cards = fake_dokkandb.search_cards("Goku")
        assert len(goku_cards) > 0
        partners = find_best_linking_partners(fake_dokkandb, 1001)
        assert isinstance(partners, list)

    def test_http_request_interceptor(self) -> None:
        resp_chunk1 = fake_dokkandb_requests_get(
            "https://api.dokkandb.com/api/cards-catalog-with-transformations?chunk=1"
        )
        assert resp_chunk1.status_code == 200
        assert len(resp_chunk1.json()) > 0

        resp_card = fake_dokkandb_requests_get("https://api.dokkandb.com/api/card?code=1001")
        assert resp_card.status_code == 200
        assert resp_card.json()[0]["id"] == 1001

        resp_img = fake_dokkandb_requests_get(
            "https://enaskhebnjtktdfszdcb.supabase.co/storage/v1/object/public/assets/mirror/thumb.png"
        )
        assert resp_img.status_code == 200
        assert len(resp_img.content) > 50

        resp_cat_lead = fake_dokkandb_requests_get(
            "https://api.dokkandb.com/api/category-leaders?code=1"
        )
        assert resp_cat_lead.status_code == 200
        assert len(resp_cat_lead.json()) > 0

    def test_category_leaders_in_memory(self, fake_dokkandb: FakeDokkanDBClient) -> None:
        from dokkan_eza_link_farmer.ai.dokkandb_parser import build_category_leaders_map

        leaders = fake_dokkandb.get_category_leaders(1)
        assert len(leaders) > 0
        leader_map = build_category_leaders_map(leaders, 1)
        assert 1001 in leader_map
        parsed = leader_map[1001]
        assert parsed["base_boost_pct"] == 170.0
        assert parsed["ki"] == 3
        assert parsed["is_main_leader"] is True

    def test_offline_dokkandb_resilience_fuzz_50_iterations(self) -> None:
        """Fast Test Loop: verifies 50 offline fuzz stress iterations for DokkanDB resilience."""
        from tools.fuzz_dokkandb_offline import run_dokkandb_fuzzer

        passed, failed, elapsed = run_dokkandb_fuzzer(num_runs=50, seed=1337, verbose=False)
        assert failed == 0, f"Offline fuzzer detected {failed} failures"
        assert passed == 50
        assert elapsed < 10.0, f"Fuzzing took too long: {elapsed:.2f}s"


class TestSystemTools:
    def test_get_resource_path(self) -> None:
        res_path = get_resource_path("templates")
        assert os.path.isdir(res_path), (
            f"Resource path '{res_path}' should be an existing directory"
        )

        locales_path = get_resource_path("locales")
        assert os.path.isdir(locales_path), (
            f"Locales path '{locales_path}' should be an existing directory"
        )

    def test_get_config_path(self) -> None:
        import yaml

        cfg_path = get_config_path("config/settings.yaml")
        assert os.path.isfile(cfg_path), (
            f"Config path '{cfg_path}' should resolve to an existing file"
        )
        with open(cfg_path, encoding="utf-8") as f:
            raw_cfg = yaml.safe_load(f)
        assert raw_cfg.get("schema_version") == 3
        assert "ai_teambuilder" not in raw_cfg
        assert "ai" not in raw_cfg
        assert raw_cfg.get("endgame", {}).get("max_attempts") == 5

    def test_diagnose_system_structure(self) -> None:
        diag = ToolLocator.diagnose_system()
        assert "os" in diag
        assert "platform" in diag
        assert "python_version" in diag
        assert "scrcpy" in diag
        assert "adb" in diag
        assert "found" in diag["adb"]
        assert "found" in diag["scrcpy"]
        assert "install_help" in diag


class TestAppPaths:
    """Verifies AppPaths single source of truth, fallbacks, and env overrides."""

    def test_default_paths(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.delenv("DOKKAN_FARMER_HOME", raising=False)
        expected_base = os.path.join(os.path.expanduser("~"), ".dokkan-farmer")

        assert AppPaths.get_base_dir() == expected_base
        assert AppPaths.get_user_box_path() == os.path.join(expected_base, "user_box.json")
        assert AppPaths.get_box_scan_log_path() == os.path.join(expected_base, "box_scan.log")
        assert AppPaths.get_ai_memory_path() == os.path.join(expected_base, "ai_memory.json")
        assert AppPaths.get_cache_dir() == os.path.join(expected_base, "cache")
        assert AppPaths.get_thumbnails_cache_dir() == os.path.join(expected_base, "cache", "thumbs")

    def test_custom_dokkan_farmer_home_override(
        self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
    ) -> None:
        custom_home = tmp_path / "custom_farmer"
        monkeypatch.setenv("DOKKAN_FARMER_HOME", str(custom_home))

        expected_base = os.path.abspath(str(custom_home))
        assert AppPaths.get_base_dir() == expected_base
        assert AppPaths.get_user_box_path() == os.path.join(expected_base, "user_box.json")
        assert AppPaths.get_box_scan_log_path() == os.path.join(expected_base, "box_scan.log")
        assert AppPaths.get_ai_memory_path() == os.path.join(expected_base, "ai_memory.json")

        expected_cache = os.path.join(expected_base, "cache")
        assert AppPaths.get_cache_dir() == expected_cache
        assert os.path.isdir(expected_cache)

        expected_thumbs = os.path.join(expected_cache, "thumbs")
        assert AppPaths.get_thumbnails_cache_dir() == expected_thumbs
        assert os.path.isdir(expected_thumbs)

    def test_whitespace_dokkan_farmer_home_fallback(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv("DOKKAN_FARMER_HOME", "   ")
        expected_base = os.path.join(os.path.expanduser("~"), ".dokkan-farmer")
        assert AppPaths.get_base_dir() == expected_base

    def test_automatic_directory_creation(
        self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
    ) -> None:
        nested_home = tmp_path / "deep" / "nested" / "farmer_home"
        monkeypatch.setenv("DOKKAN_FARMER_HOME", str(nested_home))

        assert not nested_home.exists()
        cache_dir = AppPaths.get_cache_dir()
        assert os.path.isdir(cache_dir)
        thumbs_dir = AppPaths.get_thumbnails_cache_dir()
        assert os.path.isdir(thumbs_dir)

    def test_trailing_slash_handling(self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
        home_with_slash = str(tmp_path / "trailing_slash") + os.sep
        monkeypatch.setenv("DOKKAN_FARMER_HOME", home_with_slash)
        assert AppPaths.get_base_dir() == os.path.abspath(home_with_slash)

    def test_env_var_quotes_stripping(
        self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
    ) -> None:
        target_dir = str(tmp_path / "quoted_dir")
        monkeypatch.setenv("DOKKAN_FARMER_HOME", f'"{target_dir}"')
        assert AppPaths.get_base_dir() == os.path.abspath(target_dir)

        monkeypatch.setenv("DOKKAN_FARMER_HOME", f"'{target_dir}'")
        assert AppPaths.get_base_dir() == os.path.abspath(target_dir)

        monkeypatch.setenv("DOKKAN_FARMER_HOME", f'  "{target_dir}"  ')
        assert AppPaths.get_base_dir() == os.path.abspath(target_dir)

    def test_env_var_tilde_expansion(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv("DOKKAN_FARMER_HOME", "~/custom_dokkan_farm")
        expected = os.path.abspath(os.path.join(os.path.expanduser("~"), "custom_dokkan_farm"))
        assert AppPaths.get_base_dir() == expected

    def test_oserror_directory_creation_resilience(
        self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
    ) -> None:
        readonly_dir = tmp_path / "readonly_home"
        readonly_dir.mkdir()
        monkeypatch.setenv("DOKKAN_FARMER_HOME", str(readonly_dir))
        os.chmod(readonly_dir, stat.S_IRUSR | stat.S_IXUSR)
        try:
            cache_dir = AppPaths.get_cache_dir()
            assert cache_dir == os.path.join(str(readonly_dir), "cache")
            thumbs_dir = AppPaths.get_thumbnails_cache_dir()
            assert thumbs_dir == os.path.join(str(readonly_dir), "cache", "thumbs")
        finally:
            os.chmod(readonly_dir, stat.S_IRWXU)

    def test_canonical_user_box_resolution_with_runtime_home_override(
        self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
    ) -> None:
        from dokkan_eza_link_farmer.automation.scanner.box_storage import resolve_box_path

        monkeypatch.setenv("DOKKAN_FARMER_HOME", str(tmp_path))
        canonical_user_box = tmp_path / "user_box.json"
        canonical_user_box.write_text('{"schema_version": 3, "cards": []}', encoding="utf-8")

        resolved = resolve_box_path()
        assert resolved == str(canonical_user_box)

    def test_episodic_memory_runtime_override(
        self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
    ) -> None:
        from dokkan_eza_link_farmer.ai.endgame.telemetry import EpisodicMemory

        monkeypatch.setenv("DOKKAN_FARMER_HOME", str(tmp_path))
        mem = EpisodicMemory()
        assert str(mem.cache_path) == str(tmp_path / "ai_memory.json")

    def test_box_scanner_task_runtime_override(
        self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
    ) -> None:
        from tests.harness.fake_adb import FakeADBClient
        from tests.harness.scenario_runner import FakeVision

        from dokkan_eza_link_farmer.automation.tasks.box_scanner import BoxScannerTask

        monkeypatch.setenv("DOKKAN_FARMER_HOME", str(tmp_path))

        def _empty_ocr(_img: Any) -> tuple[None, float]:
            return None, 0.0

        task = BoxScannerTask(
            FakeADBClient(),
            FakeVision(),
            {},
            ocr_engine=_empty_ocr,
        )
        assert task.output_file == str(tmp_path / "user_box.json")
        assert task.log_file == str(tmp_path / "box_scan.log")

    def test_endgame_runner_runtime_override(
        self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
    ) -> None:
        from tests.harness.fake_adb import FakeADBClient
        from tests.harness.scenario_runner import FakeVision

        from dokkan_eza_link_farmer.ai.endgame.runner import EndgameRunner
        from dokkan_eza_link_farmer.automation.game_state import StateDetector

        monkeypatch.setenv("DOKKAN_FARMER_HOME", str(tmp_path))
        fake_vision = FakeVision()
        runner = EndgameRunner(
            adb=FakeADBClient(),
            vision=fake_vision,
            detector=StateDetector(fake_vision),
        )
        assert str(runner.user_box_path) == str(tmp_path / "user_box.json")
        assert str(runner.memory_path) == str(tmp_path / "ai_memory.json")

    def test_dokkandb_client_candidate_paths_honors_apppaths(
        self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
    ) -> None:
        from dokkan_eza_link_farmer.automation.scanner.box_storage import get_user_box_card_ids

        monkeypatch.setenv("DOKKAN_FARMER_HOME", str(tmp_path))
        box_file = tmp_path / "user_box.json"
        box_file.write_text('{"schema_version": 3, "cards": [{"id": 9999999}]}', encoding="utf-8")

        ids = get_user_box_card_ids()
        assert 9999999 in ids

    def test_non_ascii_dokkan_farmer_home(
        self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
    ) -> None:
        non_ascii_dir = tmp_path / "farmer_test_é_日本語"
        monkeypatch.setenv("DOKKAN_FARMER_HOME", str(non_ascii_dir))

        cache_dir = AppPaths.get_cache_dir()
        assert os.path.isdir(cache_dir)
        thumbs_dir = AppPaths.get_thumbnails_cache_dir()
        assert os.path.isdir(thumbs_dir)
        assert AppPaths.get_user_box_path() == str(non_ascii_dir / "user_box.json")

    def test_env_var_nested_expansion(
        self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
    ) -> None:
        monkeypatch.setenv("MOCK_BASE_DIR", str(tmp_path))
        var_syntax = (
            "%MOCK_BASE_DIR%/sub_farmer" if sys.platform == "win32" else "$MOCK_BASE_DIR/sub_farmer"
        )
        monkeypatch.setenv("DOKKAN_FARMER_HOME", var_syntax)

        expected = os.path.abspath(str(tmp_path / "sub_farmer"))
        assert AppPaths.get_base_dir() == expected

    def test_endgame_runner_enrichment_uses_cache_dir(
        self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
    ) -> None:
        import json

        import requests
        from tests.harness.fake_adb import FakeADBClient
        from tests.harness.scenario_runner import FakeVision

        from dokkan_eza_link_farmer.ai.endgame.runner import EndgameRunner
        from dokkan_eza_link_farmer.automation.game_state import StateDetector

        monkeypatch.setenv("DOKKAN_FARMER_HOME", str(tmp_path))
        monkeypatch.setattr(requests, "get", fake_dokkandb_requests_get)

        box_file = tmp_path / "user_box.json"
        box_file.write_text(
            json.dumps({"schema_version": 3, "cards": [{"id": 1001, "name": "LR Goku"}]}),
            encoding="utf-8",
        )

        fake_vision = FakeVision()
        runner = EndgameRunner(
            adb=FakeADBClient(),
            vision=fake_vision,
            detector=StateDetector(fake_vision),
            dokkandb=FakeDokkanDBClient(),
            user_box_path=str(box_file),
        )

        loaded = runner.load_user_box()
        assert len(loaded) >= 1
        assert (tmp_path / "cache").is_dir()
        assert (tmp_path / "cache" / "thumbs").is_dir()

    def test_support_catalog_respects_env_home(
        self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
    ) -> None:
        import json

        from dokkan_eza_link_farmer.ai.support_catalog import fetch_all_support_memories

        home_dir = tmp_path / "env_home"
        monkeypatch.setenv("DOKKAN_FARMER_HOME", str(home_dir))

        env_cache_file = home_dir / "cache" / "dokkandb_support_memories.json"
        env_cache_file.parent.mkdir(parents=True, exist_ok=True)
        env_cache_file.write_text(json.dumps([{"id": 1, "name": "EnvMemory"}]), encoding="utf-8")

        data = fetch_all_support_memories()
        assert len(data) == 1
        assert data[0]["name"] == "EnvMemory"

    def test_bot_engine_save_screenshot_delegates_to_vision(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        import numpy as np

        from dokkan_eza_link_farmer.core.bot_engine import BotEngine

        cfg_path = tmp_path / "settings.yaml"
        cfg_path.write_text("schema_version: 3\n", encoding="utf-8")
        engine = BotEngine(config_path=str(cfg_path))
        fake_adb = FakeADBClient(screen_size=(10, 10))
        sample_frame = np.zeros((10, 10, 3), dtype=np.uint8)
        fake_adb.set_current_frame(sample_frame)
        monkeypatch.setattr(engine, "adb", fake_adb)

        out_path = tmp_path / "shot.png"
        result = engine.save_screenshot_to_file(str(out_path))
        assert result == str(out_path)
        assert out_path.exists()
        assert out_path.stat().st_size > 0

    def test_atomic_write_json_and_yaml_leave_no_tmp_and_preserve_on_error(
        self, tmp_path: Path
    ) -> None:
        import json

        import pytest
        import yaml

        from dokkan_eza_link_farmer.core.system_tools import (
            atomic_write_json,
            atomic_write_yaml,
        )

        json_target = tmp_path / "data.json"
        atomic_write_json(json_target, {"ok": True, "count": 2})
        assert json.loads(json_target.read_text(encoding="utf-8")) == {"ok": True, "count": 2}
        assert list(tmp_path.glob("*.tmp")) == []

        with pytest.raises(TypeError):
            atomic_write_json(json_target, {"bad": object()})
        assert json.loads(json_target.read_text(encoding="utf-8")) == {"ok": True, "count": 2}
        assert list(tmp_path.glob("*.tmp")) == []

        yaml_target = tmp_path / "settings.yaml"
        atomic_write_yaml(yaml_target, {"schema_version": 3, "language": "en"})
        assert yaml.safe_load(yaml_target.read_text(encoding="utf-8")) == {
            "schema_version": 3,
            "language": "en",
        }
        assert list(tmp_path.glob("*.tmp")) == []

    def test_bot_engine_load_config_deep_merges_defaults_and_converges_schema(
        self, tmp_path: Path
    ) -> None:
        from dokkan_eza_link_farmer.core.bot_engine import BotEngine

        cfg_path = tmp_path / "settings.yaml"
        cfg_path.write_text("schema_version: 1\nbot:\n  loop_delay: 1.25\n", encoding="utf-8")

        engine = BotEngine(config_path=str(cfg_path))
        loaded = engine.config

        assert loaded["schema_version"] == 3
        assert loaded["bot"]["loop_delay"] == 1.25
        assert "tap_delay" in loaded["bot"]
        assert "device" in loaded
        assert "farming" in loaded

    def test_bot_engine_load_config_corrupted_yaml_falls_back_to_defaults(
        self, tmp_path: Path, caplog: Any
    ) -> None:
        from dokkan_eza_link_farmer.core.bot_engine import BotEngine

        cfg_path = tmp_path / "settings.yaml"
        cfg_path.write_text("bot: [unclosed\n", encoding="utf-8")

        with caplog.at_level("WARNING"):
            engine = BotEngine(config_path=str(cfg_path))
        loaded = engine.config

        assert loaded["schema_version"] == 3
        assert "bot" in loaded
        assert any("Failed to parse config" in rec.message for rec in caplog.records)

    def test_bot_engine_load_config_unreadable_path_falls_back_to_defaults(
        self, tmp_path: Path, caplog: Any
    ) -> None:
        from dokkan_eza_link_farmer.core.bot_engine import BotEngine

        cfg_path = tmp_path / "settings.yaml"
        cfg_path.mkdir()

        with caplog.at_level("WARNING"):
            engine = BotEngine(config_path=str(cfg_path))
        loaded = engine.config

        assert loaded["schema_version"] == 3
        assert "bot" in loaded
        assert any(rec.levelname == "WARNING" for rec in caplog.records)

    def test_tool_locator_find_adb_logs_debug_on_glob_oserror(
        self, monkeypatch: pytest.MonkeyPatch, caplog: Any
    ) -> None:
        import glob
        import shutil

        def _no_which(_name: str) -> str | None:
            return None

        def _not_file(_path: str) -> bool:
            return False

        def _is_dir(_path: str) -> bool:
            return True

        def _raise_glob_error(*_args: Any, **_kwargs: Any) -> list[str]:
            raise OSError("inaccessible")

        monkeypatch.setattr(shutil, "which", _no_which)
        monkeypatch.setattr(os.path, "isfile", _not_file)
        monkeypatch.setattr(os.path, "isdir", _is_dir)
        monkeypatch.setattr(glob, "glob", _raise_glob_error)
        with caplog.at_level("DEBUG"):
            res = ToolLocator.find_adb()

        assert res is None
        assert any("Skipping inaccessible glob pattern" in rec.message for rec in caplog.records)
