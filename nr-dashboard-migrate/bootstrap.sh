#!/usr/bin/env bash
# nr-cwms-migration bootstrap, generated 2026-12-08 (28 files).
# Most reliable: save this as bootstrap.sh, then run:  bash bootstrap.sh [target-dir]
# Or paste the whole thing into a bash/zsh terminal. It creates ./nr-cwms-migration and opens VS Code.
# Re-run into an existing non-empty folder with:  FORCE=1 bash bootstrap.sh
bash -s -- "${1:-nr-cwms-migration}" <<'__BOOTSTRAP_0C8A5CD7__'
set -euo pipefail
ROOT="$1"
if [ -d "$ROOT" ] && [ -n "$(ls -A "$ROOT" 2>/dev/null)" ] && [ "${FORCE:-0}" != "1" ]; then
  echo "Refusing to write into non-empty $ROOT (use FORCE=1 to overwrite)." >&2; exit 1
fi
mkdir -p "$ROOT" && cd "$ROOT"
mkdir -p config nrmig scripts tests tools tests/fixtures tests/fixtures/terraform tests/fixtures/terraform/dashboards
cat > .env.example <<'__NRFILE_001__'
# Copy to .env (git-ignored) and fill in. Real environment variables override this file.
# User API key (starts with NRAK-) with access to every account you want scanned. Read-only is
# enough for discover / plan / validate; apply-dashboards needs dashboard write access.
# Never commit the real value: .env is git-ignored, this example file is not.
NEW_RELIC_API_KEY=
# US or EU
NEW_RELIC_REGION=US
# Optional comma list. Empty = every account the key can see.
NEW_RELIC_ACCOUNT_IDS=
# Optional, default ./out
# NRMIG_OUT_DIR=./out
__NRFILE_001__
cat > .gitattributes <<'__NRFILE_002__'
# Keep shell scripts LF on Windows too: CRLF breaks bash heredocs and the checksum step.
*.sh text eol=lf
*.py text eol=lf
__NRFILE_002__
cat > .gitignore <<'__NRFILE_003__'
.env
out/
__pycache__/
*.pyc
.venv/
.DS_Store
__NRFILE_003__
cat > Makefile <<'__NRFILE_004__'
# Shortcuts. Everything is also available as: python3 -m nrmig <command> --help
PY ?= python3
REPOS ?= ../repos

.PHONY: test discover scan plan all validate apply-dry bootstrap

test:
	$(PY) -m unittest discover -s tests -v

discover:
	$(PY) -m nrmig discover

scan:
	$(PY) -m nrmig scan-tf $(REPOS)

plan:
	$(PY) -m nrmig plan

all:
	$(PY) -m nrmig all $(REPOS)

validate:
	$(PY) -m nrmig validate

apply-dry:
	$(PY) -m nrmig apply-dashboards

# Regenerate the paste-able bootstrap scripts from this folder.
bootstrap:
	$(PY) tools/make_bootstrap.py . --name nr-cwms-migration --out dist/bootstrap.sh --skeleton dist/scaffold.sh
__NRFILE_004__
cat > README.md <<'__NRFILE_005__'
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
__NRFILE_005__
cat > config/mappings.json <<'__NRFILE_006__'
{
  "_about": "Polling provider.* attribute -> Metric Streams metric name. 'verified: true' rows come from New Relic's mapping table (docs: Infrastructure > Amazon integrations > Work with AWS metrics data). Rewrites that use a verified:false row are marked REVIEW. Add rows from that table as you hit MANUAL items: nrmig prints the missing attribute names.",

  "metrics": [
    {"provider": "Ec2Instance", "polling_attr": "cpuUtilization",    "stream_metric": "aws.ec2.CPUUtilization",    "verified": true},
    {"provider": "Ec2Instance", "polling_attr": "networkInBytes",    "stream_metric": "aws.ec2.NetworkIn",         "verified": true},
    {"provider": "Ec2Instance", "polling_attr": "networkOutBytes",   "stream_metric": "aws.ec2.NetworkOut",        "verified": true},
    {"provider": "Ec2Instance", "polling_attr": "statusCheckFailed", "stream_metric": "aws.ec2.StatusCheckFailed", "verified": true},
    {"provider": "Ec2Instance", "polling_attr": "diskReadBytes",     "stream_metric": "aws.ec2.DiskReadBytes",     "verified": true},

    {"provider": "RdsDbInstance", "polling_attr": "cpuUtilization",        "stream_metric": "aws.rds.CPUUtilization",      "verified": true},
    {"provider": "RdsDbInstance", "polling_attr": "databaseConnections",   "stream_metric": "aws.rds.DatabaseConnections", "verified": true},
    {"provider": "RdsDbInstance", "polling_attr": "freeStorageSpaceBytes", "stream_metric": "aws.rds.FreeStorageSpace",    "verified": true},
    {"provider": "RdsDbInstance", "polling_attr": "readLatency",           "stream_metric": "aws.rds.ReadLatency",         "verified": true},

    {"provider": "LambdaFunction", "polling_attr": "invocations", "stream_metric": "aws.lambda.Invocations.byFunction", "verified": true},
    {"provider": "LambdaFunction", "polling_attr": "errors",      "stream_metric": "aws.lambda.Errors.byFunction",      "verified": true},
    {"provider": "LambdaFunction", "polling_attr": "duration",    "stream_metric": "aws.lambda.Duration.byFunction",    "verified": true},
    {"provider": "LambdaFunction", "polling_attr": "throttles",   "stream_metric": "aws.lambda.Throttles.byFunction",   "verified": true},

    {"provider": "ElastiCacheRedisNode", "polling_attr": "cpuUtilization",  "stream_metric": "aws.elasticache.CPUUtilization.byRedisNode",  "verified": true},
    {"provider": "ElastiCacheRedisNode", "polling_attr": "currConnections", "stream_metric": "aws.elasticache.CurrConnections.byRedisNode", "verified": true},
    {"provider": "ElastiCacheRedisNode", "polling_attr": "freeableMemory",  "stream_metric": "aws.elasticache.FreeableMemory.byRedisNode",  "verified": true},

    {"provider": "Elb", "polling_attr": "healthyHostCount",   "stream_metric": "aws.elb.HealthyHostCount",   "verified": true},
    {"provider": "Elb", "polling_attr": "unhealthyHostCount", "stream_metric": "aws.elb.UnhealthyHostCount", "verified": true},

    {"provider": "Alb", "polling_attr": "requestCount", "stream_metric": "aws.applicationelb.RequestCount.byAlb", "verified": true},

    {"provider": "EbsVolume", "polling_attr": "volumeQueueLength", "stream_metric": "aws.ebs.VolumeQueueLength", "verified": true},
    {"provider": "EbsVolume", "polling_attr": "volumeReadBytes",   "stream_metric": "aws.ebs.VolumeReadBytes",   "verified": true},

    {"provider": "SqsQueue", "polling_attr": "approximateNumberOfMessagesVisible", "stream_metric": "aws.sqs.ApproximateNumberOfMessagesVisible", "verified": false},
    {"provider": "SqsQueue", "polling_attr": "approximateAgeOfOldestMessage",      "stream_metric": "aws.sqs.ApproximateAgeOfOldestMessage",      "verified": false},
    {"provider": "SqsQueue", "polling_attr": "numberOfMessagesSent",               "stream_metric": "aws.sqs.NumberOfMessagesSent",               "verified": false},

    {"provider": "DynamoDbTable", "polling_attr": "consumedReadCapacityUnits", "stream_metric": "aws.dynamodb.ConsumedReadCapacityUnits", "verified": false},
    {"provider": "DynamoDbTable", "polling_attr": "throttledRequests",         "stream_metric": "aws.dynamodb.ThrottledRequests",         "verified": false}
  ],

  "attributes": [
    {"polling": "label.",    "stream": "tags.",      "prefix": true,  "verified": true,  "note": "Polling prefixes AWS resource tags with label., Metric Streams with tags."},
    {"polling": "awsRegion", "stream": "aws.Region", "prefix": false, "verified": false},
    {"provider": "SqsQueue",    "polling": "provider.queueName",    "stream": "aws.sqs.QueueName",      "prefix": false, "verified": false},
    {"provider": "Ec2Instance", "polling": "provider.ec2InstanceId", "stream": "aws.ec2.InstanceId",    "prefix": false, "verified": false},
    {"provider": "LambdaFunction", "polling": "provider.functionName", "stream": "aws.lambda.FunctionName", "prefix": false, "verified": false}
  ]
}
__NRFILE_006__
cat > config/signatures.json <<'__NRFILE_007__'
{
  "_about": "How nrmig recognises AWS API-polling usage vs. CloudWatch Metric Streams usage in NRQL. Extend these lists as you discover more in your own data (run: SELECT uniques(provider) FROM ComputeSample, DatastoreSample, LoadBalancerSample, QueueSample, ServerlessSample SINCE 1 week ago).",

  "polling_event_types": {
    "ComputeSample": "EC2 (provider = 'Ec2Instance')",
    "BlockDeviceSample": "EBS (provider = 'EbsVolume')",
    "DatastoreSample": "RDS / DynamoDB / ElastiCache / S3 / Redshift / ...",
    "LoadBalancerSample": "ELB classic / ALB / NLB / target groups",
    "QueueSample": "SQS / Kinesis / ...",
    "ServerlessSample": "Lambda",
    "ApiGatewaySample": "API Gateway",
    "AutoScalingGroupSample": "Auto Scaling (verify name in your account)",
    "FinanceSample": "AWS Billing (stream it from us-east-1)"
  },

  "polling_event_type_regexes": [
    "^Aws[A-Za-z0-9]+Sample$"
  ],

  "keep_on_polling_regexes": {
    "_about": "Services New Relic says Metric Streams cannot replace: CloudTrail, Health, Trusted Advisor, X-Ray. Event-type names below are patterns; confirm them in your account.",
    "(?i)cloudtrail": "AWS CloudTrail",
    "(?i)awshealth": "AWS Health",
    "(?i)trustedadvisor": "AWS Trusted Advisor",
    "(?i)xray": "AWS X-Ray"
  },

  "default_provider_by_event_type": {
    "_about": "Used only when a query has no provider = '...' filter. Rewrites that rely on this are marked REVIEW, never AUTO.",
    "ComputeSample": "Ec2Instance",
    "BlockDeviceSample": "EbsVolume",
    "ServerlessSample": "LambdaFunction"
  },

  "aws_providers": {
    "_about": "provider attribute value -> CloudWatch namespace as it appears in Metric Streams (aws.<namespace>.<MetricName>). Seed list; add yours.",
    "Ec2Instance": "ec2",
    "EbsVolume": "ebs",
    "RdsDbInstance": "rds",
    "RdsDbCluster": "rds",
    "DynamoDbTable": "dynamodb",
    "DynamoDbRegion": "dynamodb",
    "DynamoDbGlobalSecondaryIndex": "dynamodb",
    "ElastiCacheRedisNode": "elasticache",
    "ElastiCacheRedisCluster": "elasticache",
    "ElastiCacheMemcachedNode": "elasticache",
    "ElastiCacheMemcachedCluster": "elasticache",
    "Elb": "elb",
    "Alb": "applicationelb",
    "AlbTargetGroup": "applicationelb",
    "Nlb": "networkelb",
    "NlbTargetGroup": "networkelb",
    "SqsQueue": "sqs",
    "SnsTopic": "sns",
    "LambdaFunction": "lambda",
    "LambdaFunctionAlias": "lambda",
    "LambdaRegion": "lambda",
    "ApiGatewayApi": "apigateway",
    "ApiGatewayStage": "apigateway",
    "ApiGatewayResourceWithMetrics": "apigateway",
    "KinesisStream": "kinesis",
    "KinesisStreamShard": "kinesis",
    "S3Bucket": "s3",
    "CloudFrontDistribution": "cloudfront",
    "AutoScalingGroup": "autoscaling",
    "EcsCluster": "ecs",
    "EcsService": "ecs",
    "EfsFileSystem": "efs",
    "ElasticsearchCluster": "es",
    "RedshiftCluster": "redshift"
  },

  "polling_only_attributes": [
    "entityName",
    "displayName",
    "providerAccountName",
    "providerAccountId",
    "providerExternalId",
    "awsAccountId",
    "awsAvailabilityZone"
  ],

  "collector_filter": "collector.name = 'cloudwatch-metric-streams'",
  "add_collector_filter_on_rewrite": true
}
__NRFILE_007__
cat > nrmig/__init__.py <<'__NRFILE_008__'
"""nrmig: discover and migrate New Relic assets from AWS API polling to CloudWatch Metric Streams."""

__version__ = "0.1.0"
__NRFILE_008__
cat > nrmig/__main__.py <<'__NRFILE_009__'
from nrmig.cli import main

if __name__ == "__main__":
    raise SystemExit(main())
__NRFILE_009__
cat > nrmig/apply.py <<'__NRFILE_010__'
"""Apply suggested rewrites to dashboards. Dry run unless --execute.

Default mode is `clone`: a new dashboard "<name> [CWMS]" is created from the backup with
the rewritten queries, so the original keeps working while you compare. `in-place`
updates the original via dashboardUpdate (page GUIDs and widget IDs are kept).

Terraform-managed dashboards are skipped: change those in the repo, or the next
`terraform apply` silently reverts your API edit.
"""
from __future__ import annotations

import copy
import json
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional

from nrmig.config import Settings
from nrmig.nerdgraph import NerdGraph

CREATE = """mutation($accountId: Int!, $dashboard: DashboardInput!) {
  dashboardCreate(accountId: $accountId, dashboard: $dashboard) {
    entityResult { guid name } errors { type description } } }"""
UPDATE = """mutation($guid: EntityGuid!, $dashboard: DashboardInput!) {
  dashboardUpdate(guid: $guid, dashboard: $dashboard) {
    entityResult { guid name } errors { type description } } }"""


def _drop_none(d: Dict[str, Any]) -> Dict[str, Any]:
    return {k: v for k, v in d.items() if v is not None}


def to_dashboard_input(d: Dict[str, Any], keep_ids: bool) -> Dict[str, Any]:
    pages = []
    for p in d.get("pages") or []:
        widgets = []
        for w in p.get("widgets") or []:
            linked = [e["guid"] for e in (w.get("linkedEntities") or []) if e and e.get("guid")]
            wi = {"title": w.get("title") or "", "visualization": {"id": (w.get("visualization") or {}).get("id")},
                  "layout": w.get("layout"), "rawConfiguration": w.get("rawConfiguration") or {},
                  "linkedEntityGuids": linked or None, "id": w.get("id") if keep_ids else None}
            widgets.append(_drop_none(wi))
        pages.append(_drop_none({"guid": p.get("guid") if keep_ids else None, "name": p["name"],
                                 "description": p.get("description"), "widgets": widgets}))
    variables = []
    for v in d.get("variables") or []:
        variables.append({k: v[k] for k in ("name", "title", "type", "isMultiSelection", "replacementStrategy",
                                             "items", "defaultValues", "nrqlQuery", "options") if v.get(k) is not None})
    return _drop_none({"name": d["name"], "description": d.get("description"),
                       "permissions": d.get("permissions"), "pages": pages, "variables": variables})


def _replace_queries(node: Any, mapping: Dict[str, str]) -> int:
    """Swap exact query strings inside a rawConfiguration. Returns count replaced."""
    n = 0
    if isinstance(node, dict):
        q = node.get("query")
        if isinstance(q, str) and q in mapping:
            node["query"] = mapping[q]
            n += 1
        for k, v in node.items():
            if k != "query":
                n += _replace_queries(v, mapping)
    elif isinstance(node, list):
        for v in node:
            n += _replace_queries(v, mapping)
    return n


