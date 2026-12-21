#!/usr/bin/env bash
# scripts/env.sh and the shared .env writers in scripts/lib/env.sh: atomic
# replacement beside the file, kept mode and symlink, the client allowlist,
# idempotence and the --json result.
set -eu

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
# shellcheck source=lib/testkit.sh
. "${ROOT}/scripts/lib/testkit.sh"

tmp="$(mktemp -d)"
trap 'rm -rf "$tmp"' EXIT

# shellcheck source=lib/env.sh
. "${ROOT}/scripts/lib/env.sh"

# --- lib/env.sh: env_get ---------------------------------------------------
# First match wins; one layer of matching quotes comes off.
g="${tmp}/get.env"
cat > "$g" <<'EOF'
PLAIN=abc
DQ="a b"
SQ='a b'
NESTED="'x'"
NESTED2='"x"'
LEAD_DQ="abc
TRAIL_DQ=abc"
LEAD_SQ='abc
MIXED="abc'
INNER=Keith's KB
EQ="a=b"
QUOTE_ONLY="
EMPTY_DQ=""
EMPTY=
DUP=first
DUP=second
EOF
eg() { ENV_FILE="$g" env_get "$@"; }
check_get() {
  local got
  got="$(eg "$1" "${3:-}")"
  [ "$got" = "$2" ] || fail "env_get $1: want [$2], got [$got]"
}
check_get PLAIN 'abc'
check_get DQ 'a b'
check_get SQ 'a b'
check_get NESTED "'x'"
check_get NESTED2 '"x"'
check_get LEAD_DQ '"abc'
check_get TRAIL_DQ 'abc"'
check_get LEAD_SQ "'abc"
check_get MIXED "\"abc'"
check_get INNER "Keith's KB"
check_get EQ 'a=b'
check_get QUOTE_ONLY '"'
check_get EMPTY_DQ 'dflt' dflt
check_get EMPTY 'dflt' dflt
check_get MISSING 'dflt' dflt
check_get MISSING ''
check_get DUP 'first'
[ "$(ENV_FILE="${tmp}/none.env" env_get PLAIN dflt)" = dflt ] || fail "env_get without a file"
(cd "$tmp" && cp "$g" .env && [ "$(env_get DQ)" = 'a b' ]) || fail "env_get reads ./.env by default"
rm -f "${tmp}/.env"
[ "$(env_get_file "$g" SQ)" = 'a b' ] || fail "env_get_file"

# --- lib/env.sh: gateway_topology ------------------------------------------
# 019-pin-profile-gateways' rule: a valid topology wins, an invalid one warns
# and means standalone, unset falls back to HERMES_PIN_STANDALONE_GATEWAYS.
topo_env="${tmp}/topology.env"
check_topology() { # want topology pin [env-file topology]
  local got err
  : > "$topo_env"
  [ -z "${4:-}" ] || printf 'HERMES_GATEWAY_TOPOLOGY=%s\n' "$4" > "$topo_env"
  got="$(ENV_FILE="$topo_env" HERMES_GATEWAY_TOPOLOGY="$2" HERMES_PIN_STANDALONE_GATEWAYS="$3" \
    gateway_topology 2> "${tmp}/topology.err")"
  err="$(cat "${tmp}/topology.err")"
  [ "$got" = "$1" ] || fail "gateway_topology [$2] pin [$3] file [${4:-}]: want $1, got [$got]"
  case "$2${4:-}" in
    *bogus*) [ -n "$err" ] || fail "gateway_topology [$2${4:-}]: no warning" ;;
    *) [ -z "$err" ] || fail "gateway_topology [$2] pin [$3]: unexpected stderr [$err]" ;;
  esac
}
check_topology standalone '' 1
check_topology multiplex '' 0
check_topology multiplex '' off
check_topology multiplex ' Multiplex ' 1
check_topology standalone standalone 0
check_topology standalone bogus 0
check_topology standalone bogus 1
check_topology standalone '' 0 bogus
check_topology multiplex '' 1 multiplex

# --- lib/env.sh: env_true ---------------------------------------------------
# addon_manifest.truthy's rule: 1, true, yes, on, any case, ends trimmed.
t="${tmp}/true.env"
printf '%s\n' 'A=1' 'B=True' 'C=YES' 'D=on' 'E=" on "' 'F=0' 'G=off' 'H=nope' 'I=' 'J=t rue' > "$t"
for k in A B C D E; do ENV_FILE="$t" env_true "$k" || fail "env_true $k: want true"; done
for k in F G H I J MISSING; do
  if ENV_FILE="$t" env_true "$k"; then fail "env_true $k: want false"; fi
