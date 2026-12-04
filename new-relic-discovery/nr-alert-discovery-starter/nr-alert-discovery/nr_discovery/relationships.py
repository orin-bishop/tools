"""How the alerting objects connect. One row per link.

    policy   -contains->     condition
    workflow -routes->       policy        (workflow issue filter names the policy ID)
    workflow -notifies->     channel
    channel  -delivers_via-> destination
    muting_rule -mutes->     policy / condition   (CONFIRM: depends on the muting rule query)

Catch-all workflows (no issue filter) have no `routes` rows; they are marked on the
workflow row (`catch_all`) and handled by the ownership engine.
"""
from __future__ import annotations

from typing import Any, Dict, List

ID_FIELD = {"policy": "policy_id", "condition": "condition_id", "workflow": "workflow_id",
            "channel": "channel_id", "destination": "destination_id", "muting_rule": "rule_id"}
ENT_KEY = {"policy": "policies", "condition": "conditions", "workflow": "workflows",
           "channel": "channels", "destination": "destinations", "muting_rule": "muting_rules"}


def name_index(ent: Dict[str, Any]) -> Dict[tuple, str]:
    names: Dict[tuple, str] = {}
    for obj_type, key in ENT_KEY.items():
        for row in ent.get(key, []):
            names[(obj_type, str(row[ID_FIELD[obj_type]]))] = row.get("name", "")
    return names


def build_edges(ent: Dict[str, Any]) -> List[Dict[str, Any]]:
    names = name_index(ent)
    edges: List[Dict[str, Any]] = []
    seen = set()

    def add(from_type, from_id, relation, to_type, to_id, account_id):
        key = (from_type, str(from_id), relation, to_type, str(to_id))
        if key in seen:
            return
        seen.add(key)
        edges.append({
            "from_type": from_type, "from_id": str(from_id), "from_name": names.get((from_type, str(from_id)), ""),
            "relation": relation,
            "to_type": to_type, "to_id": str(to_id), "to_name": names.get((to_type, str(to_id)), ""),
            "to_found": (to_type, str(to_id)) in names, "account_id": account_id,
        })

    for c in ent.get("conditions", []):
        add("policy", c["policy_id"], "contains", "condition", c["condition_id"], c["account_id"])
    for w in ent.get("workflows", []):
        for pid in w.get("policy_ids_filtered", []) or []:
            add("workflow", w["workflow_id"], "routes", "policy", pid, w["account_id"])
        for cid in w.get("channel_ids", []) or []:
            add("workflow", w["workflow_id"], "notifies", "channel", cid, w["account_id"])
    for ch in ent.get("channels", []):
        if ch.get("destination_id"):
            add("channel", ch["channel_id"], "delivers_via", "destination", ch["destination_id"], ch["account_id"])
    for m in ent.get("muting_rules", []):
        for pid in m.get("target_policy_ids", []) or []:
            add("muting_rule", m["rule_id"], "mutes", "policy", pid, m["account_id"])
        for cid in m.get("target_condition_ids", []) or []:
            add("muting_rule", m["rule_id"], "mutes", "condition", cid, m["account_id"])
    return edges
