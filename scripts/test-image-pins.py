#!/usr/bin/env python3
"""Every copy of an image pin matches the compose default.

The pin for an image is the `${KEY:-DEFAULT}` default in docker-compose.yml or
an addons/<id>/compose.yml, for each KEY ending in _IMAGE or _IMAGE_TAG. These
copies must name the same value:

- every default for that KEY across the compose files (one value per KEY)
- `KEY=VALUE` in .env.example, commented out or not
- `ARG KEY=VALUE` in any tracked Dockerfile (the default for a bare build)
- scripts/lib/vw_testkit.py's VW_IMAGE (the Vaultwarden `image:` in
  addons/bitwarden/compose.yml) and NGINX_IMAGE (VAULTWARDEN_TLS_IMAGE)

A pin bump that leaves a copy behind fails here. The test then changes the
client gateway's ARG in a copy of the tree and checks that the comparison
notices, so a pattern that stops matching can't pass.

    python3 scripts/test-image-pins.py
"""

from __future__ import annotations

import ast
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts" / "lib"))
from compose_text import compose_files  # noqa: E402
from testkit import Checks, fail  # noqa: E402

DEFAULT = re.compile(r"\$\{([A-Z0-9_]+_IMAGE(?:_TAG)?):-([^}]+)\}")
VW_COMPOSE = "addons/bitwarden/compose.yml"
VW_TESTKIT = "scripts/lib/vw_testkit.py"


def dockerfiles(root: Path) -> list[str]:
    out = subprocess.run(["git", "-C", str(ROOT), "ls-files"], check=True,
                         capture_output=True, text=True).stdout.split()
    return [f for f in out if Path(f).name.startswith("Dockerfile") and (root / f).is_file()]


def module_strings(path: Path) -> dict[str, str]:
    """Top-level NAME = "literal" assignments (implicit concatenation included)."""
    out = {}
    for node in ast.parse(path.read_text()).body:
        if isinstance(node, ast.Assign) and len(node.targets) == 1 \
                and isinstance(node.targets[0], ast.Name):
            try:
                value = ast.literal_eval(node.value)
            except ValueError:
                continue
            if isinstance(value, str):
                out[node.targets[0].id] = value
    return out


def problems(root: Path, docker: list[str]) -> list[str]:
    out: list[str] = []
    found: dict[str, set[str]] = {}
    for f in compose_files(root):
        for key, value in DEFAULT.findall(f.read_text()):
            found.setdefault(key, set()).add(value)
    pins: dict[str, str] = {}
    for key, values in sorted(found.items()):
        if len(values) != 1:
            out.append(f"compose files: {key} has defaults {sorted(values)}; use one value everywhere")
        else:
            pins[key] = next(iter(values))
    if "HERMES_AGENT_IMAGE_TAG" not in pins:
        out.append("compose files: no HERMES_AGENT_IMAGE_TAG default found; the pattern no longer matches")

    # Commented or not, any indent after the #, an optional trailing comment,
    # and one pair of quotes stripped, as env_get reads a value.
    for key, value in re.findall(r"^(?:#[ \t]*)?([A-Z0-9_]+_IMAGE(?:_TAG)?)=(\S+)(?:[ \t]+#.*)?$",
                                 (root / ".env.example").read_text(), re.M):
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
            value = value[1:-1]
        if key in pins and value != pins[key]:
            out.append(f".env.example: {key}={value}, compose default is {pins[key]}")

    for f in docker:
        for key, value in re.findall(r"^ARG ([A-Z0-9_]+)=(\S+)$", (root / f).read_text(), re.M):
            if key in pins and value != pins[key]:
                out.append(f"{f}: ARG {key}={value}, compose default is {pins[key]}")

    vw = re.findall(r"^\s*image: (vaultwarden/server:\S+)$", (root / VW_COMPOSE).read_text(), re.M)
    kit = module_strings(root / VW_TESTKIT)
    if len(vw) != 1:
        out.append(f"{VW_COMPOSE}: expected one vaultwarden/server image line, found {vw}")
    elif kit.get("VW_IMAGE") != vw[0]:
        out.append(f"{VW_TESTKIT}: VW_IMAGE is {kit.get('VW_IMAGE')}, {VW_COMPOSE} runs {vw[0]}")
    tls = pins.get("VAULTWARDEN_TLS_IMAGE")
    if tls is None:
        out.append("compose files: no VAULTWARDEN_TLS_IMAGE default found")
    elif kit.get("NGINX_IMAGE") != tls:
        out.append(f"{VW_TESTKIT}: NGINX_IMAGE is {kit.get('NGINX_IMAGE')}, "
                   f"VAULTWARDEN_TLS_IMAGE defaults to {tls}")
    return out


def main() -> int:
    checks = Checks()
    docker = dockerfiles(ROOT)
    for p in problems(ROOT, docker):
        checks.fail(p)

    # The comparison must notice a stale .env.example line, even quoted with a comment.
    with tempfile.TemporaryDirectory() as tmp:
        copy = Path(tmp)
        for f in [str(p.relative_to(ROOT)) for p in compose_files(ROOT)] + [".env.example", VW_TESTKIT]:
            (copy / f).parent.mkdir(parents=True, exist_ok=True)
            shutil.copy(ROOT / f, copy / f)
        env = copy / ".env.example"
        changed, n = re.subn(r"^HERMES_WEBUI_IMAGE_TAG=\S+$", '#  HERMES_WEBUI_IMAGE_TAG="0.0.0-changed"  # note',
                             env.read_text(), flags=re.M)
        if n != 1:
            fail("self-check: no HERMES_WEBUI_IMAGE_TAG line in .env.example to change")
        env.write_text(changed)
        found = problems(copy, [])
        checks.expect(any(".env.example" in p for p in found),
                      f"self-check: a stale .env.example pin went unnoticed ({found})")

    # The comparison must notice a stale Dockerfile ARG.
    target = "compose/client-gateway/Dockerfile"
    with tempfile.TemporaryDirectory() as tmp:
        copy = Path(tmp)
        for f in [str(p.relative_to(ROOT)) for p in compose_files(ROOT)] \
                + [".env.example", VW_TESTKIT, *docker]:
            (copy / f).parent.mkdir(parents=True, exist_ok=True)
            shutil.copy(ROOT / f, copy / f)
        page = copy / target
        changed, n = re.subn(r"^ARG HERMES_AGENT_IMAGE_TAG=\S+$",
                             "ARG HERMES_AGENT_IMAGE_TAG=v0.0.0-changed", page.read_text(), flags=re.M)
        if n != 1:
            fail(f"self-check: no ARG HERMES_AGENT_IMAGE_TAG line in {target} to change")
        page.write_text(changed)
        found = problems(copy, docker)
        checks.expect(any(target in p for p in found),
                      f"self-check: a stale ARG in {target} went unnoticed ({found})")

    checks.finish("ok image pin copies match the compose defaults")
    return 0


if __name__ == "__main__":
    sys.exit(main())
