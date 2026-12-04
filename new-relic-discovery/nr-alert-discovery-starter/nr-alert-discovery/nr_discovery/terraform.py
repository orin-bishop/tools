"""Stage 2b: read what Terraform already manages (read-only, no `terraform apply`).

Inputs (any combination):
  --tf-state   output of `terraform show -json` OR a raw state file (v4)
  --tfvars-dir directory scanned for *.tfvars and *.tfvars.json (names only)

State matching is by ID and is high confidence. tfvars matching is by `name`
strings only and is low confidence; the gap analysis labels it that way.
"""
from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any, Dict, Iterable, List, Set

KIND_BY_TYPE = {
    "newrelic_alert_policy": "policy",
    "newrelic_nrql_alert_condition": "condition",
    "newrelic_alert_condition": "condition",
    "newrelic_infra_alert_condition": "condition",
    "newrelic_synthetics_alert_condition": "condition",
    "newrelic_synthetics_multilocation_alert_condition": "condition",
    "newrelic_alert_compound_condition": "condition",
    "newrelic_notification_destination": "destination",
    "newrelic_notification_channel": "channel",
    "newrelic_workflow": "workflow",
    "newrelic_alert_muting_rule": "muting_rule",
}
_ID_KEYS = ("id", "policy_id", "condition_id", "guid", "entity_guid", "destination_id", "channel_id", "workflow_id")
_NAME_RE = re.compile(r'\bname\s*=\s*"([^"]+)"')


def _id_candidates(attrs: Dict[str, Any]) -> Set[str]:
    out: Set[str] = set()
    for key in _ID_KEYS:
        value = attrs.get(key)
        if isinstance(value, (str, int)) and str(value):
            text = str(value)
            out.add(text)
            out.update(part for part in text.split(":") if part)
    return out


def _walk_show_json(module: Dict[str, Any]) -> Iterable[Dict[str, Any]]:
    for res in module.get("resources", []) or []:
        yield {"type": res.get("type", ""), "address": res.get("address", ""), "attrs": res.get("values") or {}}
    for child in module.get("child_modules", []) or []:
        yield from _walk_show_json(child)


def _walk_state(state: Dict[str, Any]) -> Iterable[Dict[str, Any]]:
    for res in state.get("resources", []) or []:
        for inst in res.get("instances", []) or []:
            address = "%s.%s" % (res.get("type", ""), res.get("name", ""))
            if res.get("module"):
                address = "%s.%s" % (res["module"], address)
            yield {"type": res.get("type", ""), "address": address, "attrs": inst.get("attributes") or {}}


def load_state(path: Path) -> List[Dict[str, Any]]:
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    if isinstance(data.get("values"), dict) and "root_module" in data["values"]:
        raw = list(_walk_show_json(data["values"]["root_module"]))
    else:
        raw = list(_walk_state(data))
    out = []
    for res in raw:
        kind = KIND_BY_TYPE.get(res["type"])
        if not kind:
            continue
        attrs = res["attrs"]
        out.append({
            "type": res["type"], "kind": kind, "address": res["address"],
            "name": attrs.get("name", ""), "ids": sorted(_id_candidates(attrs)),
        })
    return out


def _names_from_json(obj: Any) -> Iterable[str]:
    if isinstance(obj, dict):
        for k, v in obj.items():
            if k == "name" and isinstance(v, str):
                yield v
            else:
                yield from _names_from_json(v)
    elif isinstance(obj, list):
        for v in obj:
            yield from _names_from_json(v)


def load_tfvars_names(directory: Path) -> List[str]:
    names: Set[str] = set()
    for path in sorted(Path(directory).rglob("*.tfvars*")):
        try:
            text = path.read_text(encoding="utf-8")
        except OSError:
            continue
        if path.name.endswith(".json"):
            try:
                names.update(_names_from_json(json.loads(text)))
            except ValueError:
                pass
        else:
            names.update(_NAME_RE.findall(text))
    return sorted(names)


def build_inventory(state_path=None, tfvars_dir=None) -> Dict[str, Any]:
    resources = load_state(Path(state_path)) if state_path else []
    names = load_tfvars_names(Path(tfvars_dir)) if tfvars_dir else []
    return {"state_loaded": bool(state_path), "tfvars_loaded": bool(tfvars_dir),
            "resources": resources, "tfvars_names": names}
