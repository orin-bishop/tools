import unittest

import yaml

from refiner.yamledit import EditError, fill_template, get_value, render, set_value

RULES_LIKE = """# A comment at the top
group:
  name: plain           # the name
  quoted: "a: b"        # needs quotes
  items: [a, b]         # a short list
  flag: false
  block:
    - one
    - two
other: 1
"""


class RenderTests(unittest.TestCase):
    def test_plain_words_stay_plain(self):
        for value in ("summary", "customfield_10100", "platform engineer", "team-save", "a/b.c"):
            self.assertEqual(render(value), value)

    def test_text_that_yaml_would_misread_is_quoted(self):
        for value in ("yes", "true", "no", "null", "123", "1.5", "a: b", "has # hash", "[[{id}:start]]", "", " x"):
            rendered = render(value)
            self.assertTrue(rendered.startswith('"'), value)
            self.assertEqual(yaml.safe_load(f"k: {rendered}")["k"], value, value)

    def test_other_types(self):
        self.assertEqual(render(True), "true")
        self.assertEqual(render(5), "5")
        self.assertEqual(render([]), "[]")
        self.assertEqual(render(["terraform", "yes", "a, b"]), '[terraform, "yes", "a, b"]')
        self.assertEqual(yaml.safe_load("k: " + render(["terraform", "yes", "a, b"]))["k"], ["terraform", "yes", "a, b"])
        with self.assertRaises(EditError):
            render({"a": 1})


class SetValueTests(unittest.TestCase):
    def test_only_the_value_changes_and_every_comment_stays(self):
        new, changed = set_value(RULES_LIKE, "group.name", "other words")
        self.assertTrue(changed)
        self.assertEqual(get_value(new, "group.name"), "other words")
        self.assertIn("# the name", new)
        self.assertIn("# A comment at the top", new)
        self.assertEqual([l for l in new.splitlines() if "name" not in l], [l for l in RULES_LIKE.splitlines() if "name" not in l])

    def test_lists_flags_and_quoted_values(self):
        new, _ = set_value(RULES_LIKE, "group.items", ["x", "y", "z"])
        new, _ = set_value(new, "group.flag", True)
        new, _ = set_value(new, "group.quoted", "plain now")
        data = yaml.safe_load(new)["group"]
        self.assertEqual((data["items"], data["flag"], data["quoted"]), (["x", "y", "z"], True, "plain now"))

    def test_the_comment_stays_in_its_column(self):
        line = next(l for l in RULES_LIKE.splitlines() if "items:" in l)
        new, _ = set_value(RULES_LIKE, "group.items", ["x"])
        new_line = next(l for l in new.splitlines() if "items:" in l)
        self.assertEqual(new_line.index("#"), line.index("#"))
        long, _ = set_value(RULES_LIKE, "group.items", ["a very long item that passes the comment"])
        long_line = next(l for l in long.splitlines() if "items:" in l)
        self.assertIn("comment]  # a short list", long_line)                    # at least two spaces, never touching

    def test_the_same_value_changes_nothing(self):
        new, changed = set_value(RULES_LIKE, "group.items", ["a", "b"])
        self.assertEqual((new, changed), (RULES_LIKE, False))

    def test_a_setting_that_is_not_there_is_never_added(self):
        with self.assertRaises(EditError) as caught:
            set_value(RULES_LIKE, "group.missing", "x")
        self.assertIn("never adds settings", str(caught.exception))

    def test_multi_line_lists_and_groups_are_refused(self):
        with self.assertRaises(EditError):
            set_value(RULES_LIKE, "group.block", ["x"])
        with self.assertRaises(EditError):
            set_value(RULES_LIKE, "group", "x")


class TemplateTests(unittest.TestCase):
    TEMPLATE = """name: REPLACE_NAME   # REPLACE_IN_COMMENT stays
infrastructure: REPLACE_INFRA
steps:
  command: |
    echo first
    REPLACE_COMMANDS
    run --folder REPLACE_FOLDER
"""

    def test_each_kind_of_token(self):
        answers = {"REPLACE_NAME": "my-org", "REPLACE_INFRA": {"type": "K8s", "spec": {"ns": "ci"}},
                   "REPLACE_COMMANDS": "line one\nline two", "REPLACE_FOLDER": "context-repo/docs"}
        filled, missing = fill_template(self.TEMPLATE, answers)
        self.assertEqual(missing, [])
        data = yaml.safe_load(filled)
        self.assertEqual(data["name"], "my-org")
        self.assertEqual(data["infrastructure"], {"type": "K8s", "spec": {"ns": "ci"}})
        self.assertEqual(data["steps"]["command"], "echo first\nline one\nline two\nrun --folder context-repo/docs\n")
        self.assertIn("# REPLACE_IN_COMMENT stays", filled)

    def test_unanswered_tokens_stay_and_are_listed_in_order(self):
        filled, missing = fill_template(self.TEMPLATE, {"REPLACE_NAME": None, "REPLACE_FOLDER": "x"})
        self.assertEqual(missing, ["REPLACE_NAME", "REPLACE_INFRA", "REPLACE_COMMANDS"])
        self.assertIn("name: REPLACE_NAME", filled)

    def test_a_multi_line_answer_cannot_go_inline(self):
        _, missing = fill_template("name: REPLACE_NAME\n", {"REPLACE_NAME": "two\nlines"})
        self.assertEqual(missing, ["REPLACE_NAME"])

    def test_a_hash_inside_quotes_is_not_a_comment(self):
        filled, missing = fill_template('cmd: "a # b REPLACE_X"\n', {"REPLACE_X": "done"})
        self.assertEqual((filled, missing), ('cmd: "a # b done"\n', []))


if __name__ == "__main__":
    unittest.main()
