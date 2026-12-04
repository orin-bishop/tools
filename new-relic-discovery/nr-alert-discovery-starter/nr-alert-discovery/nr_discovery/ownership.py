"""Stage 3b: decide which team owns what, with the evidence for each decision.

Rules live in an `ownership/` folder you control (see ownership/README.md):

    rules.json    settings (weights, thresholds) and naming rules
    teams.csv     the team registry; names found by rules are checked against it
    services.csv  service/app names -> team
    accounts.csv  account -> default team (one-account-per-team setups)
    overrides.csv explicit decisions; always win

Signals are collected per object, each with a weight. The strongest team wins;
two different teams within `conflict_margin` of each other are a conflict and
are never silently resolved. Ownership then flows along the links (condition
inherits from policy; workflow, muting rule, channel and destination are inferred
from what they connect to) and the engine records which teams USE each shared
object so changes can be reviewed with everyone affected.
"""
from __future__ import annotations

import csv
import json
import re
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple

from .relationships import ENT_KEY, ID_FIELD, build_edges

OBJECT_TYPES = ("policy", "condition", "workflow", "channel", "destination", "muting_rule")
SPECIAL_OWNERS = {"unassigned", "unresolved", "shared"}
USAGE_TYPES = ("workflow", "channel", "destination")

DEFAULT_WEIGHTS = {
    "override": 100, "workflow_filter_tag": 80, "tag": 80, "name_rule": 60, "service": 50,
    "routes_team_policies": 45, "mutes_team_alerts": 45, "inherited_from_policy": 40,
    "used_by_team": 35, "children_majority": 30, "account_default": 20,
}
DEFAULT_SETTINGS = {
    "weights": DEFAULT_WEIGHTS,
    "conflict_margin": 5,
    "confidence": {"high": 70, "medium": 40},
    "children_majority_min_share": 0.5,
    "workflow_filter_tag_keys": ["team"],
    "normalize_team_case": True,
}
DEFAULT_NAME_RULES = [{
    "id": "prefix-team",
    "description": "team is the first word of the name when followed by - _ : or ], e.g. payments-api-latency or [payments] latency",
    "regex": r"^\[?(?P<team>[A-Za-z0-9]+)[\]\-_:]",
}]


