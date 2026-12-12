# HANDOFF: "@@TITLE@@" Harness step template (v0.1.0)

**Internal use only: Via Logic LLC.** Created @@DATE@@ by `./bootstrap.sh new @@NAME@@`.
Assume the reader remembers nothing. Read `../../AGENTS.md` first (user, org rules, conventions), then this file.
Replace every TODO below, and delete this paragraph once the file is real.

## 0. State
- Stage variants: @@VARIANTS_TEXT@@.
- Status: **SKELETON.** It passes `./bootstrap.sh verify @@NAME@@` but only does the demo job (writes `@@PREFIX@@_TEXT` plus
  pipeline details to a file). The real behaviour has not been written. TODO: update this line as it changes.

## 1. Goal
TODO: one paragraph. What this step does, for whom, what the pipeline already does before and after it, and what the user
asked for in their own words (their messages are dictated, so keep the wording but fix obvious slips).

## 2. Requirements
| # | Ask (user's words) | Status | Where |
|---|---|---|---|
| R1 | TODO | TODO | TODO |

## 3. Contract
The source of truth is `SPEC` in `maintainer/build_yaml.py` (inputs, defaults, outputs, version, header docs). Do not copy
the input table here. Write only what is not obvious from it: formats, units, edge-case behaviour, exit codes. TODO.

## 4. Design decisions (and why)
TODO: each decision with its reason, including options rejected and why. Note anything the user explicitly said they did
not want.

## 5. Verification status
**Verified** (by `maintainer/verify_templates.py`, no Harness needed)
- Both variants render from `body.sh` + `SPEC`, parse, and carry the identical script; no Harness expression inside it.
- The script runs under bash (CD) and POSIX sh/dash (CI): smoke run, every required input failing loudly when missing,
  declared outputs printed, header usage example valid.
- TODO: add what your own `project_checks()` proves.

**NOT verified. Do not claim these until someone has done it**
- Importing the template into **real Harness** and running it in a pipeline (schema acceptance, runtime-input prompts,
  `.default("")` behaviour, output variables reaching the next step, log masking of anything secret).
- Anything that touches real S3, a real network, or real data from the user's pipelines.
- TODO: anything else.

## 6. Next steps (priority order)
1. Ask the user which stage types they use (CD/Custom, CI, or both). Remove the unused variant from `SPEC["variants"]`.
2. Replace the demo block in `maintainer/body.sh`, the inputs/outputs/summary/notes in `SPEC`, and the demo checks in
   `project_checks()`.
3. Import into Harness (account scope, adjust the `templateRef` prefix) and run once against real pipeline files.
4. Bump the version (both places), rebuild, verify, update sections 0, 2, 5 here.

## 7. How to change safely
```bash
cd ../..                                  # repo root
./bootstrap.sh build @@NAME@@             # regenerate the YAML from maintainer/body.sh + SPEC
./bootstrap.sh verify @@NAME@@            # must end with "N/N checks passed"
```
Never hand-edit `templates/*.yaml`; `verify` fails when they differ from a fresh render.
