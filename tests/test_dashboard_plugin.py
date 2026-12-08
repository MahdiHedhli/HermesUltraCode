"""The Hermes web-dashboard plugin: a native UltraCode tab (manifest + hand-authored JS +
thin FastAPI backend) that reuses the gate's data layer over the SHARED store."""

import json
import os
import unittest
from dataclasses import replace

import tests.helpers  # noqa: F401 - puts repo root on sys.path

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DASH = os.path.join(REPO, "dashboard")


class DashboardPluginTest(unittest.TestCase):
    def test_manifest_valid_and_conformant(self):
        with open(os.path.join(DASH, "manifest.json"), encoding="utf-8") as fh:
            m = json.load(fh)
        self.assertEqual(m["name"], "hermesultracode")
        self.assertEqual(m["tab"]["path"], "/ultracode")
        self.assertIn("position", m["tab"])           # native nav placement (near Kanban)
        self.assertEqual(m["entry"], "dist/index.js")
        self.assertEqual(m["api"], "plugin_api.py")

    def test_assets_present(self):
        for p in ("dist/index.js", "dist/style.css", "plugin_api.py", "manifest.json"):
            self.assertTrue(os.path.isfile(os.path.join(DASH, p)), p)

    def test_cost_tab_present(self):
        js = open(os.path.join(DASH, "dist/index.js"), encoding="utf-8").read()
        self.assertIn("costView", js)
        self.assertIn('["cost", "Cost"]', js)
        self.assertIn("/metrics", js)                  # cost view reads the routing block

    def test_record_summary_carries_routing_fields(self):
        from core.store import DispatchRecord
        from server.views import record_summary
        r = DispatchRecord(id="a", ts="t", base_prompt="b", added_directives=(),
                           dispatched_prompt="b", verdict="pass", tier="standard",
                           reviewer_model="m", decision="dispatched", round_count=1,
                           routed_model="local/gemma", routed_is_local=True, est_savings_usd=0.04)
        s = record_summary(r)
        for k in ("routed_model", "routed_is_local", "est_cost_usd", "est_savings_usd",
                  "route_reason", "route_required_tier"):
            self.assertIn(k, s)
        self.assertEqual(s["routed_model"], "local/gemma")

    def test_routing_abstention_and_historical_fallback_metrics(self):
        from core.store import DispatchRecord
        from core.store_sqlite import SqliteAuditStore
        from server.views import compute_metrics, record_summary

        store = SqliteAuditStore(":memory:")
        self.addCleanup(store.close)
        row = DispatchRecord(id="none", ts="t", base_prompt="synthetic", added_directives=(),
                             dispatched_prompt="synthetic", verdict="pass", tier="elevated",
                             reviewer_model="reviewer", decision="dispatched", round_count=1,
                             route_reason="no_eligible_worker", route_required_tier=3)
        store.append(row)
        only_abstention = compute_metrics(store)["routing"]
        self.assertEqual(only_abstention, {
            "advised_total": 0, "advised_local": 0, "advised_cloud": 0,
            "no_eligible_worker": 1, "est_cost_usd": 0.0, "est_savings_usd": 0.0,
            "baseline_cloud_usd": 0.0,
        })
        summary = record_summary(store.all()[0])
        self.assertEqual(summary["route_reason"], "no_eligible_worker")
        self.assertEqual(summary["routed_model"], "")
        self.assertTrue(summary["released"])

        store.append(replace(row, id="old", routed_model="cloud/legacy",
                             route_reason="fallback_no_candidate", est_cost_usd=0.012))
        store.append(replace(row, id="off", route_reason="", route_required_tier=0))
        mixed = compute_metrics(store)["routing"]
        self.assertEqual(mixed["advised_total"], 1)
        self.assertEqual(mixed["advised_cloud"], 1)
        self.assertEqual(mixed["no_eligible_worker"], 1)
        self.assertEqual(mixed["est_cost_usd"], 0.012)

    def test_frontend_is_buildless_and_registers(self):
        js = open(os.path.join(DASH, "dist/index.js"), encoding="utf-8").read()
        self.assertIn("__HERMES_PLUGIN_SDK__", js)     # uses host React (no bundled React)
        self.assertIn('register("hermesultracode"', js)
        self.assertIn("/api/plugins/hermesultracode", js)
        self.assertNotIn("import ", js)                # no ES imports -> no build step

    def test_backend_reuses_shared_data_layer(self):
        # plugin_api.py reuses exactly these over the shared store; verify the contract.
        from core.store_sqlite import SqliteAuditStore
        from server import views
        st = SqliteAuditStore(":memory:")
        live = views.make_store_live_source(st)(st)
        for k in ("orchestrator", "active", "feed", "completed", "plan", "last_gate_decision"):
            self.assertIn(k, live)
        self.assertIn("total_dispatches", views.compute_metrics(st, None))
        self.assertIsInstance(views.default_queue_source(st), list)
        self.assertEqual(st.count_fail_closed(), 0)

    def test_plugin_api_syntax(self):
        import py_compile
        py_compile.compile(os.path.join(DASH, "plugin_api.py"), doraise=True)


if __name__ == "__main__":
    unittest.main()
