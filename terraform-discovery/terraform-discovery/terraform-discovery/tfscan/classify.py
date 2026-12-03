"""Classify a Terraform module `source` string and judge how well it is pinned."""

from __future__ import annotations

import posixpath
import re
from urllib.parse import parse_qsl

_REGISTRY = re.compile(
    r"^(?:(?P<host>[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)+(?::\d+)?)/)?"
    r"(?P<ns>[A-Za-z0-9][A-Za-z0-9._-]*)/(?P<name>[A-Za-z0-9][A-Za-z0-9._-]*)/(?P<prov>[a-z0-9][a-z0-9_-]*)"
    r"(?://(?P<sub>.*))?$"
)
_GIT_SHORTHAND = ("github.com/", "bitbucket.org/")
_SCHEME = re.compile(r"^([A-Za-z][A-Za-z0-9+.-]*://)(.*)$")
_SCP = re.compile(r"^(?:[\w.-]+@)?([\w.-]+):(?!//)(.+)$")
_USERINFO = re.compile(r"(?P<scheme>[A-Za-z][A-Za-z0-9+.-]*://)(?P<user>[^/@\s\"']+)@")
_SHA = re.compile(r"^[0-9a-f]{7,40}$")
_TAG = re.compile(r"^v?\d+(?:\.\d+){0,3}(?:[-+][0-9A-Za-z.-]+)?$")
_EXACT = re.compile(r"^(?:=\s*)?v?\d+(?:\.\d+){0,3}(?:[-+][0-9A-Za-z.-]+)?$")


def redact(text: str) -> str:
    """Hide credentials embedded in URLs (https://user:token@host/...). `git@` and bare users are kept."""

    def sub(m: re.Match) -> str:
        user = m.group("user")
        if ":" not in user and user in ("git", "hg"):
            return m.group(0)
        return f"{m.group('scheme')}***@"

    return _USERINFO.sub(sub, text)


def _git_canonical(src: str) -> tuple[str, str, str]:
    """Return (canonical 'host/org/repo[//subdir]', ref, subdir) for a git-style source."""
    s = src[5:] if src.startswith("git::") else src
    path, _, query = s.partition("?")
    params = dict(parse_qsl(query, keep_blank_values=True))
    ref = params.get("ref", "")
    m = _SCHEME.match(path)
    scheme, rest = (m.group(1), m.group(2)) if m else ("", path)
    base, _, sub = rest.partition("//")
    host, p = "", base
    if not scheme:
        scp = _SCP.match(base)
        if scp:
            host, p = scp.group(1), scp.group(2)
    if not host:
        host, _, p = base.partition("/")
        host = host.split("@")[-1]
    p = p.strip("/")
    if p.endswith(".git"):
        p = p[:-4]
    canonical = f"{host}/{p}".lower()
    sub = sub.strip("/")
    if sub:
        canonical += f"//{sub}"
    return canonical, ref, sub


def classify_source(literal: str | None, raw: str, file_dir: str, repo: str) -> dict:
    """Describe a module source.

    literal: the evaluated string if the source is a plain quoted string, else None.
    raw: the source expression text (used for dynamic sources).
    file_dir: repo-relative directory of the .tf file ('' for the repo root).
    repo: 'org/repo', used to make local-module identities unique across repos.
    """
    if literal is None:
        m = re.search(r"[?&]ref=([^\s\"'&)}]+)", raw)
        return {"source_type": "dynamic", "canonical": redact(raw.strip().strip('"')), "ref": m.group(1) if m else "", "subdir": ""}

    src = literal.strip()
    if src.startswith(("./", "../")) or src in (".", ".."):
        resolved = posixpath.normpath(posixpath.join(file_dir, src))
        if resolved.startswith(".."):
            return {"source_type": "local", "canonical": f"local:{repo}/(outside repo: {src})", "ref": "", "subdir": ""}
        return {"source_type": "local", "canonical": f"local:{repo}/{resolved}", "ref": "", "subdir": resolved}

    if src.startswith("git::") or src.startswith("git@") or src.lower().startswith(_GIT_SHORTHAND):
        canonical, ref, sub = _git_canonical(src)
        return {"source_type": "git", "canonical": canonical, "ref": ref, "subdir": sub}

    if "::" in src or "://" in src or src.startswith(("s3.", "hg:")):
        # s3::, gcs::, hg::, http(s) archives
        base, _, query = src.partition("?")
        params = dict(parse_qsl(query, keep_blank_values=True))
        return {"source_type": "other", "canonical": redact(base), "ref": params.get("ref", ""), "subdir": ""}

    m = _REGISTRY.match(src)
    if m:
        host = m.group("host") or ""
        key = f"{m.group('ns')}/{m.group('name')}/{m.group('prov')}"
        if host:
            key = f"{host}/{key}"
        sub = m.group("sub") or ""
        if sub:
            key += f"//{sub}"
        return {"source_type": "registry", "canonical": key.lower(), "ref": "", "subdir": sub}

    return {"source_type": "other", "canonical": redact(src), "ref": "", "subdir": ""}


def pin_type_module(source_type: str, ref: str, version: str) -> str:
    """How firmly a module call is pinned: local | sha | tag | branch-or-other | unpinned | exact | range | dynamic."""
    if source_type == "local":
        return "local"
    if source_type == "dynamic":
        return "dynamic"
    if source_type == "other" and not ref:
        return "n/a"
    if source_type in ("git", "other"):
        if not ref:
            return "unpinned"
        if "${" in ref or "var." in ref or "local." in ref:
            return "dynamic"
        if _SHA.match(ref) and (len(ref) == 40 or re.search(r"[a-f]", ref) and re.search(r"\d", ref)):
            return "sha"
        if _TAG.match(ref):
            return "tag"
        return "branch-or-other"
    return pin_type_constraint(version)


def pin_type_constraint(constraint: str) -> str:
    """exact | range | unpinned for a registry module or provider version constraint."""
    c = (constraint or "").strip()
    if not c:
        return "unpinned"
    if "${" in c or "var." in c or "local." in c:
        return "dynamic"
    return "exact" if _EXACT.match(c) else "range"
