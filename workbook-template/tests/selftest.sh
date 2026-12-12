#!/usr/bin/env bash
# Self-test for the scaffold. Run it after ANY change to bootstrap.sh or skeleton/:
#
#     bash tests/selftest.sh        exit 0 = everything passed
#
# It works on a temporary COPY of this repo, so nothing here is touched. It checks that
#   - `new` works for all three stage options and honours --title and --prefix
#   - bad names and options are refused with exit 2 and leave nothing behind
#   - build is repeatable (byte-identical) and verify passes for every project, including the existing ones
#   - the generic checks in verify_templates.py really catch deliberate sabotage
set -uo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
T="$(mktemp -d "${TMPDIR:-/tmp}/scaffold-selftest.XXXXXX")"
trap 'rm -rf "$T"' EXIT
cp -R "$ROOT" "$T/repo" && cd "$T/repo" || exit 2
find . -name __pycache__ -prune -exec rm -rf {} + 2>/dev/null

pass=0; fail=0; LAST=""
ok()  { pass=$((pass + 1)); }
bad() { fail=$((fail + 1)); echo "FAIL  $1"; }
expect() {   # expect <description> <wanted exit code> <command...>   (output is kept in $LAST)
  local desc="$1" want="$2" rc; shift 2
  LAST="$("$@" 2>&1)"; rc=$?
  if [ "$rc" -eq "$want" ]; then ok; else bad "$desc: exit $rc, wanted $want :: $(printf '%s' "$LAST" | tail -3 | tr '\n' ' ')"; fi
}
has()  { case "$LAST" in *"$2"*) ok ;; *) bad "$1: output lacks '$2'" ;; esac; }
file_has()   { if grep -qF -- "$2" "$1" 2>/dev/null; then ok; else bad "$3: '$2' not in $1"; fi; }
file_lacks() { if grep -qF -- "$2" "$1" 2>/dev/null; then bad "$3: '$2' unexpectedly in $1"; else ok; fi; }
gone() { if [ -e "$1" ]; then bad "$2: $1 exists"; else ok; fi; }
replace() {  # replace <file> <old> <new>: exact, must match once (so a stale test fails loudly instead of testing nothing)
  python3 - "$1" "$2" "$3" <<'PY' || { bad "test setup: could not edit $1"; return 1; }
import sys
p, old, new = sys.argv[1:4]
s = open(p).read()
assert s.count(old) == 1, "expected exactly one match for %r in %s, found %d" % (old, p, s.count(old))
open(p, "w").write(s.replace(old, new))
PY
}

# ---- 1. new: all three stage options --------------------------------------------------------------------------
expect "new (both)" 0 ./bootstrap.sh new aaa-both
has "both: build ran" "wrote templates/aaa-both-template-cd-custom.yaml"
has "both: fresh skeleton passes its own checks" "checks passed"
expect "new (cd only, custom title and prefix)" 0 ./bootstrap.sh new bbb-cd --stage cd --title "Bee Cee Dee" --prefix BCD
file_has projects/bbb-cd/templates/bbb-cd-template-cd-custom.yaml "name: Bee Cee Dee (CD-Custom)" "title option"
file_has projects/bbb-cd/templates/bbb-cd-template-cd-custom.yaml "name: BCD_TEXT" "prefix option"
gone projects/bbb-cd/templates/bbb-cd-template-ci-build.yaml "cd only: no CI file"
expect "new (ci only)" 0 ./bootstrap.sh new ccc-ci --stage ci
gone projects/ccc-ci/templates/ccc-ci-template-cd-custom.yaml "ci only: no CD file"
file_has projects/ccc-ci/templates/ccc-ci-template-ci-build.yaml "shell: Sh" "ci only: POSIX shell"
file_has projects/aaa-both/templates/aaa-both-template-cd-custom.yaml "identifier: Aaa_Both_CD" "identifier derived from the name"
file_has projects/aaa-both/templates/aaa-both-template-cd-custom.yaml "name: AB_TEXT" "prefix derived from initials"

# ---- 2. refusals: exit 2 and nothing left behind --------------------------------------------------------------
n=0
for bad_name in Bad foo_bar -x a--b ab "x y" "$(printf 'a%.0s' $(seq 1 41))" ../escape; do
  n=$((n + 1)); expect "refuse name #$n [$bad_name]" 2 ./bootstrap.sh new "$bad_name"
