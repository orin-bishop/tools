set -eu
# ---- Inputs arrive as environment variables (the step's Harness inputs). ----------------------------------
# One line per REQUIRED input: the step stops early with a clear message when it is empty.
# Keep this wrapper POSIX sh. The CI variant runs it under `sh`, not bash.
: "${@@PREFIX@@_TEXT:?@@PREFIX@@_TEXT is required}"
OUT="${@@PREFIX@@_OUTPUT:-result.txt}"

# ---- The real work is Python. The heredoc is quoted, so the shell never expands anything inside it. ------
# Do not write a Harness expression (an angle bracket followed by a plus sign) anywhere in this file:
# Harness resolves those before the script runs. Pass values in through the inputs instead.
python3 - <<'PY'
import os, sys

VERSION = "0.1.0"        # keep equal to SPEC["version"] in build_yaml.py (verify_templates.py checks it)

env = os.environ.get

def die(msg):
    sys.exit("ERROR: " + msg)

text = env("@@PREFIX@@_TEXT") or ""
out = env("@@PREFIX@@_OUTPUT") or "result.txt"
if not text.strip():
    die("@@PREFIX@@_TEXT is empty")

# ---- REPLACE THIS BLOCK with what "@@TITLE@@" really does ----------------------------------------------------
lines = [
    text,
    "",
    "pipeline: %s  run #%s  triggered by %s" % (env("PIPELINE_NAME") or "n/a", env("PIPELINE_BUILD_NUMBER") or "n/a", env("TRIGGERED_BY") or "n/a"),
    "run: %s" % (env("PIPELINE_EXECUTION_URL") or "n/a"),
    "template: @@TITLE@@ v%s" % VERSION,
]
# ------------------------------------------------------------------------------------------------------------

os.makedirs(os.path.dirname(os.path.abspath(out)), exist_ok=True)
with open(out + ".tmp", "w", encoding="utf-8") as f:     # write under a temp name, then rename:
    f.write("\n".join(lines) + "\n")                       # a failed run never leaves a half-written file
os.replace(out + ".tmp", out)
print("Wrote %s" % out)
PY

# ---- Hand results to the next step. Export the variable AND declare it in SPEC["outputs"]. -----------------
RESULT_PATH="$(cd "$(dirname "$OUT")" && pwd)/$(basename "$OUT")"
export RESULT_PATH
echo "RESULT_PATH=$RESULT_PATH"
