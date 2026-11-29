"""Append this run's coverage to a rolling history so leadership sees a trend, not a snapshot.

Reads out/results.json and the previous history file (env HISTORY_IN, optional) and writes
out/history.json. A second run on the same day replaces that day's point; the newest HISTORY_MAX
points are kept (default 104, about two years of weekly runs).

The pipeline has no memory between runs, so keep the file somewhere durable: scripts/state_branch.sh
stores it on a branch of the info-reports repo (pull before the run, push after).
"""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path

from reportlib import log, read_json, write_json

TEAM_FIELDS = ("known", "labelled", "likely_unlabelled", "pct_known", "pct_estimated")


def make_point(results: dict) -> dict:
    return {
        "date": results["generated_at"][:10],
        "generated_at": results["generated_at"],
        "overall": results["coverage"],
        "tiers": results["governance"]["unlabelled"],
        "teams": {key: {f: t["coverage"][f] for f in TEAM_FIELDS} for key, t in results["teams"].items()},
    }


def update_history(history: dict | None, point: dict, keep: int = 104) -> dict:
    points = [p for p in (history or {}).get("points", []) if p.get("date") != point["date"]]
    points.append(point)
    points.sort(key=lambda p: p["date"])
    return {"points": points[-keep:]}


def load_previous(path: str | None) -> dict | None:
    if not path or not Path(path).exists():
        return None
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
        return data if isinstance(data, dict) and isinstance(data.get("points"), list) else None
    except (OSError, ValueError):
        log(f"WARNING: could not read previous history {path}; starting a new one")
        return None


def main() -> int:
    previous = load_previous(os.environ.get("HISTORY_IN"))
    history = update_history(previous, make_point(read_json("results.json")),
                             int(os.environ.get("HISTORY_MAX", "104")))
    write_json("history.json", history)
    log(f"History: {len(history['points'])} point(s); previous {'found' if previous else 'not found (starting fresh)'}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
