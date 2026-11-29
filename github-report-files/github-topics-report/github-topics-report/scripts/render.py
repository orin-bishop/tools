"""Stage 4 - render.

results.json -> out/confluence.html   (Confluence storage format, full report)
             -> out/email.html        (short, inline-styled summary)
             -> out/email_subject.txt

Environment (all optional):
  REPORT_TITLE          page/email heading            (default "GitHub Topics Report")
  CONFLUENCE_PAGE_URL   link placed in the email
  EMAIL_SUBJECT_PREFIX  e.g. "[TEST] "
  EMAIL_TEST_MODE       "true" adds a test-send banner to the email
  EMAIL_MAX_ROWS        rows per table in the email   (default 15)
"""
from __future__ import annotations

import html
import os
import sys

from reportlib import log, out_dir, read_json, read_json_optional, short_date

BADGE_COLOUR = {"high": "Red", "medium": "Yellow", "low": "Grey"}
BADGE_STYLE = {
    "high": "background:#d32f2f;color:#fff",
    "medium": "background:#f9a825;color:#000",
    "low": "background:#9e9e9e;color:#fff",
}


def esc(value) -> str:
    return html.escape(str(value if value is not None else ""), quote=True)


def repo_link(name: str, url: str) -> str:
    return f'<a href="{esc(url)}">{esc(name)}</a>'


def badge(bucket: str, email: bool) -> str:
    label = bucket.upper()
    if email:
        return f'<span style="padding:2px 6px;border-radius:3px;font-size:11px;{BADGE_STYLE[bucket]}">{label}</span>'
    return ('<ac:structured-macro ac:name="status">'
            f'<ac:parameter ac:name="colour">{BADGE_COLOUR[bucket]}</ac:parameter>'
            f'<ac:parameter ac:name="title">{label}</ac:parameter></ac:structured-macro>')


def table(headers: list[str], rows: list[list[str]], email: bool = False) -> str:
    """Cells in `rows` must already be HTML-escaped / trusted markup."""
    th_style = ' style="text-align:left;padding:6px 10px;background:#f4f5f7;border:1px solid #ddd"' if email else ""
    td_style = ' style="padding:6px 10px;border:1px solid #ddd;vertical-align:top"' if email else ""
    tbl_style = ' style="border-collapse:collapse;font-size:13px;margin:8px 0"' if email else ""
    head = "".join(f"<th{th_style}>{esc(h)}</th>" for h in headers)
    body = "".join("<tr>" + "".join(f"<td{td_style}>{c}</td>" for c in row) + "</tr>" for row in rows)
    return f"<table{tbl_style}><tbody><tr>{head}</tr>{body}</tbody></table>"


def tier_cell(tier: str | None) -> str:
    if not tier:
        return "–"
    return f"<strong>{esc(tier)}</strong>" if tier == "overdue" else esc(tier)


def repo_rows(repos: list[dict]) -> list[list[str]]:
    return [[repo_link(r["full_name"], r["url"]), tier_cell(r.get("tier")), esc(short_date(r.get("created_at"))),
             esc(short_date(r["pushed_at"])), esc(r["description"])] for r in repos]


def owners_cell(owners: list[dict]) -> str:
    return esc(", ".join(f"{o['login']} ({o['share']:.0%})" for o in owners)) if owners else "–"


def candidate_rows(cands: list[dict], email: bool) -> list[list[str]]:
    rows = []
    for c in cands:
        why = esc("; ".join(c["reasons"]) + (" (no recent pushes)" if c["stale"] else ""))
        rows.append([repo_link(c["full_name"], c["url"]), badge(c["bucket"], email), esc(c["score"]), why,
                     tier_cell(c.get("tier")), owners_cell(c.get("owners") or []),
                     esc(short_date(c["pushed_at"])), esc(c["description"])])
    return rows


