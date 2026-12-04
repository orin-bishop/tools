"""Stage 2a: collect raw alerting objects per account (read-only).

Output layout:
    <run>/raw/<account_id>/<object>.json   {account_id, object, tier, count, items}
    <run>/raw/<account_id>/legacy_conditions.json
    <run>/raw/<account_id>/activity.json   (only with --with-activity)
    <run>/collect_status.json               one row per account/object, errors included

A failure in one object or account is recorded and the run continues.
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

from . import queries as Q
from .masking import mask_tree
from .nerdgraph import NerdGraphClient, NerdGraphError, dig, paginate
from .rest_legacy import LegacyRestClient


def _write(path: Path, payload: Dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, indent=2, sort_keys=True), encoding="utf-8")


def list_accounts(client: NerdGraphClient, only: Optional[List[str]] = None) -> List[Dict[str, Any]]:
    data = client.execute(Q.ACCOUNTS)
    accounts = dig(data, ["actor", "accounts"]) or []
    rows = [{"id": str(a["id"]), "name": a.get("name", "")} for a in accounts]
    if only:
        wanted = {str(x) for x in only}
        rows = [r for r in rows if r["id"] in wanted]
    return rows


def _status(account_id: str, obj: str, status: str, tier=None, count=None, error: str = "") -> Dict[str, Any]:
    return {"account_id": account_id, "object": obj, "status": status, "tier": tier, "count": count, "error": error[:300]}


def collect_account(client: NerdGraphClient, rest: Optional[LegacyRestClient], account: Dict[str, Any],
                    run_dir: Path, *, with_activity: bool = False, include_infra: bool = False,
                    log: Callable[[str], None] = lambda m: None) -> List[Dict[str, Any]]:
    account_id = str(account["id"])
    out_dir = run_dir / "raw" / account_id
    statuses: List[Dict[str, Any]] = []
    variables = {"id": int(account_id)}
    policy_ids: List[str] = []

    for obj, (tiers, path, items_key, mask) in Q.OBJECTS.items():
        try:
            items, tier = paginate(client, tiers, path, items_key, variables)
            if mask:
                items = mask_tree(items)
            _write(out_dir / ("%s.json" % obj),
                   {"account_id": account_id, "object": obj, "tier": tier, "count": len(items), "items": items})
            statuses.append(_status(account_id, obj, "ok", tier, len(items)))
            if obj == "policies":
                policy_ids = [str(p["id"]) for p in items if p.get("id") is not None]
            log("account %s: %s -> %d (tier %d)" % (account_id, obj, len(items), tier))
        except NerdGraphError as exc:
            statuses.append(_status(account_id, obj, "error", error=str(exc)))
            log("account %s: %s FAILED: %s" % (account_id, obj, str(exc)[:120]))

    if rest is not None and policy_ids:
        items, errors = rest.collect(policy_ids, include_infra=include_infra)
        _write(out_dir / "legacy_conditions.json",
               {"account_id": account_id, "object": "legacy_conditions", "count": len(items),
                "items": items, "errors": errors})
        state = "ok" if not errors else ("partial" if items else "error")
        statuses.append(_status(account_id, "legacy_conditions", state, count=len(items),
                                error="; ".join("%s/%s: %s" % (e["policy_id"], e["family"], e["error"]) for e in errors[:3])))

    if with_activity:
        try:
            data = client.execute(Q.ACTIVITY, {"id": int(account_id), "nrql": Q.ACTIVITY_NRQL})
            results = dig(data, ["actor", "account", "nrql", "results"]) or []
            _write(out_dir / "activity.json", {"account_id": account_id, "object": "activity", "count": len(results), "items": results})
            statuses.append(_status(account_id, "activity", "ok", count=len(results)))
        except NerdGraphError as exc:
            statuses.append(_status(account_id, "activity", "error", error=str(exc)))

    return statuses


def collect_all(client: NerdGraphClient, rest: Optional[LegacyRestClient], accounts: List[Dict[str, Any]],
                run_dir: Path, **kwargs) -> List[Dict[str, Any]]:
    statuses: List[Dict[str, Any]] = []
    for account in accounts:
        try:
            statuses.extend(collect_account(client, rest, account, run_dir, **kwargs))
        except Exception as exc:  # keep going: one bad account must not stop the run
            statuses.append(_status(str(account.get("id")), "account", "error", error=repr(exc)))
    _write(run_dir / "collect_status.json", {"statuses": statuses})
    _write(run_dir / "accounts.json", {"accounts": accounts})
    return statuses
