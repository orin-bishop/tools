# GitHub Topics Report

Finds every repo tagged with a team topic (`pet`, `viz`, ...), compares that to a
human-maintained registry, and hunts for repos that *look* like they belong to a team
but were never tagged. Publishes the result to Confluence and emails a summary.

```
GitHub ──► inventory ──► manifest ──► enrich ──► classify ──► history ──► render ──► Confluence page
 (GraphQL     all repos    team-by-team  commits +   registry     coverage    HTML +      + email
  + REST)     + teams      repo JSON     READMEs     diff+score   trend       email
                           vs GitHub                 + age tiers
```

**Keeping it maintained is the point:** see [docs/GOVERNANCE.md](docs/GOVERNANCE.md) for the operating
model (policy, weekly rhythm, roles, KPIs, path to prevention).

## Layout

| Path | Purpose |
|---|---|
| `config/teams.yml` | **The registry.** Teams, topics, members, known repos, exclusions, tuning. |
| `scripts/inventory.py` | Stage 1. All repos in the org(s) via GraphQL; team members + repo access via REST. |
| `scripts/manifest.py` | Stage 1b. Pulls the team-by-team repo JSON, merges it into the registry, compares topics with GitHub. |
| `scripts/enrich.py` | Stage 2. Recent commit authors + README for repos that could still be untagged. |
| `scripts/classify.py` | Stage 3. Registry-vs-topic diff and candidate scoring (pure logic). |
| `scripts/history.py` | Stage 3b. Appends this run's coverage to a rolling history for the trend. |
| `scripts/state_branch.sh` | Stores that history on an orphan branch of the info-reports repo between runs. |
| `docs/GOVERNANCE.md` | Operating model: policy, cadence, roles, KPIs, risks, path to prevention. |
| `scripts/render.py` | Stage 4. Confluence storage-format page, email HTML, subject line. |
| `scripts/run_report.sh` | Runs stages 1-4. |
| `scripts/publish_confluence.py`, `send_email.py` | Fallbacks if you don't use the Harness templates. |
| `harness/github_topics_report.yaml` | The (read-only) report pipeline. |
| `scripts/backfill_properties.py` | Seeds the custom properties from the manifest. Dry-run by default; hash-gated apply. |
| `harness/backfill_properties.yaml` | Plan -> human approval -> apply pipeline for the backfill. |
| `tests/` | 133 tests, including full runs against a mock GitHub API. |

## Run it locally

```bash
pip install -r requirements.txt
export GITHUB_TOKEN=...            # read-only: repo + read:org (or a GitHub App token)
export GH_ORGS=my-org              # or set settings.orgs in config/teams.yml
bash scripts/run_report.sh         # writes ./out
python -m unittest discover -s tests
```

First run tip: `SKIP_ENRICH=true bash scripts/run_report.sh` is fast (name, topic, CODEOWNERS and
team-access signals only) and is a good way to sanity check your config before the full run.

GitHub Enterprise Server: set `GITHUB_API_URL=https://HOST/api/v3` (GraphQL URL is derived).

Outputs in `out/`: `confluence.html`, `email.html`, `email_subject.txt`, `results.json`,
`registry_suggestions.yml`, `candidates.csv`, `<team>_repos.csv`, `needs_action.txt`, and with the
manifest on: `manifest.json`, `manifest_topic_drift.csv`, `manifest_proposed.json`; from the backfill:
`backfill_plan.csv/json`, `backfill_plan_hash.txt`, `backfill_summary.txt`, `backfill_result.json`; and
`history.json` (the coverage trend).

## The registry (`config/teams.yml`)

Three views of each team are compared:

| View | Source |
|---|---|
| **Tagged** | repos carrying the team's GitHub topic |
| **Registry** | `repos:` in `teams.yml` - what we believe |
| **Candidates** | untagged, unregistered, unexcluded repos, scored |

The report flags: **in registry but missing the topic**, **tagged but not in registry**,
**registry entries not found** (renamed/deleted), and **ranked candidates**. Archived repos and
forks are skipped. Confirmed false positives go in `exclude:` so they stop reappearing.
`registry_suggestions.yml` is a paste-ready YAML of everything above.

