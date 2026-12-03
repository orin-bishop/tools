"""Shared test helpers: fixture paths, a mock GitHub API server, and bare git remotes built from the fixtures."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

FIXTURES = ROOT / "tests" / "fixtures"
REPOS = FIXTURES / "repos" / "acme"
REGISTRY_FILE = ROOT / "config" / "modules.yml"


def make_remotes(dest: Path, extra_files: dict[str, dict[str, str]] | None = None) -> Path:
    """Create bare git repos <dest>/<repo>.git from the fixture repos. Returns the remotes dir."""
    env = dict(os.environ, GIT_AUTHOR_NAME="t", GIT_AUTHOR_EMAIL="t@example.com", GIT_COMMITTER_NAME="t", GIT_COMMITTER_EMAIL="t@example.com")
    work, remotes = dest / "work", dest / "remotes"
    work.mkdir(parents=True)
    remotes.mkdir(parents=True)
    for repo in REPOS.iterdir():
        w = work / repo.name
        shutil.copytree(repo, w)
        for rel, text in (extra_files or {}).get(repo.name, {}).items():
            (w / rel).parent.mkdir(parents=True, exist_ok=True)
            (w / rel).write_text(text, encoding="utf-8")
        (w / "notes.bin").write_bytes(b"x" * 500)  # non-Terraform file: must not be checked out
        for cmd in (["init", "-q", "-b", "main"], ["add", "-A", "-f"], ["commit", "-q", "-m", "init"]):
            subprocess.run(["git", "-C", str(w)] + cmd, env=env, check=True, capture_output=True)
        subprocess.run(["git", "clone", "-q", "--bare", str(w), str(remotes / f"{repo.name}.git")], check=True, capture_output=True)
    return remotes


class MockGitHub:
    """Tiny GitHub REST stand-in. Records requests; serves paginated org repos, properties, and a manifest file."""

    def __init__(self):
        self.requests: list[dict] = []
        self.manifest = json.dumps({"team": ["acme/app-one"]})
        outer = self

        class H(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def _send(self, code, body, headers=None):
                data = body if isinstance(body, bytes) else json.dumps(body).encode()
                self.send_response(code)
                for k, v in (headers or {}).items():
                    self.send_header(k, v)
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def do_GET(self):
                outer.requests.append({"path": self.path, "auth": self.headers.get("Authorization")})
                host = f"http://127.0.0.1:{outer.port}"
                if self.path.startswith("/orgs/acme/repos"):
                    if "page=2" in self.path:
                        return self._send(200, [{"name": "archived-one", "full_name": "acme/archived-one", "archived": True, "default_branch": "main"}])
                    return self._send(200, [{"name": "app-one", "full_name": "acme/app-one", "archived": False, "default_branch": "main"},
                                            {"name": "broken", "full_name": "acme/broken", "archived": False, "default_branch": "main"}],
                                      {"Link": f'<{host}/orgs/acme/repos?per_page=100&type=all&page=2>; rel="next"'})
                if self.path.startswith("/orgs/acme/properties/values"):
                    return self._send(200, [
                        {"repository_name": "app-one", "properties": [{"property_name": "program", "value": "viz"}]},
                        {"repository_name": "broken", "properties": [{"property_name": "program", "value": "pet"}]}])
                if self.path.startswith("/orgs/evil/repos"):
                    return self._send(200, [], {"Link": '<http://127.0.0.1:1/steal>; rel="next"'})
                if self.path.startswith("/repos/acme/manifest/contents/repos.json"):
                    return self._send(200, outer.manifest.encode())
                return self._send(404, {"message": "Not Found"})

        self.server = HTTPServer(("127.0.0.1", 0), H)
        self.port = self.server.server_address[1]
        self.url = f"http://127.0.0.1:{self.port}"
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)

    def __enter__(self):
        self.thread.start()
        return self

    def __exit__(self, *a):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=5)
