"""Stage 3: turn raw API responses into flat entities.

Entities: accounts, policies, conditions, destinations, channels, workflows,
muting_rules. Team ownership is NOT decided here; nr_discovery.ownership fills
the owner_* fields next. Unknown values stay None in JSON and are blank in CSV.
"""
from __future__ import annotations

import csv
import json
import re
from pathlib import Path
from typing import Any, Dict, List, Optional

from .masking import host_of


def read_json(path: Path) -> Any:
    return json.loads(Path(path).read_text(encoding="utf-8"))


def load_raw(run_dir: Path) -> Dict[str, Dict[str, Any]]:
    """{account_id: {object: payload}} from <run>/raw/<account>/<object>.json"""
    raw: Dict[str, Dict[str, Any]] = {}
    root = Path(run_dir) / "raw"
    if not root.exists():
        return raw
    for acct_dir in sorted(p for p in root.iterdir() if p.is_dir()):
        raw[acct_dir.name] = {f.stem: read_json(f) for f in sorted(acct_dir.glob("*.json"))}
    return raw


def owner_defaults() -> Dict[str, Any]:
    return {"owner_team": "unassigned", "owner_confidence": "none", "owner_status": "unowned",
            "owner_evidence": [], "owner_candidates": "", "owner_flags": [], "used_by_teams": []}


def _family(nr_type: Optional[str]) -> str:
    return "nrql_" + str(nr_type or "unknown").lower()


def _threshold_summary(terms: Any) -> str:
    parts = []
    for t in terms or []:
        parts.append("%s %s %s for %ss" % (t.get("priority", ""), t.get("operator", ""),
                                            t.get("threshold", ""), t.get("thresholdDuration", "")))
    return "; ".join(p.strip() for p in parts)


def _workflow_row(account_id: str, w: Dict[str, Any]) -> Dict[str, Any]:
    flt = w.get("issuesFilter") or {}
    predicates = flt.get("predicates") or []
    pred_text = ["%s %s %s" % (p.get("attribute", ""), p.get("operator", ""), ",".join(map(str, p.get("values") or [])))
                 for p in predicates]
    policy_ids: List[str] = []
    for p in predicates:
        if str(p.get("attribute", "")).endswith("policyIds"):
            policy_ids.extend(str(v) for v in (p.get("values") or []))
    configs = w.get("destinationConfigurations") or []
    triggers = sorted({t for c in configs for t in (c.get("notificationTriggers") or [])})
    known = "issuesFilter" in w
    row = {
        "account_id": account_id, "workflow_id": str(w.get("id")), "name": w.get("name", ""),
        "enabled": w.get("workflowEnabled"), "filter_predicates": pred_text, "filter_known": known,
        "catch_all": (not predicates) if known else None, "policy_ids_filtered": policy_ids,
        "channel_ids": [str(c.get("channelId")) for c in configs if c.get("channelId")],
        "notification_triggers": triggers, "enrichment_count": len(w.get("enrichments") or []),
        "last_run": w.get("lastRun"),
        "_predicates": [{"attribute": p.get("attribute", ""), "operator": p.get("operator", ""),
                         "values": [str(v) for v in (p.get("values") or [])]} for p in predicates],
    }
    row.update(owner_defaults())
    return row


def _mute_targets(rule: Dict[str, Any]):
    """CONFIRM: muting rule `condition.conditions[].attribute` names. Policy and condition
    IDs are picked out by attribute names containing policy id / condition id."""
    preds = (rule.get("condition") or {}).get("conditions") or []
    policies: List[str] = []
    conditions: List[str] = []
    text: List[str] = []
    for p in preds:
        attr = str(p.get("attribute", ""))
        vals = [str(v) for v in (p.get("values") or [])]
        text.append("%s %s %s" % (attr, p.get("operator", ""), ",".join(vals)))
        if re.search(r"policy.?id", attr, re.I):
            policies.extend(vals)
        elif re.search(r"condition.?id", attr, re.I):
            conditions.extend(vals)
    return policies, conditions, text


