"""GraphQL documents, one list of tiers per object type (richest first).

VERIFIED = field shape appears in New Relic's NerdGraph tutorials.
CONFIRM  = plausible but not verified; check it in the NerdGraph Explorer. The
           collector falls back to the next tier if the schema rejects a field
           and records which tier it used in raw/<account>/<object>.json.
Everything here is a plain query. nr_discovery.nerdgraph refuses mutations.
"""

# VERIFIED path; the `accounts` field itself is CONFIRM.
PREFLIGHT = "{ actor { user { name } accounts { id name } } }"
ACCOUNTS = "{ actor { accounts { id name } } }"

POLICIES = [
    # VERIFIED (policiesSearch, cursor pagination, id/name/incidentPreference)
    """query($id: Int!, $cursor: String) { actor { account(id: $id) { alerts {
  policiesSearch(cursor: $cursor) { nextCursor totalCount policies { id name incidentPreference } } } } } }""",
]

_EXPIRATION = "expiration { closeViolationsOnExpiration expirationDuration openViolationOnExpiration ignoreOnExpectedTermination }"
_SIGNAL = "signal { aggregationWindow aggregationMethod aggregationDelay }"
_TERMS = "terms { operator priority threshold thresholdDuration thresholdOccurrences }"

NRQL_CONDITIONS = [
    # Tier 0 (CONFIRM): type-specific fragments for expiration, signal, terms.
    """query($id: Int!, $cursor: String) { actor { account(id: $id) { alerts {
  nrqlConditionsSearch(cursor: $cursor) { nextCursor totalCount nrqlConditions {
    id type name policyId enabled description runbookUrl nrql { query }
    ... on AlertsNrqlStaticCondition { %(exp)s %(sig)s %(terms)s }
    ... on AlertsNrqlBaselineCondition { %(exp)s %(sig)s %(terms)s }
    ... on AlertsNrqlOutlierCondition { %(exp)s %(sig)s %(terms)s }
  } } } } } }""" % {"exp": _EXPIRATION, "sig": _SIGNAL, "terms": _TERMS},
    # Tier 1 (CONFIRM): interface fields only.
    """query($id: Int!, $cursor: String) { actor { account(id: $id) { alerts {
  nrqlConditionsSearch(cursor: $cursor) { nextCursor totalCount nrqlConditions {
    id type name policyId enabled description runbookUrl nrql { query } } } } } } }""",
    # Tier 2 (VERIFIED)
    """query($id: Int!, $cursor: String) { actor { account(id: $id) { alerts {
  nrqlConditionsSearch(cursor: $cursor) { nextCursor totalCount nrqlConditions {
    id type name policyId nrql { query } } } } } } }""",
]

DESTINATIONS = [
    # Tier 0 (CONFIRM): type, active, scope, properties. Scope also reveals
    # organization-level (cross-account) destinations.
    """query($id: Int!, $cursor: String) { actor { account(id: $id) { aiNotifications {
  destinations(cursor: $cursor) { nextCursor totalCount entities {
    id name type active scope { id type } properties { key value } } } } } } }""",
    """query($id: Int!, $cursor: String) { actor { account(id: $id) { aiNotifications {
  destinations(cursor: $cursor) { nextCursor totalCount entities {
    id name type active scope { id type } } } } } } }""",
    # VERIFIED
    """query($id: Int!, $cursor: String) { actor { account(id: $id) { aiNotifications {
  destinations(cursor: $cursor) { nextCursor totalCount entities { id name } } } } } }""",
]

CHANNELS = [
    # Tier 0 (CONFIRM)
    """query($id: Int!, $cursor: String) { actor { account(id: $id) { aiNotifications {
  channels(cursor: $cursor) { nextCursor totalCount entities {
    id name type product destinationId active } } } } } }""",
    """query($id: Int!, $cursor: String) { actor { account(id: $id) { aiNotifications {
  channels(cursor: $cursor) { nextCursor totalCount entities { id name type } } } } } }""",
    # VERIFIED
    """query($id: Int!, $cursor: String) { actor { account(id: $id) { aiNotifications {
  channels(cursor: $cursor) { nextCursor totalCount entities { id name } } } } } }""",
]

WORKFLOWS = [
    # Tier 0 (CONFIRM): issuesFilter, lastRun, destinationsEnabled.
    """query($id: Int!, $cursor: String) { actor { account(id: $id) { aiWorkflows {
  workflows(filters: {}, cursor: $cursor) { nextCursor totalCount entities {
    id name workflowEnabled destinationsEnabled lastRun
    destinationConfigurations { channelId name type notificationTriggers }
    issuesFilter { name type predicates { attribute operator values } }
    enrichments { id name } } } } } } }""",
    # VERIFIED
    """query($id: Int!, $cursor: String) { actor { account(id: $id) { aiWorkflows {
  workflows(filters: {}, cursor: $cursor) { nextCursor totalCount entities {
    id name workflowEnabled
    destinationConfigurations { channelId name type notificationTriggers }
    enrichments { id name } } } } } } }""",
]

MUTING_RULES = [
    # CONFIRM: query name and fields. `condition` holds the predicates that say WHAT is muted
    # (needed to link a muting rule to policies or conditions). No cursor: treated as a plain list.
    """query($id: Int!) { actor { account(id: $id) { alerts {
  mutingRules { id name enabled description
    condition { operator conditions { attribute operator values } }
    schedule { startTime endTime timeZone repeat endRepeat } } } } } }""",
    """query($id: Int!) { actor { account(id: $id) { alerts {
  mutingRules { id name enabled description schedule { startTime endTime timeZone repeat endRepeat } } } } } }""",
    """query($id: Int!) { actor { account(id: $id) { alerts { mutingRules { id name enabled } } } } }""",
]

# CONFIRM: attribute names on NrAiIssue. Optional (--with-activity).
ACTIVITY_NRQL = "SELECT count(*) FROM NrAiIssue FACET policyIds SINCE 90 days ago LIMIT MAX"
ACTIVITY = """query($id: Int!, $nrql: Nrql!) { actor { account(id: $id) { nrql(query: $nrql) { results } } } }"""

# object name -> (tiers, path to container, items key, mask secrets in raw output)
OBJECTS = {
    "policies": (POLICIES, ["actor", "account", "alerts", "policiesSearch"], "policies", False),
    "nrql_conditions": (NRQL_CONDITIONS, ["actor", "account", "alerts", "nrqlConditionsSearch"], "nrqlConditions", False),
    "destinations": (DESTINATIONS, ["actor", "account", "aiNotifications", "destinations"], "entities", True),
    "channels": (CHANNELS, ["actor", "account", "aiNotifications", "channels"], "entities", True),
    "workflows": (WORKFLOWS, ["actor", "account", "aiWorkflows", "workflows"], "entities", False),
    "muting_rules": (MUTING_RULES, ["actor", "account", "alerts", "mutingRules"], None, True),
}
