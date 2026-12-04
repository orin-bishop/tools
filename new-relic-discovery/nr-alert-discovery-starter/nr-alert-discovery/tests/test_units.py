import json
import re
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from nr_discovery import queries as Q
from nr_discovery.masking import host_of, mask_tree
from nr_discovery.nerdgraph import NerdGraphClient, NerdGraphError, ReadOnlyViolation, assert_read_only, paginate
from nr_discovery.terraform import load_state, load_tfvars_names


class ReadOnlyGuardTests(unittest.TestCase):
    def test_plain_query_allowed(self):
        assert_read_only("{ actor { user { name } } }")

    def test_mutation_refused(self):
        with self.assertRaises(ReadOnlyViolation):
            assert_read_only('mutation { alertsPolicyDelete(accountId: 1, id: "2") { id } }')

    def test_mutation_hidden_behind_comment_quote_refused(self):
        with self.assertRaises(ReadOnlyViolation):
            assert_read_only('# "\nmutation { x(y: "a") }')

    def test_word_inside_string_literal_is_fine(self):
        assert_read_only('{ actor { account(id: 1) { nrql(query: "SELECT * FROM X WHERE note = \'mutation\'") { results } } } }')

    def test_every_shipped_query_is_read_only(self):
        documents = [Q.PREFLIGHT, Q.ACCOUNTS, Q.ACTIVITY]
        for tiers, *_ in Q.OBJECTS.values():
            documents.extend(tiers)
        for doc in documents:
            assert_read_only(doc)

    def test_client_refuses_before_sending(self):
        sent = []
        client = NerdGraphClient("key", transport=lambda *a: sent.append(a) or (200, "{}", {}))
        with self.assertRaises(ReadOnlyViolation):
            client.execute("mutation { x }")
        self.assertEqual(sent, [])


class MaskingTests(unittest.TestCase):
    def test_url_keeps_host_only(self):
        masked = mask_tree([{"key": "url", "value": "https://hooks.slack.com/services/T/B/SECRET"}])
        self.assertNotIn("SECRET", json.dumps(masked))
        self.assertEqual(host_of(masked[0]["value"]), "hooks.slack.com")

    def test_secret_keys_and_emails(self):
        masked = mask_tree([{"key": "token", "value": "abc"}, {"key": "email", "value": "a.b@corp.example.com"}])
        self.assertEqual(masked[0]["value"], "***")
        self.assertEqual(masked[1]["value"], "***@corp.example.com")

    def test_auth_block_keeps_type_only(self):
        masked = mask_tree({"auth": {"authType": "BASIC", "user": "me@x.com", "password": "pw"}})
        self.assertEqual(masked["auth"]["authType"], "BASIC")
        self.assertEqual(masked["auth"]["user"], "***")
        self.assertEqual(masked["auth"]["password"], "***")


class PaginationTests(unittest.TestCase):
    def test_follows_cursor_and_falls_back_on_schema_error(self):
        calls = []

        def transport(method, url, headers, body, timeout):
            payload = json.loads(body)
            calls.append(payload)
            if "rich" in payload["query"]:
                return 200, json.dumps({"errors": [{"message": "Validation error (FieldUndefined@[x]) : Field 'rich' is undefined"}]}), {}
            cursor = payload["variables"].get("cursor")
            if cursor is None:
                page = {"nextCursor": "c2", "things": [1, 2]}
            else:
                page = {"nextCursor": None, "things": [3]}
            return 200, json.dumps({"data": {"box": page}}), {}

        client = NerdGraphClient("key", transport=transport)
        rich = "query($cursor: String) { box(cursor: $cursor) { rich } }"
        lean = "query($cursor: String) { box(cursor: $cursor) { things } }"
        items, tier = paginate(client, [rich, lean], ["box"], "things")
        self.assertEqual(items, [1, 2, 3])
        self.assertEqual(tier, 1)

    def test_non_schema_error_is_raised(self):
        client = NerdGraphClient("key", transport=lambda *a: (200, json.dumps({"errors": [{"message": "rate limited"}]}), {}))
        with self.assertRaises(NerdGraphError):
            paginate(client, ["query { x }"], ["x"], "y")

    def test_retries_then_succeeds(self):
        statuses = iter([503, 429, 200])
        sleeps = []

        def transport(*args):
            status = next(statuses)
            return status, json.dumps({"data": {"ok": True}}), {}

        client = NerdGraphClient("key", transport=transport, sleep=sleeps.append)
        self.assertEqual(client.execute("{ ok }"), {"ok": True})
        self.assertEqual(len(sleeps), 2)


class TerraformInputTests(unittest.TestCase):
    def test_show_json_and_state_formats(self):
        with tempfile.TemporaryDirectory() as tmp:
            show = {"values": {"root_module": {
                "resources": [{"address": "newrelic_alert_policy.a", "type": "newrelic_alert_policy", "values": {"id": "11", "name": "payments-api-latency"}}],
                "child_modules": [{"resources": [{"address": "module.x.newrelic_nrql_alert_condition.c", "type": "newrelic_nrql_alert_condition",
                                                  "values": {"id": "11:101", "name": "c"}}]}]}}}
            p = Path(tmp) / "show.json"
            p.write_text(json.dumps(show))
            resources = load_state(p)
            self.assertEqual({r["kind"] for r in resources}, {"policy", "condition"})
            self.assertIn("101", next(r for r in resources if r["kind"] == "condition")["ids"])

            state = {"resources": [{"type": "newrelic_workflow", "name": "w", "instances": [{"attributes": {"id": "w-1", "name": "payments workflow"}}]},
                                   {"type": "aws_s3_bucket", "name": "ignored", "instances": [{"attributes": {"id": "x"}}]}]}
            q = Path(tmp) / "terraform.tfstate"
            q.write_text(json.dumps(state))
            self.assertEqual([r["kind"] for r in load_state(q)], ["workflow"])

    def test_tfvars_names(self):
        with tempfile.TemporaryDirectory() as tmp:
            (Path(tmp) / "a.tfvars").write_text('teams = { payments = { policy = { name = "payments-api-latency" } } }\n')
            (Path(tmp) / "b.tfvars.json").write_text(json.dumps({"x": {"name": "platform-hosts"}}))
            self.assertEqual(load_tfvars_names(Path(tmp)), ["payments-api-latency", "platform-hosts"])


if __name__ == "__main__":
    unittest.main()
