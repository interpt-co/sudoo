#!/usr/bin/env bash
# The check before a push, about two minutes at most: the linter, the test files that belong to the
# files changed since base, and one that asks the MCP server.
#
#   bash scripts/check.sh [--list] [base]     base is origin/main when left out, --list only names the tests
#
# It is not the whole suite. That is: uv run --extra dev --extra mcp pytest --ignore=tests/test_rag
set -uo pipefail
cd "$(dirname "${BASH_SOURCE[0]}")/.." || exit 1
MAX_FILES="${CHECK_MAX_FILES:-36}"
PARTS=3

list=0
if [ "${1:-}" = --list ]; then list=1; shift; fi
base="${1:-origin/main}"
changed="$(git diff --no-renames --name-only "$(git merge-base "$base" HEAD 2>/dev/null || echo "$base")")" \
  || { echo "check: cannot compare with $base" >&2; exit 1; }

# tests_with <regex>: the test files that hold it.
tests_with() { grep -rlE --include='test_*.py' -- "$1" tests; }

# tests_of <changed file>: a test is its own, code belongs to the tests that import it or carry its name.
tests_of() {
  local path="$1" name module
  name="$(basename "${path%.*}")"
  case "$path" in
    tests/*test_*.py) [ ! -f "$path" ] || echo "$path" ;;
    tests/*.py) [ "$name" = conftest ] || tests_with "\b$name\b" ;;
    sudoo/*.py)
      module="${path%.py}"
      module="${module//\//\\.}"
      tests_with "$module\b|from ${module%\\.*} import .*\b$name\b"
      [ "${#name}" -lt 4 ] || find tests -name "test_*${name%s}*.py"
      ;;
  esac
}

# First the one that asks the server, then the tests that were changed, then the ones that most of the
# changed files point to. The tests in test_rag need the packages of the rag extra.
mapfile -t files < <({
  tests_with 'sudoo\.mcp\.server|from sudoo\.mcp import .*server' | xargs -r ls -Sr | head -n 1
  sed -n 's#^\(tests/.*test_[^/]*\.py\)$#\1#p' <<<"$changed" | while IFS= read -r f; do tests_of "$f"; done
  while IFS= read -r f; do tests_of "$f" | sort -u; done <<<"$changed" | sort | uniq -c | sort -k1,1nr -k2 | awk '{ print $2 }'
} | grep -v '^tests/test_rag/' | awk '!seen[$0]++')
[ "${#files[@]}" -gt 0 ] || { echo "check: found no test to run" >&2; exit 1; }
left=$((${#files[@]} - MAX_FILES))
files=("${files[@]:0:MAX_FILES}")
echo "check: $(grep -c . <<<"$changed") changed files, ${#files[@]} test files"
[ "$left" -le 0 ] || echo "check: $left more test files belong to this change and wait for the whole suite"
if [ "$list" -eq 1 ]; then printf '  %s\n' "${files[@]}"; exit 0; fi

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

uv=(uv run --quiet --extra dev --extra mcp)
"${uv[@]}" true || exit 1 # installs the packages once, before the parts need them
part "ruff check" "${uv[@]}" ruff check sudoo tests
part "ruff format" "${uv[@]}" ruff format --check sudoo tests
# Each part is sorted: pytest loses the fixtures of a directory it comes back to.
for ((i = 0; i < PARTS; i++)); do
  mapfile -t share < <(find "${files[@]}" -printf '%s %p\n' | sort -k1,1nr | awk -v n="$PARTS" -v i="$i" '(NR - 1) % n == i { print $2 }' | sort)
  [ "${#share[@]}" -eq 0 ] || part "tests" "${uv[@]}" pytest -q -p no:cacheprovider "${share[@]}"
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
