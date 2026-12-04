"""Minimal NerdGraph client. Read-only by construction.

* Every document is checked by assert_read_only() before it is sent; anything
  containing `mutation` or `subscription` outside string literals is refused.
* paginate() tries a list of query "tiers" from richest to leanest and falls
  back when the schema rejects a field. That lets the collector run before
  every field name has been confirmed in the NerdGraph Explorer, while still
  recording which tier each object type was collected with.
"""
from __future__ import annotations

import json
import re
import time
from typing import Any, Dict, List, Optional, Sequence, Tuple

from .http import default_transport, request_json

ENDPOINTS = {
    "US": "https://api.newrelic.com/graphql",
    "EU": "https://api.eu.newrelic.com/graphql",
}


class ReadOnlyViolation(Exception):
    """Raised when a GraphQL document is not a plain query."""


class NerdGraphError(Exception):
    def __init__(self, message: str, *, schema: bool = False, status: Optional[int] = None):
        super().__init__(message)
        self.schema = schema
        self.status = status


_STRING_RE = re.compile(r'"(?:\\.|[^"\\])*"')
_COMMENT_RE = re.compile(r"#[^\n]*")
_FORBIDDEN_RE = re.compile(r"\b(mutation|subscription)\b", re.I)
SCHEMA_RE = re.compile(
    r"FieldUndefined|is undefined|Cannot query field|UnknownArgument|Unknown argument|"
    r"UnknownType|Unknown type|InvalidFragmentType|FragmentTypeConditionInvalid|"
    r"Validation error|does not exist",
    re.I,
)


def assert_read_only(query: str) -> None:
    """Refuse anything that is not a plain query. Checked both ways round so a
    quote hidden in a comment cannot mask a keyword."""
    a = _COMMENT_RE.sub("", _STRING_RE.sub('""', query))
    b = _STRING_RE.sub('""', _COMMENT_RE.sub("", query))
    if _FORBIDDEN_RE.search(a) or _FORBIDDEN_RE.search(b):
        raise ReadOnlyViolation("Refusing to send a GraphQL document containing mutation/subscription")


def dig(data: Any, path: Sequence[str]) -> Any:
    cur = data
    for key in path:
        if not isinstance(cur, dict):
            return None
        cur = cur.get(key)
    return cur


class NerdGraphClient:
    def __init__(self, api_key: str, region: str = "US", transport=None, sleep=time.sleep,
                 retries: int = 4, timeout: float = 60.0):
        if not api_key:
            raise ValueError("A New Relic User API key is required (NEW_RELIC_API_KEY)")
        if region.upper() not in ENDPOINTS:
            raise ValueError("region must be US or EU")
        self._key = api_key
        self._url = ENDPOINTS[region.upper()]
        self._transport = transport or default_transport
        self._sleep = sleep
        self._retries = retries
        self._timeout = timeout
        self.warnings: List[str] = []

    def execute(self, query: str, variables: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        assert_read_only(query)
        body = json.dumps({"query": query, "variables": variables or {}}).encode("utf-8")
        headers = {"Content-Type": "application/json", "API-Key": self._key}
        status, parsed, text, _ = request_json(
            self._transport, "POST", self._url, headers, body,
            retries=self._retries, sleep=self._sleep, timeout=self._timeout,
        )
        if status in (401, 403):
            raise NerdGraphError("HTTP %s: API key rejected or lacks access" % status, status=status)
        if status != 200 or parsed is None:
            raise NerdGraphError("HTTP %s: %s" % (status, text[:200]), status=status)
        errors = parsed.get("errors") or []
        data = parsed.get("data")
        if errors:
            msgs = [str(e.get("message", "")) for e in errors]
            schema = any(SCHEMA_RE.search(m) for m in msgs)
            if data is None or schema:
                raise NerdGraphError("; ".join(msgs)[:500], schema=schema, status=status)
            self.warnings.extend(msgs)
        return data or {}


def _run_one_tier(client, query, path, items_key, variables, max_pages):
    uses_cursor = "$cursor" in query
    cursor = None
    seen = set()
    items: List[Any] = []
    for _ in range(max_pages):
        variables_now = dict(variables)
        if uses_cursor:
            variables_now["cursor"] = cursor
        data = client.execute(query, variables_now)
        box = dig(data, path)
        if box is None:
            hint = client.warnings[-1] if client.warnings else "no data returned"
            raise NerdGraphError("No data at %s (%s)" % (".".join(path), hint[:200]))
        if isinstance(box, list):
            items.extend(box)
            break
        items.extend(box.get(items_key) or [])
        nxt = box.get("nextCursor")
        if not uses_cursor or not nxt or nxt in seen:
            break
        seen.add(nxt)
        cursor = nxt
    return items


def paginate(client: NerdGraphClient, tiers: Sequence[str], path: Sequence[str], items_key: Optional[str],
             variables: Optional[Dict[str, Any]] = None, max_pages: int = 1000) -> Tuple[List[Any], int]:
    """Collect every item across pages. Returns (items, tier_index); 0 = richest tier."""
    variables = variables or {}
    for idx, query in enumerate(tiers):
        try:
            return _run_one_tier(client, query, path, items_key, variables, max_pages), idx
        except NerdGraphError as exc:
            if exc.schema and idx < len(tiers) - 1:
                continue
            raise
    raise NerdGraphError("No query tiers supplied")
