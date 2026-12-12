#!/usr/bin/env python3
"""Regression checks for this project's Harness step template(s). No Harness and no network needed.

    python verify_templates.py            run every check; exit code 0 = all passed
    python verify_templates.py --keep     keep the temp folder the smoke runs used (to look at what was produced)
    python verify_templates.py --strict   also fail on NOTE lines (for example leftover TODO markers)

Needs: PyYAML, bash, and dash (or sh).

GENERIC checks (this file, do not weaken): generated YAML equals a fresh render, structure and identifiers, same
inputs and defaults in both variants, script equals body.sh and contains no Harness expression, versions agree,
shell syntax under the shells Harness uses, the Python block parses, the header's usage example is valid YAML and
runs, missing required inputs fail loudly, and every declared output is printed.
YOUR checks: add them in project_checks() at the bottom. Add one for every behaviour the template promises.
"""
import ast
import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

import yaml

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import build_yaml as B  # noqa: E402

SPEC = B.SPEC
KEEP, STRICT = "--keep" in sys.argv, "--strict" in sys.argv
TEMPLATES = HERE.parent / "templates"
DASH = shutil.which("dash")
SHELL = {"CD": "bash", "CI": DASH or "sh"}          # the CI 'Run' step uses shell: Sh (POSIX)
results, notes = [], []


def check(name, ok, detail=""):
    results.append(bool(ok))
    if not ok:
        print("FAIL  %s  %s" % (name, str(detail)[:400]))


def note(text):
    notes.append(text)
    print("NOTE  " + text)


def usage_block(text):
    """The YAML example between '# USAGE' and '# Read the outputs' in the header comment."""
    lines = text.splitlines()
    i = lines.index("# USAGE")
    j = next(k for k in range(i + 1, len(lines)) if lines[k].startswith("# Read the outputs"))
    return "\n".join(x[2:] if x.startswith("# ") else x[1:] for x in lines[i + 1:j] if x.strip("# "))


# ---- body.sh ---------------------------------------------------------------------------------------------------
body = B.read_body()
check("body.sh: no Harness expression ('<+') inside the script", "<+" not in body)
check("body.sh: no trailing whitespace or tabs", not re.search(r"[ \t]+$|\t", body, re.M))
check("body.sh: VERSION equals SPEC['version']", B.script_version(body) == SPEC["version"], "%s vs %s" % (B.script_version(body), SPEC["version"]))
check("SPEC: every required input has a usage value", all(n in SPEC["usage"] for n, req, _, _ in SPEC["inputs"] if req))
check("SPEC: usage only names declared inputs", set(SPEC["usage"]) <= {n for n, *_ in SPEC["inputs"]})
check("SPEC: at least one declared output", bool(SPEC["outputs"]))
for out_name, _ in SPEC["outputs"]:
    check("body.sh exports output %s" % out_name, re.search(r"^\s*export\s+%s\b" % re.escape(out_name), body, re.M) is not None)
m = re.search(r"<<'PY'\n(.*?)\nPY\n", body + "\n", re.S)
if m:
    try:
        ast.parse(m.group(1))
        check("body.sh: Python block parses", True)
    except SyntaxError as exc:
        check("body.sh: Python block parses", False, exc)
else:
    note("body.sh has no python3 <<'PY' block, so no Python syntax check was done")

# ---- the generated YAML ---------------------------------------------------------------------------------------
rendered = B.render(SPEC, body)
expected_inputs = B.input_pairs(SPEC)
for v in SPEC["variants"]:
    p = "[%s] " % v
    path = TEMPLATES / B.filename(SPEC, v)
    if not path.exists():
        check(p + "template file exists (run build_yaml.py)", False, path)
        continue
    text = path.read_text()
    check(p + "file equals a fresh render of body.sh + SPEC (run build_yaml.py)", text == rendered[B.filename(SPEC, v)])
    t = yaml.safe_load(text)["template"]
    sp = t["spec"]["spec"]
    check(p + "type Step, identifier %s_%s" % (SPEC["id"], v), t["type"] == "Step" and t["identifier"] == "%s_%s" % (SPEC["id"], v))
    check(p + "versionLabel equals SPEC['version']", str(t["versionLabel"]) == SPEC["version"])
    check(p + "stage-specific step type", t["spec"]["type"] == ("ShellScript" if v == "CD" else "Run"))
    check(p + "shell", sp["shell"] == ("Bash" if v == "CD" else "Sh"))
    script = sp["source"]["spec"]["script"] if v == "CD" else sp["command"]
    check(p + "embedded script equals body.sh exactly", script == body)
    got = ([(e["name"], e["value"]) for e in sp["environmentVariables"]] if v == "CD" else list(sp["envVariables"].items()))
    check(p + "inputs and defaults match SPEC (+ auto pipeline values)", got == expected_inputs, "%s" % (set(map(str, got)) ^ set(map(str, expected_inputs))))
    if v == "CD":
        check(p + "inputs are String type", all(e["type"] == "String" for e in sp["environmentVariables"]))
    names_out = [o["name"] for o in sp["outputVariables"]]
    check(p + "declares exactly the outputs in SPEC", names_out == [n for n, _ in SPEC["outputs"]])
    if v == "CD":
        check(p + "output values name the script variable", all(o["value"] == o["name"] for o in sp["outputVariables"]))
    # the usage example in the header must be valid YAML that only uses declared inputs
    try:
        ti = yaml.safe_load(usage_block(text))[0]["step"]["template"]["templateInputs"]["spec"]
        used = [e["name"] for e in ti["environmentVariables"]] if v == "CD" else list(ti["envVariables"])
        declared = {n for n, *_ in SPEC["inputs"]}
        check(p + "header usage example is valid YAML using declared inputs", set(used) <= declared and {n for n, r, *_ in SPEC["inputs"] if r} <= set(used), used)
    except Exception as exc:  # noqa: BLE001
        check(p + "header usage example is valid YAML using declared inputs", False, exc)

