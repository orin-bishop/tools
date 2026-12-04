"""Command line entry point.

    python -m nr_discovery preflight --run-dir runs/RUN
    python -m nr_discovery collect   --run-dir runs/RUN          # parallel with terraform
    python -m nr_discovery terraform --run-dir runs/RUN --tf-state state.json --tfvars-dir envs/
    python -m nr_discovery build     --run-dir runs/RUN          # normalize + ownership + analyze + render
    python -m nr_discovery all       --run-dir runs/RUN ...

The API key is read from NEW_RELIC_API_KEY (never from a flag). Region from
--region or NEW_RELIC_REGION (US or EU).
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

from . import __version__
from . import collect as collect_mod
from . import queries as Q
from . import terraform as tf_mod
from .findings import compute_findings
from .gap import apply_managed_by, classify, load_caps, summarize
from .nerdgraph import NerdGraphClient, NerdGraphError, dig
from .normalize import build_entities, load_raw, read_entities, read_json, write_csv, write_entities
from .ownership import OwnershipConfig, compute_ownership
from .report import render_fragment, render_page
from .rest_legacy import LegacyRestClient

EMPTY_TF = {"state_loaded": False, "tfvars_loaded": False, "resources": [], "tfvars_names": []}


def _log(message: str) -> None:
    print(message, file=sys.stderr)


def _write_json(path: Path, payload: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, indent=2, sort_keys=True), encoding="utf-8")


def _client(args, transport=None, sleep=time.sleep) -> NerdGraphClient:
    return NerdGraphClient(os.environ.get("NEW_RELIC_API_KEY", ""), args.region, transport=transport, sleep=sleep)


def stage_preflight(args, transport=None, sleep=time.sleep) -> int:
    run_dir = Path(args.run_dir)
    client = _client(args, transport, sleep)
    try:
        data = client.execute(Q.PREFLIGHT)
    except NerdGraphError as exc:
        _log("preflight FAILED: %s" % exc)
        return 1
    accounts = [{"id": str(a["id"]), "name": a.get("name", "")} for a in (dig(data, ["actor", "accounts"]) or [])]
    if args.accounts:
        wanted = {a.strip() for a in args.accounts.split(",") if a.strip()}
        accounts = [a for a in accounts if a["id"] in wanted]
    _write_json(run_dir / "accounts.json", {"accounts": accounts})
    _log("preflight ok: key accepted, %d account(s) visible" % len(accounts))
    return 0 if accounts else 1


def stage_collect(args, transport=None, rest_transport=None, sleep=time.sleep) -> int:
    run_dir = Path(args.run_dir)
    client = _client(args, transport, sleep)
    only = [a.strip() for a in args.accounts.split(",")] if args.accounts else None
    accounts = collect_mod.list_accounts(client, only)
    rest = None if args.no_legacy else LegacyRestClient(os.environ["NEW_RELIC_API_KEY"], args.region,
                                                        transport=rest_transport or transport, sleep=sleep)
    statuses = collect_mod.collect_all(client, rest, accounts, run_dir, with_activity=args.with_activity,
                                       include_infra=args.include_infra, log=_log)
    ok = sum(1 for s in statuses if s["status"] in ("ok", "partial"))
    bad = sum(1 for s in statuses if s["status"] == "error")
    _log("collect finished: %d ok, %d errors across %d account(s)" % (ok, bad, len(accounts)))
    return 0 if ok else 2


def stage_terraform(args) -> int:
    run_dir = Path(args.run_dir)
    inventory = tf_mod.build_inventory(args.tf_state, args.tfvars_dir)
    _write_json(run_dir / "terraform" / "inventory.json", inventory)
    _log("terraform: %d managed resource(s) from state, %d name(s) from tfvars" % (len(inventory["resources"]), len(inventory["tfvars_names"])))
    return 0


def stage_normalize(args) -> int:
    run_dir = Path(args.run_dir)
    raw = load_raw(run_dir)
    names: Dict[str, str] = {}
    acct_file = run_dir / "accounts.json"
    if acct_file.exists():
        names = {a["id"]: a.get("name", "") for a in read_json(acct_file).get("accounts", [])}
    ent = build_entities(raw, names)
    write_entities(run_dir, ent)
    _log("normalize: " + ", ".join("%s=%d" % (k, len(v)) for k, v in ent.items() if not k.startswith("_")))
    return 0


def _ownership_dir(args) -> Optional[Path]:
    if args.ownership_dir:
        return Path(args.ownership_dir)
    default = Path("ownership")
    return default if default.exists() else None


def stage_ownership(args) -> int:
    """Decide which team owns what, with evidence; write relationships and per-team files."""
    run_dir = Path(args.run_dir)
    ent = read_entities(run_dir)
    directory = _ownership_dir(args)
    if directory is None:
        _log("ownership: no ownership folder found; using built-in defaults (a naming rule only)")
    cfg = OwnershipConfig(directory)
    result = compute_ownership(ent, cfg)
    write_entities(run_dir, ent)
    out = run_dir / "ownership"
    _write_json(out / "ownership.json", result["rows"])
    write_csv(out / "ownership.csv", result["rows"])
    _write_json(out / "summary.json", result["summary"])
    by_team: Dict[str, List[Dict[str, Any]]] = {}
    for row in result["rows"]:
        by_team.setdefault(row["owner_team"], []).append(row)
        for used in row["used_by_teams"]:
            if used != row["owner_team"]:
                by_team.setdefault(used, []).append(dict(row, owner_status="uses (%s)" % row["owner_status"]))
    for team, rows in by_team.items():
        safe = "".join(ch if ch.isalnum() or ch in "-_." else "_" for ch in team) or "unknown"
        write_csv(out / "by_team" / ("%s.csv" % safe), rows)
    _write_json(run_dir / "relationships.json", result["edges"])
    write_csv(run_dir / "relationships.csv", result["edges"])
    s = result["summary"]
    _log("ownership: %s; %d cross-team link(s)" % (", ".join("%s=%d" % kv for kv in sorted(s["status_counts"].items())), s["cross_team_edges"]))
    return 0


def _load_tf(run_dir: Path) -> Dict[str, Any]:
    path = run_dir / "terraform" / "inventory.json"
    return read_json(path) if path.exists() else dict(EMPTY_TF)


def stage_analyze(args) -> int:
    run_dir = Path(args.run_dir)
    ent = read_entities(run_dir)
    findings, notes = compute_findings(ent)
    tf = _load_tf(run_dir)
    has_tf = bool(tf.get("state_loaded") or tf.get("tfvars_loaded"))
    rows = classify(ent, findings, tf, load_caps(Path(args.capabilities) if args.capabilities else None))
    apply_managed_by(ent, rows, has_tf)
    write_entities(run_dir, ent)  # policies now carry managed_by
    summary = summarize(rows)
    _write_json(run_dir / "findings.json", findings)
    write_csv(run_dir / "findings.csv", findings, ["finding_id", "account_id", "object_type", "object_id", "name", "rule", "severity", "detail"])
    _write_json(run_dir / "gap_analysis.json", rows)
    write_csv(run_dir / "gap_analysis.csv", rows)
    write_csv(run_dir / "coverage_by_team.csv", summary["coverage_by_team"])
    write_csv(run_dir / "coverage_by_type.csv", summary["coverage_by_type"])
    write_csv(run_dir / "backlog.csv", summary["backlog"], ["capability_gap", "objects"])
    _write_json(run_dir / "analysis_notes.json", notes)
    _log("analyze: %d finding(s), %d classified object(s)%s" % (len(findings), len(rows), "" if has_tf else " (no Terraform input)"))
    return 0


def stage_render(args) -> int:
    run_dir = Path(args.run_dir)
    ent = read_entities(run_dir)
    findings = read_json(run_dir / "findings.json")
    rows = read_json(run_dir / "gap_analysis.json")
    tf = _load_tf(run_dir)
    status_file = run_dir / "collect_status.json"
    statuses = read_json(status_file).get("statuses", []) if status_file.exists() else []
    notes_file = run_dir / "analysis_notes.json"
    own_summary = run_dir / "ownership" / "summary.json"
    ownership = ({"summary": read_json(own_summary), "rows": read_json(run_dir / "ownership" / "ownership.json")}
                 if own_summary.exists() else None)
    generated = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
    ctx = {"run_id": run_dir.name, "generated": generated, "entities": ent, "findings": findings, "gap_rows": rows,
           "summary": summarize(rows), "statuses": statuses, "ownership": ownership, "terraform_input": bool(tf.get("state_loaded") or tf.get("tfvars_loaded")),
           "notes": read_json(notes_file) if notes_file.exists() else []}
    fragment = render_fragment(ctx, args.max_rows)
    (run_dir / "report_fragment.html").write_text(fragment, encoding="utf-8")
    (run_dir / "report.html").write_text(render_page(fragment), encoding="utf-8")
    _write_json(run_dir / "manifest.json", {
        "run_id": run_dir.name, "generated": generated, "version": __version__,
        "counts": {k: len(v) for k, v in ent.items() if not k.startswith("_")},
        "findings": len(findings), "objects_classified": len(rows), "terraform_input": ctx["terraform_input"],
        "collect_errors": sum(1 for s in statuses if s["status"] == "error"),
    })
    _log("render: wrote report.html and report_fragment.html")
    return 0


def stage_build(args) -> int:
    for stage in (stage_normalize, stage_ownership, stage_analyze, stage_render):
        code = stage(args)
        if code:
            return code
    return 0


def build_parser() -> argparse.ArgumentParser:
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--run-dir", default=None, help="Run folder, for example runs/<pipeline execution id>")
    common.add_argument("--region", default=os.environ.get("NEW_RELIC_REGION", "US"), choices=["US", "EU", "us", "eu"])
    common.add_argument("--accounts", default="", help="Comma-separated account IDs; default is every visible account")
    common.add_argument("--with-activity", action="store_true", help="Also count issues per policy over 90 days (CONFIRM attributes)")
    common.add_argument("--no-legacy", action="store_true", help="Skip REST v2 legacy conditions")
    common.add_argument("--include-infra", action="store_true", help="Also query infrastructure conditions (CONFIRM endpoint)")
    common.add_argument("--tf-state", default=None, help="`terraform show -json` output or a state file")
    common.add_argument("--tfvars-dir", default=None, help="Directory scanned for *.tfvars and *.tfvars.json (names only)")
    common.add_argument("--capabilities", default=None, help="capabilities.json describing what your modules express")
    common.add_argument("--ownership-dir", default=None, help="Folder with rules.json, teams.csv, services.csv, accounts.csv, overrides.csv (default: ./ownership)")
    common.add_argument("--max-rows", type=int, default=150, help="Rows per table in the HTML report")
    parser = argparse.ArgumentParser(prog="nr_discovery", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="command", required=True)
    for name in ("preflight", "collect", "terraform", "normalize", "ownership", "analyze", "render", "build", "all"):
        sub.add_parser(name, parents=[common])
    return parser


def main(argv: Optional[List[str]] = None, *, transport=None, rest_transport=None, sleep=time.sleep) -> int:
    args = build_parser().parse_args(argv)
    args.region = args.region.upper()
    if args.run_dir is None:
        if args.command != "all":
            _log("--run-dir is required for %s" % args.command)
            return 1
        args.run_dir = os.path.join("runs", datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ"))
    Path(args.run_dir).mkdir(parents=True, exist_ok=True)
    try:
        if args.command == "preflight":
            return stage_preflight(args, transport, sleep)
        if args.command == "collect":
            return stage_collect(args, transport, rest_transport, sleep)
        if args.command == "terraform":
            return stage_terraform(args)
        if args.command == "normalize":
            return stage_normalize(args)
        if args.command == "ownership":
            return stage_ownership(args)
        if args.command == "analyze":
            return stage_analyze(args)
        if args.command == "render":
            return stage_render(args)
        if args.command == "build":
            return stage_build(args)
        # all
        for stage in (lambda: stage_preflight(args, transport, sleep),
                      lambda: stage_collect(args, transport, rest_transport, sleep),
                      lambda: stage_terraform(args),
                      lambda: stage_build(args)):
            code = stage()
            if code:
                return code
        return 0
    except (ValueError, KeyError) as exc:
        _log("error: %s" % exc)
        return 1


if __name__ == "__main__":
    sys.exit(main())
