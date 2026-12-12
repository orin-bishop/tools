#!/usr/bin/env bash
# bootstrap.sh: create, build and verify Harness step template projects.
#
#   ./bootstrap.sh new <name> [--stage both|cd|ci] [--title "Words"] [--prefix XX]
#                                 stamp out projects/<name>/ from skeleton/, build it, and prove it is green
#   ./bootstrap.sh build  [name]  regenerate the YAML from each project's maintainer/body.sh + SPEC
#   ./bootstrap.sh verify [name]  run each project's regression checks (every project when no name is given)
#   ./bootstrap.sh list           projects with version, stage variants and leftover TODO markers
#
# Exit codes: 0 ok, 1 a build/verify failed, 2 bad usage or missing tool.
# Needs: bash, python3 with PyYAML. No network.
set -euo pipefail
shopt -u patsub_replacement 2>/dev/null || true      # bash 5.2: keep '&' in replacements literal

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
SKEL="$ROOT/skeleton"
PROJECTS="$ROOT/projects"

die() { echo "ERROR: $*" >&2; exit 2; }

usage() { sed -n '2,11p' "${BASH_SOURCE[0]}" | sed 's/^# \{0,1\}//'; }

need() {
  command -v python3 >/dev/null 2>&1 || die "python3 is required"
  python3 -c 'import yaml' 2>/dev/null || die "PyYAML is required (pip install pyyaml, from the internal package index)"
}

cap() { printf '%s' "$(printf '%s' "${1:0:1}" | tr 'a-z' 'A-Z')${1:1}"; }

cmd_new() {
  local name="${1:-}"
  [ -n "$name" ] || die 'usage: ./bootstrap.sh new <name> [--stage both|cd|ci] [--title "Words"] [--prefix XX]'
  shift
  local stage="both" title="" prefix=""
  while [ $# -gt 0 ]; do
    case "$1" in
      --stage|--title|--prefix) [ $# -ge 2 ] || die "$1 needs a value" ;;
    esac
    case "$1" in
      --stage) stage="$2"; shift 2 ;;
      --title) title="$2"; shift 2 ;;
      --prefix) prefix="$2"; shift 2 ;;
      *) die "unknown option: $1" ;;
    esac
  done

  [[ "$name" =~ ^[a-z][a-z0-9]*(-[a-z0-9]+)*$ ]] || die "name must be lowercase kebab-case such as send-email (letters, digits, single hyphens, starts with a letter)"
  [ ${#name} -ge 3 ] && [ ${#name} -le 40 ] || die "name must be 3 to 40 characters"
  case "$stage" in both|cd|ci) ;; *) die "--stage must be both, cd or ci" ;; esac
  [ -d "$SKEL" ] || die "skeleton/ folder is missing next to bootstrap.sh"

  # Derive the Harness identifier, the human title and the input prefix from the kebab-case name.
  local words w id="" auto_title="" initials=""
  IFS=- read -r -a words <<< "$name"
  for w in "${words[@]}"; do
    id="${id:+${id}_}$(cap "$w")"
    auto_title="${auto_title:+${auto_title} }$(cap "$w")"
    initials="${initials}$(printf '%s' "${w:0:1}" | tr 'a-z' 'A-Z')"
  done
  [ ${#words[@]} -ge 2 ] || initials="$(printf '%s' "${name:0:3}" | tr 'a-z' 'A-Z')"
  [ -n "$title" ] || title="$auto_title"
  [ -n "$prefix" ] || prefix="${initials:0:8}"
  [[ "$title" =~ ^[A-Za-z0-9][A-Za-z0-9\ ]{0,59}$ ]] || die "--title may contain only letters, digits and spaces (max 60 characters)"
  [[ "$prefix" =~ ^[A-Z][A-Z0-9]{1,7}$ ]] || die "--prefix must be 2 to 8 capital letters or digits, starting with a letter (it starts every input name)"

  local variants variants_text
  case "$stage" in
    both) variants='"CD", "CI"'; variants_text="CD/Custom stages (ShellScript step) and CI Build stages (Run step)" ;;
    cd)   variants='"CD"';       variants_text="CD/Custom stages only (ShellScript step)" ;;
    ci)   variants='"CI"';       variants_text="CI Build stages only (Run step)" ;;
  esac

  local dir="$PROJECTS/$name"
  [ ! -e "$dir" ] || die "projects/$name already exists; pick another name or remove it first"
  need

  render() {   # render <skeleton file> <destination>: fill in the @@PLACEHOLDERS@@
    local c
    c="$(cat "$1"; printf x)"; c="${c%x}"          # the trailing 'x' keeps the final newline through $( )
    c="${c//@@NAME@@/$name}"
    c="${c//@@ID@@/$id}"
    c="${c//@@TITLE@@/$title}"
    c="${c//@@PREFIX@@/$prefix}"
    c="${c//@@VARIANTS@@/$variants}"
    c="${c//@@VARIANTS_TEXT@@/$variants_text}"
    c="${c//@@DATE@@/$(date +%F)}"
    printf '%s' "$c" > "$2"
    if grep -q '@@[A-Z_]*@@' "$2"; then die "unreplaced placeholder left in $2"; fi
  }

  mkdir -p "$dir/maintainer"
  render "$SKEL/HANDOFF.md" "$dir/HANDOFF.md"
  render "$SKEL/body.sh" "$dir/maintainer/body.sh"
  render "$SKEL/build_yaml.py" "$dir/maintainer/build_yaml.py"
  render "$SKEL/verify_templates.py" "$dir/maintainer/verify_templates.py"
  chmod +x "$dir/maintainer/build_yaml.py" "$dir/maintainer/verify_templates.py"

  echo "Created projects/$name  (stage: $stage, identifier prefix $id, inputs start with ${prefix}_)"
  ( cd "$dir/maintainer" && python3 build_yaml.py ) || die "build of the new project failed (a bug in skeleton/): projects/$name was left in place to inspect"
  if ! ( cd "$dir/maintainer" && python3 verify_templates.py ); then
    echo "ERROR: the fresh skeleton did not pass its own checks (a bug in skeleton/): projects/$name was left in place to inspect" >&2
    exit 1
  fi
  cat <<EOF

