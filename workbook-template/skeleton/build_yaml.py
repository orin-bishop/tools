#!/usr/bin/env python3
"""Generates this project's Harness step template YAML(s) from body.sh + SPEC (below).

    python build_yaml.py      writes ../templates/<slug>-template-cd-custom.yaml / -ci-build.yaml

Edit SPEC and body.sh. NEVER hand-edit the generated YAML: verify_templates.py compares it with a fresh render.
To release a new version: change SPEC["version"] AND VERSION at the top of the Python block in body.sh
(this script refuses to build if they differ).

CD = a ShellScript step (Bash, runs on the delegate) for CD / Custom stages.
CI = a Run step (Sh, POSIX shell) for CI Build stages. Both run the SAME script from body.sh.
"""
import json
import re
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
OUTDIR = HERE.parent / "templates"

# =====================================================================================================
# EDIT THIS: everything that is specific to this template.
# =====================================================================================================
SPEC = {
    "slug": "@@NAME@@",              # file-name stem, kebab-case
    "id": "@@ID@@",                  # Harness identifier prefix -> @@ID@@_CD and @@ID@@_CI
    "title": "@@TITLE@@",            # human name -> "@@TITLE@@ (CD-Custom)"
    "version": "0.1.0",
    "category": "custom",            # tag shown in the Harness template list
    "variants": [@@VARIANTS@@],      # "CD", "CI" or both
    "timeout": "10m",
    "summary": [
        "TODO: one or two lines saying what this step does and for whom.",
        "It does not fetch or transform anything the pipeline already does in earlier steps.",
    ],
    # (name, required?, default for optional inputs, one-line doc)
    #   required -> Harness value <+input>                      (the caller must provide it)
    #   optional -> Harness value <+input>.default("DEFAULT")   (the caller is not prompted unless they want to)
    "inputs": [
        ("@@PREFIX@@_TEXT", True, None, "text to write into the result file"),
        ("@@PREFIX@@_OUTPUT", False, "result.txt", "output file path"),
    ],
    # Exported by body.sh and declared as step outputs. The next step reads them.
    "outputs": [("RESULT_PATH", "absolute path of the file that was written")],
    # Values shown in the header's usage example AND used by verify_templates.py for its smoke run.
    # Must include every required input.
    "usage": {"@@PREFIX@@_TEXT": "Hello from the pipeline"},
    "notes": [
        "Needs python3 where the step runs.",
        "TODO: add the limits and gotchas a caller should know.",
    ],
    "extra_header": "",              # optional free text added to the header comment (file types, option reference...)
}
# =====================================================================================================

# Filled in by Harness for every step, so callers get pipeline context without passing anything.
AUTO = [
    ("PIPELINE_NAME", "<+pipeline.name>"),
    ("PIPELINE_BUILD_NUMBER", "<+pipeline.sequenceId>"),
    ("PIPELINE_EXECUTION_URL", "<+pipeline.executionUrl>"),
    ("TRIGGERED_BY", "<+pipeline.triggeredBy.name>"),
]
SCOPE = {"CD": "CD / Custom stages", "CI": "CI Build stage"}
SUFFIX = {"CD": "cd-custom", "CI": "ci-build"}
WHERE = {"CD": "same delegate: use a delegate selector", "CI": "same CI stage workspace"}
SAFE_DEFAULT = re.compile(r"[A-Za-z0-9_./ -]*")


def filename(spec, variant):
    return "%s-template-%s.yaml" % (spec["slug"], SUFFIX[variant])


def harness_value(required, default):
    if required:
        return "<+input>"
    if default is None or not SAFE_DEFAULT.fullmatch(default):
        raise SystemExit("default %r must use only letters, digits and _ . / space -" % (default,))
    return '<+input>.default("%s")' % default


def input_pairs(spec):
    """[(NAME, harness value)] in the order they appear in the YAML."""
    return [(n, harness_value(req, d)) for n, req, d, _ in spec["inputs"]] + list(AUTO)


def read_body():
    return (HERE / "body.sh").read_text().rstrip("\n")


def script_version(body):
    m = re.search(r'^\s*VERSION\s*=\s*"([^"]+)"', body, re.M)
    return m.group(1) if m else None


def _ind(text, n):
    return "\n".join((" " * n + line) if line.strip() else "" for line in text.split("\n"))


def _scalar(key, value, pad):
    if "\n" in value:
        return ["%s%s: |-" % (pad, key)] + ["%s  %s" % (pad, x) for x in value.split("\n")]
    return ["%s%s: %s" % (pad, key, json.dumps(value))]


