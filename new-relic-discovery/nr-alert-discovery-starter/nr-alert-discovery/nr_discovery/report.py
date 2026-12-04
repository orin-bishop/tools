"""Stage 5: render a static, internal-use HTML report.

Built for the strictest Confluence case: well-formed XHTML, inline styles only,
no <style> blocks, no scripts, no external assets. Two files are written:
  report_fragment.html   body content only (for storage-format style publishing)
  report.html            the same content wrapped in a full page (for browsers/attachments)
"""
from __future__ import annotations

from collections import Counter
from html import escape
from typing import Any, Dict, List, Sequence

from .findings import RULES
from .gap import CLASSES

_TABLE = 'style="border-collapse:collapse;width:100%;font-size:13px"'
_TH = 'style="border:1px solid #c1c7d0;padding:4px 8px;background:#f4f5f7;text-align:left"'
_TD = 'style="border:1px solid #c1c7d0;padding:4px 8px;vertical-align:top"'
_BANNER = 'style="border:1px solid #c1c7d0;background:#fffae6;padding:8px 12px;margin:0 0 16px 0"'


def _cell(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (list, tuple, set)):
        return "; ".join(str(v) for v in value)
    return str(value)


def esc(value: Any) -> str:
    return escape(_cell(value), quote=True)


def table(headers: Sequence[str], rows: Sequence[Sequence[Any]], max_rows: int = 150, note_file: str = "") -> str:
    if not rows:
        return "<p>None found.</p>"
    parts = ["<table %s><thead><tr>" % _TABLE]
    parts += ["<th %s>%s</th>" % (_TH, esc(h)) for h in headers]
    parts.append("</tr></thead><tbody>")
    for row in rows[:max_rows]:
        parts.append("<tr>" + "".join("<td %s>%s</td>" % (_TD, esc(v)) for v in row) + "</tr>")
    parts.append("</tbody></table>")
    if len(rows) > max_rows:
        tail = " Full data: %s." % esc(note_file) if note_file else ""
        parts.append("<p>Showing the first %d of %d rows.%s</p>" % (max_rows, len(rows), tail))
    return "".join(parts)


def _counts(items: Sequence[Dict[str, Any]], key: str) -> List[List[Any]]:
    c = Counter(_cell(i.get(key)) or "unknown" for i in items)
    return [[k, v] for k, v in sorted(c.items(), key=lambda kv: (-kv[1], kv[0]))]


def _ownership_section(own: Any, max_rows: int) -> List[str]:
    out: List[str] = ["<h2>Ownership</h2>"]
    if not own:
        out.append("<p>The ownership stage has not run, so no owners are shown.</p>")
        return out
    summary, rows = own["summary"], own["rows"]
    loaded = summary.get("rules_loaded", {})
    out.append("<p>Owners are decided by the rules in the ownership folder (%s naming rule(s), %s service rule(s), %s account default(s), "
               "%s override(s), %s team(s) in the registry), then carried along the links between objects. Every decision keeps its evidence in "
               "ownership.csv; links are in relationships.csv.</p>" % (esc(loaded.get("name_rules")), esc(loaded.get("services")),
                                                                      esc(loaded.get("accounts")), esc(loaded.get("overrides")), esc(loaded.get("teams"))))
    if not summary.get("registry_loaded"):
        out.append("<p><strong>No team registry (teams.csv) was loaded</strong>, so team names are not validated.</p>")
    status_labels = [("owned", "One team, clear winner"), ("shared", "Used by more than one team"),
                     ("conflict", "Teams tie; a person must decide"), ("unowned", "No signal found")]
    counts = summary.get("status_counts", {})
    out.append(table(["Status", "Meaning", "Objects"], [[s, label, counts.get(s, 0)] for s, label in status_labels]))
    types = ["policy", "condition", "workflow", "channel", "destination", "muting_rule"]
    matrix = summary.get("team_matrix", {})
    out.append("<h3>Objects by owner</h3>")
    out.append(table(["Owner"] + types + ["Total"],
                     [[team] + [cnt.get(t, 0) for t in types] + [sum(cnt.values())] for team, cnt in matrix.items()], max_rows, "ownership/ownership.csv"))
    attention = [r for r in rows if (r["owner_status"] in ("conflict", "shared") or (r["owner_status"] == "unowned" and r["object_type"] != "condition"))]
    attention.sort(key=lambda r: ({"conflict": 0, "unowned": 1, "shared": 2}.get(r["owner_status"], 3), r["object_type"], r["name"]))
    out.append("<h3>Needs a decision or a review with several teams</h3>")
    out.append(table(["Status", "Type", "Account", "Name", "Owner", "Candidates", "Used by", "Evidence"],
                     [[r["owner_status"], r["object_type"], r["account_id"], r["name"], r["owner_team"], r["candidates"], r["used_by_teams"], (r["evidence"] or "")[:160]]
                      for r in attention], max_rows, "ownership/ownership.csv"))
    out.append("<h3>What is doing the work</h3>")
    out.append(table(["Winning signal", "Objects"], [[k, v] for k, v in summary.get("evidence_sources", {}).items()]))
    if summary.get("registry_teams_without_objects"):
        out.append("<p>Teams in the registry with no objects found: %s.</p>" % esc(", ".join(summary["registry_teams_without_objects"])))
    if summary.get("teams_not_in_registry"):
        out.append("<p>Teams named by rules but missing from the registry: %s.</p>" % esc(", ".join(summary["teams_not_in_registry"])))
    return out


