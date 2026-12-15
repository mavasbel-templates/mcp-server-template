#!/usr/bin/env bash
# Mutation gate for one test tier: bash scripts/mutation.sh unit|e2e
# Score = (killed + timeout) / (killed + timeout + survived + no tests + suspicious) must be 100 %.
# Test processes get a private temporary root: mutmut kills timed-out workers before
# pytest can clean up, so the root and mutants/ are removed when the script exits.
set -euo pipefail
tier="${1:?usage: mutation.sh unit|e2e}"
cd "$(dirname "${BASH_SOURCE[0]}")/.."
root="$PWD"
run_tmp="$(mktemp -d "${TMPDIR:-/tmp}/mutation-run-XXXXXX")"
trap 'rm -rf "$run_tmp" "$root/mutants"' EXIT
rm -rf "$root/mutants"
TMPDIR="$run_tmp" TEST_TIER="$tier" uv run mutmut run >/dev/null
results="$(uv run mutmut results --all true)"
killed="$(grep -c ': killed$' <<<"$results" || true)"
timeout="$(grep -c ': timeout$' <<<"$results" || true)"
bad="$(grep -Ev ': (killed|timeout)$' <<<"$results" | grep -c ': ' || true)"
echo "mutation $tier: killed=$killed timeout=$timeout other=$bad"
if [ "$bad" -ne 0 ]; then
	grep -Ev ': (killed|timeout)$' <<<"$results" >&2
	exit 1
fi
