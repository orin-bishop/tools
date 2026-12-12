# nr-alert-discovery

Read-only discovery of every alerting object in New Relic (policies, conditions, destinations,
channels, workflows, muting rules), compared against what your Terraform repo manages, rendered
as a static HTML report for Confluence.

**Status: starter kit.** Tested offline against a fake API (46 tests). It has **not** been run against
real New Relic yet. Several query fields are marked `CONFIRM` (see "Known unknowns"). Internal use only.

Companion plan: *New Relic Alerting Discovery: Plan and Handoff*. This kit covers the collector,
normalizer, **ownership rules**, findings, gap analysis, and report. Publishing to Confluence and the final Harness
pipeline are left to your existing mechanisms.

## Requirements

- Python 3.9 or newer (tested on 3.13). **No third-party packages.**
- A read-only New Relic **User API key** from a Via Logic corporate account.
- Optional: Terraform state JSON and/or a tfvars directory for the gap analysis.

## One-time setup

**Easiest: one file.** `bootstrap.py` contains the whole kit. Put it anywhere and run:

```bash
python3 bootstrap.py                 # creates ./nr-alert-discovery with every file, then runs the setup
python3 bootstrap.py --test          # same, then runs the offline tests
python3 bootstrap.py --list          # shows what it would create; writes nothing
```

It checks every embedded file against its SHA-256 before writing anything, writes only under the target
folder, never replaces a file that already exists (unless `--force`), and never replaces your own settings
(`ownership/*.csv`, `ownership/rules.json`, `capabilities.json`), even with `--force`. It makes no network
calls, installs nothing and deletes nothing. The embedded files are stored as plain text so it can be reviewed.
After you change anything in the kit, regenerate it with `python3 tools/make_bootstrap.py`.

**Or from the zip:**

```bash
unzip nr-alert-discovery-starter.zip && cd nr-alert-discovery
python3 -m nr_discovery init
```

`init` is safe to re-run. It creates `runs/`, the `ownership/` rule files (with headers only), and
`capabilities.json` if they are missing, and it **never overwrites** a file that already exists. It checks
the Python version, confirms your rule files load, and reports whether `NEW_RELIC_API_KEY` is set
(presence only; the value is never printed). It does not call New Relic and installs nothing.

Using the kit inside an existing repo? Copy just the `nr_discovery/` folder in and run `init` from the
repo root; it creates the rest.

## Quick start

```bash
export NEW_RELIC_API_KEY=...        # never pass the key as a flag; never commit it
export NEW_RELIC_REGION=US          # or EU

RUN=runs/$(date -u +%Y%m%dT%H%M%SZ)

python3 -m nr_discovery preflight --run-dir $RUN          # key works? which accounts are visible?
python3 -m nr_discovery collect   --run-dir $RUN          # raw, masked JSON per account
python3 -m nr_discovery terraform --run-dir $RUN \
    --tf-state state.json --tfvars-dir path/to/tfvars     # run in parallel with collect
python3 -m nr_discovery build     --run-dir $RUN \
    --ownership-dir ownership --capabilities capabilities.json   # normalize + ownership + analyze + render
open $RUN/report.html
```

`python3 -m nr_discovery all --run-dir $RUN ...` runs everything in order. Each stage can be re-run
on its own because every stage reads and writes files under the run folder.

Get state JSON with read-only backend access: `terraform show -json > state.json`.

## Stages and files

| Stage | Command | Writes |
| --- | --- | --- |
| 1 Preflight | `preflight` | `accounts.json` |
| 2a Collect | `collect` | `raw/<account>/<object>.json`, `collect_status.json` |
| 2b Terraform | `terraform` | `terraform/inventory.json` |
| 3 Normalize | `normalize` | `normalized/<entity>.json` and `.csv` |
| 3b Ownership | `ownership` | `ownership/ownership.csv`, `ownership/by_team/<team>.csv`, `ownership/summary.json`, `relationships.csv` |
| 4 Analyze | `analyze` | `findings.csv`, `gap_analysis.csv`, `coverage_by_team.csv`, `coverage_by_type.csv`, `backlog.csv` |
| 5 Render | `render` | `report_fragment.html`, `report.html`, `manifest.json` |
| 6 Publish | your mechanism | publishes `report_fragment.html` or `report.html` |

`collect` accepts `--accounts 1,2`, `--no-legacy` (skip REST v2), `--include-infra`, and
`--with-activity` (90-day issue counts per policy). A failure in one object or account is written
to `collect_status.json` and the run continues; the report appendix lists every error.

## Safety rules built in

- **Read-only.** `nerdgraph.assert_read_only()` refuses any GraphQL document containing `mutation`
  or `subscription` before it is sent. REST calls are GET only. A test checks every shipped query.
- **Secrets masked at collection.** Webhook URLs keep scheme and host only; tokens, keys, passwords,
  auth blocks, and email addresses are replaced with `***` before anything is written to disk. A test
  scans every output file for planted secrets.
- **Internal only.** The report carries an internal-use banner. Publish to a restricted Confluence
  space or page, per Via Logic policy.
- **No third-party services.** Standard library only; the only network calls are to New Relic.

## Report format and Confluence

The report uses well-formed XHTML, inline styles, no `<style>` blocks, no scripts, and no external
assets, so it survives the strictest Confluence body handling. `report_fragment.html` is body content
only; `report.html` wraps the same content in a page. **Check what body format your existing
publishing mechanism accepts** and use the matching file. Tables are capped at `--max-rows`
(default 150); full data is in the CSV files, which you can attach.

