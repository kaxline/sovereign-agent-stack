#!/usr/bin/env bash
# install-buzz-cli.sh against stub curl, docker, git and cargo; nothing is
# downloaded or built. Checks that the .deb is checked against its SHA-256
# before it is unpacked, that a version with no checksum is not downloaded,
# and that the cargo build stops on a missing ref and builds with --locked.
#
#   bash scripts/test-buzz-cli-install.sh
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
# shellcheck source=lib/testkit.sh
. "${ROOT}/scripts/lib/testkit.sh"
tmp="$(mktemp -d)"
trap 'rm -rf "$tmp"' EXIT

failed=0
check() {
  local label="$1" got="$2" want="$3"
  if [[ "$got" == "$want" ]]; then
    echo "ok: ${label}"
  else
    echo "FAIL: ${label}: got '${got}', want '${want}'"
    failed=1
  fi
}

stack="${tmp}/stack"
mkdir -p "${stack}/scripts"
cp -R "${ROOT}/scripts/lib" "${stack}/scripts/lib"
cp "${ROOT}/scripts/install-buzz-cli.sh" "${stack}/scripts/"
dest="${stack}/data/hermes/.local/bin/buzz"
bin="${tmp}/bin"
mkdir -p "$bin"

# curl -fsSL --retry 3 -o FILE URL: logs the URL and copies $CURL_BODY to FILE.
cat > "${bin}/curl" <<'EOF'
#!/bin/sh
out=""
while [ $# -gt 0 ]; do
  case "$1" in
    -o) out="$2"; shift 2 ;;
    *) url="$1"; shift ;;
  esac
done
printf '%s\n' "$url" >> "$CURL_LOG"
cp "$CURL_BODY" "$out"
EOF
# docker run ... -v DIR:/out -e GIT_REF=REF IMAGE bash -c SCRIPT runs SCRIPT on
# the host with /src and /out moved under the test's tmp; every other docker
# call fails, as when no daemon runs.
cat > "${bin}/docker" <<'EOF'
#!/usr/bin/env bash
[ "$1" = run ] || exit 1
while [ $# -gt 0 ]; do
  case "$1" in
    -v) out="${2%:/out}"; shift 2 ;;
    -e) ref="${2#GIT_REF=}"; shift 2 ;;
    -c) script="$2"; shift 2 ;;
    *) shift ;;
  esac
done
script="${script//\/src/$STUB_SRC}"
script="${script//\/out/$out}"
GIT_REF="$ref" exec bash -c "$script"
EOF
cat > "${bin}/apt-get" <<'EOF'
#!/bin/sh
exit 0
EOF
# git clone --depth 1 --branch REF URL DIR: only $GOOD_REF exists.
cat > "${bin}/git" <<'EOF'
#!/bin/sh
printf '%s\n' "$*" >> "$GIT_LOG"
[ "$1" = clone ] || exit 1
[ "$5" = "$GOOD_REF" ] || { echo "fatal: Remote branch $5 not found" >&2; exit 128; }
mkdir -p "$7"
EOF
cat > "${bin}/cargo" <<'EOF'
#!/bin/sh
printf '%s\n' "$*" >> "$CARGO_LOG"
mkdir -p target/release
head -c 200000 /dev/zero > target/release/buzz
EOF
chmod +x "${bin}"/*

export CURL_LOG="${tmp}/curl.log" GIT_LOG="${tmp}/git.log" CARGO_LOG="${tmp}/cargo.log"
export STUB_SRC="${tmp}/src" GOOD_REF=desktop-v0.5.30
export PATH="${bin}:${PATH}"

# run VAR=VALUE...: runs the install in the stack with the given settings.
run() {
  rm -rf "$STUB_SRC" "${stack}/data" "$CURL_LOG" "$GIT_LOG" "$CARGO_LOG"
  touch "$CURL_LOG" "$GIT_LOG" "$CARGO_LOG"
  rc=0
  out="$(cd "$stack" && env "$@" bash scripts/install-buzz-cli.sh 2>&1)" || rc=$?
}

# --- the checksum table covers the default version -------------------------

default_version="$(sed -n 's/^VERSION=.*env_get BUZZ_CLI_VERSION \([0-9.]*\)).*/\1/p' \
  "${ROOT}/scripts/install-buzz-cli.sh")"