def apply_dashboards(settings: Settings, statuses: Iterable[str] = ("AUTO",), guids: Optional[List[str]] = None,
                     mode: str = "clone", execute: bool = False, allow_tf: bool = False,
                     suffix: str = " [CWMS]") -> None:
    out = settings.out_dir
    plan = json.loads((out / "plan.json").read_text(encoding="utf-8"))
    statuses = set(statuses)
    rows = [r for r in plan if r["asset_type"] in ("dashboard", "dashboard_variable")
            and r["status"] in statuses and r.get("suggested_query")]
    if guids:
        rows = [r for r in rows if r["asset_id"] in set(guids)]
    groups: Dict[str, List[Dict[str, Any]]] = defaultdict(list)
    for r in rows:
        groups[r["asset_id"]].append(r)
    if not groups:
        print(f"No dashboard rows with status {sorted(statuses)} to apply.")
        return

    ng = NerdGraph(settings.require_key(), settings.graphql_url, settings.infra_url) if execute else None
    log_path = out / "apply_log.jsonl"
    print(f"{'EXECUTING' if execute else 'DRY RUN'} | mode={mode} | dashboards={len(groups)}\n")
    for guid, rs in groups.items():
        name = rs[0]["asset_name"]
        if any(r["tf_managed"] for r in rs) and not allow_tf:
            print(f"SKIP  {name}  (Terraform-managed: {rs[0]['tf_location']})")
            continue
        backup = out / "raw" / "dashboards" / f"{guid}.json"
        if not backup.exists():
            print(f"SKIP  {name}  (no backup at {backup}; re-run discover)")
            continue
        original = json.loads(backup.read_text(encoding="utf-8"))
        dash = copy.deepcopy(original)
        by_widget: Dict[str, Dict[str, str]] = defaultdict(dict)
        for r in rs:
            by_widget[str(r["widget_id"])][r["query"]] = r["suggested_query"]
        changed = 0
        for page in dash.get("pages") or []:
            for w in page.get("widgets") or []:
                if str(w.get("id")) in by_widget:
                    changed += _replace_queries(w.get("rawConfiguration") or {}, by_widget[str(w.get("id"))])
        for var in dash.get("variables") or []:
            key = f"var:{var.get('name')}"
            nq = var.get("nrqlQuery") or {}
            if key in by_widget and nq.get("query") in by_widget[key]:
                nq["query"] = by_widget[key][nq["query"]]
                changed += 1
        if not changed:
            print(f"SKIP  {name}  (queries changed since discovery; re-run discover + plan)")
            continue

        print(f"{'CLONE ' if mode == 'clone' else 'UPDATE'} {name}  ({changed} queries)")
        for r in rs:
            print(f"   - {r['location']}\n       old: {r['query']}\n       new: {r['suggested_query']}")
        if not execute:
            continue
        payload = to_dashboard_input(dash, keep_ids=(mode == "in-place"))
        if mode == "clone":
            payload["name"] = f"{original['name']}{suffix}"
            data = ng.query(CREATE, {"accountId": original["accountId"], "dashboard": payload})
            result = data["dashboardCreate"]
        else:
            data = ng.query(UPDATE, {"guid": guid, "dashboard": payload})
            result = data["dashboardUpdate"]
        errs = result.get("errors") or []
        print(f"   => {'ERROR ' + json.dumps(errs) if errs else 'ok ' + json.dumps(result.get('entityResult'))}")
        with log_path.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps({"at": datetime.now(timezone.utc).isoformat(), "mode": mode, "source_guid": guid,
                                 "name": name, "changed": changed, "result": result}) + "\n")
    if not execute:
        print("\nDry run only. Re-run with --execute to apply.")
__NRFILE_010__
cat > nrmig/cli.py <<'__NRFILE_011__'
"""Command line: python -m nrmig <command> --help"""
from __future__ import annotations

import argparse
from typing import List, Optional

from nrmig.config import load_settings


def _csv(s: str) -> List[str]:
    return [x.strip() for x in s.split(",") if x.strip()]


def main(argv: Optional[List[str]] = None) -> int:
    p = argparse.ArgumentParser(prog="nrmig", description="New Relic AWS polling -> CloudWatch Metric Streams migration helper")
    p.add_argument("--out", help="output directory (default ./out)")
    sub = p.add_subparsers(dest="cmd", required=True)

    d = sub.add_parser("discover", help="pull dashboards, alert conditions, infra conditions, E2M rules (read-only)")
    d.add_argument("--only", type=_csv, default=["dashboards", "nrql", "infra", "e2m"],
                   help="comma list: dashboards,nrql,infra,e2m")
    d.add_argument("-v", "--verbose", action="store_true")

    t = sub.add_parser("scan-tf", help="scan Terraform/IaC repos for New Relic resources and polling NRQL (read-only)")
    t.add_argument("paths", nargs="+", help="repo folders (or a folder holding many clones)")

    sub.add_parser("plan", help="classify, correlate with Terraform, suggest rewrites -> plan.csv + REPORT.md")

    c = sub.add_parser("check", help="analyse and rewrite one NRQL query (offline)")
    c.add_argument("nrql")

    v = sub.add_parser("validate", help="run old vs suggested queries side by side (read-only)")
    v.add_argument("--status", type=_csv, default=["AUTO", "REVIEW"])
    v.add_argument("--limit", type=int, default=50)
    v.add_argument("--since", default="3 hours ago", help="time window to compare, or '' to keep each query's own")
    v.add_argument("--tolerance", type=float, default=0.10)

    a = sub.add_parser("apply-dashboards", help="apply rewrites to dashboards (dry run unless --execute)")
    a.add_argument("--status", type=_csv, default=["AUTO"], help="plan statuses to apply (default AUTO)")
    a.add_argument("--guid", action="append", help="limit to these dashboard GUIDs (repeatable)")
    a.add_argument("--mode", choices=["clone", "in-place"], default="clone")
    a.add_argument("--suffix", default=" [CWMS]", help="name suffix for clones")
    a.add_argument("--allow-terraform-managed", action="store_true",
                   help="also touch dashboards matched to Terraform (they will drift)")
    a.add_argument("--execute", action="store_true", help="actually call the API")

    al = sub.add_parser("all", help="discover + scan-tf (if paths given) + plan")
    al.add_argument("paths", nargs="*")

    args = p.parse_args(argv)
    settings = load_settings(args.out)
    settings.out_dir.mkdir(parents=True, exist_ok=True)

    if args.cmd == "check":
        from nrmig.nrql import analyze, rewrite
        an, rw = analyze(args.nrql), rewrite(args.nrql)
        print(f"source : {an.source}\nevents : {an.event_types}\nprovider: {an.providers}\nissues : {an.issues}")
        print(f"status : {rw.status}\nnew    : {rw.new_query}")
        for n in rw.notes:
            print(f"note   : {n}")
        return 0
    if args.cmd in ("discover", "all"):
        from nrmig.discover import run_discovery, ALL_KINDS
        run_discovery(settings, getattr(args, "only", ALL_KINDS), verbose=getattr(args, "verbose", False))
    if args.cmd == "scan-tf" or (args.cmd == "all" and args.paths):
        from nrmig.tfscan import scan, write_outputs
        resources, findings, stats = scan(args.paths)
        write_outputs(settings.out_dir, resources, findings, stats)
    if args.cmd in ("plan", "all"):
        from nrmig.plan import build_plan
        build_plan(settings.out_dir)
    if args.cmd == "validate":
        from nrmig.validate import validate
        validate(settings, args.status, args.limit, args.since or None, args.tolerance)
    if args.cmd == "apply-dashboards":
        from nrmig.apply import apply_dashboards
        apply_dashboards(settings, args.status, args.guid, args.mode, args.execute,
                         args.allow_terraform_managed, args.suffix)
    return 0
__NRFILE_011__
cat > nrmig/config.py <<'__NRFILE_012__'
"""Settings: environment variables (optionally from a local .env) plus the JSON files in config/."""
from __future__ import annotations

import json
import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import List, Optional

PROJECT_ROOT = Path(__file__).resolve().parent.parent
CONFIG_DIR = PROJECT_ROOT / "config"

ENDPOINTS = {
    "US": {"graphql": "https://api.newrelic.com/graphql",
           "infra": "https://infra-api.newrelic.com/v2",
           "ui": "https://one.newrelic.com"},
    "EU": {"graphql": "https://api.eu.newrelic.com/graphql",
           "infra": "https://infra-api.eu.newrelic.com/v2",
           "ui": "https://one.eu.newrelic.com"},
}


def load_dotenv(path: Path) -> None:
    """Minimal .env loader (KEY=VALUE lines). Real environment variables win."""
    if not path.is_file():
        return
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        key = key.strip()
        if key.startswith("export "):
            key = key[len("export "):].strip()
        value = value.strip().strip('"').strip("'")
        os.environ.setdefault(key, value)


@dataclass
class Settings:
    api_key: Optional[str]
    region: str = "US"
    account_ids: List[int] = field(default_factory=list)
    out_dir: Path = PROJECT_ROOT / "out"

    @property
    def graphql_url(self) -> str:
        return ENDPOINTS[self.region]["graphql"]

    @property
    def infra_url(self) -> str:
        return ENDPOINTS[self.region]["infra"]

    @property
    def ui_url(self) -> str:
        return ENDPOINTS[self.region]["ui"]

    def require_key(self) -> str:
        if not self.api_key:
            raise SystemExit("NEW_RELIC_API_KEY is not set (use a User key, NRAK-...). See .env.example.")
        return self.api_key


def load_settings(out_dir: Optional[str] = None) -> Settings:
    load_dotenv(PROJECT_ROOT / ".env")
    region = os.environ.get("NEW_RELIC_REGION", "US").upper()
    if region not in ENDPOINTS:
        raise SystemExit(f"NEW_RELIC_REGION must be US or EU, got {region!r}")
    ids = [int(x) for x in os.environ.get("NEW_RELIC_ACCOUNT_IDS", "").replace(" ", "").split(",") if x]
    return Settings(
        api_key=os.environ.get("NEW_RELIC_API_KEY"),
        region=region,
        account_ids=ids,
        out_dir=Path(out_dir or os.environ.get("NRMIG_OUT_DIR") or PROJECT_ROOT / "out"),
    )


def load_json_config(name: str) -> dict:
    path = CONFIG_DIR / name
    with path.open(encoding="utf-8") as fh:
        return json.load(fh)
