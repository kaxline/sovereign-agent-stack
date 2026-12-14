#!/usr/bin/env python3
"""The installed Compose handles the include layout docker-compose.yml uses.

Each built-in add-on's services live in addons/<id>/compose.yml, which
docker-compose.yml includes with `project_directory: .`, and shared service
policy lives in compose/base.yml, which services `extends`. This renders
scripts/fixtures/compose-include, a small copy of that layout, and checks:

  (a) depends_on and networks across files: main to included, included to
      main, included to included, and `required: false` on a service whose
      profile is off;
  (b) an override file (-f, as Boundary's docker-compose.boundary.yml is)
      merges environment and volumes onto an included service;
  (c) `extends: file:` from an included file resolves against the project
      directory, copies depends_on (so compose/base.yml must carry none), and
      appends list keys such as security_opt where `<<:` replaced them;
  (d) bind, build and secret paths resolve against the project directory;
  (e) --env-file reaches the included files;
  (f) volume, network and secret names keep the project prefix.

It also checks that a service defined in both an included file and the main
file is refused or merged, and reports which: Compose before v5 refuses it,
so overrides of an included service go in a separate -f file.

COMPOSE names the command to test, default `docker compose`; set it to a
standalone binary to test another version.
"""

from __future__ import annotations

import json
import os
import shlex
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent / "lib"))
from testkit import Checks  # noqa: E402

FIXTURE = Path(__file__).resolve().parent / "fixtures" / "compose-include"
COMPOSE = shlex.split(os.environ.get("COMPOSE", "docker compose"))
checks = Checks()


def compose(*args: str, cwd: Path = FIXTURE) -> subprocess.CompletedProcess[str]:
    env = {k: v for k, v in os.environ.items() if not k.startswith("COMPOSE_")}
    return subprocess.run([*COMPOSE, "-p", "gate", *args], cwd=cwd, env=env,
                          capture_output=True, text=True)


def render(*args: str) -> dict:
    proc = compose("-f", "docker-compose.yml", *args, "config", "--format", "json")
    if proc.returncode != 0:
        checks.fail(f"config {' '.join(args)}: {proc.stderr.strip()}")
        return {"services": {}}
    return json.loads(proc.stdout)


def deps(svc: dict) -> dict:
    return {k: v.get("required", True) for k, v in (svc.get("depends_on") or {}).items()}


def main() -> None:
    if shutil.which(COMPOSE[0]) is None:
        print("SKIP no docker on PATH")
        raise SystemExit(77)
    version = subprocess.run([*COMPOSE, "version", "--short"], capture_output=True, text=True)
    print(f"compose {version.stdout.strip() or 'unknown'}")

    full = render("-f", "override.yml", "--env-file", "env-file.txt", "--profile", "beta")
    s = full["services"]
    alpha, beta, hub = s.get("alpha", {}), s.get("beta", {}), s.get("hub", {})
    root = str(FIXTURE)

    # (a)
    checks.expect(deps(hub) == {"alpha": True, "beta": False}, f"(a) hub depends_on: {deps(hub)}")
    checks.expect(set(hub.get("networks") or {}) == {"hubnet", "alpha-facing"},
                  f"(a) hub networks: {hub.get('networks')}")
    checks.expect(deps(alpha) == {"core": True}, f"(a) alpha depends_on: {deps(alpha)}")
    checks.expect(set(alpha.get("networks") or {}) == {"hubnet", "alpha-internal", "alpha-facing"},
                  f"(a) alpha networks: {alpha.get('networks')}")
    checks.expect(deps(beta) == {"alpha": True}, f"(a) beta depends_on: {deps(beta)}")
    checks.expect(set(beta.get("networks") or {}) == {"alpha-internal"},
                  f"(a) beta networks: {beta.get('networks')}")
    off = render()
    checks.expect("beta" not in off["services"] and "hub" in off["services"],
                  "(a) with beta's profile off, hub's required: false dependency must not fail")

    # (b)
    checks.expect(alpha.get("environment") == {"ALPHA": "1", "OVERRIDE": "1"},
                  f"(b) override environment: {alpha.get('environment')}")
    targets = [v.get("target") for v in alpha.get("volumes") or []]
    checks.expect(targets == ["/data", "/state", "/override"], f"(b) override volumes: {targets}")
    env = {**os.environ, "COMPOSE_FILE": "docker-compose.yml:override.yml"}
    proc = subprocess.run([*COMPOSE, "-p", "gate", "config", "--format", "json"],
                          cwd=FIXTURE, env=env, capture_output=True, text=True)
    checks.expect(proc.returncode == 0 and "OVERRIDE" in
                  json.loads(proc.stdout)["services"]["alpha"].get("environment", {}),
                  f"(b) COMPOSE_FILE with an override: {proc.stderr.strip()}")

    # (c)
    checks.expect(alpha.get("read_only") is True and alpha.get("cap_drop") == ["ALL"]
                  and alpha.get("tmpfs") == ["/tmp"], "(c) alpha did not get compose/base.yml's hardened keys")
    checks.expect(alpha.get("security_opt") == ["no-new-privileges:true", "seccomp=./compose/seccomp.json"],
                  f"(c) security_opt is not base + own: {alpha.get('security_opt')}")
    hc = s.get("alpha-mcp", {}).get("healthcheck") or {}
    checks.expect(hc.get("test") == ["CMD-SHELL", "true"] and hc.get("interval") == "30s"
                  and hc.get("timeout") == "5s", f"(c) healthcheck not merged key by key: {hc}")
    checks.expect(deps(s.get("probe", {})) == {"core": True},
                  "(c) extends no longer copies depends_on; compose/base.yml's rule can relax")

    # (d)
    sources = [v.get("source") for v in alpha.get("volumes") or [] if v.get("type") == "bind"]
    checks.expect(sources == [f"{root}/data/alpha", f"{root}/data/override"], f"(d) bind sources: {sources}")
    checks.expect((alpha.get("build") or {}).get("context") == f"{root}/build/alpha",
                  f"(d) build context: {alpha.get('build')}")
    secret = (full.get("secrets") or {}).get("alpha-token") or {}
    checks.expect(secret.get("file") == f"{root}/secrets/alpha-token", f"(d) secret file: {secret}")

    # (e)
    checks.expect(alpha.get("image") == "busybox:from-env-file", f"(e) --env-file: image {alpha.get('image')}")

    # (f)
    names = {k: v.get("name") for k, v in (full.get("networks") or {}).items()}
    checks.expect(names.get("alpha-internal") == "gate_alpha-internal" and names.get("hubnet") == "gate_hubnet",
                  f"(f) network names: {names}")
    checks.expect(((full.get("volumes") or {}).get("alpha-data") or {}).get("name") == "gate_alpha-data",
                  f"(f) volume name: {full.get('volumes')}")
    checks.expect(secret.get("name") == "gate_alpha-token", f"(f) secret name: {secret}")

    # A service in both an included file and the main file.
    with tempfile.TemporaryDirectory() as tmp:
        work = Path(tmp) / "f"
        shutil.copytree(FIXTURE, work)
        main_file = work / "docker-compose.yml"
        text = main_file.read_text().replace("\nnetworks:\n", "\n  alpha:\n    environment:\n      DUP: \"1\"\n\nnetworks:\n")
        main_file.write_text(text)
        proc = compose("config", "-q", cwd=work)
    print("main file redefining an included service: "
          + ("merged" if proc.returncode == 0 else f"refused ({proc.stderr.strip().splitlines()[-1]})"))

    checks.finish()


if __name__ == "__main__":
    main()
