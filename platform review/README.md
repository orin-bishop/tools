# platform-review-rules

The platform team's automated pull request checks, in one versioned repo.
Every product repo pins a tag of this repo and gets the same checks on
laptops (pre-commit) and in CI (GitHub Actions). Changing a rule means one
pull request here and a tag; repos pick it up through a weekly update PR.

Automation handles the mechanical checks so reviewers can spend their time on
intent and risk. **A person from CODEOWNERS approves every merge.** Nothing in
here approves or merges anything.

## What runs where

| Check | What it catches | Laptop (pre-commit) | CI on the PR |
|---|---|---|---|
| `harness-lint` | Harness YAML that does not parse; spacing and indentation (yamllint); invalid or duplicate identifiers; schema errors (when a schema is vendored); team Rego policies | Yes (Rego only if conftest is installed) | Yes, Rego required |
| `harness-template-version` | A template's behaviour changed but its `versionLabel` did not | Yes | Yes |
| `harness-template-impact` | Lists which pipelines in the repo pick up a template change | | Sticky PR comment |
| `harness-dry-run` | Pipelines Harness itself rejects (missing templates, connectors, inputs) | | Opt-in, advisory |
| `naming-lint` | File and folder names that break the team convention | Yes | Yes |
| `pii-scan` | Emails, phone numbers, SSNs, card numbers (masked in output) | Warn | Warn |
| `review-docs` | Keeps `REVIEW.md` and Copilot instructions in step with the team review rules | Yes | Yes |
| `pr-hygiene` | PR title without a ticket key, empty description, very large PRs | | Yes |
| gitleaks, ruff, pre-commit-hooks | Secrets, Python style, whitespace, large files, private keys | Yes | Yes |

The Rego policies in `src/platform_review_rules/policy/harness/` are written
so the same files can be loaded into Harness Policy as Code, which then
enforces them inside Harness on save or on run.

## Set up a repo

From a checkout of this repo (or with `scaffold.py` copied anywhere):

```bash
python3 scaffold.py consumer path/to/repo \
  --rules-repo https://github.com/<org>/platform-review-rules \
  --rev v1.0.0 \
  --owners @<org>/platform-team
```

It writes these files and skips any that already exist (`--force` overwrites,
`--dry-run` shows the plan, `--only` picks groups):

| Group | Files |
|---|---|
| `precommit` | `.pre-commit-config.yaml` (or adds the team hooks to yours), `.review-rules.yaml` |
| `workflows` | `.github/workflows/review-checks.yml`, `pr-hygiene.yml`, `review-rules-update.yml` |
| `ai` | `REVIEW.md`, `.github/copilot-instructions.md`, `.github/instructions/*.instructions.md` |
| `github` | `.github/pull_request_template.md`, `.github/CODEOWNERS`, `.github/rulesets/review-checks.json` |

Then, in that repo:

```bash
pip install pre-commit
pre-commit install
pre-commit autoupdate                 # newest versions of the third-party hooks
pre-commit run --all-files            # first run; fix or note what it finds
```

And once per repo on GitHub:

1. If this rules repo is private, add a read-only token for it as the secret
   `REVIEW_RULES_TOKEN` (a fine-grained token or GitHub App token with
   contents read on this repo only).
2. Apply the branch ruleset (requires a code owner approval plus the
   `pre-commit` and `pr-hygiene` checks):
   `gh api --method POST repos/<org>/<repo>/rulesets --input .github/rulesets/review-checks.json`
3. Optional Harness dry run: secret `HARNESS_API_KEY` (a service account with
   view access only), variables `HARNESS_ACCOUNT_ID` and `HARNESS_DRY_RUN=true`.

### On laptops

`pre-commit install` is all most people need. For the Rego policies to run
locally too, install conftest (`brew install conftest`, or a release binary
from the conftest GitHub page). Without it, `harness-lint` prints a warning
and CI still runs the policies.

The hooks only look at staged files, so a commit takes a second or two.
Skipping a hook in an emergency: `SKIP=harness-lint git commit ...` (CI will
still run it).

