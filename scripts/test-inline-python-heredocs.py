#!/usr/bin/env python3
"""Inline Python programs in shell scripts stay at or below a per-file baseline.

Code in a `<<'PY'` heredoc has no tests of its own and no shared helpers, and
seven cleanup findings moved such code into modules (AS-0169). This counts
the heredoc openers in every tracked shell script and the Makefile, tests
excepted, and fails when a file has more than BASELINE allows or has one
without an entry. It also fails when a file has fewer, so the number is
lowered in the change that removes one and can't creep back.

A program passed as a multi-line `python3 -c '...'` string is the same code
(AS-0464), so a second pattern counts the opening lines of those, with its own
baseline: `python3 -c '` (also `-I -c`, `stack_python`, `fast_python`,
`doctor_py`, `stack_python_store`) ending the line. A one-line `-c '...'`
is not counted.

Where the code goes instead: a config.yaml edit in the bootstrap is a
profile_config.py command (compose/hermes/profile_config.py); other bootstrap
logic is a module under compose/hermes/; a host script runs a module in
scripts/lib/ through stack_python (scripts/lib/python.sh). A heredoc sent
through `docker compose exec` into a running container is the one case with
no module to call yet.

Host only: git grep over the working tree, no Docker.
"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent / "lib"))
from testkit import Checks  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent

# The opener of a Python heredoc, quoted or not, with or without <<-.
PATTERN = r"<< ?-?['\"]?(PY|PYEOF|PYTHON|EOF_PY|PYCODE|INNER)['\"]?"

# The opening line of a multi-line -c program: the string starts and the line ends.
C_PATTERN = r"(python3|stack_python|fast_python|doctor_py|stack_python_store)( -I)? -c ['\"]$"

# Multi-line -c programs per file. Lower a number when a change removes one.
C_BASELINE = {
    # A program sent through `docker compose exec` into the running Hermes container, where no host module exists.
    "scripts/lib/triage-cron.sh": 1,
}

# Heredoc openers per file. Lower a number when a change removes one.
BASELINE = {
    "compose/hermes/019-pin-profile-gateways.sh": 1,
    "compose/hermes/bootstrap-api-profile.sh": 8,
    "compose/hermes/scripts/hermeswebui-entrypoint.sh": 1,
    "scripts/agent-attach-buzz.sh": 2,
    "scripts/doctor.sh": 3,
    "scripts/gateway-preflight.sh": 1,
    "scripts/gateway-topology.sh": 1,
    "scripts/lib/agent-registry.sh": 1,
    "scripts/lib/local-files.sh": 2,
    "scripts/model-use.sh": 2,
    "scripts/sync-buzz-profile.sh": 2,
    "scripts/tool-eval.sh": 7,
    "scripts/vault.sh": 1,
    "upgrades/v0.3.23.sh": 1,
}


def counts(pattern: str) -> dict[str, int]:
    out = subprocess.run(
        ["git", "grep", "-cE", pattern, "--", "*.sh", "Makefile", ":!scripts/test-*"],
        cwd=ROOT, capture_output=True, text=True,
    )
    if out.returncode not in (0, 1):  # 1: no match anywhere
        raise SystemExit(f"FAIL git grep: {out.stderr.strip()}")
    found = {}
    for line in out.stdout.splitlines():
        path, _, n = line.rpartition(":")
        found[path] = int(n)
    return found


def compare(checks: Checks, found: dict[str, int], baseline: dict[str, int], what: str, advice: str) -> None:
    me = "scripts/test-inline-python-heredocs.py"
    for path in sorted(set(found) | set(baseline)):
        have, allowed = found.get(path, 0), baseline.get(path, 0)
        if have > allowed:
            checks.fail(f"{path} has {have} {what}, baseline {allowed}: {advice}; see the docstring of {me}")
        elif have < allowed:
            checks.fail(f"{path} has {have} {what}, baseline {allowed}: "
                        f"lower its entry in {me}" + (" (or remove it)" if have == 0 else ""))


def main() -> None:
    checks = Checks()
    heredocs, programs = counts(PATTERN), counts(C_PATTERN)
    compare(checks, heredocs, BASELINE, "inline Python heredoc(s)",
            "move the code into a module (profile_config.py for a bootstrap config edit, scripts/lib/ "
            "through stack_python for a host script)")
    compare(checks, programs, C_BASELINE, "multi-line python -c program(s)",
            "move the code into a module in scripts/lib/ and run it with stack_python -I or python3 -I")
    checks.finish(f"ok: {sum(heredocs.values())} inline Python heredocs and {sum(programs.values())} "
                  "multi-line -c programs, none past the baseline")


if __name__ == "__main__":
    main()