Adding a team (e.g. another group) is a new block in `teams.yml`; no code changes.

## Manifest sync (the team-by-team repo JSON)

Your other repo keeps a JSON of every repo in the program, grouped by team, with topics. This
pipeline reads it straight from GitHub (contents API, same token), so no local clones are needed.
It does two jobs:

1. **Membership.** Manifest repos are merged into each team's registry (alongside `repos:` in
   `teams.yml`). A manifest `pet` repo without the `pet` topic shows up as "needs topic"; a
   repo tagged `pet` that the manifest doesn't list shows up as "not in registry".
2. **Topics.** Every manifest repo's topics are compared with what GitHub says.

| Finding | Meaning |
|---|---|
| Topics differ | per repo: *on GitHub, not in manifest* / *in manifest, not on GitHub* |
| Not found on GitHub | in the manifest but renamed / deleted |
| Topic list vs GitHub | topics in use on GitHub missing from the manifest's master topic list, and list entries nothing uses |
| More than one team | a repo listed under two teams |
| Unmapped teams | manifest teams with no `teams.yml` entry (topics still compared) |

**Source of truth:** GitHub for topics, the manifest for team membership. So topic drift means "update
the manifest", and `out/manifest_proposed.json` is a machine-readable patch for exactly that
(`topics_by_repo`, `vocabulary_additions`, `vocabulary_unused`) that your downloader repo can ingest.
A team's own topic is not repeated as drift, since it's already reported as "needs topic".

**Enable it** in `config/teams.yml` (`settings.manifest`): set `enabled: true`, `repo` and `path`.
The token must be able to read that repo. For a local run you can skip GitHub with
`MANIFEST_FILE=./repos.json`.

**Layout is auto-detected** (team to list of repos, team to object with `repos`, team to repo map,
list of team objects, or a flat list with a team field; optionally under a top-level `teams`). Repos may
be `org/repo`, bare names, or GitHub / SSH URLs. If detection picks the wrong keys, set the overrides
(`teams_path`, `repos_key`, `team_key`, `name_key`, `topics_key`, `topic_list_path`, `team_map`). If it
parses **zero** repos the run fails with a message listing the top-level keys, rather than quietly
reporting nothing (`required: false` downgrades that to a warning on the page).

## Custom properties: a label that doesn't touch any repo

Topics are free-form and a file per repo means a pull request per repo. Org **custom properties**
(e.g. `program`, `team`) are set centrally through the API, so nothing is added to any repo and no
team has to do anything. The manifest already lists repos team by team, so it seeds them in one pass.

**Report side** (`settings.properties.enabled: true`): the inventory reads every repo's property values
(one paginated call) plus the org's property schema. Per team in `teams.yml`:

```yaml
team-one:
  use_topic: false                      # don't require a topic for this team
  property: {program: <value>, team: <value>}   # all conditions must match; a list matches any value
```

A repo counts as labelled if it has the topic *or* satisfies the property rule. New report sections:
**registry repos missing the property**, **labelled but not in registry**, and a warning panel if your
config names a property that doesn't exist, a value the schema doesn't allow, or the token can't read
properties. Topic-only reports look exactly as before.

**Backfill** (`scripts/backfill_properties.py`, run via `harness/backfill_properties.yaml`):

| Status | Meaning |
|---|---|
| set | repo has no value yet - will be written |
| ok | already correct |
| differs | has a *different* value - skipped unless `--overwrite` |
| invalid | property not in the schema, or value not allowed |
| conflict | repo is in two teams whose rules disagree |
| not_on_github / outside_orgs / no_rule | reported, never written |

Safety, in order of how much they matter:
1. **Dry-run is the default.** It writes `backfill_plan.csv/json` and a one-line summary; nothing goes to GitHub.
2. **Existing values are never overwritten** unless you pass `--overwrite`.
3. **Validated against the real schema** first; select values are rewritten to the schema's own spelling.
4. **Apply is hash-gated.** `--apply` needs `--expect-hash <hash from the dry-run>` (or `--yes` locally) and
   aborts, writing nothing, if the plan has changed since it was approved.