## Change a rule

1. Edit the rule:
   - naming, PII, PR title and size, which review docs to write:
     `src/platform_review_rules/defaults.yaml`
   - Harness conventions (identifier pattern, required tags, production
     pattern, template pinning): the CONVENTIONS block at the top of
     `src/platform_review_rules/policy/harness/*.rego`
   - new Harness rule: add a `deny` (blocks) or `warn` rule in the same file
     and a test in `tests/policy/`
   - spacing and indentation: `src/platform_review_rules/yamllint.yaml`
   - what AI and human reviewers should look for:
     `src/platform_review_rules/review_rules/*.md`
2. Run the tests: `pytest` and
   `conftest verify --policy src/platform_review_rules/policy --policy tests/policy`.
3. Rebuild the scaffold: `python3 scripts/build_scaffold.py` (CI fails if you
   forget).
4. Bump `__version__` in `src/platform_review_rules/__init__.py`, add a
   `CHANGELOG.md` entry, merge, and tag the merge commit `vX.Y.Z` (CI checks
   the tag matches the version).
5. Each repo's `review-rules-update` workflow opens a PR moving it to the new
   tag on Monday, or run it by hand from the Actions tab.

A repo that needs something different sets it in its own
`.review-rules.yaml` rather than forking the rules. Maps merge with the team
defaults; a list replaces the default list.

Roll out new blocking rules as `warn` first, then switch to `deny` in a later
release once repos are clean.

## Harness specifics

- **Identifiers**: Harness's own format (letters, digits, `_`, `$`, not
  starting with a digit) is always checked. The team convention
  (lower snake case) is a Rego rule you can change.
- **Template versions**: `harness-template-version` compares each changed
  template with the base branch. If anything other than name, description,
  tags or icon changed, `versionLabel` must change too. The impact comment
  then shows which pipelines are pinned to which version.
- **Unpinned templates**: by default every `templateRef` must pin a
  `versionLabel`. Set `require_template_version_pin := false` in the Rego
  files if your team prefers to follow stable versions.
- **Schema**: Harness publishes JSON schemas in the `harness/harness-schema`
  repo. Vendor a pinned copy with
  `python3 scripts/update_harness_schema.py --ref <tag-or-commit>` and commit
  the result. Pilot it on a few repos first: the schema is large and can lag
  behind new Harness features, so turn it off per repo
  (`harness: {schema_check: false}`) if it reports false errors.
- **Dry run**: calls Harness's pipeline dry-run API for changed pipelines. It
  sends the YAML to your Harness account only. Confirm the API key header
  (`x-api-key`) against your Harness account's API docs before relying on it.
- **Policy as Code**: in Harness, create a policy from each `.rego` file and a
  policy set on the Pipeline entity (On Save or On Run). Harness acts on
  `deny`; `warn` rules only show up in conftest.

## AI review (optional)

`REVIEW.md` is read by Claude Code Review, and `.github/copilot-instructions.md`
plus `.github/instructions/*.instructions.md` by GitHub Copilot code review.
Both are generated from `review_rules/*.md` by the `review-docs` hook; a repo
adds its own notes outside the generated block. Turn an AI reviewer on only
after your org admin approves it. Its comments are suggestions for the human
reviewer, never the approval.

## Development

```bash
pip install -e ".[test]" ruff
pytest
ruff check . && ruff format --check .
conftest verify --policy src/platform_review_rules/policy --policy tests/policy
python3 scripts/build_scaffold.py --check
```

Layout:

```
src/platform_review_rules/   hooks and CLIs (Python), defaults, yamllint config
  policy/harness/            Rego policies (conftest and Harness Policy as Code)
  review_rules/              review instructions for people and AI reviewers
  schemas/                   vendored Harness JSON schema (optional)
consumer-template/           files scaffold.py writes into product repos
scripts/                     schema updater, scaffold builder and template
tests/                       pytest suite, Rego tests, Harness YAML fixtures
scaffold.py                  generated: one file that recreates all of the above
```
