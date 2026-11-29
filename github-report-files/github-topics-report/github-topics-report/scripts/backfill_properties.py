"""Backfill org custom properties (e.g. `program`, `team`) from the repo manifest.

Nothing inside any repo is touched - no files, commits or pull requests. Values are written
centrally through the org custom-properties API.

DRY-RUN BY DEFAULT. It reads out/inventory.json (current property values + the org's property
schema) and out/manifest.json (which repos belong to which team), applies each team's
`property:` rule from config/teams.yml, and writes a plan:

  set          repo has no value yet                       -> will be set
  ok           repo already has the right value            -> nothing to do
  differs      repo has a *different* value                -> skipped unless --overwrite
  invalid      property missing from the schema, or value not allowed
  conflict     repo is in two teams whose rules disagree
  not_on_github / outside_orgs / no_rule                   -> reported, never written

Optional second source: `--include-candidates high|medium` also proposes labels for *unlabelled repos the
report scored as likely members* (new repos nobody has labelled yet). Same dry-run, same approval, same hash gate;
each such row says why it was proposed. Needs out/results.json (run classify first). Default is none.

Apply (`--apply`) needs a separate write-capable token in GITHUB_WRITE_TOKEN (the report itself
only ever uses the read-only GITHUB_TOKEN) and one of:
  --expect-hash H   the plan hash printed by the dry-run; apply aborts if the plan has changed
  --yes             explicit confirmation for local use
Use --limit N to try the first N repos before doing everything.

Outputs: backfill_plan.json, backfill_plan.csv, backfill_plan_hash.txt, backfill_summary.txt,
and (on apply) backfill_result.json.
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
import os
import sys
from collections import Counter

from ghclient import GitHubClient, GitHubError
from reportlib import (
    as_lower_set, iso, load_config, log, now_utc, out_dir, read_json, read_json_optional, write_json,
)

BATCH_SIZE = 30   # the org-level batch endpoint accepts at most 30 repositories per call


# ------------------------------------------------------------ desired state

def desired_properties(team_keys, teams: dict):
    """Merge the property rules of every team a repo is listed under.

    Returns ({lower_name: (name, value)}, [conflict descriptions]).
    """
    props: dict[str, tuple] = {}
    conflicts: list[str] = []
    for key in sorted(team_keys):
        for name, value in teams[key]["property_raw"].items():
            lname = name.lower()
            if lname in props and as_lower_set(props[lname][1]) != as_lower_set(value):
                conflicts.append(f"{name}: {props[lname][1]!r} vs {value!r} (team {key})")
            else:
                props.setdefault(lname, (name, value))
    return props, conflicts


def validate(props: dict, schema: dict) -> tuple[dict, list[str]]:
    """Check each desired value against the org schema. Returns ({canonical_name: value}, errors).

    Select values are rewritten to the schema's own spelling, so a config typo in case is harmless.
    """
    if not schema:
        return {}, ["property schema unavailable - enable settings.properties and check token permissions"]
    out: dict = {}
    errors: list[str] = []
    for lname, (name, value) in props.items():
        prop = schema.get(lname)
        if prop is None:
            errors.append(f"property '{name}' is not defined in the org")
            continue
        vtype, allowed = prop["value_type"], {a.lower(): a for a in prop["allowed_values"]}
        values = value if isinstance(value, list) else [value]
        if vtype == "single_select":
            if len(values) != 1:
                errors.append(f"'{prop['name']}' is single-select but {len(values)} values were configured")
            elif str(values[0]).lower() not in allowed:
                errors.append(f"'{values[0]}' is not an allowed value of '{prop['name']}' "
                              f"(allowed: {', '.join(prop['allowed_values'])})")
            else:
                out[prop["name"]] = allowed[str(values[0]).lower()]
        elif vtype == "multi_select":
            bad = [v for v in values if str(v).lower() not in allowed]
            if bad:
                errors.append(f"{bad} not allowed for '{prop['name']}' (allowed: {', '.join(prop['allowed_values'])})")
            else:
                out[prop["name"]] = [allowed[str(v).lower()] for v in values]
        elif vtype == "true_false":
            if str(values[0]).lower() not in ("true", "false"):
                errors.append(f"'{prop['name']}' must be true or false")
            else:
                out[prop["name"]] = str(values[0]).lower()
        else:                                             # string / url
            out[prop["name"]] = str(values[0])
    return out, errors


# ------------------------------------------------------------------ the plan

def candidate_entries(results: dict | None, teams: dict, minimum: str) -> dict:
    """{full_name: [(team_key, evidence), ...]} for likely-unlabelled repos at or above `minimum` confidence."""
    wanted = {"high": {"high"}, "medium": {"high", "medium"}}.get(minimum, set())
    found: dict[str, list] = {}
    for key, t in ((results or {}).get("teams") or {}).items():
        if key not in teams or not teams[key]["property_raw"]:
            continue
        for c in t["candidates"]:
            if c["bucket"] in wanted:
                evidence = f"candidate ({c['bucket']}, score {c['score']}): {'; '.join(c['reasons'])}"
                found.setdefault(c["full_name"].lower(), []).append((key, evidence))
    return found


def build_plan(manifest: dict, inventory: dict, teams: dict, settings: dict,
               overwrite: bool = False, limit: int | None = None, candidates: dict | None = None) -> dict:
    by_name = {r["nameWithOwner"].lower(): r for r in inventory["repos"]}
    scanned = {o.lower() for o in settings["orgs"]}
    schemas = {org.lower(): schema for org, schema in (inventory.get("properties") or {}).get("schema", {}).items()}

    teams_of: dict[str, set] = {}
    evidence: dict[str, list] = {}
    for entry in manifest["entries"]:
        teams_of.setdefault(entry["full_name"], set()).add(entry["team"])
    manifest_names = set(teams_of)
    for full_name, rows in (candidates or {}).items():
        for team_key, why in rows:
            teams_of.setdefault(full_name, set()).add(team_key)
            evidence.setdefault(full_name, []).append(why)

    items, counts = [], Counter()
    for full_name in sorted(teams_of):
        keys = {k for k in teams_of[full_name] if k in teams and teams[k]["property_raw"]}
        if not keys:
            if full_name in manifest_names:
                counts["no_rule"] += 1
            continue
        org = full_name.split("/")[0]
        source = ("both" if full_name in manifest_names and full_name in evidence
                  else "candidate" if full_name in evidence else "manifest")
        item = {"full_name": full_name, "org": org, "teams": sorted(teams_of[full_name]), "source": source,
                "evidence": "; ".join(evidence.get(full_name, [])), "status": "", "set": {}, "current": {},
                "reason": ""}
        repo = by_name.get(full_name)
        if org not in scanned:
            item.update(status="outside_orgs", reason="org is not in settings.orgs")
        elif repo is None:
            item.update(status="not_on_github", reason="not found in the scan")
        else:
            item["name"] = repo["name"]
            item["current"] = repo.get("properties") or {}
            props, conflicts = desired_properties(keys, teams)
            wanted, errors = validate(props, schemas.get(org, {}))
            if conflicts:
                item.update(status="conflict", reason="; ".join(conflicts))
            elif errors:
                item.update(status="invalid", reason="; ".join(errors))
            else:
                have = {str(k).lower(): as_lower_set(v) for k, v in item["current"].items()}
                changes = {n: v for n, v in wanted.items() if have.get(n.lower(), set()) != as_lower_set(v)}
                clashes = [n for n in changes if have.get(n.lower())]
                if not changes:
                    item["status"] = "ok"
                elif clashes and not overwrite:
                    item.update(status="differs", reason="existing value differs for: " + ", ".join(clashes))
                else:
                    item.update(status="set", set=changes)
        items.append(item)

    actionable = [i for i in items if i["status"] == "set"]
    if limit is not None:
        for deferred in actionable[limit:]:
            deferred["status"], deferred["set"], deferred["reason"] = "deferred", {}, f"beyond --limit {limit}"
        actionable = actionable[:limit]
    counts.update(i["status"] for i in items)

    groups: dict[tuple, list] = {}
    for item in actionable:
        groups.setdefault((item["org"], json.dumps(item["set"], sort_keys=True)), []).append(item["name"])
    batches = []
    for (org, props_json), names in sorted(groups.items()):
        props = json.loads(props_json)
        for start in range(0, len(names), BATCH_SIZE):
            batches.append({"org": org, "repository_names": names[start:start + BATCH_SIZE],
                            "properties": [{"property_name": k, "value": v} for k, v in props.items()]})

    digest = hashlib.sha256(json.dumps([[i["full_name"], i["set"]] for i in actionable],
                                       sort_keys=True).encode()).hexdigest()[:16]
    return {"generated_at": iso(now_utc()), "overwrite": overwrite, "limit": limit, "hash": digest,
            "counts": dict(counts), "items": items, "batches": batches}


def summarize(plan: dict) -> str:
    c = plan["counts"]
    to_set = c.get("set", 0)
    from_candidates = sum(1 for i in plan["items"] if i["status"] == "set" and i.get("source") == "candidate")
    note = f" ({from_candidates} proposed from likely-member candidates)" if from_candidates else ""
    parts = [f"{to_set} repos to set in {len(plan['batches'])} batch(es){note}", f"{c.get('ok', 0)} already correct"]
    for status, label in [("differs", "differ (skipped)"), ("invalid", "invalid"), ("conflict", "in conflicting teams"),
                          ("not_on_github", "not on GitHub"), ("outside_orgs", "outside scanned orgs"),
                          ("deferred", "deferred by --limit")]:
        if c.get(status):
            parts.append(f"{c[status]} {label}")
    return "; ".join(parts) + f". Plan hash {plan['hash']}"


def write_plan(plan: dict) -> None:
    write_json("backfill_plan.json", plan)
    directory = out_dir()
    (directory / "backfill_plan_hash.txt").write_text(plan["hash"], encoding="utf-8")
    (directory / "backfill_summary.txt").write_text(summarize(plan), encoding="utf-8")
    with open(directory / "backfill_plan.csv", "w", newline="", encoding="utf-8") as fh:
        writer = csv.writer(fh)
        writer.writerow(["repo", "status", "source", "teams", "will_set", "current", "reason", "evidence"])
        for i in plan["items"]:
            writer.writerow([i["full_name"], i["status"], i["source"], " ".join(i["teams"]), json.dumps(i["set"]),
                             json.dumps(i["current"]), i["reason"], i["evidence"]])


# --------------------------------------------------------------------- apply

def apply_plan(client, plan: dict) -> dict:
    result = {"applied": 0, "failed": []}
    for batch in plan["batches"]:
        payload = {"repository_names": batch["repository_names"], "properties": batch["properties"]}
        try:
            client.request_json("PATCH", f"/orgs/{batch['org']}/properties/values", payload)
            result["applied"] += len(batch["repository_names"])
            log(f"  applied {len(batch['repository_names'])} repos in {batch['org']}")
        except GitHubError as err:
            result["failed"].append({"org": batch["org"], "repository_names": batch["repository_names"],
                                     "error": str(err)})
            log(f"  FAILED batch in {batch['org']}: {err}")
    return result


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--config", help="path to teams.yml")
    parser.add_argument("--apply", action="store_true", help="write the values (default is a dry-run)")
    parser.add_argument("--overwrite", action="store_true", help="also replace existing, different values")
    parser.add_argument("--include-candidates", choices=["none", "high", "medium"], default="none",
                        help="also propose labels for likely-member repos the report found (default none)")
    parser.add_argument("--limit", type=int, help="only act on the first N repos")
    parser.add_argument("--expect-hash", help="abort unless the recomputed plan has this hash")
    parser.add_argument("--yes", action="store_true", help="confirm --apply without a plan hash (local use)")
    args = parser.parse_args(argv)

    settings, teams = load_config(args.config)
    if not settings["properties"]["enabled"]:
        raise SystemExit("settings.properties.enabled must be true: the backfill needs the property schema.")
    manifest = read_json_optional("manifest.json")
    if not manifest or not manifest.get("enabled") or manifest.get("error"):
        raise SystemExit("The manifest is disabled or failed to load - the backfill is seeded from it.")
    if not any(t["property_raw"] for t in teams.values()):
        raise SystemExit("No team has a `property:` rule in config/teams.yml - nothing to backfill.")

    candidates = None
    if args.include_candidates != "none":
        results = read_json_optional("results.json")
        if not results:
            raise SystemExit("--include-candidates needs out/results.json: run enrich and classify first.")
        candidates = candidate_entries(results, teams, args.include_candidates)
    plan = build_plan(manifest, read_json("inventory.json"), teams, settings, args.overwrite, args.limit,
                      candidates)
    write_plan(plan)
    log(summarize(plan))
    if not args.apply:
        log("Dry-run only. Re-run with --apply (and --expect-hash or --yes) to write.")
        return 0

    if args.expect_hash and args.expect_hash != plan["hash"]:
        raise SystemExit(f"Plan changed since approval (approved {args.expect_hash}, now {plan['hash']}). "
                         "Nothing was written - review the new plan and approve again.")
    if not args.expect_hash and not args.yes:
        raise SystemExit("Refusing to apply without --expect-hash <hash from the dry-run> or --yes.")
    token = os.environ.get("GITHUB_WRITE_TOKEN")
    if not token:
        raise SystemExit("GITHUB_WRITE_TOKEN is not set (the read-only GITHUB_TOKEN is never used for writes).")
    if not plan["batches"]:
        log("Nothing to apply.")
        return 0

    result = apply_plan(GitHubClient(token=token), plan)
    write_json("backfill_result.json", {**result, "hash": plan["hash"], "finished_at": iso(now_utc())})
    log(f"Applied {result['applied']} repos; {len(result['failed'])} failed batch(es).")
    return 1 if result["failed"] else 0


if __name__ == "__main__":
    sys.exit(main())
