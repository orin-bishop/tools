import io
import shutil
import subprocess
import sys
import tempfile
import unittest
from datetime import datetime
from pathlib import Path

import yaml

from refiner import doctor
from refiner.bootstrap import (Team, apply_plan, cron_expression, load_setup, make_plan, parse_setup, rules_values,
                               schedule_note)
from refiner.cli import main
from refiner.jira_import import load_field_map
from refiner.rules import RulesError, load_rules
from tests.helpers import ROOT

SHIPPED = (ROOT / "setup.yaml").read_text()
FILLED = (ROOT / "fixtures" / "setup.filled.yaml").read_text()


def project_copy(folder, setup_text=FILLED, with_code=False):
    """A copy of the parts of the project the bootstrap touches (and the code, for bootstrap.sh)."""
    root = Path(folder) / "proj"
    root.mkdir()
    for name in ("rules.yaml", "jira_fields.yaml", "requirements.txt", "bootstrap.sh"):
        shutil.copy2(ROOT / name, root / name)
    shutil.copytree(ROOT / "pipeline" / "templates", root / "pipeline" / "templates")
    shutil.copytree(ROOT / "context", root / "context")
    if with_code:
        shutil.copytree(ROOT / "refiner", root / "refiner", ignore=shutil.ignore_patterns("__pycache__"))
    (root / "setup.yaml").write_text(setup_text)
    return root


def problems(text):
    try:
        parse_setup(text)
    except RulesError as err:
        return err.problems
    return []


class ReadingSetupTests(unittest.TestCase):
    def test_the_shipped_file_reads_with_its_unanswered_values_and_their_lines(self):
        setup = parse_setup(SHIPPED)
        self.assertEqual((setup.answered, setup.total), (15, 40))
        where = dict(setup.unanswered)
        line = next(i for i, l in enumerate(SHIPPED.splitlines(), start=1) if "refinement_day: REPLACE_" in l)
        self.assertEqual(where["teams[1].refinement_day"], line)
        self.assertIn("harness.infrastructure", where)

    def test_the_filled_file_has_every_answer(self):
        setup = parse_setup(FILLED)
        self.assertEqual(setup.unanswered, [])
        self.assertEqual([t.name for t in setup.teams], ["Platform", "Save"])
        self.assertEqual(setup.teams[1].refinement_day, "monday")                 # capitals do not matter
        self.assertEqual(len(setup.references), 5)

    def test_every_problem_is_reported_with_its_line(self):
        bad = (FILLED.replace("refinement_day: Wednesday", "refinement_day: Saturday")
               .replace('run_time: "12:00"', 'run_time: "noon"')
               .replace("base_url: https://jira.example.gov", "base_url: jira.example.gov")
               .replace("acceptance_criteria: customfield_10100", "acceptance_criteria: custom field")
               .replace('marker_start: "[[{id}:start]]"', 'marker_start: "[[start]]"')
               .replace("folder: context-repo/docs", "folder: ../outside"))
        found = problems(bad)
        self.assertEqual(len(found), 6, found)
        joined = "\n".join(found)
        for words in ("must be a working day", 'like "12:00"', "http://", "customfield_12345", "{id}", "simple folder path"):
            self.assertIn(words, joined)
        self.assertTrue(all("line" in p for p in found))

    def test_a_typo_in_a_setting_name_gets_a_suggestion(self):
        found = problems(FILLED.replace("technology_names:", "technology_name:"))
        self.assertTrue(any("Did you mean 'technology_names'" in p for p in found), found)

    def test_shapes_are_checked(self):
        self.assertTrue(any("infrastructure block" in p for p in problems(SHIPPED.replace(
            "infrastructure: REPLACE_INFRASTRUCTURE", "infrastructure: just text"))))
        self.assertTrue(any("one name on one line" in p for p in problems(SHIPPED.replace("org: REPLACE_ORG", 'org: ""'))))
        self.assertTrue(any("at least one team" in p for p in problems(SHIPPED[:SHIPPED.index("teams:")] + "teams: []\n"
                                                                      + SHIPPED[SHIPPED.index("# -----", SHIPPED.index("teams:")):])))