CAND_HEADERS = ["Repo", "Confidence", "Score", "Why", "Age tier", "Likely owners", "Last push", "Description"]
REPO_HEADERS = ["Repo", "Age tier", "Created", "Last push", "Description"]


def team_label(t: dict) -> str:
    """Plain-text label: the topic and/or property rule that marks a repo as this team's."""
    bits = ([t["topic"]] if t.get("uses_topic", True) else []) + ([t["property_rule"]] if t.get("property_rule") else [])
    return " + ".join(bits)


def summary_table(results: dict, email: bool) -> str:
    show_prop = any(t.get("property_rule") for t in results["teams"].values())
    rows = []
    for t in results["teams"].values():
        cands = t["candidates"]
        hi = sum(1 for c in cands if c["bucket"] == "high")
        med = sum(1 for c in cands if c["bucket"] == "medium")
        low = sum(1 for c in cands if c["bucket"] == "low")
        row = [esc(f"{t['display_name']} ({team_label(t)})"),
               esc(sum(1 for r in t["known_repos"] if r["tagged"] or r.get("has_property"))),
               esc(sum(1 for r in t["known_repos"] if r["in_registry"])), esc(len(t["missing_topic"]))]
        if show_prop:
            row.append(esc(len(t.get("missing_property", []))))
        row += [esc(len(t["unregistered"])), esc(len(t["registry_not_found"])), esc(f"{hi} / {med} / {low}")]
        rows.append(row)
    headers = ["Team", "Labelled", "In registry", "Needs topic"] + (["Needs property"] if show_prop else []) + [
        "Not in registry", "Registry not found", "Candidates H / M / L"]
    return table(headers, rows, email)


def expand(title: str, inner: str) -> str:
    return ('<ac:structured-macro ac:name="expand">'
            f'<ac:parameter ac:name="title">{esc(title)}</ac:parameter>'
            f'<ac:rich-text-body>{inner}</ac:rich-text-body></ac:structured-macro>')


def info_panel(inner: str) -> str:
    return f'<ac:structured-macro ac:name="info"><ac:rich-text-body>{inner}</ac:rich-text-body></ac:structured-macro>'


def code_block(text: str) -> str:
    safe = text.replace("]]>", "]]]]><![CDATA[>")
    return ('<ac:structured-macro ac:name="code"><ac:parameter ac:name="language">yaml</ac:parameter>'
            f'<ac:plain-text-body><![CDATA[{safe}]]></ac:plain-text-body></ac:structured-macro>')


# ---------------------------------------------------------- manifest sync

DRIFT_HEADERS = ["Repo", "Team", "On GitHub, not in manifest", "In manifest, not on GitHub"]


def topic_list(topics: list[str]) -> str:
    return esc(", ".join(topics)) if topics else "–"


