"""The list of known modules ("things to check"), and flagging of modules that are not on it."""

from __future__ import annotations

import datetime as dt
import fnmatch
import re
from pathlib import Path


class ModuleRegistry:
    """Known modules, matched against the canonical module source (no ref, no version).

    Canonical forms:
      git       github.com/org/repo//subdir
      registry  namespace/name/provider        (host-prefixed if not the public registry)
      local     local:org/repo/path/in/repo
    Patterns use shell-style wildcards (`*`), case-insensitive.
    """

    def __init__(self, entries: list[dict] | None = None, ignore: list[str] | None = None, track_local: bool = True):
        self.entries = [e for e in (entries or []) if isinstance(e, dict)]
        self.ignore = [str(p).lower() for p in (ignore or [])]
        self.track_local = track_local

    @classmethod
    def load(cls, path: str | Path | None) -> "ModuleRegistry":
        if not path or not Path(path).exists():
            return cls()
        try:
            import yaml
        except ImportError as e:  # pragma: no cover
            raise SystemExit("PyYAML is required to read the module list (pip install pyyaml)") from e
        data = yaml.safe_load(Path(path).read_text(encoding="utf-8")) or {}
        if not isinstance(data, dict):
            raise SystemExit(f"{path}: expected a mapping with a 'modules:' list")
        return cls(data.get("modules"), data.get("ignore"), bool(data.get("track_local", True)))

    def lookup(self, canonical: str, source_type: str) -> tuple[str, str]:
        """Return (status, id). status: yes | no | ignored | n/a (dynamic sources cannot be matched)."""
        if source_type == "dynamic":
            return "n/a", ""
        key = canonical.lower()
        for entry in self.entries:
            pats = entry.get("match") or []
            pats = [pats] if isinstance(pats, str) else pats
            if any(fnmatch.fnmatchcase(key, str(p).lower()) for p in pats):
                return "yes", str(entry.get("id", ""))
        if any(fnmatch.fnmatchcase(key, p) for p in self.ignore):
            return "ignored", ""
        if source_type == "local" and not self.track_local:
            return "ignored", ""
        return "no", ""


def _slug(canonical: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", canonical.lower()).strip("-")[:80]


def propose_entries(module_rows: list[dict], today: dt.date | None = None) -> list[dict]:
    """Entries to add to the module list: one per unregistered canonical source, with where it was seen."""
    today = today or dt.date.today()
    seen: dict[str, dict] = {}
    for r in module_rows:
        if r["kind"] != "module" or r["registered"] != "no":
            continue
        e = seen.setdefault(r["source"], {"types": r["source_type"], "repos": [], "versions": set(), "calls": 0})
        e["calls"] += 1
        if r["repo"] not in e["repos"]:
            e["repos"].append(r["repo"])
        if r["version"]:
            e["versions"].add(r["version"])
    out = []
    for canonical, e in sorted(seen.items(), key=lambda kv: (-kv[1]["calls"], kv[0])):
        out.append(
            {
                "id": _slug(canonical),
                "match": canonical,
                "kind": e["types"],
                "owner": "",
                "status": "needs_review",
                "first_seen": today.isoformat(),
                "seen_in": e["repos"][:10],
                "versions_seen": sorted(e["versions"])[:10],
            }
        )
    return out
