import unittest
from collections import Counter

import helpers
from tfscan.cli import collect_files
from tfscan.extract import RepoCtx, scan_repo
from tfscan.registry import ModuleRegistry, propose_entries


def scan(repo, registry=None, **ctx):
    files, _ = collect_files(helpers.REPOS / repo)
    return scan_repo(RepoCtx(f"acme/{repo}", link_ref="abc123", **ctx), files, registry or ModuleRegistry.load(helpers.REGISTRY_FILE))


class ExtractTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.res = scan("app-one", program="viz", team="platform")
        cls.rows = cls.res.rows
        cls.mod = {r["name"]: r for r in cls.rows if r["kind"] == "module"}

    def test_every_module_call_is_found_and_vendored_copy_is_not(self):
        self.assertEqual(set(self.mod), {"vpc", "rds_alerts", "bucket", "iam", "unpinned", "leaky", "thing", "dynamic", "inner", "rds_from_stack", "alerts"})
        self.assertNotIn("vendored_dupe", self.mod)  # .terraform/ is skipped

    def test_version_ref_and_pin_per_source_style(self):
        m = self.mod
        self.assertEqual((m["vpc"]["version"], m["vpc"]["pin_type"], m["vpc"]["source_type"]), ("5.1.0", "exact", "registry"))
        self.assertEqual((m["rds_alerts"]["version"], m["rds_alerts"]["ref"], m["rds_alerts"]["pin_type"]), ("v1.4.2", "v1.4.2", "tag"))
        self.assertEqual((m["bucket"]["ref"], m["bucket"]["pin_type"]), ("main", "branch-or-other"))
        self.assertEqual(m["iam"]["pin_type"], "sha")
        self.assertEqual((m["unpinned"]["ref"], m["unpinned"]["pin_type"]), ("", "unpinned"))
        self.assertEqual((m["thing"]["version"], m["thing"]["pin_type"]), ("", "local"))
        self.assertEqual((m["dynamic"]["source_type"], m["dynamic"]["ref"], m["dynamic"]["registered"]), ("dynamic", "v9.9.9", "n/a"))
        self.assertIn("cannot be resolved", m["dynamic"]["notes"])

    def test_same_module_in_different_dirs_has_one_identity(self):
        self.assertEqual(self.mod["thing"]["source"], self.mod["rds_from_stack"]["source"])
        self.assertEqual(self.mod["rds_alerts"]["source"], self.mod["alerts"]["source"])
        self.assertEqual((self.mod["rds_alerts"]["version"], self.mod["alerts"]["version"]), ("v1.4.2", "v1.3.0"))

    def test_registry_status(self):
        got = {n: r["registered"] for n, r in self.mod.items()}
        self.assertEqual({got[n] for n in ("vpc", "rds_alerts", "iam", "inner", "alerts")}, {"yes"})
        self.assertEqual({got[n] for n in ("bucket", "unpinned", "leaky", "thing", "rds_from_stack")}, {"no"})
        self.assertEqual(self.mod["iam"]["registry_id"], "aws-iam")

    def test_credentials_are_redacted_everywhere(self):
        self.assertNotIn("SUPERSECRET", repr(self.rows))
        self.assertIn("***@", self.mod["leaky"]["source_raw"])

    def test_links_and_context_columns(self):
        r = self.mod["vpc"]
        self.assertEqual((r["program"], r["team"], r["repo"]), ("viz", "platform", "acme/app-one"))
        self.assertEqual(r["repo_url"], "https://github.com/acme/app-one")
        self.assertEqual(r["file_url"], f"https://github.com/acme/app-one/blob/abc123/main.tf#L{r['line']}")

    def test_unparsed_ref_hits_are_reported_with_reason(self):
        refs = [r for r in self.rows if r["kind"] == "ref"]
        self.assertEqual(sorted(r["ref"] for r in refs), ["not-a-module", "v0.1.0"])
        by = {r["ref"]: r["notes"] for r in refs}
        self.assertIn("commented out", by["v0.1.0"])
        self.assertIn("not part of a parsed module source", by["not-a-module"])
        self.assertNotIn("commented out", by["not-a-module"])

    def test_providers_constraint_lock_and_gaps(self):
        prov = {(r["file"], r["name"]): r for r in self.rows if r["kind"] == "provider"}
        aws = prov[("main.tf", "aws")]
        self.assertEqual((aws["source"], aws["version"], aws["locked_version"], aws["pin_type"]), ("hashicorp/aws", "~> 5.0", "5.31.0", "range"))
        self.assertEqual((prov[("main.tf", "newrelic")]["source"], prov[("main.tf", "newrelic")]["locked_version"]), ("newrelic/newrelic", "3.27.1"))
        self.assertEqual(prov[("main.tf", "random")]["version"], "~> 3.5")  # shorthand form
        self.assertEqual(prov[("modules/thing/main.tf", "aws")]["locked_version"], "")  # no lock file in that dir
        self.assertIn("no required_providers", prov[("providers.tf", "null")]["notes"])
        self.assertNotIn(("providers.tf", "aws"), prov)  # aws is declared in main.tf, same directory
        self.assertNotIn(("providers.tf", "random"), prov)
        time_row = prov[(".terraform.lock.hcl", "time")]
        self.assertEqual(time_row["locked_version"], "0.9.1")
        self.assertIn("lock file only", time_row["notes"])

    def test_terraform_required_version(self):
        tf = [r for r in self.rows if r["kind"] == "terraform"]
        self.assertEqual([r["version"] for r in tf], [">= 1.5.0, < 2.0.0"])

    def test_broken_file_still_yields_its_ref(self):
        res = scan("broken")
        self.assertEqual([(r["kind"], r["ref"]) for r in res.rows], [("ref", "v7.7.7")])
        self.assertIn("file failed to parse", res.rows[0]["notes"])
        self.assertTrue(any("parse error" in p["problem"] for p in res.problems))

    def test_repo_without_terraform_is_a_problem_not_a_crash(self):
        res = scan("no-terraform")
        self.assertEqual(res.rows, [])
        self.assertEqual(res.problems[0]["problem"], "no .tf files found")

    def test_crlf_checkout_gives_same_modules(self):
        files, _ = collect_files(helpers.REPOS / "app-one")
        crlf = {p: t.replace("\n", "\r\n") for p, t in files.items()}
        res = scan_repo(RepoCtx("acme/app-one"), crlf, ModuleRegistry())
        self.assertEqual(Counter(r["kind"] for r in res.rows), Counter(r["kind"] for r in self.rows))

    def test_proposed_entries_cover_exactly_the_unregistered_modules(self):
        prop = propose_entries(self.rows)
        want = {r["source"] for r in self.rows if r["kind"] == "module" and r["registered"] == "no"}
        self.assertEqual({p["match"] for p in prop}, want)
        self.assertTrue(all(p["status"] == "needs_review" and p["seen_in"] == ["acme/app-one"] for p in prop))

    def test_registry_wildcards_ignore_and_track_local(self):
        reg = ModuleRegistry([{"id": "all", "match": "github.com/acme/terraform-modules//*"}], ignore=["terraform-aws-modules/*"], track_local=False)
        res = scan("app-one", reg)
        got = {r["name"]: r["registered"] for r in res.rows if r["kind"] == "module"}
        self.assertEqual((got["bucket"], got["vpc"], got["thing"], got["dynamic"]), ("yes", "ignored", "ignored", "n/a"))


if __name__ == "__main__":
    unittest.main()