def build_entities(raw: Dict[str, Dict[str, Any]], account_names: Optional[Dict[str, str]] = None) -> Dict[str, Any]:
    account_names = account_names or {}
    ent: Dict[str, Any] = {k: [] for k in ("accounts", "policies", "conditions", "destinations", "channels", "workflows", "muting_rules")}
    collected: Dict[str, Dict[str, bool]] = {}
    destinations: Dict[str, Dict[str, Any]] = {}

    for account_id, objs in raw.items():
        collected[account_id] = {name: True for name in objs}
        ent["accounts"].append({"account_id": account_id, "name": account_names.get(account_id, "")})

        for p in (objs.get("policies") or {}).get("items", []):
            row = {"account_id": account_id, "policy_id": str(p.get("id")), "name": p.get("name", ""),
                   "incident_preference": p.get("incidentPreference"), "condition_count": 0, "managed_by": "unknown"}
            row.update(owner_defaults())
            ent["policies"].append(row)

        for c in (objs.get("nrql_conditions") or {}).get("items", []):
            exp = c.get("expiration") if "expiration" in c else "absent"
            row = {
                "account_id": account_id, "policy_id": str(c.get("policyId")), "condition_id": str(c.get("id")),
                "name": c.get("name", ""), "family": _family(c.get("type")), "source": "nerdgraph",
                "enabled": c.get("enabled"), "nrql_query": (c.get("nrql") or {}).get("query"),
                "runbook_url": c.get("runbookUrl") if "runbookUrl" in c else None,
                "runbook_known": "runbookUrl" in c,
                "loss_of_signal_set": None if exp == "absent" else bool(exp and exp.get("expirationDuration")),
                "thresholds": _threshold_summary(c.get("terms")), "targeted_entities": "",
            }
            row.update(owner_defaults())
            ent["conditions"].append(row)

        for c in (objs.get("legacy_conditions") or {}).get("items", []):
            row = {
                "account_id": account_id, "policy_id": str(c.get("_policy_id")), "condition_id": str(c.get("id")),
                "name": c.get("name", ""), "family": c.get("_family", "legacy"), "source": "rest_v2",
                "enabled": c.get("enabled"), "nrql_query": None, "runbook_url": c.get("runbook_url"),
                "runbook_known": False, "loss_of_signal_set": None, "thresholds": "",
                "targeted_entities": ";".join(str(e) for e in (c.get("entities") or [])),
            }
            row.update(owner_defaults())
            ent["conditions"].append(row)

        for d in (objs.get("destinations") or {}).get("items", []):
            did = str(d.get("id"))
            scope = d.get("scope") or {}
            props = {p.get("key"): p.get("value") for p in (d.get("properties") or []) if isinstance(p, dict)}
            host = host_of(props.get("url", "")) if props else ""
            row = destinations.get(did)
            if row is None:
                row = {"account_id": account_id, "destination_id": did, "name": d.get("name", ""), "type": d.get("type"),
                       "scope_type": scope.get("type", "ACCOUNT"), "scope_id": str(scope.get("id", account_id)),
                       "active": d.get("active"), "host_only": host, "seen_in_accounts": []}
                row.update(owner_defaults())
                destinations[did] = row
            row["seen_in_accounts"].append(account_id)

        for ch in (objs.get("channels") or {}).get("items", []):
            row = {"account_id": account_id, "channel_id": str(ch.get("id")), "name": ch.get("name", ""),
                   "type": ch.get("type"), "product": ch.get("product"),
                   "destination_id": str(ch["destinationId"]) if ch.get("destinationId") else None}
            row.update(owner_defaults())
            ent["channels"].append(row)

        for w in (objs.get("workflows") or {}).get("items", []):
            ent["workflows"].append(_workflow_row(account_id, w))

        for m in (objs.get("muting_rules") or {}).get("items", []):
            sched = m.get("schedule") if "schedule" in m else "absent"
            policies, conditions, text = _mute_targets(m)
            row = {
                "account_id": account_id, "rule_id": str(m.get("id")), "name": m.get("name", ""),
                "enabled": m.get("enabled"), "schedule_known": sched != "absent",
                "has_schedule": bool(sched) if sched != "absent" else None,
                "schedule_end": (sched or {}).get("endTime") if sched not in ("absent", None) else None,
                "targets_known": "condition" in m, "target_policy_ids": policies,
                "target_condition_ids": conditions, "target_predicates": text,
            }
            row.update(owner_defaults())
            ent["muting_rules"].append(row)

    ent["destinations"] = list(destinations.values())
    counts: Dict[tuple, int] = {}
    for c in ent["conditions"]:
        key = (c["account_id"], c["policy_id"])
        counts[key] = counts.get(key, 0) + 1
    for p in ent["policies"]:
        p["condition_count"] = counts.get((p["account_id"], p["policy_id"]), 0)
    ent["_collected"] = collected
    return ent


def _cell(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (list, tuple, set)):
        return ";".join(str(v) for v in value)
    return str(value)


def write_csv(path: Path, rows: List[Dict[str, Any]], fieldnames: Optional[List[str]] = None) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    names = fieldnames or ([k for k in rows[0].keys() if not k.startswith("_")] if rows else [])
    with open(path, "w", newline="", encoding="utf-8") as fh:
        writer = csv.DictWriter(fh, fieldnames=names, extrasaction="ignore")
        writer.writeheader()
        for row in rows:
            writer.writerow({k: _cell(row.get(k)) for k in names})


def write_entities(run_dir: Path, ent: Dict[str, Any]) -> None:
    out = Path(run_dir) / "normalized"
    out.mkdir(parents=True, exist_ok=True)
    for name, rows in ent.items():
        if name.startswith("_"):
            continue
        (out / ("%s.json" % name)).write_text(json.dumps(rows, indent=2, sort_keys=True), encoding="utf-8")
        write_csv(out / ("%s.csv" % name), rows)


def read_entities(run_dir: Path) -> Dict[str, Any]:
    out = Path(run_dir) / "normalized"
    ent = {f.stem: read_json(f) for f in sorted(out.glob("*.json"))}
    raw = load_raw(run_dir)
    ent["_collected"] = {a: {n: True for n in objs} for a, objs in raw.items()}
    ent["_ownership"] = (Path(run_dir) / "ownership" / "summary.json").exists()
    return ent
