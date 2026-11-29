#!/usr/bin/env bash
# Keep small state files (e.g. history.json) on an orphan branch of THIS repo, so the pipeline
# remembers between runs. Nothing outside the info-reports repo is touched.
#
#   state_branch.sh pull <name-on-branch> <local-path>   copy it to <local-path> (no-op if it doesn't exist yet)
#   state_branch.sh push <name-on-branch> <local-path>   commit + push it (no-op if unchanged)
#
# Env: STATE_BRANCH     branch name                       (default: report-state)
#      GIT_PUSH_URL     remote URL incl. credentials      (default: this repo's `origin`; set it for pushes in CI)
#      GIT_AUTHOR_NAME / GIT_AUTHOR_EMAIL                 (default: report-bot)
set -euo pipefail

cmd="${1:-}"; name="${2:-}"; path="${3:-}"
if [[ -z "$cmd" || -z "$name" || -z "$path" ]]; then
  echo "usage: $0 pull|push <name-on-branch> <local-path>" >&2
  exit 2
fi
branch="${STATE_BRANCH:-report-state}"
remote="${GIT_PUSH_URL:-$(git remote get-url origin)}"
tmp="$(mktemp -d)"
trap 'rm -rf "$tmp"' EXIT

# 0 = branch exists, 1 = remote reachable but no such branch, anything else = can't reach the remote.
# The last case must be an error: treating it as "no branch yet" would silently reset the history every run.
branch_exists() {
  local rc=0
  git ls-remote --exit-code --heads "$remote" "$branch" >/dev/null 2>&1 || rc=$?
  case "$rc" in
    0) return 0 ;;
    2) return 1 ;;
    *) echo "state: cannot reach the remote (git exit $rc) - set GIT_PUSH_URL with credentials" >&2; exit 1 ;;
  esac
}
clone_branch()  { git clone --quiet --depth 1 --branch "$branch" --single-branch "$remote" "$tmp/repo"; }

case "$cmd" in
  pull)
    if ! branch_exists; then echo "state: no '$branch' branch yet"; exit 0; fi
    clone_branch
    if [[ -f "$tmp/repo/$name" ]]; then
      mkdir -p "$(dirname "$path")"
      cp "$tmp/repo/$name" "$path"
      echo "state: pulled $name"
    else
      echo "state: $name not on '$branch' yet"
    fi
    ;;
  push)
    if branch_exists; then
      clone_branch
    else
      git init --quiet -b "$branch" "$tmp/repo"
    fi
    cp "$path" "$tmp/repo/$name"
    git -C "$tmp/repo" add -- "$name"
    if git -C "$tmp/repo" diff --cached --quiet; then echo "state: $name unchanged"; exit 0; fi
    git -C "$tmp/repo" -c user.name="${GIT_AUTHOR_NAME:-report-bot}" \
        -c user.email="${GIT_AUTHOR_EMAIL:-report-bot@example.invalid}" commit --quiet -m "Update $name"
    git -C "$tmp/repo" push --quiet "$remote" "HEAD:refs/heads/$branch"
    echo "state: pushed $name"
    ;;
  *)
    echo "usage: $0 pull|push <name-on-branch> <local-path>" >&2
    exit 2
    ;;
esac
