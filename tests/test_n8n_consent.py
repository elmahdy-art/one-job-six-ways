"""Check the exported workflow and the Python boundary offline, without running n8n."""
import json
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

HERE = Path(__file__).resolve().parents[1] / "06_n8n"
sys.path.insert(0, str(HERE))
import step_server as steps  # noqa: E402
import n8n_sync  # noqa: E402

FLOW = json.loads((HERE / "job-sweep.workflow.json").read_text(encoding="utf-8"))
NODES = {node["name"]: node for node in FLOW["nodes"]}


def settings(name):
    fields = NODES[name]["parameters"]["assignments"]["assignments"]
    return {f["name"]: f["value"] for f in fields}


class Approval(unittest.TestCase):
    def test_export_separates_the_form_and_the_mock(self):
        self.assertEqual(settings("Sweep settings (test run)"),
                         {"model": "mock", "test": True, "live": False, "auto_approve": True})
        form = settings("Sweep settings (form)")
        self.assertIs(form["auto_approve"], False)
        self.assertIs(form["test"], False)
        routes = FLOW["connections"]["Test run? Skip the question"]["main"]
        self.assertEqual([r[0]["node"] for r in routes], ["Auto-approved", "5 Cost gate"])
        self.assertEqual(FLOW["connections"]["Mock Claude (free tests)"]["ai_languageModel"][0][0]["index"], 2)

    def test_invalid_automatic_runs_stop_before_collecting_data(self):
        with patch.object(steps.pipeline, "front_half") as collect, patch.object(steps, "mock_calls"):
            for fields in ({"test": False}, {"live": True}, {"test": "yes"}, {"auto_approve": "true"},
                           {"model": "qwen"}, {"model": "claude"}):
                with self.subTest(fields=fields), self.assertRaises(ValueError):
                    steps.front({"model": "mock", "test": True, "live": False, "auto_approve": True} | fields)
            collect.assert_not_called()

    def test_sync_refuses_an_unexpected_credential_on_the_test_node(self):
        existing = {"nodes": [{"name": "Mock Claude (free tests)", "credentials": {
            "anthropicApi": {"id": "different-account", "name": "Personal account"}}}]}
        with patch.object(n8n_sync, "find_workflow", return_value={"id": "demo"}), \
                patch.object(n8n_sync, "ensure_credentials", return_value={"Mock Claude (free test)": "fixture"}), \
                patch.object(n8n_sync, "api", return_value=existing) as api:
            with self.assertRaisesRegex(SystemExit, "mock credential"):
                n8n_sync.push()
            api.assert_called_once_with("GET", "/workflows/demo")

    def test_ordinary_runs_require_a_decision_and_the_test_uses_fixtures(self):
        # Only the local, invented example is read. No real provider or job service is contacted.
        with patch.object(steps, "mock_calls", return_value=0), patch.object(steps, "RUNS", {}), \
                patch.object(steps, "LATEST", []), patch.object(steps.sources, "OUTPUT", steps.sources.OUTPUT):
            for model in ("claude", "qwen"):
                start = steps.front({"test": False, "model": model, "live": False, "auto_approve": False})
                self.assertIs(start["auto_approve"], False)
                self.assertEqual(start["model_choice"], model)
            test = steps.front({"model": "mock", "test": True, "live": False, "auto_approve": True})
            self.assertEqual((test["model_choice"], test["live"], test["auto_approve"]), ("mock", False, True))
            self.assertEqual(test["estimate"]["dollars"], 0)

    def test_sync_keeps_the_interactive_reader_separate(self):
        paid = {"anthropicApi": {"id": "interactive", "name": "Personal account"}}
        existing = {"nodes": [{"name": "Claude", "credentials": paid}]}
        with patch.object(n8n_sync, "find_workflow", return_value={"id": "demo"}), \
                patch.object(n8n_sync, "ensure_credentials", return_value={"Mock Claude (free test)": "fixture"}), \
                patch.object(n8n_sync, "api", return_value=existing) as api, patch("builtins.print"):
            n8n_sync.push()
            written = api.call_args_list[1].args[2]
            by_name = {node["name"]: node for node in written["nodes"]}
            self.assertEqual(by_name["Claude"]["credentials"], paid)
            mock = by_name["Mock Claude (free tests)"]["credentials"]["anthropicApi"]
            self.assertEqual(mock["id"], "fixture")


if __name__ == "__main__":
    unittest.main()