def manifest_section(m: dict, email: bool = False, limit: int = 15) -> str:
    """Manifest-vs-GitHub comparison. Full detail for Confluence, capped tables for the email."""
    if not m.get("enabled"):
        return ""
    title = "Manifest sync"
    if m.get("error"):
        msg = f"Could not read the repo manifest ({esc(m.get('source'))}): {esc(m['error'])}"
        return (f'<h3 style="margin:18px 0 4px">{title}</h3><p style="color:#b71c1c">{msg}</p>' if email
                else f"<h2>{title}</h2>" + info_panel(f"<p>{msg}</p>"))
    c, stats = m["compare"], m["stats"]
    heading = (lambda t: f'<p style="margin:10px 0 2px"><strong>{t}</strong></p>') if email else (lambda t: f"<h3>{t}</h3>")
    parts = [f'<h3 style="margin:18px 0 4px">{title}</h3>' if email else f"<h2>{title}</h2>",
             f"<p>Source <code>{esc(m['source'])}</code>: {stats['repos']} repos in {stats['teams']} teams, "
             f"{stats['with_topic_data']} with topic data. GitHub is the source of truth for topics, so "
             "differences mean the manifest needs updating (or the topic needs adding on GitHub).</p>"]

    def block(label, headers, rows):
        if not rows:
            return
        parts.append(heading(f"{esc(label)} ({len(rows)})"))
        shown = rows[:limit] if email else rows
        parts.append(table(headers, shown, email))
        if email and len(rows) > limit:
            parts.append(f'<p style="color:#666">…and {len(rows) - limit} more in the full report.</p>')

    block("Topics differ between manifest and GitHub", DRIFT_HEADERS,
          [[repo_link(d["full_name"], d["url"]), esc(d["team"]), topic_list(d["github_only"]),
            topic_list(d["manifest_only"])] for d in c["topic_drift"]])
    block("In the manifest but not found on GitHub", ["Repo", "Team"],
          [[esc(e["full_name"]), esc(e["team"])] for e in c["not_on_github"]])
    vocab = c["vocabulary"]
    if vocab["present"]:
        if vocab["github_not_in_vocab"]:
            parts.append(heading(f"Topics in use on GitHub but missing from the manifest's topic list "
                                 f"({len(vocab['github_not_in_vocab'])})"))
            parts.append(f"<p>{esc(', '.join(vocab['github_not_in_vocab']))}</p>")
        if vocab["vocab_unused"] and not email:
            parts.append(heading(f"In the manifest's topic list but unused by any manifest repo "
                                 f"({len(vocab['vocab_unused'])})"))
            parts.append(f"<p>{esc(', '.join(vocab['vocab_unused']))}</p>")
    if not email:
        if c["multi_team"]:
            block("Repos listed under more than one team", ["Repo", "Teams"],
                  [[esc(x["repo"]), esc(", ".join(x["teams"]))] for x in c["multi_team"]])
        if c["outside_scanned_orgs"]:
            block("In the manifest but outside the scanned orgs (not checked)", ["Repo", "Team"],
                  [[esc(e["full_name"]), esc(e["team"])] for e in c["outside_scanned_orgs"]])
        notes = []
        if m["unmapped_teams"]:
            notes.append("Manifest teams with no entry in <code>teams.yml</code> (topics compared, but not merged "
                         f"into a registry): {esc(', '.join(m['unmapped_teams']))}.")
        if m.get("skipped_keys"):
            notes.append(f"Top-level manifest keys skipped as not team data: {esc(', '.join(m['skipped_keys']))}.")
        parts += [f"<p>{n}</p>" for n in notes]
    if len(parts) == 2:
        parts.append('<p style="color:#666">Manifest and GitHub are in sync.</p>' if email else "<p>In sync.</p>")
    return "\n".join(parts)


# ------------------------------------------------------ governance + trend

def pct(value) -> str:
    return "–" if value is None else f"{value:.1f}%"


def trend_table(history: dict | None, email: bool, points: int = 8) -> str:
    rows_in = (history or {}).get("points", [])[-points:]
    if len(rows_in) < 2:
        return "<p>Trend starts with the next run.</p>" if rows_in else ""
    rows, prev = [], None
    for p in rows_in:
        o, tiers = p["overall"], p["tiers"]
        delta = "" if prev is None else f" ({o['labelled'] - prev['labelled']:+d})"
        rows.append([esc(p["date"]), esc(o["known"]), esc(f"{o['labelled']}{delta}"), esc(pct(o["pct_known"])),
                     esc(pct(o["pct_estimated"])), esc(tiers["new"]), esc(tiers["overdue"]), esc(tiers["backlog"])])
        prev = o
    return table(["Date", "Known repos", "Labelled", "Coverage (known)", "Coverage (estimated)", "New",
                  "Overdue", "Backlog"], rows, email)


