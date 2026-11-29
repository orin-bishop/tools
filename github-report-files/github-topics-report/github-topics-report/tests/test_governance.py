import csv
import io
import json
import os
import subprocess
import tempfile
import unittest
import xml.etree.ElementTree as ET
from datetime import datetime, timezone
from pathlib import Path
from unittest import mock

import helpers
import backfill_properties as bp
import classify
import history
import render
from reportlib import _merge_settings, governance_tier

ROOT = Path(__file__).resolve().parent.parent
NS_WRAP = '<root xmlns:ac="http://atlassian.com/ac" xmlns:ri="http://atlassian.com/ri">{}</root>'
NOW = helpers.NOW   # 2026-09-29

GOV_CONFIG = """
settings:
  orgs: [acme]
  lookback_months: 6
  governance: {policy_start: 2026-07-01, grace_days: 14}
teams:
  pet:
    topic: pet
    github_team: acme/pet
    members: [alice, bob]
    repos: [acme/pet-api, acme/pet-legacy, acme/gone-repo]
    exclude: [acme/pet-excluded]
  viz:
    topic: viz
    repos: [acme/viz-dash]
"""


def results_with_governance():
    settings, teams = helpers.write_config(GOV_CONFIG)
    inv = helpers.sample_inventory()
    inv["repos"].append(helpers.make_repo("pet-fresh", created="2026-09-25T00:00:00Z"))
    return classify.build_results(settings, teams, inv, helpers.sample_enrichment(), NOW)


class TierTests(unittest.TestCase):
    def tier(self, created, **gov):
        return governance_tier(created, _merge_settings({"governance": gov}), NOW)

    def test_with_policy_start(self):
        gov = {"policy_start": "2026-07-01", "grace_days": 14}
        self.assertEqual(self.tier("2026-09-25T00:00:00Z", **gov), "new")
        self.assertEqual(self.tier("2026-09-15T12:00:00Z", **gov), "new")        # exactly 14 days, still in grace
        self.assertEqual(self.tier("2026-09-14T00:00:00Z", **gov), "overdue")
        self.assertEqual(self.tier("2026-06-30T23:59:59Z", **gov), "backlog")    # before the policy existed
        self.assertEqual(self.tier(None, **gov), "backlog")

    def test_without_policy_start_old_repos_are_backlog_not_overdue(self):
        self.assertEqual(self.tier("2026-09-25T00:00:00Z"), "new")
        self.assertEqual(self.tier("2026-01-01T00:00:00Z"), "backlog")

    def test_yaml_date_object_is_accepted(self):
        import datetime as dt
        self.assertEqual(self.tier("2026-05-01T00:00:00Z", policy_start=dt.date(2026, 7, 1), grace_days=14), "backlog")


class ClassifyGovernanceTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.res = results_with_governance()
        cls.pet = cls.res["teams"]["pet"]
        cls.cands = {c["full_name"]: c for c in cls.pet["candidates"]}

    def test_tiers_on_candidates_and_registry_rows(self):
        self.assertEqual(self.cands["acme/pet-fresh"]["tier"], "new")
        self.assertEqual(self.cands["acme/new-thing"]["tier"], "overdue")        # created 2026-08-01, past 14 days
        self.assertEqual(self.cands["acme/pet-tools"]["tier"], "backlog")        # created 2024
        self.assertEqual(self.pet["missing_topic"][0]["tier"], "backlog")

    def test_likely_owners_are_top_non_bot_committers(self):
        owners = self.cands["acme/new-thing"]["owners"]
        self.assertEqual([o["login"] for o in owners], ["alice", "carol"])
        self.assertEqual(owners[0]["share"], 0.5)
        self.assertEqual(self.cands["acme/pet-tools"]["owners"], [])             # not enriched
        enrich = {"sampled": 10, "authors": {"": 5, "dependabot[bot]": 3, "zed": 2}}
        self.assertEqual(classify.top_authors(enrich), [{"login": "zed", "share": 0.2}])
        self.assertEqual(classify.top_authors(None), [])

    def test_governance_summary_counts_unique_repos_by_tier(self):
        gov = self.res["governance"]
        self.assertEqual(gov["unlabelled"], {"new": 1, "overdue": 1, "backlog": 5})
        self.assertEqual(gov["unlabelled_total"], 7)
        self.assertEqual((gov["policy_start"], gov["grace_days"]), ("2026-07-01", 14))

    def test_team_and_overall_coverage(self):
        pet = self.pet["coverage"]
        self.assertEqual((pet["known"], pet["labelled"], pet["likely_unlabelled"]), (3, 2, 6))
        self.assertEqual((pet["pct_known"], pet["pct_estimated"]), (66.7, 22.2))
        viz = self.res["teams"]["viz"]["coverage"]
        self.assertEqual((viz["known"], viz["labelled"], viz["pct_known"]), (1, 1, 100.0))
        overall = self.res["coverage"]
        self.assertEqual((overall["known"], overall["labelled"], overall["likely_unlabelled"]), (4, 3, 6))
        self.assertEqual((overall["pct_known"], overall["pct_estimated"]), (75.0, 30.0))

    def test_overlapping_teams_are_not_double_counted(self):
        settings, teams = helpers.write_config("""
settings: {orgs: [acme]}
teams:
  a: {topic: ta, repos: [acme/shared]}
  b: {topic: tb, repos: [acme/shared]}
""")
        inv = {"repos": [helpers.make_repo("shared", ["ta"])], "teams": {}}     # labelled for a, not for b
        res = classify.build_results(settings, teams, inv, {"repos": {}}, NOW)
        self.assertEqual((res["coverage"]["known"], res["coverage"]["labelled"]), (1, 0))   # not fully labelled
        self.assertEqual(res["coverage"]["pct_known"], 0.0)

    def test_empty_scope_has_no_percentage(self):
        settings, teams = helpers.write_config("settings: {orgs: [acme]}\nteams:\n  a: {topic: ta}\n")
        res = classify.build_results(settings, teams, {"repos": [], "teams": {}}, {"repos": {}}, NOW)
        self.assertIsNone(res["coverage"]["pct_known"])
        self.assertIsNone(res["coverage"]["pct_estimated"])

    def test_candidates_csv_has_tier_and_owners(self):
        out = tempfile.mkdtemp()
        with mock.patch.dict(os.environ, {"OUT_DIR": out}):
            classify.write_outputs(self.res)
        rows = {r["repo"]: r for r in csv.DictReader(io.StringIO(Path(out, "candidates.csv").read_text()))}
        self.assertEqual(rows["acme/new-thing"]["tier"], "overdue")
        self.assertEqual(rows["acme/new-thing"]["likely_owners"], "alice carol")


class HistoryTests(unittest.TestCase):
    def point(self, date, labelled=3, known=4):
        return {"date": date, "generated_at": f"{date}T00:00:00Z",
                "overall": {"known": known, "labelled": labelled, "likely_unlabelled": 1,
                            "pct_known": round(100 * labelled / known, 1), "pct_estimated": 50.0},
                "tiers": {"new": 1, "overdue": 0, "backlog": 2}, "teams": {}}

    def test_make_point_from_results(self):
        point = history.make_point(results_with_governance())
        self.assertEqual(point["date"], "2026-09-29")
        self.assertEqual(point["overall"]["labelled"], 3)
        self.assertEqual(point["tiers"], {"new": 1, "overdue": 1, "backlog": 5})
        self.assertEqual(set(point["teams"]), {"pet", "viz"})
        self.assertEqual(point["teams"]["pet"]["pct_known"], 66.7)

    def test_update_replaces_same_day_sorts_and_caps(self):
        h = history.update_history(None, self.point("2026-09-01"))
        h = history.update_history(h, self.point("2026-09-15"))
        h = history.update_history(h, self.point("2026-09-08"))
        self.assertEqual([p["date"] for p in h["points"]], ["2026-09-01", "2026-09-08", "2026-09-15"])
        h = history.update_history(h, self.point("2026-09-15", labelled=4))
        self.assertEqual(len(h["points"]), 3)
        self.assertEqual(h["points"][-1]["overall"]["labelled"], 4)
        capped = history.update_history(h, self.point("2026-09-22"), keep=2)
        self.assertEqual([p["date"] for p in capped["points"]], ["2026-09-15", "2026-09-22"])

    def test_load_previous_tolerates_missing_and_corrupt_files(self):
        tmp = Path(tempfile.mkdtemp())
        self.assertIsNone(history.load_previous(None))
        self.assertIsNone(history.load_previous(str(tmp / "nope.json")))
        (tmp / "bad.json").write_text("{not json")
        self.assertIsNone(history.load_previous(str(tmp / "bad.json")))
        (tmp / "wrong.json").write_text('{"points": "x"}')
        self.assertIsNone(history.load_previous(str(tmp / "wrong.json")))

    def test_main_appends_to_previous(self):
        out = tempfile.mkdtemp()
        prev = Path(out, "prev.json")
        prev.write_text(json.dumps({"points": [self.point("2026-09-01"), self.point("2026-09-08")]}))
        Path(out, "results.json").write_text(json.dumps(results_with_governance()))
        with mock.patch.dict(os.environ, {"OUT_DIR": out, "HISTORY_IN": str(prev)}):
            self.assertEqual(history.main(), 0)
        dates = [p["date"] for p in json.loads(Path(out, "history.json").read_text())["points"]]
        self.assertEqual(dates, ["2026-09-01", "2026-09-08", "2026-09-29"])


