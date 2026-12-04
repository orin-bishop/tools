"""Mask secrets before anything is written to disk or rendered.

Policy (from the plan): show destination type, name, and host only. Webhook
URLs keep scheme and host; tokens, keys, passwords, and emails are replaced.
"""
from __future__ import annotations

import re
from typing import Any
from urllib.parse import urlparse

MASK = "***"
_SECRET_KEY_RE = re.compile(
    r"(token|secret|password|passwd|apikey|api_key|api-key|routingkey|routing_key|"
    r"integrationkey|integration_key|credential|bearer|authorization)",
    re.I,
)
_URL_RE = re.compile(r"https?://[^\s\"'<>]+", re.I)
_EMAIL_RE = re.compile(r"[A-Za-z0-9._%+\-]+@([A-Za-z0-9.\-]+\.[A-Za-z]{2,})")


def mask_url(url: str) -> str:
    parsed = urlparse(url)
    host = parsed.hostname or ""
    if not host:
        return MASK
    return "%s://%s/%s" % (parsed.scheme, host, MASK)


def mask_string(value: str) -> str:
    value = _URL_RE.sub(lambda m: mask_url(m.group(0)), value)
    return _EMAIL_RE.sub(lambda m: MASK + "@" + m.group(1), value)


def mask_value(key: str, value: Any) -> Any:
    if value is None:
        return None
    if _SECRET_KEY_RE.search(key or ""):
        return MASK
    if isinstance(value, str):
        return mask_string(value)
    return value


def mask_tree(obj: Any, parent_key: str = "") -> Any:
    """Return a masked copy of a JSON-like structure."""
    if isinstance(obj, dict):
        # NerdGraph "properties" arrive as {"key": "...", "value": "..."} pairs.
        if isinstance(obj.get("key"), str) and "value" in obj:
            out = {k: mask_tree(v, k) for k, v in obj.items() if k not in ("value", "displayValue")}
            for field in ("value", "displayValue"):
                if field in obj:
                    out[field] = mask_value(obj["key"], obj[field]) if not isinstance(obj[field], (dict, list)) \
                        else mask_tree(obj[field], obj["key"])
            return out
        out = {}
        for k, v in obj.items():
            if parent_key == "auth" and k != "authType" and not isinstance(v, (dict, list)):
                out[k] = MASK if v is not None else None
            else:
                out[k] = mask_tree(v, k)
        return out
    if isinstance(obj, list):
        return [mask_tree(v, parent_key) for v in obj]
    if isinstance(obj, str):
        return mask_value(parent_key, obj)
    return obj


def host_of(value: str) -> str:
    """Host part of a (possibly masked) URL, or ''."""
    if not isinstance(value, str):
        return ""
    m = _URL_RE.search(value)
    return (urlparse(m.group(0)).hostname or "") if m else ""
