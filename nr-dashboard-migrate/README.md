# nr-cwms-migration

Find every New Relic dashboard, alert and rule that still depends on **AWS API polling** and move it to
**CloudWatch Metric Streams** (the Kinesis Firehose push integration). This includes the ones defined in Terraform.

Plain Python 3.8+ with the standard library only: no `pip install`, nothing to approve. Every step is
read-only except `apply-dashboards --execute`.

---

## What New Relic says (and why it shapes this tool)

| Fact (from New Relic docs) | What it means for us |
|---|---|
| Dashboards built on polling events (`ComputeSample`, `provider.*` …) **keep working** after migration through a query "shim". | Dashboards are **not** an emergency. Migrate them at leisure (P3). |
| Alert conditions on polling events keep working, but New Relic **recommends moving them to the dimensional `Metric` format**. | NRQL alert conditions are **P1**. |
| With polling *and* streams on, **`sum`/`count` (and `.Sum` attributes) double-count**. Stream data carries `collector.name = 'cloudwatch-metric-streams'`. | Any sum/count query is **P2** until it filters on `collector.name`. |
| Polling tags are `label.*`; Metric Streams tags are `tags.*`. | Rewriter renames them. |
| CloudTrail, Health, Trusted Advisor and X-Ray **can't** move to Metric Streams. | Flagged `KEEP`: don't disable those polling integrations. |
| Global metrics such as Billing only come from **us-east-1**. | You need a stream in us-east-1. |
| Stream metrics are named `aws.<namespace>.<Metric>` (e.g. `aws.ec2.CPUUtilization`) and stored as `summary` metrics. Some have `.by<Dimension>` suffixes (`aws.lambda.Duration.byFunction`). Percentiles need extra statistics configured on the AWS stream. | Drives the mapping table in `config/mappings.json`. |
| The entity list may show duplicates for up to 24 h after migration. | Expect it at cut-over. |

New Relic's own migration path is **Infrastructure > AWS > "Migrate to CloudWatch Metric stream"** (CloudFormation template), or
re-adding the account and then disabling polling integrations. They don't ship a tool that rewrites your dashboards and alerts,
so this repo covers that part.

Two things this tool treats as P1 even though the shim exists:
- **legacy Infrastructure alert conditions** (`integration_provider = Ec2Instance` etc.), and
- **events-to-metrics rules** on polling event types.

Both are evaluated on the ingested polling events, so assume they stop when polling is turned off.

---

## Pipeline

```
discover ──► out/inventory.json + out/raw/ (full JSON backup of every dashboard/condition)
scan-tf  ──► out/tf_findings.csv, out/tf_resources.json     (your Terraform repos, read-only)
plan     ──► out/plan.csv, out/plan.json, out/REPORT.md     (classify + correlate + suggested NRQL)
validate ──► out/validation.csv                             (old vs new numbers, during overlap)
apply-dashboards ──► dry run, or --execute to create "<name> [CWMS]" copies (or --mode in-place)
```

## Quick start

```bash
cp .env.example .env              # put a User key (NRAK-...) in it; set NEW_RELIC_REGION=US|EU
python3 -m nrmig check "SELECT average(provider.cpuUtilization.Average) FROM ComputeSample WHERE provider = 'Ec2Instance'"
                                  # ^ offline: shows what the analyser/rewriter does with one query
python3 -m nrmig discover         # all accounts the key can see (or set NEW_RELIC_ACCOUNT_IDS)
python3 -m nrmig scan-tf ~/src/repos      # one or more repo folders, or a folder full of clones
python3 -m nrmig plan             # then open out/REPORT.md and out/plan.csv (Excel is fine)
python3 -m nrmig validate         # compares old vs suggested queries over the last 3 hours
python3 -m nrmig apply-dashboards # DRY RUN: prints every old -> new query
python3 -m nrmig apply-dashboards --execute     # creates "[CWMS]" copies of non-Terraform dashboards
python3 -m unittest discover -s tests           # 29 offline tests
```

`python3 -m nrmig all ~/src/repos` runs discover + scan-tf + plan in one go. The `Makefile` has shortcuts (`make test`, `make all REPOS=../repos`, `make bootstrap`).

**Key permissions:** discover/plan/validate need read access to dashboards, alerts and NRQL in each account.
`apply-dashboards --execute` needs dashboard create/edit.

## Reading the plan

**source**: `POLLING` (polling event types), `STREAMS` (already `FROM Metric … aws.*`), `MIXED`, `KEEP_POLLING`.

**status** (the suggested rewrite):