done
ENV_FILE="$t" env_true MISSING yes || fail "env_true default yes: want true"
if ENV_FILE="$t" env_true I 0; then fail "env_true empty with default 0: want false"; fi
# Python's own rule agrees on every value above.
for k in A B C D E F G H I J; do
  v="$(ENV_FILE="$t" env_get "$k")"
  py="$(python3 -c 'import sys; sys.path.insert(0, sys.argv[1]); import addon_manifest as m; print(int(m.truthy(sys.argv[2])))' "${ROOT}/scripts/lib" "$v")"
  sh=0; ENV_FILE="$t" env_true "$k" && sh=1
  [ "$py" = "$sh" ] || fail "env_true $k=[$v]: shell $sh, addon_manifest.truthy $py"
done
# env_truthy is the same rule on a value, and the hermes-container copies
# (bootstrap is_true, its auto-title flag, the Buzz proxy) agree with it.
for v in 1 on True ' 1 ' YES ' On ' 0 off no '' 't rue' nope; do
  sh=0; env_truthy "$v" && sh=1
  py="$(python3 -c 'import sys; sys.path.insert(0, sys.argv[1]); import addon_manifest as m; print(int(m.truthy(sys.argv[2])))' "${ROOT}/scripts/lib" "$v")"
  [ "$py" = "$sh" ] || fail "env_truthy [$v]: shell $sh, addon_manifest.truthy $py"
  bs=0; sh -c "$(fn_source "${ROOT}/compose/hermes/bootstrap-api-profile.sh" is_true)"'
is_true "$1"' _ "$v" && bs=1
  [ "$bs" = "$sh" ] || fail "bootstrap is_true [$v]: $bs, env_truthy $sh"
  out="$(HERMES_BUZZ_ENABLED="$v" BUZZ_RELAY_URL=wss://relay.example.com bash "${ROOT}/compose/hermes/s6/buzz-localhost-proxy/run" 2>&1 || true)"
  bz=1; case "$out" in *"HERMES_BUZZ_ENABLED off"*) bz=0 ;; esac
  [ "$bz" = "$sh" ] || fail "s6 buzz-localhost-proxy HERMES_BUZZ_ENABLED=[$v]: $bz, env_truthy $sh"
done
# The auto-title flag's on spellings are is_true's.
# shellcheck disable=SC2016 # matches the literal "$_title" in the bootstrap
title_case="$(sed -n '/case "\$_title" in/,/esac/p' "${ROOT}/compose/hermes/bootstrap-api-profile.sh")"
case "$title_case" in *'1|true|yes|on) TITLE_ENABLED=true'*) ;; *) fail "bootstrap auto-title: on spellings differ from is_true" ;; esac
# shellcheck disable=SC2016 # literal text in the bootstrap
grep -q '_title="${_title#' "${ROOT}/compose/hermes/bootstrap-api-profile.sh" || fail "bootstrap auto-title: value not trimmed"

# No inline copies of the rule in any tracked shell file or the Makefile.
# The allowed lines are the rule itself (env_truthy), the hermes-container
# copies checked against it above, and agent-create.sh's WITH=, an argument
# rather than a .env flag. Each entry is path, a tab, then the line trimmed.
flag_allowed="$(printf '%s\t%s\n' \
  scripts/lib/env.sh '1 | true | yes | on) return 0 ;;' \
  compose/hermes/bootstrap-api-profile.sh '1|true|yes|on) return 0 ;;' \
  compose/hermes/bootstrap-api-profile.sh '1|true|yes|on) TITLE_ENABLED=true ;;' \
  scripts/agent-create.sh 'buzz|1|true|yes) attach_buzz=1 ;;')"
