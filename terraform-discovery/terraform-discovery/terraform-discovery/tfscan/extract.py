"""Turn the Terraform files of one repo into inventory rows (modules, providers, terraform versions, ref= hits)."""

from __future__ import annotations

import posixpath
import re
from bisect import bisect_right
from collections import defaultdict
from dataclasses import dataclass, field
from urllib.parse import quote

from .classify import classify_source, pin_type_constraint, pin_type_module, redact
from .hcl import HclError, object_entries, parse, tokenize
from .registry import ModuleRegistry

COLUMNS = [
    "program", "team", "repo", "repo_url", "file", "file_url", "line", "kind", "name",
    "source", "source_type", "source_raw", "version", "ref", "locked_version", "pin_type",
    "registered", "registry_id", "notes",
]

REF_QUERY = re.compile(r"[?&]ref=([^\s\"'&#)}\]]+)")
REF_ATTR = re.compile(r"^[ \t]*ref[ \t]*=[ \t]*\"([^\"]+)\"", re.MULTILINE)
LOCK_NAME = ".terraform.lock.hcl"
_REGISTRY_PREFIX = "registry.terraform.io/"


@dataclass
class RepoCtx:
    full_name: str
    web_url: str = "https://github.com"
    link_ref: str = "HEAD"  # commit sha when known, so file links stay valid
    program: str = ""
    team: str = ""

    @property
    def repo_url(self) -> str:
        return f"{self.web_url}/{self.full_name}"

    def file_url(self, path: str, line: int | None = None) -> str:
        url = f"{self.repo_url}/blob/{quote(self.link_ref, safe='/')}/{quote(path)}"
        return f"{url}#L{line}" if line else url


@dataclass
class RepoResult:
    rows: list[dict] = field(default_factory=list)
    problems: list[dict] = field(default_factory=list)  # {file, problem}
    tf_files: int = 0


def norm_provider_source(source: str) -> str:
    s = source.strip().lower()
    return s[len(_REGISTRY_PREFIX):] if s.startswith(_REGISTRY_PREFIX) else s


def _ref_hits(text: str) -> list[dict]:
    """Every `ref=` in the text, whether or not the parser understood the file."""
    try:
        toks = tokenize(text)
    except HclError:
        toks = None
    starts = [t.start for t in toks] if toks else []
    line_offsets = [0] + [m.end() for m in re.finditer(r"\n", text)]

    def in_code(pos: int, line_no: int) -> bool:
        if toks is not None:
            i = bisect_right(starts, pos) - 1
            return i >= 0 and toks[i].start <= pos < toks[i].end
        line_text = text[line_offsets[line_no - 1] : line_offsets[line_no] if line_no < len(line_offsets) else len(text)]
        return not line_text.lstrip().startswith(("#", "//", "/*", "*"))

    hits = []
    for rx, style in ((REF_QUERY, "query"), (REF_ATTR, "attribute")):
        for m in rx.finditer(text):
            pos = m.start()
            line_no = bisect_right(line_offsets, pos)
            end = text.find("\n", pos)
            snippet = text[line_offsets[line_no - 1] : end if end >= 0 else len(text)].strip()
            hits.append(
                {
                    "line": line_no,
                    "value": m.group(1),
                    "style": style,
                    "commented": not in_code(pos, line_no),
                    "snippet": redact(snippet)[:200],
                }
            )
    return sorted(hits, key=lambda h: h["line"])


def read_facts(path: str, text: str) -> dict:
    facts = {"path": path, "modules": [], "required_providers": [], "provider_blocks": [], "terraform": [],
             "lock": [], "refs": _ref_hits(text), "error": ""}
    try:
        root = parse(text)
    except HclError as e:
        facts["error"] = str(e)
        return facts

    if path.endswith(LOCK_NAME):
        for b in root.blocks:
            if b.type == "provider" and b.labels:
                v, c = b.attrs.get("version"), b.attrs.get("constraints")
                facts["lock"].append(
                    {
                        "source": norm_provider_source(b.labels[0]),
                        "version": (v.literal or v.raw) if v else "",
                        "constraints": (c.literal or c.raw) if c else "",
                        "line": b.line,
                    }
                )
        return facts

    for b in root.blocks:
        if b.type == "module" and b.labels:
            s, v = b.attrs.get("source"), b.attrs.get("version")
            facts["modules"].append(
                {
                    "name": b.labels[0],
                    "line": b.line,
                    "source_line": s.line if s else b.line,
                    "source_literal": s.literal if s else None,
                    "source_raw": s.raw if s else "",
                    "version": (v.literal if v.literal is not None else v.raw) if v else "",
                    "has_version": v is not None,
                }
            )
        elif b.type == "terraform":
            rv = b.attrs.get("required_version")
            if rv:
                facts["terraform"].append({"line": rv.line, "version": rv.literal if rv.literal is not None else rv.raw})
            for rb in b.blocks:
                if rb.type != "required_providers":
                    continue
                for name, a in rb.attrs.items():
                    if a.literal is not None:  # shorthand: aws = "~> 5.0"
                        facts["required_providers"].append({"name": name, "source": "", "constraint": a.literal, "line": a.line})
                        continue
                    ent = object_entries(a)
                    if ent is None:
                        facts["required_providers"].append({"name": name, "source": "", "constraint": a.raw, "line": a.line})
                        continue
                    s, v = ent.get("source"), ent.get("version")
                    facts["required_providers"].append(
                        {
                            "name": name,
                            "source": (s.literal if s.literal is not None else s.raw) if s else "",
                            "constraint": (v.literal if v.literal is not None else v.raw) if v else "",
                            "line": a.line,
                        }
                    )
        elif b.type == "provider" and b.labels:
            facts["provider_blocks"].append({"name": b.labels[0], "line": b.line})
    return facts


