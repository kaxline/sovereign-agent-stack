#!/usr/bin/env python3
"""Leave skill_manage out where nobody can review a staged write (Boundary CR 0055 R3).

Compatibility overlay; upstream issue drafted in docs/upstream/skill-write-review.md,
not filed. Installs skill_write_surface.py as tools/skill_write_surface.py and
gives the skill_manage registration in tools/skill_manager_tool.py its
skill_manage_reviewable check.

Run scripts/test-skill-write-surface.py --image on Hermes bumps.
"""
from __future__ import annotations

from overlay_patch import BOOTSTRAP, ROOT, edit, install

TAG = "[patch-skill-write-surface]"
MARKER = "# assistant-stack: skill write surface"

REGISTER = (
    "registry.register(\n"
    "    name=\"skill_manage\", toolset=\"skills\", schema=SKILL_MANAGE_SCHEMA, emoji=\"\U0001f4dd\",\n"
)
REGISTER_NEW = (
    f"from tools.skill_write_surface import skill_manage_reviewable  {MARKER}\n"
    + REGISTER
    + "    check_fn=skill_manage_reviewable,\n"
)


def main() -> None:
    install(BOOTSTRAP / "skill_write_surface.py", ROOT / "tools" / "skill_write_surface.py", TAG)
    edit(ROOT / "tools" / "skill_manager_tool.py", [(REGISTER, REGISTER_NEW)], MARKER, TAG)


if __name__ == "__main__":
    main()