flag_hits="$(cd "$ROOT" && git grep -nE '1 ?\| ?true ?\| ?(TRUE|yes)' -- '*.sh' Makefile ':!scripts/test-*' || true)"
while IFS= read -r hit; do
  [ -n "$hit" ] || continue
  path="${hit%%:*}"
  text="${hit#*:}"; lineno="${text%%:*}"; text="${text#*:}"
  text="${text#"${text%%[![:space:]]*}"}"
  text="${text%"${text##*[![:space:]]}"}"
  if ! printf '%s\n' "$flag_allowed" | grep -qxF "$(printf '%s\t%s' "$path" "$text")"; then
    fail "${path}:${lineno}: spells truthiness inline (${text}); use env_true from scripts/lib/env.sh, or is_true in the hermes bootstrap"
  fi
done <<EOF
${flag_hits}
EOF

# --- lib/env.sh: has_compose_profile --------------------------------------------
# Whitespace around entries doesn't hide them; a prefix doesn't match.
p="${tmp}/profiles.env"
unset COMPOSE_PROFILES
ENV_FILE="${tmp}/none.env" has_compose_profile core || fail "has_compose_profile: core is the default"
printf 'COMPOSE_PROFILES="a, b"\n' > "$p"
ENV_FILE="$p" has_compose_profile a || fail "has_compose_profile a in \"a, b\""
ENV_FILE="$p" has_compose_profile b || fail "has_compose_profile b in \"a, b\""
if ENV_FILE="$p" has_compose_profile core; then fail "has_compose_profile: core listed in \"a, b\""; fi
printf 'COMPOSE_PROFILES=core,mail-drafts\n' > "$p"
if ENV_FILE="$p" has_compose_profile mail; then fail "has_compose_profile: mail matched mail-drafts"; fi
# An exported COMPOSE_PROFILES wins over .env, as it does for compose.
COMPOSE_PROFILES="core,todo" ENV_FILE="$p" has_compose_profile todo || fail "has_compose_profile: exported todo ignored"
if COMPOSE_PROFILES="core,todo" ENV_FILE="$p" has_compose_profile a; then fail "has_compose_profile: .env read despite exported COMPOSE_PROFILES"; fi
[ "$(COMPOSE_PROFILES="x, y" ENV_FILE="$p" compose_profiles)" = "x, y" ] || fail "compose_profiles: environment"
[ "$(ENV_FILE="$p" compose_profiles)" = "core,mail-drafts" ] || fail "compose_profiles: .env"
[ "$(ENV_FILE="${tmp}/none.env" compose_profiles)" = core ] || fail "compose_profiles: default core"
# corpus.sh and kb-eval-fixture.sh check rag with it rather than matching the list inline.
for f in corpus.sh kb-eval-fixture.sh; do
  grep -q 'has_compose_profile rag' "${ROOT}/scripts/${f}" || fail "${f}: use has_compose_profile"
done

# --- lib/env.sh: valid_slug ---------------------------------------------------
# addon_store.SLUG_RE: a lowercase letter, then at most 30 of a-z, 0-9 and -.
for v in a main my-budget-2 "a$(printf '%030d' 0)"; do
  valid_slug "$v" || fail "valid_slug [$v]: want valid"
done
for v in "" 1a -a Main a_b "a b" "a$(printf '%031d' 0)" "$(printf 'a\nb')"; do
  if valid_slug "$v"; then fail "valid_slug [$v]: want invalid"; fi
done
for s in scripts/crm.sh scripts/budget.sh scripts/vault.sh; do
  if grep -q 'a-z\]\[a-z0-9-\]' "${ROOT}/${s}"; then fail "${s} spells the slug rule inline; use valid_slug"; fi
done

# env_get keeps a trailing " # comment" as part of the value (compose drops
# it), and setup.sh copies .env.example to .env, so comments go on their own
# line there.
inline="$(grep -nE '^[A-Za-z_][A-Za-z0-9_]*=[^"'"'"'#]*[[:space:]]#' "${ROOT}/.env.example" || true)"
[ -z "$inline" ] || fail ".env.example has inline comments: ${inline}"

# Every .env.example key needs a reader: a ${KEY} or $KEY in compose YAML, or
# the word in tracked scripts, compose, upgrades, Makefile, n8n, imessage or
# addons (Markdown and YAML aside). A comment or docstring mention there
# counts as a read. Keys nothing reads look configurable but do nothing
# (AS-0092, AS-0118, AS-0150, AS-0160). env_unread_baseline lists keys still
# waiting for removal; keep it empty.
env_unread_baseline=""
# shellcheck disable=SC2016  # regexes: $ and {} match those characters
env_unread="$(cd "$ROOT" && grep -oE '^#? ?[A-Z][A-Z0-9_]+=' .env.example | tr -d '# =' | sort -u \
  | while read -r k; do
      git grep -qE "\\\$\{${k}[:}?-]|\\\$${k}([^A-Z0-9_]|\$)" -- '*.yml' '*.yaml' \
        || git grep -qw "$k" -- scripts compose upgrades Makefile n8n imessage addons \
          ':!*.md' ':!*.yml' ':!*.yaml' \
        || echo "$k"
    done)"