[[ -n "$default_version" ]] || { echo "FAIL: default BUZZ_CLI_VERSION not found"; failed=1; }
eval "$(fn_source "${ROOT}/scripts/install-buzz-cli.sh" deb_sha256)"
check "table has amd64 for ${default_version}" \
  "$(deb_sha256 "${default_version}_amd64" | grep -cE '^[0-9a-f]{64}$')" 1

# --- .deb -------------------------------------------------------------------

printf 'not the deb\n' > "${tmp}/wrong.deb"
run CURL_BODY="${tmp}/wrong.deb" BUZZ_CLI_METHOD=deb BUZZ_CLI_DEB_ARCH=amd64
check "wrong .deb fails" "$([[ "$rc" -ne 0 ]] && echo yes)" yes
check "wrong .deb names the mismatch" "$(grep -c 'SHA-256 is' <<< "$out")" 1
check "wrong .deb installs nothing" "$([[ -e "$dest" ]] && echo yes || echo no)" no

run CURL_BODY="${tmp}/wrong.deb" BUZZ_CLI_METHOD=deb BUZZ_CLI_DEB_ARCH=amd64 BUZZ_CLI_VERSION=9.9.9
check "unlisted version fails" "$([[ "$rc" -ne 0 ]] && echo yes)" yes
check "unlisted version is not downloaded" "$(wc -l < "$CURL_LOG" | tr -d ' ')" 0
check "unlisted version names BUZZ_CLI_DEB_SHA256" "$(grep -c 'set BUZZ_CLI_DEB_SHA256' <<< "$out")" 1

if command -v ar > /dev/null 2>&1; then
  pkg="${tmp}/pkg"
  mkdir -p "${pkg}/root/usr/bin"
  head -c 150000 /dev/zero > "${pkg}/root/usr/bin/buzz"
  (cd "${pkg}/root" && tar -czf ../data.tar.gz ./usr)
  printf '2.0\n' > "${pkg}/debian-binary"
  (cd "$pkg" && ar rcS good.deb debian-binary data.tar.gz)
  sum="$(shasum -a 256 "${pkg}/good.deb" 2> /dev/null || sha256sum "${pkg}/good.deb")"
  run CURL_BODY="${pkg}/good.deb" BUZZ_CLI_METHOD=deb BUZZ_CLI_DEB_ARCH=amd64 \
    BUZZ_CLI_VERSION=9.9.9 BUZZ_CLI_DEB_SHA256="${sum%% *}"
  check "matching .deb installs" "$rc $(wc -c < "$dest" 2> /dev/null | tr -d ' ')" "0 150000"
else
  soft_skip "no ar; the matching .deb install is not checked"
fi

# --- cargo ------------------------------------------------------------------

run BUZZ_CLI_METHOD=cargo BUZZ_CLI_GIT_REF=missing-tag
check "missing ref fails" "$([[ "$rc" -ne 0 ]] && echo yes)" yes
check "missing ref is named" "$(grep -c 'could not clone ref missing-tag' <<< "$out")" 1
check "missing ref clones once" "$(wc -l < "$GIT_LOG" | tr -d ' ')" 1
check "missing ref builds nothing" "$(wc -l < "$CARGO_LOG" | tr -d ' ')" 0
check "missing ref installs nothing" "$([[ -e "$dest" ]] && echo yes || echo no)" no

run BUZZ_CLI_METHOD=cargo
check "cargo build installs" "$rc $(wc -c < "$dest" 2> /dev/null | tr -d ' ')" "0 200000"
check "cargo build is locked" "$(cat "$CARGO_LOG")" "build --release -p buzz-cli --locked"

# auto on arm64: no .deb is listed, so it builds without downloading.
run BUZZ_CLI_DEB_ARCH=arm64
check "auto arm64 builds" "$rc $(wc -c < "$dest" 2> /dev/null | tr -d ' ')" "0 200000"
check "auto arm64 downloads nothing" "$(wc -l < "$CURL_LOG" | tr -d ' ')" 0

if [[ "$failed" -ne 0 ]]; then
  printf '%s\n' "$out"
  exit 1
fi
echo "ok install-buzz-cli"
