"""Stage 4a: hygiene and notification-path findings over the normalized entities.

Rules that need a field the collector could not fetch (for example conditions
collected without `enabled`, or workflows without `issuesFilter`) are skipped
and listed in `notes` so the report can say what was not checked.
"""
from __future__ import annotations

import re
from typing import Any, Dict, List, Tuple

RULES = {
    "POLICY_NOT_ROUTED": ("high", "Policy has conditions but no enabled workflow routes its issues to a channel"),
    "POLICY_ROUTING_UNCERTAIN": ("info", "Enabled workflows filter on attributes other than policy ID; routing needs a manual check"),
    "POLICY_NO_CONDITIONS": ("medium", "Policy has no conditions"),
    "CONDITION_DISABLED": ("low", "Condition is disabled"),
    "WORKFLOW_DISABLED": ("low", "Workflow is disabled"),
    "CHANNEL_UNUSED": ("low", "Channel is not used by any workflow"),
    "DESTINATION_UNUSED": ("low", "Destination is not used by any channel"),
    "DUPLICATE_NRQL": ("medium", "Same NRQL query appears in more than one condition"),
    "NRQL_NO_LOSS_OF_SIGNAL": ("low", "NRQL condition has no loss-of-signal setting"),
    "NRQL_NO_RUNBOOK": ("low", "NRQL condition has no runbook URL"),
    "MUTING_NO_END": ("medium", "Enabled muting rule has no schedule or no end time"),
    "OWNER_CONFLICT": ("high", "Two or more teams are equally likely owners; a person must decide"),
    "OWNER_UNASSIGNED": ("medium", "No rule or link identifies an owning team"),
    "OWNER_NOT_IN_REGISTRY": ("medium", "A rule assigned a team that is not in teams.csv"),
    "SHARED_RESOURCE": ("info", "Used by more than one team; changes need review with all of them"),
    "CROSS_TEAM_ROUTING": ("info", "Policy is routed by a workflow owned by a different team"),
}

_OWNER_SPECS = (("policy", "policies", "policy_id"), ("condition", "conditions", "condition_id"),
                ("workflow", "workflows", "workflow_id"), ("channel", "channels", "channel_id"),
                ("destination", "destinations", "destination_id"), ("muting_rule", "muting_rules", "rule_id"))
_SPECIAL = {"unassigned", "unresolved", "shared"}


def _ownership_findings(ent: Dict[str, Any], out: List[Dict[str, Any]]) -> None:
    for otype, key, id_field in _OWNER_SPECS:
        for r in ent.get(key, []):
            acct = r.get("account_id") or ""
            oid, name, status = r[id_field], r.get("name", ""), r.get("owner_status")
            if status == "conflict":
                _add(out, "OWNER_CONFLICT", acct, otype, oid, name, "Candidates: %s" % r.get("owner_candidates", ""))
            elif status == "unowned" and otype != "condition":
                _add(out, "OWNER_UNASSIGNED", acct, otype, oid, name)
            elif status == "shared" and otype in ("workflow", "channel", "destination"):
                _add(out, "SHARED_RESOURCE", acct, otype, oid, name, "Used by: %s" % ", ".join(r.get("used_by_teams") or []))
            for flag in r.get("owner_flags") or []:
                if flag.startswith("team_not_in_registry:"):
                    _add(out, "OWNER_NOT_IN_REGISTRY", acct, otype, oid, name, "Team '%s' is not in teams.csv" % flag.split(":", 1)[1])
            if otype == "policy" and r.get("owner_team") not in _SPECIAL:
                others = sorted(set(r.get("used_by_teams") or []) - {r.get("owner_team")})
                if others:
                    _add(out, "CROSS_TEAM_ROUTING", acct, otype, oid, name, "Routed by workflows owned by: %s" % ", ".join(others))

_WS = re.compile(r"\s+")


def _add(out, rule, account_id, object_type, object_id, name, detail=""):
    out.append({
        "finding_id": "%s:%s:%s" % (rule, account_id, object_id), "account_id": account_id,
        "object_type": object_type, "object_id": str(object_id), "name": name,
        "rule": rule, "severity": RULES[rule][0], "detail": detail or RULES[rule][1],
    })


def _route_state(policy_id: str, workflows: List[Dict[str, Any]]) -> str:
    enabled = [w for w in workflows if w.get("enabled") is not False and w.get("channel_ids")]
    if not enabled:
        return "none"
    for w in enabled:
        if not w.get("filter_predicates"):
            return "routed"  # no filter means every issue is sent
        if str(policy_id) in (w.get("policy_ids_filtered") or []):
            return "routed"
    if any(w.get("filter_predicates") and not w.get("policy_ids_filtered") for w in enabled):
        return "maybe"
    return "none"


