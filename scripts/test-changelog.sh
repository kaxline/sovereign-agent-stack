#!/bin/sh
# Every bullet in CHANGELOG.md sits under a `###` heading (Upgrade steps,
# Changes, ...), not straight under a release's `##` heading.
# .gitattributes merges CHANGELOG.md with the union driver, which keeps both
# sides' new bullets without a conflict but can place one side's above the
# first `###` of the section. This test catches that placement.
set -eu

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
stray="$(awk '
  /^## /  { section = $0; in_sub = 0; next }
  /^### / { in_sub = 1; next }
  /^- / && section != "" && !in_sub { print "  line " NR ": under \"" section "\" before its first ### heading" }
' "$ROOT/CHANGELOG.md")"
if [ -n "$stray" ]; then
  echo "FAIL: CHANGELOG.md has bullets outside a ### section, often left by a union merge; move them under the right heading:" >&2
  printf '%s\n' "$stray" >&2
  exit 1
fi
echo "ok: every CHANGELOG.md bullet is under a ### heading"
