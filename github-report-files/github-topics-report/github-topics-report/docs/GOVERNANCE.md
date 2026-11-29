# Keeping the program's repo list maintained

## The problem, and the design stance

Repo creation can't be blocked: GitHub is shared by many programs and we don't own the org-wide
settings. Any label that depends on people remembering will decay. So this design assumes people
forget, and makes three things true instead:

1. **Labelling is cheap**: it's set centrally by API, never by touching a repo (no file, no PR).
2. **Misses are visible**: every week, new unlabelled repos are listed with their age and likely owner.
3. **Fixing a miss is one approval**: not a ticket per repo.

It does **not** prevent an unlabelled repo from being created. It makes sure we notice within days
and can fix it in minutes. Prevention is a later phase (see the end), and this gives us the numbers to justify it.

## For leadership: what is asked, what it costs

| Ask | Why |
|---|---|
| Name a **registry owner** for the program | Someone accountable for the coverage number |
| Adopt the **policy** below | Gives the weekly report a rule to measure against |
| Name an **approver group** (2-3 people) | Approves the weekly label plan; ~15 min/week |
| An **org owner** creates the `program` / `team` properties | One-time; needs org-level rights we don't have |
| A **service account / GitHub App** owns the tokens | So it doesn't depend on one person's credentials |

**Cost to engineering teams: none by default.** Nobody has to edit a repo. Teams can *optionally* label
their own repos (see "Self-service" below).

## Five layers

| Layer | What happens | Where it lives |
|---|---|---|
| **Prevent** *(later)* | New repos get the label at creation | Repo templates, Backstage scaffolder, creation pipeline |
| **Detect** | Weekly scan finds unlabelled repos, tiered by age, with likely owner | Report pipeline: `New / Overdue / Backlog` |
| **Correct** | High-confidence repos are proposed for labelling; a person approves; it applies | Backfill pipeline: plan, approve, apply |
| **Report** | Coverage % and trend, per team and overall | Confluence page + weekly email |
| **Encourage** | Labelled repos unlock shared standards (rulesets that target by property: branch protection, required workflows, release conventions) | GitHub rulesets (future ticket) |

The last one matters: a label people *want* (because it gets them standard protections and releases for free)
survives much better than one they're told to add.

## Proposed policy

> Every repository created for this program on or after **`<policy start date>`** carries the program's
> `program` and `team` properties within **14 days** of creation. Repositories created earlier are the
> *backlog* and are labelled in bulk by the program, not by the individual teams.

Set `settings.governance.policy_start` and `grace_days` in `config/teams.yml`. The report then classifies every
unlabelled repo as:

| Tier | Meaning | Action |
|---|---|---|
| **new** | Inside the grace period | Listed with its likely owner; high-confidence repos auto-proposed for labelling |
| **overdue** | Past the grace period, created after the policy start | Escalated: listed separately, owner contacted |
| **backlog** | Created before the policy start | Burned down in bulk with `--limit`, tracked on the trend |

Age comes from the repo's creation date, so the tiers need no stored state and can't drift.

## Operating rhythm

| When | Who | What | Time |
|---|---|---|---|
| **Weekly** | Approvers | Read the email. Run the backfill pipeline with `INCLUDE_CANDIDATES=high`, review `backfill_plan.csv`, approve. Chase the **overdue** list using the "likely owners" column. Move confirmed non-members to `exclude:`. | ~15 min |
| **Monthly** | Registry owner | Look at the coverage trend with the program lead. | ~10 min |
| **Quarterly** | Registry owner + org owner | Review the team list, allowed property values, and exclusions. Decide whether it's time to move to prevention. | ~30 min |

Set the email to `EMAIL_MODE=on_drift` so nobody gets a report when there is nothing to do.

## What is still manual (honestly)

- The weekly approval.
- Resolving `conflict` and `differs` rows: a repo that looks like two teams, or already has a different value.
  The tooling never guesses and never overwrites an existing value unless asked.