5. **Separate write token.** Apply uses `GITHUB_WRITE_TOKEN`; the read-only `GITHUB_TOKEN` is never used to write.
6. **Start small.** `--limit 5` acts on five repos; the Harness pipeline defaults to that.
7. In Harness a human approves between plan and apply (`HarnessApproval`).

```bash
export OUT_DIR=out GITHUB_TOKEN=... MANIFEST_FILE=./repos.json   # (or settings.manifest)
python scripts/inventory.py && python scripts/manifest.py
python scripts/backfill_properties.py --limit 5                   # dry-run: review out/backfill_plan.csv
GITHUB_WRITE_TOKEN=... python scripts/backfill_properties.py --limit 5 --apply --expect-hash $(cat out/backfill_plan_hash.txt)
```

**Before the first real run, in a sandbox org:** the tests use a mock that encodes the endpoint shapes
this code assumes (`GET /orgs/{org}/properties/values` returning `repository_full_name` + `properties`,
`GET /orgs/{org}/properties/schema`, and `PATCH /orgs/{org}/properties/values` with `repository_names` +
`properties`, max 30 repos per call). Those match GitHub's docs as far as I could check, but confirm
them once against a real org before trusting a production run. Also confirm your token's
custom-properties permissions: read for the report, write for the backfill.

## Placeholders you fill in (kept out of this repo on purpose)

| Where | What |
|---|---|
| `config/teams.yml` `settings.orgs` | GitHub org(s) |
| `config/teams.yml` team blocks | team keys, `property:` names and values, `github_team`, members |
| `config/teams.yml` `settings.manifest` | manifest repo/path, and `team_map` if names differ |
| `config/teams.yml` `settings.governance` | `policy_start` date and `grace_days` once leadership adopts the policy |
| `harness/*.yaml` `REPLACE_*` | project/org ids, connectors, secrets (`github_report_token`, `github_property_write_token`, and `info_reports_push_url` if you persist history), approver group |
| GitHub org | create the property schema (needs an org owner), e.g. single-select `program` and `team` |

## Keeping it maintained (detect, correct, report)

You can't block repo creation in a shared org, so the design assumes labels get forgotten and makes
that cheap to notice and cheap to fix. Details and the proposed policy are in
[docs/GOVERNANCE.md](docs/GOVERNANCE.md). What the tooling does:

- **Age tiers** (`settings.governance`): every unlabelled repo is **new** (inside `grace_days`), **overdue**
  (created after `policy_start`, past the grace period) or **backlog** (older). Based only on creation date, so no stored state.
- **Likely owners:** each candidate and overdue row lists the repo's top recent committers, so chasing a repo
  means messaging a named person.
- **Coverage KPI:** per team and overall, `known` (labelled / known repos) and `estimated` (also counting
  likely-but-unlabelled repos). Overlapping teams aren't double counted.
- **Trend:** `history.py` appends each run to a rolling history; with `PERSIST_HISTORY=true` the pipeline keeps it
  on a `report-state` branch of the info-reports repo (`state_branch.sh`; set `GIT_PUSH_URL` with credentials).
  An unreachable remote is an error, never a silent reset of the trend.
- **Weekly auto-proposal:** run the backfill with `INCLUDE_CANDIDATES=high`. High-confidence unlabelled repos are
  added to the plan *with the evidence*, a person approves, and it applies only if the plan is unchanged.
  Repos that look like two teams become `conflict` rows, never a guess.

## Candidate scoring

Every candidate lists *why*, so a human can judge. Defaults (tune under `settings.weights`):

| Signal | Points | Notes |
|---|---|---|
| Team has admin/maintain on repo | 5 | needs `github_team` + `read:org` |
| CODEOWNERS references the team | 5 | |
| Repo name contains the team token | 4 | delimited token: `pet-api` yes; `petition`, `carpet`, `petstore` no |
| Near-miss topic (`pets`, `team-pet`) | 4 | someone tried to tag it |
| Members wrote >=50% / >=25% / >=10% of recent commits | 4 / 3 / 2 | uses *share*, so busy shared libraries don't light up |
| Any member commit at all | 1 | |
| Team has write access | 3 | |
| Description mentions keyword | 2 | |
| README mentions keyword 2+ times | 1 | |
| Created inside window with member activity | 1 | |

