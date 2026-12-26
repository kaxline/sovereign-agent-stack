"""Pass/fail helpers for the Python tests in scripts/.

Two styles, with the same output: a failure prints ``FAIL <message>`` to
stderr.

- ``fail`` and ``expect`` stop the test at the first failure (exit 1).
- ``Checks`` collects failures, so one run reports every broken check, then
  ``finish`` exits 1 if any failed, or prints its ok line and returns, so a
  test can go on to its image checks.

Failures go to ``sys.__stderr__``, so they reach the terminal while a test
has redirected ``sys.stderr`` to capture output, and stdout is flushed first,
so a log that combines both streams keeps them in order.
Image drivers import it too: ``hermes_image.run_driver`` mounts this file at
``/stack-lib/testkit.py`` and puts ``/stack-lib`` on PYTHONPATH, so
``from testkit import expect`` works in the Hermes image and in any image
run_driver is given. That is why this module stays stdlib-only and runs on
the oldest Python those images ship. Never paste ``fail``, ``expect``,
``free_port`` or a shell-function extractor into a test: scripts/test-testkit-use.sh
fails on a new copy. ``fn_source`` cuts a shell function out of a script and
``free_port`` returns a port with nothing listening.

Importing this module turns SIGTERM into ``SystemExit(143)``, so a test that
run-tests.py stops (a timeout or --fail-fast) still runs its ``finally`` blocks
and removes its containers and networks. Python's default SIGTERM action ends
the process without running them.
"""

from __future__ import annotations

import os
import re
import shutil
import signal
import socket
import ssl
import subprocess
import sys
import threading
from pathlib import Path
from typing import Callable, NoReturn


def _exit_on_sigterm(signum: int, frame: object) -> NoReturn:
    raise SystemExit(128 + signum)


def exit_on_sigterm() -> None:
    """Make SIGTERM raise SystemExit, unless the process already handles it."""
    if threading.current_thread() is threading.main_thread() \
            and signal.getsignal(signal.SIGTERM) == signal.SIG_DFL:
        signal.signal(signal.SIGTERM, _exit_on_sigterm)


exit_on_sigterm()


def _report(line: str) -> None:
    sys.stdout.flush()
    print(line, file=sys.__stderr__, flush=True)


def fail(msg: object) -> NoReturn:
    _report(f"FAIL {msg}")
    raise SystemExit(1)


def expect(cond: object, msg: object) -> None:
    if not cond:
        fail(msg)


def free_port() -> int:
    """A port on 127.0.0.1 with nothing listening (free when it was asked for)."""
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def fn_source(path: str | Path, name: str) -> str:
    """The text of shell function NAME in the script at PATH, from ``NAME() {``
    to its closing ``}`` at column 0 (the one followed by a blank line, a
    comment, another function or the end of the file, so a ``}`` inside a
    heredoc in the body doesn't end it). Fails the test when it isn't there."""
    src = Path(path).read_text()
    m = re.search(rf"^{re.escape(name)}\(\) \{{\n.*?^\}}\n(?=\n|#|[a-z_]+\(\) \{{|\Z)", src, re.S | re.M)
    if not m:
        fail(f"function {name} not found in {path}")
    return m.group(0)


def testkit_stack(dest: str | Path, *files: str) -> None:
    """testkit.sh's testkit_stack for Python tests: makes DEST a scratch stack
    root holding FILES (paths from the repo root) and everything they source,
    name or import. Scripts a shell file only runs are not followed; list them
    in FILES. Fails the test when a file is missing."""
    lib = Path(__file__).resolve().parent
    out = subprocess.run([sys.executable, "-I", str(lib / "testkit_stack.py"), str(lib.parent.parent),
                          str(dest), *files], capture_output=True, text=True)
    if out.returncode != 0:
        fail(f"testkit_stack: {(out.stdout + out.stderr).strip()}")


class Checks:
    """Failures collected over a run; ``finish`` ends the collecting part."""

    def __init__(self) -> None:
        self.failures: list[str] = []

    def fail(self, msg: object) -> None:
        self.failures.append(str(msg))
        _report(f"FAIL {msg}")

    def expect(self, cond: object, msg: object) -> bool:
        if not cond:
            self.fail(msg)
        return bool(cond)

    def finish(self, ok_line: str = "ok") -> None:
        """Exit 1 after a summary when anything failed, else print ok_line."""
        if self.failures:
            _report(f"{len(self.failures)} check(s) failed")
            raise SystemExit(1)
        print(ok_line)


def soft_skip(what: str, on_fail: Callable[[str], object] | None = None) -> None:
    """Leave out a check this machine can't run (a missing tool or image).

    Prints ``skip: WHAT`` and returns, so the test goes on. Under
    ``run-tests.py --strict``, which sets TESTS_STRICT=1, it is a failure
    instead: ``on_fail`` (a ``Checks.fail``, say) gets the message and the test
    goes on, or without one the test exits 1. A skip that is fine even under
    --strict prints its own line ending in ``# strict-ok: REASON`` (see
    scripts/tests.manifest).
    """
    if os.environ.get("TESTS_STRICT") == "1":
        msg = f"skipped under --strict: {what}"
        if on_fail is None:
            fail(msg)
        on_fail(msg)
        return
    print(f"skip: {what}")


def serve_self_signed(server: object, directory: Path) -> Path | None:
    """Puts SERVER (a socketserver TCPServer on 127.0.0.1) behind TLS with a
    self-signed certificate for 127.0.0.1 made with the openssl command, and
    returns the certificate's path, which a client can trust as SSL_CERT_FILE.
    None when the host has no openssl. Call it before the first request: a
    handshake the client refuses fails in accept, and the server goes on."""
    if not shutil.which("openssl"):
        return None
    cert, key = directory / "cert.pem", directory / "key.pem"
    subprocess.run(["openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-days", "1",
                    "-subj", "/CN=127.0.0.1", "-addext", "subjectAltName=IP:127.0.0.1",
                    "-keyout", str(key), "-out", str(cert)],
                   check=True, capture_output=True)
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    ctx.load_cert_chain(cert, key)
    server.socket = ctx.wrap_socket(server.socket, server_side=True)  # type: ignore[attr-defined]
    return cert