class OwnershipConfig:
    def __init__(self, directory: Optional[Path] = None):
        self.directory = Path(directory) if directory else None
        rules: Dict[str, Any] = {}
        if self.directory and (self.directory / "rules.json").exists():
            rules = json.loads((self.directory / "rules.json").read_text(encoding="utf-8"))
        user = rules.get("settings", {})
        self.settings = dict(DEFAULT_SETTINGS)
        self.settings.update({k: v for k, v in user.items() if k not in ("weights", "confidence")})
        self.settings["weights"] = {**DEFAULT_WEIGHTS, **user.get("weights", {})}
        self.settings["confidence"] = {**DEFAULT_SETTINGS["confidence"], **user.get("confidence", {})}
        self.name_rules = self._compile(rules.get("name_rules", DEFAULT_NAME_RULES))
        self.tag_rules = [r for r in rules.get("tag_rules", []) if r.get("enabled", True)]
        self.teams = self._csv("teams.csv")
        self.services = self._csv("services.csv")
        self.accounts = {r["account_id"]: r for r in self._csv("accounts.csv") if r.get("account_id")}
        self.overrides = self._csv("overrides.csv")
        self.canon: Dict[str, str] = {}
        for row in self.teams:
            team_id = row.get("team_id", "")
            if not team_id:
                continue
            self.canon[team_id.lower()] = team_id
            if row.get("team_name"):
                self.canon[row["team_name"].lower()] = team_id
            for alias in re.split(r"[;,]", row.get("aliases", "")):
                if alias.strip():
                    self.canon[alias.strip().lower()] = team_id
        self.registry_loaded = bool(self.canon)
        self._service_rx = [self._service_regex(r) for r in self.services]

    def _csv(self, name: str) -> List[Dict[str, str]]:
        if not self.directory or not (self.directory / name).exists():
            return []
        with open(self.directory / name, newline="", encoding="utf-8-sig") as fh:
            return [{(k or "").strip(): (v or "").strip() for k, v in row.items()} for row in csv.DictReader(fh)
                    if any((v or "").strip() for v in row.values())]

    @staticmethod
    def _compile(rules: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
        out = []
        for rule in rules:
            if not rule.get("enabled", True):
                continue
            try:
                rx = re.compile(rule["regex"], 0 if rule.get("case_sensitive") else re.I)
            except (re.error, KeyError) as exc:
                raise ValueError("rules.json: bad name rule %r: %s" % (rule.get("id", "?"), exc))
            if "team" not in rx.groupindex and not rule.get("team"):
                raise ValueError("rules.json: name rule %r needs a (?P<team>...) group or a fixed \"team\"" % rule.get("id", "?"))
            out.append({**rule, "_rx": rx})
        return out

    @staticmethod
    def _service_regex(row: Dict[str, str]):
        kind = (row.get("match_type") or "contains").lower()
        svc = row.get("service", "")
        if not svc:
            return None
        if kind == "regex":
            try:
                return re.compile(svc, re.I)
            except re.error as exc:
                raise ValueError("services.csv: bad regex %r: %s" % (svc, exc))
        if kind == "exact":
            return re.compile(r"(?<![A-Za-z0-9_.\-])" + re.escape(svc) + r"(?![A-Za-z0-9_.\-])", re.I)
        if kind == "prefix":
            return re.compile(r"^" + re.escape(svc), re.I)
        return re.compile(re.escape(svc), re.I)  # contains

    def canonical(self, team: Optional[str]) -> Tuple[Optional[str], Optional[bool]]:
        text = (team or "").strip()
        if not text:
            return None, None
        if self.registry_loaded:
            hit = self.canon.get(text.lower())
            if hit:
                return hit, True
            return (text.lower() if self.settings["normalize_team_case"] else text), False
        return (text.lower() if self.settings["normalize_team_case"] else text), None


def _sig(team, source, weight, evidence, group=None):
    return {"team": team, "source": source, "weight": weight, "evidence": evidence, "group": group}


def _text(obj) -> str:
    row = obj["row"]
    parts = [obj["name"], row.get("nrql_query") or "", row.get("targeted_entities") or ""]
    if obj["type"] == "workflow":
        parts.append(" ".join(row.get("filter_predicates") or []))
    return " ".join(p for p in parts if p)


def direct_signals(cfg: OwnershipConfig, obj: Dict[str, Any]) -> List[Dict[str, Any]]:
    w = cfg.settings["weights"]
    row, otype, name = obj["row"], obj["type"], obj["name"]
    out: List[Dict[str, Any]] = []

    for i, ov in enumerate(cfg.overrides, start=2):
        if (ov.get("object_type") or "").lower() != otype:
            continue
        same_id = ov.get("object_id") and ov["object_id"] == obj["id"]
        same_name = not ov.get("object_id") and ov.get("name") and ov["name"].lower() == name.lower()
        if (same_id or same_name) and ov.get("team"):
            out.append(_sig(ov["team"], "override", w["override"], "overrides.csv row %d%s" % (i, (": " + ov["note"]) if ov.get("note") else "")))

    for rule in cfg.name_rules:
        if rule.get("applies_to") and otype not in rule["applies_to"]:
            continue
        text = name if rule.get("field", "name") == "name" else (row.get(rule["field"]) or "")
        m = rule["_rx"].search(text)
        if not m:
            continue
        team = m.groupdict().get("team") if "team" in rule["_rx"].groupindex else rule.get("team")
        if team:
            out.append(_sig(team, "name_rule:%s" % rule.get("id", "?"), rule.get("weight") or w["name_rule"],
                            "name rule '%s' matched '%s'" % (rule.get("id", "?"), m.group(0)[:40])))

    text_all = _text(obj)
    for svc_row, rx in zip(cfg.services, cfg._service_rx):
        if rx is None or not svc_row.get("team"):
            continue
        applies = [a.strip().lower() for a in re.split(r"[;,]", svc_row.get("applies_to", "")) if a.strip()]
        if applies and otype not in applies:
            continue
        kind = (svc_row.get("match_type") or "contains").lower()
        haystack = name if kind == "prefix" else text_all
        if rx.search(haystack):
            weight = int(svc_row["weight"]) if svc_row.get("weight", "").isdigit() else w["service"]
            out.append(_sig(svc_row["team"], "service", weight, "service '%s' (%s) found" % (svc_row["service"], kind)))

    for rule in cfg.tag_rules:
        if rule.get("applies_to") and otype not in rule["applies_to"]:
            continue
        value = (row.get("tags") or {}).get(rule.get("tag_key", "team"))
        if value:
            out.append(_sig(value, "tag:%s" % rule.get("tag_key", "team"), rule.get("weight") or w["tag"],
                            "tag %s=%s" % (rule.get("tag_key", "team"), value)))

    if otype == "workflow":
        keys = {k.lower() for k in cfg.settings["workflow_filter_tag_keys"]}
        for pred in row.get("_predicates") or []:
            m = re.search(r"(?:^|\.)(?:tag|tags)\.(?P<key>[A-Za-z0-9_\-]+)$", str(pred.get("attribute", "")))
            if m and m.group("key").lower() in keys:
                for value in pred.get("values") or []:
                    out.append(_sig(str(value), "workflow_filter_tag", w["workflow_filter_tag"],
                                    "workflow filter %s = %s" % (pred.get("attribute"), value), group="wftag:%s" % pred.get("attribute")))

    acct = cfg.accounts.get(str(obj.get("account_id", "")))
    if acct and acct.get("team"):
        out.append(_sig(acct["team"], "account_default", w["account_default"], "account %s default owner" % obj["account_id"]))
    return out


def resolve(cfg: OwnershipConfig, signals: List[Dict[str, Any]]) -> Dict[str, Any]:
    per_team: Dict[str, Dict[str, Any]] = {}
    for s in signals:
        team, known = cfg.canonical(s["team"])
        if not team:
            continue
        entry = per_team.setdefault(team, {"score": 0, "evidence": [], "known": known, "groups": set(), "sources": []})
        entry["evidence"].append((s["weight"], s["evidence"]))
        entry["sources"].append((s["weight"], s["source"]))
        if s["weight"] > entry["score"]:
            entry["score"] = s["weight"]
        if s.get("group"):
            entry["groups"].add(s["group"])
    result = {"owner_team": "unassigned", "owner_confidence": "none", "owner_status": "unowned", "owner_evidence": [],
              "owner_candidates": "", "owner_flags": [], "used_by_teams": [], "top_source": "", "candidate_teams": []}
    if not per_team:
        return result
    ranked = sorted(per_team.items(), key=lambda kv: (-kv[1]["score"], kv[0]))
    top_team, top = ranked[0]
    status, owner = "owned", top_team
    if len(ranked) > 1:
        _, second = ranked[1]
        if top["score"] - second["score"] <= cfg.settings["conflict_margin"]:
            if top["groups"] & second["groups"]:
                status, owner = "shared", "shared"
            else:
                status, owner = "conflict", "unresolved"
    conf = cfg.settings["confidence"]
    confidence = "high" if top["score"] >= conf["high"] else "medium" if top["score"] >= conf["medium"] else "low"
    if status == "conflict":
        confidence = "low"
    evidence = []
    for team, entry in ranked:
        for weight, text in sorted(entry["evidence"], key=lambda x: -x[0]):
            evidence.append("%s [%d] %s" % (team, weight, text))
    flags = ["team_not_in_registry:%s" % t for t, e in ranked if e["known"] is False]
    result.update({
        "owner_team": owner, "owner_confidence": confidence, "owner_status": status, "owner_evidence": evidence,
        "owner_candidates": "; ".join("%s:%d" % (t, e["score"]) for t, e in ranked), "owner_flags": flags,
        "top_source": sorted(top["sources"], key=lambda x: -x[0])[0][1], "candidate_teams": [t for t, _ in ranked],
    })
    if status == "shared":
        result["used_by_teams"] = [t for t, _ in ranked]
    return result


def _real_owner(res: Dict[str, Any]) -> Optional[str]:
    team = res["owner_team"]
    return None if team in SPECIAL_OWNERS else team


def _teams_of(res: Dict[str, Any]) -> Set[str]:
    teams = set(res.get("used_by_teams") or [])
    owner = _real_owner(res)
    if owner:
        teams.add(owner)
    if res["owner_status"] == "conflict":
        teams.update(res.get("candidate_teams") or [])
    return teams


def _finalize_usage(res: Dict[str, Any], otype: str, teams: Set[str]) -> None:
    teams = set(teams) | set(res.get("used_by_teams") or [])  # keep teams named by a shared filter
    res["used_by_teams"] = sorted(teams)
    if otype in USAGE_TYPES and len(teams) >= 2 and res["owner_status"] != "conflict":
        keep_owner = res["owner_status"] == "owned" and res["owner_confidence"] in ("medium", "high")
        res["owner_status"] = "shared"
        if not keep_owner:
            res["owner_team"] = "shared"


def compute_ownership(ent: Dict[str, Any], cfg: OwnershipConfig) -> Dict[str, Any]:
    edges = build_edges(ent)
    w = cfg.settings["weights"]
    objs: Dict[Tuple[str, str], Dict[str, Any]] = {}
    for otype in OBJECT_TYPES:
        for row in ent.get(ENT_KEY[otype], []):
            oid = str(row[ID_FIELD[otype]])
            objs[(otype, oid)] = {"type": otype, "id": oid, "account_id": str(row.get("account_id") or ""),
                                  "name": row.get("name", ""), "row": row, "signals": [], "result": None}
    for obj in objs.values():
        obj["signals"] = direct_signals(cfg, obj)

    contains, routes, routed_by = defaultdict(list), defaultdict(list), defaultdict(list)
    notifies, notified_by, delivers, delivered_by, mutes = defaultdict(list), defaultdict(list), defaultdict(list), defaultdict(list), defaultdict(list)
    cond_policy: Dict[Tuple[str, str], Tuple[str, str]] = {}
    for e in edges:
        a, b = (e["from_type"], e["from_id"]), (e["to_type"], e["to_id"])
        if e["relation"] == "contains":
            contains[a].append(b)
            cond_policy[b] = a
        elif e["relation"] == "routes":
            routes[a].append(b)
            routed_by[b].append(a)
        elif e["relation"] == "notifies":
            notifies[a].append(b)
            notified_by[b].append(a)
        elif e["relation"] == "delivers_via":
            delivers[a].append(b)
            delivered_by[b].append(a)
        elif e["relation"] == "mutes":
            mutes[a].append(b)

    def add_signal(key, team, source, weight, evidence):
        objs[key]["signals"].append(_sig(team, source, weight, evidence))

    # a. policies: direct signals plus the team most of their conditions point to
    min_share = cfg.settings["children_majority_min_share"]
    for pkey, ckeys in contains.items():
        if pkey not in objs:
            continue
        votes = Counter()
        for ck in ckeys:
            if ck in objs:
                r = resolve(cfg, objs[ck]["signals"])
                if r["owner_status"] == "owned":
                    votes[r["owner_team"]] += 1
        if votes:
            team, n = votes.most_common(1)[0]
            if n / float(len(ckeys)) >= min_share:
                add_signal(pkey, team, "children_majority", w["children_majority"], "%d of %d conditions point to %s" % (n, len(ckeys), team))
    for key, obj in objs.items():
        if obj["type"] == "policy":
            obj["result"] = resolve(cfg, obj["signals"])

    # b. conditions inherit from their policy
    for key, obj in objs.items():
        if obj["type"] != "condition":
            continue
        pkey = cond_policy.get(key)
        if pkey and pkey in objs:
            owner = _real_owner(objs[pkey]["result"]) if objs[pkey]["result"]["owner_status"] == "owned" else None
            if owner:
                add_signal(key, owner, "inherited_from_policy", w["inherited_from_policy"], "inherited from policy %s (%s)" % (pkey[1], owner))
        obj["result"] = resolve(cfg, obj["signals"])

    # c. workflows: infer from the policies they route (if exactly one team), then usage
    policies_with_conditions: Dict[str, List[Tuple[str, str]]] = defaultdict(list)
    for key, obj in objs.items():
        if obj["type"] == "policy" and contains.get(key):
            policies_with_conditions[obj["account_id"]].append(key)
    for key, obj in objs.items():
        if obj["type"] != "workflow":
            continue
        owners = {_real_owner(objs[p]["result"]) for p in routes.get(key, []) if p in objs and objs[p]["result"]["owner_status"] == "owned"}
        owners.discard(None)
        if len(owners) == 1:
            team = next(iter(owners))
            add_signal(key, team, "routes_team_policies", w["routes_team_policies"], "routes only policies owned by %s" % team)
        obj["result"] = resolve(cfg, obj["signals"])
        teams: Set[str] = set()
        targets = routes.get(key, [])
        if obj["row"].get("catch_all"):
            targets = policies_with_conditions.get(obj["account_id"], [])
            obj["result"]["owner_evidence"].append("(catch-all) workflow has no issue filter, so it carries every issue in the account")
        for p in targets:
            if p in objs:
                teams |= _teams_of(objs[p]["result"])
        _finalize_usage(obj["result"], "workflow", teams)

    # d. muting rules: infer from what they mute
    for key, obj in objs.items():
        if obj["type"] != "muting_rule":
            continue
        owners = {_real_owner(objs[t]["result"]) for t in mutes.get(key, []) if t in objs and objs[t]["result"]["owner_status"] == "owned"}
        owners.discard(None)
        if len(owners) == 1:
            team = next(iter(owners))
            add_signal(key, team, "mutes_team_alerts", w["mutes_team_alerts"], "mutes only alerts owned by %s" % team)
        obj["result"] = resolve(cfg, obj["signals"])

    # e. channels, then destinations: infer from what uses them, mark shared use
    for key, obj in objs.items():
        if obj["type"] != "channel":
            continue
        users = [x for x in notified_by.get(key, []) if x in objs]
        owners = {_real_owner(objs[x]["result"]) for x in users if objs[x]["result"]["owner_status"] == "owned"}
        owners.discard(None)
        if len(owners) == 1:
            team = next(iter(owners))
            add_signal(key, team, "used_by_team", w["used_by_team"], "only used by workflows owned by %s" % team)
        obj["result"] = resolve(cfg, obj["signals"])
        teams = set()
        for x in users:
            teams |= _teams_of(objs[x]["result"])
        _finalize_usage(obj["result"], "channel", teams)
    for key, obj in objs.items():
        if obj["type"] != "destination":
            continue
        users = [x for x in delivered_by.get(key, []) if x in objs]
        owners = {_real_owner(objs[x]["result"]) for x in users if objs[x]["result"]["owner_status"] == "owned"}
        owners.discard(None)
        if len(owners) == 1:
            team = next(iter(owners))
            add_signal(key, team, "used_by_team", w["used_by_team"], "only used by channels owned by %s" % team)
        obj["result"] = resolve(cfg, obj["signals"])
        teams = set()
        for x in users:
            teams |= _teams_of(objs[x]["result"])
        _finalize_usage(obj["result"], "destination", teams)

    # f. policies: which teams' workflows route them (cross-team coupling)
    for key, obj in objs.items():
        if obj["type"] != "policy":
            continue
        teams = set()
        for wk in routed_by.get(key, []):
            if wk in objs:
                teams |= _teams_of(objs[wk]["result"])
        for wk, wobj in objs.items():
            if wobj["type"] == "workflow" and wobj["row"].get("catch_all") and wobj["account_id"] == obj["account_id"]:
                teams |= _teams_of(wobj["result"])
        _finalize_usage(obj["result"], "policy", teams)

    # write back to the entity rows and build outputs
    rows, evidence_sources = [], Counter()
    for key, obj in objs.items():
        res = obj["result"] or resolve(cfg, obj["signals"])
        row = obj["row"]
        for field in ("owner_team", "owner_confidence", "owner_status", "owner_evidence", "owner_candidates", "owner_flags", "used_by_teams"):
            row[field] = res[field]
        if res["owner_status"] in ("owned", "shared") and res["top_source"]:
            evidence_sources[res["top_source"]] += 1
        rows.append({
            "object_type": obj["type"], "object_id": obj["id"], "account_id": obj["account_id"], "name": obj["name"],
            "owner_team": res["owner_team"], "owner_confidence": res["owner_confidence"], "owner_status": res["owner_status"],
            "evidence": " | ".join(res["owner_evidence"]), "candidates": res["owner_candidates"],
            "used_by_teams": res["used_by_teams"], "flags": res["owner_flags"],
        })
    owner_of = {k: _real_owner(o["result"]) for k, o in objs.items() if o["result"]}
    for e in edges:
        a, b = owner_of.get((e["from_type"], e["from_id"])), owner_of.get((e["to_type"], e["to_id"]))
        e["from_owner"], e["to_owner"] = a or "", b or ""
        e["cross_team"] = bool(a and b and a != b)

    status_counts = Counter(r["owner_status"] for r in rows)
    matrix: Dict[str, Counter] = defaultdict(Counter)
    for r in rows:
        matrix[r["owner_team"]][r["object_type"]] += 1
    used = {t for r in rows for t in ([r["owner_team"]] if r["owner_team"] not in SPECIAL_OWNERS else []) + list(r["used_by_teams"])}
    registry_ids = sorted({v for v in cfg.canon.values()})
    summary = {
        "registry_loaded": cfg.registry_loaded, "status_counts": dict(status_counts),
        "team_matrix": {t: dict(c) for t, c in sorted(matrix.items())},
        "evidence_sources": dict(evidence_sources.most_common()),
        "registry_teams_without_objects": [t for t in registry_ids if t not in used],
        "teams_not_in_registry": sorted({f.split(":", 1)[1] for r in rows for f in r["flags"]}),
        "cross_team_edges": sum(1 for e in edges if e["cross_team"]),
        "rules_loaded": {"name_rules": len(cfg.name_rules), "services": len(cfg.services), "accounts": len(cfg.accounts),
                         "overrides": len(cfg.overrides), "teams": len(registry_ids)},
    }
    return {"rows": rows, "edges": edges, "summary": summary}
