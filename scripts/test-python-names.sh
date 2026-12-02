#!/usr/bin/env bash
# A Python module calls only the public names of another module. A call like
# `other._helper(` breaks when `other` renames its helper, with no sign of it in
# the file being edited, and the repo has no Python linter to catch it
# (AS-0158). This test greps the tracked host and service modules for
# `module._name(` and fails on any call not listed below.
#
# ALLOWED lists the calls that stay: Hermes's own SessionDB, which is upstream
# code. BASELINE lists the calls that were there when the test was added; the
# sweep (AS-0158, phase 10 of the 2026-12-02 cleanup plan) makes those names
# public and empties it. Each entry allows one occurrence of that call in that
# file, so a second copy of a baselined call still fails. Drop an entry when
# its call goes away; the test fails on entries that no longer match.
#
#   bash scripts/test-python-names.sh
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"

ALLOWED='
scripts/lib/sessions_move.py db._read_ctx
'

BASELINE='
compose/bitwarden-broker/broker/server.py digest_redaction._valid_base
compose/email-imap/lib/mail_index.py mail_imap_conn._path
compose/email-imap/lib/mail_index.py mail_imap_conn._path
scripts/lib/addon_cli.py am._share_auth_secrets
scripts/lib/addon_cli.py am._key_problem
scripts/lib/addon_cli.py store._instance_values
scripts/lib/addon_cli.py store._instance_values
scripts/lib/addon_cli.py store._inst_schema
scripts/lib/addon_store.py am._default_fits
scripts/lib/addon_store.py am._default_fits
scripts/twenty_admin.py addon_store._instance_values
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

# Matches each call against ALLOWED and BASELINE, one entry per occurrence,
# then reports unlisted calls and unused baseline entries.
report="$(awk '
  FNR == 1 { part++ }
  part == 1 && NF == 2 { allowed[$1 " " $2] = 1; next }
  part == 2 && NF == 2 { base[$1 " " $2]++; next }
  part == 3 && NF == 3 {
    key = $2 " " $3
    if (key in allowed) next
    if (base[key] > 0) { base[key]--; next }
    split($3, t, ".")
    printf "FAIL %s: %s is private to %s; make it public and list it in the module docstring\n", $1, $3, t[1]
  }
  END {
    for (k in base) if (base[k] > 0)
      printf "FAIL baseline entry \"%s\" no longer matches a call; remove it from scripts/test-python-names.sh\n", k
  }' <(printf '%s\n' "$ALLOWED") <(printf '%s\n' "$BASELINE") <(printf '%s\n' "$calls"))"

if [[ -n "$report" ]]; then
  printf '%s\n' "$report" >&2
  exit 1
fi
echo "ok: no Python module calls another module's private names outside the baseline"