__NRFILE_012__
cat > nrmig/discover.py <<'__NRFILE_013__'
"""Pull every NRQL-bearing asset from New Relic and flatten it into query records.

Assets covered: dashboards (widgets + NRQL variables), NRQL alert conditions,
legacy Infrastructure alert conditions (the integration-provider kind that sits
directly on polling data), and events-to-metrics rules.

Everything raw is saved under out/raw/ first. That doubles as your backup.
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional

from nrmig.config import Settings
from nrmig.nerdgraph import NerdGraph, NerdGraphError

# ---------------------------------------------------------------------------
# GraphQL documents. A *_MIN fallback is used if your schema rejects a field.
# ---------------------------------------------------------------------------
DASH_LIST = """query($cursor: String) { actor { entitySearch(queryBuilder: {type: DASHBOARD}) {
  results(cursor: $cursor) { nextCursor entities { guid name accountId
    ... on DashboardEntityOutline { dashboardParentGuid } } } } } }"""
DASH_LIST_MIN = """query($cursor: String) { actor { entitySearch(queryBuilder: {type: DASHBOARD}) {
  results(cursor: $cursor) { nextCursor entities { guid name accountId } } } } }"""

_WIDGETS = """pages { guid name description
  widgets { id title visualization { id } layout { column row width height }
            linkedEntities { guid } rawConfiguration } }"""
DASH_DETAIL = """query($guids: [EntityGuid]!) { actor { entities(guids: $guids) {
  ... on DashboardEntity { guid name accountId description permissions createdAt updatedAt
    owner { email } tags { key values } %s
    variables { name title type isMultiSelection replacementStrategy
      items { title value } defaultValues { value { string } }
      nrqlQuery { accountIds query }
      options { excluded ignoreTimeRange showApplyAction hiddenOnVariablesBar } } } } } }""" % _WIDGETS
DASH_DETAIL_MIN = """query($guids: [EntityGuid]!) { actor { entities(guids: $guids) {
  ... on DashboardEntity { guid name accountId description permissions %s
    variables { name title type nrqlQuery { accountIds query } } } } } }""" % _WIDGETS

NRQL_CONDITIONS = """query($id: Int!, $cursor: String) { actor { account(id: $id) { alerts {
  nrqlConditionsSearch(cursor: $cursor) { nextCursor nrqlConditions {
    id name enabled policyId type description nrql { query }
    signal { aggregationWindow aggregationMethod aggregationDelay } } } } } } }"""
NRQL_CONDITIONS_MIN = """query($id: Int!, $cursor: String) { actor { account(id: $id) { alerts {
  nrqlConditionsSearch(cursor: $cursor) { nextCursor nrqlConditions {
    id name enabled policyId nrql { query } } } } } } }"""

POLICIES = """query($id: Int!, $cursor: String) { actor { account(id: $id) { alerts {
  policiesSearch(cursor: $cursor) { nextCursor policies { id name } } } } } }"""

E2M_RULES = """query($id: Int!) { actor { account(id: $id) { eventsToMetrics {
  allRules { rules { id name description enabled nrql } } } } } }"""


def _write(path: Path, data: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, indent=2, sort_keys=True), encoding="utf-8")


def _record(**kw) -> Dict[str, Any]:
    base = {"asset_type": "", "asset_id": "", "asset_name": "", "account_id": None,
            "container": "", "location": "", "page_guid": "", "widget_id": "",
            "query": "", "query_account_id": None, "link": "", "enabled": None, "extra": {}}
    base.update(kw)
    return base


def _with_fallback(ng: NerdGraph, full: str, minimal: str, label: str):
    """Return a callable that runs `full`, and switches to `minimal` for good on a schema error."""
    state = {"doc": full}

    def run(fn):
        try:
            return fn(state["doc"])
        except NerdGraphError as exc:
            schema_error = "Cannot query field" in str(exc) or "Unknown" in str(exc)
            if state["doc"] is minimal or not schema_error:
                raise
            print(f"  ! {label}: schema rejected a field ({exc}); retrying with minimal field set")
            state["doc"] = minimal
            return fn(minimal)
    return run


# ---------------------------------------------------------------------------
# Dashboards
# ---------------------------------------------------------------------------
def _iter_queries(node: Any, path: str = "") -> Iterable[Dict[str, Any]]:
    """Walk a widget rawConfiguration and yield every {query, accountId(s)} it holds."""
    if isinstance(node, dict):
        q = node.get("query")
        if isinstance(q, str) and q.strip():
            ids = node.get("accountIds") or ([node["accountId"]] if node.get("accountId") else [])
            yield {"query": q, "account_id": ids[0] if ids else None, "path": path}
        for key, val in node.items():
            if key != "query":
                yield from _iter_queries(val, f"{path}.{key}" if path else key)
    elif isinstance(node, list):
        for i, val in enumerate(node):
            yield from _iter_queries(val, f"{path}[{i}]")


def discover_dashboards(ng: NerdGraph, settings: Settings, raw_dir: Path) -> List[Dict[str, Any]]:
    run_list = _with_fallback(ng, DASH_LIST, DASH_LIST_MIN, "dashboard list")

    def fetch(doc):
        items = []
        for page in ng.paginate(doc, {}, ["actor", "entitySearch", "results"]):
            items.extend(page.get("entities") or [])
        return items
    outlines: List[Dict[str, Any]] = run_list(fetch)
    if settings.account_ids:
        outlines = [o for o in outlines if o.get("accountId") in settings.account_ids]
    top = [o for o in outlines if not o.get("dashboardParentGuid")]
    print(f"  dashboards: {len(top)} (of {len(outlines)} dashboard/page entities)")

    run_detail = _with_fallback(ng, DASH_DETAIL, DASH_DETAIL_MIN, "dashboard detail")
    details: List[Dict[str, Any]] = []
    guids = [o["guid"] for o in top]
    for i in range(0, len(guids), 25):
        batch = guids[i:i + 25]
        data = run_detail(lambda doc: ng.query(doc, {"guids": batch}))
        details.extend(e for e in (data.get("actor", {}).get("entities") or []) if e and e.get("pages") is not None)
        print(f"    fetched {min(i + 25, len(guids))}/{len(guids)}")

    # When dashboardParentGuid wasn't available, drop page-entities that belong to a parent.
    page_guids = {p["guid"] for d in details for p in d.get("pages") or []}
    details = [d for d in details if d["guid"] not in page_guids]

    records: List[Dict[str, Any]] = []
    for dash in details:
        _write(raw_dir / "dashboards" / f"{dash['guid']}.json", dash)
        link = f"{settings.ui_url}/redirect/entity/{dash['guid']}"
        common = dict(asset_type="dashboard", asset_id=dash["guid"], asset_name=dash["name"],
                      account_id=dash.get("accountId"), link=link,
                      extra={"owner": (dash.get("owner") or {}).get("email"),
                             "updatedAt": dash.get("updatedAt"), "permissions": dash.get("permissions")})
        for page in dash.get("pages") or []:
            for w in page.get("widgets") or []:
                for q in _iter_queries(w.get("rawConfiguration") or {}):
                    records.append(_record(**common, container=page["name"],
                                           location=f"{page['name']} / {w.get('title') or '(untitled)'}",
                                           page_guid=page["guid"], widget_id=str(w.get("id")),
                                           query=q["query"], query_account_id=q["account_id"] or dash.get("accountId")))
        for var in dash.get("variables") or []:
            nq = var.get("nrqlQuery") or {}
            if nq.get("query"):
                ids = nq.get("accountIds") or [dash.get("accountId")]
                records.append(_record(**{**common, "asset_type": "dashboard_variable"},
                                       container="variables", location=f"variable {var.get('name')}",
                                       widget_id=f"var:{var.get('name')}", query=nq["query"],
                                       query_account_id=ids[0]))
    return records


# ---------------------------------------------------------------------------
# Alerts
# ---------------------------------------------------------------------------
def discover_policies(ng: NerdGraph, account_id: int) -> Dict[str, str]:
    names: Dict[str, str] = {}
    for page in ng.paginate(POLICIES, {"id": account_id}, ["actor", "account", "alerts", "policiesSearch"]):
        for p in page.get("policies") or []:
            names[str(p["id"])] = p["name"]
    return names


def discover_nrql_conditions(ng: NerdGraph, account_id: int, policies: Dict[str, str],
                             raw_dir: Path) -> List[Dict[str, Any]]:
    run = _with_fallback(ng, NRQL_CONDITIONS, NRQL_CONDITIONS_MIN, "NRQL conditions")

    def fetch(doc):
        items = []
        for page in ng.paginate(doc, {"id": account_id}, ["actor", "account", "alerts", "nrqlConditionsSearch"]):
            items.extend(page.get("nrqlConditions") or [])
        return items
    conds = run(fetch)
    _write(raw_dir / "nrql_conditions" / f"{account_id}.json", conds)
    return [_record(asset_type="nrql_condition", asset_id=str(c["id"]), asset_name=c["name"],
                    account_id=account_id, container=policies.get(str(c.get("policyId")), str(c.get("policyId"))),
                    location=f"policy {c.get('policyId')}", query=(c.get("nrql") or {}).get("query", ""),
                    query_account_id=account_id, enabled=c.get("enabled"),
                    extra={"policyId": c.get("policyId"), "signal": c.get("signal"), "type": c.get("type")})
            for c in conds]


def discover_infra_conditions(ng: NerdGraph, account_id: int, policies: Dict[str, str],
                              raw_dir: Path) -> List[Dict[str, Any]]:
    """Legacy Infrastructure conditions (REST). The 'infra_metric' ones with an
    integration_provider evaluate polling samples directly: they must be recreated as NRQL conditions."""
    found: List[Dict[str, Any]] = []
    for policy_id, policy_name in policies.items():
        offset = 0
        while True:
            resp = ng.infra_get("/alerts/conditions", {"policy_id": policy_id, "limit": 50, "offset": offset})
            data = resp.get("data") or []
            found.extend({**c, "_policy_name": policy_name} for c in data)
            total = (resp.get("meta") or {}).get("total", len(data))
            offset += 50
            if not data or offset >= total:
                break
    _write(raw_dir / "infra_conditions" / f"{account_id}.json", found)
    records = []
    for c in found:
        event_type = c.get("event_type") or ""
        provider = c.get("integration_provider") or ""
        select = c.get("select_value") or ""
        query = ""
        if event_type and select:
            # Synthesised equivalent so the planner can propose a NRQL condition to replace it.
            query = f"SELECT average({select}) FROM {event_type}"
            preds = [f"provider = '{provider}'"] if provider else []
            if c.get("where_clause"):
                preds.append(f"({c['where_clause']})")
            if preds:
                query += " WHERE " + " AND ".join(preds)
        records.append(_record(asset_type="infra_condition", asset_id=str(c.get("id")), asset_name=c.get("name", ""),
                               account_id=account_id, container=c["_policy_name"],
                               location=f"policy {c.get('policy_id')} ({c.get('type')})", query=query,
                               query_account_id=account_id, enabled=c.get("enabled"),
                               extra={"type": c.get("type"), "integration_provider": provider,
                                      "comparison": c.get("comparison"),
                                      "critical_threshold": c.get("critical_threshold")}))
    return records


def discover_e2m(ng: NerdGraph, account_id: int, raw_dir: Path) -> List[Dict[str, Any]]:
    data = ng.query(E2M_RULES, {"id": account_id})
    rules = (((data.get("actor") or {}).get("account") or {}).get("eventsToMetrics") or {}).get("allRules", {}).get("rules") or []
    _write(raw_dir / "e2m_rules" / f"{account_id}.json", rules)
    return [_record(asset_type="e2m_rule", asset_id=str(r["id"]), asset_name=r["name"], account_id=account_id,
                    container="events-to-metrics", location="rule", query=r.get("nrql", ""),
                    query_account_id=account_id, enabled=r.get("enabled")) for r in rules]


# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------
ALL_KINDS = ("dashboards", "nrql", "infra", "e2m")


def run_discovery(settings: Settings, kinds: Iterable[str] = ALL_KINDS, verbose: bool = False) -> Path:
    ng = NerdGraph(settings.require_key(), settings.graphql_url, settings.infra_url, verbose=verbose)
    raw_dir = settings.out_dir / "raw"
    kinds = set(kinds)
    account_ids: List[int] = settings.account_ids or [a["id"] for a in ng.accounts()]
    print(f"Accounts in scope: {account_ids}")
    records: List[Dict[str, Any]] = []
    errors: List[str] = []

    if "dashboards" in kinds:
        print("Dashboards ...")
        records += discover_dashboards(ng, settings, raw_dir)

    for acct in account_ids:
        policies: Optional[Dict[str, str]] = None
        for kind, label in (("nrql", "NRQL alert conditions"), ("infra", "Infrastructure conditions"),
                            ("e2m", "Events-to-metrics rules")):
            if kind not in kinds:
                continue
            try:
                if kind in ("nrql", "infra") and policies is None:
                    policies = discover_policies(ng, acct)
                if kind == "nrql":
                    got = discover_nrql_conditions(ng, acct, policies or {}, raw_dir)
                elif kind == "infra":
                    got = discover_infra_conditions(ng, acct, policies or {}, raw_dir)
                else:
                    got = discover_e2m(ng, acct, raw_dir)
                records += got
                print(f"  account {acct}: {label}: {len(got)}")
            except NerdGraphError as exc:
                errors.append(f"account {acct} {label}: {exc}")
                print(f"  ! account {acct} {label}: {exc}")

    out = settings.out_dir / "inventory.json"
    _write(out, {"region": settings.region, "accounts": account_ids, "errors": errors, "records": records})
    print(f"Wrote {len(records)} query records to {out}")
    return out
__NRFILE_013__
cat > nrmig/nerdgraph.py <<'__NRFILE_014__'
"""Tiny NerdGraph (GraphQL) + Infrastructure REST client. Standard library only, so it runs anywhere Python 3.8+ does."""
from __future__ import annotations

import json
import time
import urllib.error
import urllib.parse
import urllib.request
from typing import Any, Dict, Iterator, List, Optional


class NerdGraphError(RuntimeError):
    pass


class NerdGraph:
    def __init__(self, api_key: str, graphql_url: str, infra_url: str,
                 timeout: int = 90, max_retries: int = 4, verbose: bool = False):
        self.api_key = api_key
        self.graphql_url = graphql_url
        self.infra_url = infra_url
        self.timeout = timeout
        self.max_retries = max_retries
        self.verbose = verbose

    # ---- low level -------------------------------------------------------
    def _request(self, url: str, body: Optional[bytes] = None, method: str = "POST") -> Any:
        headers = {"API-Key": self.api_key, "Content-Type": "application/json",
                   "User-Agent": "nrmig/0.1"}
        delay = 2.0
        for attempt in range(self.max_retries + 1):
            req = urllib.request.Request(url, data=body, headers=headers, method=method)
            try:
                with urllib.request.urlopen(req, timeout=self.timeout) as resp:
                    return json.loads(resp.read().decode("utf-8"))
            except urllib.error.HTTPError as exc:
                retryable = exc.code == 429 or exc.code >= 500
                detail = exc.read().decode("utf-8", "replace")[:500]
                if not retryable or attempt == self.max_retries:
                    raise NerdGraphError(f"HTTP {exc.code} from {url}: {detail}") from exc
            except urllib.error.URLError as exc:
                if attempt == self.max_retries:
                    raise NerdGraphError(f"Network error calling {url}: {exc}") from exc
            if self.verbose:
                print(f"  retrying in {delay:.0f}s ...")
            time.sleep(delay)
            delay *= 2
        raise NerdGraphError("unreachable")

    def query(self, gql: str, variables: Optional[Dict[str, Any]] = None,
              allow_partial: bool = False) -> Dict[str, Any]:
        payload = json.dumps({"query": gql, "variables": variables or {}}).encode("utf-8")
        result = self._request(self.graphql_url, payload)
        errors = result.get("errors")
        if errors and not (allow_partial and result.get("data")):
            msgs = "; ".join(e.get("message", str(e)) for e in errors)
            raise NerdGraphError(f"GraphQL error: {msgs}")
        return result.get("data") or {}

    def infra_get(self, path: str, params: Dict[str, Any]) -> Dict[str, Any]:
        url = f"{self.infra_url}{path}?{urllib.parse.urlencode(params)}"
        return self._request(url, None, method="GET")

    # ---- helpers ---------------------------------------------------------
    def paginate(self, gql: str, variables: Dict[str, Any], path: List[str]) -> Iterator[Dict[str, Any]]:
        """Follow nextCursor. `path` points at the object holding nextCursor, e.g.
        ["actor", "entitySearch", "results"]."""
        cursor = None
        while True:
            data = self.query(gql, {**variables, "cursor": cursor})
            node: Any = data
            for key in path:
                node = (node or {}).get(key)
            if not node:
                return
            yield node
            cursor = node.get("nextCursor")
            if not cursor:
                return

    def accounts(self) -> List[Dict[str, Any]]:
        data = self.query("{ actor { accounts { id name } } }")
        return data["actor"]["accounts"]

    def nrql(self, account_id: int, nrql: str, timeout: int = 60) -> List[Dict[str, Any]]:
        gql = """query($id: Int!, $q: Nrql!, $t: Seconds) {
          actor { account(id: $id) { nrql(query: $q, timeout: $t) { results } } } }"""
        data = self.query(gql, {"id": account_id, "q": nrql, "t": timeout})
        return data["actor"]["account"]["nrql"]["results"]
__NRFILE_014__
cat > nrmig/nrql.py <<'__NRFILE_015__'
"""NRQL analysis: tell API-polling queries from Metric Streams queries, and suggest rewrites.

There is no public NRQL parser, so this is a small clause scanner plus regexes. It is
deliberately conservative: anything it cannot rewrite with confidence is marked
MANUAL or REVIEW rather than guessed.

Rewrite statuses
  AUTO    every piece mapped with a verified mapping row; safe to apply after a spot check
  REVIEW  rewrite produced, but something was assumed (unverified mapping, inferred provider,
          approximate aggregate, attribute that may not exist on Metric data)
  MANUAL  could not rewrite (unmapped attribute, OR logic around provider, JOIN, ...)
  KEEP    service is not supported by Metric Streams; stays on polling
  OK      already Metric Streams format, nothing to do
  NA      not AWS-related
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Tuple

from nrmig.config import load_json_config

# ---------------------------------------------------------------------------
# Clause scanning
# ---------------------------------------------------------------------------
_KW = re.compile(
    r"(?i)(SELECT|FROM|WHERE|FACET|SINCE|UNTIL|TIMESERIES|LIMIT|OFFSET|COMPARE\s+WITH|"
    r"WITH\s+TIMEZONE|ORDER\s+BY|EXTRAPOLATE|JOIN)\b"
)
_QUOTED = re.compile(r"'(?:[^'\\]|\\.)*'|\"(?:[^\"\\]|\\.)*\"")


def clauses(q: str) -> List[Tuple[str, int, int, int]]:
    """Top-level clauses as (KEYWORD, start, keyword_end, clause_end). Ignores anything
    inside parentheses (subqueries, filter(), CASES()) and inside quotes."""
    found: List[Tuple[int, int, str]] = []
    depth, quote, i, n = 0, None, 0, len(q)
    while i < n:
        c = q[i]
        if quote:
            if c == "\\" and quote != "`":
                i += 2
                continue
            if c == quote:
                quote = None
            i += 1
            continue
        if c in "'\"`":
            quote = c
        elif c == "(":
            depth += 1
        elif c == ")":
            depth = max(0, depth - 1)
        elif depth == 0 and (i == 0 or not (q[i - 1].isalnum() or q[i - 1] in "_.")):
            m = _KW.match(q, i)
            if m:
                found.append((i, m.end(), re.sub(r"\s+", " ", m.group(1).upper())))
                i = m.end()
                continue
        i += 1
    out = []
    for idx, (s, ke, kw) in enumerate(found):
        end = found[idx + 1][0] if idx + 1 < len(found) else n
        out.append((kw, s, ke, end))
    return out


def outside_quotes(q: str) -> str:
    """Blank out quoted string literals so regexes only see identifiers and keywords."""
    return _QUOTED.sub("''", q)


def sub_outside_quotes(q: str, pattern: "re.Pattern[str]", repl) -> str:
    parts, last = [], 0
    for m in _QUOTED.finditer(q):
        parts.append(pattern.sub(repl, q[last:m.start()]))
        parts.append(m.group(0))
        last = m.end()
    parts.append(pattern.sub(repl, q[last:]))
    return "".join(parts)


def _split_top_level_commas(text: str) -> List[str]:
    parts, depth, cur = [], 0, []
    for ch in text:
        if ch == "(":
            depth += 1
        elif ch == ")":
            depth -= 1
        if ch == "," and depth == 0:
            parts.append("".join(cur))
            cur = []
        else:
            cur.append(ch)
    parts.append("".join(cur))
    return [p.strip().strip("`").strip() for p in parts if p.strip()]


def has_top_level_or(text: str) -> bool:
    bare, depth = outside_quotes(text), 0
    for i, ch in enumerate(bare):
        if ch == "(":
            depth += 1
        elif ch == ")":
            depth -= 1
        elif depth == 0 and _OR.match(bare, i) and (i == 0 or not (bare[i - 1].isalnum() or bare[i - 1] == "_")):
            return True
    return False


def balanced(q: str) -> bool:
    bare = outside_quotes(q)
    return bare.count("(") == bare.count(")") and bare.count("'") % 2 == 0


# ---------------------------------------------------------------------------
# Signatures (loaded from config/*.json)
# ---------------------------------------------------------------------------
def _public(d: Dict) -> Dict:
    return {k: v for k, v in d.items() if not k.startswith("_")}


