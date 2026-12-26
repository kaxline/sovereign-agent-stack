#!/usr/bin/env python3
"""The image pins in the contract pages match docker-compose.yml.

The pin is the `${HERMES_AGENT_IMAGE_TAG:-TAG}` / `${HERMES_WEBUI_IMAGE_TAG:-TAG}`
default in docker-compose.yml. These must name the same tag:

- every such default in docker-compose.yml, and the key in .env.example
- the "at `TAG` (`..._IMAGE_TAG`)" sentences in docs/contracts/upstreams.md
- "the pinned Hermes tag (`TAG`)" in docs/contracts/agent.md
- the two bold cells of the "Image pins" table in docs/hermes.md

Every other image a contract page names as "`IMAGE:TAG` (`NAME_IMAGE`)" must be the
default of `${NAME_IMAGE:-...}` in docker-compose.yml or an add-on's compose.yml.

Other mentions of a version ("since v0.23.6 upstream ...") are history and are
not read. The test then changes tags in copies of the pages and checks that
the comparison fails, so a pattern that stops matching can't pass.

    python3 scripts/test-contract-pins.py
"""

from __future__ import annotations

import re
import shutil
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts" / "lib"))
import compose_text  # noqa: E402
from testkit import Checks, fail  # noqa: E402

KEYS = ("HERMES_AGENT_IMAGE_TAG", "HERMES_WEBUI_IMAGE_TAG")
FILES = ("docker-compose.yml", ".env.example", "docs/contracts/upstreams.md",
         "docs/contracts/agent.md", "docs/hermes.md")
UPDATE = ("on a bump, update the tag in docker-compose.yml (every default), .env.example, "
          "docs/contracts/upstreams.md, docs/contracts/agent.md and the Image pins table "
          "in docs/hermes.md together")
# Image name in the docs/hermes.md Image pins table, by key.
TABLE_IMAGES = {"HERMES_AGENT_IMAGE_TAG": "nousresearch/hermes-agent",
                "HERMES_WEBUI_IMAGE_TAG": "ghcr.io/nesquena/hermes-webui"}


def problems(root: Path) -> list[str]:
    text = {f: (root / f).read_text() for f in FILES}
    # Prose wraps, so match across line breaks.
    flat = {f: " ".join(t.split()) for f, t in text.items()}
    out: list[str] = []
    pins: dict[str, str] = {}
    for key in KEYS:
        defaults = set(re.findall(r"\$\{" + key + r":-([^}]+)\}", text["docker-compose.yml"]))
        if len(defaults) != 1:
            out.append(f"docker-compose.yml: expected one default for {key}, "
                       f"found {sorted(defaults) or 'none'}; {UPDATE}")
            continue
        pin = pins[key] = defaults.pop()
        env = re.findall(r"^" + key + r"=(\S+)$", text[".env.example"], re.M)
        if env != [pin]:
            out.append(f".env.example: {key}={env} but docker-compose.yml pins {pin}; {UPDATE}")
        doc = re.findall(r"at `([^`]+)` \(`" + key + r"`\)", flat["docs/contracts/upstreams.md"])
        if doc != [pin]:
            out.append(f"docs/contracts/upstreams.md: \"at `TAG` (`{key}`)\" names {doc or 'nothing'}, "
                       f"docker-compose.yml pins {pin}; {UPDATE}")
        row = re.findall(r"^\| `" + re.escape(TABLE_IMAGES[key]) + r"` \| \*\*`([^`]+)`\*\* \|$",
                         text["docs/hermes.md"], re.M)
        if row != [pin]:
            out.append(f"docs/hermes.md: Image pins row for {TABLE_IMAGES[key]} names {row or 'nothing'}, "
                       f"docker-compose.yml pins {pin}; {UPDATE}")
    if "HERMES_AGENT_IMAGE_TAG" in pins:
        pin = pins["HERMES_AGENT_IMAGE_TAG"]
        doc = re.findall(r"pinned Hermes tag \(`([^`]+)`\)", flat["docs/contracts/agent.md"])
        if doc != [pin]:
            out.append(f"docs/contracts/agent.md: \"pinned Hermes tag (`TAG`)\" names {doc or 'nothing'}, "
                       f"docker-compose.yml pins {pin}; {UPDATE}")
    return out


def image_problems(pages: dict[str, str]) -> list[str]:
    """Each "`IMAGE:TAG` (`NAME_IMAGE`)" on a contract page against the compose default."""
    defaults: dict[str, set[str]] = {}
    for key, image in re.findall(r"\$\{([A-Z0-9_]+_IMAGE):-([^}]+)\}", compose_text.read_all(ROOT)):
        defaults.setdefault(key, set()).add(image)
    out: list[str] = []
    for page, text in pages.items():
        for image, key in re.findall(r"`([^`\s]+:[^`\s]+)` \(`([A-Z0-9_]+_IMAGE)`\)", " ".join(text.split())):
            if defaults.get(key) != {image}:
                out.append(f"docs/contracts/{page}: names {image} for {key}, the compose files "
                           f"default to {sorted(defaults.get(key, [])) or 'nothing'}")
    return out


def main() -> int:
    checks = Checks()
    for p in problems(ROOT):
        checks.fail(p)

    pages = {p.name: p.read_text() for p in sorted((ROOT / "docs/contracts").glob("*.md"))}
    for p in image_problems(pages):
        checks.fail(p)
    for page, key in (("storage.md", "DB_IMAGE"), ("search.md", "MCP_SEARXNG_IMAGE")):
        changed, n = re.subn(r":[^`:]+` \(`" + key + r"`\)", f":0.0.0-changed` (`{key}`)", pages[page])
        if n != 1:
            fail(f"self-check: could not find the {key} pin in {page} to change")
        checks.expect(any(key in p for p in image_problems({**pages, page: changed})),
                      f"self-check: a changed {key} tag in {page} went unnoticed")

    # The comparison must notice a changed tag in upstreams.md.
    with tempfile.TemporaryDirectory() as tmp:
        copy = Path(tmp)
        for f in FILES:
            (copy / f).parent.mkdir(parents=True, exist_ok=True)
            shutil.copy(ROOT / f, copy / f)
        page = copy / "docs/contracts/upstreams.md"
        changed, n = re.subn(r"at `[^`]+` \(`HERMES_WEBUI_IMAGE_TAG`\)",
                             "at `0.0.0-changed` (`HERMES_WEBUI_IMAGE_TAG`)", page.read_text())
        if n != 1:
            fail("self-check: could not find the WebUI pin sentence in upstreams.md to change")
        page.write_text(changed)
        found = problems(copy)
        checks.expect(any("upstreams.md" in p and "HERMES_WEBUI_IMAGE_TAG" in p for p in found),
                      f"self-check: a changed WebUI tag in upstreams.md went unnoticed ({found})")

        guide = copy / "docs/hermes.md"
        changed, n = re.subn(r"^(\| `nousresearch/hermes-agent` \| \*\*`)[^`]+",
                             r"\g<1>v0.0.0-changed", guide.read_text(), flags=re.M)
        if n != 1:
            fail("self-check: could not find the agent row of the Image pins table in docs/hermes.md")
        guide.write_text(changed)
        found = problems(copy)
        checks.expect(any("docs/hermes.md" in p for p in found),
                      f"self-check: a changed agent tag in docs/hermes.md went unnoticed ({found})")

    checks.finish("ok contract pins match docker-compose.yml")
    return 0


if __name__ == "__main__":
    sys.exit(main())