def overdue_list(results: dict) -> list[dict]:
    """Unique overdue repos (registry repos missing their label first, then likely-member candidates)."""
    seen, rows = set(), []
    for t in results["teams"].values():
        for r in t["missing_topic"] + t["missing_property"]:
            if r.get("tier") == "overdue" and r["full_name"] not in seen:
                seen.add(r["full_name"])
                rows.append({**r, "team": t["display_name"], "owners": [], "why": "in the registry but not labelled"})
    for t in results["teams"].values():
        for c in t["candidates"]:
            if c["bucket"] in ("high", "medium") and c.get("tier") == "overdue" and c["full_name"] not in seen:
                seen.add(c["full_name"])
                rows.append({**c, "team": t["display_name"], "why": "; ".join(c["reasons"])})
    return sorted(rows, key=lambda r: r["created_at"] or "")


def governance_section(results: dict, history: dict | None, email: bool, limit: int = 10) -> str:
    cov, gov = results.get("coverage"), results.get("governance")
    if not cov or not gov:
        return ""
    t = gov["unlabelled"]
    policy = (f"Policy: a repo created on or after {esc(gov['policy_start'])} should be labelled within "
              f"{gov['grace_days']} days; older repos are the backlog, burned down in bulk."
              if gov["policy_start"] else
              f"No policy start date is set, so repos older than {gov['grace_days']} days count as backlog.")
    heading = ('<h3 style="margin:18px 0 4px">Governance &amp; coverage</h3>' if email
               else "<h2>Governance &amp; coverage</h2>")
    body = [heading,
            f"<p><strong>{esc(pct(cov['pct_known']))}</strong> of {cov['known']} known repos carry their label "
            f"({cov['labelled']} labelled). Counting {cov['likely_unlabelled']} likely-but-unlabelled repos the "
            f"estimate is <strong>{esc(pct(cov['pct_estimated']))}</strong>.</p>",
            f"<p>Unlabelled repos needing action ({gov['unlabelled_total']}): <strong>{t['new']}</strong> new "
            f"(inside the grace period), <strong>{t['overdue']}</strong> overdue, {t['backlog']} backlog.</p>",
            f"<p>{policy}</p>"]
    overdue = overdue_list(results)
    if overdue:
        shown = overdue[:limit] if email else overdue
        body += [f"<p><strong>Overdue ({len(overdue)}): please label, or tell us it isn't ours</strong></p>" if email
                 else f"<h3>Overdue ({len(overdue)})</h3>",
                 table(["Repo", "Team", "Created", "Likely owners", "Why it's listed"],
                       [[repo_link(r["full_name"], r["url"]), esc(r["team"]), esc(short_date(r["created_at"])),
                         owners_cell(r["owners"]), esc(r["why"])] for r in shown], email)]
        if email and len(overdue) > limit:
            body.append(f'<p style="color:#666">…and {len(overdue) - limit} more in the full report.</p>')
    trend = trend_table(history, email, 4 if email else 8)
    if trend:
        body += ["<p><strong>Trend</strong></p>" if email else "<h3>Trend</h3>", trend]
    return "\n".join(body)


# ------------------------------------------------------------- confluence