class Signatures:
    def __init__(self, signatures: Optional[dict] = None, mappings: Optional[dict] = None):
        sig = signatures or load_json_config("signatures.json")
        mp = mappings or load_json_config("mappings.json")
        self.polling_types = set(_public(sig["polling_event_types"]))
        self.polling_type_res = [re.compile(r) for r in sig.get("polling_event_type_regexes", [])]
        self.keep_res = {re.compile(k): v for k, v in _public(sig.get("keep_on_polling_regexes", {})).items()}
        self.default_provider = _public(sig.get("default_provider_by_event_type", {}))
        self.providers = _public(sig.get("aws_providers", {}))
        self.polling_only_attrs = list(sig.get("polling_only_attributes", []))
        self.collector_filter = sig.get("collector_filter", "collector.name = 'cloudwatch-metric-streams'")
        self.add_collector_filter = bool(sig.get("add_collector_filter_on_rewrite", True))
        self.metric_map = {(m["provider"], m["polling_attr"]): m for m in mp.get("metrics", [])}
        self.attr_map = list(mp.get("attributes", []))

    def is_polling_type(self, event_type: str) -> bool:
        return event_type in self.polling_types or any(r.search(event_type) for r in self.polling_type_res)

    def keep_reason(self, name: str) -> Optional[str]:
        for rx, reason in self.keep_res.items():
            if rx.search(name):
                return reason
        return None


_SIG: Optional[Signatures] = None


def default_signatures() -> Signatures:
    global _SIG
    if _SIG is None:
        _SIG = Signatures()
    return _SIG


# ---------------------------------------------------------------------------
# Analysis
# ---------------------------------------------------------------------------
_PROVIDER_ATTR = re.compile(r"(?<![\w.])provider\.[A-Za-z0-9_]+(?:\.[A-Za-z0-9_]+)?")
_PROVIDER_VALUES = re.compile(r"(?i)(?<![\w.])provider\s*(?:=|\bIN\b)\s*(\([^)]*\)|'[^']*')")
_PROVIDER_PRED = re.compile(r"(?i)(?<![\w.])provider\s*(?:=\s*'[^']*'|\bIN\s*\(\s*'[^']*'\s*\))")
_STREAM_METRIC = re.compile(r"(?<![\w.])aws\.[a-z0-9]+\.[A-Za-z0-9_]+")
_SUM_COUNT = re.compile(r"(?i)(?<![\w.])(sum|count|rate)\s*\(|\.(Sum|SampleCount)\b")
_PERCENTILE = re.compile(r"(?i)(?<![\w.])percentile\s*\(|\.p\d{2}(?![\w])")
_LABEL = re.compile(r"(?<![\w.])label\.")
_TEMPLATE = re.compile(r"\{\{[^}]+\}\}")
_COLLECTOR = re.compile(r"(?i)collector\.name")
_OR = re.compile(r"(?i)\bOR\b")


@dataclass
class Analysis:
    query: str
    event_types: List[str] = field(default_factory=list)
    providers: List[str] = field(default_factory=list)
    source: str = "NON_AWS"  # POLLING | STREAMS | MIXED | KEEP_POLLING | NON_AWS
    issues: List[str] = field(default_factory=list)
    keep_reason: str = ""


def analyze(q: str, sig: Optional[Signatures] = None) -> Analysis:
    sig = sig or default_signatures()
    a = Analysis(query=q)
    bare = outside_quotes(q)
    cl = clauses(q)
    if any(c[0] == "JOIN" for c in cl):
        a.issues.append("JOIN")
    for kw, _s, ke, end in cl:
        if kw != "FROM":
            continue
        body = q[ke:end].strip()
        if body.startswith("("):
            a.issues.append("SUBQUERY")
            continue
        a.event_types.extend(_split_top_level_commas(body))

    for m in _PROVIDER_VALUES.finditer(q):
        a.providers.extend(re.findall(r"'([^']*)'", m.group(1)))
    a.providers = sorted(set(a.providers))

    polling = any(sig.is_polling_type(et) for et in a.event_types)
    is_metric = any(et.lower() == "metric" for et in a.event_types)
    stream = is_metric and bool(_STREAM_METRIC.search(bare))
    keep = next((r for r in (sig.keep_reason(x) for x in a.event_types + a.providers) if r), None)

    if keep:
        a.source, a.keep_reason = "KEEP_POLLING", keep
    elif polling and stream:
        a.source = "MIXED"
    elif polling:
        a.source = "POLLING"
    elif stream:
        a.source = "STREAMS"

    if a.source in ("POLLING", "MIXED"):
        a.issues.append("POLLING_EVENT_TYPE")
        if _PROVIDER_ATTR.search(bare):
            a.issues.append("POLLING_ATTR")
        if _LABEL.search(bare):
            a.issues.append("LABEL_TAG_PREFIX")
        if any(p not in sig.providers for p in a.providers):
            a.issues.append("UNKNOWN_PROVIDER")
    if a.source in ("POLLING", "STREAMS", "MIXED"):
        if _SUM_COUNT.search(bare) and not _COLLECTOR.search(bare):
            a.issues.append("DUP_RISK_SUM_COUNT")
        if _PERCENTILE.search(bare):
            a.issues.append("PERCENTILE_NEEDS_STAT_CONFIG")
    if _TEMPLATE.search(q):
        a.issues.append("DASHBOARD_VARIABLES")
    return a


# ---------------------------------------------------------------------------
# Rewrite
# ---------------------------------------------------------------------------
_AGG_POLL = re.compile(
    r"(?i)(?<![\w.])(average|max|min|sum|latest)\s*\(\s*`?provider\.([A-Za-z0-9_]+)\."
    r"(Average|Maximum|Minimum|Sum|SampleCount)`?\s*\)"
)
# (polling aggregate, polling statistic) -> (Metric Streams aggregate, exact?)
STAT_FUNC = {
    ("average", "Average"): ("average", True),
    ("max", "Maximum"): ("max", True),
    ("min", "Minimum"): ("min", True),
    ("sum", "Sum"): ("sum", True),
    ("sum", "SampleCount"): ("count", True),
    ("latest", "Average"): ("average", False),
}


@dataclass
class Rewrite:
    status: str
    new_query: str = ""
    notes: List[str] = field(default_factory=list)


def _with_where(q: str, sig: Signatures, drop_provider: bool) -> Tuple[Optional[str], str]:
    """Remove the provider predicate (optional) and AND in the collector.name filter."""
    filt = sig.collector_filter if sig.add_collector_filter else ""
    cl = clauses(q)
    wheres = [c for c in cl if c[0] == "WHERE"]
    if len(wheres) > 1:
        return None, "more than one WHERE clause"
    if wheres:
        _kw, s, ke, e = wheres[0]
        body = q[ke:e].strip()
        if drop_provider and _PROVIDER_PRED.search(body):
            if has_top_level_or(body):
                return None, "provider filter is combined with OR logic"
            body = _PROVIDER_PRED.sub(" ", body, count=1)
            for pat, rep in ((r"(?i)\(\s*AND\b", "("), (r"(?i)\bAND\s*\)", ")"), (r"\(\s*\)", " "),
                             (r"(?i)\bAND\s+AND\b", "AND"), (r"(?i)^\s*AND\b", ""), (r"(?i)\bAND\s*$", "")):
                body = re.sub(pat, rep, body)
            body = re.sub(r"\s+", " ", body).strip()
        if body and filt and _COLLECTOR.search(body):
            filt = ""
        if body and filt and has_top_level_or(body):
            body = f"({body})"
        new_body = " AND ".join(p for p in (filt, body) if p)
        if not new_body:
            return (q[:s] + q[e:]).strip(), ""
        return f"{q[:s]}WHERE {new_body} {q[e:]}".strip(), ""
    if not filt:
        return q, ""
    anchor = max((c[1] for c in cl if c[0] in ("SELECT", "FROM")), default=0)
    nxt = next((c for c in cl if c[1] > anchor and c[0] not in ("SELECT", "FROM")), None)
    if nxt:
        return f"{q[:nxt[1]].rstrip()} WHERE {filt} {q[nxt[1]:]}", ""
    return f"{q.rstrip()} WHERE {filt}", ""


def rewrite(q: str, sig: Optional[Signatures] = None) -> Rewrite:
    sig = sig or default_signatures()
    a = analyze(q, sig)
    if a.source == "NON_AWS":
        return Rewrite("NA")
    if a.source == "KEEP_POLLING":
        return Rewrite("KEEP", notes=[f"{a.keep_reason} is not supported by Metric Streams; leave on API polling"])
    if a.source == "STREAMS":
        if "DUP_RISK_SUM_COUNT" in a.issues:
            new, err = _with_where(q, sig, drop_provider=False)
            if new is None:
                return Rewrite("MANUAL", notes=[f"Metric Streams query double-counts during overlap; add {sig.collector_filter} by hand ({err})"])
            return Rewrite("REVIEW", new, ["Already Metric Streams format, but sum/count without a collector.name filter double-counts while polling is still on"])
        return Rewrite("OK")
    if a.source == "MIXED":
        return Rewrite("MANUAL", notes=["Query mixes polling event types and Metric data"])
    if {"JOIN", "SUBQUERY"} & set(a.issues) or len(a.event_types) != 1:
        return Rewrite("MANUAL", notes=["JOIN, subquery or several event types; rewrite by hand"])

    notes: List[str] = []
    state = {"review": False, "missing": []}
    event_type = a.event_types[0]
    providers = a.providers
    if len(providers) > 1:
        return Rewrite("MANUAL", notes=[f"Several providers ({', '.join(providers)}): split into one query per service"])
    if not providers:
        guess = sig.default_provider.get(event_type)
        if not guess:
            return Rewrite("MANUAL", notes=[f"No provider = '...' filter, so the AWS service behind {event_type} is ambiguous"])
        providers = [guess]
        state["review"] = True
        notes.append(f"No provider filter; assumed provider = '{guess}'")
    provider = providers[0]
    if provider not in sig.providers:
        return Rewrite("MANUAL", notes=[f"Provider '{provider}' not in config/signatures.json aws_providers"])

    # 1) aggregates over provider.<attr>.<Statistic>
    def _metric(m: "re.Match[str]") -> str:
        func, attr, stat = m.group(1).lower(), m.group(2), m.group(3)
        entry = sig.metric_map.get((provider, attr))
        if not entry:
            state["missing"].append(f"provider.{attr} ({provider})")
            return m.group(0)
        mapped = STAT_FUNC.get((func, stat))
        if not mapped:
            state["missing"].append(f"{func}(provider.{attr}.{stat}) has no direct summary-metric equivalent")
            return m.group(0)
        new_func, exact = mapped
        if not exact:
            state["review"] = True
            notes.append(f"{func}(...{stat}) approximated as {new_func}({entry['stream_metric']})")
        if not entry.get("verified"):
            state["review"] = True
            notes.append(f"Unverified mapping provider.{attr} -> {entry['stream_metric']}")
        return f"{new_func}({entry['stream_metric']})"

    new = sub_outside_quotes(q, _AGG_POLL, _metric)
    if state["missing"]:
        return Rewrite("MANUAL", notes=["No mapping for: " + "; ".join(sorted(set(state["missing"])))
                                        + ". Add rows to config/mappings.json from New Relic's mapping table."])

    # 2) attribute renames (label. -> tags., dimension names, ...)
    for entry in sig.attr_map:
        if entry.get("provider") and entry["provider"] != provider:
            continue
        old = re.escape(entry["polling"])
        pat = re.compile(rf"(?<![\w.]){old}" if entry.get("prefix") else rf"(?<![\w.]){old}(?![\w.])")
        if pat.search(outside_quotes(new)):
            new = sub_outside_quotes(new, pat, entry["stream"])
            if not entry.get("verified"):
                state["review"] = True
                notes.append(f"Unverified attribute rename {entry['polling']} -> {entry['stream']}")

    leftover = sorted(set(_PROVIDER_ATTR.findall(outside_quotes(new))))
    if leftover:
        return Rewrite("MANUAL", notes=[f"Polling attributes outside a mapped aggregate: {', '.join(leftover)}"])

    # 3) FROM <PollingSample> -> FROM Metric
    for kw, _s, ke, end in clauses(new):
        if kw == "FROM":
            body = re.sub(rf"`?{re.escape(event_type)}`?", "Metric", new[ke:end], count=1)
            new = new[:ke] + body + new[end:]
            break

    # 4) WHERE: drop provider predicate, add collector.name filter
    rewritten, err = _with_where(new, sig, drop_provider=True)
    if rewritten is None:
        return Rewrite("MANUAL", notes=[err])
    new = re.sub(r"[ \t]{2,}", " ", rewritten).strip()
    if _PROVIDER_VALUES.search(new):
        return Rewrite("MANUAL", notes=["A provider = '...' filter remains (e.g. inside filter() or a subquery); rewrite by hand"])

    for attr in sig.polling_only_attrs:
        if re.search(rf"(?<![\w.]){re.escape(attr)}(?![\w.])", outside_quotes(new)):
            state["review"] = True
            notes.append(f"'{attr}' may not exist on Metric Streams data; check with SELECT keyset() FROM Metric WHERE metricName = '<metric>'")
    if "PERCENTILE_NEEDS_STAT_CONFIG" in a.issues:
        state["review"] = True
        notes.append("Percentiles need extra statistics configured on the AWS metric stream")
    if not balanced(new):
        return Rewrite("MANUAL", notes=["Rewrite produced unbalanced parentheses or quotes"])
    return Rewrite("REVIEW" if state["review"] else "AUTO", new, notes)
__NRFILE_015__
cat > nrmig/plan.py <<'__NRFILE_016__'
"""Join the live inventory with the Terraform scan, classify every query, propose rewrites,
prioritise, and write plan.json / plan.csv / REPORT.md."""
from __future__ import annotations

import csv
import json
import re
from collections import Counter, defaultdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from nrmig.nrql import analyze, default_signatures, rewrite

ASSET_TO_TF_KIND = {"dashboard": "dashboard", "dashboard_variable": "dashboard",
                    "nrql_condition": "nrql_condition", "infra_condition": "infra_condition",
                    "e2m_rule": "e2m_rule"}

PLAN_FIELDS = ["priority", "asset_type", "asset_name", "asset_id", "account_id", "container", "location",
               "enabled", "source", "issues", "status", "tf_managed", "tf_location", "query",
               "suggested_query", "notes", "link", "page_guid", "widget_id", "query_account_id"]


def _norm(s: str) -> str:
    return re.sub(r"\s+", " ", (s or "").strip().lower())


def _priority(asset_type: str, source: str, issues: List[str]) -> str:
    if source in ("NON_AWS",) or (source == "STREAMS" and "DUP_RISK_SUM_COUNT" not in issues):
        return ""
    if source == "KEEP_POLLING":
        return "P4-info"
    if asset_type in ("infra_condition", "e2m_rule"):
        return "P1"   # evaluated on ingested polling events: stops working when polling is turned off
    if asset_type == "nrql_condition":
        return "P1"   # New Relic recommends moving alert conditions to the dimensional format
    if "DUP_RISK_SUM_COUNT" in issues:
        return "P2"   # double counting while both integrations run
    return "P3"       # dashboards keep working through New Relic's query shim; migrate at leisure


def _tf_index(tf_resources: List[Dict[str, Any]]):
    exact: Dict[Tuple[str, str], List[Dict[str, Any]]] = defaultdict(list)
    fuzzy: List[Tuple[str, "re.Pattern[str]", Dict[str, Any]]] = []
    for r in tf_resources:
        if not r.get("kind"):
            continue
        lit = re.fullmatch(r'"([^"$%]*)"', (r.get("name_attr") or "").strip())
        if lit:
            exact[(r["kind"], _norm(lit.group(1)))].append(r)
        elif r.get("name_regex"):
            try:
                fuzzy.append((r["kind"], re.compile(r["name_regex"], re.I), r))
            except re.error:
                pass
    return exact, fuzzy


def _match_tf(asset_type: str, name: str, exact, fuzzy) -> Tuple[str, str]:
    kind = ASSET_TO_TF_KIND.get(asset_type)
    if not kind:
        return "", ""
    hits = exact.get((kind, _norm(name)))
    if hits:
        return "yes", "; ".join(f"{h['repo']}:{h['file']}:{h['line']} ({h['resource_type']}.{h['resource_name']})" for h in hits)
    for k, rx, r in fuzzy:
        if k == kind and rx.match(name or ""):
            return "maybe", f"{r['repo']}:{r['file']}:{r['line']} ({r['resource_type']}.{r['resource_name']}) name={r['name_attr']}"
    return "", ""


