#!/usr/bin/env python3
"""Assert the Hermes environment hint switches on the app-managed root flags.

Runs `docker compose config` with and without CONTEXT_ROOTS_APP_MANAGED,
CODING_ROOTS_APP_MANAGED and CODING_PATH_ALIASES, and checks the rendered
HERMES_ENVIRONMENT_HINT and opencode-mcp environment. Also checks that
HERMES_EXTRA_WRITE_ROOTS reaches HERMES_WRITE_SAFE_ROOT on hermes and nothing
else. Needs the same stub
files as the other compose checks (see .github/workflows/ci.yml).
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent / "lib"))
import compose_config  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
FLAGS = ("CONTEXT_ROOTS_APP_MANAGED", "CODING_ROOTS_APP_MANAGED", "CODING_PATH_ALIASES",
         "HERMES_EXTRA_WRITE_ROOTS")
WRITE_ROOTS = ":/Users/sam/Notes:/srv/site"
ALIASES = "/opt/projects/foo=/Users/you/code/foo;/opt/projects/bar=/srv/bar"

failures = 0


def check(cond: bool, msg: str) -> None:
    global failures
    if not cond:
        failures += 1
        print(f"FAIL {msg}", file=sys.stderr)


def services(extra: dict[str, str]) -> dict:
    return compose_config.render("core,coding", extra, drop=tuple(FLAGS))["services"]


def env_of(service: dict) -> dict:
    raw = service.get("environment") or {}
    if isinstance(raw, dict):
        return raw
    return dict(item.split("=", 1) for item in raw if "=" in item)


def main() -> int:
    dev = services({})
    hint = env_of(dev["hermes"])["HERMES_ENVIRONMENT_HINT"]
    check("make context-root-add DIR=<absolute-path>" in hint, "dev: context-root command missing")
    check("APP_MANAGED" not in hint, "dev: managed text leaked into the hint")
    check("Project folders that are also host folders" not in hint, "dev: alias sentence without aliases")
    check("make coding-root-add" not in hint, "dev: coding access should defer to the needs_access hint")
    check("follow the hint in that result" in hint, "dev: needs_access deferral missing")
    check("hermes-worker, which has no /opt/data" in hint, "dev: /opt/data reach sentence missing")
    check("is your\n" not in hint and "Hermes profile's SOUL.md" in hint.replace("\n", " "),
          "dev: persona source sentence missing")
    check("write nothing" in hint, "dev: SOUL.md change rule missing")
    check("data/hermes/profiles/<profile>/SOUL.md" in hint, "dev: SOUL.md host path missing")
    flat = " ".join(hint.split())
    check("The session's working directory is the chat's project folder" in flat,
          "dev: working-directory sentence missing (CR 0056 R2)")
    check("Never create a folder to stand in for a project folder" in flat,
          "dev: no-stand-in-folder rule missing (CR 0056 R2)")
    mcp = env_of(dev["opencode-mcp"])
    check(not mcp.get("CODING_ROOTS_APP_MANAGED"), "dev: opencode-mcp flag should be empty")
    check(not mcp.get("CODING_PATH_ALIASES"), "dev: opencode-mcp aliases should be empty")

    managed = services({
        "CONTEXT_ROOTS_APP_MANAGED": "1",
        "CODING_ROOTS_APP_MANAGED": "1",
        "CODING_PATH_ALIASES": ALIASES,
    })
    hint = env_of(managed["hermes"])["HERMES_ENVIRONMENT_HINT"]
    check("make " not in hint, "managed: hint still names a make target")
    check("the app will ask the user to grant access to it" in hint, "managed: context sentence missing")
    check("(CONTEXT_ROOTS_APP_MANAGED=1)." in hint, "managed: flag wrapper did not render")
    check(f"(Hermes path=host path): {ALIASES}." in hint, "managed: alias sentence missing")
    mcp = env_of(managed["opencode-mcp"])
    check(mcp.get("CODING_ROOTS_APP_MANAGED") == "1", "managed: opencode-mcp flag not passed")
    check(mcp.get("CODING_PATH_ALIASES") == ALIASES, "managed: opencode-mcp aliases not passed")

    write_safe = env_of(dev["hermes"])["HERMES_WRITE_SAFE_ROOT"]
    extra = services({"HERMES_EXTRA_WRITE_ROOTS": WRITE_ROOTS})
    check(env_of(extra["hermes"])["HERMES_WRITE_SAFE_ROOT"] == write_safe + WRITE_ROOTS,
          "write roots: not appended to HERMES_WRITE_SAFE_ROOT")
    for name, service in extra.items():
        for key, value in env_of(service).items():
            if key != "HERMES_WRITE_SAFE_ROOT" and value and "/Users/sam/Notes" in value:
                check(False, f"write roots: {name} {key} names a write root")

    if failures:
        return 1
    print("ok")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
