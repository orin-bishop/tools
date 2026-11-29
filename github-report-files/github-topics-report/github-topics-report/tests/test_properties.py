import json
import os
import tempfile
import unittest
import xml.etree.ElementTree as ET
from pathlib import Path
from unittest import mock

import helpers
import backfill_properties as bp
import classify
import inventory
import render
from ghclient import GitHubError
from reportlib import as_lower_set, is_candidate_for, matches_property

NS_WRAP = '<root xmlns:ac="http://atlassian.com/ac" xmlns:ri="http://atlassian.com/ri">{}</root>'

CONFIG = """
settings:
  orgs: [acme]
  properties: {enabled: true}
teams:
  alpha:
    use_topic: false
    property: {program: viz, team: alpha}
    repos: [acme/a-ok, acme/a-new, acme/a-gone]
  beta:
    topic: viz-beta
    property: {program: viz, team: beta}
  gamma:
    use_topic: false
    property: {program: viz, team: gamma}
  tagsonly:
    topic: tagsonly
"""

SCHEMA = {
    "program": {"name": "program", "value_type": "single_select", "required": False, "allowed_values": ["viz", "other"]},
    "team": {"name": "team", "value_type": "single_select", "required": False, "allowed_values": ["alpha", "beta"]},
    "areas": {"name": "areas", "value_type": "multi_select", "required": False, "allowed_values": ["ui", "api"]},
    "flag": {"name": "flag", "value_type": "true_false", "required": False, "allowed_values": []},
}


def repo(name, props=None, topics=()):
    r = helpers.make_repo(name, topics)
    r["properties"] = props or {}
    return r


def load():
    return helpers.write_config(CONFIG)


class MatchingTests(unittest.TestCase):
    def test_as_lower_set(self):
        self.assertEqual(as_lower_set("Viz"), {"viz"})
        self.assertEqual(as_lower_set(["UI", " api ", None]), {"ui", "api"})
        self.assertEqual(as_lower_set(None), set())
        self.assertEqual(as_lower_set(True), {"true"})

    def test_all_conditions_must_match_case_insensitively(self):
        _, teams = load()
        alpha = teams["alpha"]
        self.assertTrue(matches_property(repo("x", {"Program": "VIZ", "Team": "alpha"}), alpha))
        self.assertFalse(matches_property(repo("x", {"program": "viz"}), alpha))                 # team missing
        self.assertFalse(matches_property(repo("x", {"program": "viz", "team": "beta"}), alpha))  # wrong team
        self.assertFalse(matches_property(repo("x", {"program": None, "team": "alpha"}), alpha))
        self.assertFalse(matches_property(repo("x"), teams["tagsonly"]))                          # no rule

    def test_multi_select_matches_any_listed_value(self):
        settings, teams = helpers.write_config("""
settings: {orgs: [acme]}
teams:
  t: {use_topic: false, property: {areas: [ui, api]}}
""")
        self.assertTrue(matches_property(repo("x", {"areas": ["API", "docs"]}), teams["t"]))
        self.assertFalse(matches_property(repo("x", {"areas": ["docs"]}), teams["t"]))

    def test_topic_less_team_requires_a_property_rule(self):
        with self.assertRaises(SystemExit):
            helpers.write_config("settings: {orgs: [acme]}\nteams:\n  t: {use_topic: false}\n")

    def test_property_labelled_repo_is_not_a_candidate(self):
        settings, teams = load()
        self.assertFalse(is_candidate_for(repo("x", {"program": "viz", "team": "alpha"}), teams["alpha"], settings))
        self.assertTrue(is_candidate_for(repo("x"), teams["alpha"], settings))


