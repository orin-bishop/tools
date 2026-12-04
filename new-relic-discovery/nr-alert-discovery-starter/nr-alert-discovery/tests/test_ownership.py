"""Ownership engine edge cases on hand-built entities (no API, no files except rules)."""
import csv
import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from nr_discovery.normalize import owner_defaults
from nr_discovery.ownership import OwnershipConfig, compute_ownership
from nr_discovery.findings import compute_findings


def policy(pid, name, acct="1"):
    return {"account_id": acct, "policy_id": pid, "name": name, "condition_count": 0, "managed_by": "unknown", **owner_defaults()}


def cond(cid, pid, name="c", nrql=None, acct="1"):
    return {"account_id": acct, "policy_id": pid, "condition_id": cid, "name": name, "family": "nrql_static", "enabled": True,
            "nrql_query": nrql, "targeted_entities": "", **owner_defaults()}


def workflow(wid, name, policy_ids=(), channels=(), predicates=None, acct="1"):
    preds = predicates if predicates is not None else ([{"attribute": "labels.policyIds", "operator": "EXACTLY_MATCHES", "values": list(policy_ids)}] if policy_ids else [])
    return {"account_id": acct, "workflow_id": wid, "name": name, "enabled": True, "filter_known": True, "catch_all": not preds,
            "filter_predicates": ["%s %s %s" % (p["attribute"], p["operator"], ",".join(p["values"])) for p in preds],
            "policy_ids_filtered": list(policy_ids), "channel_ids": list(channels), "_predicates": preds, **owner_defaults()}


def entities(**kw):
    base = {k: [] for k in ("accounts", "policies", "conditions", "destinations", "channels", "workflows", "muting_rules")}
    base.update(kw)
    base["_ownership"] = True
    return base


def write_rules(directory, teams=None, services=None, accounts=None, overrides=None, rules=None):
    d = Path(directory)
    def put(name, header, rows):
        with open(d / name, "w", newline="") as fh:
            w = csv.writer(fh)
            w.writerow(header)
            w.writerows(rows or [])
    put("teams.csv", ["team_id", "team_name", "aliases", "contact", "notes"], teams)
    put("services.csv", ["service", "match_type", "team", "applies_to", "weight", "note"], services)
    put("accounts.csv", ["account_id", "team", "note"], accounts)
    put("overrides.csv", ["object_type", "object_id", "name", "team", "note"], overrides)
    if rules is not None:
        (d / "rules.json").write_text(json.dumps(rules))


def result_for(res, otype, oid):
    return next(r for r in res["rows"] if r["object_type"] == otype and r["object_id"] == oid)


