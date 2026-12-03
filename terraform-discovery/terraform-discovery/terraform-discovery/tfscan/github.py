"""Minimal GitHub REST client (stdlib only). Used to list repos and read the repo manifest, nothing else.

The token is only ever sent to the configured API host, and never printed.
"""

from __future__ import annotations

import json
import re
import time
import urllib.error
import urllib.request
from typing import Iterator
from urllib.parse import urlencode, urlparse


class ApiError(Exception):
    def __init__(self, status: int, message: str):
        super().__init__(f"GitHub API {status}: {message}")
        self.status = status


class GitHubAPI:
    def __init__(self, api_url: str = "https://api.github.com", token: str = "", timeout: int = 30, retries: int = 3):
        parsed = urlparse(api_url)
        if parsed.scheme not in ("http", "https") or not parsed.netloc:
            raise ValueError(f"api_url must be an http(s) URL, got {api_url!r}")
        self.base = api_url.rstrip("/")
        self.host = parsed.netloc
        self.token = token
        self.timeout = timeout
        self.retries = retries

    def _request(self, url: str, accept: str) -> tuple[bytes, dict]:
        if urlparse(url).netloc != self.host:
            raise ApiError(0, "refusing to send credentials to a different host")
        headers = {"Accept": accept, "X-GitHub-Api-Version": "2022-11-28", "User-Agent": "tf-discovery"}
        if self.token:
            headers["Authorization"] = f"Bearer {self.token}"
        last: Exception | None = None
        for attempt in range(self.retries):
            try:
                req = urllib.request.Request(url, headers=headers)
                with urllib.request.urlopen(req, timeout=self.timeout) as resp:  # noqa: S310 (scheme checked above)
                    return resp.read(), dict(resp.headers)
            except urllib.error.HTTPError as e:
                body = e.read()[:300].decode("utf-8", "replace")
                retry_after = e.headers.get("Retry-After")
                limited = e.code == 429 or (e.code == 403 and (retry_after or e.headers.get("X-RateLimit-Remaining") == "0"))
                if (limited or e.code in (502, 503, 504)) and attempt < self.retries - 1:
                    time.sleep(min(int(retry_after) if (retry_after or "").isdigit() else 2 ** attempt, 60))
                    last = ApiError(e.code, body)
                    continue
                raise ApiError(e.code, re.sub(r"\s+", " ", body)) from None
            except (urllib.error.URLError, TimeoutError) as e:
                last = ApiError(0, f"network error: {getattr(e, 'reason', e)}")
                if attempt < self.retries - 1:
                    time.sleep(2**attempt)
        raise last or ApiError(0, "request failed")

    def get_json(self, path: str, params: dict | None = None):
        url = self.base + path + (("?" + urlencode(params)) if params else "")
        body, _ = self._request(url, "application/vnd.github+json")
        return json.loads(body)

    def paginate(self, path: str, params: dict | None = None) -> Iterator:
        url: str | None = self.base + path + "?" + urlencode({"per_page": 100, **(params or {})})
        while url:
            body, headers = self._request(url, "application/vnd.github+json")
            data = json.loads(body)
            yield from (data if isinstance(data, list) else [data])
            m = re.search(r'<([^>]+)>;\s*rel="next"', {k.lower(): v for k, v in headers.items()}.get("link", ""))
            url = m.group(1) if m else None

    def get_raw_file(self, repo: str, path: str, ref: str | None = None) -> bytes:
        from urllib.parse import quote

        url = f"{self.base}/repos/{repo}/contents/{quote(path)}" + (f"?ref={quote(ref)}" if ref else "")
        body, _ = self._request(url, "application/vnd.github.raw+json")
        return body