class RenderGovernanceTests(unittest.TestCase):
    def history(self, n=3):
        pts = [{"date": f"2026-09-{d:02d}", "generated_at": "x",
                "overall": {"known": 10, "labelled": 5 + i, "likely_unlabelled": 2, "pct_known": 50.0 + 10 * i,
                            "pct_estimated": 40.0 + 10 * i},
                "tiers": {"new": 2 - i, "overdue": 1, "backlog": 4}, "teams": {}} for i, d in enumerate((8, 15, 22)[:n])]
        return {"points": pts}

    def test_confluence_section_with_trend(self):
        page = render.confluence_page(results_with_governance(), "yaml", "T", self.history())
        ET.fromstring(NS_WRAP.format(page))
        for text in ["Governance &amp; coverage", "75.0%", "30.0%", "<strong>1</strong> new", "<strong>1</strong> overdue",
                     "5 backlog", "created on or after 2026-07-01", "within 14 days", "Trend", "(+1)", "<th>Age tier</th>",
                     "<th>Likely owners</th>", "alice (50%), carol (33%)"]:
            self.assertIn(text, page)

    def test_overdue_list_names_repo_team_and_likely_owners(self):
        res = results_with_governance()
        rows = render.overdue_list(res)
        self.assertEqual([r["full_name"] for r in rows], ["acme/new-thing"])
        self.assertEqual([o["login"] for o in rows[0]["owners"]], ["alice", "carol"])
        page = render.confluence_page(res, "yaml", "T")
        ET.fromstring(NS_WRAP.format(page))
        self.assertIn("<h3>Overdue (1)</h3>", page)
        body = render.email_body(res, "R", 10)
        ET.fromstring(body)
        self.assertIn("Overdue (1): please label", body)

    def test_registry_repos_missing_a_label_can_be_overdue_and_list_is_capped_in_email(self):
        res = results_with_governance()
        res["teams"]["pet"]["missing_topic"][0]["tier"] = "overdue"
        rows = render.overdue_list(res)
        self.assertEqual([r["why"] for r in rows][:1], ["in the registry but not labelled"])
        res["governance"]["unlabelled"]["overdue"] = 12
        res["teams"]["pet"]["missing_topic"] = [
            {**res["teams"]["pet"]["missing_topic"][0], "full_name": f"acme/x{i}", "created_at": f"2026-08-{i + 1:02d}T00:00:00Z"}
            for i in range(12)]
        body = render.email_body(res, "R", 5)
        self.assertIn("more in the full report", body)
        self.assertEqual(render.overdue_list(res)[0]["full_name"], "acme/x0")      # oldest first

    def test_overdue_tier_is_emphasised(self):
        page = render.confluence_page(results_with_governance(), "yaml", "T")
        self.assertIn("<strong>overdue</strong>", page)

    def test_trend_needs_two_points(self):
        res = results_with_governance()
        self.assertIn("Trend starts with the next run", render.confluence_page(res, "y", "T", self.history(1)))
        self.assertNotIn("Trend", render.confluence_page(res, "y", "T", None))

    def test_email_has_governance_and_short_trend(self):
        body = render.email_body(results_with_governance(), "Report", 10, self.history(3))
        ET.fromstring(body)
        self.assertIn("Governance &amp; coverage", body)
        self.assertIn("Trend", body)

    def test_policy_text_without_start_date(self):
        res = results_with_governance()
        res["governance"]["policy_start"] = None
        self.assertIn("No policy start date is set", render.confluence_page(res, "y", "T"))


