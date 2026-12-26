"""Loopback preview regressions using synthetic data only."""
from __future__ import annotations

import json
import threading
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from datetime import datetime
from http.client import HTTPConnection
import sys
from unittest.mock import patch
from urllib.parse import urlencode

import server
from test_usage import NOW, RolloutTestCase


class PreviewTests(RolloutTestCase):
    def setUp(self):
        super().setUp()
        snapshot = self.index.snapshot
        self.index.snapshot = lambda **options: snapshot(now=NOW, **options)
        self.server = server.Server(0, self.index)
        self.worker = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.worker.start()
        self.addCleanup(self.stop_server)

    def stop_server(self):
        self.server.shutdown()
        self.server.server_close()
        self.worker.join(timeout=2)

    def get(self, path="/api/stats/preview", headers=None, **query):
        host, port = self.server.server_address
        with closing(HTTPConnection(host, port, timeout=2)) as connection:
            connection.request("GET", path + ("?" + urlencode(query) if query else ""), headers=headers or {})
            response = connection.getresponse()
            return response.status, response.read(), response.headers

    def test_preview_reads_cache_without_index_lock(self):
        status, body, response_headers = self.get()
        self.assertEqual((status, body), (204, b""))
        self.assertEqual(response_headers["Cache-Control"], "no-store")
        status, fresh, response_headers = self.get("/api/stats", start="ignored", end="ignored")
        self.assertEqual(status, 200)
        self.assertEqual(response_headers["Cache-Control"], "no-store")

        with self.index.lock:
            with patch.object(self.index, "snapshot", side_effect=AssertionError("preview read the index")) as snapshot:
                status, body, response_headers = self.get(origin="all", provider="all", model="all", scope="task", days="7")
                self.assertEqual((status, body), (200, fresh))
                self.assertEqual(response_headers["Cache-Control"], "no-store")
                self.assertEqual(response_headers["Cross-Origin-Resource-Policy"], "same-origin")
                self.assertEqual(self.get(model="other")[:2], (204, b""))
                snapshot.assert_not_called()

    def test_preview_expires_at_dashboard_midnight_even_for_fixed_dates(self):
        query = dict(days="custom", start="2026-10-20", end="2026-10-21")
        with patch.object(server, "datetime") as clock:
            clock.now.side_effect = lambda tz: instant.astimezone(tz)
            instant = datetime.fromisoformat("2026-10-22T15:59:59+00:00")
            _, fresh, _ = self.get("/api/stats", **query)
            self.assertEqual(self.get(**query)[:2], (200, fresh))
            instant = datetime.fromisoformat("2026-10-22T16:00:00+00:00")
            self.assertEqual(self.get(**query)[:2], (204, b""))

    def test_preview_requires_exact_filters_and_loopback_headers(self):
        query = {"days": "custom", "start": "2026-10-20", "end": "2026-10-22", "scope": "main",
                 "model": "model-a", "provider": "codex", "origin": "other"}
        _, fresh, _ = self.get("/api/stats", **query)
        self.assertEqual(self.get(**query)[:2], (200, fresh))
        for name, value in {"start": "2026-10-21", "end": "2026-10-21", "scope": "task", "days": "7",
                            "model": "all", "provider": "all", "origin": "all"}.items():
            with self.subTest(name=name):
                self.assertEqual(self.get(**{**query, name: value})[:2], (204, b""))
        for headers in ({"Origin": "https://example.org"}, {"Host": "example.org"}):
            with self.subTest(headers=headers):
                self.assertEqual(self.get(headers=headers, **query)[0], 403)

    def test_newer_stats_stay_cached_if_older_response_finishes_later(self):
        serializing = threading.Event()
        release = threading.Event()
        encode = server.json_bytes

        def ordered_encoding(snapshot):
            if snapshot["generation"] == 1:
                serializing.set()
                if not release.wait(3):
                    raise RuntimeError("test did not release first serialization")
            return encode(snapshot)

        with patch.object(self.index, "snapshot", side_effect=[{"generation": 1}, {"generation": 2}]), \
                patch.object(server, "json_bytes", side_effect=ordered_encoding), ThreadPoolExecutor(1) as executor:
            first = executor.submit(self.get, "/api/stats")
            try:
                self.assertTrue(serializing.wait(2))
                _, latest, _ = self.get("/api/stats")
                self.assertEqual(json.loads(latest), {"generation": 2})
            finally:
                release.set()
            self.assertEqual(json.loads(first.result(timeout=2)[1]), {"generation": 1})
            self.assertEqual(self.get()[:2], (200, latest))

    def test_preview_entry_and_byte_limits_preserve_fresh_responses(self):
        def snapshot(**options):
            return {"value": options["model"]}

        with patch.object(self.index, "snapshot", side_effect=snapshot), \
                patch.object(server, "PREVIEW_MAX_ENTRIES", 2), patch.object(server, "PREVIEW_MAX_BYTES", 45):
            for model in ("a", "b", "c"):
                self.assertEqual(self.get("/api/stats", model=model)[0], 200)
            self.assertEqual(self.get(model="a")[0], 204)
            self.assertEqual(self.get(model="b")[0], 200)
            self.assertEqual(self.get(model="c")[0], 200)
            model = "d" * 20
            _, body, _ = self.get("/api/stats", model=model)
            self.assertEqual(self.get(model=model)[:2], (200, body))
            self.assertEqual(self.get(model="c")[0], 204)
            oversized = "e" * 50
            status, body, _ = self.get("/api/stats", model=oversized)
            self.assertEqual((status, json.loads(body)), (200, {"value": oversized}))
            self.assertEqual(self.get(model=oversized)[0], 204)
            self.assertEqual(self.get(model=model)[0], 200)

    def test_warmup_populates_only_default_preview(self):
        self.server.warm_stats()
        status, body, _ = self.get()
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(body)["filters"]["days"], "7")
        self.assertEqual(self.get(days="3")[0], 204)

    def test_main_starts_one_daemon_warmup_after_bind(self):
        started = threading.Event()
        warmups = []

        def warm_stats():
            warmups.append(threading.current_thread().daemon)
            started.set()

        def serve_forever():
            self.assertTrue(started.wait(2))
            raise KeyboardInterrupt

        with patch.object(sys, "argv", ["server.py"]), patch.object(server, "UsageIndex", return_value=self.index), \
                patch.object(server, "Server") as server_type, patch("builtins.print"):
            server_type.return_value.warm_stats.side_effect = warm_stats
            server_type.return_value.serve_forever.side_effect = serve_forever
            self.assertEqual(server.main(), 0)
            server_type.assert_called_once_with(8765, self.index)
            server_type.return_value.warm_stats.assert_called_once_with()
            self.assertEqual(warmups, [True])
