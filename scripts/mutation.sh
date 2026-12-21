#!/usr/bin/env bash
# Mutation gate: unit and component tests together kill every mutant over the whole package.
#   bash scripts/mutation.sh
# mutmut reads one [tool.mutmut] table, so the gate runs in a temporary copy outside the
# repository whose table keeps source_paths and selects the unit and component suites.
# Score = (killed + timeout) / (killed + timeout + survived + no tests + suspicious + segfault)
# must be 100 % with at least one caught mutant.
# Test processes get a private temporary root: mutmut kills timed-out workers before
# pytest can clean up, so the root and mutants/ are removed when the script exits.
set -euo pipefail
if [ "$#" -ne 0 ]; then
	echo "usage: mutation.sh" >&2
	exit 2
fi
cd "$(dirname "${BASH_SOURCE[0]}")/.."
root="$PWD"
run_tmp="$(mktemp -d "${TMPDIR:-/tmp}/mutation-run-XXXXXX")"
trap 'rm -rf "$run_tmp" "$root/mutants"' EXIT
py="$(uv run python -c 'import sys; print(sys.executable)')"
work="$run_tmp/work"
mkdir -p "$work"
cp -R "$root/src" "$root/tests" "$root/persistence" "$work/"
{
	sed '/^\[tool\.mutmut\]/,$d' "$root/pyproject.toml"
	cat <<'EOF'
[tool.mutmut]
source_paths = ["src/mcp_server_template"]
also_copy = ["persistence"]
pytest_add_cli_args_test_selection = ["tests/unit", "tests/component"]
EOF
} >"$work/pyproject.toml"
(cd "$work" && TMPDIR="$run_tmp" "$py" -m mutmut run >/dev/null) || true
(cd "$work" && "$py" -m mutmut export-cicd-stats >/dev/null) || true
stats="$work/mutants/mutmut-cicd-stats.json"
if [ ! -f "$stats" ]; then
	echo "mutation: no stats written" >&2
	exit 1
fi
"$py" - "$stats" <<'PY'
import json
import sys

with open(sys.argv[1], encoding="utf-8") as handle:
    stats = json.load(handle)
caught = stats["killed"] + stats["timeout"]
other = sum(stats[name] for name in ("survived", "no_tests", "suspicious", "segfault"))
print(f"mutation: killed={stats['killed']} timeout={stats['timeout']} other={other}")
if other or not caught:
    print(json.dumps(stats), file=sys.stderr)
    raise SystemExit(1)
PY
