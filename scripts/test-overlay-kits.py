#!/usr/bin/env python3
"""Checks that overlays under compose/hermes use the shared kits, and get them.

Host-only and stdlib-only. Two rules (AS-0159):

1. No overlay module builds gateway contracts itself. ``MethodContract(``,
   ``EventContract(`` and ``create_model(`` belong in gateway_overlay_kit.py;
   overlays call its ``extend_params``, ``extend_result``, ``extend_payload`` or
   ``extend_capabilities``.
2. A kit reaches an overlay only when a patch script copies it into the image.
   Every overlay module that imports a kit must be installed by at least one
   patch script, and every patch script that installs it must install the kit too.

Each rule is also run against a temp dir holding a bad overlay, so a regex that
stops matching fails here instead of passing silently.
"""
from __future__ import annotations

import re
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
HERMES = ROOT / "compose" / "hermes"

# Modules that overlays import and patch scripts copy beside them.
KITS = ("gateway_overlay_kit", "vault_prompt_slot")
# Imported by patch scripts on the host side of the build, never installed.
PATCH_HELPERS = ("overlay_patch",)
CONTRACT_BUILD = re.compile(r"\b(MethodContract|EventContract)\(|\bcreate_model\(")
KIT_FUNCTIONS = "gateway_overlay_kit.extend_params / extend_result / extend_payload / extend_capabilities"

failures: list[str] = []


def check(name: str, ok: bool, detail: str = "") -> None:
    print(f"{'ok' if ok else 'FAIL'} {name}")
    if not ok:
        failures.append(f"{name}: {detail}")


def overlay_modules(hermes: Path) -> list[Path]:
    skip = set(KITS) | set(PATCH_HELPERS)
    return sorted(p for p in hermes.glob("*.py")
                  if not p.name.startswith("patch-") and p.stem not in skip)


def imports(src: str, module: str) -> bool:
    pattern = (rf"^\s*(import\s+{module}\b|from\s+[\w.]*\b{module}\s+import\b"
               rf"|from\s+[\w.]+\s+import\s+[^\n]*\b{module}\b)")
    return re.search(pattern, src, re.M) is not None


def installs(patch_src: str, module: str) -> bool:
    return re.search(rf'BOOTSTRAP\s*/\s*"{module}\.py"|"/bootstrap/{module}\.py"', patch_src) is not None


def contract_builders(hermes: Path) -> list[str]:
    """``file:line`` for every contract built outside the kit."""
    hits = []
    for path in overlay_modules(hermes):
        for n, line in enumerate(path.read_text().splitlines(), 1):
            if CONTRACT_BUILD.search(line):
                hits.append(f"{path.name}:{n}")
    return hits


def install_gaps(hermes: Path) -> list[str]:
    """One line per overlay that imports a kit its installing patch script leaves out."""
    patches = {p.name: p.read_text() for p in sorted(hermes.glob("patch-*.py"))}
    gaps = []
    for path in overlay_modules(hermes):
        src = path.read_text()
        for kit in KITS:
            if not imports(src, kit):
                continue
            installers = [name for name, psrc in patches.items() if installs(psrc, path.stem)]
            if not installers:
                gaps.append(f"{path.name} imports {kit} but no patch script installs {path.name}")
            for name in installers:
                if not installs(patches[name], kit):
                    gaps.append(f"{name} installs {path.name}, which imports {kit}, "
                                f'but not {kit}.py (add install(BOOTSTRAP / "{kit}.py", ...))')
    return gaps


def self_test() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        d = Path(tmp)
        (d / "gateway_overlay_kit.py").write_text("def extend_params(): pass\n")
        (d / "bad_overlay.py").write_text(
            "def declare_contracts():\n"
            "    from agent import gateway_overlay_kit as kit\n"
            "    params = create_model('P')\n"
            "    registry.EVENTS['e'] = registry.EventContract('e', params, '')\n")
        (d / "patch-bad-overlay.py").write_text(
            'install(BOOTSTRAP / "bad_overlay.py", AGENT / "bad_overlay.py", TAG)\n')
        (d / "orphan.py").write_text("import gateway_overlay_kit as kit\n")
        check("self-test: contract builders are found",
              contract_builders(d) == ["bad_overlay.py:3", "bad_overlay.py:4"], str(contract_builders(d)))
        gaps = install_gaps(d)
        check("self-test: a missing kit install is found",
              any(g.startswith("patch-bad-overlay.py installs bad_overlay.py") for g in gaps), str(gaps))
        check("self-test: an overlay no patch installs is found",
              any(g.startswith("orphan.py imports") for g in gaps), str(gaps))
        (d / "patch-bad-overlay.py").write_text(
            'install(BOOTSTRAP / "bad_overlay.py", AGENT / "bad_overlay.py", TAG)\n'
            'install(BOOTSTRAP / "gateway_overlay_kit.py", AGENT / "gateway_overlay_kit.py", TAG)\n')
        check("self-test: installing the kit clears the gap",
              not any(g.startswith("patch-bad-overlay.py") for g in install_gaps(d)), str(install_gaps(d)))


def main() -> None:
    self_test()
    hits = contract_builders(HERMES)
    check("no overlay builds gateway contracts outside the kit", not hits,
          f"{', '.join(hits)}; use {KIT_FUNCTIONS}")
    gaps = install_gaps(HERMES)
    check("every overlay that imports a kit is installed with it", not gaps, "; ".join(gaps))
    check("the checks saw the kit users",
          {"client_context.py", "turn_speaker.py", "gateway_liveness.py", "history_budget_hook.py",
           "vault_capture_secret.py"} <= {p.name for p in overlay_modules(HERMES)
                                          if any(imports(p.read_text(), k) for k in KITS)})
    if failures:
        for f in failures:
            print(f"FAIL {f}", file=sys.stderr)
        sys.exit(1)
    print("ok")


if __name__ == "__main__":
    main()
