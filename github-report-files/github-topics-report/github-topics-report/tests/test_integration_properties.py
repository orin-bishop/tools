"""Full pipeline with custom properties on, then the backfill (dry-run, then apply), over real HTTP
against a local mock of the GitHub API. The mock encodes the endpoint shapes this code assumes, so
treat a pass here as 'the wiring works' - verify the shapes once in a sandbox org before production."""
import json
import os
import subprocess
import sys
import tempfile
import threading
import unittest
from http.server import HTTPServer
from pathlib import Path

import helpers
from test_integration import MockGitHub, ROOT

CONFIG = """
settings:
  orgs: [acme]
  lookback_months: 6
  properties: {enabled: true}
  manifest: {enabled: true, repo: acme/repo-downloader, path: repos.json, ref: main}
teams:
  pet:
    topic: pet
    github_team: acme/pet
    members: [alice, bob]
    property: {program: viz, team: pet}
    repos: [acme/pet-api, acme/pet-legacy, acme/gone-repo]
    exclude: [acme/pet-excluded]
  viz:
    topic: viz
    property: {program: viz}
    repos: [acme/viz-dash]
"""

PROPERTY_ROWS = [
    {"repository_id": 1, "repository_name": "pet-api", "repository_full_name": "acme/pet-api",
     "properties": [{"property_name": "program", "value": "viz"}, {"property_name": "team", "value": "pet"}]},
    {"repository_id": 2, "repository_name": "viz-dash", "repository_full_name": "acme/viz-dash",
     "properties": [{"property_name": "program", "value": "viz"}, {"property_name": "team", "value": None}]},
]
SCHEMA_ROWS = [
    {"property_name": "program", "value_type": "single_select", "allowed_values": ["viz", "other"], "required": False},
    {"property_name": "team", "value_type": "single_select", "allowed_values": ["pet", "alpha"], "required": False},
]


class PropertyMock(MockGitHub):
    patches = []

    def do_GET(self):
        path = self.path.split("?")[0]
        if path == "/orgs/acme/properties/values":
            return self._send(PROPERTY_ROWS)
        if path == "/orgs/acme/properties/schema":
            return self._send(SCHEMA_ROWS)
        return super().do_GET()

    def do_PATCH(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        PropertyMock.patches.append({"path": self.path, "auth": self.headers["Authorization"], "body": body})
        self.send_response(204)
        self.end_headers()


class PropertyIntegrationTest(unittest.TestCase):
    def test_report_then_backfill(self):
        PropertyMock.patches = []
        server = HTTPServer(("127.0.0.1", 0), PropertyMock)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        out = tempfile.mkdtemp()
        cfg = Path(out) / "teams.yml"
        cfg.write_text(CONFIG)
        env = {**os.environ, "GITHUB_TOKEN": "test-token", "GITHUB_WRITE_TOKEN": "write-token", "OUT_DIR": out,
               "REPORT_CONFIG": str(cfg), "GITHUB_API_URL": f"http://127.0.0.1:{server.server_port}",
               "PYTHON": sys.executable}

        def run(*cmd):
            return subprocess.run(list(cmd), env=env, capture_output=True, text=True, timeout=120)

        try:
            report = run("bash", str(ROOT / "scripts" / "run_report.sh"))
            self.assertEqual(report.returncode, 0, report.stdout + report.stderr)
            results = json.loads((Path(out) / "results.json").read_text())
            pet = results["teams"]["pet"]
            self.assertEqual(pet["property_rule"], "program=viz, team=pet")
            self.assertIn("acme/pet-legacy", [r["full_name"] for r in pet["missing_property"]])
            self.assertNotIn("acme/pet-api", [r["full_name"] for r in pet["missing_property"]])
            self.assertEqual(results["properties"]["warnings"], [])       # config matches the mock's schema
            self.assertIn("missing custom property", (Path(out) / "confluence.html").read_text())
            # governance: coverage, age tiers, history point and the report section all produced by the real run
            self.assertIn("pct_known", results["coverage"])
            self.assertEqual(set(results["governance"]["unlabelled"]), {"new", "overdue", "backlog"})
            history = json.loads((Path(out) / "history.json").read_text())
            self.assertEqual(len(history["points"]), 1)
            self.assertIn("Governance &amp; coverage", (Path(out) / "confluence.html").read_text())

            script = str(ROOT / "scripts" / "backfill_properties.py")
            dry = run(sys.executable, script)
            self.assertEqual(dry.returncode, 0, dry.stdout + dry.stderr)
            self.assertEqual(PropertyMock.patches, [])                    # dry-run wrote nothing
            plan = json.loads((Path(out) / "backfill_plan.json").read_text())
            statuses = {i["full_name"]: i["status"] for i in plan["items"]}
            self.assertEqual(statuses["acme/pet-legacy"], "set")
            self.assertEqual(statuses["acme/pet-api"], "ok")
            self.assertEqual(statuses["acme/pet-gone"], "not_on_github")
            self.assertEqual(statuses["outside-org/their-repo"], "outside_orgs")
            approved = (Path(out) / "backfill_plan_hash.txt").read_text()

            stale = run(sys.executable, script, "--apply", "--expect-hash", "0000000000000000")
            self.assertNotEqual(stale.returncode, 0)
            self.assertIn("Plan changed since approval", stale.stderr)
            self.assertEqual(PropertyMock.patches, [])

            applied = run(sys.executable, script, "--apply", "--expect-hash", approved)
            self.assertEqual(applied.returncode, 0, applied.stdout + applied.stderr)

            # second pass: also propose labels for high-confidence unlabelled repos the report found
            cand = run(sys.executable, script, "--include-candidates", "high")
            self.assertEqual(cand.returncode, 0, cand.stdout + cand.stderr)
            items2 = {i["full_name"]: i for i in json.loads((Path(out) / "backfill_plan.json").read_text())["items"]}
            self.assertEqual((items2["acme/pet-tools"]["status"], items2["acme/pet-tools"]["source"]), ("set", "candidate"))
            self.assertIn("score 9", items2["acme/pet-tools"]["evidence"])
            self.assertEqual(len(PropertyMock.patches), 1)                # still only the first apply wrote anything
            approved2 = (Path(out) / "backfill_plan_hash.txt").read_text()
            self.assertNotEqual(approved, approved2)
            applied2 = run(sys.executable, script, "--include-candidates", "high", "--apply", "--expect-hash", approved2)
            self.assertEqual(applied2.returncode, 0, applied2.stdout + applied2.stderr)
        finally:
            server.shutdown()
            server.server_close()

        self.assertEqual(len(PropertyMock.patches), 2)
        second = PropertyMock.patches[1]["body"]
        self.assertEqual(sorted(second["repository_names"]), ["pet-legacy", "pet-tools", "pets-service"])
        patch = PropertyMock.patches[0]
        self.assertEqual(patch["path"], "/orgs/acme/properties/values")
        self.assertEqual(patch["auth"], "Bearer write-token")             # never the read-only token
        self.assertEqual(patch["body"]["repository_names"], ["pet-legacy"])
        self.assertEqual(sorted((p["property_name"], p["value"]) for p in patch["body"]["properties"]),
                         [("program", "viz"), ("team", "pet")])
        result = json.loads((Path(out) / "backfill_result.json").read_text())
        self.assertEqual((result["applied"], result["failed"]), (3, []))   # the result file reflects the latest apply
        self.assertEqual(result["hash"], approved2)


if __name__ == "__main__":
    unittest.main()
