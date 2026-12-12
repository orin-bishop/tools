# harness-templates

**Internal use only: Via Logic LLC.**

A small workshop for building **Harness step templates** that all share one footprint: a single YAML with an inline bash + Python
script, a CD/Custom variant and a CI variant generated from the same source, and a regression check that needs no Harness.

```
bootstrap.sh              the only entry point: new | build | verify | list
AGENTS.md                 standing rules for any AI or person working here (CLAUDE.md just imports it)
skeleton/                 what `new` copies: body.sh, build_yaml.py, verify_templates.py, HANDOFF.md
projects/
  workbook-publish/       first project: pipeline files -> one Excel workbook (see its HANDOFF.md)
tests/selftest.sh         guards the scaffold itself; run after changing bootstrap.sh or skeleton/
```

## Three commands
```bash
./bootstrap.sh new send-email --stage both     # creates projects/send-email, builds it, proves it passes its own checks
./bootstrap.sh verify                          # every project's regression checks
bash tests/selftest.sh                         # the scaffold's own checks
```
A new project is a working demo, not an empty shell: edit `maintainer/body.sh` (the script) and `SPEC` at the top of
`maintainer/build_yaml.py` (inputs, outputs, docs, version), then `./bootstrap.sh build <name> && ./bootstrap.sh verify <name>`.
The YAML in `projects/<name>/templates/` is what you import into Harness. Everything under `maintainer/` is for maintainers only.

Needs bash, python3 and PyYAML. No network.

## Handing this to another AI
Give it this whole folder and paste:

> Read `AGENTS.md`, then `projects/workbook-publish/HANDOFF.md`. Run `./bootstrap.sh verify` and `bash tests/selftest.sh` and tell
> me the results before changing anything. Then work through section 9 of that HANDOFF.md, asking me about anything it marks as an
> open question instead of guessing.

For a new template, replace the last sentence with: "Create the project with `./bootstrap.sh new <name>`, then read its HANDOFF.md
and fill it in as you go."

## Status
Tested here: bootstrap commands and refusals, all three stage options, repeatable builds, the generic checks against 13 deliberate
sabotages of a generated project, and the self-test against 5 deliberate breaks of the scaffold itself. **Not tested:** real Harness, real S3, desktop Excel, bash 3.2.