class ScheduleTests(unittest.TestCase):
    def test_the_working_day_before_refinement(self):
        days = {day: Team("t", refinement_day=day).run_day for day in ("monday", "tuesday", "wednesday", "thursday", "friday")}
        self.assertEqual(days, {"monday": "friday", "tuesday": "monday", "wednesday": "tuesday",
                                "thursday": "wednesday", "friday": "thursday"})

    def test_cron(self):
        self.assertEqual(cron_expression("12:00", "tuesday"), "0 12 * * 2")
        self.assertEqual(cron_expression("09:30", "friday"), "30 9 * * 5")

    def test_the_note_for_one_day_and_for_several(self):
        one = schedule_note([Team("A", refinement_day="wednesday"), Team("B", refinement_day="wednesday")])
        self.assertEqual(one, "This report runs every Tuesday, the working day before team refinement (Wednesday).")
        many = schedule_note([Team("A", refinement_day="wednesday"), Team("B", refinement_day="monday")])
        self.assertIn("Tuesday (A); Friday (B)", many)
        self.assertEqual(schedule_note([Team("A")]), "")

    def test_the_default_role_follows_the_allowed_roles(self):
        rules = (ROOT / "rules.yaml").read_text()
        values = rules_values(parse_setup(FILLED.replace("allowed_roles: [platform engineer, project lead]",
                                                         "allowed_roles: [tech lead]")), rules)
        self.assertEqual(values["suggestions.default_role"], "tech lead")
        self.assertNotIn("suggestions.default_role", rules_values(parse_setup(FILLED), rules))


class PlanAndApplyTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.root = project_copy(self.folder.name)
        self.rules_before = (self.root / "rules.yaml").read_text()

    def apply(self, setup_text=None, now=None):
        if setup_text is not None:
            (self.root / "setup.yaml").write_text(setup_text)
        plan = make_plan(self.root, load_setup(self.root / "setup.yaml"))
        return plan, apply_plan(self.root, plan, now)

    def test_a_full_apply_writes_everything_and_it_all_checks_out(self):
        plan, backup = self.apply()
        self.assertEqual(plan.problems, [])
        rules = load_rules(self.root / "rules.yaml")
        self.assertEqual(rules.jira_base_url, "https://jira.example.gov")
        self.assertEqual(rules.labels_required, ("program-x",))
        self.assertEqual(rules.themes_known, ("terraform", "ansible"))
        self.assertEqual(rules.confluence_marker_start, "[[{id}:start]]")
        self.assertIn("Tuesday (Platform); Friday (Save)", rules.schedule_note)
        self.assertEqual(load_field_map(self.root / "jira_fields.yaml").acceptance_criteria, "customfield_10100")
        pipeline = (self.root / "pipeline" / "harness-pipeline.yaml").read_text()
        self.assertNotIn("REPLACE_", pipeline.split("\n", 3)[3])
        data = yaml.safe_load(pipeline)["pipeline"]
        self.assertEqual(data["orgIdentifier"], "program_org")
        self.assertEqual(data["stages"][0]["stage"]["spec"]["infrastructure"]["type"], "KubernetesDirect")
        self.assertEqual(sorted(p.name for p in (self.root / "pipeline").glob("harness-trigger-*.yaml")),
                         ["harness-trigger-friday.yaml", "harness-trigger-tuesday.yaml"])
        trigger = yaml.safe_load((self.root / "pipeline" / "harness-trigger-friday.yaml").read_text())["trigger"]
        self.assertEqual(trigger["source"]["spec"]["spec"]["expression"], "0 12 * * 5")
        self.assertTrue((self.root / "exports").is_dir() and (self.root / "refinement-out").is_dir())
        self.assertEqual((backup / "rules.yaml").read_text(), self.rules_before)          # the originals are kept
        self.assertIn("REPLACE_ACCEPTANCE_CRITERIA_FIELD_ID", (backup / "jira_fields.yaml").read_text())
        self.assertFalse((backup / "pipeline").exists())                                  # new files have nothing to back up

    def test_only_values_change_in_rules_yaml(self):
        self.apply()
        before, after = self.rules_before.splitlines(), (self.root / "rules.yaml").read_text().splitlines()
        self.assertEqual(len(before), len(after))
        comments = lambda lines: [l.split("#", 1)[1] for l in lines if "#" in l]      # noqa: E731
        self.assertEqual(comments(before), comments(after))

    def test_a_second_run_changes_nothing(self):
        self.apply()
        plan = make_plan(self.root, load_setup(self.root / "setup.yaml"))
        self.assertTrue(plan.empty, [c.path for c in plan.changes])

    def test_replaced_files_are_backed_up_first(self):
        self.apply()
        changed = FILLED.replace("technology_names: [terraform, ansible]", "technology_names: [terraform, kubernetes]")
        plan, backup = self.apply(changed, now=datetime(2026, 12, 1, 9, 0, 0))
        self.assertEqual(backup.name, "20261201-090000")
        self.assertIn("ansible", (backup / "rules.yaml").read_text())
        self.assertIn("kubernetes", (self.root / "rules.yaml").read_text())

    def test_the_shipped_answers_leave_the_rules_alone_and_build_what_they_can(self):
        plan, _ = self.apply(SHIPPED)
        self.assertEqual((self.root / "rules.yaml").read_text(), self.rules_before)
        self.assertIn("REPLACE_ORG", (self.root / "pipeline" / "harness-pipeline.yaml").read_text())
        self.assertEqual(list((self.root / "pipeline").glob("harness-trigger-*.yaml")), [])     # no refinement day yet

    def test_a_trigger_for_a_day_no_team_uses_any_more_is_removed_but_hand_written_files_stay(self):
        self.apply()
        (self.root / "pipeline" / "harness-trigger-mine.yaml").write_text("trigger: {name: hand written}\n")
        one_team = FILLED.replace("refinement_day: monday", "refinement_day: wednesday")
        plan, _ = self.apply(one_team)
        names = sorted(p.name for p in (self.root / "pipeline").glob("harness-trigger-*.yaml"))
        self.assertEqual(names, ["harness-trigger-mine.yaml", "harness-trigger-tuesday.yaml"])
        self.assertIn(("pipeline/harness-trigger-friday.yaml", "delete"), [(c.path, c.action) for c in plan.changes])

    def test_gitignore_keeps_other_lines_and_holds_one_block(self):
        (self.root / ".gitignore").write_text("my-notes.txt\n")
        self.apply()
        self.apply(FILLED.replace("[terraform, ansible]", "[terraform]"))
        text = (self.root / ".gitignore").read_text()
        self.assertTrue(text.startswith("my-notes.txt\n"))
        self.assertEqual(text.count("# >>> refiner bootstrap"), 1)
        for entry in ("exports/", "snapshot.json", "refinement-out/", ".bootstrap-backup/"):
            self.assertIn(entry, text.splitlines())

    def test_references_list_the_repos_and_the_teams(self):
        self.apply()
        text = (self.root / "REFERENCES.md").read_text()
        self.assertIn("| harness-jira-query | https://github.example.gov/program/harness-jira-query |", text)
        self.assertIn("| Save | team-save | save | Monday | Friday | 102 | payments-save-api |", text)
        self.assertIn("repo listing and information report", text)

    def test_nothing_is_written_when_any_check_fails(self):
        (self.root / "pipeline" / "templates" / "harness-trigger.yaml.template").unlink()
        plan = make_plan(self.root, load_setup(self.root / "setup.yaml"))
        self.assertTrue(plan.problems)
        self.assertIn("rules.yaml", [c.path for c in plan.changes])               # a rules change WAS planned ...
        with self.assertRaises(RulesError):
            apply_plan(self.root, plan)
        self.assertEqual((self.root / "rules.yaml").read_text(), self.rules_before)   # ... and still not written

    def test_after_a_full_apply_the_self_check_has_no_fail_lines(self):
        self.apply()
        checks = doctor.run_checks(self.root / "rules.yaml", self.root / "jira_fields.yaml", self.root / "context",
                                   self.root / "pipeline", self.root / "setup.yaml")
        self.assertEqual([c.message for c in checks if c.status == "FAIL"], [])
        self.assertEqual({c.topic for c in checks if c.status == "TODO"}, {"work patterns", "hints"})