## Who owns what (ownership rules)

Tags are the best signal but few exist yet, so ownership is decided by rules you control in the
`ownership/` folder: naming rules (`rules.json`), services by team (`services.csv`), account defaults
(`accounts.csv`), explicit overrides (`overrides.csv`), and a team registry (`teams.csv`) that the other
side's team list drops into. Each object gets an owner, a confidence, a status (`owned`, `shared`,
`conflict`, `unowned`), and the evidence behind it. Ownership then flows along the links: conditions inherit
from policies, and workflows, muting rules, channels, and destinations are inferred from what they connect
to. Anything used by more than one team is marked **shared** with the list of teams, and ties between teams
are marked **conflict** instead of being guessed. Details: `ownership/README.md`.

`relationships.csv` lists every link (policy contains condition, workflow routes policy, workflow notifies
channel, channel delivers via destination, muting rule mutes policy) with the owner at each end and a
`cross_team` flag. `ownership/by_team/<team>.csv` is each team's own list to confirm.

## Gap analysis

Each object is classified as `covered` (ID in Terraform state), `covered_low_confidence` (name in
tfvars or state only), `retire` (not covered and flagged disabled, unused, or empty),
`convertible` (a supported resource can express it), or `needs_capability` (nothing in your modules
can). **Edit `capabilities.json` first**: the defaults describe what the New Relic provider can do,
not what your modules express. The team on each row comes from the ownership stage.

## Known unknowns (confirm before trusting results)

Search `queries.py` and `rest_legacy.py` for `CONFIRM`. The collector falls back to leaner queries
when a field is rejected and records the tier it used (`Query tier` column in the report appendix;
0 is richest). Confirm these in the NerdGraph Explorer, then trim the tiers:

1. `actor { accounts { id name } }`, and the condition fields `enabled`, `runbookUrl`, `expiration`,
   `signal`, `terms`, plus the Baseline and Outlier condition type names.
2. Destination fields `type`, `active`, `scope`, `properties`; channel fields `type`, `product`,
   `destinationId`. Whether organization-level (cross-account) destinations appear per account.
3. Workflow `issuesFilter` and `lastRun`. The routing finding assumes policy filters use an
   attribute ending in `policyIds` (for example `labels.policyIds`).
4. The muting rules query name and fields (`alerts.mutingRules`), especially `condition.conditions[]`
   attribute names: the engine links a muting rule to policies or conditions only when an attribute name
   contains `policyId` or `conditionId`. Muting rules with other predicates (tags, entity names) are listed
   with their predicates but not linked.
5. `NrAiIssue` attribute `policyIds` used by `--with-activity`.
6. **REST v2 scope.** Confirm a User API key returns legacy conditions for non-primary accounts. If
   not, run `collect` once per account with that account's key. Also confirm the infrastructure
   conditions endpoint before using `--include-infra`.
7. REST v2 legacy conditions endpoints are excluded from New Relic's July 31, 2027 retirement, but
   the notice promises more guidance. Recheck before relying on them long term.

Not collected yet: compound conditions, legacy notification channels (REST `alerts_channels`, retiring
July 31, 2027), service levels, and entity tags. The tag rule in `rules.json` is in place but dormant until
tags are collected; when they are, tags (weight 80) automatically outrank naming rules (60).

## Layout

```
nr_discovery/
  nerdgraph.py   client, read-only guard, tiered pagination
  queries.py     GraphQL tiers per object (CONFIRM markers)
  rest_legacy.py REST v2 legacy conditions (GET only)
  masking.py     secret masking
  collect.py     per-account collection and status rows
  terraform.py   state and tfvars readers
  normalize.py   flat entities (owner fields start blank)
  ownership.py   rules engine: signals, weights, conflicts, shared use, propagation
  relationships.py  the links between objects
  findings.py    hygiene and routing rules
  gap.py         coverage classes, team and type summaries, backlog
  report.py      static XHTML report
  cli.py         stage commands
  init_cmd.py    one-time setup (python3 -m nr_discovery init)
tools/make_bootstrap.py   regenerates the one-file bootstrap.py from this folder
ownership/       YOUR rules: rules.json, teams.csv, services.csv, accounts.csv, overrides.csv (+ README)
tests/           offline tests and a fake API
harness/pipeline-snippet.yaml   sketch of the Harness stages (adapt, not validated)
examples/        sample report built from FAKE data
capabilities.json
```

Run the tests with `python3 -m unittest discover -s tests`.

## Suggested order of work

1. Confirm the `CONFIRM` fields on one account; save sample responses.
2. Run `collect` on all accounts; spot-check counts against the New Relic UI for three accounts.
3. Fill in `capabilities.json` from your Terraform modules; supply state and tfvars. Drop the team list into
   `ownership/teams.csv`, set your naming convention in `ownership/rules.json`, and add `services.csv` rows.
4. Work the **Ownership** section of the report: fix conflicts and unowned objects with rules, then send each
   team its `ownership/by_team/<team>.csv` to confirm. Repeat until quiet.
5. Check the report in Confluence with your publishing mechanism; set internal-only permissions.
6. Wire the stages into the Harness pipeline (see the sketch), add a schedule, failure notification,
   and artifact retention.