def compute_findings(ent: Dict[str, Any]) -> Tuple[List[Dict[str, Any]], List[str]]:
    out: List[Dict[str, Any]] = []
    notes: List[str] = []
    collected = ent.get("_collected", {})

    wf_by_account: Dict[str, List[Dict[str, Any]]] = {}
    for w in ent.get("workflows", []):
        wf_by_account.setdefault(w["account_id"], []).append(w)

    for p in ent.get("policies", []):
        acct = p["account_id"]
        if p["condition_count"] == 0:
            _add(out, "POLICY_NO_CONDITIONS", acct, "policy", p["policy_id"], p["name"])
            continue
        if not collected.get(acct, {}).get("workflows"):
            continue
        wfs = wf_by_account.get(acct, [])
        if any(not w.get("filter_known", False) for w in wfs):
            note = "Routing checks skipped for account %s: workflow issue filters were not collected." % acct
            if note not in notes:
                notes.append(note)
            continue
        state = _route_state(p["policy_id"], wfs)
        if state == "none":
            _add(out, "POLICY_NOT_ROUTED", acct, "policy", p["policy_id"], p["name"])
        elif state == "maybe":
            _add(out, "POLICY_ROUTING_UNCERTAIN", acct, "policy", p["policy_id"], p["name"])

    cond_known = any(c.get("enabled") is not None for c in ent.get("conditions", []))
    if ent.get("conditions") and not cond_known:
        notes.append("Disabled-condition check skipped: the `enabled` field was not collected.")
    for c in ent.get("conditions", []):
        if c.get("enabled") is False:
            _add(out, "CONDITION_DISABLED", c["account_id"], "condition", c["condition_id"], c["name"])
        if c["family"].startswith("nrql_") and c.get("loss_of_signal_set") is False:
            _add(out, "NRQL_NO_LOSS_OF_SIGNAL", c["account_id"], "condition", c["condition_id"], c["name"])
        if c["family"].startswith("nrql_") and c.get("runbook_known") and not c.get("runbook_url"):
            _add(out, "NRQL_NO_RUNBOOK", c["account_id"], "condition", c["condition_id"], c["name"])

    groups: Dict[str, List[Dict[str, Any]]] = {}
    for c in ent.get("conditions", []):
        q = c.get("nrql_query")
        if q:
            groups.setdefault(_WS.sub(" ", q).strip().lower(), []).append(c)
    for members in groups.values():
        if len(members) > 1:
            for c in members:
                others = [m["condition_id"] for m in members if m is not c][:5]
                _add(out, "DUPLICATE_NRQL", c["account_id"], "condition", c["condition_id"], c["name"],
                     "Same query as condition(s) %s" % ", ".join(others))

    for w in ent.get("workflows", []):
        if w.get("enabled") is False:
            _add(out, "WORKFLOW_DISABLED", w["account_id"], "workflow", w["workflow_id"], w["name"])

    used_channels = {(w["account_id"], cid) for w in ent.get("workflows", []) for cid in w.get("channel_ids", [])}
    for ch in ent.get("channels", []):
        if collected.get(ch["account_id"], {}).get("workflows") and (ch["account_id"], ch["channel_id"]) not in used_channels:
            _add(out, "CHANNEL_UNUSED", ch["account_id"], "channel", ch["channel_id"], ch["name"])

    channels = ent.get("channels", [])
    if channels and all(ch.get("destination_id") for ch in channels):
        used_dest = {ch["destination_id"] for ch in channels}
        for d in ent.get("destinations", []):
            if d["destination_id"] not in used_dest:
                acct = (d.get("seen_in_accounts") or [""])[0]
                _add(out, "DESTINATION_UNUSED", acct, "destination", d["destination_id"], d["name"])
    elif channels:
        notes.append("Unused-destination check skipped: channel destination IDs were not collected.")

    for m in ent.get("muting_rules", []):
        if m.get("enabled") is not False and m.get("schedule_known") and (not m.get("has_schedule") or not m.get("schedule_end")):
            _add(out, "MUTING_NO_END", m["account_id"], "muting_rule", m["rule_id"], m["name"])

    if ent.get("_ownership"):
        _ownership_findings(ent, out)
    else:
        notes.append("Ownership checks skipped: the ownership stage has not run.")

    return out, notes
