"""Tiny HTTP helper shared by the NerdGraph and REST clients (stdlib only).

A transport is any callable
    transport(method, url, headers, body, timeout) -> (status, text, headers)
so tests can inject a fake. status 0 means a network-level failure.
"""
from __future__ import annotations

import json
import time
import urllib.error
import urllib.request
from typing import Callable, Dict, Optional, Tuple

Transport = Callable[[str, str, Dict[str, str], Optional[bytes], float], Tuple[int, str, Dict[str, str]]]

RETRY_STATUSES = {0, 429, 500, 502, 503, 504}


def default_transport(method, url, headers, body, timeout):
    """urllib transport. Honors HTTPS_PROXY / HTTP_PROXY from the environment."""
    req = urllib.request.Request(url, data=body, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return resp.status, resp.read().decode("utf-8", "replace"), dict(resp.headers.items())
    except urllib.error.HTTPError as exc:
        return exc.code, exc.read().decode("utf-8", "replace"), dict(exc.headers.items()) if exc.headers else {}
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        return 0, str(exc), {}


def request_json(transport, method, url, headers, body=None, *, retries=4, sleep=time.sleep, timeout=60.0):
    """Send a request, retrying transient failures with exponential backoff.

    Returns (status, parsed_json_or_None, text, response_headers).
    Never put secrets in `url`; the API key travels in `headers` only.
    """
    status, text, resp_headers = 0, "", {}
    for attempt in range(retries + 1):
        status, text, resp_headers = transport(method, url, headers, body, timeout)
        if status not in RETRY_STATUSES:
            break
        if attempt < retries:
            sleep(min(2 ** attempt, 30))
    try:
        parsed = json.loads(text) if text else None
    except ValueError:
        parsed = None
    return status, parsed, text, resp_headers