class OwnershipEngineTests(unittest.TestCase):
    def run_engine(self, ent, **files):
        with tempfile.TemporaryDirectory() as tmp:
            write_rules(tmp, **files)
            return compute_ownership(ent, OwnershipConfig(Path(tmp)))

    def test_no_rules_no_owner(self):
        res = self.run_engine(entities(policies=[policy("1", "Some Policy")]))
        self.assertEqual(result_for(res, "policy", "1")["owner_status"], "unowned")

    def test_registry_alias_and_unknown_team(self):
        ent = entities(policies=[policy("1", "pay-latency"), policy("2", "ghost-errors")])
        res = self.run_engine(ent, teams=[["payments", "Payments", "pay", "", ""]])
        self.assertEqual(result_for(res, "policy", "1")["owner_team"], "payments")      # alias pay -> payments
        ghost = result_for(res, "policy", "2")
        self.assertEqual(ghost["owner_team"], "ghost")
        self.assertIn("team_not_in_registry:ghost", ghost["flags"])
        self.assertEqual(res["summary"]["teams_not_in_registry"], ["ghost"])
        findings, _ = compute_findings({**ent, "policies": ent["policies"]})  # rows were updated in place
        self.assertTrue(any(f["rule"] == "OWNER_NOT_IN_REGISTRY" and f["object_id"] == "2" for f in findings))

    def test_account_default_is_weak_and_name_rule_beats_it(self):
        ent = entities(policies=[policy("1", "billing-api", acct="7"), policy("2", "misc policy", acct="7")])
        res = self.run_engine(ent, accounts=[["7", "finance", ""]])
        self.assertEqual(result_for(res, "policy", "1")["owner_team"], "billing")
        self.assertEqual(result_for(res, "policy", "2")["owner_team"], "finance")
        self.assertEqual(result_for(res, "policy", "2")["owner_confidence"], "low")

    def test_override_by_name(self):
        ent = entities(policies=[policy("1", "Mystery Policy")])
        res = self.run_engine(ent, overrides=[["policy", "", "mystery policy", "ops", "decided in review"]])
        row = result_for(res, "policy", "1")
        self.assertEqual((row["owner_team"], row["owner_confidence"]), ("ops", "high"))

    def test_children_majority_assigns_unnamed_policy(self):
        ent = entities(policies=[policy("1", "Misc"), ], conditions=[
            cond("c1", "1", nrql="SELECT 1 FROM T WHERE app = 'ledger'"), cond("c2", "1", nrql="SELECT 2 FROM T WHERE app = 'ledger'"),
            cond("c3", "1", nrql="SELECT 3 FROM T")])
        res = self.run_engine(ent, services=[["ledger", "contains", "finance", "", "", ""]])
        pol = result_for(res, "policy", "1")
        self.assertEqual(pol["owner_team"], "finance")
        self.assertIn("2 of 3 conditions", pol["evidence"])
        self.assertEqual(result_for(res, "condition", "c3")["owner_team"], "finance")   # inherits

    def test_tied_services_are_a_conflict_not_a_guess(self):
        ent = entities(conditions=[cond("c1", "9", nrql="SELECT x FROM T WHERE a='alpha' AND b='beta'")])
        res = self.run_engine(ent, services=[["alpha", "contains", "team-a", "", "", ""], ["beta", "contains", "team-b", "", "", ""]])
        row = result_for(res, "condition", "c1")
        self.assertEqual((row["owner_status"], row["owner_team"]), ("conflict", "unresolved"))
        self.assertIn("team-a", row["candidates"])
        self.assertIn("team-b", row["candidates"])

    def test_workflow_filter_on_team_tag_shared_by_two_teams(self):
        preds = [{"attribute": "accumulations.tag.team", "operator": "EXACTLY_MATCHES", "values": ["alpha", "beta"]}]
        res = self.run_engine(entities(workflows=[workflow("w1", "Shared Escalation", predicates=preds)]))
        row = result_for(res, "workflow", "w1")
        self.assertEqual(row["owner_status"], "shared")
        self.assertEqual(sorted(row["used_by_teams"]), ["alpha", "beta"])

    def test_workflow_filter_on_single_team_tag_is_owned_with_high_confidence(self):
        preds = [{"attribute": "accumulations.tag.team", "operator": "EXACTLY_MATCHES", "values": ["alpha"]}]
        res = self.run_engine(entities(workflows=[workflow("w1", "Escalation", predicates=preds)]))
        row = result_for(res, "workflow", "w1")
        self.assertEqual((row["owner_team"], row["owner_confidence"]), ("alpha", "high"))

    def test_cross_team_routing_is_flagged_and_edge_marked(self):
        ent = entities(
            policies=[policy("p1", "alpha-latency")],
            conditions=[cond("c1", "p1")],
            workflows=[workflow("w1", "beta-pager", policy_ids=["p1"], channels=["ch1"])],
        )
        res = self.run_engine(ent)
        self.assertEqual(result_for(res, "workflow", "w1")["owner_team"], "beta")
        self.assertEqual(result_for(res, "policy", "p1")["owner_team"], "alpha")
        self.assertIn("beta", result_for(res, "policy", "p1")["used_by_teams"])
        edge = next(e for e in res["edges"] if e["relation"] == "routes")
        self.assertTrue(edge["cross_team"])
        findings, _ = compute_findings(ent)
        self.assertTrue(any(f["rule"] == "CROSS_TEAM_ROUTING" and f["object_id"] == "p1" for f in findings))

    def test_catch_all_workflow_across_teams_is_shared(self):
        ent = entities(
            policies=[policy("p1", "alpha-latency"), policy("p2", "beta-errors")],
            conditions=[cond("c1", "p1"), cond("c2", "p2")],
            workflows=[workflow("w1", "everything", predicates=[])],
        )
        res = self.run_engine(ent)
        row = result_for(res, "workflow", "w1")
        self.assertEqual(row["owner_status"], "shared")
        self.assertIn("catch-all", row["evidence"])

    def test_bad_rules_fail_loudly(self):
        with tempfile.TemporaryDirectory() as tmp:
            write_rules(tmp, rules={"name_rules": [{"id": "bad", "regex": "(unclosed"}]})
            with self.assertRaises(ValueError):
                OwnershipConfig(Path(tmp))
        with tempfile.TemporaryDirectory() as tmp:
            write_rules(tmp, rules={"name_rules": [{"id": "no-team", "regex": "abc"}]})
            with self.assertRaises(ValueError):
                OwnershipConfig(Path(tmp))


if __name__ == "__main__":
    unittest.main()