class InventoryTests(unittest.TestCase):
    class Client:
        def __init__(self, values=None, schema=None, fail=False):
            self.values, self.schema, self.fail = values, schema, fail

        def rest_paginated(self, path, per_page=100):
            if self.fail:
                raise GitHubError("403 custom properties not permitted")
            return self.values if path.endswith("/values") else self.schema

    VALUES = [{"repository_id": 1, "repository_name": "A-OK", "repository_full_name": "acme/A-OK",
               "properties": [{"property_name": "program", "value": "viz"}, {"property_name": "team", "value": None}]}]
    SCHEMA_ROWS = [{"property_name": "Program", "value_type": "single_select", "allowed_values": ["viz"]},
                   {"property_name": "team", "value_type": "single_select", "required": True, "allowed_values": ["alpha"]}]

    def test_fetch_values_and_schema(self):
        client = self.Client(self.VALUES, self.SCHEMA_ROWS)
        self.assertEqual(inventory.fetch_property_values(client, "acme"),
                         {"acme/a-ok": {"program": "viz", "team": None}})
        schema = inventory.fetch_property_schema(client, "acme")
        self.assertEqual(schema["program"]["name"], "Program")
        self.assertTrue(schema["team"]["required"])

    def test_attach_sets_properties_and_reports_config_problems(self):
        settings, teams = load()
        repos = [helpers.make_repo("a-ok"), helpers.make_repo("a-new")]
        info = inventory.attach_properties(self.Client(self.VALUES, self.SCHEMA_ROWS), settings, teams, repos)
        self.assertEqual(repos[0]["properties"], {"program": "viz", "team": None})
        self.assertEqual(repos[1]["properties"], {})
        joined = " ".join(info["warnings"])
        self.assertIn("value 'beta' is not an allowed value of 'team'", joined)   # schema only allows alpha
        self.assertIn("Team 'beta'", joined)
        self.assertIsNone(info["error"])

    def test_unknown_property_name_warns(self):
        settings, teams = load()
        warnings = inventory.schema_warnings("acme", {}, teams)
        self.assertIn("property 'program' is not defined in org acme", " ".join(warnings))

    def test_permission_failure_degrades_unless_required(self):
        settings, teams = load()
        repos = [helpers.make_repo("a-ok")]
        info = inventory.attach_properties(self.Client(fail=True), settings, teams, repos)
        self.assertIn("Could not read custom properties", info["error"])
        settings["properties"]["required"] = True
        with self.assertRaises(GitHubError):
            inventory.attach_properties(self.Client(fail=True), settings, teams, repos)


class ClassifyTests(unittest.TestCase):
    def results(self, manifest=None):
        settings, teams = load()
        inv = {"generated_at": "x", "orgs": ["acme"], "teams": {}, "properties": {"warnings": ["w1"], "error": None},
               "repos": [repo("a-ok", {"program": "viz", "team": "alpha"}),
                         repo("a-new"),                                           # registered, no property
                         repo("stray", {"program": "viz", "team": "alpha"}),      # labelled, not registered
                         repo("loose")]}                                          # nothing
        return classify.build_results(settings, teams, inv, {"repos": {}}, helpers.NOW, manifest=manifest)

    def test_missing_property_and_unregistered_via_property(self):
        alpha = self.results()["teams"]["alpha"]
        self.assertEqual([r["full_name"] for r in alpha["missing_property"]], ["acme/a-new"])
        self.assertEqual([r["full_name"] for r in alpha["unregistered"]], ["acme/stray"])
        self.assertEqual(alpha["missing_topic"], [])             # use_topic is false
        self.assertEqual(alpha["registry_not_found"], ["acme/a-gone"])
        self.assertEqual(alpha["property_rule"], "program=viz, team=alpha")
        known = {r["full_name"]: r for r in alpha["known_repos"]}
        self.assertTrue(known["acme/a-ok"]["has_property"] and not known["acme/a-ok"]["tagged"])

    def test_actions_and_warnings_flow_to_results(self):
        res = self.results()
        self.assertEqual(res["properties"]["warnings"], ["w1"])
        self.assertTrue(res["needs_action"])
        self.assertEqual(res["teams"]["tagsonly"]["property_rule"], None)

    def test_suggestions_include_needs_property(self):
        import yaml
        doc = yaml.safe_load(classify.registry_suggestions(self.results()))
        self.assertEqual(doc["alpha"]["needs_property"], ["acme/a-new"])

    def test_render_sections_and_conditional_column(self):
        res = self.results()
        page = render.confluence_page(res, "yaml", "T")
        ET.fromstring(NS_WRAP.format(page))
        for text in ["missing custom property", "program=viz, team=alpha", "Needs property",
                     "Custom properties need attention", "w1", "<th>Property</th>"]:
            self.assertIn(text, page)
        body = render.email_body(res, "R", 10)
        ET.fromstring(body)
        self.assertIn("missing property program=viz, team=alpha", body)
        # topic-only reports keep the original shape (no property column)
        settings, teams = helpers.write_config()
        plain = classify.build_results(settings, teams, helpers.sample_inventory(), helpers.sample_enrichment(), helpers.NOW)
        self.assertNotIn("Needs property", render.confluence_page(plain, "y", "T"))


