#!/usr/bin/env bash
# nr-cwms-migration: create the folder structure with EMPTY files, then open VS Code. Paste or run with bash.
bash -s -- "${1:-nr-cwms-migration}" <<'__SKELETON__'
set -euo pipefail
mkdir -p "$1" && cd "$1"
mkdir -p config nrmig scripts tests tools tests/fixtures tests/fixtures/terraform tests/fixtures/terraform/dashboards
touch .env.example .gitattributes .gitignore Makefile README.md config/mappings.json config/signatures.json nrmig/__init__.py
touch nrmig/__main__.py nrmig/apply.py nrmig/cli.py nrmig/config.py nrmig/discover.py nrmig/nerdgraph.py nrmig/nrql.py nrmig/plan.py
touch nrmig/tfscan.py nrmig/validate.py scripts/find_nr_terraform_repos.sh tests/__init__.py tests/test_discover.py tests/test_nrql.py tests/test_tfscan_plan.py tests/fixtures/terraform/alerts.tf
touch tests/fixtures/terraform/dashboards.tf tests/fixtures/terraform/integration.tf tests/fixtures/terraform/dashboards/rds.json tools/make_bootstrap.py
chmod +x scripts/find_nr_terraform_repos.sh tools/make_bootstrap.py
find . -type f | sort
if command -v code >/dev/null 2>&1; then
  code . </dev/null >/dev/null 2>&1 || true
elif [ -d "/Applications/Visual Studio Code.app" ]; then
  open -a "Visual Studio Code" . || true
else
  echo "VS Code 'code' command not found. Open $(pwd) yourself (VS Code: Ctrl/Cmd+Shift+P > Shell Command: Install 'code' command in PATH)."
fi
__SKELETON__
