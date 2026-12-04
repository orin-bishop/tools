# Ownership rules

This folder is where you tell the tool how to decide **which team owns what**. Edit the files here;
no code changes needed. Run `python3 -m nr_discovery ownership --run-dir <run>` (or `build`) to apply them.

Tags would be the best signal, but few exist yet, so ownership comes from naming, services, accounts,
explicit decisions, and the links between objects. Every decision keeps its evidence.

## Files

| File | What it holds |
| --- | --- |
| `teams.csv` | The team registry (the list you will get from the other side). Columns: `team_id`, `team_name`, `aliases` (separate with `;`), `contact`, `notes`. Any team a rule produces is matched to this list by id, name, or alias. Teams that are not in it are flagged `OWNER_NOT_IN_REGISTRY`. Empty file = no validation. |
| `rules.json` | Weights, thresholds, and **naming rules** (regex with a `(?P<team>...)` group, or a fixed `"team"`). Includes the optional tag rule used once tags exist. |
| `services.csv` | **Services by team.** A service, app, or entity name found in a condition's name or NRQL query, or in any object's name, points to a team. Columns: `service`, `match_type` (`contains`, `exact`, `prefix`, `regex`), `team`, `applies_to` (optional, for example `condition;policy`), `weight` (optional), `note`. |
| `accounts.csv` | Default owner for everything in an account. Use it when a team has its own account. Weak on purpose (weight 20). |
| `overrides.csv` | Explicit decisions. Always win (weight 100). Match by `object_id`, or by exact `name` if the id is blank. |

## How a decision is made

1. **Direct signals** per object, each with a weight: override 100, workflow filter on a team tag 80,
   entity tag 80, naming rule 60, service match 50, account default 20.
2. **Links carry ownership.** A condition inherits its policy's owner (40). A policy with no strong signal
   takes the team most of its conditions point to (30). A workflow that routes only one team's policies is
   that team's (45). A muting rule that mutes only one team's alerts is theirs (45). A channel or destination
   used by one team's workflows is theirs (35).
3. **Strongest team wins.** If two different teams are within `conflict_margin` (default 5 points), the object
   is a **conflict** (`owner_team = unresolved`) and a person decides. Nothing is silently picked.
4. **Shared objects.** A workflow, channel, or destination used by two or more teams is **shared**. Its owner is
   kept only if a confident rule named one; otherwise `owner_team = shared`. `used_by_teams` lists everyone
   affected, so changes can be reviewed with all of them.

Confidence is `high` at 70 or above, `medium` at 40 or above, otherwise `low`.

## Statuses

| Status | Meaning |
| --- | --- |
| `owned` | One team clearly wins. |
| `shared` | Used by more than one team (or a filter names several teams). |
| `conflict` | Teams tie. Add an override or a more specific rule. |
| `unowned` | No rule or link found a team. Add a rule or an override. |

## Typical workflow

1. Drop the team list into `teams.csv`.
2. Set the naming rule in `rules.json` to your real convention; add `services.csv` rows for the big services.
3. Run `build`, open the **Ownership** section of the report, and look at conflicts and unowned objects first.
4. Fix them with rules (better) or `overrides.csv` rows (one-offs), rerun, and repeat until it is quiet.
5. Send each team its own file from `<run>/ownership/by_team/<team>.csv` to confirm.

## Outputs

- `<run>/ownership/ownership.csv`: one row per object with owner, confidence, status, evidence, candidates, used-by.
- `<run>/ownership/by_team/<team>.csv`: each team's objects, plus objects it uses but does not own.
- `<run>/relationships.csv`: every link (policy contains condition, workflow routes policy, workflow notifies
  channel, channel delivers via destination, muting rule mutes policy), with the owner on each end and a
  `cross_team` flag.
- `<run>/ownership/summary.json`: counts, which signals do the work, registry gaps.