| status | meaning |
|---|---|
| `AUTO` | Every piece mapped with a verified mapping row. Spot-check it, then apply. |
| `REVIEW` | Rewrite produced, but something was assumed: an unverified mapping, a provider inferred from the event type, `latest()` approximated, or an attribute like `entityName` that may not exist on Metric data. |
| `MANUAL` | Couldn't rewrite safely: unmapped attribute, several providers in one query, provider filter inside `OR`/`filter()`, JOIN, etc. Notes say why. |
| `KEEP` | Service not supported by Metric Streams. Leave it. |
| `OK` | Already Metric Streams and safe. |

**priority**: `P1` alerts, infra conditions, E2M rules · `P2` double-count risk · `P3` dashboards on polling · `P4` keep-on-polling (info).

**issues** codes: `POLLING_EVENT_TYPE`, `POLLING_ATTR`, `LABEL_TAG_PREFIX`, `DUP_RISK_SUM_COUNT`, `PERCENTILE_NEEDS_STAT_CONFIG`,
`DASHBOARD_VARIABLES`, `LEGACY_INFRA_CONDITION`, `TF_INTERPOLATION`, `UNKNOWN_PROVIDER`, `JOIN`, `SUBQUERY`.

What a rewrite does: `FROM ComputeSample` → `FROM Metric`; `average(provider.cpuUtilization.Average)` → `average(aws.ec2.CPUUtilization)`
(`Maximum`→`max`, `Minimum`→`min`, `Sum`→`sum`, `SampleCount`→`count`); drops `provider = 'Ec2Instance'`; renames `label.`→`tags.`;
adds `collector.name = 'cloudwatch-metric-streams'` so nothing double-counts during overlap (turn off in `config/signatures.json`).
Dashboard `{{variables}}` are preserved.

---

## Terraform: careful mode

Some dashboards and alerts are owned by Terraform. **If you edit those through the API, the next `terraform apply`
silently puts the old query back.** So:

- `scan-tf` only reads files. It never runs terraform and never touches state.
- It finds: `newrelic_one_dashboard`, `newrelic_one_dashboard_json` (and follows `json = file(...)` into the JSON),
  `newrelic_one_dashboard_raw`, `newrelic_nrql_alert_condition`, `newrelic_infra_alert_condition`,
  `newrelic_events_to_metrics_rule`, `newrelic_service_level`, `newrelic_nrql_drop_rule`, plus the integration plumbing
  (`newrelic_cloud_aws_link_account` with `metric_collection_mode`, `newrelic_cloud_aws_integrations`,
  `aws_cloudwatch_metric_stream`, `aws_kinesis_firehose_delivery_stream`). It reads NRQL from inline strings, heredocs, JSON dashboard
  exports, `.tftpl` templates and YAML `query:` keys.
- `plan` matches live assets to Terraform by **name**: `tf_managed = yes` for an exact match, and `maybe` when the TF name is
  interpolated (`"${var.env} - EC2"` becomes the regex `^.+ - EC2$`). Treat `maybe` as yes until proven otherwise.
- `apply-dashboards` **skips** anything matched to Terraform (override with `--allow-terraform-managed` only if you really mean it).
- `tf_findings.csv` gives `file:line` plus a suggested query, so the fix is a normal PR. After merging, `terraform plan`
  should show only query diffs.
- At cut-over, `newrelic_cloud_aws_integrations` blocks (e.g. `ec2 {}`, `sqs {}`) are how polling is turned off. Keep `health`,
  `cloudtrail`, `trusted_advisor` and `x_ray`. Before changing `metric_collection_mode` on an existing `newrelic_cloud_aws_link_account`,
  read the `terraform plan` closely. If it wants to **replace** the linked account, stop and plan that change on its own.

Finding the repos (GitHub CLI):

```bash
scripts/find_nr_terraform_repos.sh <your-org> ../repos   # code-search for NR resources, clone/pull into ../repos
python3 -m nrmig all ../repos
```

---

## Suggested rollout