def build_plan(out_dir: Path) -> Path:
    inv_path = out_dir / "inventory.json"
    if not inv_path.exists():
        raise SystemExit(f"{inv_path} not found. Run: python -m nrmig discover")
    inventory = json.loads(inv_path.read_text(encoding="utf-8"))
    tf_resources = json.loads((out_dir / "tf_resources.json").read_text()) if (out_dir / "tf_resources.json").exists() else []
    tf_findings = json.loads((out_dir / "tf_findings.json").read_text()) if (out_dir / "tf_findings.json").exists() else []
    exact, fuzzy = _tf_index(tf_resources)

    rows: List[Dict[str, Any]] = []
    na = 0
    for rec in inventory["records"]:
        q = rec.get("query") or ""
        a = analyze(q) if q else None
        provider = (rec.get("extra") or {}).get("integration_provider") or ""
        aws_infra = rec["asset_type"] == "infra_condition" and provider in default_signatures().providers
        if (a is None or a.source == "NON_AWS") and not aws_infra:
            na += 1
            continue
        source = a.source if a and a.source != "NON_AWS" else "POLLING"
        issues = list(a.issues) if a else ["NO_QUERY"]
        rw = rewrite(q) if q else None
        if rec["asset_type"] == "infra_condition":
            issues.append("LEGACY_INFRA_CONDITION")
        tf_managed, tf_loc = _match_tf(rec["asset_type"], rec["asset_name"], exact, fuzzy)
        notes = list(rw.notes) if rw else []
        if rec["asset_type"] == "infra_condition":
            notes.insert(0, "Recreate as a NRQL alert condition using the suggested query; then disable this one")
        if rec["asset_type"] == "nrql_condition" and source == "POLLING":
            notes.append("Re-tune signal aggregation window/delay for stream latency after switching")
        if tf_managed:
            notes.insert(0, "Terraform-managed: change it in the repo, not via API (an API edit is reverted on next apply)")
        rows.append({
            "priority": _priority(rec["asset_type"], source, issues),
            "asset_type": rec["asset_type"], "asset_name": rec["asset_name"], "asset_id": rec["asset_id"],
            "account_id": rec.get("account_id"), "container": rec.get("container"), "location": rec.get("location"),
            "enabled": rec.get("enabled"), "source": source, "issues": ";".join(issues),
            "status": rw.status if rw else "MANUAL", "tf_managed": tf_managed, "tf_location": tf_loc,
            "query": q, "suggested_query": rw.new_query if rw else "", "notes": " | ".join(notes),
            "link": rec.get("link"), "page_guid": rec.get("page_guid"), "widget_id": rec.get("widget_id"),
            "query_account_id": rec.get("query_account_id"),
        })
    rows.sort(key=lambda r: (r["priority"] or "P9", r["asset_type"], r["asset_name"] or ""))

    (out_dir / "plan.json").write_text(json.dumps(rows, indent=2), encoding="utf-8")
    with (out_dir / "plan.csv").open("w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=PLAN_FIELDS)
        w.writeheader()
        w.writerows(rows)
    _write_report(out_dir, inventory, rows, na, tf_findings)
    print(f"Plan: {len(rows)} AWS-related queries ({na} non-AWS skipped) -> {out_dir}/plan.csv, {out_dir}/REPORT.md")
    return out_dir / "plan.json"


def _write_report(out_dir: Path, inventory: Dict[str, Any], rows: List[Dict[str, Any]], na: int,
                  tf_findings: List[Dict[str, Any]]) -> None:
    by_type_source = Counter((r["asset_type"], r["source"]) for r in rows)
    by_status = Counter(r["status"] for r in rows)
    by_priority = Counter(r["priority"] or "none" for r in rows)
    dash = defaultdict(lambda: {"name": "", "polling": 0, "dup": 0, "auto": 0, "tf": "", "link": ""})
    for r in rows:
        if r["asset_type"].startswith("dashboard") and r["source"] in ("POLLING", "MIXED", "STREAMS"):
            d = dash[r["asset_id"]]
            d.update(name=r["asset_name"], tf=r["tf_managed"] or d["tf"], link=r["link"])
            d["polling"] += r["source"] in ("POLLING", "MIXED")
            d["dup"] += "DUP_RISK_SUM_COUNT" in r["issues"]
            d["auto"] += r["status"] == "AUTO"
    assets = {(r["asset_type"], r["asset_id"]) for r in rows if r["priority"]}
    tf_assets = {(r["asset_type"], r["asset_id"]) for r in rows if r["priority"] and r["tf_managed"]}

    L = [f"# Metric Streams migration report",
         f"_Generated {datetime.now(timezone.utc):%Y-%m-%d %H:%M UTC} | region {inventory.get('region')} | accounts {inventory.get('accounts')}_", ""]
    if inventory.get("errors"):
        L += ["> **Discovery errors (results incomplete):**", *[f"> - {e}" for e in inventory["errors"]], ""]
    L += ["## Summary", "",
          f"- AWS-related queries found: **{len(rows)}** ({na} non-AWS queries ignored)",
          f"- Assets needing action: **{len(assets)}**, of which **{len(tf_assets)}** look Terraform-managed",
          f"- Priority: " + ", ".join(f"{k}: {v}" for k, v in sorted(by_priority.items())),
          f"- Rewrite status: " + ", ".join(f"{k}: {v}" for k, v in sorted(by_status.items())), "",
          "| asset type | source | queries |", "|---|---|---|"]
    L += [f"| {t} | {s} | {n} |" for (t, s), n in sorted(by_type_source.items())]
    L += ["", "Priorities: **P1** alerts, infra conditions and events-to-metrics rules (stop or degrade when polling is "
          "turned off); **P2** sum/count queries that double-count while both integrations run; **P3** dashboards on "
          "polling events (keep working through New Relic's query shim, migrate at leisure); **P4** services that stay on polling.", ""]
    L += ["## P1 items", "", "| type | name | container | status | terraform |", "|---|---|---|---|---|"]
    L += [f"| {r['asset_type']} | {r['asset_name']} | {r['container']} | {r['status']} | {r['tf_managed'] or '-'} |"
          for r in rows if r["priority"] == "P1"]
    L += ["", "## Dashboards by polling usage (top 50)", "",
          "| dashboard | polling queries | sum/count dup risk | auto-rewritable | terraform |", "|---|---|---|---|---|"]
    for _g, d in sorted(dash.items(), key=lambda kv: -(kv[1]["polling"] + kv[1]["dup"]))[:50]:
        L.append(f"| [{d['name']}]({d['link']}) | {d['polling']} | {d['dup']} | {d['auto']} | {d['tf'] or '-'} |")
    if tf_findings:
        files = Counter(f"{f['repo']}: {f['file']}" for f in tf_findings if f["source"] != "INTEGRATION")
        integ = [f for f in tf_findings if f["source"] == "INTEGRATION"]
        L += ["", "## Terraform", "", f"- {len(tf_findings)} findings in {len(files)} files (see tf_findings.csv)"]
        L += [f"- AWS integration config to change at cut-over: `{f['file']}:{f['line']}` {f['resource_type']}.{f['resource_name']} ({f['notes']})" for f in integ]
        L += ["", "| file | findings |", "|---|---|"] + [f"| {k} | {v} |" for k, v in files.most_common(30)]
    L += ["", "## Next steps", "",
          "1. Fix P1 items first. Terraform-managed ones: edit the repo (tf_findings.csv has file:line and a suggested query).",
          "2. Review REVIEW rows in plan.csv; add missing mappings to config/mappings.json and re-run `plan`.",
          "3. `python -m nrmig validate` to compare old vs new numbers while both integrations run.",
          "4. `python -m nrmig apply-dashboards` (dry run) then `--execute` to create [CWMS] copies of non-Terraform dashboards.",
          "5. Cut over: disable polling integrations except CloudTrail / Health / Trusted Advisor / X-Ray."]
    (out_dir / "REPORT.md").write_text("\n".join(L) + "\n", encoding="utf-8")
__NRFILE_016__
cat > nrmig/tfscan.py <<'__NRFILE_017__'
"""Scan Terraform / IaC repos for New Relic resources and AWS-polling NRQL.

Read-only. Nothing here runs terraform or touches state. It is a line scanner,
not a full HCL parser, so it reports file:line for a human to edit.
"""
from __future__ import annotations

import json
import os
import re
import subprocess
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Dict, Iterable, List, Optional, Tuple

from nrmig.nrql import analyze, rewrite

NR_RESOURCE_KINDS = {
    "newrelic_one_dashboard": "dashboard",
    "newrelic_one_dashboard_json": "dashboard",
    "newrelic_one_dashboard_raw": "dashboard",
    "newrelic_dashboard": "dashboard",
    "newrelic_nrql_alert_condition": "nrql_condition",
    "newrelic_infra_alert_condition": "infra_condition",
    "newrelic_events_to_metrics_rule": "e2m_rule",
    "newrelic_service_level": "service_level",
    "newrelic_nrql_drop_rule": "drop_rule",
    "newrelic_alert_policy": "policy",
    "newrelic_workload": "workload",
    "newrelic_cloud_aws_link_account": "integration_config",
    "newrelic_cloud_aws_govcloud_link_account": "integration_config",
    "newrelic_cloud_aws_integrations": "integration_config",
    "aws_cloudwatch_metric_stream": "stream_infra",
    "aws_kinesis_firehose_delivery_stream": "stream_infra",
}
SCAN_EXT = {".tf", ".tfvars", ".hcl", ".json", ".tftpl", ".tpl", ".yaml", ".yml"}
SKIP_DIRS = {".git", ".terraform", "node_modules", ".venv", "venv", "__pycache__", "out", ".idea", ".vscode"}
MAX_BYTES = 5_000_000

_BLOCK = re.compile(r'^\s*(resource|data|module)\s+"([^"]+)"(?:\s+"([^"]+)")?\s*\{')
_HEREDOC = re.compile(r'<<-?\s*"?([A-Za-z_][A-Za-z0-9_]*)"?\s*$')
_DQ_STRING = re.compile(r'"((?:[^"\\]|\\.)*)"')
_NRQL_HINT = re.compile(r"(?i)\bFROM\s+[`A-Za-z(]|\bSELECT\s")
_NAME_ATTR = re.compile(r'^\s*name\s*=\s*(.+?)\s*$')
_FILE_REF = re.compile(r'(?:file|templatefile)\(\s*"([^"]+)"')
_YAML_QUERY = re.compile(r"(?i)^\s*-?\s*(?:query|nrql)\s*:\s*[|>]?\s*(.*)$")


@dataclass
class TfResource:
    repo: str
    file: str
    line: int
    end_line: int
    block: str
    resource_type: str
    resource_name: str
    kind: str
    name_attr: str = ""
    name_regex: str = ""
    extra: Dict[str, str] = field(default_factory=dict)


@dataclass
class TfFinding:
    repo: str
    file: str
    line: int
    resource_type: str
    resource_name: str
    name_attr: str
    source: str
    issues: str
    status: str
    suggestion: str
    notes: str
    query: str


# ---------------------------------------------------------------------------
def _repo_of(path: Path, cache: Dict[Path, Tuple[str, str]]) -> Tuple[str, str]:
    for parent in [path.parent, *path.parents]:
        if parent in cache:
            return cache[parent]
        if (parent / ".git").exists():
            remote = ""
            try:
                remote = subprocess.run(["git", "-C", str(parent), "config", "--get", "remote.origin.url"],
                                        capture_output=True, text=True, timeout=10).stdout.strip()
            except (OSError, subprocess.SubprocessError):
                pass
            cache[parent] = (parent.name, remote)
            return cache[parent]
    return ("(no git repo)", "")


def iter_files(roots: Iterable[str]) -> Iterable[Path]:
    for root in roots:
        rootp = Path(root).expanduser().resolve()
        if rootp.is_file():
            yield rootp
            continue
        for dirpath, dirnames, filenames in os.walk(rootp):
            dirnames[:] = [d for d in dirnames if d not in SKIP_DIRS]
            for fn in filenames:
                p = Path(dirpath) / fn
                if p.suffix in SCAN_EXT or fn.endswith(".tf.json"):
                    try:
                        if p.stat().st_size <= MAX_BYTES:
                            yield p
                    except OSError:
                        continue


def _strip_comment(line: str) -> str:
    out, quote, i = [], False, 0
    while i < len(line):
        ch = line[i]
        if ch == "\\" and quote:
            out.append(line[i:i + 2])
            i += 2
            continue
        if ch == '"':
            quote = not quote
        if not quote and (ch == "#" or line.startswith("//", i)):
            break
        out.append(ch)
        i += 1
    return "".join(out)


def _brace_delta(line: str) -> int:
    bare = _DQ_STRING.sub('""', line)
    return bare.count("{") - bare.count("}")


def name_to_regex(expr: str) -> str:
    """'"${var.env} - EC2"' -> '^.+ - EC2$' so interpolated names can still be matched."""
    m = re.fullmatch(r'"(.*)"', expr.strip())
    if not m:
        return ""
    parts = re.split(r"(\$\{[^}]*\}|%\{[^}]*\})", m.group(1))
    body = "".join(".+" if p.startswith(("${", "%{")) else re.escape(p) for p in parts)
    return f"^{body}$"


def _unescape(s: str, is_json: bool) -> str:
    if is_json:
        try:
            return json.loads(f'"{s}"')
        except ValueError:
            return s
    return s.replace('\\"', '"').replace("\\n", " ").replace("$${", "${")


# ---------------------------------------------------------------------------
def scan_hcl(path: Path, repo: str) -> Tuple[List[TfResource], List[Tuple[int, str]]]:
    """Return (blocks, nrql candidates as (line, text)) for one HCL file."""
    blocks: List[TfResource] = []
    candidates: List[Tuple[int, str]] = []
    stack: List[Tuple[TfResource, int]] = []
    depth = 0
    heredoc: Optional[str] = None
    heredoc_buf: List[str] = []
    heredoc_line = 0
    lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
    for no, raw in enumerate(lines, 1):
        if heredoc:
            if raw.strip() == heredoc:
                text = " ".join(x.strip() for x in heredoc_buf)
                if _NRQL_HINT.search(text):
                    candidates.append((heredoc_line, text.replace("$${", "${")))
                heredoc, heredoc_buf = None, []
            else:
                heredoc_buf.append(raw)
            continue
        line = _strip_comment(raw)
        m = _BLOCK.match(line)
        if m and depth == 0:
            rtype = m.group(2)
            res = TfResource(repo=repo, file=str(path), line=no, end_line=no, block=m.group(1),
                             resource_type=rtype if m.group(1) != "module" else "module",
                             resource_name=m.group(3) or m.group(2),
                             kind=NR_RESOURCE_KINDS.get(rtype, "module" if m.group(1) == "module" else ""))
            stack.append((res, depth))
        if stack and depth == stack[-1][1] + 1:
            res = stack[-1][0]
            nm = _NAME_ATTR.match(line)
            if nm and not res.name_attr:
                res.name_attr = nm.group(1)
                res.name_regex = name_to_regex(nm.group(1))
            for key in ("integration_provider", "metric_collection_mode", "event", "select", "type"):
                km = re.match(rf'^\s*{key}\s*=\s*"([^"]*)"', line)
                if km:
                    res.extra[key] = km.group(1)
            fm = _FILE_REF.search(line)
            if fm and re.match(r"^\s*json\s*=", line):
                res.extra["json_file"] = fm.group(1)
        for sm in _DQ_STRING.finditer(line):
            text = _unescape(sm.group(1), False)
            if len(text) > 12 and _NRQL_HINT.search(text):
                candidates.append((no, text))
        depth += _brace_delta(line)
        hd = _HEREDOC.search(line)
        if hd:
            heredoc, heredoc_line = hd.group(1), no + 1
        while stack and depth <= stack[-1][1]:
            res, _ = stack.pop()
            res.end_line = no
            if res.kind or res.block == "module":
                blocks.append(res)
    return blocks, candidates


def scan_other(path: Path) -> List[Tuple[int, str]]:
    """JSON (dashboard exports, .tf.json) and YAML: pull out NRQL-looking strings."""
    is_json = path.suffix == ".json"
    out: List[Tuple[int, str]] = []
    for no, raw in enumerate(path.read_text(encoding="utf-8", errors="replace").splitlines(), 1):
        if is_json:
            for sm in _DQ_STRING.finditer(raw):
                text = _unescape(sm.group(1), True)
                if len(text) > 12 and _NRQL_HINT.search(text):
                    out.append((no, text))
        else:
            ym = _YAML_QUERY.match(raw)
            if ym and _NRQL_HINT.search(ym.group(1)):
                out.append((no, ym.group(1).strip().strip("'\"")))
    return out


def _resolve_ref(tf_file: str, ref: str) -> str:
    ref = re.sub(r"^\$\{path\.(module|root|cwd)\}/", "", ref)
    return str((Path(tf_file).parent / ref).resolve())


def scan(roots: Iterable[str]) -> Tuple[List[TfResource], List[TfFinding], Dict[str, int]]:
    cache: Dict[Path, Tuple[str, str]] = {}
    resources: List[TfResource] = []
    raw_candidates: List[Tuple[str, str, int, str]] = []  # repo, file, line, text
    stats = {"files": 0, "nrql_strings": 0}
    for path in iter_files(roots):
        stats["files"] += 1
        repo, _remote = _repo_of(path, cache)
        try:
            if path.suffix in (".tf", ".hcl", ".tftpl", ".tpl", ".tfvars"):
                blocks, cands = scan_hcl(path, repo)
                resources.extend(blocks)
            else:
                cands = scan_other(path)
        except (OSError, UnicodeError) as exc:
            print(f"  ! skipped {path}: {exc}")
            continue
        raw_candidates.extend((repo, str(path), ln, txt) for ln, txt in cands)

    # Map dashboard JSON files back to the TF resource that loads them.
    json_owner: Dict[str, TfResource] = {}
    for r in resources:
        if r.extra.get("json_file"):
            resolved = _resolve_ref(r.file, r.extra["json_file"])
            json_owner[resolved] = r
            if not r.name_attr:  # dashboard name lives inside the JSON file
                try:
                    name = json.loads(Path(resolved).read_text(encoding="utf-8")).get("name")
                except (OSError, ValueError, AttributeError):
                    name = None
                if isinstance(name, str):
                    r.name_attr = json.dumps(name)
                    r.name_regex = name_to_regex(r.name_attr)

    def owner(file: str, line: int) -> Optional[TfResource]:
        if file in json_owner:
            return json_owner[file]
        best = None
        for r in resources:
            if r.file == file and r.line <= line <= r.end_line:
                if best is None or r.line >= best.line:
                    best = r
        return best

    findings: List[TfFinding] = []
    for repo, file, line, text in raw_candidates:
        stats["nrql_strings"] += 1
        a = analyze(text)
        if a.source == "NON_AWS":
            continue
        rw = rewrite(text)
        issues = list(a.issues)
        if "${" in text or "%{" in text:
            issues.append("TF_INTERPOLATION")
        r = owner(file, line)
        findings.append(TfFinding(repo=repo, file=file, line=line,
                                  resource_type=r.resource_type if r else "", resource_name=r.resource_name if r else "",
                                  name_attr=r.name_attr if r else "", source=a.source, issues=";".join(issues),
                                  status=rw.status, suggestion=rw.new_query, notes=" | ".join(rw.notes), query=text))

    # Resource-level findings that have no NRQL string of their own.
    for r in resources:
        if r.kind == "infra_condition" and r.extra.get("integration_provider"):
            ip, ev, sel = r.extra["integration_provider"], r.extra.get("event", ""), r.extra.get("select", "")
            synth = f"SELECT average({sel}) FROM {ev} WHERE provider = '{ip}'" if ev and sel else ""
            rw = rewrite(synth) if synth else None
            findings.append(TfFinding(repo=r.repo, file=r.file, line=r.line, resource_type=r.resource_type,
                                      resource_name=r.resource_name, name_attr=r.name_attr, source="POLLING",
                                      issues="LEGACY_INFRA_CONDITION", status="MANUAL",
                                      suggestion=rw.new_query if rw else "",
                                      notes=f"Infra condition on integration_provider={ip}: replace with a "
                                            "newrelic_nrql_alert_condition using the suggested query"
                                            + (" | " + " | ".join(rw.notes) if rw and rw.notes else ""),
                                      query=synth or f"event={ev} select={sel}"))
        if r.kind == "integration_config":
            mode = r.extra.get("metric_collection_mode", "")
            findings.append(TfFinding(repo=r.repo, file=r.file, line=r.line, resource_type=r.resource_type,
                                      resource_name=r.resource_name, name_attr=r.name_attr, source="INTEGRATION",
                                      issues="AWS_INTEGRATION_CONFIG", status="REVIEW", suggestion="",
                                      notes=f"metric_collection_mode={mode or '(default)'}; polling integrations are disabled "
                                            "here at cut-over (keep CloudTrail/Health/Trusted Advisor/X-Ray)", query=""))
    return resources, findings, stats


def write_outputs(out_dir: Path, resources: List[TfResource], findings: List[TfFinding], stats: Dict[str, int]) -> None:
    import csv
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "tf_resources.json").write_text(json.dumps([asdict(r) for r in resources], indent=2), encoding="utf-8")
    (out_dir / "tf_findings.json").write_text(json.dumps([asdict(f) for f in findings], indent=2), encoding="utf-8")
    with (out_dir / "tf_findings.csv").open("w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=list(TfFinding.__dataclass_fields__))
        w.writeheader()
        for f in findings:
            w.writerow(asdict(f))
    nr = [r for r in resources if r.kind and r.kind != "module"]
    print(f"Scanned {stats['files']} files, {stats['nrql_strings']} NRQL-looking strings, "
          f"{len(nr)} New Relic/stream resources, {len(findings)} findings -> {out_dir}/tf_findings.csv")
__NRFILE_017__
cat > nrmig/validate.py <<'__NRFILE_018__'
"""Run each original query and its suggested rewrite side by side and compare the numbers.

Meant for the overlap period, while polling and Metric Streams both report. Expect small
differences (polling runs every 5 min, streams about every minute); big gaps or NO_STREAM_DATA
usually mean a namespace is missing from the metric stream or a mapping is wrong.
"""
from __future__ import annotations

import csv
import json
from typing import Any, Iterable, List, Optional

from nrmig.config import Settings
from nrmig.nerdgraph import NerdGraph, NerdGraphError
from nrmig.nrql import clauses

_NON_VALUE_KEYS = {"beginTimeSeconds", "endTimeSeconds", "timestamp", "facet", "inspectedCount"}


def prepare(q: str, since: Optional[str]) -> str:
    """Drop TIMESERIES / COMPARE WITH (and SINCE/UNTIL if --since is given) so results are scalar-ish."""
    drop = {"TIMESERIES", "COMPARE WITH"} | ({"SINCE", "UNTIL"} if since else set())
    out, last = [], 0
    for kw, s, _ke, e in clauses(q):
        if kw in drop:
            out.append(q[last:s])
            last = e
    out.append(q[last:])
    text = " ".join("".join(out).split())
    return f"{text} SINCE {since}" if since else text


def total(results: Any) -> float:
    acc = 0.0
    if isinstance(results, dict):
        for k, v in results.items():
            if k not in _NON_VALUE_KEYS:
                acc += total(v)
    elif isinstance(results, list):
        for v in results:
            acc += total(v)
    elif isinstance(results, (int, float)) and not isinstance(results, bool):
        acc += float(results)
    return acc


def validate(settings: Settings, statuses: Iterable[str] = ("AUTO", "REVIEW"), limit: int = 50,
             since: Optional[str] = "3 hours ago", tolerance: float = 0.10) -> None:
    plan = json.loads((settings.out_dir / "plan.json").read_text(encoding="utf-8"))
    statuses = set(statuses)
    seen, todo = set(), []
    for r in plan:
        if r["status"] not in statuses or not r.get("suggested_query") or "{{" in r["query"]:
            continue
        key = (r["query"], r["suggested_query"], r.get("query_account_id"))
        if key not in seen:
            seen.add(key)
            todo.append(r)
    todo = todo[:limit]
    ng = NerdGraph(settings.require_key(), settings.graphql_url, settings.infra_url)
    rows: List[dict] = []
    for i, r in enumerate(todo, 1):
        acct = int(r.get("query_account_id") or r.get("account_id"))
        old_q, new_q = prepare(r["query"], since), prepare(r["suggested_query"], since)
        row = {"asset_type": r["asset_type"], "asset_name": r["asset_name"], "location": r["location"],
               "account_id": acct, "old_query": old_q, "new_query": new_q}
        try:
            a, b = total(ng.nrql(acct, old_q)), total(ng.nrql(acct, new_q))
            diff = abs(a - b) / max(abs(a), 1e-9)
            verdict = ("NO_DATA" if a == 0 and b == 0 else "NO_STREAM_DATA" if b == 0
                       else "PASS" if diff <= tolerance else "CHECK")
            row.update(old_value=round(a, 4), new_value=round(b, 4), pct_diff=round(diff * 100, 1), verdict=verdict)
        except NerdGraphError as exc:
            row.update(old_value="", new_value="", pct_diff="", verdict=f"ERROR: {exc}"[:300])
        rows.append(row)
        print(f"[{i}/{len(todo)}] {row['verdict']:<15} {r['asset_name']} / {r['location']}")
    path = settings.out_dir / "validation.csv"
    with path.open("w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=["verdict", "pct_diff", "old_value", "new_value", "asset_type",
                                           "asset_name", "location", "account_id", "old_query", "new_query"])
        w.writeheader()
        w.writerows(rows)
    print(f"Wrote {path}")
