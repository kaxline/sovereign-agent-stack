#!/usr/bin/env python3
"""The browser and api-server profile names are fixed (AS-0401).

HERMES_BROWSER_PROFILE_NAME and HERMES_API_PROFILE_NAME used to rename the two
profiles through .env, but the bootstrap keys behaviour on the name `browser`,
so a rename silently dropped it. Neither may be interpolated by a compose file
or listed in .env.example, and a value in the environment must not change what
the bootstrap containers get.
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent / "lib"))
import compose_config  # noqa: E402
from testkit import Checks  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
checks = Checks()
KNOBS = ("HERMES_BROWSER_PROFILE_NAME", "HERMES_API_PROFILE_NAME")
BOOTSTRAPS = {"hermes-api-bootstrap": "api-server", "hermes-browser-bootstrap": "browser"}


def selector(service: dict) -> str | None:
    env = service.get("environment") or {}
    if isinstance(env, list):
        env = dict(item.split("=", 1) for item in env if "=" in item)
    return env.get("HERMES_API_PROFILE_NAME")


def main() -> None:
    sources = [ROOT / "docker-compose.yml", *sorted((ROOT / "addons").glob("*/compose.yml"))]
    for path in sources:
        for lineno, line in enumerate(path.read_text().splitlines(), 1):
            for knob in KNOBS:
                if "${" + knob in line:
                    checks.fail(f"{path.relative_to(ROOT)}:{lineno} interpolates {knob}")
    for lineno, line in enumerate((ROOT / ".env.example").read_text().splitlines(), 1):
        for knob in ("HERMES_BROWSER_PROFILE_NAME", "HERMES_API_PROFILE_NAME"):
            if knob in line:
                checks.fail(f".env.example:{lineno} mentions {knob}")

    cfg = compose_config.render(
        "*", env={"HERMES_BROWSER_PROFILE_NAME": "renamed-b", "HERMES_API_PROFILE_NAME": "renamed-a"}
    )
    services = cfg.get("services") or {}
    for name, expected in BOOTSTRAPS.items():
        if name not in services:
            checks.fail(f"{name} is missing from the render")
        elif (got := selector(services[name])) != expected:
            checks.fail(f"{name} gets HERMES_API_PROFILE_NAME={got!r} with the old knobs set, want {expected!r}")
    checks.finish()


if __name__ == "__main__":
    main()
