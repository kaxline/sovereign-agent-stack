#!/bin/sh
# The Hermes chat privacy rule exists once for Claude (.claude/rules) and once
# for Cursor (.cursor/rules, with front matter). The bodies must match, so an
# edit to one copy fails here until the other gets it too.
set -eu

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
claude="$ROOT/.claude/rules/hermes-chat-privacy.md"
cursor="$ROOT/.cursor/rules/001_hermes_chat_privacy.mdc"

# The .mdc body starts after the closing `---` of its front matter and a blank line.
body="$(awk 'f>=2 {print} /^---$/ {f++}' "$cursor" | sed '1{/^$/d;}')"
if [ "$body" != "$(cat "$claude")" ]; then
  echo "FAIL: ${cursor#"$ROOT"/} body differs from ${claude#"$ROOT"/}" >&2
  printf '%s\n' "$body" | diff "$claude" - >&2 || true
  exit 1
fi
echo "ok: agent rule copies match"
