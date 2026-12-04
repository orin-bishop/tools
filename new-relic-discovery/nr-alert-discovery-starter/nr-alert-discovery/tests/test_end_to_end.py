"""Whole pipeline against the fake API: collect -> terraform -> build.

No network, no real credentials. Verifies counts, fallback, error handling,
masking of every output file, finding rules, gap classes, and well-formed XHTML.
"""
import csv
import json
import os
import sys
import tempfile
import unittest
import xml.etree.ElementTree as ET
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from fake_api import FakeApi, SECRET_WEBHOOK
from nr_discovery.cli import main


def read_csv(path):
    with open(path, newline="", encoding="utf-8") as fh:
        return list(csv.DictReader(fh))


class EndToEndTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        base = Path(cls.tmp.name)
        cls.rd = base / "runs" / "test-run"
        cls.api = FakeApi()
        os.environ["NEW_RELIC_API_KEY"] = "test-key-not-real"

        state = {"resources": [
            {"type": "newrelic_alert_policy", "name": "payments", "instances": [{"attributes": {"id": "11", "name": "payments-api-latency"}}]},
            {"type": "newrelic_nrql_alert_condition", "name": "lat", "instances": [{"attributes": {"id": "11:101", "name": "payments latency high"}}]},
            {"type": "newrelic_notification_destination", "name": "slack", "instances": [{"attributes": {"id": "d-1", "name": "payments slack"}}]},
            {"type": "newrelic_notification_channel", "name": "ch", "instances": [{"attributes": {"id": "ch-1", "name": "payments to slack"}}]},
            {"type": "newrelic_workflow", "name": "wf", "instances": [{"attributes": {"id": "w-1", "name": "payments workflow"}}]},
        ]}
        (base / "state.json").write_text(json.dumps(state))
        (base / "vars").mkdir()
        (base / "vars" / "platform.tfvars").write_text('policy = { name = "platform-hosts" }\n')

        fixture = str(Path(__file__).resolve().parent / "ownership_fixture")
        common = ["--run-dir", str(cls.rd), "--tf-state", str(base / "state.json"), "--tfvars-dir", str(base / "vars"),
                  "--ownership-dir", fixture]
        cls.codes = [
            main(["preflight"] + common, transport=cls.api, sleep=lambda s: None),
            main(["collect"] + common, transport=cls.api, sleep=lambda s: None),
            main(["terraform"] + common),
            main(["build"] + common),
        ]

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()
        os.environ.pop("NEW_RELIC_API_KEY", None)

    def test_all_stages_succeed(self):
        self.assertEqual(self.codes, [0, 0, 0, 0])

    def test_nothing_but_queries_and_gets_were_sent(self):
        for method, url, body in self.api.requests:
            self.assertIn(method, ("POST", "GET"))
            self.assertNotIn("mutation", body.lower())
        self.assertTrue(self.api.rest_urls, "legacy REST calls were expected")

    def test_pagination_fallback_and_errors_recorded(self):
        status = json.loads((self.rd / "collect_status.json").read_text())["statuses"]
        by = {(s["account_id"], s["object"]): s for s in status}
        self.assertEqual(by[("1001", "policies")]["count"], 4)            # two pages
        self.assertEqual(by[("1001", "nrql_conditions")]["tier"], 1)      # fell back one tier
        self.assertEqual(by[("1001", "muting_rules")]["count"], 1)
        self.assertEqual(by[("1002", "policies")]["status"], "error")      # broken account recorded
        self.assertEqual(by[("1001", "legacy_conditions")]["count"], 2)

    def test_secrets_never_reach_disk(self):
        for path in self.rd.rglob("*"):
            if path.is_file():
                text = path.read_text(encoding="utf-8", errors="replace")
                for secret in ("SUPERSECRETTOKEN", "xoxb-very-secret", "oncall.person@", "abc123secret", "test-key-not-real"):
                    self.assertNotIn(secret, text, "%s leaked into %s" % (secret, path.name))
        dests = {d["destination_id"]: d for d in json.loads((self.rd / "normalized" / "destinations.json").read_text())}
        self.assertEqual(dests["d-1"]["host_only"], "hooks.slack.com")

    def test_normalized_counts(self):
        norm = self.rd / "normalized"
        self.assertEqual(len(read_csv(norm / "policies.csv")), 4)
        conds = read_csv(norm / "conditions.csv")
        self.assertEqual(len(conds), 6)  # 4 NRQL + 2 legacy
        self.assertEqual({c["family"] for c in conds}, {"nrql_static", "nrql_baseline", "apm", "synthetics"})
        self.assertEqual(len(read_csv(norm / "channels.csv")), 3)
        self.assertEqual(len(read_csv(norm / "workflows.csv")), 2)
        self.assertEqual(len(read_csv(norm / "muting_rules.csv")), 1)

    def test_findings(self):
        rules = {(f["rule"], f["object_id"]) for f in read_csv(self.rd / "findings.csv")}
        self.assertIn(("POLICY_NO_CONDITIONS", "12"), rules)
        self.assertIn(("CONDITION_DISABLED", "102"), rules)
        self.assertIn(("DUPLICATE_NRQL", "101"), rules)
        self.assertIn(("DUPLICATE_NRQL", "103"), rules)
        self.assertIn(("WORKFLOW_DISABLED", "w-2"), rules)
        self.assertIn(("CHANNEL_UNUSED", "ch-3"), rules)
        self.assertIn(("DESTINATION_UNUSED", "d-3"), rules)
        # policy 13 has conditions but its only workflow is disabled -> not routed; policy 11 is routed
        self.assertIn(("POLICY_NOT_ROUTED", "13"), rules)
        self.assertNotIn(("POLICY_NOT_ROUTED", "11"), rules)
        self.assertIn(("MUTING_NO_END", "m-1"), rules)
        # ownership findings
        self.assertIn(("OWNER_CONFLICT", "104"), rules)
        self.assertIn(("OWNER_UNASSIGNED", "ch-3"), rules)
        self.assertIn(("OWNER_UNASSIGNED", "d-3"), rules)
        self.assertIn(("SHARED_RESOURCE", "ch-2"), rules)
        self.assertIn(("SHARED_RESOURCE", "d-2"), rules)

    def test_ownership(self):
        own = {(r["object_type"], r["object_id"]): r for r in read_csv(self.rd / "ownership" / "ownership.csv")}
        self.assertEqual(own[("policy", "11")]["owner_team"], "payments")
        self.assertEqual(own[("policy", "11")]["owner_confidence"], "medium")
        self.assertEqual(own[("policy", "13")]["owner_team"], "platform")
        self.assertEqual(own[("policy", "14")]["owner_team"], "platform")          # override, alias canonicalised
        self.assertEqual(own[("policy", "14")]["owner_confidence"], "high")
        self.assertIn("overrides.csv", own[("policy", "14")]["evidence"])
        self.assertEqual(own[("condition", "101")]["owner_team"], "payments")
        self.assertEqual(own[("condition", "103")]["owner_team"], "payments")       # service beats inherited platform
        self.assertEqual(own[("condition", "104")]["owner_status"], "conflict")     # two services disagree
        self.assertEqual(own[("condition", "104")]["owner_team"], "unresolved")
        self.assertEqual(own[("condition", "9001")]["owner_team"], "platform")      # inherits from overridden policy
        self.assertEqual(own[("workflow", "w-1")]["owner_team"], "payments")        # routes only payments policies
        self.assertEqual(own[("workflow", "w-2")]["owner_team"], "platform")
        self.assertEqual(own[("channel", "ch-1")]["owner_team"], "payments")
        self.assertEqual(own[("channel", "ch-2")]["owner_status"], "shared")        # used by two teams' workflows
        self.assertEqual(own[("channel", "ch-2")]["owner_team"], "shared")
        self.assertIn("payments", own[("channel", "ch-2")]["used_by_teams"])
        self.assertIn("platform", own[("channel", "ch-2")]["used_by_teams"])
        self.assertEqual(own[("channel", "ch-3")]["owner_status"], "unowned")
        self.assertEqual(own[("destination", "d-1")]["owner_team"], "payments")
        self.assertEqual(own[("destination", "d-2")]["owner_status"], "shared")
        self.assertEqual(own[("muting_rule", "m-1")]["owner_team"], "platform")     # mutes only platform's policy
        summary = json.loads((self.rd / "ownership" / "summary.json").read_text())
        self.assertTrue(summary["registry_loaded"])
        self.assertEqual(summary["teams_not_in_registry"], [])
        # per-team files and relationships
        by_team = {p.stem for p in (self.rd / "ownership" / "by_team").glob("*.csv")}
        self.assertTrue({"payments", "platform", "shared", "unresolved", "unassigned"} <= by_team)
        rel = read_csv(self.rd / "relationships.csv")
        relations = {(r["from_type"], r["relation"], r["to_type"]) for r in rel}
        self.assertEqual(relations, {("policy", "contains", "condition"), ("workflow", "routes", "policy"),
                                     ("workflow", "notifies", "channel"), ("channel", "delivers_via", "destination"),
                                     ("muting_rule", "mutes", "policy")})
        edge = next(r for r in rel if r["relation"] == "mutes")
        self.assertEqual((edge["from_owner"], edge["to_owner"], edge["cross_team"]), ("platform", "platform", "false"))

    def test_gap_classes(self):
        gap = {(r["object_type"], r["object_id"]): r for r in read_csv(self.rd / "gap_analysis.csv")}
        self.assertEqual(gap[("policy", "11")]["class"], "covered")
        self.assertEqual(gap[("condition", "101")]["class"], "covered")
        self.assertEqual(gap[("policy", "13")]["class"], "covered_low_confidence")  # tfvars name only
        self.assertEqual(gap[("condition", "102")]["class"], "retire")              # disabled, not in state
        self.assertEqual(gap[("condition", "104")]["class"], "convertible")
        self.assertEqual(gap[("condition", "9001")]["class"], "needs_capability")   # legacy apm family
        managed = {p["policy_id"]: p["managed_by"] for p in read_csv(self.rd / "normalized" / "policies.csv")}
        self.assertEqual(managed["11"], "terraform")
        self.assertEqual(managed["13"], "terraform?")
        self.assertEqual(managed["14"], "unmanaged")
        backlog = read_csv(self.rd / "backlog.csv")
        self.assertTrue(any("apm" in b["capability_gap"] for b in backlog))

    def test_report_is_static_wellformed_xhtml(self):
        fragment = (self.rd / "report_fragment.html").read_text(encoding="utf-8")
        ET.fromstring("<root>%s</root>" % fragment)  # raises if not well-formed
        lowered = fragment.lower()
        self.assertNotIn("<script", lowered)
        self.assertNotIn("<style", lowered)
        self.assertIn("Internal use only", fragment)
        for heading in ("Summary", "Coverage by team", "Ownership", "Inventory", "Notification gaps", "Terraform backlog", "Hygiene findings", "Appendix"):
            self.assertIn("<h2>%s</h2>" % heading, fragment)
        page = (self.rd / "report.html").read_text(encoding="utf-8")
        self.assertTrue(page.startswith("<!DOCTYPE html>"))

    def test_manifest(self):
        manifest = json.loads((self.rd / "manifest.json").read_text())
        self.assertEqual(manifest["counts"]["policies"], 4)
        self.assertTrue(manifest["terraform_input"])
        self.assertGreater(manifest["collect_errors"], 0)

    def test_rerun_reproduces_counts(self):
        run2 = Path(self.tmp.name) / "runs" / "second"
        api2 = FakeApi()
        common = ["--run-dir", str(run2), "--tf-state", str(Path(self.tmp.name) / "state.json")]
        self.assertEqual(main(["collect"] + common, transport=api2, sleep=lambda s: None), 0)
        self.assertEqual(main(["terraform"] + common), 0)
        self.assertEqual(main(["build"] + common), 0)
        first = json.loads((self.rd / "manifest.json").read_text())["counts"]
        second = json.loads((run2 / "manifest.json").read_text())["counts"]
        self.assertEqual(first, second)


class NoTerraformInputTests(unittest.TestCase):
    def test_build_without_terraform_warns_and_does_not_crash(self):
        with tempfile.TemporaryDirectory() as tmp:
            os.environ["NEW_RELIC_API_KEY"] = "test-key-not-real"
            try:
                run = Path(tmp) / "r"
                api = FakeApi()
                self.assertEqual(main(["collect", "--run-dir", str(run), "--no-legacy"], transport=api, sleep=lambda s: None), 0)
                self.assertEqual(main(["build", "--run-dir", str(run)]), 0)
                fragment = (run / "report_fragment.html").read_text(encoding="utf-8")
                self.assertIn("No Terraform input was supplied", fragment)
                ET.fromstring("<root>%s</root>" % fragment)
            finally:
                os.environ.pop("NEW_RELIC_API_KEY", None)


if __name__ == "__main__":
    unittest.main()
