"""Command line: resolve repos -> fetch Terraform files -> scan -> write the report.

Every option can also come from an environment variable (shown in --help), which is how Harness drives it.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

from . import __version__
from .extract import RepoCtx, scan_repo
from .fetch import META_NAME, fetch_all
from .github import ApiError, GitHubAPI
from .registry import ModuleRegistry
from .repos import RepoRef, list_org_repos, load_manifest_file, load_manifest_repo
from .report import write_outputs

SKIP_DIRS = {".git", ".terraform", ".terragrunt-cache", "node_modules"}
MAX_FILE_BYTES = 2_000_000
PROJECT_ROOT = Path(__file__).resolve().parent.parent


def _env(name: str, default: str = "") -> str:
    return os.environ.get(name, default)


def _truthy(v: str) -> bool:
    return str(v).strip().lower() in ("1", "true", "yes", "on")


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="tf_discovery", description="Inventory Terraform module sources/refs and provider versions across repos.")
    p.add_argument("command", choices=["run", "repos", "fetch", "scan"], help="run = repos+fetch+scan; or one stage on its own")
    p.add_argument("--version", action="version", version=__version__)
    g = p.add_argument_group("which repos (a manifest wins over an org listing)")
    g.add_argument("--repos-file", default=_env("REPOS_FILE"), help="[REPOS_FILE] local manifest (json/yaml) of repos")
    g.add_argument("--manifest-repo", default=_env("MANIFEST_REPO"), help="[MANIFEST_REPO] org/repo holding the manifest")
    g.add_argument("--manifest-path", default=_env("MANIFEST_PATH", "repos.json"), help="[MANIFEST_PATH] path inside that repo")
    g.add_argument("--manifest-ref", default=_env("MANIFEST_REF"), help="[MANIFEST_REF] branch/tag of the manifest repo")
    g.add_argument("--org", default=_env("GH_ORGS"), help="[GH_ORGS] comma-separated org(s); used when no manifest is given")
    g.add_argument("--default-org", default=_env("DEFAULT_ORG"), help="[DEFAULT_ORG] org for bare repo names in a manifest")
    g.add_argument("--program", default=_env("PROGRAM"), help="[PROGRAM] only this program (blank = all programs)")
    g.add_argument("--program-property", default=_env("PROGRAM_PROPERTY", "program"), help="[PROGRAM_PROPERTY] org custom property holding the program")
    g.add_argument("--include-archived", action="store_true", default=_truthy(_env("INCLUDE_ARCHIVED")), help="[INCLUDE_ARCHIVED] org listing: keep archived repos")
    g.add_argument("--limit", type=int, default=int(_env("LIMIT", "0") or 0), help="[LIMIT] only the first N repos (0 = all); use for a trial run")
    h = p.add_argument_group("GitHub")
    h.add_argument("--token-env", default="GITHUB_TOKEN", help="name of the env var holding the token (read-only repo access is enough)")
    h.add_argument("--api-url", default=_env("GITHUB_API_URL", "https://api.github.com"), help="[GITHUB_API_URL]")
    h.add_argument("--web-url", default=_env("GITHUB_WEB_URL", "https://github.com"), help="[GITHUB_WEB_URL] used for clone and report links")
    h.add_argument("--clone-url-template", default=_env("CLONE_URL_TEMPLATE"), help="[CLONE_URL_TEMPLATE] e.g. https://git.example.com/{full_name}.git")
    h.add_argument("--max-workers", type=int, default=int(_env("MAX_WORKERS", "4") or 4), help="[MAX_WORKERS] parallel clones")
    o = p.add_argument_group("files")
    o.add_argument("--checkout-dir", default=_env("CHECKOUT_DIR", "checkouts"))
    o.add_argument("--out", default=_env("OUT_DIR", "out"))
    o.add_argument("--registry", default=_env("MODULE_LIST", str(PROJECT_ROOT / "config" / "modules.yml")), help="[MODULE_LIST] the known-modules file")
    o.add_argument("--fail-on-unregistered", action="store_true", default=_truthy(_env("FAIL_ON_UNREGISTERED")),
                   help="[FAIL_ON_UNREGISTERED] exit 3 if any module is not on the list (default: report only)")
    return p


def resolve_repos(a: argparse.Namespace, token: str) -> list[RepoRef]:
    orgs = [o.strip() for o in a.org.split(",") if o.strip()]
    default_org = a.default_org or (orgs[0] if orgs else "")
    api = GitHubAPI(a.api_url, token)
    if a.repos_file:
        repos = load_manifest_file(a.repos_file, default_org)
    elif a.manifest_repo:
        repos = load_manifest_repo(api, a.manifest_repo, a.manifest_path, a.manifest_ref or None, default_org)
    elif orgs:
        repos = []
        for org in orgs:
            repos += list_org_repos(api, org, a.program, a.program_property, a.include_archived)
    else:
        raise ValueError("No repos to scan: pass --repos-file, --manifest-repo, or --org (GH_ORGS).")
    if a.program and (a.repos_file or a.manifest_repo):
        keep = [r for r in repos if r.program.lower() == a.program.lower()]
        print(f"program filter '{a.program}': {len(keep)} of {len(repos)} manifest repos carry that program")
        repos = keep
    if a.limit > 0:
        repos = repos[: a.limit]
    return repos


def collect_files(root: Path) -> tuple[dict[str, str], list[str]]:
    """Terraform files of one checkout. Skips .terraform/ (vendored copies would double count) and symlinks."""
    files: dict[str, str] = {}
    skipped: list[str] = []
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = [d for d in dirnames if d not in SKIP_DIRS]
        for fn in filenames:
            if not (fn.endswith(".tf") or fn == ".terraform.lock.hcl"):
                continue
            full = Path(dirpath) / fn
            rel = full.relative_to(root).as_posix()
            if full.is_symlink():
                skipped.append(f"{rel} (symlink, not followed)")
            elif full.stat().st_size > MAX_FILE_BYTES:
                skipped.append(f"{rel} (over {MAX_FILE_BYTES // 1000} KB, skipped)")
            else:
                files[rel] = full.read_bytes().decode("utf-8", errors="replace")
    return files, skipped


def _load_fetch_meta(checkout: Path) -> list[dict]:
    meta = checkout / META_NAME
    if meta.exists():
        return json.loads(meta.read_text(encoding="utf-8"))
    found = []  # no fetch metadata: treat <checkout>/<org>/<repo> directories as repos
    for org_dir in sorted(p for p in checkout.iterdir() if p.is_dir() and not p.name.startswith(".")):
        for repo_dir in sorted(p for p in org_dir.iterdir() if p.is_dir()):
            found.append({"full_name": f"{org_dir.name}/{repo_dir.name}", "program": "", "team": "", "status": "ok", "sha": "", "branch": "", "error": ""})
    return found


def scan(a: argparse.Namespace) -> dict:
    checkout = Path(a.checkout_dir)
    registry = ModuleRegistry.load(a.registry)
    if not registry.entries:
        print(f"note: module list '{a.registry}' is empty or missing; every module will be reported as not on the list", file=sys.stderr)
    rows, problems = [], []
    scanned = with_tf = tf_files = failures = 0
    for m in _load_fetch_meta(checkout):
        if m["status"] != "ok":
            failures += 1
            problems.append({"repo": m["full_name"], "file": "", "problem": f"fetch failed: {m['error']}"})
            continue
        root = checkout / m["full_name"]
        if not root.is_dir():
            failures += 1
            problems.append({"repo": m["full_name"], "file": "", "problem": "checkout directory missing"})
            continue
        files, skipped = collect_files(root)
        ctx = RepoCtx(m["full_name"], a.web_url.rstrip("/"), m.get("sha") or m.get("branch") or "HEAD", m.get("program", ""), m.get("team", ""))
        res = scan_repo(ctx, files, registry)
        scanned += 1
        with_tf += 1 if res.tf_files else 0
        tf_files += res.tf_files
        rows += res.rows
        problems += res.problems
        problems += [{"repo": m["full_name"], "file": "", "problem": s} for s in skipped]
    scope = f"program={a.program or 'all'}; source={a.repos_file or a.manifest_repo or a.org}"
    result = write_outputs(Path(a.out), rows, problems, registry,
                           {"repos_scanned": scanned, "repos_with_tf": with_tf, "tf_files": tf_files, "fetch_failures": failures}, scope)
    result["scanned"] = scanned
    return result


def main(argv: list[str] | None = None) -> int:
    a = build_parser().parse_args(argv)
    token = _env(a.token_env)
    try:
        if a.command in ("repos", "run", "fetch"):
            repos = resolve_repos(a, token)
            print(f"{len(repos)} repos to scan")
            Path(a.out).mkdir(parents=True, exist_ok=True)
            (Path(a.out) / "repos_resolved.json").write_text(
                json.dumps([r.__dict__ for r in repos], indent=2), encoding="utf-8")
            if a.command == "repos":
                return 0
            results = fetch_all(repos, Path(a.checkout_dir), token, a.web_url, a.clone_url_template, a.max_workers)
            failed = [r for r in results if r["status"] != "ok"]
            for r in failed:
                print(f"  fetch failed: {r['full_name']}: {r['error']}", file=sys.stderr)
            print(f"fetched {len(results) - len(failed)}/{len(results)} repos")
            if not len(results) - len(failed):
                print("nothing could be fetched; check the token and repo list", file=sys.stderr)
                return 1
            if a.command == "fetch":
                return 0
        res = scan(a)
    except (ApiError, ValueError, OSError) as e:
        print(f"error: {e}", file=sys.stderr)
        return 2
    s = res["stats"]
    print("\n".join(f"  {k}: {v}" for k, v in s.items()))
    print(f"report written to {a.out}/ (open report.html)")
    if res["scanned"] == 0:
        return 1
    if a.fail_on_unregistered and s["modules not on list"]:
        print(f"{s['modules not on list']} module(s) are not on the module list (see modules_unregistered.yml)", file=sys.stderr)
        return 3
    return 0