Buckets: **high >= 7**, **medium >= 4**, **low >= 2** (`settings.thresholds`). The email shows
high + medium; Confluence shows everything (low is collapsed).

## Harness setup

1. Put this folder in the info-reports repo (the pipeline assumes `./github-topics-report`).
2. Create a secret `github_report_token` (read-only token or GitHub App installation token).
3. Import `harness/github_topics_report.yaml` and replace every `REPLACE_*`.
4. **Fill in the two template steps** (`publish_confluence`, `send_email`): set `templateRef`,
   `versionLabel`, and map `templateInputs` to your templates' schemas. The inputs they need:
   - Confluence: page id, body file `out/confluence.html` (storage format).
   - Email: recipients, subject from `out/email_subject.txt`, HTML body from `out/email.html`.
5. Run with `EMAIL_RECIPIENTS` set to your test group and `EMAIL_TEST_MODE=true`
   (adds a TEST banner and `[TEST]` subject prefix). Widen recipients when happy.

`EMAIL_MODE=on_drift` only sends when something needs action; `always` sends every run.
`PERSIST_HISTORY=true` keeps the coverage trend between runs (needs the `GIT_PUSH_URL` secret, see the YAML).

The backfill is a **separate pipeline** (`harness/backfill_properties.yaml`: plan, approval, apply) so the report
stays read-only. It needs one more secret, `github_property_write_token`, and an approver group. Set
`INCLUDE_CANDIDATES=high` for the weekly run that also labels brand-new repos.

**No template?** Swap a template step for a Run step:

```yaml
- step:
    type: Run
    name: Publish to Confluence
    identifier: publish_confluence
    spec:
      connectorRef: REPLACE_DOCKER_CONNECTOR
      image: python:3.12-slim
      shell: Bash
      command: cd github-topics-report && python scripts/publish_confluence.py
      envVariables:
        CONFLUENCE_BASE_URL: https://yourorg.atlassian.net/wiki
        CONFLUENCE_PAGE_ID: <+pipeline.variables.CONFLUENCE_PAGE_ID>
        CONFLUENCE_EMAIL: you@yourorg.com
        CONFLUENCE_API_TOKEN: <+secrets.getValue("confluence_api_token")>
```

`send_email.py` works the same way (`SMTP_HOST`, `EMAIL_FROM`, `EMAIL_RECIPIENTS`, ...).

## Known limits

- **Creator isn't exposed by GraphQL.** "Who authored a repo recently" is approximated by commit
  authorship inside the window, plus a bonus for repos created inside it.
- **Commit sample is capped at 100 per repo** (newest first). Shares are computed over that sample.
- **Commits only count when the author email is linked to a GitHub account.** Unlinked commits
  dilute the share but can't be attributed.
- **`on_drift` repeats** until the item is tagged, registered or excluded - there is no "new since
  last run" yet.
- **Manifest layout is detected, not known.** Verify the first run's "Manifest sync" counts match your JSON.
- **Labels can't be enforced at creation.** This detects within days and corrects with one approval; prevention
  (templates, scaffolder, creation pipeline) is a later phase with its own decision criteria in the governance doc.
- **Candidate labelling is heuristic.** It is off by default, high-confidence only when on, and always human-approved.
  A plan can differ between plan and apply if a commit lands in between (the hash check then aborts safely).
- **Property API shapes are unverified against a live org** (see the sandbox note above).
- **Org repos only.** Personal-account repos aren't scanned.
- **Team signals need `read:org`.** Without it the report still runs and says so on the page.

## Next steps

1. Run the backfill for one team with `--limit`, in a sandbox org first, then widen.
2. Turn on `PERSIST_HISTORY` so the coverage trend starts accumulating.
3. Set `policy_start` once leadership adopts the policy; the overdue tier switches on.
4. Rulesets that target repos by property (branch protection, required workflows, release conventions): the
   incentive that makes teams want the label.
5. Backstage / scaffolder sets the property at repo creation (governance phase B).
6. Add a Backstage catalog source alongside the manifest and property sources once its ownership model is known.
