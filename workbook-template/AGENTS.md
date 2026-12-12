# AGENTS.md: Harness step-template workshop (Via Logic LLC)

**Internal use only.** Read this first, then the `HANDOFF.md` of the project you are working on.
Assume you remember nothing from earlier conversations: everything you need is in this repo.

## What this repo is
Each folder under `projects/` is one reusable **Harness step template** (Harness.io, the CI/CD platform):
a YAML file with an inline bash + Python script, used as one step in a pipeline. A project builds a CD/Custom variant
(ShellScript step), a CI variant (Run step), or both, from ONE script written once in `maintainer/body.sh`.
`./bootstrap.sh new <name>` stamps out a new project from `skeleton/`. `projects/workbook-publish` is the first real one:
it turns pipeline files (CSV, TSV, TXT, HTML, S3) into one Excel workbook with an Overview and a Table of Contents tab.

## Commands (run from the repo root)
```bash
./bootstrap.sh new <name> [--stage both|cd|ci] [--title "Words"] [--prefix XX]   # new project, built and verified
./bootstrap.sh build  [name]       # regenerate the YAML from maintainer/body.sh + SPEC
./bootstrap.sh verify [name]       # regression checks (all projects when no name)
./bootstrap.sh list                # versions, stage variants, leftover TODO markers
bash tests/selftest.sh             # run after changing bootstrap.sh or skeleton/
```
Needs bash, python3 and PyYAML. No network. If the executable bit was lost, run `chmod +x bootstrap.sh` or use `bash bootstrap.sh`.

## The user, and how to work with them
- Their messages read as **dictated** (speech to text): expect typos and run-ons. "Harness" always means Harness.io, not a test harness.
- They want things **thought through, not slop**, and they dislike heavy footprints: no pile of scripts, no engine, no manifest
  files. A first attempt at workbook-publish (a Python engine + manifest + tests) was rejected for exactly this. Keep logic inside
  the one YAML a pipeline imports.
- They want **sensible defaults** and not to be prompted for every option. Optional inputs carry defaults; extras go behind one
  optional input (see workbook-publish `WB_OPTIONS`).
- **Do not assume how their pipelines work.** Ask which stage types they use (CD/Custom, CI, both), what runs before and after the
  step, and where files live. Inputs should be the step's own env variables, close to the values the pipeline already has.
- If a request is ambiguous and a wrong guess is expensive, ask one short question. If it is cheap to redo, choose, say what you
  chose, and move on. Open questions are listed in each project's HANDOFF.md: ask, do not guess.
- Earlier work for them (same conventions): a send-email step-template pair, a New Relic deployment-marker template, a
  "harness-audit" scanner. Chats: claude.ai/chat/736e39f0-d2ed-43cb-be6a-b701e260dd75 (send-email),
  claude.ai/chat/96eb4680-0dbf-4edf-aae4-9eab28e7ceb6 (template inventory).

## Via Logic rules (org admin instructions)
Connected accounts must be `vialogicllc.com` corporate accounts; no personal accounts unless an org admin approved. Artifacts and
documents are internal use only, never public. No third-party sites or services beyond what the org admin approved. Anything a
person opens (reports, workbooks) carries an "INTERNAL USE ONLY: Via Logic LLC" banner. Never put credentials in inputs, YAML or
logs: pass secrets by reference (`<+secrets.getValue("id")>`) and never as literal values.

## Conventions every template follows
1. **Two variants, one script.** CD = `ShellScript` step, `shell: Bash`. CI = `Run` step, `shell: Sh`. Both embed the identical
   `body.sh`, so the wrapper must be **POSIX sh**. Python does the real work.
2. **Inputs are env variables.** Required: `<+input>`. Optional: `<+input>.default("x")`. Every template also receives
   `PIPELINE_NAME`, `PIPELINE_BUILD_NUMBER`, `PIPELINE_EXECUTION_URL`, `TRIGGERED_BY` from the pipeline, so output can say where it
   came from. Input names share a short prefix per template (`WB_` for workbook-publish).
3. **Outputs.** `export NAME=...` in the script AND declare it in `SPEC["outputs"]`. Later steps read it as
   `<+execution.steps.STEP_ID.output.outputVariables.NAME>` (CD) or `<+steps.STEP_ID.output.outputVariables.NAME>` (CI).
4. **Never write a Harness expression (angle bracket followed by plus) inside the script.** Harness resolves those before the
   script runs. Keep Python in a quoted heredoc (`<<'PY'`) so the shell expands nothing.
5. **Fail fast and loudly.** Required inputs use `: "${NAME:?NAME is required}"`; Python errors print `ERROR: ...` and exit non-zero.
   Write results to a temp name, then rename, so a failed run never leaves a half-written file.
6. **Document in the YAML header**: inputs, outputs, gotchas, and a copy-paste usage example. `verify` runs that example.
7. **Generated YAML is never hand-edited.** Edit `body.sh` and `SPEC`, run `build`, then `verify`.
8. **Only the standard library plus what the step really needs** (PyYAML for maintainer tools, openpyxl for workbook-publish).
   Nothing is installed from public sources; use the internal package index.

## Definition of done
- `./bootstrap.sh verify` ends with "all N project(s) OK", and `bash tests/selftest.sh` is green if you touched `skeleton/` or `bootstrap.sh`.
- Every new behaviour has a check (`project_checks()` in the project's `verify_templates.py`).
- HANDOFF.md sections 0, 2 and 5 are updated, and every claim in them is something that actually ran.

## Never verified yet (state this plainly, do not paper over it)
Nothing in this repo has been imported into or run by **real Harness**. S3 was only simulated with a stand-in `aws` command.
Workbooks were checked in LibreOffice, not desktop Excel. The scaffold was tested on bash 5.2, not on the bash 3.2 that older Macs
ship. The first real-world run of any template should be treated as a test, and its result written into that project's HANDOFF.md.

## Don't
Rebuild a manifest or engine; claim Harness or Excel testing that did not happen; prompt for every option; publish workbooks or
templates anywhere public; use a non-corporate account; hand-edit generated YAML; add dependencies without asking.
