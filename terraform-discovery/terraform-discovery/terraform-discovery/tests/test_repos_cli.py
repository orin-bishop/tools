import csv
import io
import json
import os
import shutil
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path

import helpers
from tfscan import cli
from tfscan.fetch import fetch_repo
from tfscan.github import ApiError, GitHubAPI
from tfscan.repos import RepoRef, list_org_repos, load_manifest_repo, parse_manifest, parse_repo
from tfscan.report import _cell, summarize


def names(repos):
    return [r.full_name for r in repos]


class ManifestTests(unittest.TestCase):
    def test_repo_string_forms(self):
        for s in ["acme/r", "https://github.com/acme/r", "https://github.com/acme/r.git", "git@github.com:acme/r.git",
                  "ssh://git@github.com/acme/r.git", "https://tok:en@github.com/acme/r.git"]:
            self.assertEqual(parse_repo(s), "acme/r", s)
        self.assertEqual(parse_repo("r", "acme"), "acme/r")
        self.assertIsNone(parse_repo("r"))

    def test_layouts(self):
        flat = parse_manifest('["acme/a", "acme/b"]')
        self.assertEqual(names(flat), ["acme/a", "acme/b"])
        objs = parse_manifest('[{"full_name": "acme/a", "program": "viz", "team": "t1"}, {"repo": "acme/b"}]')
        self.assertEqual((objs[0].program, objs[0].team), ("viz", "t1"))
        team_map = parse_manifest('{"t1": ["acme/a"], "t2": {"repos": ["acme/b"], "program": "pet"}}')
        self.assertEqual([(r.full_name, r.team, r.program) for r in team_map], [("acme/a", "t1", ""), ("acme/b", "t2", "pet")])
        nested = parse_manifest('{"teams": {"t1": {"name": "Team One", "repos": ["acme/a"]}}}')
        self.assertEqual([(r.full_name, r.team) for r in nested], [("acme/a", "t1")])  # "name" of a team is not a repo
        bare = parse_manifest('{"t1": [{"name": "a"}]}', default_org="acme")
        self.assertEqual(names(bare), ["acme/a"])
        yml = parse_manifest("t1:\n  - acme/a\n", ".yml")
        self.assertEqual(names(yml), ["acme/a"])

    def test_duplicates_merge_teams_and_empty_manifest_fails_loudly(self):
        dup = parse_manifest('{"t1": ["acme/a"], "t2": ["ACME/a"]}')
        self.assertEqual((names(dup), dup[0].team), (["acme/a"], "t1;t2"))
        with self.assertRaises(ValueError) as cm:
            parse_manifest('{"stuff": {"x": 1}}')
        self.assertIn("zero repos", str(cm.exception))


class GitHubTests(unittest.TestCase):
    def test_org_listing_paginates_skips_archived_and_filters_by_program(self):
        with helpers.MockGitHub() as gh:
            api = GitHubAPI(gh.url, "tok123")
            self.assertEqual(names(list_org_repos(api, "acme")), ["acme/app-one", "acme/broken"])
            self.assertEqual(names(list_org_repos(api, "acme", include_archived=True)), ["acme/app-one", "acme/broken", "acme/archived-one"])
            viz = list_org_repos(api, "acme", program="VIZ")
            self.assertEqual([(r.full_name, r.program) for r in viz], [("acme/app-one", "VIZ")])
            self.assertTrue(all(r["auth"] == "Bearer tok123" for r in gh.requests))

    def test_manifest_repo(self):
        with helpers.MockGitHub() as gh:
            repos = load_manifest_repo(GitHubAPI(gh.url, "t"), "acme/manifest", "repos.json", None)
            self.assertEqual(names(repos), ["acme/app-one"])

    def test_token_is_never_sent_to_another_host(self):
        with helpers.MockGitHub() as gh:
            with self.assertRaises(ApiError) as cm:
                list(GitHubAPI(gh.url, "tok123").paginate("/orgs/evil/repos"))
            self.assertIn("different host", str(cm.exception))

    def test_api_errors_do_not_include_the_token(self):
        with helpers.MockGitHub() as gh:
            with self.assertRaises(ApiError) as cm:
                GitHubAPI(gh.url, "tok123").get_json("/nope")
            self.assertEqual(cm.exception.status, 404)
            self.assertNotIn("tok123", str(cm.exception))

    def test_non_http_api_url_is_refused(self):
        with self.assertRaises(ValueError):
            GitHubAPI("file:///etc/passwd")


class ReportBitsTests(unittest.TestCase):
    def test_csv_cells_cannot_become_formulas(self):
        self.assertEqual(_cell("= 1.2.3"), "'= 1.2.3")
        self.assertEqual(_cell("+cmd"), "'+cmd")
        self.assertEqual(_cell("~> 5.0"), "~> 5.0")

    def test_drift_is_visible_in_summaries(self):
        def row(repo, v, lock=""):
            return {"kind": "module", "source": "github.com/a/m//x", "source_type": "git", "repo": repo, "version": v, "pin_type": "tag", "registered": "yes", "registry_id": "x"}

        s = summarize([row("a/1", "v1"), row("a/2", "v1"), row("a/3", "v2")])
        self.assertEqual((s["modules"][0]["call_sites"], s["modules"][0]["repos"], s["modules"][0]["distinct_versions"]), (3, 3, 2))
        self.assertEqual(s["modules"][0]["versions_in_use"], "v1 (2), v2 (1)")


class EndToEndTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = Path(tempfile.mkdtemp())
        cls.remotes = helpers.make_remotes(cls.tmp)
        cls.template = f"file://{cls.remotes}/{{repo}}.git"

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def run_cli(self, *args, out="out", **env):
        out_dir = self.tmp / out
        argv = ["run", "--repos-file", str(helpers.FIXTURES / "repos.json"), "--default-org", "acme", "--clone-url-template", self.template,
                "--checkout-dir", str(self.tmp / f"co-{out}"), "--out", str(out_dir), "--registry", str(helpers.REGISTRY_FILE), *args]
        stdout, stderr = io.StringIO(), io.StringIO()
        old = {k: os.environ.get(k) for k in env}
        os.environ.update(env)
        try:
            with redirect_stdout(stdout), redirect_stderr(stderr):
                code = cli.main(argv)
        finally:
            for k, v in old.items():
                os.environ.pop(k, None) if v is None else os.environ.__setitem__(k, v)
        return code, stdout.getvalue(), stderr.getvalue(), out_dir

    def read_csv(self, path):
        with open(path, newline="", encoding="utf-8") as fh:
            return list(csv.DictReader(fh))

    def test_full_run(self):
        code, out, err, d = self.run_cli()
        self.assertEqual(code, 0, err)
        self.assertIn("fetched 4/5 repos", out)
        self.assertIn("does-not-exist", err)
        stats = json.loads((d / "terraform_inventory.json").read_text())["stats"]
        self.assertEqual((stats["repos scanned"], stats["repos with Terraform"], stats["module calls"], stats["fetch failures"], stats["parse errors"]), (4, 3, 12, 1, 1))
        mods = self.read_csv(d / "modules.csv")
        self.assertEqual(len(mods), 12)
        self.assertNotIn("vendored_dupe", {m["name"] for m in mods})
        vpc = next(m for m in mods if m["name"] == "vpc")
        self.assertEqual((vpc["program"], vpc["team"], vpc["repo"]), ("viz", "platform-team", "acme/app-one"))
        sha = next(r for r in json.loads((self.tmp / "co-out" / "_fetch.json").read_text()) if r["full_name"] == "acme/app-one")["sha"]
        self.assertIn(f"/blob/{sha}/main.tf#L", vpc["file_url"])  # permalink to the scanned commit
        text = "".join(p.read_text() for p in d.iterdir() if p.is_file())
        self.assertNotIn("SUPERSECRET", text)
        html = (d / "report.html").read_text()
        self.assertIn("Modules not on the module list", html)
        self.assertIn('href="https://github.com/acme/app-one/blob/', html)
        self.assertEqual({p.name for p in d.iterdir()} >= {"report.html", "terraform_inventory.csv", "modules_unregistered.yml", "summary.env"}, True)

    def test_only_terraform_files_were_fetched(self):
        self.run_cli(out="sparse")
        root = self.tmp / "co-sparse" / "acme" / "app-one"
        files = {p.name for p in root.rglob("*") if p.is_file() and ".git" not in p.relative_to(root).parts}
        self.assertNotIn("notes.bin", files)
        self.assertIn("main.tf", files)

    def test_program_filter_and_limit(self):
        code, out, _, d = self.run_cli("--program", "viz", out="viz")
        self.assertEqual(code, 0)
        self.assertIn("2 of 5 manifest repos carry that program", out)
        self.assertEqual({r["repo"] for r in self.read_csv(d / "modules.csv")}, {"acme/app-one", "acme/terraform-modules"})
        code, out, _, _ = self.run_cli("--limit", "1", out="limit")
        self.assertIn("1 repos to scan", out)

    def test_fail_on_unregistered_gate(self):
        code, _, err, _ = self.run_cli("--fail-on-unregistered", out="gate")
        self.assertEqual(code, 3)
        self.assertIn("not on the module list", err)

    def test_env_vars_drive_the_cli_like_harness_does(self):
        code, out, _, _ = self.run_cli(out="env", PROGRAM="pet")
        self.assertEqual(code, 0)
        self.assertIn("program filter 'pet'", out)

    def test_all_fetches_failing_is_an_error_exit(self):
        code, _, err, _ = self.run_cli("--clone-url-template", "file:///nonexistent/{repo}.git", out="allfail")
        self.assertEqual(code, 1)
        self.assertIn("nothing could be fetched", err)

    def test_no_repo_source_is_a_clear_error(self):
        stderr = io.StringIO()
        with redirect_stderr(stderr):
            code = cli.main(["run", "--out", str(self.tmp / "x")])
        self.assertEqual(code, 2)
        self.assertIn("No repos to scan", stderr.getvalue())

    def test_fetch_error_never_contains_the_token(self):
        res = fetch_repo(RepoRef("acme/nope"), self.tmp / "tok" / "r", "SECRETTOKEN", "https://github.com", "file:///nonexistent/{repo}.git")
        self.assertEqual(res["status"], "failed")
        self.assertNotIn("SECRETTOKEN", json.dumps(res))

    def test_symlinks_in_a_checkout_are_not_followed(self):
        root = self.tmp / "symtest"
        root.mkdir()
        (root / "ok.tf").write_text('module "a" { source = "./a" }\n')
        secret = self.tmp / "outside.tf"
        secret.write_text('module "leak" { source = "./leak" }\n')
        os.symlink(secret, root / "evil.tf")
        files, skipped = cli.collect_files(root)
        self.assertEqual(list(files), ["ok.tf"])
        self.assertTrue(any("symlink" in s for s in skipped))


if __name__ == "__main__":
    unittest.main()
