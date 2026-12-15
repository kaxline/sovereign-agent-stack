#!/usr/bin/env python3
"""Both Hermes bootstraps run with HERMES_DISABLE_LAZY_INSTALLS=1; hermes does not.

Hermes v1 spawns a detached default-plugin installer on a CLI start. It
rewrites every profile's config.yaml, and on a fresh install it raced the
bootstrap's one-key-at-a-time writes and dropped terminal.ssh_key. The
bootstraps turn it off; the hermes service still installs the default plugins
when it starts.
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent / "lib"))
import compose_config  # noqa: E402
from testkit import Checks  # noqa: E402

KEY = "HERMES_DISABLE_LAZY_INSTALLS"
checks = Checks()


def env_of(service: dict) -> dict:
    env = service.get("environment") or {}
    if isinstance(env, list):
        env = dict(item.split("=", 1) if "=" in item else (item, None) for item in env)
    return env


def main() -> None:
    services = compose_config.render("core").get("services") or {}
    for name in ("hermes-api-bootstrap", "hermes-browser-bootstrap"):
        if name not in services:
            checks.fail(f"{name} missing from the core profile")
            continue
        value = env_of(services[name]).get(KEY)
        if value != "1":
            checks.fail(f"{name} sets {KEY}={value!r}, want '1'")
    if "hermes" not in services:
        checks.fail("hermes missing from the core profile")
    elif KEY in env_of(services["hermes"]):
        checks.fail(f"hermes sets {KEY}; it would skip the default plugins at start")
    checks.finish()


if __name__ == "__main__":
    main()
