#!/usr/bin/env bash
# stack_python with STACK_PYTHON=host gives a python3 with no CA bundle of its
# own the system bundle as SSL_CERT_FILE, and leaves every other case alone
# (Boundary CR 0062 R1). python3 is a stub on PATH: it passes the version
# check, answers the CA probe from STUB_HAS_CA, and otherwise prints the
# SSL_CERT_FILE it was run with.
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
# shellcheck source=lib/testkit.sh
. "${ROOT}/scripts/lib/testkit.sh"
tmp="$(cd "$(mktemp -d)" && pwd -P)"
trap 'rm -rf "$tmp"' EXIT

mkdir -p "$tmp/bin"
cat > "$tmp/bin/python3" <<'SH'
#!/usr/bin/env bash
for a in "$@"; do
  case "$a" in
    *get_default_verify_paths*)
      if [ "${STUB_HAS_CA:-0}" = 1 ]; then echo yes; else echo no; fi
      exit 0 ;;
    *version_info*) exit 0 ;;
  esac
done
printf '%s\n' "${SSL_CERT_FILE-unset}"
SH
chmod +x "$tmp/bin/python3"

# The bundle host_ca_bundle should pick on this OS: the first that exists.
if [ "$(uname -s)" = Darwin ]; then
  candidates="/etc/ssl/cert.pem"
else
  candidates="/etc/ssl/certs/ca-certificates.crt /etc/pki/tls/certs/ca-bundle.crt /etc/ssl/cert.pem"
fi
want=""
for f in $candidates; do
  if [ -s "$f" ]; then want="$f"; break; fi
done

# run [VAR=VALUE...]: stack_python's output with the stub first on PATH.
# The single quotes are deliberate: the inner bash expands $1.
# shellcheck disable=SC2016
run() {
  env -u SSL_CERT_FILE -u SSL_CERT_DIR PATH="$tmp/bin:$PATH" STACK_PYTHON=host "$@" \
    bash -c '. "$1/scripts/lib/python.sh"; stack_python --mount /x --env Y script.py' _ "$ROOT"
}

# expect GOT WANT LABEL
expect() {
  if [ "$1" = "$2" ]; then ok "$3"; else bad "$3: got $1, want $2"; fi
}

if [ -n "$want" ]; then
  got="$(run STUB_HAS_CA=0)"
  expect "$got" "$want" "no CA bundle: SSL_CERT_FILE is the system bundle"
else
  soft_skip "no system CA bundle on this host (tried $candidates)"
fi

got="$(run STUB_HAS_CA=1)"
expect "$got" unset "own CA bundle: SSL_CERT_FILE left unset"

got="$(run STUB_HAS_CA=0 SSL_CERT_FILE=/opt/mine.pem)"
expect "$got" /opt/mine.pem "a set SSL_CERT_FILE is kept"

got="$(run STUB_HAS_CA=0 SSL_CERT_DIR=/opt/certs)"
expect "$got" unset "a set SSL_CERT_DIR is left to OpenSSL"

# The probe answers yes or no under the real host python3, so an error in it
# can't pass as "no bundle".
real="$(bash -c '. "$1/scripts/lib/python.sh"; python3 -I -c "$HOST_CA_PROBE"' _ "$ROOT" 2>&1 || true)"
case "$real" in
  yes | no) ok "probe answers under the real python3 ($real)" ;;
  *) bad "probe under the real python3: $real" ;;
esac

finish "OK host CA bundle"
