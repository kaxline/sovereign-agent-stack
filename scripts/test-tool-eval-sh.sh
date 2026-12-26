#!/usr/bin/env bash
# scripts/tool-eval.sh run: every selected case runs, although `docker compose
# exec` forwards its stdin and the cases are read from a loop's. A temp stack
# root with made-up cases, and a stub docker that reads its stdin to the end,
# as the real one does.
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
# shellcheck source=lib/testkit.sh
. "${ROOT}/scripts/lib/testkit.sh"
tmp="$(mktemp -d)"
trap 'rm -rf "$tmp"' EXIT

mkdir -p "$tmp/stack/scripts" "$tmp/stack/compose/hermes" "$tmp/stack/eval/tool-calling" "$tmp/bin"
cp -R "$ROOT/scripts/lib" "$ROOT/scripts/tool-eval.sh" "$ROOT/scripts/tool_eval_cases.py" "$tmp/stack/scripts/"
cp "$ROOT/compose/hermes/tool_eval_trace.py" "$ROOT/compose/hermes/stack_tool_aliases.py" "$tmp/stack/compose/hermes/"
printf 'API_SERVER_KEY=synthetic\n' > "$tmp/stack/compose/hermes/browser.env"
printf 'COMPOSE_PROFILES=core\n' > "$tmp/stack/.env"
cat > "$tmp/stack/eval/tool-calling/cases.yaml" <<'YAML'
cases:
  - id: one
    prompt: "say one"
  - id: two
    expect_file: /tmp/two.txt
    prompt: "say two"
  - id: three
    prompt: "say three"
YAML
cat > "$tmp/bin/docker" <<'SH'
#!/bin/sh
case "$*" in
  *" ps "*) echo hermes; exit 0 ;;
esac
cat > /dev/null
case "$*" in
  *" rm -f "*) exit 0 ;;
esac
printf '{"choices": [{"message": {"content": "ok"}}]}\n200'
SH
chmod +x "$tmp/bin/docker"

ran() {
  python3 -I -c 'import json,sys; print(" ".join(r["id"] for r in json.load(open(sys.argv[1]))))' \
    "$tmp/stack/data/hermes/eval/last-run.json"
}

PATH="$tmp/bin:$PATH" ENV_FILE="$tmp/stack/.env" bash "$tmp/stack/scripts/tool-eval.sh" run all \
  > "$tmp/out" 2>&1 < /dev/null || fail "run all: $(cat "$tmp/out")"
[ "$(ran)" = "one two three" ] || fail "run all ran only: $(ran)"
echo "OK tool-eval.sh runs every case"