Next:
  1. edit projects/$name/maintainer/body.sh          the script (single source of truth)
  2. edit projects/$name/maintainer/build_yaml.py    SPEC at the top: inputs, outputs, docs, version
  3. edit the demo checks at the bottom of projects/$name/maintainer/verify_templates.py
  4. ./bootstrap.sh build $name && ./bootstrap.sh verify $name
  5. fill in the TODO markers in projects/$name/HANDOFF.md
EOF
}

cmd_each() {   # cmd_each <build|verify> [name]
  local action="$1" only="${2:-}" script d n ran=0 fails=0
  case "$action" in build) script=build_yaml.py ;; verify) script=verify_templates.py ;; esac
  need
  shopt -s nullglob
  for d in "$PROJECTS"/*/; do
    n="$(basename "$d")"
    [ -f "$d/maintainer/$script" ] || continue
    if [ -n "$only" ] && [ "$only" != "$n" ]; then continue; fi
    ran=$((ran + 1))
    echo "=== $action: $n"
    if ! ( cd "$d/maintainer" && python3 "$script" ); then
      fails=$((fails + 1))
      echo "!!! $action FAILED: $n" >&2
    fi
  done
  [ "$ran" -gt 0 ] || die "no project${only:+ named '$only'} found under projects/"
  if [ "$fails" -gt 0 ]; then echo "$fails of $ran project(s) failed" >&2; exit 1; fi
  echo "all $ran project(s) OK"
}

cmd_list() {
  shopt -s nullglob
  local d n f ver stages todo files
  printf '%-30s %-9s %-8s %s\n' PROJECT VERSION STAGES "HANDOFF TODOs"
  for d in "$PROJECTS"/*/; do
    [ -f "$d/maintainer/build_yaml.py" ] || continue
    n="$(basename "$d")"
    files=("$d"templates/*.yaml)
    ver="-"; stages=""
    if [ ${#files[@]} -gt 0 ]; then
      ver="$(awk '/^  versionLabel:/ {print $2; exit}' "${files[@]}" || true)"
      for f in "${files[@]}"; do
        case "$f" in
          *cd-custom.yaml) stages="${stages:+$stages+}CD" ;;
          *ci-build.yaml) stages="${stages:+$stages+}CI" ;;
        esac
      done
    fi
    todo="$( (grep -o 'TODO' "$d/HANDOFF.md" 2>/dev/null || true) | wc -l | tr -d ' ')"
    printf '%-30s %-9s %-8s %s\n' "$n" "${ver:--}" "${stages:--}" "${todo:-0}"
  done
}

case "${1:-help}" in
  new) shift; cmd_new "$@" ;;
  build|verify) cmd_each "$1" "${2:-}" ;;
  list) cmd_list ;;
  help|-h|--help) usage ;;
  *) usage >&2; exit 2 ;;
esac
