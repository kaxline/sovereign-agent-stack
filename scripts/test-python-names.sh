#!/usr/bin/env bash
# A Python module calls only the public names of another module. A call like
# `other._helper(` breaks when `other` renames its helper, with no sign of it in
# the file being edited, and the repo has no Python linter to catch it
# (AS-0158). This test greps the tracked host and service modules for
# `module._name(` and fails on any call not listed in ALLOWED.
#
# ALLOWED holds calls into code this repo doesn't own: Hermes's own SessionDB,
# which is upstream. Each entry is "file module._name"; the test fails on an
# entry that no longer matches a call, so drop it when the call goes away.
#
#   bash scripts/test-python-names.sh
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"

ALLOWED='
scripts/lib/sessions_move.py db._read_ctx
'

# Tracked files only, as they are in the working tree.
pattern='(^|[^A-Za-z0-9_.])[a-z][a-z0-9_]*\._[a-z][a-z0-9_]*\('
hits="$(git grep -nE "$pattern" -- \
  'scripts/*.py' 'scripts/lib/*.py' 'imessage/lib/*.py' 'imessage/mcp/*.py' \
  'compose/bitwarden-broker/*/*.py' 'compose/email-imap/lib/*.py' \
  ':!scripts/test-*' || true)"

# One "file:line file module._name" row per call; a line can hold several.
# self, cls, os, sys and _m are not modules of this repo.
calls="$(printf '%s\n' "$hits" | awk '
  NF == 0 { next }
  {
    split($0, p, ":"); file = p[1]; line = p[2]
    # The leading space stands in for the pattern'"'"'s line-start case.
    rest = " " substr($0, length(file) + length(line) + 3)
    re = "[^A-Za-z0-9_.][a-z][a-z0-9_]*[.]_[a-z][a-z0-9_]*[(]"
    while (match(rest, re)) {
      tok = substr(rest, RSTART, RLENGTH - 1)
      rest = substr(rest, RSTART + RLENGTH)
      tok = substr(tok, 2)
      split(tok, t, ".")
      if (t[1] ~ /^(self|cls|os|sys|_m)$/) continue
      print file ":" line, file, tok
    }
  }')"

# Reports calls not in ALLOWED and ALLOWED entries that match no call.
report="$(awk '
  FNR == 1 { part++ }
  part == 1 && NF == 2 { allowed[$1 " " $2] = 0; next }
  part == 2 && NF == 3 {
    key = $2 " " $3
    if (key in allowed) { allowed[key]++; next }
    split($3, t, ".")
    printf "FAIL %s: %s is private to %s; make it public and list it in the module docstring\n", $1, $3, t[1]
  }
  END {
    for (k in allowed) if (allowed[k] == 0)
      printf "FAIL ALLOWED entry \"%s\" no longer matches a call; remove it from scripts/test-python-names.sh\n", k
  }' <(printf '%s\n' "$ALLOWED") <(printf '%s\n' "$calls"))"

if [[ -n "$report" ]]; then
  printf '%s\n' "$report" >&2
  exit 1
fi
echo "ok: no Python module calls another module's private names"