def team_section(t: dict) -> str:
    parts = [f"<h2>{esc(t['display_name'])} <code>{esc(team_label(t))}</code></h2>",
             f"<p>{len(t['members'])} team members tracked; {len(t['known_repos'])} known repos.</p>"]
    if t.get("team_error"):
        parts.append(info_panel(f"<p>Could not read GitHub team <code>{esc(t['github_team'])}</code>: "
                                f"{esc(t['team_error'])}. Access and membership signals are missing.</p>"))
    if t["missing_topic"]:
        parts += [f"<h3>In registry, missing the <code>{esc(t['topic'])}</code> topic ({len(t['missing_topic'])})</h3>",
                  table(REPO_HEADERS, repo_rows(t["missing_topic"]))]
    if t.get("missing_property"):
        parts += [f"<h3>In registry, missing custom property <code>{esc(t['property_rule'])}</code> "
                  f"({len(t['missing_property'])})</h3>", table(REPO_HEADERS, repo_rows(t["missing_property"]))]
    if t["unregistered"]:
        parts += [f"<h3>Labelled <code>{esc(team_label(t))}</code> but not in registry ({len(t['unregistered'])})</h3>",
                  table(REPO_HEADERS, repo_rows(t["unregistered"]))]
    if t["registry_not_found"]:
        items = "".join(f"<li>{esc(n)}</li>" for n in t["registry_not_found"])
        parts += [f"<h3>Registry entries not found in scan ({len(t['registry_not_found'])})</h3>",
                  f"<p>Renamed, deleted, or outside the scanned orgs.</p><ul>{items}</ul>"]
    hot = [c for c in t["candidates"] if c["bucket"] in ("high", "medium")]
    low = [c for c in t["candidates"] if c["bucket"] == "low"]
    parts.append(f"<h3>Unlabelled repos to consider ({len(hot)} high/medium, {len(low)} low)</h3>")
    parts.append(table(CAND_HEADERS, candidate_rows(hot, False)) if hot else "<p>None.</p>")
    if low:
        parts.append(expand(f"Low-confidence candidates ({len(low)})", table(CAND_HEADERS, candidate_rows(low, False))))
    show_prop = bool(t.get("property_rule"))
    headers = ["Repo", "Topic"] + (["Property"] if show_prop else []) + ["In registry", "", "Last push"]
    known_rows = []
    for r in t["known_repos"]:
        row = [repo_link(r["full_name"], r["url"]), "✔" if r["tagged"] else "–"]
        if show_prop:
            row.append("✔" if r.get("has_property") else "–")
        row += ["✔" if r["in_registry"] else "–", "archived" if r["archived"] else "", esc(short_date(r["pushed_at"]))]
        known_rows.append(row)
    parts.append(expand(f"All known {t['display_name']} repos ({len(known_rows)})", table(headers, known_rows)))
    return "\n".join(parts)


def property_notice(results: dict, email: bool) -> str:
    """Config/permission problems with custom properties - shown on the page and in the email."""
    props = results.get("properties") or {}
    messages = ([props["error"]] if props.get("error") else []) + list(props.get("warnings") or [])
    if not messages:
        return ""
    items = "".join(f"<li>{esc(m)}</li>" for m in messages)
    if email:
        return f'<p style="color:#b71c1c"><strong>Custom properties need attention:</strong></p><ul>{items}</ul>'
    return info_panel(f"<p><strong>Custom properties need attention:</strong></p><ul>{items}</ul>")


def confluence_page(results: dict, suggestions: str, title: str, history: dict | None = None) -> str:
    banner = info_panel(
        f"<p><strong>Auto-generated</strong> {esc(results['generated_at'])} from GitHub org(s) "
        f"{esc(', '.join(results['orgs']))}. {results['repos_scanned']} repos scanned; activity looked back "
        f"{results['lookback_months']} months (since {esc(results['cutoff'][:10])}).</p>"
        "<p>Do not edit this page: changes are overwritten on the next run. Edit "
        "<code>config/teams.yml</code> in the info-reports repo to change the registry, exclusions or members.</p>")
    parts = [banner, property_notice(results, False), "<h2>Summary</h2>", summary_table(results, False),
             governance_section(results, history, False)]
    parts += [team_section(t) for t in results["teams"].values()]
    parts.append(manifest_section(results.get("manifest", {}), email=False))
    parts += ["<h2>Suggested registry changes</h2>",
              "<p>Paste into <code>config/teams.yml</code> after review.</p>", code_block(suggestions)]
    return "\n".join(parts)


# ------------------------------------------------------------------- email