class CandidateBackfillTests(unittest.TestCase):
    CONFIG = """
settings: {orgs: [acme], properties: {enabled: true}}
teams:
  alpha: {use_topic: false, property: {program: viz, team: alpha}, name_patterns: ['^alpha-']}
  beta:  {use_topic: false, property: {program: viz, team: beta},  name_patterns: ['^(alpha|beta)-']}
  plain: {topic: plain, name_patterns: ['^alpha-']}
"""
    SCHEMA = {
        "program": {"name": "program", "value_type": "single_select", "required": False, "allowed_values": ["viz"]},
        "team": {"name": "team", "value_type": "single_select", "required": False, "allowed_values": ["alpha", "beta"]},
    }

    def setUp(self):
        self.settings, self.teams = helpers.write_config(self.CONFIG)
        self.inv = {"repos": [], "properties": {"schema": {"acme": self.SCHEMA}, "warnings": [], "error": None}}
        for name in ("alpha-new", "beta-new", "alpha-both", "manifest-only"):
            r = helpers.make_repo(name)
            r["properties"] = {}
            self.inv["repos"].append(r)
        cand = lambda name, bucket, score: {"full_name": f"acme/{name}", "bucket": bucket, "score": score,
                                            "reasons": ["repo name matches team pattern"]}
        self.results = {"teams": {
            "alpha": {"candidates": [cand("alpha-new", "high", 9), cand("alpha-both", "medium", 5),
                                     cand("alpha-low", "low", 2)]},
            "beta": {"candidates": [cand("beta-new", "medium", 5), cand("alpha-both", "medium", 5)]},
            "plain": {"candidates": [cand("alpha-new", "high", 9)]},          # no property rule -> ignored
        }}
        self.manifest = {"entries": [{"full_name": "acme/manifest-only", "team": "alpha", "topics": None}]}

    def plan(self, minimum="high", **kw):
        candidates = bp.candidate_entries(self.results, self.teams, minimum)
        return bp.build_plan(self.manifest, self.inv, self.teams, self.settings, candidates=candidates, **kw)

    def test_candidate_entries_filter_by_confidence_and_property_rule(self):
        self.assertEqual(sorted(bp.candidate_entries(self.results, self.teams, "high")), ["acme/alpha-new"])
        medium = bp.candidate_entries(self.results, self.teams, "medium")
        self.assertEqual(sorted(medium), ["acme/alpha-both", "acme/alpha-new", "acme/beta-new"])
        self.assertEqual(bp.candidate_entries(self.results, self.teams, "none"), {})
        self.assertEqual([t for t, _ in medium["acme/alpha-new"]], ["alpha"])    # 'plain' has no property rule
        self.assertIn("candidate (high, score 9)", medium["acme/alpha-new"][0][1])

    def test_high_only_proposes_the_high_repo_with_evidence(self):
        plan = self.plan("high")
        items = {i["full_name"]: i for i in plan["items"]}
        self.assertEqual(items["acme/alpha-new"]["status"], "set")
        self.assertEqual(items["acme/alpha-new"]["source"], "candidate")
        self.assertEqual(items["acme/alpha-new"]["set"], {"program": "viz", "team": "alpha"})
        self.assertIn("repo name matches team pattern", items["acme/alpha-new"]["evidence"])
        self.assertEqual(items["acme/manifest-only"]["source"], "manifest")
        self.assertNotIn("acme/beta-new", items)
        self.assertIn("1 proposed from likely-member candidates", bp.summarize(plan))

    def test_repo_that_looks_like_two_teams_is_a_conflict_not_a_guess(self):
        items = {i["full_name"]: i for i in self.plan("medium")["items"]}
        self.assertEqual(items["acme/alpha-both"]["status"], "conflict")
        self.assertIn("team:", items["acme/alpha-both"]["reason"])
        self.assertEqual(items["acme/beta-new"]["set"], {"program": "viz", "team": "beta"})

    def test_default_none_leaves_the_manifest_plan_unchanged_and_hashes_differ(self):
        base = bp.build_plan(self.manifest, self.inv, self.teams, self.settings)
        self.assertEqual([i["full_name"] for i in base["items"]], ["acme/manifest-only"])
        self.assertNotEqual(base["hash"], self.plan("high")["hash"])
        self.assertEqual(base["counts"].get("no_rule", 0), 0)

    def test_candidate_only_repos_do_not_inflate_no_rule(self):
        self.assertEqual(self.plan("medium")["counts"].get("no_rule", 0), 0)

    def test_candidates_still_respect_existing_values(self):
        self.inv["repos"][0]["properties"] = {"program": "viz", "team": "beta"}      # alpha-new already labelled beta
        item = next(i for i in self.plan("high")["items"] if i["full_name"] == "acme/alpha-new")
        self.assertEqual(item["status"], "differs")

    def test_cli_requires_results_json(self):
        out = tempfile.mkdtemp()
        cfg = Path(out, "teams.yml")
        cfg.write_text(self.CONFIG)
        Path(out, "inventory.json").write_text(json.dumps(self.inv))
        Path(out, "manifest.json").write_text(json.dumps({**self.manifest, "enabled": True}))
        with mock.patch.dict(os.environ, {"OUT_DIR": out}):
            with self.assertRaises(SystemExit) as ctx:
                bp.main(["--config", str(cfg), "--include-candidates", "high"])
            self.assertIn("results.json", str(ctx.exception))
            Path(out, "results.json").write_text(json.dumps(self.results))
            self.assertEqual(bp.main(["--config", str(cfg), "--include-candidates", "high"]), 0)
        plan = json.loads(Path(out, "backfill_plan.json").read_text())
        self.assertEqual(plan["counts"]["set"], 2)
        self.assertIn("candidate", Path(out, "backfill_plan.csv").read_text())


