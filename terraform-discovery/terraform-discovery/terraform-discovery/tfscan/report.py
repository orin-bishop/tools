"""Summaries and output files: CSV (for people), JSON (for machines), HTML (for reading), YAML (module list additions)."""

from __future__ import annotations

import csv
import datetime as dt
import html
import json
from collections import Counter, defaultdict
from pathlib import Path

from .extract import COLUMNS
from .registry import ModuleRegistry, propose_entries


def _fmt_counts(c: Counter, empty: str = "(none)") -> str:
    return ", ".join(f"{k or empty} ({n})" for k, n in sorted(c.items(), key=lambda kv: (-kv[1], str(kv[0])))) or ""


def summarize(rows: list[dict]) -> dict:
    mods: dict[str, dict] = {}
    for r in rows:
        if r["kind"] != "module":
            continue
        m = mods.setdefault(r["source"], {"source": r["source"], "source_type": r["source_type"], "repos": set(), "calls": 0,
                                          "versions": Counter(), "pins": Counter(), "registered": r["registered"], "registry_id": r["registry_id"]})
        m["repos"].add(r["repo"])
        m["calls"] += 1
        label = "(local)" if r["source_type"] == "local" else r["version"]
        m["versions"][label] += 1
        m["pins"][r["pin_type"]] += 1
    modules = sorted(
        (
            {"source": m["source"], "source_type": m["source_type"], "repos": len(m["repos"]), "call_sites": m["calls"],
             "versions_in_use": _fmt_counts(m["versions"]), "distinct_versions": len(m["versions"]),
             "pin_types": _fmt_counts(m["pins"]), "registered": m["registered"], "registry_id": m["registry_id"]}
            for m in mods.values()
        ),
        key=lambda m: (-m["call_sites"], m["source"]),
    )

    provs: dict[str, dict] = {}
    for r in rows:
        if r["kind"] != "provider":
            continue
        p = provs.setdefault(r["source"], {"repos": set(), "n": 0, "constraints": Counter(), "locked": Counter()})
        p["repos"].add(r["repo"])
        p["n"] += 1
        p["constraints"][r["version"]] += 1
        if r["locked_version"]:
            p["locked"][r["locked_version"]] += 1
    providers = sorted(
        (
            {"source": s, "repos": len(p["repos"]), "declarations": p["n"], "constraints_in_use": _fmt_counts(p["constraints"], "(unconstrained)"),
             "locked_versions": _fmt_counts(p["locked"], ""), "distinct_locked": len(p["locked"])}
            for s, p in provs.items()
        ),
        key=lambda p: (-p["repos"], p["source"]),
    )

    tf: dict[str, set] = defaultdict(set)
    for r in rows:
        if r["kind"] == "terraform":
            tf[r["version"]].add(r["repo"])
    terraform = sorted(({"required_version": v, "repos": len(rs)} for v, rs in tf.items()), key=lambda t: (-t["repos"], t["required_version"]))
    return {"modules": modules, "providers": providers, "terraform": terraform}


def _cell(v) -> str:
    s = "" if v is None else str(v)
    return "'" + s if s[:1] in ("=", "+", "-", "@") else s  # neutralise spreadsheet formula injection