- Maintaining `exclude:` for repos that look like ours but aren't.
- Changing allowed property values when a team is added or renamed (an org-owner action).

Everything else (finding repos, scoring, tiering, proposing, applying, trending) is automated.

## KPIs leadership can track

| KPI | Source |
|---|---|
| **Coverage, known**: labelled / known program repos | `coverage.pct_known` |
| **Coverage, estimated**: includes likely-but-unlabelled repos | `coverage.pct_estimated` |
| **Overdue count** (target: 0) | `governance.unlabelled.overdue` |
| **New unlabelled per week**: the leak rate | `governance.unlabelled.new` |
| **Backlog burn-down** | `governance.unlabelled.backlog` over time |

These are on the Confluence page and in the email, with a trend once history is persisted
(`PERSIST_HISTORY=true`; stored on a `report-state` branch of the info-reports repo, no extra infrastructure).

## Roles

| Role | Responsibility |
|---|---|
| **Registry owner** | Accountable for coverage; owns `config/teams.yml`, the policy, the monthly review |
| **Approvers** | Weekly plan approval; chase overdue repos |
| **Team leads** | Say yes/no when asked "is this repo yours?"; optionally label their own repos |
| **Org owner / platform** | Owns the property schema and allowed values; grants token permissions |
| **Pipeline owner (+ a named backup)** | Keeps the pipelines running; the code has 130+ tests to make that safe |

## Shared-org rules (other programs use this GitHub org)

- Keep property names **generic** (`program`, `team`) so other programs can adopt the same mechanism later.
- Keep them **optional**. Do **not** mark them required or require explicit values: that would change repo creation for every program.
- Never touch repos outside the program: the backfill only acts on repos the manifest or the report ties to a configured team, and skips orgs it wasn't told to scan.
- Offering the mechanism to other programs is a low-cost way to make it org-standard and lower the odds of it being questioned.

## Self-service vs central editing

| | Central only (`org_actors`) | Repo admins can edit (`org_and_repo_actors`) |
|---|---|---|
| Authority | Strong: one place decides | Looser: teams can change their own |
| Manual load | Approvers do the labelling | Teams label their own repos; approvers only backstop |
| Safety net | n/a | `differs` rows show edits that contradict the registry; never auto-overwritten |

**Recommendation:** start central. Enable self-service for teams that ask, since the pipeline already treats
a conflicting edit as something to review rather than overwrite.

## Risks and mitigations

| Risk | Mitigation |
|---|---|
| Heuristics label a repo that isn't ours | Default is high-confidence only; plan is human-approved; evidence is in the CSV; `exclude:` stops repeats |
| Repo has no obvious owner | "Likely owners" (recent committers) in every row; escalate via the overdue list; archive if abandoned |
| Someone changes a label by hand | Reported as `differs`; never silently overwritten |
| A write token is misused | Separate write token used only by the approval-gated pipeline; hash-gated apply; `--limit` for first runs |
| The one person who built it leaves | This document, README, 130+ tests, a named backup owner |
| Email fatigue | `on_drift` mode; only high/medium shown; tiers separate urgent from backlog |
| The report quietly stops running | Trend page shows the last run date; owners get no email only if nothing needs action |

## Path to prevention (phase B and C)

The weekly loop is the safety net. Prevention removes the need for it:

1. **Phase A (now):** detect, correct, report. Zero ask of engineering teams.
2. **Phase B:** repo templates and the Backstage scaffolder set the property at creation, so most new repos arrive labelled.
3. **Phase C:** repo creation goes through a pipeline (the end state you described). This needs org-level agreement.

Use the data to decide when to move: if the share of **new repos arriving unlabelled** stays high for two
quarters, or **overdue** never reaches zero, that is the evidence for phase B/C. If coverage sits near 100% with
little weekly effort, the safety net is enough and prevention can wait.