class CommandTests(unittest.TestCase):
    def run_cli(self, root, *extra):
        out = io.StringIO()
        return main(["bootstrap", "--setup", str(root / "setup.yaml"), "--root", str(root), *extra], out=out), out.getvalue()

    def test_dry_run_shows_and_writes_nothing_then_apply_writes(self):
        with tempfile.TemporaryDirectory() as folder:
            root = project_copy(folder)
            code, text = self.run_cli(root)
            self.assertEqual(code, 0)
            self.assertIn("dry run", text)
            self.assertIn("workbook.jira_base_url", text)
            self.assertIn("Run again with --apply", text)
            self.assertFalse((root / "pipeline" / "harness-pipeline.yaml").exists())
            code, text = self.run_cli(root, "--apply")
            self.assertEqual(code, 0)
            self.assertIn("Next: python -m refiner doctor", text)
            self.assertTrue((root / "pipeline" / "harness-pipeline.yaml").exists())
            code, text = self.run_cli(root)
            self.assertIn("Nothing to change.", text)

    def test_unanswered_values_are_listed_with_lines(self):
        with tempfile.TemporaryDirectory() as folder:
            _, text = self.run_cli(project_copy(folder, SHIPPED))
        self.assertIn("Answers: 15 of 40 filled in", text)
        self.assertIn("- teams[1].refinement_day  (line", text)

    def test_a_broken_setup_file_is_a_clean_error(self):
        with tempfile.TemporaryDirectory() as folder:
            code, text = self.run_cli(project_copy(folder, FILLED.replace("refinement_day: monday", "refinement_day: sunday")))
        self.assertEqual(code, 2)
        self.assertIn("The setup file has 1 problem(s)", text)


class ScriptTests(unittest.TestCase):
    """bootstrap.sh itself, on a copy of the project. --skip-tests, so it does not run this suite again."""

    def script(self, root, *args):
        run = subprocess.run(["bash", str(root / "bootstrap.sh"), "--skip-tests", "--python", sys.executable, *args],
                             capture_output=True, text=True, timeout=120)
        return run.returncode, run.stdout + run.stderr

    def test_dry_run_then_apply(self):
        with tempfile.TemporaryDirectory() as folder:
            root = project_copy(folder, with_code=True)
            code, text = self.script(root)
            self.assertEqual(code, 1, text)                                     # nothing generated yet: the self-check fails
            self.assertIn("Nothing was written.", text)
            self.assertFalse((root / "pipeline" / "harness-pipeline.yaml").exists())
            code, text = self.script(root, "--apply")
            self.assertEqual(code, 0, text)
            self.assertIn("Ready.", text)
            self.assertIn("the working day before team refinement", text)
            self.assertTrue((root / "pipeline" / "harness-trigger-tuesday.yaml").exists())

    def test_a_broken_setup_stops_before_the_self_check(self):
        with tempfile.TemporaryDirectory() as folder:
            root = project_copy(folder, FILLED.replace('run_time: "12:00"', 'run_time: "noon"'), with_code=True)
            code, text = self.script(root, "--apply")
        self.assertEqual(code, 2)
        self.assertIn("Fix the problems above in setup.yaml", text)

    def test_an_unknown_option(self):
        with tempfile.TemporaryDirectory() as folder:
            code, text = self.script(project_copy(folder, with_code=True), "--bogus")
        self.assertEqual(code, 2)
        self.assertIn("Unknown option: --bogus", text)


if __name__ == "__main__":
    unittest.main()