def email_section(t: dict, limit: int) -> str:
    style = 'style="margin:18px 0 4px"'
    parts = [f"<h3 {style}>{esc(t['display_name'])} <code>{esc(team_label(t))}</code></h3>"]

    def capped(title: str, headers, rows) -> None:
        if not rows:
            return
        parts.append(f"<p style=\"margin:10px 0 2px\"><strong>{esc(title)} ({len(rows)})</strong></p>")
        parts.append(table(headers, rows[:limit], True))
        if len(rows) > limit:
            parts.append(f"<p style=\"color:#666\">…and {len(rows) - limit} more in the full report.</p>")

    capped(f"In registry, missing the '{t['topic']}' topic", REPO_HEADERS, repo_rows(t["missing_topic"]))
    capped(f"In registry, missing property {t.get('property_rule')}", REPO_HEADERS, repo_rows(t.get("missing_property", [])))
    capped(f"Labelled {team_label(t)} but not in registry", REPO_HEADERS, repo_rows(t["unregistered"]))
    capped("Registry entries not found", ["Repo"], [[esc(n)] for n in t["registry_not_found"]])
    hot = [c for c in t["candidates"] if c["bucket"] in ("high", "medium")]
    capped("Unlabelled repos to consider", CAND_HEADERS, candidate_rows(hot, True))
    if len(parts) == 1:
        parts.append('<p style="color:#666">Nothing needs attention.</p>')
    return "\n".join(parts)


def email_body(results: dict, title: str, limit: int, history: dict | None = None) -> str:
    test = os.environ.get("EMAIL_TEST_MODE", "").lower() == "true"
    link = os.environ.get("CONFLUENCE_PAGE_URL")
    intro = (f"Here is what the scan found across <strong>{esc(', '.join(results['orgs']))}</strong> "
             f"({results['repos_scanned']} repos, activity since {esc(results['cutoff'][:10])}). "
             "Repos tagged with a team topic are listed as-is; the candidate lists are untagged repos that look "
             "like they may belong to the team - please confirm or tell us to exclude them.")
    parts = ['<html><body style="font-family:Arial,Helvetica,sans-serif;font-size:14px;color:#222;max-width:900px">']
    if test:
        parts.append('<p style="background:#fff3cd;padding:8px;border:1px solid #ffe08a">'
                     "<strong>TEST SEND</strong> - this went to a small group, not the full team.</p>")
    parts += [f"<h2>{esc(title)}</h2>", f"<p>{intro}</p>", property_notice(results, True), summary_table(results, True),
              governance_section(results, history, True, limit)]
    parts += [email_section(t, limit) for t in results["teams"].values()]
    parts.append(manifest_section(results.get("manifest", {}), email=True, limit=limit))
    if link:
        parts.append(f'<p style="margin-top:20px">Full report: <a href="{esc(link)}">{esc(link)}</a></p>')
    parts.append('<p style="color:#888;font-size:12px">Generated automatically. To change the lists, edit '
                 "config/teams.yml in the info-reports repo.</p></body></html>")
    return "\n".join(parts)


def email_subject(results: dict) -> str:
    prefix = os.environ.get("EMAIL_SUBJECT_PREFIX", "")
    day = results["generated_at"][:10]
    n = results["total_actions"]
    what = f"{n} item{'s' if n != 1 else ''} need attention" if n else "no action needed"
    return f"{prefix}GitHub topics report {day}: {what}"


def main() -> int:
    results = read_json("results.json")
    history = read_json_optional("history.json")
    directory = out_dir()
    title = os.environ.get("REPORT_TITLE", "GitHub Topics Report")
    limit = int(os.environ.get("EMAIL_MAX_ROWS", "15"))
    suggestions = (directory / "registry_suggestions.yml").read_text(encoding="utf-8")
    (directory / "confluence.html").write_text(confluence_page(results, suggestions, title, history), encoding="utf-8")
    (directory / "email.html").write_text(email_body(results, title, limit, history), encoding="utf-8")
    (directory / "email_subject.txt").write_text(email_subject(results), encoding="utf-8")
    log(f"Rendered confluence.html, email.html, email_subject.txt in {directory}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