for k in $env_unread; do
  case " ${env_unread_baseline} " in *" ${k} "*) continue ;; esac
  fail "${k} in .env.example is not read: compose never interpolates it and no script reads it; delete it or pass it through a compose file (a comment or docstring mention in a script also counts as a read)"
done

# Running and health checks go through svc_running, service_health and
# wait_service_healthy (AS-0039, AS-0110, AS-0157). The pattern catches a
# container-id test, a ps piped to grep -q and a State.Health.Status read;
# a container-id lookup for exec does not match. svc_check_baseline holds
# "FILE COUNT" lines for copies waiting for a sweep; keep it empty.
svc_check_baseline=""
# shellcheck disable=SC2016  # a regex: $ and {} match those characters
svc_check_re='-[nz] "\$\$?\((docker compose|compose_with_profile [a-z-]+) ps |ps (--status running )?(-q )?[a-z$"{}-]+ [^|]*\| *grep -q|ps -q --status running [a-z]|State\.Health\.Status'
svc_checks="$(cd "$ROOT" && git ls-files 'scripts/*.sh' 'scripts/lib/*.sh' Makefile \
  | grep -vxE 'scripts/lib/env\.sh|scripts/lib/doctor-kit\.sh|scripts/test-.*' \
  | xargs grep -cE -e "$svc_check_re" | grep -v ':0$' || true)"
while IFS=: read -r f n; do
  [ -n "$f" ] || continue
  allowed="$(printf '%s\n' "$svc_check_baseline" | awk -v f="$f" '$1 == f { print $2 }')"
  [ "$n" -le "${allowed:-0}" ] \
    || fail "${f} has ${n} hand-written running or health checks (baseline ${allowed:-0}): use svc_running / service_health / wait_service_healthy from scripts/lib/env.sh"
done <<< "$svc_checks"

# These read .env through lib/env.sh alone (AS-0006, AS-0014). install.sh
# keeps its own reader because it runs before the checkout exists.
for s in scripts/doctor.sh scripts/coding-root.sh scripts/context-root.sh \
  scripts/agent-create.sh scripts/lib/data-root.sh scripts/setup.sh scripts/up.sh \
  scripts/lib/python.sh Makefile scripts/corpus.sh scripts/kb-eval-fixture.sh \
  scripts/opencode-smoke-fixture.sh scripts/reset-neo4j-password.sh \
  scripts/agent-attach-buzz.sh scripts/bootstrap-buzz.sh scripts/buzz-admin.sh \
  scripts/buzz-relay.sh scripts/install-buzz-cli.sh scripts/sync-buzz-profile.sh \
  scripts/sync-signal-profile.sh scripts/mail-triage-cron.sh \
  scripts/messages-triage-cron.sh; do
  if grep -q '^ *env_get() {' "${ROOT}/${s}"; then
    fail "${s} defines its own env_get"
  fi
  # A KEY= reader; doctor's bw_get reads another format (spaces around =).
  # shellcheck disable=SC2016  # a regex: $ and {} match those characters
  if grep -E -q '\^[A-Za-z_${}]+=.*cut -d= -f2-' "${ROOT}/${s}"; then
    fail "${s} reads .env with grep | cut instead of env_get"
  fi
  # Sourcing runs .env as shell, which compose's format is not.
  if grep -E -q '(^|[;&[:space:]])(source|\.)[[:space:]]+"?[^[:space:]"]*\.env"?([[:space:];]|$)' "${ROOT}/${s}"; then
    fail "${s} sources .env instead of reading it with env_get"
  fi
  # The same through a variable (source "$envfile"), or any source between
  # set -a and set +a, which is how a sourced file's keys get exported (AS-0183).
  # shellcheck disable=SC2016  # a regex: $ and {} match those characters
  if grep -E -q '(^|[;&[:space:]])(source|\.)[[:space:]]+"?\$\{?[A-Za-z_]*[Ee][Nn][Vv][A-Za-z_]*\}?"?([[:space:];]|$)' "${ROOT}/${s}" \
    || awk '/(^|[;&[:space:]])set -a/ { on = 1 } /(^|[;&[:space:]])set \+a/ { on = 0 }
      on && /(^|[;&[:space:]])(source|\.)[[:space:]]/ { found = 1 } END { exit !found }' "${ROOT}/${s}"; then
    fail "${s} sources an env file; read its keys with env_get_file instead"
  fi
