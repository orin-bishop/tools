# What we need from the Fed side

INTERNAL USE ONLY - Via Logic LLC.

This is the working list for the assistant that finishes this project on the Fed side. Work down it with a person.
**Almost every answer goes in one file, `setup.yaml`**; the key is shown next to each item. Then:

    ./bootstrap.sh            see what the answers would change (writes nothing)
    ./bootstrap.sh --apply    make the changes and run the self-check

Repeat as answers come in: unanswered values (still `REPLACE_...`) are skipped, and running it twice changes nothing.
`./bootstrap.sh` lists every unanswered value with its line number.

**Keep it safe.** Bring field ids, names, YAML and settings, never story text, secrets or CUI. Secrets stay in Harness:
refer to them by name inside the command blocks. To check a real export, run
`python -m refiner doctor --snapshot snapshot.json`: it prints counts only and is safe to share.

## A. Harness pipelines (examples to copy from)

- [ ] **The existing Harness pipeline that queries Jira.** Copy its export commands into `harness.jira_export_commands`.
      They must save four files: `exports/current_sprint.json`, `future_sprints.json`, `backlog.json`, `epics.json`.
- [ ] **The existing Confluence publisher.** Copy its commands into `harness.confluence_publish_commands` (loop over
      `refinement-out/confluence/manifest.json`), and its marker format into `confluence.marker_start` / `marker_end`.
- [ ] **The example pipeline that creates workbooks.** Copy how it saves files into `harness.save_report_commands`, and
      compare its workbook with `refiner/workbook.py` (checklist in HANDOFF.md).
- [ ] **Names (never values):** `harness.org`, `harness.project`, `harness.git_connector` (clones THIS repo),
      `harness.this_repo_name`, `harness.image_connector`, `harness.python_image` (Python 3.9+).
- [ ] **The infrastructure block** from an existing pipeline, pasted under `harness.infrastructure`.
- [ ] After `--apply`, compare the generated `pipeline/harness-pipeline.yaml` with the existing pipelines before
      importing it into Harness.

## B. The weekly run

- [ ] **Each team's refinement day:** `teams[].refinement_day` (Monday to Friday). The report runs **every week, the
      working day before team refinement**; the bootstrap writes one trigger per day (`pipeline/harness-trigger-<day>.yaml`)
      and the sentence the reports print.
- [ ] **The run time and the time zone Harness uses for cron** (often UTC): `schedule.run_time`, `schedule.cron_timezone`.
- [ ] **Who gets told** when the report is ready (the Confluence page link, and where the workbook and update pack live).
      This is a Harness notification or a team habit; note it in RUNBOOK.md.

## C. Jira

- [ ] **Jira base URL** (Data Center): `jira.base_url`. Story keys become links.
- [ ] **The field list** (`GET /rest/api/2/field`, ids and names only): `jira.fields.acceptance_criteria`,
      `story_points`, `epic_link`, `sprint`.
- [ ] **Where epic dates live.** Jira Data Center has no standard epic start date. Find the fields used (for example
      Target start / Target end, or the due date): `jira.epic_fields`.
- [ ] **Issue type names and "done" statuses:** `jira.issue_types`, `jira.done_statuses`.
- [ ] **Board ids per team:** `teams[].board_ids` (for the export commands).
- [ ] After the first export: `python -m refiner snapshot ...` then `python -m refiner doctor --snapshot snapshot.json`
      to check the field mapping from counts alone.

## D. Teams and how they label things

- [ ] **The team list:** `teams[]`, each with `name`, `jira_label` and `github_topic` (the platform team's topic is `pet`).
- [ ] **Labels every story needs** (for example a program label): `labels.required_on_every_story`. Any allowed-only
      list: `labels.allowed`. (Label suggestions by words stay in `rules.yaml` -> `labels.suggest`.)
- [ ] **Technology names that should start titles** (for example Terraform, Ansible): `technology_names`.
- [ ] **Allowed roles** for "As a ..." (for example platform engineer): `allowed_roles`.
- [ ] **The tech stack** (AWS services and tools) to turn into confirmed work patterns. These stay in `rules.yaml` ->
      `sizing.work_patterns`; a person confirms each one.

## E. Repositories

- [ ] **The context repo** (the program metrics repo): `context_repo.url`, how your pipelines clone it
      (`context_repo.clone_commands`), and the folder with the context files (`context_repo.folder`). Draft
      `hints.yaml` from it and have a person confirm every hint.
- [ ] **Reference repos to point the next assistant at** (`reference_repos`; written to REFERENCES.md). Read them for
      patterns; do not copy content out:
  - [ ] the repo holding the existing Jira query pipeline
  - [ ] the repo holding the Confluence publisher
  - [ ] the repo holding the workbook example pipeline
  - [ ] any shared Harness templates repo
  - [ ] the program metrics repo (context)
- [ ] **Possible repos for each team:** `teams[].possible_repos`. They feed Phase 3, the repo topic audit.
- [ ] **For a later, separate effort: a repo listing and information report on Confluence.** REFERENCES.md has a
      section to note what it should show for each repo (owner team, topics, purpose, last activity, pipelines).

## F. People and approvals (not in setup.yaml)

- [ ] **Who approves rule changes** (project leads) and **who may run bulk uploads** in Jira (Jira admins only).
- [ ] **Who owns the pipeline**, and who to ask when it fails.
- [ ] **Whether an approved AI endpoint exists** for the pipeline (optional; template mode works without one).

## When the list is done

1. `./bootstrap.sh --apply` ends with "Ready." and `python -m refiner doctor --strict` shows no FAIL and no TODO lines.
2. Import the generated pipeline into Harness, run it once on one team's board, and review the workbook and update
   pack with that team (story P1-11, the pilot).
3. Turn on the weekly triggers.
