"""Which repos to scan: a manifest file / manifest repo, or an org listing (optionally one `program`)."""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from pathlib import Path

from .github import GitHubAPI

_REPO_KEYS = ("full_name", "repo", "repository", "url", "html_url", "clone_url", "ssh_url")
_CONTAINER_KEYS = ("repos", "repositories", "teams", "items", "projects", "programs")
_URL = re.compile(r"^(?:[A-Za-z][A-Za-z0-9+.-]*://)(?:[^/@]+@)?[^/]+/([^/\s]+)/([^/\s]+?)(?:\.git)?/?$")
_SCP = re.compile(r"^[\w.-]+@[\w.-]+:([^/\s]+)/([^/\s]+?)(?:\.git)?$")
_SLUG = re.compile(r"^([A-Za-z0-9_.-]+)/([A-Za-z0-9_.-]+?)(?:\.git)?$")
_BARE = re.compile(r"^[A-Za-z0-9_.-]+$")


@dataclass
class RepoRef:
    full_name: str  # org/repo
    program: str = ""
    team: str = ""
    default_branch: str = ""


def parse_repo(value: str, default_org: str = "") -> str | None:
    """Normalise 'org/repo', a GitHub/SSH URL, or a bare name (with default_org) to 'org/repo'."""
    v = value.strip()
    for rx in (_URL, _SCP, _SLUG):
        m = rx.match(v)
        if m:
            return f"{m.group(1)}/{m.group(2)}"
    if default_org and _BARE.match(v):
        return f"{default_org}/{v}"
    return None


def _walk(node, team: str, program: str, out: list[RepoRef], default_org: str) -> None:
    if isinstance(node, str):
        name = parse_repo(node, default_org)
        if name:
            out.append(RepoRef(name, program, team))
    elif isinstance(node, list):
        for item in node:
            _walk(item, team, program, out, default_org)
    elif isinstance(node, dict):
        has_container = any(k in node for k in _CONTAINER_KEYS)
        repo_val = next((node[k] for k in _REPO_KEYS if isinstance(node.get(k), str)), None)
        if repo_val is None and not has_container and isinstance(node.get("name"), str):
            repo_val = node["name"]
        t = str(node.get("team") or team or "")
        p = str(node.get("program") or program or "")
        if repo_val is not None:
            name = parse_repo(repo_val, default_org)
            if name:
                out.append(RepoRef(name, p, t, str(node.get("default_branch") or "")))
            return
        for k, v in node.items():
            if k in ("program", "team") and isinstance(v, str):
                continue
            child_team = t if k in _CONTAINER_KEYS or not isinstance(k, str) else k
            _walk(v, child_team, p, out, default_org)


def parse_manifest(text: str, suffix: str = ".json", default_org: str = "") -> list[RepoRef]:
    """Layout is detected: list of repos, list of repo objects, or team -> repos (list or {repos: [...]})."""
    data = None
    if suffix.lower() != ".yml" and suffix.lower() != ".yaml":
        try:
            data = json.loads(text)
        except json.JSONDecodeError:
            data = None
    if data is None:
        import yaml

        data = yaml.safe_load(text)
    out: list[RepoRef] = []
    _walk(data, "", "", out, default_org)
    seen: dict[str, RepoRef] = {}
    for r in out:
        key = r.full_name.lower()
        if key not in seen:
            seen[key] = r
        else:  # same repo listed under several teams: keep first, join teams
            prev = seen[key]
            if r.team and r.team not in prev.team.split(";"):
                prev.team = f"{prev.team};{r.team}" if prev.team else r.team
            prev.program = prev.program or r.program
    if not seen:
        top = list(data.keys())[:10] if isinstance(data, dict) else type(data).__name__
        raise ValueError(f"manifest parsed to zero repos (top level: {top}); check the layout or pass --default-org for bare names")
    return list(seen.values())


def load_manifest_file(path: str, default_org: str = "") -> list[RepoRef]:
    p = Path(path)
    return parse_manifest(p.read_text(encoding="utf-8"), p.suffix, default_org)


def load_manifest_repo(api: GitHubAPI, repo: str, path: str, ref: str | None, default_org: str = "") -> list[RepoRef]:
    text = api.get_raw_file(repo, path, ref).decode("utf-8")
    return parse_manifest(text, Path(path).suffix, default_org or repo.split("/")[0])


def list_org_repos(
    api: GitHubAPI, org: str, program: str = "", program_property: str = "program", include_archived: bool = False
) -> list[RepoRef]:
    """All repos in an org; with `program`, only those whose custom property matches (case-insensitive)."""
    wanted: dict[str, str] | None = None
    if program:
        wanted = {}
        for item in api.paginate(f"/orgs/{org}/properties/values"):
            name = item.get("repository_name") or str(item.get("repository_full_name", "")).split("/")[-1]
            for prop in item.get("properties") or []:
                if prop.get("property_name") != program_property:
                    continue
                vals = prop.get("value")
                vals = vals if isinstance(vals, list) else [vals]
                if any(str(v).lower() == program.lower() for v in vals if v is not None):
                    wanted[name.lower()] = program
    out = []
    for r in api.paginate(f"/orgs/{org}/repos", {"type": "all"}):
        if r.get("archived") and not include_archived:
            continue
        if wanted is not None and r["name"].lower() not in wanted:
            continue
        out.append(RepoRef(r["full_name"], program, "", r.get("default_branch") or ""))
    return out
