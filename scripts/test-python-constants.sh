#!/usr/bin/env bash
# A module-level constant in a tracked host or service module is read somewhere.
# The repo has no Python linter, so a constant left behind when its last reader
# goes away stays until someone finds it by hand (AS-0174). This test collects
# every top-level `NAME =` or `NAME: type =` with an upper-case name and fails
# on any name that appears only once in the tracked files other than Markdown,
# which means the definition is its only use.
#
# It counts words with one git grep over the repo rather than one per name, so
# it runs in about a second.
#
# BASELINE holds unread constants that were there when the test was added. The
# test fails on a baseline entry that is now read or gone, so drop it then.
#
#   bash scripts/test-python-constants.sh
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"

BASELINE='
DRAFTS_DIR
EGRESS_WORDS
INDEX_PATH
'

# Tracked files only, as they are in the working tree. Overlay patches and
# tests are left out: patches define constants for the code they write into
# Hermes, and tests define their own fixtures.
names="$(git grep -hoE '^[A-Z][A-Z0-9_]{2,} *(: *[^=]+)?=' -- \
  'scripts/*.py' 'scripts/lib/*.py' 'imessage/lib/*.py' 'imessage/mcp/*.py' \
  'compose/bitwarden-broker/*/*.py' 'compose/email-imap/lib/*.py' 'compose/hermes/*.py' \
  ':!scripts/test-*' ':!scripts/fixtures/*' ':!compose/hermes/patch-*.py' \
  | sed -E 's/ *(:.*)?=$//' | sort -u)"

# "count NAME" for each name: how many times it appears as a whole word.
counts="$(git grep -hoE '[A-Za-z0-9_]+' -- ':!*.md' | awk '
  NR == FNR { if (NF) seen[$0] = 0; next }
  ($0 in seen) { seen[$0]++ }
  END { for (k in seen) print seen[k], k }' <(printf '%s\n' "$names") -)"

report="$(awk '
  FNR == 1 { part++ }
  part == 1 && NF == 1 { baseline[$1] = 0; next }
  part == 2 && NF == 2 {
    if ($2 in baseline) baseline[$2] = ($1 <= 1)
    else if ($1 <= 1)
      printf "FAIL %s is defined at module level and read nowhere; delete it or read it\n", $2
  }
  END {
    for (k in baseline) if (baseline[k] == 0)
      printf "FAIL BASELINE entry %s is read now or gone; remove it from scripts/test-python-constants.sh\n", k
  }' <(printf '%s\n' "$BASELINE") <(printf '%s\n' "$counts") | sort)"

if [[ -n "$report" ]]; then
  printf '%s\n' "$report" >&2
  exit 1
fi
echo "ok: every module-level constant is read"
