"""Stage 4b: classify every discovered object against what Terraform can express.

Classes:
  covered                 ID found in Terraform state (high confidence)
  covered_low_confidence  name found in tfvars or state names only
  retire                  not covered, and has a stale/unused/disabled finding
  convertible             not covered, but a supported resource/type can express it
  needs_capability        not covered, and no module/resource/field expresses it

`capabilities.json` describes what YOUR modules express today. The shipped
defaults are a starting point (what the provider can do), not a statement about
your repo: edit them in phase 0.
"""
from __future__ import annotations

import json
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any, Dict, List, Optional

DEFAULT_CAPS = {
    "policy": True,
    "condition_families": ["nrql_static", "nrql_baseline", "nrql_outlier"],
    "destination_types": ["EMAIL", "SLACK", "WEBHOOK", "PAGERDUTY_SERVICE_INTEGRATION",
                          "PAGERDUTY_ACCOUNT_INTEGRATION", "SERVICE_NOW", "JIRA", "MOBILE_PUSH", "EVENT_BRIDGE"],
    "channel": True,
    "workflow": True,
    "muting_rule": False,
}

RETIRE_RULES = {"CONDITION_DISABLED", "WORKFLOW_DISABLED", "CHANNEL_UNUSED", "DESTINATION_UNUSED", "POLICY_NO_CONDITIONS"}
CLASSES = ["covered", "covered_low_confidence", "convertible", "needs_capability", "retire"]


def load_caps(path: Optional[Path]) -> Dict[str, Any]:
    caps = dict(DEFAULT_CAPS)
    if path:
        caps.update({k: v for k, v in json.loads(Path(path).read_text(encoding="utf-8")).items() if not k.startswith("_")})
    return caps


def _index(tf: Dict[str, Any]):
    ids: Dict[str, set] = defaultdict(set)
    names: Dict[str, set] = defaultdict(set)
    for r in tf.get("resources", []):
        ids[r["kind"]].update(r.get("ids", []))
        if r.get("name"):
            names[r["kind"]].add(str(r["name"]).lower())
    tfvars = {n.lower() for n in tf.get("tfvars_names", [])}
    return ids, names, tfvars


def _objects(ent: Dict[str, Any]):
    for p in ent.get("policies", []):
        yield "policy", p["policy_id"], p["account_id"], p["name"], p["owner_team"], "", [p["policy_id"]]
    for c in ent.get("conditions", []):
        yield ("condition", c["condition_id"], c["account_id"], c["name"], c["owner_team"], c["family"],
               [c["condition_id"], "%s:%s" % (c["policy_id"], c["condition_id"])])
    for d in ent.get("destinations", []):
        yield ("destination", d["destination_id"], (d.get("seen_in_accounts") or [""])[0], d["name"],
               d["owner_team"], d.get("type") or "", [d["destination_id"]])
    for ch in ent.get("channels", []):
        yield "channel", ch["channel_id"], ch["account_id"], ch["name"], ch["owner_team"], ch.get("type") or "", [ch["channel_id"]]
    for w in ent.get("workflows", []):
        yield "workflow", w["workflow_id"], w["account_id"], w["name"], w["owner_team"], "", [w["workflow_id"]]
    for m in ent.get("muting_rules", []):
        yield "muting_rule", m["rule_id"], m["account_id"], m["name"], m["owner_team"], "", [m["rule_id"]]


def _supported(object_type: str, subtype: str, caps: Dict[str, Any]):
    if object_type == "condition":
        ok = subtype in caps["condition_families"]
        return ok, "condition family '%s' is not expressed by the modules" % subtype
    if object_type == "destination":
        ok = (subtype or "").upper() in {t.upper() for t in caps["destination_types"]}
        return ok, "destination type '%s' is not expressed by the modules" % (subtype or "unknown")
    ok = bool(caps.get(object_type, False))
    return ok, "%s is not expressed by the modules" % object_type.replace("_", " ")


def classify(ent: Dict[str, Any], findings: List[Dict[str, Any]], tf: Dict[str, Any], caps: Dict[str, Any]) -> List[Dict[str, Any]]:
    ids, names, tfvars = _index(tf)
    has_tf_input = bool(tf.get("state_loaded") or tf.get("tfvars_loaded"))
    rules_by_obj: Dict[tuple, set] = defaultdict(set)
    for f in findings:
        rules_by_obj[(f["object_type"], f["object_id"])].add(f["rule"])

    rows = []
    for object_type, object_id, account_id, name, team, subtype, cands in _objects(ent):
        reason, confidence = "", ""
        if any(c in ids[object_type] for c in cands):
            cls, confidence = "covered", "high"
            reason = "found in Terraform state"
        elif name and (name.lower() in names[object_type] or name.lower() in tfvars):
            cls, confidence = "covered_low_confidence", "low"
            reason = "name matches tfvars or state; ID did not match"
        else:
            hits = sorted(rules_by_obj.get((object_type, str(object_id)), set()) & RETIRE_RULES)
            ok, why = _supported(object_type, subtype, caps)
            if hits:
                cls, reason = "retire", "review for removal: " + ", ".join(hits)
            elif ok:
                cls, reason = "convertible", "supported by the modules; not in Terraform"
            else:
                cls, reason = "needs_capability", why
        rows.append({"object_type": object_type, "object_id": object_id, "account_id": account_id, "name": name,
                     "team": team, "subtype": subtype, "class": cls, "confidence": confidence, "reason": reason,
                     "terraform_input": "yes" if has_tf_input else "none"})
    return rows


def apply_managed_by(ent: Dict[str, Any], rows: List[Dict[str, Any]], has_tf_input: bool) -> None:
    by_policy = {r["object_id"]: r["class"] for r in rows if r["object_type"] == "policy"}
    for p in ent.get("policies", []):
        cls = by_policy.get(p["policy_id"])
        if not has_tf_input:
            p["managed_by"] = "unknown"
        elif cls == "covered":
            p["managed_by"] = "terraform"
        elif cls == "covered_low_confidence":
            p["managed_by"] = "terraform?"
        else:
            p["managed_by"] = "unmanaged"


def summarize(rows: List[Dict[str, Any]]) -> Dict[str, List[Dict[str, Any]]]:
    def table(key):
        buckets: Dict[str, Counter] = defaultdict(Counter)
        for r in rows:
            buckets[r[key]][r["class"]] += 1
        out = []
        for name in sorted(buckets):
            c = buckets[name]
            total = sum(c.values())
            row = {key: name, "total": total}
            row.update({cls: c.get(cls, 0) for cls in CLASSES})
            row["covered_pct"] = round(100.0 * c.get("covered", 0) / total, 1) if total else 0.0
            out.append(row)
        return out

    backlog = Counter(r["reason"] for r in rows if r["class"] == "needs_capability")
    return {
        "coverage_by_team": table("team"),
        "coverage_by_type": table("object_type"),
        "backlog": [{"capability_gap": k, "objects": v} for k, v in backlog.most_common()],
    }