# ------------------------------------------------------------------ backfill

def manifest_entries(*pairs):
    return {"entries": [{"full_name": n, "team": t, "topics": None} for n, t in pairs], "enabled": True}


def plan_inventory(repos):
    return {"repos": repos, "properties": {"schema": {"acme": SCHEMA}, "warnings": [], "error": None}}


class BackfillPlanTests(unittest.TestCase):
    def setUp(self):
        self.settings, self.teams = load()
        self.repos = [repo("a-ok", {"program": "viz", "team": "alpha"}), repo("a-new"),
                      repo("a-diff", {"program": "viz", "team": "beta"}), repo("b-new"), repo("multi"),
                      repo("p-bad"), repo("plat")]
        self.manifest = manifest_entries(
            ("acme/a-ok", "alpha"), ("acme/a-new", "alpha"), ("acme/a-diff", "alpha"), ("acme/b-new", "beta"),
            ("acme/multi", "alpha"), ("acme/multi", "beta"), ("acme/gone", "alpha"), ("other/x", "alpha"),
            ("acme/p-bad", "gamma"), ("acme/plat", "platform"))

    def plan(self, **kw):
        return bp.build_plan(self.manifest, plan_inventory(self.repos), self.teams, self.settings, **kw)

    def statuses(self, plan):
        return {i["full_name"]: i["status"] for i in plan["items"]}

    def test_statuses(self):
        plan = self.plan()
        self.assertEqual(self.statuses(plan), {
            "acme/a-ok": "ok", "acme/a-new": "set", "acme/a-diff": "differs", "acme/b-new": "set",
            "acme/multi": "conflict", "acme/gone": "not_on_github", "other/x": "outside_orgs", "acme/p-bad": "invalid"})
        self.assertEqual(plan["counts"]["no_rule"], 1)           # platform has no property rule
        item = {i["full_name"]: i for i in plan["items"]}
        self.assertEqual(item["acme/a-new"]["set"], {"program": "viz", "team": "alpha"})
        self.assertIn("team: 'alpha' vs 'beta'", item["acme/multi"]["reason"])
        self.assertIn("'gamma' is not an allowed value", item["acme/p-bad"]["reason"])
        self.assertIn("existing value differs for: team", item["acme/a-diff"]["reason"])

    def test_existing_values_are_never_overwritten_by_default(self):
        plan = self.plan()
        flat = [n for b in plan["batches"] for n in b["repository_names"]]
        self.assertNotIn("a-diff", flat)
        over = self.plan(overwrite=True)
        batch = next(b for b in over["batches"] if "a-diff" in b["repository_names"])
        self.assertEqual(batch["properties"], [{"property_name": "team", "value": "alpha"}])   # only what changes

    def test_batches_group_identical_values(self):
        plan = self.plan()
        by_names = {tuple(b["repository_names"]): b["properties"] for b in plan["batches"]}
        self.assertEqual(by_names[("a-new",)], [{"property_name": "program", "value": "viz"},
                                                {"property_name": "team", "value": "alpha"}])
        self.assertEqual(by_names[("b-new",)], [{"property_name": "program", "value": "viz"},
                                                {"property_name": "team", "value": "beta"}])

    def test_batches_are_capped_at_30(self):
        self.repos = [repo(f"r{i:02d}") for i in range(65)]
        self.manifest = manifest_entries(*[(f"acme/r{i:02d}", "alpha") for i in range(65)])
        sizes = [len(b["repository_names"]) for b in self.plan()["batches"]]
        self.assertEqual(sizes, [30, 30, 5])

    def test_limit_defers_the_rest_and_changes_hash(self):
        full, limited = self.plan(), self.plan(limit=1)
        self.assertEqual(limited["counts"]["set"], 1)
        self.assertEqual(limited["counts"]["deferred"], 1)
        self.assertNotEqual(full["hash"], limited["hash"])
        self.assertEqual(sum(len(b["repository_names"]) for b in limited["batches"]), 1)

    def test_hash_is_stable_and_tracks_the_actionable_set(self):
        self.assertEqual(self.plan()["hash"], self.plan()["hash"])
        self.repos[1]["properties"] = {"program": "viz", "team": "alpha"}    # a-new is now correct
        self.assertNotEqual(self.plan()["hash"], bp.build_plan(
            manifest_entries(("acme/a-new", "alpha")), plan_inventory([repo("a-new")]), self.teams, self.settings)["hash"])

    def test_validate_canonicalises_case_and_checks_types(self):
        ok, errors = bp.validate({"team": ("team", "ALPHA"), "areas": ("areas", ["UI", "api"]),
                                  "flag": ("flag", True)}, SCHEMA)
        self.assertEqual(errors, [])
        self.assertEqual(ok, {"team": "alpha", "areas": ["ui", "api"], "flag": "true"})
        _, errors = bp.validate({"areas": ("areas", ["ui", "nope"]), "team": ("team", ["alpha", "beta"]),
                                 "ghost": ("ghost", "x")}, SCHEMA)
        self.assertEqual(len(errors), 3)
        self.assertIn("schema unavailable", bp.validate({"team": ("team", "a")}, {})[1][0])

    def test_summary_line(self):
        text = bp.summarize(self.plan())
        for fragment in ["2 repos to set in 2 batch(es)", "1 already correct", "1 differ (skipped)", "1 invalid",
                         "1 in conflicting teams", "1 not on GitHub", "1 outside scanned orgs", "Plan hash"]:
            self.assertIn(fragment, text)