__NRFILE_018__
cat > scripts/find_nr_terraform_repos.sh <<'__NRFILE_019__'
#!/usr/bin/env bash
# Find which repos in a GitHub org contain New Relic Terraform, then (optionally) clone them.
# Needs the GitHub CLI (gh) logged in to your corporate account.
#   scripts/find_nr_terraform_repos.sh my-org            # list repos
#   scripts/find_nr_terraform_repos.sh my-org ../repos   # list + clone/pull into ../repos
# Not on GitHub? Use your host's code search for the same terms and drop the repo names into repos.txt.
set -euo pipefail
ORG="${1:?usage: $0 <github-org> [clone-dir]}"
DEST="${2:-}"

terms=(
  newrelic_one_dashboard
  newrelic_nrql_alert_condition
  newrelic_infra_alert_condition
  newrelic_events_to_metrics_rule
  newrelic_cloud_aws_integrations
  ComputeSample
  DatastoreSample
  QueueSample
)

tmp="$(mktemp)"
for t in "${terms[@]}"; do
  echo "searching: $t" >&2
  gh search code "$t" --owner "$ORG" --limit 200 --json repository --jq '.[].repository.nameWithOwner' >>"$tmp" || true
  sleep 2   # code search is rate limited
done
sort -u "$tmp" | tee repos.txt
rm -f "$tmp"
echo "$(wc -l < repos.txt) repos -> repos.txt" >&2

if [[ -n "$DEST" ]]; then
  mkdir -p "$DEST"
  while read -r repo; do
    [[ -z "$repo" ]] && continue
    dir="$DEST/${repo#*/}"
    if [[ -d "$dir/.git" ]]; then git -C "$dir" pull --ff-only --quiet || echo "pull failed: $repo" >&2
    else gh repo clone "$repo" "$dir" -- --depth 1 --quiet || echo "clone failed: $repo" >&2; fi
  done < repos.txt
  echo "Now run: python3 -m nrmig all $DEST" >&2
fi
__NRFILE_019__
: > tests/__init__.py
cat > tests/test_discover.py <<'__NRFILE_021__'
"""Discovery against a fake NerdGraph, so parsing/pagination bugs show up without network access."""
import io
import json
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest import mock

from nrmig import discover
from nrmig.config import Settings
from nrmig.nerdgraph import NerdGraphError
from nrmig.validate import prepare, total

DASH = {"guid": "D1", "name": "AWS Overview", "accountId": 1, "permissions": "PUBLIC_READ_WRITE", "description": None,
        "pages": [{"guid": "P1", "name": "Main", "description": None, "widgets": [
            {"id": 5, "title": "CPU", "visualization": {"id": "viz.line"}, "layout": {}, "linkedEntities": [],
             "rawConfiguration": {"nrqlQueries": [{"accountIds": [1], "query": "SELECT 1 FROM ComputeSample"},
                                                  {"accountId": 2, "query": "SELECT 2 FROM Transaction"}]}},
            {"id": 6, "title": "Notes", "visualization": {"id": "viz.markdown"}, "layout": {},
             "rawConfiguration": {"text": "hello"}}]}],
        "variables": [{"name": "env", "type": "NRQL", "nrqlQuery": {"accountIds": [1], "query": "SELECT uniques(label.env) FROM ComputeSample"}}]}


class FakeNG:
    def __init__(self, *a, **k):
        self.calls = []

    def query(self, gql, variables=None, allow_partial=False):
        self.calls.append(gql)
        if "entitySearch" in gql:
            if "dashboardParentGuid" in gql:
                raise NerdGraphError("GraphQL error: Cannot query field \"dashboardParentGuid\"")
            if variables.get("cursor") is None:
                return {"actor": {"entitySearch": {"results": {"nextCursor": "c2", "entities": [
                    {"guid": "D1", "name": "AWS Overview", "accountId": 1}]}}}}
            return {"actor": {"entitySearch": {"results": {"nextCursor": None, "entities": [
                {"guid": "P1", "name": "Main", "accountId": 1}]}}}}
        if "entities(guids" in gql:
            out = [DASH if g == "D1" else {**DASH, "guid": "P1", "pages": []} for g in variables["guids"]]
            return {"actor": {"entities": out}}
        if "policiesSearch" in gql:
            return {"actor": {"account": {"alerts": {"policiesSearch": {"nextCursor": None,
                                                                        "policies": [{"id": "7", "name": "AWS"}]}}}}}
        if "nrqlConditionsSearch" in gql:
            return {"actor": {"account": {"alerts": {"nrqlConditionsSearch": {"nextCursor": None, "nrqlConditions": [
                {"id": "9", "name": "CPU", "enabled": True, "policyId": 7, "nrql": {"query": "SELECT 1 FROM ComputeSample"}}]}}}}}
        if "eventsToMetrics" in gql:
            return {"actor": {"account": {"eventsToMetrics": {"allRules": {"rules": [
                {"id": "3", "name": "rule", "enabled": True, "nrql": "SELECT summary(x) FROM QueueSample"}]}}}}}
        raise AssertionError(gql)

    def paginate(self, gql, variables, path):
        cursor = None
        while True:
            node = self.query(gql, {**variables, "cursor": cursor})
            for k in path:
                node = node.get(k)
            yield node
            cursor = node.get("nextCursor")
            if not cursor:
                return

    def infra_get(self, path, params):
        return {"data": [{"id": 1, "name": "legacy", "type": "infra_metric", "policy_id": 7, "event_type": "ComputeSample",
                          "select_value": "provider.cpuUtilization.Average", "integration_provider": "Ec2Instance",
                          "enabled": True}], "meta": {"total": 1}}


