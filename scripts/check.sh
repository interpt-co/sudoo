#!/usr/bin/env bash
# The check before a push, less than a minute: the linter and every test.
#
#   bash scripts/check.sh
set -uo pipefail
cd "$(dirname "${BASH_SOURCE[0]}")/.." || exit 1
PARTS=3

out="$(mktemp -d)"
trap 'rm -rf "$out"' EXIT
names=()
pids=()
# part <name> <command...>: starts it, with its output kept until the end.
part() {
  names+=("$1")
  shift
  "$@" >"$out/${#pids[@]}" 2>&1 &
  pids+=("$!")
}

uv=(uv run --quiet --extra dev)
"${uv[@]}" true || exit 1 # installs the packages once, before the parts need them
part "ruff check" "${uv[@]}" ruff check sudoo tests
part "ruff format" "${uv[@]}" ruff format --check sudoo tests
# Each part is sorted: pytest loses the fixtures of a directory it comes back to.
for ((i = 0; i < PARTS; i++)); do
  mapfile -t share < <(find tests -name 'test_*.py' -printf '%s %p\n' | sort -k1,1nr | awk -v n="$PARTS" -v i="$i" '(NR - 1) % n == i { print $2 }' | sort)
  # Without a name pytest would run everything.
  [ "${#share[@]}" -gt 0 ] || { echo "check: found no test to run" >&2; exit 1; }
  part "tests" "${uv[@]}" pytest -q -p no:cacheprovider "${share[@]}"
done
failed=""
for i in "${!pids[@]}"; do
  wait "${pids[$i]}"
  rc=$?
  [ "$rc" -ne 0 ] || continue
  cat "$out/$i"
  failed="$failed, ${names[$i]}"
done
if [ -n "$failed" ]; then echo "check: failed: ${failed#, } (after $SECONDS s)" >&2; exit 1; fi
echo "check: passed in $SECONDS s"
