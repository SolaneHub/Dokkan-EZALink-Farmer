from __future__ import annotations

import html
import json
import os
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import TYPE_CHECKING, Any

import pytest
import requests

from dokkan_eza_link_farmer.integrations.dokkandb_client import DokkanDBClient

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path

pytestmark = pytest.mark.real_time


def _start_local_server(
    handler_fn: Callable[[str], tuple[int, dict[str, str], bytes]],
) -> tuple[ThreadingHTTPServer, int, threading.Thread]:
    """Starts a local ThreadingHTTPServer on 127.0.0.1:0 in a daemon thread."""

    class _Handler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            status, headers, body = handler_fn(self.path)
            self.send_response(status)
            for k, v in headers.items():
                self.send_header(k, v)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Connection", "close")
            self.end_headers()
            self.wfile.write(body)

        def log_request(self, code: int | str = "-", size: int | str = "-") -> None:
            _ = (code, size)

    server = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
    server.daemon_threads = True
    port = int(server.server_address[1])
    thread = threading.Thread(
        target=server.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True
    )
    thread.start()
    return server, port, thread


def _make_dokkaninfo_html(payload: dict[str, Any]) -> bytes:
    encoded = html.escape(json.dumps(payload), quote=True)
    return f'<html><body><card-view :datajson="{encoded}"></card-view></body></html>'.encode()


