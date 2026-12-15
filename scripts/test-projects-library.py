#!/usr/bin/env python3
"""The /opt/projects library merge (projects_library.py) and both overlays that call it.

Host part: merge_projects_with_library and merge_workspaces_with_library over a
scratch library. A stale library row is dropped, a row outside the library and
a custom name are kept, and hidden folders and plain files are skipped.

Image part: patch-projects-library.py on the pinned Hermes image and
patch-webui-projects-library.py on the pinned WebUI image, each applied twice
(second run reports "already patched"), then called against a library under
/opt/projects. The WebUI part skips when its image is not local. Each patch
reads projects_library.py from /bootstrap, where the containers mount it;
here it sits in /bootstrap/scripts, so the driver points the patch's
LIBRARY_SRC there.
"""

from __future__ import annotations

import re
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts" / "lib"))
sys.path.insert(0, str(ROOT / "compose" / "hermes" / "scripts"))

import hermes_image  # noqa: E402
import projects_library as pl  # noqa: E402
from testkit import expect, soft_skip  # noqa: E402


def make_library(base: Path) -> Path:
    lib = base / "projects"
    for name in ("alpha", "beta", "gamma", ".hidden"):
        (lib / name).mkdir(parents=True)
    (lib / "README.md").write_text("not a project\n")
    return lib


def test_merge_projects() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        lib = make_library(Path(tmp))
        root = str(lib)
        db = [
            {"id": "p-alpha", "name": "Custom Alpha", "primary_path": f"{root}/alpha", "folders": []},
            {"id": "p-gone", "name": "Gone", "primary_path": f"{root}/gone", "folders": []},
            {"id": "p-out", "name": "Outside", "primary_path": "/srv/elsewhere/x", "folders": []},
        ]
        merged = pl.merge_projects_with_library(db, root)
        ids = [p["id"] for p in merged]
        expect(ids == ["p-alpha", f"fs:{root}/beta", f"fs:{root}/gamma", "p-out"], f"merged ids: {ids}")
        expect(merged[0]["name"] == "Custom Alpha", "a DB row with a custom name was replaced")
        expect("p-gone" not in ids, "a stale library row was kept")
        expect(all(".hidden" not in i and "README" not in i for i in ids), f"hidden or file listed: {ids}")
        # No DB rows at all: every library folder is a synthetic project.
        bare = pl.merge_projects_with_library(None, root)
        expect([p["slug"] for p in bare] == ["alpha", "beta", "gamma"], f"bare merge: {bare}")


def test_merge_workspaces() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        lib = make_library(Path(tmp))
        root = str(lib)
        saved = [
            {"path": root, "name": "Mine"},
            {"path": f"{root}/alpha", "name": "Custom"},
            {"path": f"{root}/gone", "name": "Gone"},
            {"path": "/srv/elsewhere/x", "name": "Elsewhere"},
        ]
        merged = pl.merge_workspaces_with_library(saved, root)
        got = [(w["path"], w["name"]) for w in merged]
        want = [
            (root, "Mine"),
            (f"{root}/alpha", "Custom"),
            (f"{root}/beta", "beta"),
            (f"{root}/gamma", "gamma"),
            ("/srv/elsewhere/x", "Elsewhere"),
        ]
        expect(got == want, f"merged workspaces: {got}")
        home = pl.merge_workspaces_with_library([], root)[0]
        expect(home == {"path": root, "name": "Home"}, f"default home entry: {home}")


HERMES_DRIVER = r'''
import importlib.util
import os
import sys
from pathlib import Path

sys.path.insert(0, "/bootstrap")  # the overlay imports overlay_patch from beside it
spec = importlib.util.spec_from_file_location("patch_pl", "/bootstrap/patch-projects-library.py")
patch_pl = importlib.util.module_from_spec(spec)
spec.loader.exec_module(patch_pl)
patch_pl.LIBRARY_SRC = Path("/bootstrap/scripts/projects_library.py")

patch_pl.install_library()
first = patch_pl.patch(patch_pl.TARGET)
assert first.startswith("patched "), first
second = patch_pl.patch(patch_pl.TARGET)
assert second.startswith("already patched "), second

for name in ("alpha", ".hidden"):
    os.makedirs("/opt/projects/" + name, exist_ok=True)

sys.path.insert(0, "/opt/hermes")
import tempfile
from hermes_cli import projects_db as pdb
from tui_gateway import methods_projects as mp

conn = pdb.connect(Path(tempfile.mkdtemp()) / "projects.db")
pdb.create_project(conn, name="Outside", primary_path="/srv/elsewhere/x", folders=["/srv/elsewhere/x"])
pdb.create_project(conn, name="Stale", primary_path="/opt/projects/gone", folders=["/opt/projects/gone"])
payload = mp._projects_payload(conn)
names = sorted(p["name"] for p in payload["projects"])
assert names == ["Outside", "alpha"], names
assert any(p["id"] == "fs:/opt/projects/alpha" for p in payload["projects"]), payload["projects"]
print("image ok", file=os.fdopen(os.dup(1), "w"), flush=True)
os._exit(0)
'''

WEBUI_DRIVER = r'''
import importlib.util
import os
import sys
from pathlib import Path

spec = importlib.util.spec_from_file_location("patch_wpl", "/bootstrap/scripts/patch-webui-projects-library.py")
patch_wpl = importlib.util.module_from_spec(spec)
spec.loader.exec_module(patch_wpl)
patch_wpl.LIBRARY_SRC = Path("/bootstrap/scripts/projects_library.py")

target = Path("/apptoo/api/workspace.py")
first = patch_wpl.patch(target)
assert "patched " in first and "already" not in first, first
second = patch_wpl.patch(target)
assert "already patched" in second, second

for name in ("alpha", ".hidden"):
    os.makedirs("/opt/projects/" + name, exist_ok=True)

sys.path.insert(0, "/apptoo")
import api.workspace as ws

got = {w["path"]: w["name"] for w in ws.load_workspaces()}
assert got.get("/opt/projects/alpha") == "alpha", got
assert not any(".hidden" in p for p in got), got
assert "/opt/projects" in got, got
print("image ok")
'''


def webui_image() -> str:
    text = (ROOT / "docker-compose.yml").read_text()
    m = re.search(r"(ghcr\.io/nesquena/hermes-webui):\$\{HERMES_WEBUI_IMAGE_TAG:-([^}]+)\}", text)
    expect(m is not None, "docker-compose.yml has no hermes-webui image pin")
    return f"{m.group(1)}:{m.group(2)}"


def webui_image_present(image: str) -> bool:
    try:
        return subprocess.run(["docker", "image", "inspect", image], capture_output=True).returncode == 0
    except FileNotFoundError:
        return False


def main() -> None:
    test_merge_projects()
    test_merge_workspaces()
    print("ok projects library merge (host)")
    hermes_image.maybe_run(hermes_image.PATCH_PRELUDE + HERMES_DRIVER)
    if "--host-only" in sys.argv[1:]:
        return
    image = webui_image()
    if webui_image_present(image):
        hermes_image.run_driver(WEBUI_DRIVER, image=image, python="python3")
    else:
        soft_skip(f"WebUI patch checks ({image} not present)")


if __name__ == "__main__":
    main()
