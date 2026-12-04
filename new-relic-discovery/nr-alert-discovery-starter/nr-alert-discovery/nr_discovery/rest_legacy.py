"""Legacy (non-NRQL) alert conditions through REST v2.

REST v2 alerts conditions endpoints are excluded from New Relic's July 31, 2027
retirement notice, which is why this path is still the way to see them. All calls
are GET. Endpoint paths follow the endpoint names in that notice; the exact
response keys and the infrastructure endpoint are CONFIRM items.

KNOWN UNKNOWN: whether REST v2 with a User API key returns conditions for
accounts other than the key's primary account. Per-policy failures are recorded
as errors, not raised, so the run continues and the report shows the gap.
"""
from __future__ import annotations

import time
from concurrent.futures import ThreadPoolExecutor
from typing import Any, Dict, List, Optional, Tuple

from .http import default_transport, request_json

REST_BASE = {"US": "https://api.newrelic.com/v2/", "EU": "https://api.eu.newrelic.com/v2/"}
INFRA_BASE = {  # CONFIRM host and path
    "US": "https://infra-api.newrelic.com/v2/alerts/conditions",
    "EU": "https://infra-api.eu.newrelic.com/v2/alerts/conditions",
}

# family, path template, query string template
ENDPOINTS = (
    ("apm", "alerts_conditions.json", "policy_id={policy_id}"),
    ("external_service", "alerts_external_service_conditions.json", "policy_id={policy_id}"),
    ("synthetics", "alerts_synthetics_conditions.json", "policy_id={policy_id}"),
    ("location_failure", "alerts_location_failure_conditions/policies/{policy_id}.json", ""),
)


class LegacyRestError(Exception):
    def __init__(self, message: str, status: Optional[int] = None):
        super().__init__(message)
        self.status = status


def _first_list(data: Any) -> List[Any]:
    if isinstance(data, list):
        return data
    if isinstance(data, dict):
        for value in data.values():
            if isinstance(value, list):
                return value
    return []


def _with_page(url: str, page: int) -> str:
    return url + ("&" if "?" in url else "?") + "page=%d" % page


def _has_next(headers: Dict[str, str]) -> bool:
    for key, value in headers.items():
        if key.lower() == "link" and 'rel="next"' in value:
            return True
    return False


class LegacyRestClient:
    def __init__(self, api_key: str, region: str = "US", transport=None, sleep=time.sleep,
                 retries: int = 4, timeout: float = 60.0):
        self._key = api_key
        self._base = REST_BASE[region.upper()]
        self._infra = INFRA_BASE[region.upper()]
        self._transport = transport or default_transport
        self._sleep = sleep
        self._retries = retries
        self._timeout = timeout

    def get(self, url: str) -> Tuple[Any, Dict[str, str]]:
        headers = {"Api-Key": self._key, "Accept": "application/json"}
        status, parsed, text, resp_headers = request_json(
            self._transport, "GET", url, headers, None,
            retries=self._retries, sleep=self._sleep, timeout=self._timeout,
        )
        if status != 200 or parsed is None:
            raise LegacyRestError("HTTP %s: %s" % (status, text[:160]), status)
        return parsed, resp_headers

    def _paged(self, family: str, policy_id: str, url: str, max_pages: int = 20) -> List[Dict[str, Any]]:
        out: List[Dict[str, Any]] = []
        for page in range(1, max_pages + 1):
            data, headers = self.get(_with_page(url, page))
            for item in _first_list(data):
                row = dict(item)
                row["_family"] = family
                row["_policy_id"] = str(policy_id)
                out.append(row)
            if not _has_next(headers):
                break
        return out

    def _infra_conditions(self, policy_id: str, limit: int = 200) -> List[Dict[str, Any]]:
        data, _ = self.get("%s?policy_id=%s&limit=%d" % (self._infra, policy_id, limit))
        rows = []
        for item in _first_list(data):
            row = dict(item)
            row["_family"] = "infra"
            row["_policy_id"] = str(policy_id)
            rows.append(row)
        if len(rows) >= limit:
            raise LegacyRestError("infra conditions may be truncated at %d" % limit)
        return rows

    def collect(self, policy_ids: List[str], include_infra: bool = False, workers: int = 4):
        """Return (items, errors) across every policy and legacy endpoint."""
        tasks = []
        for pid in policy_ids:
            for family, path, query in ENDPOINTS:
                url = self._base + path.format(policy_id=pid)
                if query:
                    url += "?" + query.format(policy_id=pid)
                tasks.append((family, pid, url))
            if include_infra:
                tasks.append(("infra", pid, ""))

        def run(task):
            family, pid, url = task
            try:
                if family == "infra":
                    return self._infra_conditions(pid), None
                return self._paged(family, pid, url), None
            except LegacyRestError as exc:
                return [], {"policy_id": str(pid), "family": family, "error": str(exc)[:200]}

        items: List[Dict[str, Any]] = []
        errors: List[Dict[str, str]] = []
        with ThreadPoolExecutor(max_workers=max(1, workers)) as pool:
            for rows, err in pool.map(run, tasks):
                items.extend(rows)
                if err:
                    errors.append(err)
        return items, errors
