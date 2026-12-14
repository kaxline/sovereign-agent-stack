#!/bin/sh
# Which MAIL_MCP_ENABLED values mail-triage-cron.sh create accepts (and
# MESSAGES_MCP_ENABLED values messages-triage-cron.sh accepts): the same
# set as sync-profiles.sh and addon_manifest.truthy (1, true, yes, on, any
# case). Runs a copy of the script in a scratch root whose .env is made up and
# which has no Hermes config, so an accepted flag stops at the next check. Then
# checks how create treats each /watermark answer.
set -eu

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
# shellcheck source=lib/testkit.sh
. "${ROOT}/scripts/lib/testkit.sh"
tmp="$(mktemp -d)"
trap 'rm -rf "$tmp"' EXIT
mkdir -p "${tmp}/scripts/lib"
cp "${ROOT}/scripts/mail-triage-cron.sh" "${ROOT}/scripts/messages-triage-cron.sh" "${tmp}/scripts/"
cp "${ROOT}/scripts/lib/env.sh" "${ROOT}/scripts/lib/triage-cron.sh" "${tmp}/scripts/lib/"

create() {
  printf '%s_MCP_ENABLED=%s\n' "${2:-MAIL}" "$1" > "${tmp}/.env"
  bash "${tmp}/scripts/${3:-mail}-triage-cron.sh" create 2>&1 || true
}

for on in 1 true TRUE yes Yes on ON; do
  out="$(create "$on")"
  case "$out" in
    *"the default Hermes profile has no mail MCP"*) ;;
    *) fail "MAIL_MCP_ENABLED=${on} should pass the flag check ($out)" ;;
  esac
done
for off in 0 false off no ""; do
  out="$(create "$off")"
  case "$out" in
    *"MAIL_MCP_ENABLED is off"*) ;;
    *) fail "MAIL_MCP_ENABLED=${off} should be refused ($out)" ;;
  esac
done

for on in 1 yes ON; do
  out="$(create "$on" MESSAGES messages)"
  case "$out" in
    *"messages-triage-cron: the default Hermes profile has no messages MCP"*) ;;
    *) fail "MESSAGES_MCP_ENABLED=${on} should pass the flag check ($out)" ;;
  esac
done
for off in 0 off ""; do
  out="$(create "$off" MESSAGES messages)"
  case "$out" in
    *"messages-triage-cron: MESSAGES_MCP_ENABLED is off"*) ;;
    *) fail "MESSAGES_MCP_ENABLED=${off} should be refused ($out)" ;;
  esac
done

# The watermark probe before create: what each answer from /watermark does.
# A stub docker plays hermes and prints the status in $CODE (none: no answer).
mkdir -p "${tmp}/bin"
cat > "${tmp}/bin/docker" <<'STUB'
#!/bin/sh
[ -n "${CODE:-}" ] || exit 1
printf '%s\n' "$CODE"
STUB
chmod +x "${tmp}/bin/docker"
check() {
  CODE="$1" PATH="${tmp}/bin:${PATH}" bash -c '. "$1"; _tc_name=mail-triage; triage_watermark_check mail-mcp; echo continued' \
    _ "${tmp}/scripts/lib/triage-cron.sh" 2>&1 || true
}
out="$(check 200)"
[ "$out" = continued ] || fail "200 should pass silently ($out)"
out="$(check 503)"
case "$out" in *"mail-mcp can't open its index yet"*continued) ;; *) fail "503 should warn and go on ($out)" ;; esac
out="$(check 404)"
case "$out" in *"image is out of date"*) ;; *) fail "404 should stop with a rebuild hint ($out)" ;; esac
case "$out" in *continued*) fail "404 should stop ($out)" ;; esac
out="$(check "")"
case "$out" in *"hermes can't reach http://mail-mcp:8000/watermark"*) ;; *) fail "no answer should stop ($out)" ;; esac
case "$out" in *continued*) fail "no answer should stop ($out)" ;; esac

printf 'OK mail-triage-cron and messages-triage-cron flag values and watermark probe\n'