class FakeWriter:
    def __init__(self, fail_orgs=()):
        self.calls, self.fail_orgs = [], fail_orgs

    def request_json(self, method, path, payload=None):
        self.calls.append((method, path, payload))
        if any(o in path for o in self.fail_orgs):
            raise GitHubError("HTTP 422")


class BackfillMainTests(unittest.TestCase):
    def setUp(self):
        self.out = tempfile.mkdtemp()
        patcher = mock.patch.dict(os.environ, {"OUT_DIR": self.out, "GITHUB_WRITE_TOKEN": "write-token"})
        patcher.start()
        self.addCleanup(patcher.stop)
        repos = [repo("a-new"), repo("b-new")]
        Path(self.out, "inventory.json").write_text(json.dumps(plan_inventory(repos)))
        Path(self.out, "manifest.json").write_text(json.dumps(
            manifest_entries(("acme/a-new", "alpha"), ("acme/b-new", "beta"))))
        self.cfg = Path(self.out, "teams.yml")
        self.cfg.write_text(CONFIG)
        self.args = ["--config", str(self.cfg)]

    def run_main(self, *extra, writer=None):
        writer = writer or FakeWriter()
        with mock.patch.object(bp, "GitHubClient", return_value=writer) as client_cls:
            code = bp.main(self.args + list(extra))
        return code, writer, client_cls

    def test_dry_run_writes_plan_and_never_calls_github(self):
        code, writer, client_cls = self.run_main()
        self.assertEqual(code, 0)
        self.assertEqual(writer.calls, [])
        client_cls.assert_not_called()
        for name in ["backfill_plan.json", "backfill_plan.csv", "backfill_plan_hash.txt", "backfill_summary.txt"]:
            self.assertTrue(Path(self.out, name).exists(), name)
        self.assertIn("acme/a-new,set", Path(self.out, "backfill_plan.csv").read_text())
        self.assertFalse(Path(self.out, "backfill_result.json").exists())

    def test_apply_with_matching_hash_patches_each_batch(self):
        self.run_main()
        approved = Path(self.out, "backfill_plan_hash.txt").read_text()
        code, writer, client_cls = self.run_main("--apply", "--expect-hash", approved)
        self.assertEqual(code, 0)
        client_cls.assert_called_once_with(token="write-token")          # write token only, never the read token
        self.assertEqual(len(writer.calls), 2)
        method, path, payload = writer.calls[0]
        self.assertEqual((method, path), ("PATCH", "/orgs/acme/properties/values"))
        self.assertEqual(set(payload), {"repository_names", "properties"})
        result = json.loads(Path(self.out, "backfill_result.json").read_text())
        self.assertEqual(result["applied"], 2)

    def test_apply_aborts_when_plan_changed_since_approval(self):
        with self.assertRaises(SystemExit) as ctx:
            self.run_main("--apply", "--expect-hash", "deadbeefdeadbeef")
        self.assertIn("Plan changed since approval", str(ctx.exception))

    def test_apply_requires_hash_or_yes_and_a_write_token(self):
        with self.assertRaises(SystemExit) as ctx:
            self.run_main("--apply")
        self.assertIn("--expect-hash", str(ctx.exception))
        self.assertEqual(self.run_main("--apply", "--yes")[0], 0)
        with mock.patch.dict(os.environ, {"GITHUB_WRITE_TOKEN": ""}):
            with self.assertRaises(SystemExit) as ctx:
                self.run_main("--apply", "--yes")
        self.assertIn("GITHUB_WRITE_TOKEN", str(ctx.exception))

    def test_failed_batch_is_recorded_and_exit_code_is_nonzero(self):
        code, writer, _ = self.run_main("--apply", "--yes", writer=FakeWriter(fail_orgs=["acme"]))
        self.assertEqual(code, 1)
        result = json.loads(Path(self.out, "backfill_result.json").read_text())
        self.assertEqual(result["applied"], 0)
        self.assertEqual(len(result["failed"]), 2)

    def test_refuses_without_properties_manifest_or_rules(self):
        Path(self.out, "manifest.json").write_text(json.dumps({"enabled": False}))
        with self.assertRaises(SystemExit) as ctx:
            self.run_main()
        self.assertIn("manifest", str(ctx.exception))
        self.cfg.write_text(CONFIG.replace("properties: {enabled: true}", "properties: {enabled: false}"))
        with self.assertRaises(SystemExit) as ctx:
            self.run_main()
        self.assertIn("settings.properties.enabled", str(ctx.exception))

    def test_nothing_to_apply_is_a_clean_noop(self):
        Path(self.out, "inventory.json").write_text(json.dumps(plan_inventory(
            [repo("a-new", {"program": "viz", "team": "alpha"}), repo("b-new", {"program": "viz", "team": "beta"})])))
        code, writer, client_cls = self.run_main("--apply", "--yes")
        self.assertEqual((code, writer.calls), (0, []))
        client_cls.assert_not_called()


if __name__ == "__main__":
    unittest.main()