@unittest.skipUnless(subprocess.run(["git", "--version"], capture_output=True).returncode == 0, "git not installed")
class StateBranchTests(unittest.TestCase):
    SCRIPT = str(ROOT / "scripts" / "state_branch.sh")

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        subprocess.run(["git", "init", "-q", "--bare", str(self.tmp / "remote.git")], check=True)
        subprocess.run(["git", "init", "-q", "-b", "main", str(self.tmp / "work")], check=True)
        subprocess.run(["git", "-C", str(self.tmp / "work"), "remote", "add", "origin", str(self.tmp / "remote.git")],
                       check=True)

    def run_script(self, *args, **env):
        return subprocess.run(["bash", self.SCRIPT, *args], cwd=self.tmp / "work", capture_output=True, text=True,
                              env={**os.environ, **env}, timeout=60)

    def test_pull_before_any_state_exists_is_a_clean_noop(self):
        proc = self.run_script("pull", "history.json", str(self.tmp / "prev.json"))
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertFalse((self.tmp / "prev.json").exists())
        self.assertIn("no 'report-state' branch yet", proc.stdout)

    def test_push_then_pull_roundtrip_and_unchanged_push(self):
        src = self.tmp / "h.json"
        src.write_text('{"points": [1]}')
        self.assertIn("pushed", self.run_script("push", "history.json", str(src)).stdout)
        self.assertIn("unchanged", self.run_script("push", "history.json", str(src)).stdout)
        src.write_text('{"points": [1, 2]}')
        self.assertIn("pushed", self.run_script("push", "history.json", str(src)).stdout)
        dest = self.tmp / "nested" / "prev.json"
        self.assertEqual(self.run_script("pull", "history.json", str(dest)).returncode, 0)
        self.assertEqual(dest.read_text(), '{"points": [1, 2]}')
        heads = subprocess.run(["git", "ls-remote", "--heads", str(self.tmp / "remote.git")],
                               capture_output=True, text=True).stdout
        self.assertEqual([line.split("\t")[1] for line in heads.splitlines()], ["refs/heads/report-state"])

    def test_unreachable_remote_is_an_error_not_a_silent_reset(self):
        proc = self.run_script("pull", "history.json", str(self.tmp / "x.json"),
                               GIT_PUSH_URL=str(self.tmp / "missing.git"))
        self.assertNotEqual(proc.returncode, 0)
        self.assertIn("cannot reach the remote", proc.stderr)

    def test_usage_error(self):
        self.assertEqual(self.run_script("bogus", "a", "b").returncode, 2)
        self.assertEqual(self.run_script("pull").returncode, 2)


if __name__ == "__main__":
    unittest.main()