def write_csv(path: Path, rows: list[dict], columns: list[str]) -> None:
    with path.open("w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh)
        w.writerow(columns)
        for r in rows:
            w.writerow([_cell(r.get(c, "")) for c in columns])


def _e(v) -> str:
    return html.escape("" if v is None else str(v))


def _link(url: str, text: str) -> str:
    if url.startswith(("https://", "http://")):
        return f'<a href="{html.escape(url, quote=True)}">{_e(text)}</a>'
    return _e(text)


def _table(headers: list[str], body: list[list[str]]) -> str:
    head = "".join(f"<th>{_e(h)}</th>" for h in headers)
    trs = "".join("<tr>" + "".join(f"<td>{c}</td>" for c in r) + "</tr>" for r in body)
    return f"<table><thead><tr>{head}</tr></thead><tbody>{trs}</tbody></table>"


def _section(title: str, intro: str, table: str, count: int | None = None) -> str:
    n = f" <span class=n>{count}</span>" if count is not None else ""
    filt = '<input class=f placeholder="Filter this table..." oninput="f(this)">' if count and count > 8 else ""
    return f"<section><h2>{_e(title)}{n}</h2><p class=i>{intro}</p>{filt}<div class=w>{table}</div></section>"


_CSS = """body{font:14px/1.45 system-ui,sans-serif;margin:24px;color:#1b1f23;background:#fff}h1{margin:0 0 4px}h2{margin:28px 0 6px;font-size:18px}
.n{background:#eef;border-radius:10px;padding:1px 8px;font-size:12px;vertical-align:middle}.i{color:#555;margin:2px 0 8px}.w{overflow:auto;max-height:70vh;border:1px solid #ddd}
table{border-collapse:collapse;width:100%}th,td{padding:4px 8px;border-bottom:1px solid #eee;text-align:left;vertical-align:top;white-space:nowrap}
th{position:sticky;top:0;background:#f6f8fa}td:last-child{white-space:normal}a{color:#0969da;text-decoration:none}a:hover{text-decoration:underline}
.f{margin:2px 0 6px;padding:4px 8px;width:280px}.cards{display:flex;flex-wrap:wrap;gap:10px;margin:14px 0}.c{border:1px solid #ddd;border-radius:8px;padding:8px 14px}
.c b{display:block;font-size:22px}.warn{background:#fff8c5}.no{color:#b42318;font-weight:600}.yes{color:#067647}"""


def render_html(rows: list[dict], summary: dict, stats: dict, problems: list[dict], unregistered: list[dict], meta: dict) -> str:
    mod_rows = [r for r in rows if r["kind"] == "module"]
    prov_rows = [r for r in rows if r["kind"] == "provider"]
    ref_rows = [r for r in rows if r["kind"] == "ref"]

    cards = "".join(f'<div class=c><b>{_e(v)}</b>{_e(k)}</div>' for k, v in stats.items())

    def reg(r):
        s = r["registered"]
        return f'<span class="{"yes" if s == "yes" else "no" if s == "no" else ""}">{_e(s)}</span>'

    parts = [
        f"<h1>Terraform discovery</h1><div class=i>Generated {_e(meta['generated_at'])} &middot; scope: {_e(meta['scope'])}</div>",
        f"<div class=cards>{cards}</div>",
        _section("Modules not on the module list", "Found in the scan but matching nothing in <code>config/modules.yml</code>. Ready-to-paste entries are in <code>modules_unregistered.yml</code>.",
                 _table(["Module (canonical source)", "Type", "Call sites", "Repos", "Versions in use"],
                        [[_e(m["source"]), _e(m["source_type"]), m["call_sites"], m["repos"], _e(m["versions_in_use"])] for m in summary["modules"] if m["registered"] == "no"]),
                 sum(1 for m in summary["modules"] if m["registered"] == "no")),
        _section("Module catalog", "One line per module: how many call sites and repos use it, and which versions/refs are in use. More than one version = drift.",
                 _table(["Module", "Type", "Registered", "Call sites", "Repos", "Versions in use", "Pinning"],
                        [[_e(m["source"]), _e(m["source_type"]), reg(m), m["call_sites"], m["repos"], _e(m["versions_in_use"]), _e(m["pin_types"])] for m in summary["modules"]]),
                 len(summary["modules"])),
        _section("Every module call", "Repo and file link to the exact line at the scanned commit.",
                 _table(["Program", "Repo", "File", "Module name", "Source", "Version / ref", "Pinning", "Registered", "Notes"],
                        [[_e(r["program"]), _link(r["repo_url"], r["repo"]), _link(r["file_url"], f"{r['file']}:{r['line']}"), _e(r["name"]), _e(r["source"]),
                          _e(r["version"] or ("local" if r["source_type"] == "local" else "")), _e(r["pin_type"]), reg(r), _e(r["notes"])]
                         for r in sorted(mod_rows, key=lambda r: (r["program"], r["repo"], r["file"], r["line"]))]),
                 len(mod_rows)),
        _section("Providers in use", "Constraint = what the code allows. Locked = what <code>.terraform.lock.hcl</code> actually resolved.",
                 _table(["Provider", "Repos", "Declarations", "Constraints in use", "Locked versions"],
                        [[_e(p["source"]), p["repos"], p["declarations"], _e(p["constraints_in_use"]), _e(p["locked_versions"])] for p in summary["providers"]]),
                 len(summary["providers"])),
        _section("Every provider declaration", "",
                 _table(["Program", "Repo", "File", "Provider", "Source", "Constraint", "Locked", "Pinning", "Notes"],
                        [[_e(r["program"]), _link(r["repo_url"], r["repo"]), _link(r["file_url"], f"{r['file']}:{r['line']}"), _e(r["name"]), _e(r["source"]),
                          _e(r["version"]), _e(r["locked_version"]), _e(r["pin_type"]), _e(r["notes"])]
                         for r in sorted(prov_rows, key=lambda r: (r["program"], r["repo"], r["file"], r["line"]))]),
                 len(prov_rows)),
        _section("Terraform core versions", "From <code>required_version</code>.",
                 _table(["required_version", "Repos"], [[_e(t["required_version"]), t["repos"]] for t in summary["terraform"]]), len(summary["terraform"])),
        _section("Other ref= occurrences", "Every <code>ref=</code> in a .tf file that is not a parsed module source: commented-out lines, text in strings, and files that failed to parse.",
                 _table(["Repo", "File", "ref", "Notes"],
                        [[_link(r["repo_url"], r["repo"]), _link(r["file_url"], f"{r['file']}:{r['line']}"), _e(r["ref"]), _e(r["notes"])] for r in ref_rows]),
                 len(ref_rows)),
        _section("Scan problems", "Repos that could not be fetched, files that did not parse, repos with no Terraform.",
                 _table(["Repo", "File", "Problem"], [[_e(p.get("repo", "")), _e(p.get("file", "")), _e(p["problem"])] for p in problems]), len(problems)),
    ]
    return (
        "<!doctype html><meta charset=utf-8><title>Terraform discovery</title>"
        f"<style>{_CSS}</style>{''.join(parts)}"
        "<script>function f(i){const q=i.value.toLowerCase();i.closest('section').querySelectorAll('tbody tr').forEach(r=>{r.style.display=r.textContent.toLowerCase().includes(q)?'':'none'})}</script>"
    )


def write_outputs(out: Path, rows: list[dict], problems: list[dict], registry: ModuleRegistry, stats_in: dict, scope: str) -> dict:
    out.mkdir(parents=True, exist_ok=True)
    summary = summarize(rows)
    unregistered = propose_entries(rows)
    unreg_mods = [m for m in summary["modules"] if m["registered"] == "no"]
    stats = {
        "repos scanned": stats_in["repos_scanned"],
        "repos with Terraform": stats_in["repos_with_tf"],
        ".tf files": stats_in["tf_files"],
        "module calls": sum(1 for r in rows if r["kind"] == "module"),
        "distinct modules": len(summary["modules"]),
        "modules not on list": len(unreg_mods),
        "providers (distinct)": len(summary["providers"]),
        "unpinned / branch refs": sum(1 for r in rows if r["kind"] == "module" and r["pin_type"] in ("unpinned", "branch-or-other")),
        "fetch failures": stats_in["fetch_failures"],
        "parse errors": sum(1 for p in problems if str(p["problem"]).startswith("parse error")),
    }
    meta = {"generated_at": dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%d %H:%M UTC"), "scope": scope}

    write_csv(out / "terraform_inventory.csv", rows, COLUMNS)
    write_csv(out / "modules.csv", [r for r in rows if r["kind"] == "module"], COLUMNS)
    write_csv(out / "providers.csv", [r for r in rows if r["kind"] in ("provider", "terraform")], COLUMNS)
    write_csv(out / "refs_other.csv", [r for r in rows if r["kind"] == "ref"], COLUMNS)
    write_csv(out / "modules_summary.csv", summary["modules"], list(summary["modules"][0].keys()) if summary["modules"] else ["source"])
    write_csv(out / "providers_summary.csv", summary["providers"], list(summary["providers"][0].keys()) if summary["providers"] else ["source"])
    write_csv(out / "unregistered_modules.csv", unreg_mods, list(unreg_mods[0].keys()) if unreg_mods else ["source"])
    write_csv(out / "problems.csv", problems, ["repo", "file", "problem"])

    (out / "terraform_inventory.json").write_text(
        json.dumps({"meta": meta, "stats": stats, "summary": summary, "unregistered": unregistered, "problems": problems, "rows": rows}, indent=2), encoding="utf-8")
    (out / "report.html").write_text(render_html(rows, summary, stats, problems, unregistered, meta), encoding="utf-8")

    import yaml

    header = ("# Modules found by the scan that are not on config/modules.yml.\n"
              "# Review, fill in `owner`, then paste under `modules:` (or open a PR). Entries are matched on `match`.\n")
    (out / "modules_unregistered.yml").write_text(header + yaml.safe_dump({"modules": unregistered}, sort_keys=False), encoding="utf-8")

    (out / "summary.env").write_text(
        "".join(f"{k}={v}\n" for k, v in {
            "TF_REPOS_SCANNED": stats["repos scanned"], "TF_MODULE_CALLS": stats["module calls"], "TF_DISTINCT_MODULES": stats["distinct modules"],
            "TF_UNREGISTERED_MODULES": stats["modules not on list"], "TF_FETCH_FAILURES": stats["fetch failures"], "TF_PARSE_ERRORS": stats["parse errors"]}.items()),
        encoding="utf-8")
    return {"stats": stats, "summary": summary, "unregistered": unregistered}
