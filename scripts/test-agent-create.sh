#!/usr/bin/env bash
# scripts/agent-create.sh and SOUL.md: the template goes in when this run
# created the profile or the file is still the one Hermes seeded, and an edited
# one is kept, also when it mentions Hermes Agent. A temp stack root, and a
# stub docker whose "container" is that root plus a stand-in hermes_cli.
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
# shellcheck source=lib/testkit.sh
. "${ROOT}/scripts/lib/testkit.sh"
tmp="$(mktemp -d)"
trap 'rm -rf "$tmp"' EXIT

stack="$tmp/stack"
mkdir -p "$stack/scripts" "$stack/compose/hermes" "$stack/data/hermes/profiles" "$tmp/bin" "$tmp/image/hermes_cli"
cp -R "$ROOT/scripts/lib" "$ROOT/scripts/agent-create.sh" "$stack/scripts/"
cp "$ROOT/compose/hermes/agent-soul.template.md" "$stack/compose/hermes/"
printf 'COMPOSE_PROFILES=core\n' > "$stack/.env"
: > "$tmp/image/hermes_cli/__init__.py"
cat > "$tmp/image/hermes_cli/default_soul.py" <<'PY'
DEFAULT_SOUL_MD = "You are Hermes Agent — a synthetic default."
def is_legacy_template_soul(text):
    return text.strip() == "# Hermes Agent, older default"
PY
cat > "$tmp/bin/docker" <<'SH'
#!/bin/sh
case "$*" in
  *" ps "*) echo hermes; exit 0 ;;
  *"hermes profile create "*)
    for name; do :; done
    mkdir -p "data/hermes/profiles/$name"
    printf 'You are Hermes Agent — a synthetic default.' > "data/hermes/profiles/$name/SOUL.md"
    [ -z "${DIE_AFTER_CREATE:-}" ] || exit 1
    exit 0 ;;
  *"/opt/hermes/.venv/bin/python -c "*)
    [ -z "${NO_PYTHON:-}" ] || exit 127
    for code; do :; done
    PYTHONPATH="$IMAGE" exec python3 -c "$code" ;;
esac
echo "unexpected docker $*" >&2
exit 99
SH
chmod +x "$tmp/bin/docker"
export IMAGE="$tmp/image" ENV_FILE="$stack/.env"

create() { PATH="$tmp/bin:$PATH" bash "$stack/scripts/agent-create.sh" "$@" > "$tmp/out" 2>&1 < /dev/null; }
soul() { printf '%s/data/hermes/profiles/%s/SOUL.md' "$stack" "$1"; }

create coder "Coder" || fail "create: $(cat "$tmp/out")"
grep -q '^# Coder$' "$(soul coder)" || fail "a new profile gets the template: $(cat "$(soul coder)")"

# The script's own next step: edit SOUL.md, then run it again.
printf '# Coder\n\nYou work beside Hermes Agent and review its patches.\n' > "$(soul coder)"
create coder "Coder" || fail "rerun: $(cat "$tmp/out")"
# The sibling sync may add its marker block; the role has to stay.
grep -q '^You work beside Hermes Agent' "$(soul coder)" || fail "a rerun replaced an edited SOUL.md: $(cat "$(soul coder)")"

# A run that stopped after the profile was created left Hermes's default.
if DIE_AFTER_CREATE=1 create half "Half"; then fail "a failed profile create must stop the script"; fi
[ -f "$(soul half)" ] || fail "test setup: the partial create should leave a SOUL.md"
create half "Half" || fail "rerun after a partial create: $(cat "$tmp/out")"
grep -q '^# Half$' "$(soul half)" || fail "a seeded default is replaced on a rerun: $(cat "$(soul half)")"
printf '# Hermes Agent, older default\n' > "$(soul half)"
create half "Half" || fail "rerun over an older default: $(cat "$tmp/out")"
grep -q '^# Half$' "$(soul half)" || fail "an older seeded default is replaced: $(cat "$(soul half)")"

# When the check can't run, the file stays.
printf 'You are Hermes Agent — a synthetic default.' > "$(soul half)"
NO_PYTHON=1 create half "Half" || fail "rerun without the check: $(cat "$tmp/out")"
grep -q 'synthetic default' "$(soul half)" || fail "an unchecked SOUL.md is kept"
echo "OK agent-create.sh SOUL.md"