class TestDiscover(unittest.TestCase):
    def test_end_to_end_with_fake_api(self):
        with tempfile.TemporaryDirectory() as tmp:
            settings = Settings(api_key="NRAK-test", account_ids=[1], out_dir=Path(tmp))
            with mock.patch.object(discover, "NerdGraph", FakeNG), redirect_stdout(io.StringIO()):
                path = discover.run_discovery(settings)
            inv = json.loads(path.read_text())
            types = sorted(r["asset_type"] for r in inv["records"])
            self.assertEqual(types, ["dashboard", "dashboard", "dashboard_variable", "e2m_rule",
                                     "infra_condition", "nrql_condition"])
            widget_accounts = sorted(r["query_account_id"] for r in inv["records"] if r["asset_type"] == "dashboard")
            self.assertEqual(widget_accounts, [1, 2])
            infra = next(r for r in inv["records"] if r["asset_type"] == "infra_condition")
            self.assertEqual(infra["query"], "SELECT average(provider.cpuUtilization.Average) FROM ComputeSample "
                                             "WHERE provider = 'Ec2Instance'")
            self.assertTrue((Path(tmp) / "raw" / "dashboards" / "D1.json").exists())
            self.assertFalse((Path(tmp) / "raw" / "dashboards" / "P1.json").exists())


class TestValidateHelpers(unittest.TestCase):
    def test_prepare(self):
        q = "SELECT average(x) FROM Metric FACET a TIMESERIES 5 minutes SINCE 1 day ago COMPARE WITH 1 week ago"
        self.assertEqual(prepare(q, "3 hours ago"), "SELECT average(x) FROM Metric FACET a SINCE 3 hours ago")

    def test_total(self):
        self.assertEqual(total([{"facet": "a", "average.x": 2.0, "beginTimeSeconds": 99}, {"facet": "b", "average.x": 3}]), 5.0)


if __name__ == "__main__":
    unittest.main()
__NRFILE_021__
cat > tests/test_nrql.py <<'__NRFILE_022__'
import unittest

from nrmig.nrql import analyze, clauses, rewrite


class TestClauses(unittest.TestCase):
    def test_ignores_keywords_in_parens_and_quotes(self):
        q = "SELECT filter(count(*), WHERE x = 'a FROM b') FROM Transaction WHERE y = 1 FACET z SINCE 1 day ago"
        self.assertEqual([c[0] for c in clauses(q)], ["SELECT", "FROM", "WHERE", "FACET", "SINCE"])


class TestAnalyze(unittest.TestCase):
    def test_polling(self):
        a = analyze("SELECT average(provider.cpuUtilization.Average) FROM ComputeSample WHERE provider = 'Ec2Instance'")
        self.assertEqual(a.source, "POLLING")
        self.assertEqual(a.providers, ["Ec2Instance"])
        self.assertIn("POLLING_ATTR", a.issues)

    def test_streams_dup_risk(self):
        a = analyze("SELECT sum(aws.sqs.NumberOfMessagesSent) FROM Metric FACET aws.sqs.QueueName")
        self.assertEqual(a.source, "STREAMS")
        self.assertIn("DUP_RISK_SUM_COUNT", a.issues)

    def test_streams_with_collector_filter_is_clean(self):
        a = analyze("SELECT sum(aws.sqs.NumberOfMessagesSent) FROM Metric WHERE collector.name = 'cloudwatch-metric-streams'")
        self.assertEqual(a.issues, [])

    def test_lambda_apm_attributes_are_not_streams(self):
        self.assertEqual(analyze("SELECT count(*) FROM Transaction FACET aws.lambda.arn").source, "NON_AWS")

    def test_keep_on_polling(self):
        self.assertEqual(analyze("SELECT count(*) FROM AwsHealthNotification").source, "KEEP_POLLING")

    def test_k8s_label_not_flagged(self):
        self.assertEqual(analyze("SELECT count(*) FROM K8sPodSample FACET label.app").source, "NON_AWS")


class TestRewrite(unittest.TestCase):
    def test_auto(self):
        r = rewrite("FROM ComputeSample SELECT max(provider.cpuUtilization.Maximum) "
                    "WHERE provider='Ec2Instance' AND label.Environment = 'prod' SINCE 1 day ago")
        self.assertEqual(r.status, "AUTO")
        self.assertEqual(r.new_query, "FROM Metric SELECT max(aws.ec2.CPUUtilization) WHERE collector.name = "
                                      "'cloudwatch-metric-streams' AND tags.Environment = 'prod' SINCE 1 day ago")

    def test_where_added_before_facet(self):
        r = rewrite("SELECT average(provider.cpuUtilization.Average) FROM ComputeSample FACET awsRegion")
        self.assertEqual(r.status, "REVIEW")  # provider inferred + unverified awsRegion rename
        self.assertIn("FROM Metric WHERE collector.name = 'cloudwatch-metric-streams' FACET aws.Region", r.new_query)

    def test_sample_count_becomes_count(self):
        r = rewrite("SELECT sum(provider.invocations.SampleCount) FROM ServerlessSample WHERE provider = 'LambdaFunction'")
        self.assertIn("count(aws.lambda.Invocations.byFunction)", r.new_query)

    def test_or_inside_parens_is_fine(self):
        r = rewrite("SELECT average(provider.cpuUtilization.Average) FROM ComputeSample "
                    "WHERE provider = 'Ec2Instance' AND (label.a = '1' OR label.a = '2')")
        self.assertEqual(r.status, "AUTO")
        self.assertIn("AND (tags.a = '1' OR tags.a = '2')", r.new_query)

    def test_top_level_or_is_manual(self):
        r = rewrite("SELECT average(provider.cpuUtilization.Average) FROM ComputeSample "
                    "WHERE provider = 'Ec2Instance' OR label.a = '1'")
        self.assertEqual(r.status, "MANUAL")

    def test_unmapped_attribute_is_manual(self):
        r = rewrite("SELECT average(provider.somethingNew.Average) FROM ComputeSample WHERE provider = 'Ec2Instance'")
        self.assertEqual(r.status, "MANUAL")
        self.assertIn("provider.somethingNew", r.notes[0])

    def test_multiple_providers_manual(self):
        r = rewrite("SELECT average(provider.cpuUtilization.Average) FROM DatastoreSample "
                    "WHERE provider IN ('RdsDbInstance', 'RdsDbCluster')")
        self.assertEqual(r.status, "MANUAL")

    def test_dashboard_variables_preserved(self):
        r = rewrite("SELECT average(provider.cpuUtilization.Average) FROM DatastoreSample "
                    "WHERE provider = 'RdsDbInstance' AND tags.Team IN ({{team}})")
        self.assertIn("{{team}}", r.new_query)

    def test_streams_sum_gets_filter(self):
        r = rewrite("SELECT sum(aws.applicationelb.RequestCount) FROM Metric FACET aws.applicationelb.LoadBalancer")
        self.assertEqual(r.status, "REVIEW")
        self.assertIn("WHERE collector.name = 'cloudwatch-metric-streams' FACET", r.new_query)

    def test_non_aws_untouched(self):
        self.assertEqual(rewrite("SELECT count(*) FROM Transaction").status, "NA")


if __name__ == "__main__":
    unittest.main()
__NRFILE_022__
cat > tests/test_tfscan_plan.py <<'__NRFILE_023__'
import io
import json
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path

from nrmig.apply import apply_dashboards, to_dashboard_input
from nrmig.config import Settings
from nrmig.plan import build_plan
from nrmig.tfscan import name_to_regex, scan, write_outputs

FIXTURES = Path(__file__).parent / "fixtures" / "terraform"


