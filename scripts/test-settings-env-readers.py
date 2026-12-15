#!/usr/bin/env python3
"""settings.env has one format and three readers: addon_store._read_env on the
host, and copies in the detector and email-imap images, which can't import the
host module. Fails if the copies' code or behaviour drifts from the host's.

Loads each module by path, compares the function bodies (docstrings aside),
runs the same files through all three, and round-trips _write_env output.
"""

from __future__ import annotations

import ast
import importlib.util
import inspect
import os
import sys
import tempfile
import textwrap
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts" / "lib"))
from testkit import Checks  # noqa: E402

import addon_store  # noqa: E402


def load(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


detector = load("settings_parity_detector", ROOT / "compose" / "detector" / "detector.py")
email_addon = load("settings_parity_email_addon", ROOT / "compose" / "email-imap" / "lib" / "email_addon.py")

READERS = {
    "addon_store": addon_store._read_env,
    "detector": detector._read_env,
    "email_addon": email_addon._read_env,
}

t = Checks()


def body_dump(fn) -> str:
    tree = ast.parse(textwrap.dedent(inspect.getsource(fn)))
    node = tree.body[0]
    body = node.body
    if body and isinstance(body[0], ast.Expr) and isinstance(body[0].value, ast.Constant):
        body = body[1:]  # docstring
    return ast.dump(ast.Module(body=body, type_ignores=[]))


host = body_dump(addon_store._read_env)
for name, fn in READERS.items():
    t.expect(body_dump(fn) == host, f"{name}._read_env has the same code as addon_store._read_env")

TMP = Path(tempfile.mkdtemp(prefix="settings-env-readers-"))


def run_all(path: Path) -> dict[str, object]:
    out: dict[str, object] = {}
    for name, fn in READERS.items():
        try:
            out[name] = fn(path)
        except Exception as e:  # noqa: BLE001 - the error type is part of what must agree
            out[name] = type(e).__name__
    return out


def case(label: str, data: bytes | None, want: object) -> None:
    path = TMP / f"{label.replace(' ', '-')}.env"
    if data is not None:
        path.write_bytes(data)
    got = run_all(path)
    for name, value in got.items():
        t.expect(value == want, f"{label}: {name} gives {value!r}, want {want!r}")


case("plain", b"A=1\nB=two\n", {"A": "1", "B": "two"})
case("single quotes", b"A='x y'\n", {"A": "x y"})
case("double quotes", b'A="x y"\n', {"A": "x y"})
case("quoted quote", b"A='it'\"'\"'s'\n", {"A": "it's"})
case("equals in value", b"A=x=y=z\nB='k=v'\n", {"A": "x=y=z", "B": "k=v"})
case("empty value", b"A=\nB=''\n", {"A": "", "B": ""})
case("blank lines", b"\n\nA=1\n\n   \n", {"A": "1"})
case("comment line", b"# A=0\nA=1\n", {"A": "1"})
# shlex keeps "#" as a word, so a trailing comment makes three words: skipped.
case("trailing comment skipped", b"A=1  # note\nB=2\n", {"B": "2"})
case("no trailing newline", b"A=1", {"A": "1"})
case("CRLF", b"A=1\r\nB='x y'\r\n", {"A": "1", "B": "x y"})
case("bad quoting skipped", b"A='unterminated\nB=2\n", {"B": "2"})
case("two words skipped", b"A=1 B=2\nC=3\n", {"C": "3"})
case("no equals skipped", b"JUSTAWORD\nA=1\n", {"A": "1"})
case("last one wins", b"A=1\nA=2\n", {"A": "2"})
case("export-style skipped", b"export A=1\n", {})
case("utf-8", "A='café ☕'\n".encode(), {"A": "café ☕"})
case("missing file", None, {})

# A file that can't be read raises rather than reading as empty, so the host
# never rewrites settings.env from an empty dict.
if os.geteuid() == 0:
    print("skip: unreadable file (running as root)  # strict-ok: root reads mode-000 files")
else:
    p = TMP / "unreadable.env"
    p.write_text("A=1\n")
    p.chmod(0)
    try:
        for name, value in run_all(p).items():
            t.expect(value == "PermissionError", f"unreadable: {name} gives {value!r}, want PermissionError")
    finally:
        p.chmod(0o600)

d = TMP / "dir.env"
d.mkdir()
for name, value in run_all(d).items():
    t.expect(value == "IsADirectoryError", f"directory: {name} gives {value!r}, want IsADirectoryError")

# What the host writes, every reader reads back unchanged.
values = {
    "PLAIN": "abc",
    "SPACES": "a b  c",
    "QUOTES": "it's \"q\"",
    "EQUALS": "k=v=w",
    "EMPTY": "",
    "SHELL": "$HOME `x` \\ ; | & #",
    "UNICODE": "naïve ☕",
}
w = TMP / "written.env"
addon_store._write_env(w, values)
for name, value in run_all(w).items():
    t.expect(value == values, f"round trip: {name} gives {value!r}")

t.finish("ok: settings.env readers agree")
