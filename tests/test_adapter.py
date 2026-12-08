"""The Hermes adapter wires the gate into the real dispatch seam: ``tool_request``
middleware (tighten) + ``pre_tool_call`` hook (block) on the ``delegate_task`` tool,
coordinated by ``tool_call_id``. It must fail closed and run the gate once."""

import unittest

from tests.helpers import make_gate, verdict_json

from adapters.hermes_hook import (
    DISPATCH_TOOL,
    GOAL_ARG,
    GateBlocked,
    HermesDispatchGate,
    _meta_from,
)
from core.providers import MockProvider, ProviderError
from core.tiering import (
    TIER_ELEVATED,
    TIER_MERGE_ADJACENT,
    TIER_STANDARD,
    TIER_TRIVIAL,
    classify,
)

DELEGATE_ARGS = {"goal": "Refactor the CSV exporter.", "context": "module export/csv.py",
                 "toolsets": ["files", "terminal"]}


def hdg(reviewer_responses=None, **kw):
    gate = make_gate(reviewer_responses=reviewer_responses, **kw)
    return HermesDispatchGate(gate=gate), gate


class AdapterSeamTest(unittest.TestCase):
    def test_tool_request_tightens_goal_on_release(self):
        h, _ = hdg([verdict_json("pass", ["Add unit tests for empty input."])])
        out = h.tool_request(DISPATCH_TOOL, dict(DELEGATE_ARGS), tool_call_id="tc1")
        self.assertIsInstance(out, dict)
        self.assertIn("args", out)
        self.assertTrue(out["args"][GOAL_ARG].startswith("Refactor the CSV exporter."))
        self.assertIn("Add unit tests for empty input.", out["args"][GOAL_ARG])

    def test_no_eligible_worker_records_only_advice(self):
        from core.catalog import CatalogEntry

        weak = CatalogEntry("synthetic/weak", "synthetic", capability_tier=1)
        h, gate = hdg([verdict_json("pass", ["Keep the CSV format."])],
                      router_catalog={weak.model_id: weak})
        args = dict(DELEGATE_ARGS)
        out = h.tool_request(DISPATCH_TOOL, args, tool_call_id="abstain")
        self.assertEqual(set(out["args"]), set(DELEGATE_ARGS))
        self.assertEqual(out["args"]["context"], DELEGATE_ARGS["context"])
        self.assertEqual(out["args"]["toolsets"], DELEGATE_ARGS["toolsets"])
        self.assertIn("Keep the CSV format.", out["args"][GOAL_ARG])
        self.assertIsNone(h.pre_tool_call(DISPATCH_TOOL, out["args"], tool_call_id="abstain"))
        row, = gate.store.all()
        self.assertEqual((row.route_reason, row.routed_model), ("no_eligible_worker", ""))
        self.assertEqual(gate.reviewer.calls, 1)

    def test_pre_tool_call_allows_released(self):
        h, _ = hdg([verdict_json("pass", [])])
        self.assertIsNone(h.pre_tool_call(DISPATCH_TOOL, dict(DELEGATE_ARGS), tool_call_id="tc1"))

    def test_pre_tool_call_blocks_on_block_verdict(self):
        h, _ = hdg([verdict_json("block", rationale="fundamentally unsafe")])
        out = h.pre_tool_call(DISPATCH_TOOL, dict(DELEGATE_ARGS), tool_call_id="tc1")
        self.assertEqual(out["action"], "block")
        self.assertIn("HermesUltraCode gate", out["message"])

    def test_gate_runs_once_across_both_seams(self):
        # tool_request then pre_tool_call with the SAME tool_call_id -> one model call.
        reviewer = MockProvider(lab="reviewer-lab", model="r",
                                responses=[verdict_json("pass", ["only export/"])])
        h = HermesDispatchGate(gate=make_gate(reviewer=reviewer))
        args = dict(DELEGATE_ARGS)
        rewritten = h.tool_request(DISPATCH_TOOL, args, tool_call_id="tcX")
        # pre_tool_call sees the rewritten (tightened) goal, like the real agent loop
        h.pre_tool_call(DISPATCH_TOOL, rewritten["args"], tool_call_id="tcX")
        self.assertEqual(reviewer.calls, 1)

    # -- batch (parallel) dispatch: delegate_task(tasks=[...]) ----------------

    def test_batch_tightens_each_task_independently(self):
        h, _ = hdg([verdict_json("pass", ["Confine writes to backend/."]),
                    verdict_json("pass", ["Confine writes to frontend/."])])
        args = {"tasks": [
            {"goal": "Build the backend in backend/", "toolsets": ["files"]},
            {"goal": "Build the frontend in frontend/", "toolsets": ["files"]},
        ]}
        out = h.tool_request(DISPATCH_TOOL, args, tool_call_id="b1")
        tasks = out["args"]["tasks"]
        self.assertEqual(len(tasks), 2)
        self.assertTrue(tasks[0]["goal"].startswith("Build the backend in backend/"))
        self.assertIn("Confine writes to backend/.", tasks[0]["goal"])
        self.assertIn("Confine writes to frontend/.", tasks[1]["goal"])
        self.assertIsNone(h.pre_tool_call(DISPATCH_TOOL, out["args"], tool_call_id="b1"))

    def test_batch_seeds_parallel_coordination_directive(self):
        # End to end: a batch (>=2 tasks) threads parallel_siblings into each task's meta,
        # so the gate seeds the advisory coordination directive into EVERY dispatched goal.
        # A single (non-batch) dispatch is not one of N siblings, so it does not get it.
        C = "Coordinate by contract; do not read a sibling's in-progress files."
        h, _ = hdg([verdict_json("pass", []), verdict_json("pass", [])], coordination_directive=C)
        args = {"tasks": [
            {"goal": "Build the backend in backend/", "toolsets": ["files"]},
            {"goal": "Build the frontend in frontend/", "toolsets": ["files"]},
        ]}
        tasks = h.tool_request(DISPATCH_TOOL, args, tool_call_id="bc")["args"]["tasks"]
        self.assertIn(C, tasks[0]["goal"])
        self.assertIn(C, tasks[1]["goal"])
        h2, _ = hdg([verdict_json("pass", [])], coordination_directive=C)
        solo = h2.tool_request(DISPATCH_TOOL, dict(DELEGATE_ARGS), tool_call_id="sc")
        self.assertNotIn(C, solo["args"][GOAL_ARG])

    def test_batch_runs_gate_once_per_task_across_seams(self):
        reviewer = MockProvider(lab="reviewer-lab", model="r",
                                responses=[verdict_json("pass", ["a"]), verdict_json("pass", ["b"])])
        h = HermesDispatchGate(gate=make_gate(reviewer=reviewer))
        args = {"tasks": [{"goal": "task one"}, {"goal": "task two"}]}
        rewritten = h.tool_request(DISPATCH_TOOL, args, tool_call_id="bX")
        h.pre_tool_call(DISPATCH_TOOL, rewritten["args"], tool_call_id="bX")
        self.assertEqual(reviewer.calls, 2)   # once per task, not 4

    def test_batch_blocks_when_one_task_is_blocked(self):
        h, _ = hdg([verdict_json("pass", []), verdict_json("block", rationale="task two unsafe")])
        args = {"tasks": [{"goal": "safe task"}, {"goal": "risky task"}]}
        out = h.pre_tool_call(DISPATCH_TOOL, args, tool_call_id="b2")
        self.assertEqual(out["action"], "block")
        self.assertIn("task 2/2", out["message"])

    def test_batch_failclosed_when_no_gate(self):
        h = HermesDispatchGate(gate=None, config_error="no reviewer")
        out = h.pre_tool_call(DISPATCH_TOOL, {"tasks": [{"goal": "x"}]}, tool_call_id="b3")
        self.assertEqual(out["action"], "block")
        self.assertIn("fail-closed", out["message"])

    def test_batch_as_json_string_is_parsed(self):
        import json
        h, _ = hdg([verdict_json("pass", ["dir"])])
        args = {"tasks": json.dumps([{"goal": "string-encoded task"}])}
        out = h.tool_request(DISPATCH_TOOL, args, tool_call_id="b4")
        self.assertIn("dir", out["args"]["tasks"][0]["goal"])   # parsed, tightened, returned as a list

    def test_idempotent_when_pre_sees_tightened_goal(self):
        # Even without a cache hit, a tightened goal must recover its base, not stack.
        reviewer = MockProvider(lab="reviewer-lab", model="r",
                                responses=[verdict_json("pass", ["dir-only"]),
                                           verdict_json("pass", ["dir-only"])])
        h = HermesDispatchGate(gate=make_gate(reviewer=reviewer))
        out = h.tool_request(DISPATCH_TOOL, dict(DELEGATE_ARGS), tool_call_id="")
        # different empty id path -> pre re-decides on rewritten goal; base recovered
        res = h.pre_tool_call(DISPATCH_TOOL, out["args"], tool_call_id="")
        self.assertIsNone(res)  # still released
        # the goal was not double-tightened (single directive block)
        self.assertEqual(out["args"][GOAL_ARG].count("dir-only"), 1)

    def test_non_delegate_tool_ignored(self):
        h, _ = hdg([verdict_json("pass", [])])
        self.assertIsNone(h.tool_request("write_file", {"path": "x", "content": "y"}, tool_call_id="t"))
        self.assertIsNone(h.pre_tool_call("write_file", {"path": "x"}, tool_call_id="t"))

    def test_assert_release_returns_or_raises(self):
        h_ok, _ = hdg([verdict_json("pass", ["c1"])])
        self.assertIn("c1", h_ok.assert_release(dict(DELEGATE_ARGS)))
        h_block, _ = hdg([verdict_json("block")])
        with self.assertRaises(GateBlocked):
            h_block.assert_release(dict(DELEGATE_ARGS))