class TestTfScan(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.resources, cls.findings, cls.stats = scan([str(FIXTURES)])

    def by(self, rtype, rname):
        return [f for f in self.findings if f.resource_type == rtype and f.resource_name == rname]

    def test_heredoc_and_inline_queries_attributed_to_resource(self):
        found = self.by("newrelic_one_dashboard", "ec2_overview")
        self.assertEqual(sorted(f.source for f in found), ["POLLING", "POLLING", "STREAMS"])

    def test_apm_dashboard_ignored(self):
        self.assertEqual(self.by("newrelic_one_dashboard", "apm_only"), [])

    def test_json_dashboard_linked_to_tf_resource(self):
        found = self.by("newrelic_one_dashboard_json", "rds")
        self.assertEqual(len(found), 2)
        self.assertEqual(found[0].name_attr, '"RDS Health"')

    def test_legacy_infra_condition(self):
        f = self.by("newrelic_infra_alert_condition", "ec2_cpu")[0]
        self.assertIn("LEGACY_INFRA_CONDITION", f.issues)
        self.assertIn("aws.ec2.CPUUtilization", f.suggestion)

    def test_integration_config(self):
        self.assertTrue(any(f.issues == "AWS_INTEGRATION_CONFIG" and "PULL" in f.notes for f in self.findings))

    def test_name_regex(self):
        self.assertEqual(name_to_regex('"${var.env} - EC2"'), r"^.+\ \-\ EC2$")


def _inventory(out: Path) -> None:
    dash = {"guid": "DASH1", "name": "prod - EC2 Overview", "accountId": 1234567, "permissions": "PUBLIC_READ_WRITE",
            "pages": [{"guid": "PAGE1", "name": "EC2", "widgets": [
                {"id": "11", "title": "CPU", "visualization": {"id": "viz.line"},
                 "layout": {"column": 1, "row": 1, "width": 4, "height": 3}, "linkedEntities": [],
                 "rawConfiguration": {"nrqlQueries": [{"accountIds": [1234567], "query":
                     "SELECT max(provider.cpuUtilization.Maximum) FROM ComputeSample WHERE provider = 'Ec2Instance'"}]}}]}],
            "variables": []}
    other = {**dash, "guid": "DASH2", "name": "Ops wallboard"}
    (out / "raw" / "dashboards").mkdir(parents=True)
    for d in (dash, other):
        (out / "raw" / "dashboards" / f"{d['guid']}.json").write_text(json.dumps(d))
    q = dash["pages"][0]["widgets"][0]["rawConfiguration"]["nrqlQueries"][0]["query"]
    recs = [
        {"asset_type": "dashboard", "asset_id": d["guid"], "asset_name": d["name"], "account_id": 1234567,
         "container": "EC2", "location": "EC2 / CPU", "page_guid": "PAGE1", "widget_id": "11", "query": q,
         "query_account_id": 1234567, "link": "", "enabled": None, "extra": {}} for d in (dash, other)]
    recs.append({"asset_type": "nrql_condition", "asset_id": "99", "asset_name": "SQS backlog high", "account_id": 1234567,
                 "container": "AWS infrastructure", "location": "policy 1", "page_guid": "", "widget_id": "",
                 "query": "SELECT max(provider.approximateNumberOfMessagesVisible.Maximum) FROM QueueSample WHERE provider = 'SqsQueue'",
                 "query_account_id": 1234567, "link": "", "enabled": True, "extra": {}})
    recs.append({"asset_type": "dashboard", "asset_id": "DASH3", "asset_name": "APM", "account_id": 1234567,
                 "container": "", "location": "", "page_guid": "", "widget_id": "1",
                 "query": "SELECT count(*) FROM Transaction", "query_account_id": 1234567, "link": "", "enabled": None, "extra": {}})
    (out / "inventory.json").write_text(json.dumps({"region": "US", "accounts": [1234567], "errors": [], "records": recs}))


class TestPlanAndApply(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.out = Path(self.tmp.name)
        _inventory(self.out)
        resources, findings, stats = scan([str(FIXTURES)])
        with redirect_stdout(io.StringIO()):
            write_outputs(self.out, resources, findings, stats)
            build_plan(self.out)
        self.plan = json.loads((self.out / "plan.json").read_text())

    def tearDown(self):
        self.tmp.cleanup()

    def test_plan_priorities_and_terraform_correlation(self):
        rows = {(r["asset_type"], r["asset_name"]): r for r in self.plan}
        self.assertNotIn(("dashboard", "APM"), rows)
        self.assertEqual(rows[("nrql_condition", "SQS backlog high")]["priority"], "P1")
        self.assertEqual(rows[("nrql_condition", "SQS backlog high")]["tf_managed"], "yes")
        self.assertEqual(rows[("dashboard", "prod - EC2 Overview")]["tf_managed"], "maybe")
        self.assertEqual(rows[("dashboard", "Ops wallboard")]["tf_managed"], "")
        self.assertTrue((self.out / "REPORT.md").read_text().startswith("# Metric Streams migration report"))

    def test_apply_dry_run_skips_terraform_managed(self):
        settings = Settings(api_key=None, out_dir=self.out)
        buf = io.StringIO()
        with redirect_stdout(buf):
            apply_dashboards(settings, statuses=["AUTO"], execute=False)
        text = buf.getvalue()
        self.assertIn("SKIP  prod - EC2 Overview  (Terraform-managed", text)
        self.assertIn("CLONE  Ops wallboard", text)
        self.assertIn("new: SELECT max(aws.ec2.CPUUtilization) FROM Metric", text)

    def test_dashboard_input_keeps_ids_only_in_place(self):
        dash = json.loads((self.out / "raw" / "dashboards" / "DASH2.json").read_text())
        clone, inplace = to_dashboard_input(dash, keep_ids=False), to_dashboard_input(dash, keep_ids=True)
        self.assertNotIn("guid", clone["pages"][0])
        self.assertNotIn("id", clone["pages"][0]["widgets"][0])
        self.assertEqual(inplace["pages"][0]["guid"], "PAGE1")
        self.assertEqual(inplace["pages"][0]["widgets"][0]["id"], "11")


if __name__ == "__main__":
    unittest.main()
__NRFILE_023__
cat > tests/fixtures/terraform/alerts.tf <<'__NRFILE_024__'
resource "newrelic_alert_policy" "aws" {
  name = "AWS infrastructure"
}

resource "newrelic_nrql_alert_condition" "sqs_backlog" {
  policy_id = newrelic_alert_policy.aws.id
  name      = "SQS backlog high"
  type      = "static"

  nrql {
    query = "SELECT max(provider.approximateNumberOfMessagesVisible.Maximum) FROM QueueSample WHERE provider = 'SqsQueue' FACET provider.queueName"
  }

  critical {
    operator              = "above"
    threshold             = 1000
    threshold_duration    = 300
    threshold_occurrences = "all"
  }
}

resource "newrelic_infra_alert_condition" "ec2_cpu" {
  policy_id            = newrelic_alert_policy.aws.id
  name                 = "EC2 CPU high (legacy infra)"
  type                 = "infra_metric"
  event                = "ComputeSample"
  select               = "provider.cpuUtilization.Average"
  comparison           = "above"
  integration_provider = "Ec2Instance"

  critical {
    duration      = 10
    value         = 90
    time_function = "all"
  }
}

resource "newrelic_nrql_alert_condition" "health" {
  policy_id = newrelic_alert_policy.aws.id
  name      = "AWS Health events"
  nrql {
    query = "SELECT count(*) FROM AwsHealthNotification WHERE statusCode = 'open'"
  }
  critical {
    operator  = "above"
    threshold = 0
    threshold_duration = 300
    threshold_occurrences = "at_least_once"
  }
}
__NRFILE_024__
cat > tests/fixtures/terraform/dashboards.tf <<'__NRFILE_025__'
# Sample Terraform used by the tests. Mirrors common real-world patterns.

resource "newrelic_one_dashboard" "ec2_overview" {
  name        = "${var.env} - EC2 Overview"
  permissions = "public_read_only"

  page {
    name = "EC2"

    widget_line {
      title  = "CPU by instance"
      row    = 1
      column = 1
      nrql_query {
        query = "SELECT average(provider.cpuUtilization.Average) FROM ComputeSample WHERE provider = 'Ec2Instance' FACET entityName TIMESERIES"
      }
    }

    widget_billboard {
      title  = "Lambda invocations"
      row    = 1
      column = 5
      nrql_query {
        query = <<-EOT
          SELECT sum(provider.invocations.Sum)
          FROM ServerlessSample
          WHERE provider = 'LambdaFunction' AND label.Team = 'payments'
        EOT
      }
    }

    widget_table {
      title  = "Already on streams"
      row    = 4
      column = 1
      nrql_query {
        query = "SELECT average(aws.ec2.CPUUtilization) FROM Metric WHERE collector.name = 'cloudwatch-metric-streams' FACET aws.ec2.InstanceId"
      }
    }

    widget_markdown {
      title = "Notes"
      text  = "Not a query {just braces}"
    }
  }
}

resource "newrelic_one_dashboard_json" "rds" {
  json = file("${path.module}/dashboards/rds.json")
}

resource "newrelic_one_dashboard" "apm_only" {
  name = "Checkout APM"
  page {
    name = "APM"
    widget_line {
      title = "Throughput"
      row   = 1
      column = 1
      nrql_query {
        query = "SELECT rate(count(*), 1 minute) FROM Transaction WHERE appName = 'checkout' TIMESERIES"
      }
    }
  }
}
__NRFILE_025__
cat > tests/fixtures/terraform/integration.tf <<'__NRFILE_026__'
resource "newrelic_cloud_aws_link_account" "prod" {
  arn                    = aws_iam_role.newrelic.arn
  metric_collection_mode = "PULL"
  name                   = "prod-aws"
}

resource "newrelic_cloud_aws_integrations" "prod" {
  linked_account_id = newrelic_cloud_aws_link_account.prod.id
  ec2 {
    metrics_polling_interval = 300
  }
  sqs {}
  health {}
}

resource "aws_cloudwatch_metric_stream" "newrelic" {
  name          = "newrelic-metric-stream"
  role_arn      = aws_iam_role.metric_stream.arn
  firehose_arn  = aws_kinesis_firehose_delivery_stream.newrelic.arn
  output_format = "opentelemetry0.7"
}
__NRFILE_026__
cat > tests/fixtures/terraform/dashboards/rds.json <<'__NRFILE_027__'
{
  "name": "RDS Health",
  "permissions": "PUBLIC_READ_WRITE",
  "pages": [
    {
      "name": "RDS",
      "widgets": [
        {
          "title": "CPU",
          "visualization": {"id": "viz.line"},
          "layout": {"column": 1, "row": 1, "width": 6, "height": 3},
          "rawConfiguration": {
            "nrqlQueries": [
              {"accountIds": [1234567], "query": "SELECT average(provider.cpuUtilization.Average) FROM DatastoreSample WHERE provider = 'RdsDbInstance' FACET displayName TIMESERIES"}
            ]
          }
        },
        {
          "title": "Connections",
          "visualization": {"id": "viz.billboard"},
          "layout": {"column": 7, "row": 1, "width": 6, "height": 3},
          "rawConfiguration": {
            "nrqlQueries": [
              {"accountIds": [1234567], "query": "SELECT average(provider.databaseConnections.Average) FROM DatastoreSample WHERE provider = 'RdsDbInstance' AND label.Environment = 'prod'"}
            ]
          }
        }
      ]
    }
  ]
}
__NRFILE_027__
cat > tools/make_bootstrap.py <<'__NRFILE_028__'
#!/usr/bin/env python3
"""Turn a project folder into ONE paste-able bash script that recreates it, then opens VS Code.

    python3 tools/make_bootstrap.py SRC_DIR --name my-project --out dist/bootstrap.sh [--skeleton dist/scaffold.sh]

The generated bootstrap.sh:
  * works when saved and run (`bash bootstrap.sh [target-dir]`) or pasted straight into bash/zsh
    (everything runs in a child bash, so `set -e` can never close your terminal)
  * writes every file with a quoted heredoc, so $vars and backticks are never expanded
  * refuses to write into a non-empty folder unless FORCE=1
  * verifies every file against a SHA-256 manifest (catches clipboard truncation on VDI/RDP)
  * opens the folder in VS Code (`code`, or the macOS app) if available
  * refuses to package key-shaped strings (NRAK-..., AKIA..., ghp_..., private keys)

--skeleton additionally writes a tiny script that only creates folders and empty files.
Standard library only; reusable for any project.
"""
from __future__ import annotations

import argparse
import fnmatch
import hashlib
import os
import re
import shlex
import stat
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import List, Tuple

DEFAULT_EXCLUDES = [".git", "out", "dist", "__pycache__", ".venv", "venv", "node_modules", ".env",
                    "*.pyc", ".DS_Store", ".idea", ".pytest_cache"]

# Key-shaped strings that GitHub push protection (and other scanners) will block. Refuse to package them.
SECRET_PATTERNS = {
    "New Relic user key": r"NRAK-[A-Z0-9]{20,}",
    "New Relic license key": r"\b[0-9a-f]{36}" + "NR" + r"AL\b",  # split so scanners don't flag this file
    "AWS access key id": r"\b(?:AKIA|ASIA)[0-9A-Z]{16}\b",
    "GitHub token": r"\bgh[pousr]_[A-Za-z0-9]{30,}",
    "private key": "-----" + r"BEGIN [A-Z ]*PRIVATE KEY" + "-----",
}

OPEN_VSCODE = r'''if command -v code >/dev/null 2>&1; then
  code . </dev/null >/dev/null 2>&1 || true
elif [ -d "/Applications/Visual Studio Code.app" ]; then
  open -a "Visual Studio Code" . || true
else
  echo "VS Code 'code' command not found. Open $(pwd) yourself (VS Code: Ctrl/Cmd+Shift+P > Shell Command: Install 'code' command in PATH)."
fi'''


def collect(src: Path, excludes: List[str]) -> Tuple[List[Path], List[Tuple[Path, str, bool]]]:
    dirs, files = [], []
    for dirpath, dirnames, filenames in os.walk(src):
        rel_dir = Path(dirpath).relative_to(src)
        dirnames[:] = sorted(d for d in dirnames if not any(fnmatch.fnmatch(d, p) for p in excludes))
        for d in dirnames:
            dirs.append(rel_dir / d)
        for fn in sorted(filenames):
            if any(fnmatch.fnmatch(fn, p) for p in excludes):
                continue
            path = Path(dirpath) / fn
            try:
                text = path.read_text(encoding="utf-8")
            except UnicodeDecodeError:
                print(f"skipping binary file {path}", file=sys.stderr)
                continue
            if text and not text.endswith("\n"):
                text += "\n"
            executable = bool(path.stat().st_mode & stat.S_IXUSR) or path.suffix == ".sh"
            files.append((rel_dir / fn, text, executable))
    return dirs, files


def find_secrets(files: List[Tuple[Path, str, bool]]) -> List[str]:
    hits = []
    for rel, text, _x in files:
        for no, line in enumerate(text.splitlines(), 1):
            for label, rx in SECRET_PATTERNS.items():
                if re.search(rx, line):
                    hits.append(f"{rel}:{no}: looks like a {label}")
    return hits


def _delimiter(n: int, text: str) -> str:
    base, k = f"__NRFILE_{n:03d}__", 0
    lines = set(text.splitlines())
    delim = base
    while delim in lines:
        k += 1
        delim = f"{base}{k}"
    return delim


def build_full(name: str, dirs: List[Path], files: List[Tuple[Path, str, bool]]) -> str:
    outer = "__BOOTSTRAP_" + hashlib.sha1(name.encode()).hexdigest()[:8].upper() + "__"
    q = lambda p: shlex.quote(p.as_posix())
    out = [
        "#!/usr/bin/env bash",
        f"# {name} bootstrap, generated {datetime.now(timezone.utc):%Y-%m-%d} ({len(files)} files).",
        "# Most reliable: save this as bootstrap.sh, then run:  bash bootstrap.sh [target-dir]",
        "# Or paste the whole thing into a bash/zsh terminal. It creates ./" + name + " and opens VS Code.",
        "# Re-run into an existing non-empty folder with:  FORCE=1 bash bootstrap.sh",
        f'bash -s -- "${{1:-{name}}}" <<\'{outer}\'',
        "set -euo pipefail",
        'ROOT="$1"',
        'if [ -d "$ROOT" ] && [ -n "$(ls -A "$ROOT" 2>/dev/null)" ] && [ "${FORCE:-0}" != "1" ]; then',
        '  echo "Refusing to write into non-empty $ROOT (use FORCE=1 to overwrite)." >&2; exit 1',
        "fi",
        'mkdir -p "$ROOT" && cd "$ROOT"',
    ]
    if dirs:
        out.append("mkdir -p " + " ".join(q(d) for d in dirs))
    manifest = []
    for i, (rel, text, _x) in enumerate(files, 1):
        manifest.append(f"{hashlib.sha256(text.encode('utf-8')).hexdigest()}  {rel.as_posix()}")
        if not text:
            out.append(f": > {q(rel)}")
            continue
        if outer in text.splitlines():
            raise SystemExit(f"{rel} contains the line {outer}; change the outer delimiter")
        delim = _delimiter(i, text)
        out += [f"cat > {q(rel)} <<'{delim}'", text[:-1], delim]  # heredoc adds the final newline back
    execs = [q(rel) for rel, _t, x in files if x]
    if execs:
        out.append("chmod +x " + " ".join(execs))
    out += [
        'if command -v sha256sum >/dev/null 2>&1; then SHA="sha256sum"; '
        'elif command -v shasum >/dev/null 2>&1; then SHA="shasum -a 256"; else SHA=""; fi',
        'if [ -n "$SHA" ]; then',
        "  if $SHA -c --quiet <<'__MANIFEST__'; then echo \"Verified $(pwd): " + str(len(files)) + " files OK\";",
        *manifest,
        "__MANIFEST__",
        '  else echo "WARNING: files above differ from the original (paste truncated?). Save as a file and run with bash instead." >&2; fi',
        "fi",
        OPEN_VSCODE,
        'echo "Done: $(pwd)"',
        outer,
        "",
    ]
    return "\n".join(out)


def build_skeleton(name: str, dirs: List[Path], files: List[Tuple[Path, str, bool]]) -> str:
    q = lambda p: shlex.quote(p.as_posix())
    lines = [
        "#!/usr/bin/env bash",
        f"# {name}: create the folder structure with EMPTY files, then open VS Code. Paste or run with bash.",
        f'bash -s -- "${{1:-{name}}}" <<\'__SKELETON__\'',
        "set -euo pipefail",
        'mkdir -p "$1" && cd "$1"',
    ]
    if dirs:
        lines.append("mkdir -p " + " ".join(q(d) for d in dirs))
    for i in range(0, len(files), 8):
        lines.append("touch " + " ".join(q(r) for r, _t, _x in files[i:i + 8]))
    execs = [q(r) for r, _t, x in files if x]
    if execs:
        lines.append("chmod +x " + " ".join(execs))
    lines += ["find . -type f | sort", OPEN_VSCODE, "__SKELETON__", ""]
    return "\n".join(lines)


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("src", help="project folder to package")
    ap.add_argument("--name", required=True, help="default folder name the script creates")
    ap.add_argument("--out", default="bootstrap.sh")
    ap.add_argument("--skeleton", help="also write a folders-and-empty-files script here")
    ap.add_argument("--exclude", action="append", default=[], help="extra glob to skip (repeatable)")
    ap.add_argument("--allow-secrets", action="store_true", help="package key-shaped strings anyway (not recommended)")
    args = ap.parse_args()
    src = Path(args.src).resolve()
    dirs, files = collect(src, DEFAULT_EXCLUDES + args.exclude)
    secrets = find_secrets(files)
    if secrets and not args.allow_secrets:
        print("Refusing to build: these lines look like credentials (git push protection would block them too):",
              *secrets, "Replace them with an empty value or an obvious placeholder like <your-key>.",
              sep="\n  ", file=sys.stderr)
        return 1
    for target, builder in ((args.out, build_full), (args.skeleton, build_skeleton)):
        if not target:
            continue
        path = Path(target)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(builder(args.name, dirs, files), encoding="utf-8")
        path.chmod(0o755)
        print(f"wrote {path} ({path.stat().st_size // 1024} KB, {len(files)} files)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
__NRFILE_028__
chmod +x scripts/find_nr_terraform_repos.sh tools/make_bootstrap.py
if command -v sha256sum >/dev/null 2>&1; then SHA="sha256sum"; elif command -v shasum >/dev/null 2>&1; then SHA="shasum -a 256"; else SHA=""; fi
if [ -n "$SHA" ]; then
  if $SHA -c --quiet <<'__MANIFEST__'; then echo "Verified $(pwd): 28 files OK";
e93f40a204294c9c4719f905729c77edaf9f1000233c4b16db9beef7e73b5d54  .env.example
97776b6b41b84bdf602a513287664b147197e9a6af205b0b4590a76e65dcbddf  .gitattributes
84129ba74cf7c7d6f1eae22ed1b7db097fe4e1b7386b4038080c7c7661fe268d  .gitignore
c9755e3d50022540a4d997301cba1ff10d3bdfa41de705a1e9d99ad9f65bd9fa  Makefile
b8d6e8c28553902ef81af271905c497c8767c0040b85e2495b4b9b6ea3497537  README.md
eec53d814f3f97428c8224988b1453e76f7450629aceb3998f7c6ca8f9f1affe  config/mappings.json
a147baaefb595d0fff3da17f7332583f2b11c16d65bc168f299bce5cb6f43fab  config/signatures.json
c05c687ff76f9a7546543ee397f8a55c0f096562fd1d729180daaa7c09f6f4da  nrmig/__init__.py
cd7de552e5704e810116f272a59392ad4a9ef54ba6f0e15cbccf1ecfbd4b1e7a  nrmig/__main__.py
f84fc591292fd5c3a0a7b1aa6adbf66e05dec269c9bf4890fa2d38548fc41a08  nrmig/apply.py
04dad05015ae198ab586c49c8fc2d54bb2ab5c1016c0e7809a939d10a3a57543  nrmig/cli.py
1c7d07872469667723ae177938153eba2ed1d9e611fb33a68e8a42a2e578ef50  nrmig/config.py
f1cb5005c8cdf43de633f9735a0dfecd12cd62e0678a3b454b9c5d77dcf50061  nrmig/discover.py
7b78cf647ac88e426f5c5ad4511973bfe5b9bc11788fd7c356a9d40c9a4a220f  nrmig/nerdgraph.py
6357aaab321bd76df5f41050cc4bc5432e7d58c68fec90208f557460f3cf40ab  nrmig/nrql.py
d4c3e5e20df70d23b09c87d07b4cf002e0497292aac8c5bf374a6427e20f55df  nrmig/plan.py
32543fa467b439017b62eab1e854420f60498501b1b56b3ffa07ed10bbf28b79  nrmig/tfscan.py
598e7ba2de83a1987f6e9b8b6c4dfc2bb0aed1f8d921b99d5b40f873aab4f9da  nrmig/validate.py
f14dde2d9d9705655a69befe1a6c7faec092477fa5818fe26e0487dbc049bde0  scripts/find_nr_terraform_repos.sh
e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855  tests/__init__.py
4dd1aedb3fbc49b45f8b6fa6a2d1415ee73e119771b069c5d4711de11a8e77e6  tests/test_discover.py
02e73247b91d2efd622daf8ddebb0212a3b81b3016dd8bb20e7e59d317d5adea  tests/test_nrql.py
f2a9620f7d2ef13d045df410bd63f94917d73cdb252d351953211a6545391351  tests/test_tfscan_plan.py
1919d26657e58eca8c753d84218651417291648df8656360a91c7f63ee68ea75  tests/fixtures/terraform/alerts.tf
8988f47bf84957fe85cfe0433f3b90050e6150c0a32ad44089bffd83e3e2f811  tests/fixtures/terraform/dashboards.tf
9157eea5ba36ccb5acb6d48233c77cb44653fd266f94e0cecc2b1205086a51d3  tests/fixtures/terraform/integration.tf
cf17dbfd9eef44ccfc16be881a84af13a3135a0851f840efb7643b9ffb4bb122  tests/fixtures/terraform/dashboards/rds.json
72ed07c238eea3a5be5b8acf0329e10d1a5d70029abff3fd928084190365e71c  tools/make_bootstrap.py
__MANIFEST__
  else echo "WARNING: files above differ from the original (paste truncated?). Save as a file and run with bash instead." >&2; fi
fi
if command -v code >/dev/null 2>&1; then
  code . </dev/null >/dev/null 2>&1 || true
elif [ -d "/Applications/Visual Studio Code.app" ]; then
  open -a "Visual Studio Code" . || true
else
  echo "VS Code 'code' command not found. Open $(pwd) yourself (VS Code: Ctrl/Cmd+Shift+P > Shell Command: Install 'code' command in PATH)."
fi
echo "Done: $(pwd)"
__BOOTSTRAP_0C8A5CD7__