1. **Inventory and backup.** `discover` saves every dashboard and condition as JSON under `out/raw/`. Keep a copy.
2. **Run both integrations in parallel** (you're here). Fix **P2** first: add the `collector.name` filter to sum/count queries.
3. **P1:** rewrite NRQL alert conditions; recreate legacy infra conditions as NRQL conditions (the plan gives the starting query);
   repoint E2M rules. Re-tune alert signal aggregation window/delay for stream latency. Terraform ones go through PRs.
4. **Validate** with `validate`. `NO_STREAM_DATA` usually means that namespace isn't in the metric stream's include filter.
5. **Dashboards:** `apply-dashboards --execute` creates `[CWMS]` copies. Compare them side by side, then retire the originals (or use `--mode in-place`).
6. **Cut over:** disable polling integrations except CloudTrail, Health, Trusted Advisor and X-Ray. Expect duplicate entities for up to 24 h.
7. **Prove it:** re-run `discover` + `plan`. The only POLLING rows left should be `KEEP`.

## Extending it (you'll need to)

- **Mappings:** a `MANUAL` row saying `No mapping for: provider.xyz (SqsQueue)` means you add a row to `config/mappings.json` from New Relic's
  mapping table (*Work with AWS metrics data* page). Rows marked `verified: false` are educated guesses: confirm them, then flip the flag.
- **Providers / event types:** `config/signatures.json`.
- Handy NRQL while you do that:

```sql
-- which polling types/providers are actually in use
SELECT count(*) FROM ComputeSample, DatastoreSample, LoadBalancerSample, QueueSample, ServerlessSample, BlockDeviceSample
  FACET eventType(), provider SINCE 1 day ago LIMIT MAX
-- which stream metrics exist
FROM Metric SELECT uniques(metricName) WHERE collector.name = 'cloudwatch-metric-streams' SINCE 1 day ago LIMIT MAX
-- which attributes a stream metric carries (use this to replace entityName / provider.* facets)
SELECT keyset() FROM Metric WHERE metricName = 'aws.ec2.CPUUtilization' SINCE 1 hour ago
```

## Known limits

- The NRQL handling is a clause scanner plus regexes, not a full parser. It errs toward `MANUAL`.
- Not covered yet: service level indicators, synthetics, notebooks/saved queries, NRQL drop rules (scan-tf flags the Terraform kinds), Lookout.
- `--mode in-place` re-sends the whole dashboard. Widget fields that discovery doesn't read (e.g. widget descriptions) may be reset,
  which is why `clone` is the default. Cloned widgets that link to other pages still point at the original dashboard's pages.
- `validate` skips queries containing `{{variables}}` and compares totals only. It's a sanity check, not proof.
- Terraform matching is by name. A dashboard renamed in the UI after Terraform created it won't match.
- If your NerdGraph schema rejects a field, discovery retries with a minimal field set and says so.

---

## Recreate this folder anywhere (bootstrap)

`dist/bootstrap.sh` is one self-contained script that recreates this entire project (every file, with content), verifies each
file's SHA-256, and opens it in VS Code. `dist/scaffold.sh` makes only the folders and empty files.

```bash
bash bootstrap.sh                 # creates ./nr-cwms-migration and opens VS Code
bash bootstrap.sh ~/work/nrmig    # or a path of your choice; FORCE=1 to write into a non-empty folder
make bootstrap                    # regenerate both scripts after you change files here
```

Pasting the script straight into a terminal also works, but for big pastes (VDI/RDP clipboards) the most reliable path is
to paste it into a new file in VS Code, save it as `bootstrap.sh`, and run it. The checksum step tells you if anything got truncated.
`tools/make_bootstrap.py` is generic: point it at any folder.

## Layout

```
config/signatures.json     polling event types, AWS providers -> namespaces, keep-on-polling list
config/mappings.json       provider.* attribute -> Metric Streams metric (verified flags)
nrmig/nerdgraph.py         GraphQL + Infrastructure REST client (retries, pagination)
nrmig/discover.py          dashboards, NRQL conditions, legacy infra conditions, E2M rules
nrmig/nrql.py              clause scanner, analyse(), rewrite()
nrmig/tfscan.py            Terraform / JSON / YAML scanner
nrmig/plan.py              classify + Terraform correlation + priorities + REPORT.md
nrmig/validate.py          old vs new side by side
nrmig/apply.py             dashboard clone / in-place update (dry run default)
nrmig/cli.py               python -m nrmig ...
scripts/find_nr_terraform_repos.sh
tools/make_bootstrap.py    folder -> paste-able bootstrap.sh / scaffold.sh
tests/                     offline tests + sample Terraform repo
```

## References (New Relic docs)

- Migrate from API polling to CloudWatch Metric Streams: docs.newrelic.com/docs/infrastructure/amazon-integrations/aws-integration-for-metrics/migrate-from-api-polling-to-cwms
- Work with AWS metrics data (naming, mapping table): docs.newrelic.com/docs/infrastructure/amazon-integrations/manage-aws-data/work-with-aws-metrics-data
- AWS Metric Streams integration (duplication, `collector.name`): docs.newrelic.com/docs/infrastructure/amazon-integrations/connect/aws-metric-stream
- NerdGraph dashboards API: docs.newrelic.com/docs/apis/nerdgraph/examples/nerdgraph-dashboards