done

# No tracked script, upgrade or Makefile keeps a private `grep ^KEY= | cut -d= -f2-`
# reader (AS-0170). Named exceptions, each reading something env_get does not:
# doctor.sh and vault.sh read the Bitwarden config format (spaces around =),
# scripts/env.sh and upgrades/v0.3.17.sh read the raw line on purpose (quotes
# kept), and scripts/fixture-prepare.sh is a test stub with no lib on its path.
env_reader_exceptions="scripts/doctor.sh scripts/vault.sh scripts/env.sh upgrades/v0.3.17.sh scripts/fixture-prepare.sh"
# shellcheck disable=SC2016  # a regex: $ and {} match those characters
env_reader_hits="$(cd "$ROOT" && git grep -lE 'grep[^|]*\^[^|]*=[^|]*\|.*cut -d= ?-f ?2-' -- scripts upgrades Makefile \
  ':!scripts/test-*' ':!scripts/lib/env.sh' || true)"
for s in $env_reader_hits; do
  case " ${env_reader_exceptions} " in
    *" ${s} "*) continue ;;
  esac
  fail "${s} reads a .env file with grep | cut; use env_get or env_get_file"
done

# Data-root and ~ expansion live in lib/data-root.sh (AS-0171). Named exceptions:
# doctor-kit.sh reads ASSISTANT_DATA_ROOT with env_get, which follows ENV_FILE
# where data_root_raw reads ${ROOT}/.env; addon.sh's data_env_json expands a ~
# in any data.paths variable, and expand_user_path would also make a relative
# value absolute from ROOT, which changes what the add-on hooks receive.
data_root_exceptions="scripts/lib/doctor-kit.sh scripts/addon.sh"
# shellcheck disable=SC2016  # a regex: $ and {} match those characters
data_root_hits="$(cd "$ROOT" && git grep -lE '/#\\~|== "~/"\*|ASSISTANT_DATA_ROOT:-' -- scripts upgrades Makefile \
  ':!scripts/test-*' ':!scripts/lib/data-root.sh' || true)"
for s in $data_root_hits; do
  case " ${data_root_exceptions} " in
    *" ${s} "*) continue ;;
  esac
  fail "${s} expands ~ or reads ASSISTANT_DATA_ROOT itself; use expand_user_path or data_root_raw from lib/data-root.sh"
done

# --- lib/env.sh: upsert_env and remove_env -------------------------------

f="${tmp}/a.env"
printf 'A=1\nB=2\n' > "$f"
chmod 640 "$f"
TMPDIR="${tmp}/elsewhere-does-not-exist" upsert_env "$f" B 3 \
  || fail "upsert_env must not need TMPDIR"
[ "$(cat "$f")" = "$(printf 'A=1\nB=3')" ] || fail "upsert_env replace: $(cat "$f")"
mode="$(mode_of "$f")"
[ "$mode" = 640 ] || fail "upsert_env kept mode 640, got $mode"
inode_of() { stat -c %i "$1" 2>/dev/null || stat -f %i "$1"; }
ino_before="$(inode_of "$f")"
upsert_env "$f" C 4
[ "$(tail -1 "$f")" = "C=4" ] || fail "upsert_env append"
# An append replaces the file too, rather than writing into it.
[ "$(inode_of "$f")" != "$ino_before" ] || fail "upsert_env append wrote in place"

# Scripts use lib/env.sh's upsert_env; a local copy is how in-place appends
# to .env came back before.
copies="$(grep -l '^upsert_env() {' "${ROOT}"/scripts/*.sh | grep -v '/test-' || true)"
[ -z "$copies" ] || fail "scripts define their own upsert_env: ${copies}"
remove_env "$f" A
grep -q '^A=' "$f" && fail "remove_env left A"
[ -z "$(find "$tmp" -name '.a.env.*')" ] || fail "temp file left behind"

