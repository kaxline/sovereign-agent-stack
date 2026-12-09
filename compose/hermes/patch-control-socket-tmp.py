#!/usr/bin/env python3
"""Put each gateway's control socket on the container filesystem.

Compatibility overlay (not upstream). Hermes v0.22 binds the gateway control
socket at $HERMES_HOME/gateway.sock, and every other gateway asks it which
profiles it serves before starting. $HERMES_HOME is data/hermes, a Docker
Desktop virtiofs bind mount, where connect() on a Unix socket fails with
EOPNOTSUPP. The answer never comes, so each standalone profile gateway
decides it must replace the default gateway, refuses (it cannot prove that
PID is its own), and s6 restarts it in a loop.

With HERMES_CONTROL_SOCKET_IN_TMP=1 the server binds /tmp/hermes-gw-<hash>.sock,
writes that path to $HERMES_HOME/gateway.sock.path, and clients follow the
pointer: Hermes' own fallback for a home path too long for sun_path, except that
the directory is always /tmp. Hermes' fallback uses tempfile.gettempdir(), and
gateway processes point TMPDIR at $HERMES_HOME/cache/scratch, which is virtiofs
too. Stale socket files there (left by a Docker VM restart) cannot even be
unlinked, which is what broke the direct path. Every gateway, the dashboard
and `hermes` CLI calls share the container's /tmp, so they all reach each other.

v0.22.3 changed the fallback layout to <dir>/hermes-gw-<hash>/control.sock: the
server creates that directory 0700 and refuses a socket whose parent is not
private, and gateway_runtime_discovery (used by gateway --replace and the
session runtime) accepts a pointer only to that leaf. The /tmp path follows the
same layout, and discovery skips $HERMES_HOME/gateway.sock like the client does.

v0.22.7 falls back to the temp-dir socket itself when bind() in $HERMES_HOME
fails with EOPNOTSUPP, and treats a failed control-socket start as fatal. That
fallback still uses tempfile.gettempdir(), which is virtiofs here, so this
overlay is still needed.

v0.23.6 also falls back when the direct socket stays group/other-accessible, and
resolve_client_socket_path then returns the direct path unless a private pointer
validates. With the pointer in place and the direct node skipped here, clients
reach the /tmp socket through the pointer as before.
"""
from __future__ import annotations

from overlay_patch import ROOT, FileEdit, edit_files

TARGET = ROOT / "gateway" / "control_socket.py"
DISCOVERY = ROOT / "hermes_cli" / "gateway_runtime_discovery.py"
MARKER = "# assistant-stack: control socket in tmp"
TAG = "[patch-control-socket-tmp]"

SERVER_OLD = '''    direct = Path(home) / _SOCKET_FILENAME
    return (direct, None) if _fits_sun_path(direct) else (_fallback_socket_path(home), Path(home) / _POINTER_FILENAME)
'''
SERVER_NEW = f'''    direct = Path(home) / _SOCKET_FILENAME
    if _assistant_socket_in_tmp():  {MARKER}
        return _assistant_tmp_socket_path(home), Path(home) / _POINTER_FILENAME
    return (direct, None) if _fits_sun_path(direct) else (_fallback_socket_path(home), Path(home) / _POINTER_FILENAME)
'''

# Two lines are enough to anchor: v0.23.6 added an unprivate-inode branch under the ``if``.
CLIENT_OLD = '''    with contextlib.suppress(OSError):  # an un-stat-able stale inode (#123761) is absent, not an error
        if direct.exists():
'''
CLIENT_NEW = f'''    with contextlib.suppress(OSError):  # an un-stat-able stale inode (#123761) is absent, not an error
        if direct.exists() and not _assistant_socket_in_tmp():  {MARKER}
'''

HELPER_ANCHOR = "def resolve_server_socket_path("
HELPER = f'''def _assistant_socket_in_tmp() -> bool:  {MARKER}
    """HERMES_CONTROL_SOCKET_IN_TMP=1: $HERMES_HOME cannot hold a connectable socket."""
    return os.environ.get("HERMES_CONTROL_SOCKET_IN_TMP", "").strip().lower() in ("1", "true", "yes", "on")


def _assistant_tmp_socket_path(home: Path) -> Path:
    """/tmp, not tempfile.gettempdir(): gateways point TMPDIR under $HERMES_HOME (virtiofs)."""
    return Path("/tmp") / f"hermes-gw-{{_home_hash(home)}}" / "control.sock"


'''


DISCOVERY_OLD = '''    direct = home / "gateway.sock"
    if os.path.lexists(direct):
'''
DISCOVERY_NEW = f'''    direct = home / "gateway.sock"
    from gateway.control_socket import _assistant_socket_in_tmp  {MARKER}
    if os.path.lexists(direct) and not _assistant_socket_in_tmp():
'''


def main() -> None:
    edit_files([
        FileEdit(TARGET, [(SERVER_OLD, SERVER_NEW), (CLIENT_OLD, CLIENT_NEW), (HELPER_ANCHOR, HELPER + HELPER_ANCHOR)]),
        FileEdit(DISCOVERY, [(DISCOVERY_OLD, DISCOVERY_NEW)]),
    ], MARKER, TAG)


if __name__ == "__main__":
    main()
