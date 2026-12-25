#!/usr/bin/env bash
# Switches the check before a push on for this clone and all its worktrees:
#
#   bash scripts/install-hooks.sh
#
# To switch it off, delete the file it names.
set -euo pipefail
cd "$(dirname "${BASH_SOURCE[0]}")/.."
if path="$(git config --get core.hooksPath)"; then
  echo "core.hooksPath is '$path', so git reads no other hook. Unset it and run this again." >&2
  exit 1
fi
hook="$(cd "$(git rev-parse --git-common-dir)" && pwd)/hooks/pre-push"
if [ -e "$hook" ] && ! grep -q "scripts/hooks/pre-push" "$hook"; then
  echo "$hook is there already and is not from this script. Move it away and run this again." >&2
  exit 1
fi
mkdir -p "$(dirname "$hook")"
cat >"$hook" <<'HOOK'
#!/usr/bin/env bash
# From scripts/install-hooks.sh: runs scripts/hooks/pre-push of the tree the push is made from.
top="$(git rev-parse --show-toplevel)"
[ -f "$top/scripts/hooks/pre-push" ] && exec bash "$top/scripts/hooks/pre-push" "$@"
echo "pre-push: $top has no scripts/hooks/pre-push. Bring main in first, then push again." >&2
exit 1
HOOK
chmod 755 "$hook"
echo "installed $hook"