def render_fragment(ctx: Dict[str, Any], max_rows: int = 150) -> str:
    ent = ctx["entities"]
    findings = ctx["findings"]
    gap_rows = ctx["gap_rows"]
    summary = ctx["summary"]
    statuses = ctx.get("statuses", [])
    out: List[str] = []

    ok_accounts = {s["account_id"] for s in statuses if s["status"] in ("ok", "partial")}
    total_objects = len(gap_rows)
    covered = sum(1 for r in gap_rows if r["class"] == "covered")
    pct = round(100.0 * covered / total_objects, 1) if total_objects else 0.0
    by_sev = Counter(f["severity"] for f in findings)

    out.append("<h1>New Relic alerting discovery</h1>")
    out.append('<div %s><p><strong>Internal use only.</strong> Generated by pipeline run %s on %s. '
               "Do not edit this page by hand; the next run replaces it.</p></div>" % (_BANNER, esc(ctx["run_id"]), esc(ctx["generated"])))
    if not ctx.get("terraform_input"):
        out.append("<p><strong>No Terraform input was supplied.</strong> Every object is shown as not covered; "
                   "coverage figures are not meaningful until a state file or tfvars directory is provided.</p>")

    out.append("<h2>Summary</h2>")
    out.append(table(["Measure", "Value"], [
        ["Accounts with data", len(ok_accounts)], ["Policies", len(ent["policies"])],
        ["Conditions", len(ent["conditions"])], ["Destinations", len(ent["destinations"])],
        ["Channels", len(ent["channels"])], ["Workflows", len(ent["workflows"])],
        ["Muting rules", len(ent["muting_rules"])],
        ["Findings (high / medium / low / info)", "%d / %d / %d / %d" % (by_sev["high"], by_sev["medium"], by_sev["low"], by_sev["info"])],
        ["Objects covered by Terraform state", "%d of %d (%s%%)" % (covered, total_objects, pct)],
    ]))

    out.append("<h2>Coverage by team</h2>")
    out.append("<p>Teams come from the ownership rules (see Ownership below). The labels unassigned, unresolved and shared are not teams: they mark objects that still need a decision.</p>")
    hdr = ["Team", "Total"] + CLASSES + ["Covered %"]
    out.append(table(hdr, [[r["team"], r["total"]] + [r[c] for c in CLASSES] + [r["covered_pct"]] for r in summary["coverage_by_team"]],
                     max_rows, "coverage_by_team.csv"))
    out.append("<h3>Coverage by object type</h3>")
    out.append(table(["Object type", "Total"] + CLASSES + ["Covered %"],
                     [[r["object_type"], r["total"]] + [r[c] for c in CLASSES] + [r["covered_pct"]] for r in summary["coverage_by_type"]]))

    out.extend(_ownership_section(ctx.get("ownership"), max_rows))

    out.append("<h2>Inventory</h2>")
    out.append("<h3>Policies</h3>")
    out.append(table(["Account", "Policy ID", "Name", "Owner", "Confidence", "Status", "Conditions", "Managed by"],
                     [[p["account_id"], p["policy_id"], p["name"], p["owner_team"], p["owner_confidence"], p["owner_status"], p["condition_count"], p["managed_by"]] for p in ent["policies"]],
                     max_rows, "normalized/policies.csv"))
    out.append("<h3>Conditions by family</h3>")
    out.append(table(["Family", "Count"], _counts(ent["conditions"], "family")))
    out.append(table(["Account", "Policy ID", "Condition ID", "Name", "Family", "Enabled", "Owner", "Source"],
                     [[c["account_id"], c["policy_id"], c["condition_id"], c["name"], c["family"], c["enabled"], c["owner_team"], c["source"]] for c in ent["conditions"]],
                     max_rows, "normalized/conditions.csv"))
    out.append("<h3>Destinations</h3>")
    out.append(table(["Type", "Count"], _counts(ent["destinations"], "type")))
    out.append(table(["Name", "Type", "Scope", "Host", "Active", "Owner", "Used by"],
                     [[d["name"], d["type"], d["scope_type"], d["host_only"], d["active"], d["owner_team"], d["used_by_teams"]] for d in ent["destinations"]],
                     max_rows, "normalized/destinations.csv"))
    out.append("<h3>Workflows</h3>")
    out.append(table(["Account", "Name", "Enabled", "Filter", "Channels", "Triggers", "Owner", "Used by"],
                     [[w["account_id"], w["name"], w["enabled"], w["filter_predicates"] or "(all issues)", len(w["channel_ids"]), w["notification_triggers"], w["owner_team"], w["used_by_teams"]] for w in ent["workflows"]],
                     max_rows, "normalized/workflows.csv"))
    out.append("<h3>Muting rules</h3>")
    out.append(table(["Account", "Name", "Enabled", "End time", "Mutes", "Owner"],
                     [[m["account_id"], m["name"], m["enabled"], m["schedule_end"], m["target_predicates"], m["owner_team"]] for m in ent["muting_rules"]],
                     max_rows, "normalized/muting_rules.csv"))

    out.append("<h2>Notification gaps</h2>")
    gaps = [f for f in findings if f["rule"] in ("POLICY_NOT_ROUTED", "POLICY_ROUTING_UNCERTAIN")]
    out.append(table(["Severity", "Rule", "Account", "Policy ID", "Name"],
                     [[f["severity"], f["rule"], f["account_id"], f["object_id"], f["name"]] for f in gaps], max_rows, "findings.csv"))

    out.append("<h2>Terraform backlog</h2>")
    out.append("<p>Capabilities the modules do not express, ranked by the number of existing objects each would unblock.</p>")
    out.append(table(["Capability gap", "Objects"], [[b["capability_gap"], b["objects"]] for b in summary["backlog"]], max_rows, "backlog.csv"))

    out.append("<h2>Hygiene findings</h2>")
    counts = Counter(f["rule"] for f in findings)
    out.append(table(["Rule", "Severity", "Meaning", "Count"],
                     [[r, RULES[r][0], RULES[r][1], counts.get(r, 0)] for r in RULES]))
    rest = [f for f in findings if f["rule"] not in ("POLICY_NOT_ROUTED", "POLICY_ROUTING_UNCERTAIN")]
    out.append(table(["Severity", "Rule", "Account", "Object", "Name", "Detail"],
                     [[f["severity"], f["rule"], f["account_id"], "%s %s" % (f["object_type"], f["object_id"]), f["name"], f["detail"]] for f in rest],
                     max_rows, "findings.csv"))

    out.append("<h2>Appendix</h2>")
    out.append("<h3>Collection status</h3>")
    out.append(table(["Account", "Object", "Status", "Query tier", "Count", "Error"],
                     [[s["account_id"], s["object"], s["status"], s.get("tier"), s.get("count"), s.get("error")] for s in statuses], max_rows, "collect_status.json"))
    if ctx.get("notes"):
        out.append("<h3>Checks that were skipped</h3><ul>" + "".join("<li>%s</li>" % esc(n) for n in ctx["notes"]) + "</ul>")
    out.append("<h3>Method</h3>")
    out.append("<p>Read-only queries through NerdGraph, plus REST v2 for legacy conditions. Query tier 0 is the richest query; "
               "a higher number means the collector fell back to fewer fields. Secrets are masked at collection time.</p>")
    return "".join(out)


def render_page(fragment: str, title: str = "New Relic alerting discovery") -> str:
    return ('<!DOCTYPE html><html><head><meta charset="utf-8"/><title>%s</title></head>'
            '<body style="font-family:Arial,Helvetica,sans-serif;max-width:1200px;margin:24px auto;padding:0 16px">%s</body></html>'
            % (esc(title), fragment))