def _usage(spec, v):
    step_id = spec["slug"].replace("-", "_")
    out = ["- step:", "    name: %s" % spec["title"], "    identifier: %s" % step_id, "    template:",
           "      templateRef: account.%s_%s   # add org./project prefix to match where you save it" % (spec["id"], v),
           "      versionLabel: %s" % spec["version"], "      templateInputs:"]
    if v == "CD":
        out += ["        type: ShellScript", "        spec:", "          environmentVariables:"]
        for name, value in spec["usage"].items():
            out += ["            - name: %s" % name, "              type: String"] + _scalar("value", value, "              ")
    else:
        out += ["        type: Run", "        spec:", "          envVariables:"]
        for name, value in spec["usage"].items():
            out += _scalar(name, value, "            ")
    return out


def header(spec, v):
    step_id = spec["slug"].replace("-", "_")
    L = ["=" * 76, "HARNESS STEP TEMPLATE: %s  (%s)   v%s" % (spec["title"], SCOPE[v], spec["version"]), "=" * 76]
    L += list(spec["summary"]) + ["", "INPUTS"]
    for name, req, default, doc in spec["inputs"]:
        L.append("  %-9s %-26s %s%s" % ("required" if req else "optional", name, doc, "" if req else '   (default "%s")' % default))
    L += ["  Filled in automatically: " + ", ".join(n for n, _ in AUTO), "OUTPUT"]
    L += ["  %-36s %s" % (n, d) for n, d in spec["outputs"]]
    if spec.get("extra_header"):
        L += [""] + spec["extra_header"].strip("\n").split("\n")
    L += ["", "GOOD TO KNOW"] + ["  - " + n for n in spec["notes"]]
    L += ["  - Files only exist where this step ran, so the next step that uses them must run there too",
          "    (%s)." % WHERE[v],
          "  - When you bump versionLabel, bump VERSION in the script too.",
          "  - Internal use only (Via Logic LLC). Never put credentials in inputs: pass secrets by reference."]
    L += ["", "USAGE"] + ["  " + x for x in _usage(spec, v)]
    ref = ("<+execution.steps.%s.output.outputVariables.%%s>" if v == "CD" else "<+steps.%s.output.outputVariables.%%s>") % step_id
    L += ["", "Read the outputs in a later step:"] + ["  " + ref % n for n, _ in spec["outputs"]]
    L += ["=" * 76]
    return "\n".join(("# " + x).rstrip() for x in L) + "\n"


def render(spec=None, body=None):
    """{file name: full YAML text} for every variant in the spec."""
    spec = spec or SPEC
    body = read_body() if body is None else body
    pairs = input_pairs(spec)
    files = {}
    for v in spec["variants"]:
        if v == "CD":
            text = header(spec, v) + """template:
  name: %(title)s (CD-Custom)
  identifier: %(id)s_CD
  versionLabel: %(version)s
  type: Step
  tags:
    category: %(category)s
  spec:
    timeout: %(timeout)s
    type: ShellScript
    spec:
      shell: Bash
      executionTarget: {}
      delegateSelectors: []
      source:
        type: Inline
        spec:
          script: |-
%(script)s
      environmentVariables:
%(env)s
      outputVariables:
%(out)s
""" % dict(spec, script=_ind(body, 12),
           env="\n".join("        - name: %s\n          type: String\n          value: %s" % p for p in pairs),
           out="\n".join("        - name: %s\n          type: String\n          value: %s" % (n, n) for n, _ in spec["outputs"]))
        else:
            text = header(spec, v) + """template:
  name: %(title)s (CI Build)
  identifier: %(id)s_CI
  versionLabel: %(version)s
  type: Step
  tags:
    category: %(category)s
  spec:
    timeout: %(timeout)s
    type: Run
    spec:
      shell: Sh
      command: |-
%(script)s
      envVariables:
%(env)s
      outputVariables:
%(out)s
""" % dict(spec, script=_ind(body, 8),
           env="\n".join("        %s: %s" % p for p in pairs),
           out="\n".join("        - name: %s" % n for n, _ in spec["outputs"]))
        files[filename(spec, v)] = text
    return files


def main():
    body = read_body()
    if script_version(body) != SPEC["version"]:
        sys.exit("VERSION in body.sh (%s) must equal SPEC['version'] (%s)" % (script_version(body), SPEC["version"]))
    missing = [n for n, req, _, _ in SPEC["inputs"] if req and n not in SPEC["usage"]]
    if missing:
        sys.exit("SPEC['usage'] must include every required input; missing: %s" % ", ".join(missing))
    OUTDIR.mkdir(exist_ok=True)
    for name, text in render(SPEC, body).items():
        (OUTDIR / name).write_text(text)
        print("wrote", (OUTDIR / name).relative_to(HERE.parent))


if __name__ == "__main__":
    main()
