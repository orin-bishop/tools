"""A fake New Relic API used by the offline tests.

It answers NerdGraph POSTs and REST v2 GETs from canned data and records every
request so tests can assert the run was read-only. The richest condition tier is
rejected with a schema error so the fallback path is exercised, account 1002 fails
every query so error handling is exercised, and policies are served in two pages
so pagination is exercised.
"""
import json
import re

SECRET_WEBHOOK = "https://hooks.slack.com/services/T0000/B0000/SUPERSECRETTOKEN"

POLICIES_P1 = [
    {"id": "11", "name": "payments-api-latency", "incidentPreference": "PER_CONDITION"},
    {"id": "12", "name": "payments-empty", "incidentPreference": "PER_POLICY"},
]
POLICIES_P2 = [
    {"id": "13", "name": "platform-hosts", "incidentPreference": "PER_CONDITION"},
    {"id": "14", "name": "legacy test policy", "incidentPreference": "PER_POLICY"},
]

QUERY_A = "SELECT average(duration) FROM Transaction WHERE appName = 'checkout'"

NRQL = [
    {"id": "101", "type": "STATIC", "name": "payments latency high", "policyId": "11", "enabled": True,
     "description": "", "runbookUrl": "https://wiki.example.com/runbooks/latency", "nrql": {"query": QUERY_A}},
    {"id": "102", "type": "BASELINE", "name": "payments traffic drop", "policyId": "11", "enabled": False,
     "description": "", "runbookUrl": None, "nrql": {"query": "SELECT count(*) FROM Transaction"}},
    {"id": "103", "type": "STATIC", "name": "platform copy of latency", "policyId": "13", "enabled": True,
     "description": "", "runbookUrl": None, "nrql": {"query": "select  average(duration)   from Transaction where appName = 'checkout'"}},
    {"id": "104", "type": "STATIC", "name": "platform cpu", "policyId": "13", "enabled": True,
     "description": "", "runbookUrl": "https://wiki.example.com/runbooks/cpu", "nrql": {"query": "SELECT average(cpuPercent) FROM SystemSample"}},
]

DESTINATIONS = [
    {"id": "d-1", "name": "payments slack", "type": "SLACK", "active": True, "scope": {"id": "1001", "type": "ACCOUNT"},
     "properties": [{"key": "url", "value": SECRET_WEBHOOK}, {"key": "token", "value": "xoxb-very-secret"}]},
    {"id": "d-2", "name": "platform email", "type": "EMAIL", "active": True, "scope": {"id": "1001", "type": "ACCOUNT"},
     "properties": [{"key": "email", "value": "oncall.person@example.com"}]},
    {"id": "d-3", "name": "orphan webhook", "type": "WEBHOOK", "active": True, "scope": {"id": "1001", "type": "ACCOUNT"},
     "properties": [{"key": "url", "value": "https://hooks.example.com/in/abc123secret"}]},
]

CHANNELS = [
    {"id": "ch-1", "name": "payments to slack", "type": "SLACK", "product": "IINT", "destinationId": "d-1", "active": True},
    {"id": "ch-2", "name": "platform to email", "type": "EMAIL", "product": "IINT", "destinationId": "d-2", "active": True},
    {"id": "ch-3", "name": "unused channel", "type": "EMAIL", "product": "IINT", "destinationId": "d-2", "active": True},
]

WORKFLOWS = [
    {"id": "w-1", "name": "payments workflow", "workflowEnabled": True, "destinationsEnabled": True, "lastRun": None,
     "destinationConfigurations": [{"channelId": "ch-1", "name": "payments to slack", "type": "SLACK", "notificationTriggers": ["ACTIVATED", "CLOSED"]},
                                   {"channelId": "ch-2", "name": "platform to email", "type": "EMAIL", "notificationTriggers": ["ACTIVATED"]}],
     "issuesFilter": {"name": "payments", "type": "FILTER", "predicates": [{"attribute": "labels.policyIds", "operator": "EXACTLY_MATCHES", "values": ["11"]}]},
     "enrichments": []},
    {"id": "w-2", "name": "platform workflow (off)", "workflowEnabled": False, "destinationsEnabled": True, "lastRun": None,
     "destinationConfigurations": [{"channelId": "ch-2", "name": "platform to email", "type": "EMAIL", "notificationTriggers": ["ACTIVATED"]}],
     "issuesFilter": {"name": "platform", "type": "FILTER", "predicates": [{"attribute": "labels.policyIds", "operator": "EXACTLY_MATCHES", "values": ["13"]}]},
     "enrichments": []},
]