# A symlinked .env (a worktree linking main's) stays a link; the target changes.
real="${tmp}/real.env"
printf 'X=1\n' > "$real"
ln -s "$real" "${tmp}/link.env"
upsert_env "${tmp}/link.env" X 2
[ -L "${tmp}/link.env" ] || fail "upsert_env replaced the symlink"
[ "$(cat "$real")" = "X=2" ] || fail "upsert_env did not write the link target"

# --- scripts/env.sh -------------------------------------------------------
stack="${tmp}/stack"
mkdir -p "${stack}/scripts/lib"
cp "${ROOT}/scripts/env.sh" "${stack}/scripts/"
cp "${ROOT}/scripts/lib/env.sh" "${ROOT}/scripts/lib/json-lines.sh" "${ROOT}/scripts/lib/data-root.sh" \
  "${ROOT}/scripts/lib/stack-lock.sh" "${stack}/scripts/lib/"
printf 'HERMES_AGENT_IMAGE_TAG=v1\nLLM_PROXY_ADMIN_TOKEN=secret\n' > "${stack}/.env"
run() { (cd "$stack" && bash scripts/env.sh "$@"); }

out="$(run set HERMES_AGENT_IMAGE_TAG v2 --json)" || fail "set pin failed: $out"
[ "$out" = '{"phase":"done","key":"HERMES_AGENT_IMAGE_TAG","changed":true}' ] \
  || fail "set result: $out"
before="$(cat "${stack}/.env")"
out="$(run set HERMES_AGENT_IMAGE_TAG v2 --json)"
[ "$out" = '{"phase":"done","key":"HERMES_AGENT_IMAGE_TAG","changed":false}' ] \
  || fail "second set result: $out"
[ "$(cat "${stack}/.env")" = "$before" ] || fail "second set changed the file"

run set LLM_MODEL qwen --json > /dev/null || fail "LLM_MODEL refused"
run set CODING_EXTRA_ROOTS "/a,/b" --json > /dev/null || fail "CODING_ refused"
run set HERMES_EXTRA_WRITE_ROOTS ":/a:/b" --json > /dev/null || fail "HERMES_EXTRA_WRITE_ROOTS refused"
run set HERMES_TERMINAL_BACKEND local --json > /dev/null || fail "terminal backend refused"
run set CALDAV_TZ America/Chicago --json > /dev/null || fail "CALDAV_TZ refused"
out="$(run set LIGHTRAG_LLM_MODEL m --json)" || fail "LIGHTRAG_LLM_MODEL refused: $out"
[ "$out" = '{"phase":"done","key":"LIGHTRAG_LLM_MODEL","changed":true}' ] || fail "lightrag result: $out"
out="$(run set LIGHTRAG_LLM_BINDING_API_KEY '' --json)" || fail "blank LightRAG key refused: $out"
case "$out" in '{"phase":"done"'*) ;; *) fail "blank LightRAG key: $out" ;; esac
run set EMBEDDING_MODEL e --json > /dev/null || fail "EMBEDDING_MODEL refused"
grep -q '^EMBEDDING_MODEL=e$' "${stack}/.env" || fail "EMBEDDING_MODEL not written"
grep -q '^CALDAV_TZ=America/Chicago$' "${stack}/.env" || fail "CALDAV_TZ not written"
grep -q '^LLM_MODEL=qwen$' "${stack}/.env" || fail "LLM_MODEL not written"

out="$(run unset LLM_MODEL --json)" || fail "unset failed: $out"
[ "$out" = '{"phase":"done","key":"LLM_MODEL","changed":true}' ] || fail "unset result: $out"
grep -q '^LLM_MODEL=' "${stack}/.env" && fail "unset left LLM_MODEL"
out="$(run unset LLM_MODEL --json)"
[ "$out" = '{"phase":"done","key":"LLM_MODEL","changed":false}' ] || fail "second unset: $out"
rc=0
out="$(run set LLM_MODEL --json 2> /dev/null)" || rc=$?
[ "$rc" = 2 ] || fail "set without a value exits $rc, want 2"
case "$out" in
  '{"phase":"error","error":"bad_input","step":null,"message":"usage: scripts/env.sh set KEY VALUE [--json] | unset KEY [--json]","logTail":[]}') ;;
  *) fail "set without a value under --json: $out" ;;
esac

