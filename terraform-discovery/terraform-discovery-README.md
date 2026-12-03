# Terraform discovery

Finds every Terraform **module** and **provider** (and the version or `ref=` each one is pinned to) across a list of GitHub repos, and writes a report. Built to run as a Harness pipeline. Discovery only: it reads, it never changes a repo.

## What it reports

One row per finding. Every row carries the repo link, the file link (to the exact line, at the scanned commit), and the version:

| Finding (`kind`) | What it is | `version` column | Extras |
|---|---|---|---|
| `module` | a `module "x" { source = ... }` call | registry: the `version` constraint. git: the `ref`. local: blank | `source` (normalised), `ref`, `pin_type`, `registered` |
| `provider` | `required_providers` entry, or a `provider` block with none, or a lock-file-only provider | the constraint (`~> 5.0`) | `locked_version` from `.terraform.lock.hcl` |
| `terraform` | `required_version` | the constraint | |
| `ref` | any other `ref=` in a `.tf` file: commented-out lines, text in strings, files that failed to parse | the ref | `notes` says why it is not a module row |

`pin_type`: `tag`, `sha`, `branch-or-other`, `unpinned` (git, no ref = default branch), `exact`, `range`, `local`, `dynamic`, `n/a`.

`source` is normalised so the same module is one identity however it is written: `git::https://github.com/org/repo.git//aws/s3?ref=v1`, `github.com/org/repo//aws/s3?ref=v1` and `git@github.com:org/repo.git//aws/s3?ref=v1` all become `github.com/org/repo//aws/s3`. Local modules become `local:<org>/<repo>/<path in repo>`, resolved from the calling file's directory, so `../../modules/x` from two different stacks is one module.

`examples/sample_out/` is a real run over the fake `acme` fixture repos in `tests/fixtures`. Open its `report.html` to see the format before pointing this at your repos.

### Output files (`out/`)

| File | For |
|---|---|
| `report.html` | people. Needs-attention list, module catalog (versions in use, drift), every module call, providers, `ref=` leftovers, scan problems. Filterable tables. |
| `terraform_inventory.csv` | everything, one row per finding |
| `modules.csv`, `providers.csv`, `refs_other.csv` | the same rows, split by kind |
| `modules_summary.csv`, `providers_summary.csv` | one line per module / provider: call sites, repos, versions in use |
| `unregistered_modules.csv`, `modules_unregistered.yml` | modules not on the module list; the YAML is ready to paste into `config/modules.yml` |
| `problems.csv` | fetch failures, parse errors, repos with no `.tf` |
| `terraform_inventory.json` | all of it, for other tooling |
| `summary.env` | headline counts, read by the Harness step |

## The module list ("things to check")

`config/modules.yml` is the list of known modules. The report **always lists every module it finds**; the list only drives the `registered` column and the "not on the module list" section. Anything found that matches no entry is written to `out/modules_unregistered.yml` with `owner` blank and `status: needs_review`, so the list grows as discovery runs. It is not edited automatically: review, fill in an owner, paste it in (or open a PR from the pipeline, see "Not done yet").

`match` is the canonical source with `*` wildcards, e.g. `github.com/org/terraform-modules//*` for a whole modules repo. `track_local: false` stops repo-private `./modules/x` calls being flagged; `ignore:` patterns are never flagged. Set `FAIL_ON_UNREGISTERED=true` to make the pipeline fail when something is not on the list (default: report only).

## Which repos

In order of precedence:

1. `--repos-file` / `REPOS_FILE`: a local manifest.
2. `--manifest-repo` + `--manifest-path` / `MANIFEST_REPO`, `MANIFEST_PATH`: a manifest in a GitHub repo (the repo-list repo).
3. `--org` / `GH_ORGS`: list the org(s). With `--program`, only repos whose org custom property `program` (configurable) matches.

Manifest layout is **detected**, not assumed: a list of repos, a list of repo objects, or team to repos (a list, or `{repos: [...]}`), optionally with `program`/`team` keys. Repos can be `org/repo`, a GitHub or SSH URL, or a bare name (with `--default-org`). **Check the "repos to scan" line on the first run against your real manifest.** If the layout is not recognised the run fails and lists the top-level keys instead of reporting nothing.

`PROGRAM` blank = all programs; every row has a `program` column to slice by. With a manifest, `PROGRAM` filters on the manifest's `program` field. Use `LIMIT=5` for a first run.

## Running it

```bash
pip install pyyaml                      # the only dependency; git must be on PATH
export GITHUB_TOKEN=...                 # read-only: contents on the repos in scope
python3 scripts/tf_discovery.py run --repos-file repos.json --default-org my-org
open out/report.html
```

Stages can run alone: `repos` (resolve and print the list), `fetch`, `scan` (re-scan existing checkouts without cloning again). Every flag has an environment variable; `--help` shows them. Exit codes: 0 ok, 1 nothing fetched/scanned, 2 configuration or API error, 3 module-list gate failed.

## Harness

`harness/terraform_discovery.yaml`: one CI stage with a Run step that installs PyYAML and runs the scanner, plus a placeholder publish step. Replace every `REPLACE_`: project/org ids, the Git connector for the repo holding this project, a Docker connector, the secret name for the token, and the publish step. It is **not validated against a live Harness account**.

## How it works, and why

- **Fetch**: shallow, blob-less, *sparse* `git clone` of only `*.tf` and `.terraform.lock.hcl` per repo. API-per-file reads would hit the REST rate limit at this scale (hundreds of files per repo). The token goes to git through environment variables, never on the command line or in URLs.
- **Parse**: a purpose-built HCL reader (comments, quoted strings with `${}` interpolation, heredocs, CRLF/BOM). No Terraform binary and no `terraform init`, so nothing is downloaded or executed and modules are never resolved. A file that fails to parse is reported as a problem and its `ref=` lines are still captured by a text scan, so nothing is silently missed.
- **`.terraform/` directories are skipped.** If anyone committed `.terraform/modules`, scanning it would double-count every module.

## Limits to know about

- `.tf` only. `*.tf.json`, Terragrunt (`terragrunt.hcl`) and `.tfvars` are not scanned.
- A module whose `source` is built from variables or expressions is reported as `dynamic`; its `ref=` is extracted from the text where visible, but it cannot be resolved or matched to the module list.
- `locked_version` exists only where `.terraform.lock.hcl` is committed next to the code (module directories usually have none).
- Only the default branch of each repo is scanned. Open PRs and other branches are not.
- It reports what is pinned, not what is newest. "Latest available version" would need calls to `registry.terraform.io` or each module repo's tags; deliberately left out (no third-party sites). Easy to add if approved.
- Credentials embedded in a source URL (`https://user:token@...`) are redacted in every output. Treat any repo that has them as needing a secret rotation.
- CSV cells that start with `=`, `+`, `-` or `@` get a leading `'` so Excel cannot treat a constraint like `= 1.2.3` as a formula. Use the JSON for exact values.

## Not done yet

- Opening a PR against `config/modules.yml` with `modules_unregistered.yml` automatically.
- Trending between runs (this run vs last run): persist `terraform_inventory.json` and diff it.
- Publishing: the Harness publish step is a placeholder.

## Tests

```bash
cd tests && python3 -m unittest discover -s .
```

47 tests: parser edge cases, source classification, the fixture repos, manifest layouts, a mock GitHub API (pagination, token host guard), and full runs against real local git remotes. Not covered: a live GitHub org and a live Harness run, since neither is reachable from where this was built.