def _row(ctx: RepoCtx, path: str, line: int, kind: str, name: str, source: str, **kw) -> dict:
    row = {c: "" for c in COLUMNS}
    row.update(
        program=ctx.program, team=ctx.team, repo=ctx.full_name, repo_url=ctx.repo_url, file=path,
        file_url=ctx.file_url(path, line), line=line, kind=kind, name=name, source=source,
    )
    notes = kw.pop("notes", [])
    row.update(kw)
    row["notes"] = "; ".join(n for n in notes if n)
    return row


def scan_repo(ctx: RepoCtx, files: dict[str, str], registry: ModuleRegistry) -> RepoResult:
    """files: repo-relative posix path -> text, for every *.tf and .terraform.lock.hcl in the repo."""
    res = RepoResult()
    facts_by_path = {p: read_facts(p, t) for p, t in sorted(files.items())}
    res.tf_files = sum(1 for p in files if p.endswith(".tf"))

    for path, f in facts_by_path.items():
        file_dir = posixpath.dirname(path)
        accounted: set[int] = set()
        if f["error"]:
            res.problems.append({"repo": ctx.full_name, "file": path, "problem": f"parse error ({f['error']}); ref= lines still captured by text scan"})

        for m in f["modules"]:
            accounted.add(m["source_line"])
            info = classify_source(m["source_literal"], m["source_raw"], file_dir, ctx.full_name)
            st = info["source_type"]
            if st == "registry":
                version = m["version"]
            elif st == "local":
                version = ""
            else:
                version = info["ref"]
            notes = []
            if st == "dynamic":
                notes.append("source is built from variables/expressions; cannot be resolved statically")
            if m["has_version"] and st not in ("registry", "dynamic"):
                notes.append(f"version attribute ({m['version']!r}) is ignored by Terraform for {st} sources")
            if not m["source_raw"]:
                notes.append("module block has no source")
            status, reg_id = registry.lookup(info["canonical"], st)
            res.rows.append(
                _row(
                    ctx, path, m["line"], "module", m["name"], info["canonical"], source_type=st,
                    source_raw=redact(m["source_raw"].strip().strip('"')), version=version,
                    ref=info["ref"] if st != "registry" else "",
                    pin_type=pin_type_module(st, info["ref"], m["version"]),
                    registered=status, registry_id=reg_id, notes=notes,
                )
            )

        for t in f["terraform"]:
            res.rows.append(
                _row(ctx, path, t["line"], "terraform", "terraform", "hashicorp/terraform", version=t["version"],
                     pin_type=pin_type_constraint(t["version"]))
            )

        for h in f["refs"]:
            if h["line"] in accounted and not h["commented"]:
                continue
            why = ["commented out"] if h["commented"] else ["not part of a parsed module source"]
            if f["error"]:
                why.append("file failed to parse")
            res.rows.append(
                _row(ctx, path, h["line"], "ref", "", "", ref=h["value"], version=h["value"],
                     notes=why + [f"ref {h['style']} style", h["snippet"]])
            )

    # Providers are resolved per directory: required_providers + provider blocks + lock file belong together.
    by_dir: dict[str, dict] = defaultdict(lambda: {"req": [], "blocks": {}, "lock": {}})
    for path, f in facts_by_path.items():
        d = by_dir[posixpath.dirname(path)]
        d["req"] += [(path, rp) for rp in f["required_providers"]]
        for pb in f["provider_blocks"]:
            d["blocks"].setdefault(pb["name"], (path, pb))
        for lk in f["lock"]:
            d["lock"][lk["source"]] = (path, lk)

    for _, d in sorted(by_dir.items()):
        used: set[str] = set()
        declared = {rp["name"] for _, rp in d["req"]}
        for path, rp in d["req"]:
            source = norm_provider_source(rp["source"] or f"hashicorp/{rp['name']}")
            used.add(source)
            lk = d["lock"].get(source)
            res.rows.append(
                _row(ctx, path, rp["line"], "provider", rp["name"], source, source_type="registry",
                     version=rp["constraint"], locked_version=lk[1]["version"] if lk else "",
                     pin_type=pin_type_constraint(rp["constraint"]))
            )
        for name, (path, pb) in d["blocks"].items():
            if name in declared:
                continue
            source = f"hashicorp/{name.lower()}"
            used.add(source)
            lk = d["lock"].get(source)
            res.rows.append(
                _row(ctx, path, pb["line"], "provider", name, source, source_type="registry",
                     locked_version=lk[1]["version"] if lk else "", pin_type="unpinned",
                     notes=["provider block with no required_providers entry in this directory"])
            )
        for source, (path, lk) in d["lock"].items():
            if source in used:
                continue
            res.rows.append(
                _row(ctx, path, lk["line"], "provider", source.rsplit("/", 1)[-1], source, source_type="registry",
                     version=lk["constraints"], locked_version=lk["version"],
                     pin_type=pin_type_constraint(lk["constraints"]),
                     notes=["lock file only (pulled in by a module, or no longer declared here)"])
            )

    if res.tf_files == 0:
        res.problems.append({"repo": ctx.full_name, "file": "", "problem": "no .tf files found"})
    res.rows.sort(key=lambda r: (r["file"], r["line"], r["kind"], r["name"]))
    return res