# ---- run the script ------------------------------------------------------------------------------------------
W = Path(tempfile.mkdtemp(prefix="hstpl_"))
for v in SPEC["variants"]:
    (W / ("%s.sh" % v)).write_text(body)
    sh = SHELL[v]
    r = subprocess.run([sh, "-n", str(W / ("%s.sh" % v))], capture_output=True, text=True)
    check("[%s] script syntax is valid under %s" % (v, sh), r.returncode == 0, r.stderr)
if "CI" in SPEC["variants"] and not DASH:
    note("dash is not installed: the CI script was checked with 'sh', which may be bash and less strict than Harness's Sh")

AUTO_VALUES = dict(PIPELINE_NAME="demo-pipeline", PIPELINE_BUILD_NUMBER="7", TRIGGERED_BY="tester", PIPELINE_EXECUTION_URL="https://harness.example/run/1")


def run(v, **over):
    """Run the script as Harness would: inputs as env vars. Pass NAME=None to unset one."""
    env = dict(os.environ, **AUTO_VALUES)
    env.update(SPEC["usage"])
    for k, val in over.items():
        if val is None:
            env.pop(k, None)
        else:
            env[k] = val
    return subprocess.run([SHELL[v], str(W / ("%s.sh" % v))], env=env, cwd=W, capture_output=True, text=True)


for v in SPEC["variants"]:
    p = "[%s] " % v
    r = run(v)
    check(p + "smoke run with the usage values exits 0", r.returncode == 0, r.stdout[-300:] + r.stderr[-300:])
    for out_name, _ in SPEC["outputs"]:
        check(p + "prints %s=<value>" % out_name, re.search(r"^%s=\S" % re.escape(out_name), r.stdout, re.M) is not None, r.stdout[-200:])
    for name, req, *_ in SPEC["inputs"]:
        if req:
            r = run(v, **{name: None})
            check(p + "missing required input %s fails loudly" % name, r.returncode != 0 and name in (r.stdout + r.stderr), (r.stdout + r.stderr)[-200:])


# =====================================================================================================
# EDIT THIS: checks for what YOUR template does. The two below belong to the demo body.sh. Replace them.
# run(v, NAME=value) runs the script like Harness would; W is the temp working folder it ran in.
# =====================================================================================================
def project_checks():
    for v in SPEC["variants"]:
        p = "[%s] " % v
        prefix = SPEC["inputs"][0][0].rsplit("_", 1)[0]
        r = run(v, **{prefix + "_OUTPUT": "out/demo.txt", SPEC["inputs"][0][0]: "Weekly numbers"})
        f = W / "out" / "demo.txt"
        data = f.read_text() if f.exists() else ""
        check(p + "demo: writes the text plus pipeline name, run number and link", r.returncode == 0 and "Weekly numbers" in data and "demo-pipeline  run #7" in data and "harness.example/run/1" in data, data)
        r = run(v, **{SPEC["inputs"][0][0]: "   "})
        check(p + "demo: whitespace-only text is rejected", r.returncode != 0 and "ERROR" in r.stderr, r.stderr)


project_checks()

# ---- notes (never fail unless --strict) ------------------------------------------------------------------------
handoff = HERE.parent / "HANDOFF.md"
if handoff.exists():
    todo = len(re.findall(r"\bTODO\b", handoff.read_text()))
    if todo:
        note("HANDOFF.md still has %d TODO marker(s)" % todo)
todo = len(re.findall(r"\bTODO\b", (HERE / "build_yaml.py").read_text()))
if todo:
    note("build_yaml.py still has %d TODO marker(s) (SPEC summary/notes)" % todo)

passed = sum(results)
total = len(results) + (1 if STRICT and notes else 0)
if STRICT and notes:
    print("FAIL  --strict: %d NOTE(s) above" % len(notes))
print("\n%d/%d checks passed%s" % (passed, total, "" if passed == total else "  <-- FAILURES ABOVE"))
if KEEP:
    print("kept:", W)
else:
    shutil.rmtree(W, ignore_errors=True)
sys.exit(0 if passed == total else 1)
