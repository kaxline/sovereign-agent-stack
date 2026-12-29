#!/usr/bin/env python3
"""Checks for the tool-call shape overlays: text-mimicked call recovery,
tool_call argument shapes, and the two tool_search edits.

The host part imports compose/hermes/text_tool_call_recovery.py with a stub
ToolCall and covers each mimic shape, the rejections (positional, **kwargs and
non-literal arguments, unknown names, plain prose), max_calls and
try_recover_assistant_tool_calls.

With the image present (or --image) the driver checks first that upstream
tool_search.py still ignores tools.tool_search.always_include, then applies
patch-text-tool-call-recovery.py, patch-tool-call-flat-args.py,
patch-tool-search-always-include.py and patch-tool-search-visible.py and
checks: recovery with Hermes' own ToolCall, normalize_tool_call_entries on
the argument shapes, an always_include name kept visible, and tool_search
answering a query for a visible tool with already_available.
"""

from __future__ import annotations

import importlib.util
import json
import sys
import types
from dataclasses import dataclass
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts" / "lib"))

import hermes_image  # noqa: E402
from testkit import Checks  # noqa: E402

MODULE = ROOT / "compose" / "hermes" / "text_tool_call_recovery.py"
checks = Checks()


@dataclass
class ToolCall:
    id: str
    name: str
    arguments: str


def load():
    for name in ("agent", "agent.transports"):
        sys.modules.setdefault(name, types.ModuleType(name))
    types_mod = types.ModuleType("agent.transports.types")
    types_mod.ToolCall = ToolCall
    sys.modules["agent.transports.types"] = types_mod
    spec = importlib.util.spec_from_file_location("text_tool_call_recovery", MODULE)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def recovered(mod, text, names=("search_files", "read_file"), **kw):
    return [(c.name, json.loads(c.arguments)) for c in mod.recover_tool_calls(text, set(names), **kw)]


def check_shapes(mod) -> None:
    cases = {
        "python call": ('search_files(target="files", pattern="*", path="/opt/data")',
                        [("search_files", {"target": "files", "pattern": "*", "path": "/opt/data"})]),
        "python call on its own line in prose": ("Let me look.\nread_file(path='/a', limit=5)\nDone.",
                                                 [("read_file", {"path": "/a", "limit": 5})]),
        "python call with no arguments": ("search_files()", [("search_files", {})]),
        "xml slash name": ('<function/name="search_files" parameters="{\\"pattern\\": \\"*.md\\"}"></function>',
                           [("search_files", {"pattern": "*.md"})]),
        "xml function name": ('<function name="read_file">{"path": "/b"}</function>',
                              [("read_file", {"path": "/b"})]),
        "xml function name, python dict": ("<function name=\"read_file\">{'path': '/c'}</function>",
                                           [("read_file", {"path": "/c"})]),
        "positional argument": ('search_files("*")', []),
        "**kwargs": ("search_files(**opts)", []),
        "non-literal argument": ("search_files(pattern=os.getcwd())", []),
        "unknown name": ('delete_everything(path="/")', []),
        "plain prose": ("I searched the files (all of them) and found nothing.", []),
        "empty": ("", []),
    }
    for label, (text, want) in cases.items():
        got = recovered(mod, text)
        checks.expect(got == want, f"{label}: want {want}, got {got}")

    # The name gate skips an unknown call and takes the next valid one.
    text = '<function name="nope">{"a": 1}</function>\nread_file(path="/d")'
    checks.expect(recovered(mod, text) == [("read_file", {"path": "/d"})], "name gate then next call")
    two = 'read_file(path="/e")\nsearch_files(pattern="x")'
    checks.expect(len(recovered(mod, two)) == 1, "max_calls defaults to 1")
    got = recovered(mod, two, max_calls=5)
    checks.expect(got == [("read_file", {"path": "/e"}), ("search_files", {"pattern": "x"})], f"max_calls=5: {got}")
    ids = [c.id for c in mod.recover_tool_calls(two, {"read_file", "search_files"}, max_calls=5)]
    checks.expect(ids == ["text_recover_1", "text_recover_2"], f"call ids: {ids}")
    checks.expect(recovered(mod, two, names={"read_file": {}}) == [("read_file", {"path": "/e"})],
                  "valid names as a dict")
    checks.expect(mod.recover_tool_calls(two, None) == [], "no valid names, no recovery")