expect_refused() {
  key="$1" reason="$2"
  shift 2
  set +e
  out="$(run set "$key" "$@" --json)"
  rc=$?
  set -e
  [ "$rc" = 2 ] || fail "set $key exit $rc, want 2"
  case "$out" in
    *'"phase":"error"'*"\"error\":\"${reason}\""*) ;;
    *) fail "set $key: want error ${reason}, got $out" ;;
  esac
}
expect_refused LLM_PROXY_ADMIN_TOKEN not_allowed x
expect_refused BITWARDEN_ENABLED use_addon_sh 1
expect_refused COMPOSE_PROFILES use_addon_sh core
expect_refused RANDOM_KEY not_allowed x
expect_refused 'BAD KEY' bad_input x
expect_refused LLM_MODEL bad_input "$(printf 'a\nb')"
grep -q '^LLM_PROXY_ADMIN_TOKEN=secret$' "${stack}/.env" || fail "refused set changed a secret"

# Human mode prints nothing on stdout.
out="$(run set LLM_MODEL m2)"
[ -z "$out" ] || fail "human mode stdout: $out"

# --- the config lock ----------------------------------------------------------
lock="${stack}/data/addons/.lock"
mkdir -p "${stack}/data/addons"
{ [ ! -e "$lock" ] && [ ! -L "$lock" ]; } || fail "env.sh left the lock behind"

# A live holder with a client name: busy at once, and the error names it.
sleep 30 &
holder=$!
ln -s "${holder}:laptop:1700000000" "$lock"
set +e
out="$(cd "$stack" && STACK_CLIENT=phone bash scripts/env.sh set LLM_MODEL x --json 2> /dev/null)"
rc=$?
set -e
[ "$rc" = 1 ] || fail "busy exit $rc"
python3 - "$out" "$holder" << 'EOF' || fail "busy line: $out"
import json, sys
d = json.loads(sys.argv[1])
assert d["phase"] == "error" and d["error"] == "busy", d
assert d["holder"] == {"pid": int(sys.argv[2]), "client": "laptop", "since": "2023-11-14T22:13:20Z"}, d
assert "client laptop" in d["message"], d
EOF
[ "$(readlink "$lock")" = "${holder}:laptop:1700000000" ] || fail "busy touched the holder's lock"

# With STACK_LOCK_TIMEOUT the call waits for the holder to let go.
( sleep 2; rm -f "$lock" ) &
out="$(cd "$stack" && STACK_LOCK_TIMEOUT=10 bash scripts/env.sh set LLM_MODEL waited --json)" \
  || fail "waiting for the lock failed: $out"
grep -q '^LLM_MODEL=waited$' "${stack}/.env" || fail "the waiting call did not write"
kill "$holder" 2> /dev/null || true

# A dead holder's lock (a bare PID, as before 0.3.17) is taken over.
ln -s 999999 "$lock"
run set LLM_MODEL tookover --json > /dev/null || fail "dead holder's lock not taken over"
[ ! -L "$lock" ] || fail "lock left after a takeover"

# Ten clients at once, each its own key: every change lands.
pids=""
for n in 0 1 2 3 4 5 6 7 8 9; do
  (cd "$stack" && STACK_CLIENT="c${n}" STACK_LOCK_TIMEOUT=30 bash scripts/env.sh set "LLM_CONCURRENT_${n}" "v${n}" --json > /dev/null) &
  pids="${pids} $!"
done
for pid in $pids; do wait "$pid" || fail "a concurrent set failed"; done
for n in 0 1 2 3 4 5 6 7 8 9; do
  grep -q "^LLM_CONCURRENT_${n}=v${n}$" "${stack}/.env" || fail "concurrent set ${n} lost: $(cat "${stack}/.env")"
done
[ ! -L "$lock" ] || fail "lock left after the concurrent sets"

# --- lib/env.sh: env_placeholder -------------------------------------------
# The values setup.sh replaces; empty is the caller's own case.
for v in change-me change-me-db change_me change_me_x n8n-local-key; do
  env_placeholder "$v" || fail "env_placeholder misses ${v}"
done
for v in "" abc123 xchange-me my-change_me n8n-locals; do
  ! env_placeholder "$v" || fail "env_placeholder takes '${v}'"
done