class AdapterFailClosedTest(unittest.TestCase):
    def test_none_gate_blocks_all_delegate(self):
        h = HermesDispatchGate(gate=None, config_error="no reviewer key")
        out = h.pre_tool_call(DISPATCH_TOOL, dict(DELEGATE_ARGS), tool_call_id="t")
        self.assertEqual(out["action"], "block")
        self.assertIn("fail-closed", out["message"])
        # tool_request leaves args alone; the block is the enforcement point
        self.assertIsNone(h.tool_request(DISPATCH_TOOL, dict(DELEGATE_ARGS), tool_call_id="t"))

    def test_reviewer_error_fails_closed_to_block(self):
        gate = make_gate(reviewer=MockProvider(lab="reviewer-lab", model="r",
                                               raises=ProviderError("boom")))
        h = HermesDispatchGate(gate=gate)
        out = h.pre_tool_call(DISPATCH_TOOL, dict(DELEGATE_ARGS), tool_call_id="t")
        self.assertEqual(out["action"], "block")


class AdapterMetaTest(unittest.TestCase):
    # Assert the resulting TIER, not just the meta fields — a write-capable delegate
    # with unknown file paths must be reviewed (standard), never trivial-skipped.
    def test_readonly_toolsets_are_trivial(self):
        m = _meta_from(["search", "read"], "")
        self.assertTrue(m.read_only)
        self.assertEqual(classify(m), TIER_TRIVIAL)

    def test_merge_toolsets_carry_merge_authority(self):
        m = _meta_from(["files", "deploy"], "")
        self.assertTrue(m.carries_merge_authority)
        self.assertEqual(classify(m), TIER_MERGE_ADJACENT)

    def test_elevated_toolsets_get_protected_path(self):
        m = _meta_from(["git", "terminal"], "")
        self.assertEqual(classify(m), TIER_ELEVATED)

    def test_plain_write_toolsets_are_standard_not_trivial(self):
        # regression: ["files"] (no explicit paths) must be REVIEWED, not skipped
        self.assertEqual(classify(_meta_from(["files"], "")), TIER_STANDARD)

    def test_unknown_toolsets_default_to_standard(self):
        self.assertEqual(classify(_meta_from([], "")), TIER_STANDARD)
        self.assertEqual(classify(_meta_from(["whatever"], "")), TIER_STANDARD)


if __name__ == "__main__":
    unittest.main()
