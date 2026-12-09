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
Image drivers run inside the Hermes image without scripts/lib, so they keep
their own copies.

Importing this module turns SIGTERM into ``SystemExit(143)``, so a test that
run-tests.py stops (a timeout or --fail-fast) still runs its ``finally`` blocks
and removes its containers and networks. Python's default SIGTERM action ends
the process without running them.
"""

from __future__ import annotations

import os
import signal
import sys
import threading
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
