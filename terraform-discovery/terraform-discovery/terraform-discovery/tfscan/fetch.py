"""Fetch only the Terraform files of each repo: shallow, blob-less, sparse git clones.

Much lighter than cloning everything and not subject to REST rate limits like per-file API reads.
The token is passed to git through environment variables, never on the command line or in the URL.
"""

from __future__ import annotations

import base64
import json
import os
import shutil
import subprocess
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from .repos import RepoRef

SPARSE_PATTERNS = "*.tf\n.terraform.lock.hcl\n"
META_NAME = "_fetch.json"


def git_env(token: str) -> dict:
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_CONFIG_")}
    env["GIT_TERMINAL_PROMPT"] = "0"
    if token:
        b64 = base64.b64encode(f"x-access-token:{token}".encode()).decode()
        env.update(GIT_CONFIG_COUNT="1", GIT_CONFIG_KEY_0="http.extraHeader", GIT_CONFIG_VALUE_0=f"Authorization: Basic {b64}")
    return env


def _run(cmd: list[str], env: dict, timeout: int, stdin: str | None = None) -> str:
    p = subprocess.run(cmd, env=env, input=stdin, capture_output=True, text=True, timeout=timeout)
    if p.returncode != 0:
        lines = [ln.strip() for ln in (p.stderr or p.stdout).splitlines() if ln.strip()]
        fatal = next((ln for ln in lines if ln.startswith(("fatal:", "error:"))), lines[-1] if lines else f"exit {p.returncode}")
        raise RuntimeError(fatal[:300])
    return p.stdout.strip()


def fetch_repo(ref: RepoRef, dest: Path, token: str, web_url: str, clone_url_template: str = "", timeout: int = 900) -> dict:
    url = (clone_url_template or f"{web_url.rstrip('/')}/{{full_name}}.git").format(full_name=ref.full_name, repo=ref.full_name.split("/")[-1])
    env = git_env(token)
    result = {"full_name": ref.full_name, "program": ref.program, "team": ref.team, "status": "ok", "sha": "", "branch": "", "error": ""}
    try:
        if dest.exists():
            shutil.rmtree(dest)
        dest.parent.mkdir(parents=True, exist_ok=True)
        _run(["git", "clone", "--quiet", "--depth", "1", "--filter=blob:none", "--no-checkout", "--no-tags", url, str(dest)], env, timeout)
        _run(["git", "-C", str(dest), "sparse-checkout", "set", "--no-cone", "--stdin"], env, timeout, SPARSE_PATTERNS)
        _run(["git", "-C", str(dest), "read-tree", "-mu", "HEAD"], env, timeout)
        result["sha"] = _run(["git", "-C", str(dest), "rev-parse", "HEAD"], env, timeout)
        result["branch"] = _run(["git", "-C", str(dest), "rev-parse", "--abbrev-ref", "HEAD"], env, timeout)
    except subprocess.TimeoutExpired:
        result.update(status="failed", error=f"timed out after {timeout}s")
    except (RuntimeError, OSError) as e:
        msg = str(e)
        if token:
            msg = msg.replace(token, "***")
        result.update(status="failed", error=msg)
    return result


def fetch_all(
    repos: list[RepoRef], checkout_dir: Path, token: str, web_url: str, clone_url_template: str = "", max_workers: int = 4
) -> list[dict]:
    checkout_dir.mkdir(parents=True, exist_ok=True)

    def one(r: RepoRef) -> dict:
        return fetch_repo(r, checkout_dir / r.full_name, token, web_url, clone_url_template)

    with ThreadPoolExecutor(max_workers=max(1, max_workers)) as pool:
        results = list(pool.map(one, repos))
    (checkout_dir / META_NAME).write_text(json.dumps(results, indent=2), encoding="utf-8")
    return results