# --- lib/env.sh: stack_version ---------------------------------------------
# .stack-version wins; else git describe; else "unknown". --release-only takes
# only a vX tag and prints nothing without one.
sv="${tmp}/sv"
mkdir -p "$sv"
[ "$(cd "$sv" && stack_version)" = unknown ] || fail "stack_version without .stack-version or git"
[ -z "$(cd "$sv" && stack_version --release-only)" ] || fail "stack_version --release-only without a source"
printf ' v1.2.3 \nignored\n' > "${sv}/.stack-version"
[ "$(cd "$sv" && stack_version)" = v1.2.3 ] || fail "stack_version ignores .stack-version"
[ "$(cd "$sv" && stack_version --release-only)" = v1.2.3 ] || fail "stack_version --release-only ignores .stack-version"
if command -v git > /dev/null 2>&1; then
  rm "${sv}/.stack-version"
  (
    cd "$sv"
    git init -q . && git -c user.name=t -c user.email=t@example.com commit -q --allow-empty -m one
    git tag later-tag
  )
  head="$(cd "$sv" && git rev-parse --short HEAD)"
  [ "$(cd "$sv" && stack_version)" = later-tag ] || fail "stack_version on a tag: $(cd "$sv" && stack_version)"
  [ -z "$(cd "$sv" && stack_version --release-only)" ] || fail "stack_version --release-only took a non-release tag"
  (cd "$sv" && git tag -d later-tag > /dev/null)
  [ "$(cd "$sv" && stack_version)" = "$head" ] || fail "stack_version untagged should be the short hash"
  (cd "$sv" && git tag v0.9.1)
  [ "$(cd "$sv" && stack_version --release-only)" = v0.9.1 ] || fail "stack_version --release-only on a release tag"
else
  soft_skip "stack_version from git (no git)"
fi

# --- lib/env.sh: script_help ----------------------------------------------
# --help is the whole header: it ends on the header's last line before the
# bash note, for every script that prints its header that way.
h="${tmp}/help.sh"
printf '#!/usr/bin/env bash\n# One.\n#\n#   indented\n# Two.\n#\n# bash 3.2 compatible.\nset -eu\n# not help\n' > "$h"
[ "$(script_help "$h")" = "$(printf 'One.\n\n  indented\nTwo.')" ] || fail "script_help: $(script_help "$h")"
# Not test scripts: this file holds the pattern and would run itself.
# shellcheck disable=SC2016 # the literal call each script makes
grep -l 'script_help "\$0"' "${ROOT}"/scripts/*.sh | grep -v '/test-[^/]*$' > "${tmp}/help-scripts"
while IFS= read -r s; do
  last="$(awk 'NR > 1 && !/^#/ { exit } /^# bash 3\.2 compatible\.$/ { next } /^# ?[^ ]/ { l = $0 } END { sub(/^# ?/, "", l); print l }' "$s")"
  [ "$(bash "$s" --help 2>&1 | tail -1)" = "$last" ] || fail "$(basename "$s") --help stops before its last header line: ${last}"
done < "${tmp}/help-scripts"
[ "$(wc -l < "${tmp}/help-scripts")" -ge 5 ] || fail "fewer scripts than expected call script_help"
grep -rn "sed -n '2,[0-9]*p' \"\$0\"" "${ROOT}/scripts" && fail "a script still prints a hand-counted header range"

# hermes_bootstraps_forced: api then browser, both forced; stops at a failure.
# shellcheck disable=SC2329 # called by hermes_bootstraps_forced
docker() { printf '%s\n' "$*" >> "${tmp}/docker.argv"; [ "$*" != "${DOCKER_FAIL:-}" ]; }
api='compose run --rm -e HERMES_BOOTSTRAP_FORCE=1 hermes-api-bootstrap'
browser='compose run --rm --no-deps -e HERMES_BOOTSTRAP_FORCE=1 hermes-browser-bootstrap'
: > "${tmp}/docker.argv"
hermes_bootstraps_forced || fail "hermes_bootstraps_forced failed with docker succeeding"
[ "$(cat "${tmp}/docker.argv")" = "$(printf '%s\n%s' "$api" "$browser")" ] \
  || fail "hermes_bootstraps_forced ran: $(cat "${tmp}/docker.argv")"
: > "${tmp}/docker.argv"
rc=0; DOCKER_FAIL="$api" hermes_bootstraps_forced || rc=$?
[ "$rc" = 1 ] && [ "$(cat "${tmp}/docker.argv")" = "$api" ] \
  || fail "a failed api bootstrap returns 1 and skips the browser one (rc=${rc})"
unset -f docker

echo "ok env.sh"