def check_message(mod) -> None:
    statuses: list[str] = []

    def agent(streamed=""):
        return SimpleNamespace(valid_tool_names={"search_files"}, _current_streamed_assistant_text=streamed,
                               _emit_status=statuses.append)

    def message(content=None, tool_calls=None, reasoning=None):
        return SimpleNamespace(content=content, tool_calls=tool_calls, reasoning=reasoning, reasoning_content=None)

    msg = message('search_files(pattern="todo")')
    out = mod.try_recover_assistant_tool_calls(agent(), msg)
    checks.expect(len(out) == 1 and msg.tool_calls == list(out), f"recovered onto the message: {msg}")
    checks.expect(msg.content == "", f"mimic content cleared: {msg.content!r}")
    checks.expect(statuses and "search_files" in statuses[-1], f"status line: {statuses}")

    existing = [ToolCall("c1", "read_file", "{}")]
    msg = message('search_files(pattern="todo")', tool_calls=existing)
    checks.expect(mod.try_recover_assistant_tool_calls(agent(), msg) == () and msg.tool_calls is existing,
                  "structured tool_calls are left alone")

    msg = message("Here is my answer.", reasoning='search_files(pattern="r")')
    out = mod.try_recover_assistant_tool_calls(agent(), msg)
    checks.expect([c.name for c in out] == ["search_files"], f"recovered from reasoning: {out}")
    checks.expect(msg.content == "Here is my answer.", f"prose content kept: {msg.content!r}")

    msg = message("")
    out = mod.try_recover_assistant_tool_calls(agent('search_files(pattern="s")'), msg)
    checks.expect([c.name for c in out] == ["search_files"], f"recovered from streamed text: {out}")

    msg = message("Nothing to call here.")
    checks.expect(mod.try_recover_assistant_tool_calls(agent(), msg) == () and msg.tool_calls is None,
                  "plain prose recovers nothing")
    checks.expect(mod.try_recover_assistant_tool_calls(agent(), None) == (), "no message")


