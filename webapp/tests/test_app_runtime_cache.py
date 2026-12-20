from __future__ import annotations

import io
import json
import os
import re
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from webapp import app


class AppRuntimeCacheTest(unittest.TestCase):
    def test_find_net_only_loads_annotations_for_the_matched_net(self) -> None:
        with mock.patch.object(
            app, "understanding_rows_for_target", wraps=app.understanding_rows_for_target
        ) as annotations:
            net = app.find_net(app.DEFAULT_DB, "ds1", include_drafts=True, include_evidence=True)
            self.assertIsNotNone(net)
            annotations.assert_called_once_with(
                app.DEFAULT_DB, "net", net["net_id"], include_drafts=True, include_evidence=True
            )
            self.assertIn("understanding", net)
            self.assertIsNone(app.find_net(app.DEFAULT_DB, "no-such-net"))
            self.assertEqual(annotations.call_count, 1)

    def test_prewarm_covers_initial_data_and_reuses_serialized_responses(self) -> None:
        load_script = app.INDEX_HTML.split("async function load() {")[1].split("const apiDone")[0]
        initial = set(re.findall(r'api\("(/api/[^"]+)"\)', load_script))
        initial.remove("/api/status")
        # The schematic nets and the photo pins load with the first view that needs them.
        on_demand = {"/api/schematic-net-dry-run", "/api/component-photo-pin-positions"}
        self.assertFalse(initial & on_demand)
        self.assertEqual(set(app.STARTUP_PATHS), initial | on_demand)
        with mock.patch.object(app, "schematic_net_dry_run_payload", return_value={"nets": []}):
            cache = app.prewarm_runtime_caches()
        self.assertEqual(set(cache.bodies), set(app.STARTUP_PATHS))
        self.assertIsNone(cache.get("/api/status"))
        self.assertIsNone(cache.get("/api/component-photo-pin-positions?refdes=U63"))
        self.assertIsNone(cache.get("/api/v1/understanding?include_drafts=0"))

        handler = mock.Mock(spec=app.WorkbenchHandler)
        handler.server = mock.Mock(startup_responses=cache)
        handler.request_timing_path.return_value = ""
        handler.db_path = app.DEFAULT_DB
        handler.path = "/api/component-pins"
        handler.headers = {}
        handler.wfile = io.BytesIO()
        with mock.patch.object(app, "workbench_api_payload") as build:
            app.WorkbenchHandler.do_GET(handler)
            build.assert_not_called()
        self.assertEqual(handler.wfile.getvalue(), cache.bodies[handler.path].plain())
        self.assertTrue(json.loads(handler.wfile.getvalue())["component_pins"])
        handler.send_header.assert_any_call("Access-Control-Allow-Origin", "*")

    def test_changed_inputs_bypass_prepared_responses(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            db = Path(tmpdir) / "test.sqlite"
            db.touch()
            for path in (db, Path(f"{db}-wal")):
                cache = app.StartupResponses(db)
                cache.bodies["/api/component-pins"] = app.PreparedBody.of(b"{}")
                self.assertIsNotNone(cache.get("/api/component-pins"))
                path.write_bytes(b"changed")
                self.assertIsNone(cache.get("/api/component-pins"))

    def test_failed_startup_does_not_open_a_socket(self) -> None:
        with mock.patch.dict(os.environ, TWGS_PREWARM_CACHES="1"), mock.patch.object(
            app, "workbench_api_payload", return_value=({}, 500)
        ), mock.patch.object(app, "ThreadingHTTPServer") as server:
            with self.assertRaisesRegex(RuntimeError, "returned HTTP 500"):
                app.run_server("127.0.0.1", 0, app.DEFAULT_DB, True)
            server.assert_not_called()

    def test_schematic_net_dry_run_payload_builds_memory_and_disk_cache(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            cache_path = Path(tmpdir) / "schematic-net-dry-run.json"
            app.SCHEMATIC_NET_DRY_RUN_CACHE.clear()
            self.addCleanup(app.SCHEMATIC_NET_DRY_RUN_CACHE.clear)

            with mock.patch.object(
                app, "schematic_net_dry_run_disk_cache_path", return_value=cache_path
            ):
                built = app.schematic_net_dry_run_payload(app.DEFAULT_DB)
                self.assertGreater(built["summary"]["logical_net_count"], 500)
                self.assertTrue(cache_path.is_file())
                self.assertFalse(Path(built["parameters"]["extraction_config"]).is_absolute())
                self.assertFalse(str(app.PROJECT_ROOT) in cache_path.read_text(encoding="utf-8"))

                with mock.patch("lxml.etree.parse") as parse:
                    memory_cached = app.schematic_net_dry_run_payload(app.DEFAULT_DB)
                    parse.assert_not_called()
                self.assertIs(memory_cached, built)

                app.SCHEMATIC_NET_DRY_RUN_CACHE.clear()
                disk_cached = app.schematic_net_dry_run_payload(app.DEFAULT_DB)
                self.assertEqual(disk_cached["summary"], built["summary"])


if __name__ == "__main__":
    unittest.main()