done
expect "refuse existing project" 2 ./bootstrap.sh new aaa-both
has "existing project message" "already exists"
expect "refuse bad stage" 2 ./bootstrap.sh new ddd-x --stage both-ish
expect "refuse bad prefix" 2 ./bootstrap.sh new ddd-x --prefix abc
expect "refuse bad title" 2 ./bootstrap.sh new ddd-x --title "Bad: Title"
expect "refuse unknown option" 2 ./bootstrap.sh new ddd-x --wat
expect "refuse option without a value" 2 ./bootstrap.sh new ddd-x --stage
expect "refuse missing name" 2 ./bootstrap.sh new
expect "refuse unknown command" 2 ./bootstrap.sh frobnicate
gone projects/ddd-x "refusals leave no folder"
gone projects/Bad "refusals leave no folder"
expect "verify unknown project" 2 ./bootstrap.sh verify no-such-project

# ---- 3. build is repeatable; everything verifies; list ----------------------------------------------------------
cp -R projects "$T/before"
expect "build all" 0 ./bootstrap.sh build
if diff -r "$T/before" projects >/dev/null 2>&1; then ok; else bad "build changed generated files (not byte-identical)"; fi
expect "verify all" 0 ./bootstrap.sh verify
has "verify all names every project" "all 4 project(s) OK"
expect "verify one" 0 ./bootstrap.sh verify bbb-cd
expect "list" 0 ./bootstrap.sh list
has "list shows the cd-only project" "bbb-cd"
has "list shows the stages" "CD+CI"

# ---- 4. the generic checks must catch sabotage ------------------------------------------------------------------
cp -R projects/aaa-both "$T/pristine"
P=projects/aaa-both
reset() { rm -rf "$P" && cp -R "$T/pristine" "$P"; }
caught() {   # caught <description> <needle expected in the output> [build first? yes|no]
  if [ "${3:-yes}" = yes ]; then ./bootstrap.sh build aaa-both >/dev/null 2>&1; fi
  expect "sabotage caught: $1" 1 ./bootstrap.sh verify aaa-both
  has "sabotage names the failing check: $1" "$2"
  reset
}
BODY=$P/maintainer/body.sh; SPECF=$P/maintainer/build_yaml.py; YAML=$P/templates/aaa-both-template-cd-custom.yaml

replace "$YAML" "timeout: 10m" "timeout: 99m" && caught "hand-edited generated YAML" "fresh render" no
replace "$BODY" 'VERSION = "0.1.0"' 'VERSION = "0.1.0"
# see <+pipeline.name>' && caught "Harness expression inside the script" "Harness expression"
replace "$BODY" "def die(msg):" "def die(msg)" && caught "Python syntax error" "Python block parses"
replace "$BODY" "export RESULT_PATH" ":" && caught "output not exported" "exports output RESULT_PATH"
replace "$BODY" 'echo "RESULT_PATH=$RESULT_PATH"' ":" && caught "output not printed" "prints RESULT_PATH"
replace "$BODY" 'OUT="${AB_OUTPUT:-result.txt}"' 'OUT="${AB_OUTPUT:-result.txt}"
files=(a b)' && caught "bash-only syntax in the CI script" "syntax is valid under"
replace "$BODY" 'OUT="${AB_OUTPUT:-result.txt}"' 'OUT="${AB_OUTPUT:-result.txt}"   ' && caught "trailing whitespace" "trailing whitespace"
replace "$SPECF" '"outputs": [("RESULT_PATH", "absolute path of the file that was written")],' '"outputs": [],' && caught "no declared outputs" "declared output"
replace "$SPECF" '("AB_OUTPUT", False, "result.txt",' '("AB_OUTPUT", False, "other.txt",' && caught "input default changed without rebuilding" "fresh render" no
rm -f "$P/templates/aaa-both-template-ci-build.yaml" && caught "a template file is missing" "template file exists" no
replace "$BODY" 'VERSION = "0.1.0"' 'VERSION = "0.2.0"' && { expect "build refuses mismatched versions" 1 ./bootstrap.sh build aaa-both; has "version mismatch message" "must equal"; reset; }
replace "$SPECF" '"usage": {"AB_TEXT": "Hello from the pipeline"}' '"usage": {"AB_TXT": "Hello from the pipeline"}' && { expect "build refuses a usage example missing a required input" 1 ./bootstrap.sh build aaa-both; has "usage message" "must include every required input"; reset; }
replace "$SPECF" '"category": "custom",' '"category": "reporting",' && caught "SPEC changed without rebuilding" "fresh render" no

echo
echo "$pass/$((pass + fail)) self-test checks passed"
[ "$fail" -eq 0 ]