IMAGE_DRIVER = hermes_image.PATCH_PRELUDE + r'''
import json
import os
import subprocess
import sys

os.makedirs("/tmp/hh", exist_ok=True)
os.environ["HERMES_HOME"] = "/tmp/hh"
with open("/tmp/hh/config.yaml", "w") as f:
    f.write("tools:\n  tool_search:\n    always_include: [session_search]\n")
sys.path.insert(0, "/opt/hermes")

# Upstream still ignores always_include. When it starts reading it, re-check
# patch-tool-search-always-include.py: it may be redundant or conflict. Run in
# a child so this process imports only the patched modules.
UPSTREAM = """
import sys
sys.path.insert(0, "/opt/hermes")
import tools.tool_search as ts
assert "always_include" not in open(ts.__file__).read(), "upstream tool_search.py reads always_include now: re-check the overlay"
defer = ts.load_config_readonly().effective_defer_tools
assert "session_search" in defer, "session_search left the curated defer list: pick another name"
assert ts.is_deferrable_tool_name("session_search", defer), "upstream defers session_search"
"""
out = subprocess.run([sys.executable, "-c", UPSTREAM], capture_output=True, text=True)
if out.returncode != 0:
    raise SystemExit(f"FAIL upstream always_include check: {out.stdout}{out.stderr}")

run_patches(["patch-text-tool-call-recovery.py", "patch-tool-call-flat-args.py",
             "patch-tool-search-always-include.py", "patch-tool-search-visible.py"])
import tools.tool_search as ts

# Recovery with Hermes' own ToolCall.
from agent.text_tool_call_recovery import recover_tool_calls
calls = recover_tool_calls('search_files(pattern="todo")', {"search_files"})
assert len(calls) == 1 and calls[0].name == "search_files", calls
assert json.loads(calls[0].arguments) == {"pattern": "todo"}, calls[0].arguments

# tool_call argument shapes.
from tools.tool_search_validation import normalize_tool_call_entries as norm
U = "mcp__searxng__web_url_read"
shapes = {
    "flat siblings in an entry": ({"calls": [{"name": U, "url": "u"}]}, [{"name": U, "arguments": {"url": "u"}}]),
    "flat siblings beside calls": ({"calls": [{"name": U}], "url": "u"}, [{"name": U, "arguments": {"url": "u"}}]),
    "legacy single, flat": ({"name": U, "url": "u"}, [{"name": U, "arguments": {"url": "u"}}]),
    "nested name, dict arguments": ({"calls": [{"arguments": {"name": U, "url": "u"}}]},
                                    [{"name": U, "arguments": {"url": "u"}}]),
    "nested name, JSON-string arguments": ({"calls": [{"arguments": json.dumps({"name": "web_url_read", "url": "u"})}]},
                                           [{"name": U, "arguments": {"url": "u"}}]),
    "short alias": ({"calls": [{"name": "web_url_read", "arguments": {"url": "u"}}]},
                    [{"name": U, "arguments": {"url": "u"}}]),
    "stringified calls": ({"calls": json.dumps([{"name": "web_url_read", "arguments": {"url": "u"}}])},
                          [{"name": U, "arguments": {"url": "u"}}]),
    "correct call unchanged": ({"calls": [{"name": "mcp__x__y", "arguments": {"q": 1}}]},
                               [{"name": "mcp__x__y", "arguments": {"q": 1}}]),
}
for label, (args, want) in shapes.items():
    entries, err = norm(args)
    assert err is None and entries == want, f"{label}: {entries} {err}"
entries, err = norm({"calls": "[not json"})
assert entries == [] and "not valid JSON" in err, err
entries, err = norm({"calls": [{"arguments": {"name": "tool_call", "calls": []}}]})
assert entries == [] and "bridge tool" in err, err
entries, err = norm({"calls": [{"arguments": {"url": "u"}}]})
assert entries == [] and "requires a 'name'" in err, err

# always_include keeps a curated-defer name visible.
cfg = ts.load_config_readonly()
assert cfg.always_include == frozenset({"session_search"}), cfg.always_include
assert not ts.is_deferrable_tool_name("session_search", cfg.effective_defer_tools)
assert ts.ToolSearchConfig.from_raw({"always_include": "session_search"}).always_include == frozenset()

# tool_search answers a query for a visible tool.
def td(name, desc):
    return {"type": "function", "function": {"name": name, "description": desc,
                                             "parameters": {"type": "object", "properties": {}}}}
out = json.loads(ts.dispatch_tool_search({"queries": ["terminal shell command"]},
                                         current_tool_defs=[td("terminal", "Run a shell command in a terminal")],
                                         config=ts.ToolSearchConfig.from_raw(None)))
group = out["results"][0]
if "loaded" in group:  # v1.1.2 searches the loaded tools itself; the overlay leaves it alone
    assert group["matches"] == [] and list(group["loaded"]) == ["terminal"], group
    assert "Call the tool directly" in group["hint"], group
else:
    assert group["matches"] == [] and group["already_available"] == ["terminal"], group
    assert "already visible" in group["hint"], group
    assert "call it directly" in out["tools"]["terminal"]["hint"], out["tools"]
os.write(1, b"image ok\n")
'''


def main() -> None:
    mod = load()
    check_shapes(mod)
    check_message(mod)
    checks.finish("ok")
    hermes_image.maybe_run(IMAGE_DRIVER)


if __name__ == "__main__":
    main()
