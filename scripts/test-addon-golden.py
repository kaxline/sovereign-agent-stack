#!/usr/bin/env python3
"""Golden output of addon_manifest's plans, cron fence and instances view.

Runs every plan builder, the cron fence family, instances_view and the CLI
over addons/ and the instance store in scripts/fixtures/addon-golden/store,
and compares the text with scripts/fixtures/addon-golden/expected.txt. The
bootstrap and Boundary read these formats, so a change to that file is a
change to a contract (docs/contracts/tools.md).

    python3 scripts/test-addon-golden.py            # compare
    python3 scripts/test-addon-golden.py --update   # rewrite expected.txt
"""

from __future__ import annotations

import contextlib
import difflib
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts" / "lib"))
import addon_manifest as am  # noqa: E402
import addon_view  # noqa: E402

GOLDEN = ROOT / "scripts" / "fixtures" / "addon-golden"
ADDONS = ROOT / "addons"
PROFILES = ("default", "api-server", "browser")


def manifests() -> list[tuple[str, dict]]:
    out = []
    for path in sorted(ADDONS.glob("*/addon.json")):
        out.append((path.parent.name, json.loads(path.read_text(encoding="utf-8"))))
    return out


def env_on() -> dict:
    """Every builtin and gate flag on, except Twenty's local gate."""
    env = {}
    for _sid, m in manifests():
        env[m["builtin"]["flag"]] = "1"
        for g in m.get("gates", []):
            env[g["flag"]] = "1"
    env["TWENTY_LOCAL_ENABLED"] = "0"
    return env


def published() -> dict:
    """Every compose service of every manifest, its port on 20000 + n."""
    pub, n = {}, 0
    for _sid, m in manifests():
        for svc in (m.get("services") or {}).values():
            if "port" in svc:
                pub[svc["compose"]] = {svc["port"]: 20000 + n}
                n += 1
    return pub


def make_invalid(tmp: Path) -> Path:
    """An addons dir holding invalid copies of an instance add-on and a
    service add-on, for the fail-closed paths."""
    out = tmp / "invalid-addons"
    for sid in ("twenty", "gptr"):
        (out / sid).mkdir(parents=True)
        m = json.loads((ADDONS / sid / "addon.json").read_text(encoding="utf-8"))
        m["version"] = "not-semver"
        (out / sid / "addon.json").write_text(am.canonical(m), encoding="utf-8")
    return out


def golden_text() -> str:
    tmp = Path(tempfile.mkdtemp())
    try:
        data = tmp / "data"
        shutil.copytree(GOLDEN / "store", data)
        invalid = make_invalid(tmp)
        sections: list[tuple[str, list[str]]] = []

        def run(label: str, fn) -> None:
            err = io.StringIO()
            with contextlib.redirect_stderr(err):
                out = fn()
            lines = out if isinstance(out, list) else [json.dumps(out, sort_keys=True, indent=1)]
            lines = [str(x) for x in lines] + [f"stderr: {e}" for e in err.getvalue().splitlines()]
            sections.append((label, lines))

        on, off = env_on(), {}
        for label, addons in (("addons", ADDONS), ("invalid", invalid)):
            for envname, env in (("on", on), ("off", off)):
                for prof in PROFILES:
                    run(f"{label} mcp-plan {prof} env={envname}",
                        lambda: am.mcp_plan(addons, prof, env))
                    run(f"{label} instances-plan {prof} env={envname}",
                        lambda: am.instances_plan(addons, data, prof, env))
                    run(f"{label} vault-plan {prof} env={envname}",
                        lambda: am.vault_plan(addons, prof, env))
                run(f"{label} mcp-urls env={envname}", lambda: am.mcp_urls(addons, env))
                run(f"{label} cron_fence env={envname}",
                    lambda: [list(x) for x in am.cron_fence(addons, env, data)])
                run(f"{label} cron_client_allow env={envname}",
                    lambda: am.cron_client_allow(addons, env))
            run(f"{label} cron_fence no store", lambda: [list(x) for x in am.cron_fence(addons, {})])
            run(f"{label} cron_fence_toolsets", lambda: [list(x) for x in am.cron_fence_toolsets(addons)])
            for sid in sorted(p.parent.name for p in addons.glob("*/addon.json")):
                run(f"{label} services {sid}", lambda: list(am.service_names(addons, sid)))

        names = ["nope", "crm-main", "crm-", "todos-remote", "budget-home", "caldav-home", "Caldav-home"]
        for _sid, m in manifests():
            for e in am.mcp_entries(m):
                if "name" in e:
                    names.append(e["name"])
        for name in names:
            run(f"mcp-keywords {name}", lambda: am.mcp_keywords(ADDONS, name))

        pub = published()
        for sid in ("twenty", "caldav", "vikunja", "actual", "gptr", "nope"):
            for envname, env in (("on", on), ("off", off)):
                for pname, p in (("published", pub), ("none", {})):
                    run(f"instances_view {sid} env={envname} {pname}",
                        lambda: addon_view.instances_view(ADDONS, data, sid, p, env))

        # The CLI, as the bootstrap, crm.sh and doctor-addon.sh run it.
        cli = [sys.executable, str(ROOT / "scripts" / "lib" / "addon_manifest.py")]
        for args, env in ((["validate", str(ADDONS)], {}),
                          (["validate", str(invalid)], {}),
                          (["mcp-urls", str(ADDONS)], {}),
                          (["mcp-plan", str(ADDONS), "default"], on),
                          (["mcp-plan", str(invalid), "default"], on),
                          (["mcp-keywords", str(ADDONS), "todos-main"], {}),
                          (["instances-plan", str(ADDONS), str(data), "default"], on),
                          (["instances-plan", str(invalid), str(data), "api-server"], on),
                          (["services", str(ADDONS), "sql"], {}),
                          (["services", str(ADDONS), "nope"], {}),
                          (["vault-plan", str(ADDONS), "default"], on)):
            r = subprocess.run(cli + args, capture_output=True, text=True,
                               env={"PATH": os.environ.get("PATH", ""), **env})
            lines = r.stdout.splitlines() + [f"stderr: {e}" for e in r.stderr.splitlines()]
            sections.append((f"cli {args[0]} {' '.join(Path(a).name for a in args[1:])} exit={r.returncode}",
                             lines))
        r = subprocess.run(cli, capture_output=True, text=True)
        sections.append(("cli no arguments", [f"exit={r.returncode}", f"usage={bool(r.stderr.strip())}"]))

        text = "".join(f"## {label}\n" + "".join(f"{line}\n" for line in lines) for label, lines in sections)
        return (text.replace(str(data), "<data>").replace(str(invalid), "<invalid>")
                .replace(str(ADDONS), "<addons>"))
    finally:
        shutil.rmtree(tmp)


def main() -> int:
    expected = GOLDEN / "expected.txt"
    text = golden_text()
    if sys.argv[1:] == ["--update"]:
        expected.write_text(text, encoding="utf-8")
        print(f"wrote {expected.relative_to(ROOT)}")
        return 0
    want = expected.read_text(encoding="utf-8")
    if text == want:
        print("ok: plans, cron fence, instances view and CLI match the golden output")
        return 0
    sys.stdout.writelines(list(difflib.unified_diff(
        want.splitlines(keepends=True), text.splitlines(keepends=True),
        "expected.txt", "actual"))[:200])
    print("FAIL: output differs from scripts/fixtures/addon-golden/expected.txt")
    return 1


if __name__ == "__main__":
    sys.exit(main())