class TestDokkanDBCacheAndFallback:
    """End-to-end integration tests for DokkanDBClient disk cache, TTL, and DokkanInfo fallback."""

    def test_ttl_cache_lifecycle_miss_hit_expiry_and_stale_fallback(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        requests_log: list[str] = []
        mode = {"status": 200, "version": 1}

        def handler(path: str) -> tuple[int, dict[str, str], bytes]:
            requests_log.append(path)
            if mode["status"] != 200:
                return (mode["status"], {"Content-Type": "application/json"}, b'{"error":"down"}')
            payload = [
                {
                    "id": 900 + mode["version"],
                    "name": f"Growth Event v{mode['version']}",
                    "category": 4,
                    "is_currently_open": True,
                }
            ]
            return (200, {"Content-Type": "application/json"}, json.dumps(payload).encode("utf-8"))

        server, port, thread = _start_local_server(handler)
        active_port = {"port": port}
        real_get = requests.get

        def routed_get(url: str, *args: Any, **kwargs: Any) -> requests.Response:
            if url.startswith("https://api.dokkandb.com"):
                url = url.replace(
                    "https://api.dokkandb.com", f"http://127.0.0.1:{active_port['port']}", 1
                )
            return real_get(url, *args, **kwargs)

        monkeypatch.setattr(requests, "get", routed_get)
        client = DokkanDBClient(cache_dir=str(tmp_path), cache_ttl_seconds=60)

        try:
            # 1. Cache miss -> HTTP fetch -> persisted to disk
            events_v1 = client.get_events()
            assert len(events_v1) == 1
            assert events_v1[0]["name"] == "Growth Event v1"
            assert requests_log == ["/api/events-all"]

            cache_file = tmp_path / "dokkandb_events_glb.json"
            assert cache_file.is_file()
            assert json.loads(cache_file.read_text(encoding="utf-8"))[0]["id"] == 901
        finally:
            server.shutdown()
            server.server_close()
            thread.join(timeout=2.0)

        # 2. Cache hit offline (server is stopped; 0 HTTP requests)
        requests_log.clear()
        offline_hit = client.get_events()
        assert offline_hit == events_v1
        assert requests_log == []

        # 3. TTL expiration -> re-fetches v2 from local server and updates disk cache
        server2, port2, thread2 = _start_local_server(handler)
        active_port["port"] = port2
        try:
            expired_ts = time.time() - 120.0
            os.utime(cache_file, (expired_ts, expired_ts))
            mode["version"] = 2

            events_v2 = client.get_events()
            assert len(events_v2) == 1
            assert events_v2[0]["name"] == "Growth Event v2"
            assert requests_log == ["/api/events-all"]
            assert json.loads(cache_file.read_text(encoding="utf-8"))[0]["id"] == 902

            # 4. TTL expiration + HTTP 500 -> falls back to stale disk cache
            os.utime(cache_file, (expired_ts, expired_ts))
            mode["status"] = 500
            requests_log.clear()

            stale_events = client.get_events()
            assert requests_log == ["/api/events-all"]
            assert stale_events == events_v2
        finally:
            server2.shutdown()
            server2.server_close()
            thread2.join(timeout=2.0)

    def test_get_card_403_falls_back_to_dokkaninfo_and_persists_offline_cache(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        requests_log: list[str] = []

        base_datajson: dict[str, Any] = {
            "card": {
                "id": 1001,
                "name": "Super Saiyan Goku",
                "element": 10,
                "rarity": 5,
                "hp_max": 18000,
                "atk_max": 16000,
                "def_max": 11000,
            },
            "rarity": 5,
            "max_eza_step": 7,
            "leader_skill": {"name": "Miracle", "description": "Super AGL Ki +3 and stats +170%"},
            "passive_skill": {"itemized_description": "ATK & DEF +150%; guards all attacks"},
            "super_attacks": [{"attack": {"description": "Raises ATK & DEF"}}],
            "links": [{"id": 29, "name": "Super Saiyan"}],
            "categories": [{"id": 17, "name": "Pure Saiyans"}],
        }
        eza_datajson: dict[str, Any] = {
            "card": {"id": 1001, "hp_max": 20000, "atk_max": 19500, "def_max": 13000},
            "leader_skill": {"description": "Super AGL Ki +3 and stats +200%"},
            "passive_skill": {"itemized_description": "ATK & DEF +200%; guards all attacks"},
            "super_attacks": [{"attack": {"description": "Greatly raises ATK & DEF"}}],
        }

        def handler(path: str) -> tuple[int, dict[str, str], bytes]:
            requests_log.append(path)
            if path.startswith("/api/card"):
                return (403, {"Content-Type": "application/json"}, b'{"error":"forbidden"}')
            if path == "/cards/1001":
                return (200, {"Content-Type": "text/html"}, _make_dokkaninfo_html(base_datajson))
            if path == "/cards/1001?eza=true":
                return (200, {"Content-Type": "text/html"}, _make_dokkaninfo_html(eza_datajson))
            return (404, {"Content-Type": "text/plain"}, b"not found")

        server, port, thread = _start_local_server(handler)
        real_get = requests.get

        def routed_get(url: str, *args: Any, **kwargs: Any) -> requests.Response:
            if url.startswith("https://api.dokkandb.com"):
                url = url.replace("https://api.dokkandb.com", f"http://127.0.0.1:{port}", 1)
            elif url.startswith("https://dokkaninfo.com"):
                url = url.replace("https://dokkaninfo.com", f"http://127.0.0.1:{port}", 1)
            return real_get(url, *args, **kwargs)

        monkeypatch.setattr(requests, "get", routed_get)

        client = DokkanDBClient(cache_dir=str(tmp_path), cache_ttl_seconds=60)

        try:
            card = client.get_card(1001)
            assert card is not None
            assert card["id"] == 1001
            assert card["name"] == "Super Saiyan Goku"
            assert card["source"] == "dokkaninfo"
            assert card["has_eza"] is True
            assert card["atk_max"] == 19500
            assert "ATK & DEF +200%" in card["eza_passive_skill_description"]
            assert requests_log == ["/api/card?code=1001", "/cards/1001", "/cards/1001?eza=true"]

            card_cache_file = tmp_path / "cards" / "card_1001_glb.json"
            assert card_cache_file.is_file()
        finally:
            server.shutdown()
            server.server_close()
            thread.join(timeout=2.0)

        # Offline cache hit: server is stopped, 0 HTTP requests
        requests_log.clear()
        cached_card = client.get_card(1001)
        assert cached_card == card
        assert requests_log == []

    def test_get_card_429_fallback_and_timeout_resilience(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        rate_limited_payload: dict[str, Any] = {
            "card": {"id": 2002, "name": "Vegeta", "element": 11, "rarity": 4},
            "rarity": 4,
            "max_eza_step": 0,
            "leader_skill": {"description": "Super TEQ Ki +3"},
            "passive_skill": {"description": "ATK & DEF +120%"},
            "super_attacks": [],
            "links": [],
            "categories": [],
        }

        def handler(path: str) -> tuple[int, dict[str, str], bytes]:
            if path == "/api/card?code=2002":
                return (
                    429,
                    {"Content-Type": "application/json", "Retry-After": "1"},
                    b'{"error":"rate_limited"}',
                )
            if path == "/cards/2002":
                return (
                    200,
                    {"Content-Type": "text/html"},
                    _make_dokkaninfo_html(rate_limited_payload),
                )
            if path == "/api/card?code=3003":
                return (403, {"Content-Type": "application/json"}, b'{"error":"forbidden"}')
            return (404, {"Content-Type": "text/plain"}, b"not found")

        server, port, thread = _start_local_server(handler)
        real_get = requests.get

        def routed_get(url: str, *args: Any, **kwargs: Any) -> requests.Response:
            if url == "https://dokkaninfo.com/cards/3003":
                raise requests.Timeout("Simulated DokkanInfo timeout")
            if url.startswith("https://api.dokkandb.com"):
                url = url.replace("https://api.dokkandb.com", f"http://127.0.0.1:{port}", 1)
            elif url.startswith("https://dokkaninfo.com"):
                url = url.replace("https://dokkaninfo.com", f"http://127.0.0.1:{port}", 1)
            return real_get(url, *args, **kwargs)

        def _noop_sleep(_seconds: float) -> None:
            return None

        DokkanDBClient.reset_rate_limit_state()
        monkeypatch.setattr(requests, "get", routed_get)
        monkeypatch.setattr(time, "sleep", _noop_sleep)

        client = DokkanDBClient(cache_dir=str(tmp_path), cache_ttl_seconds=60)

        try:
            card_2002 = client.get_card(2002)
            card_3003 = client.get_card(3003)

            assert card_2002 is not None
            assert card_2002["name"] == "Vegeta"
            assert card_2002["source"] == "dokkaninfo"
            assert (tmp_path / "cards" / "card_2002_glb.json").is_file()

            assert card_3003 is None
            assert not (tmp_path / "cards" / "card_3003_glb.json").exists()
        finally:
            server.shutdown()
            server.server_close()
            thread.join(timeout=2.0)