MUTING = [
    {"id": "m-1", "name": "platform maintenance mute", "enabled": True, "description": "",
     "condition": {"operator": "AND", "conditions": [{"attribute": "policyId", "operator": "EQUALS", "values": ["13"]}]},
     "schedule": None},
]

LEGACY = {
    "alerts_conditions.json": {"14": [{"id": 9001, "name": "legacy apm error rate", "enabled": True, "type": "apm_app_metric", "entities": ["555"]}]},
    "alerts_synthetics_conditions.json": {"13": [{"id": 9002, "name": "legacy ping", "enabled": True, "monitor_id": "m-1"}]},
}
LEGACY_KEYS = {
    "alerts_conditions.json": "conditions",
    "alerts_external_service_conditions.json": "external_service_conditions",
    "alerts_synthetics_conditions.json": "synthetics_conditions",
}


class FakeApi:
    def __init__(self):
        self.requests = []   # (method, url, body_text)
        self.nerdgraph_queries = []
        self.rest_urls = []

    def __call__(self, method, url, headers, body, timeout):
        text = body.decode("utf-8") if body else ""
        self.requests.append((method, url, text))
        assert headers.get("API-Key") or headers.get("Api-Key"), "request sent without an API key header"
        if method == "POST":
            return self._nerdgraph(json.loads(text))
        return self._rest(url)

    def _gql(self, data=None, errors=None):
        body = {}
        if data is not None:
            body["data"] = data
        if errors:
            body["errors"] = [{"message": m} for m in errors]
        return 200, json.dumps(body), {}

    def _nerdgraph(self, payload):
        query, variables = payload["query"], payload.get("variables", {})
        self.nerdgraph_queries.append(query)
        acct = variables.get("id")
        if "accounts { id name }" in query:
            data = {"actor": {"user": {"name": "Test User"}, "accounts": [{"id": 1001, "name": "Payments"}, {"id": 1002, "name": "Broken"}]}}
            return self._gql(data)
        if acct == 1002:
            return self._gql(None, ["Validation error: access denied"])  # a broken account must not stop the run
        if "policiesSearch" in query:
            if variables.get("cursor"):
                page = {"nextCursor": None, "totalCount": 4, "policies": POLICIES_P2}
            else:
                page = {"nextCursor": "page2", "totalCount": 4, "policies": POLICIES_P1}
            return self._gql({"actor": {"account": {"alerts": {"policiesSearch": page}}}})
        if "nrqlConditionsSearch" in query:
            if "AlertsNrqlStaticCondition" in query:
                return self._gql(None, ["Validation error (FieldUndefined@[x]) : Field 'expiration' in type 'Y' is undefined"])
            page = {"nextCursor": None, "totalCount": len(NRQL), "nrqlConditions": NRQL}
            return self._gql({"actor": {"account": {"alerts": {"nrqlConditionsSearch": page}}}})
        if "destinations(" in query:
            page = {"nextCursor": None, "totalCount": 3, "entities": DESTINATIONS}
            return self._gql({"actor": {"account": {"aiNotifications": {"destinations": page}}}})
        if "channels(" in query:
            page = {"nextCursor": None, "totalCount": 3, "entities": CHANNELS}
            return self._gql({"actor": {"account": {"aiNotifications": {"channels": page}}}})
        if "workflows(" in query:
            page = {"nextCursor": None, "totalCount": 2, "entities": WORKFLOWS}
            return self._gql({"actor": {"account": {"aiWorkflows": {"workflows": page}}}})
        if "mutingRules" in query:
            return self._gql({"actor": {"account": {"alerts": {"mutingRules": MUTING}}}})
        return self._gql(None, ["unexpected query in fake api"])

    def _rest(self, url):
        self.rest_urls.append(url)
        m = re.search(r"/v2/(alerts_[a-z_]+\.json)\?policy_id=(\d+)", url)
        if m:
            endpoint, policy = m.group(1), m.group(2)
            rows = LEGACY.get(endpoint, {}).get(policy, [])
            key = LEGACY_KEYS.get(endpoint, "conditions")
            return 200, json.dumps({key: rows}), {}
        if "alerts_location_failure_conditions/policies/" in url:
            return 404, json.dumps({"error": {"title": "Not Found"}}), {}
        return 404, "{}", {}
