#!/usr/bin/env python3
"""Checks for opencode-mcp: root handling (needs_access hint, path aliases),
task bookkeeping (status, wait, continue, eviction of finished tasks) and
task completion (_run_prompt against a scripted fake OpenCode: when a turn
counts as finished, the /message fallback and the timeout paths).

Stdlib only. fastmcp, httpx and starlette are stubbed so server.py imports
without the container's dependencies; no tool talks to OpenCode here. The
fastmcp stub matches 2.x, where @mcp.tool() returns a tool object rather than
the function, so tests call tools through .fn and a tool calling another tool
directly fails here as it does in the container.
"""

from __future__ import annotations

import asyncio
import importlib.util
import os
import sys
import threading
import time
import types
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent / "lib"))
from testkit import Checks  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
SERVER = ROOT / "compose" / "opencode-mcp" / "server.py"

checks = Checks()


def install_stubs() -> None:
    class FunctionTool:
        def __init__(self, fn):
            self.fn = fn

        def __call__(self, *args, **kwargs):
            raise TypeError(f"'FunctionTool' object is not callable ({self.fn.__name__})")

    class FastMCP:
        def __init__(self, *args, **kwargs):
            pass

        def tool(self, *args, **kwargs):
            return FunctionTool

        def custom_route(self, *args, **kwargs):
            return lambda fn: fn

    stubs = {
        "fastmcp": {"FastMCP": FastMCP},
        "httpx": {},
        "starlette": {},
        "starlette.requests": {"Request": object},
        "starlette.responses": {"JSONResponse": lambda content: content},
    }
    for name, attrs in stubs.items():
        if name in sys.modules:
            continue
        mod = types.ModuleType(name)
        for key, value in attrs.items():
            setattr(mod, key, value)
        sys.modules[name] = mod


def load(env: dict[str, str]):
    """Import a fresh copy of server.py under env (it reads env at import)."""
    keys = (
        "OPENCODE_WORKSPACE_HOST",
        "CODING_EXTRA_ROOTS",
        "CODING_ROOTS_APP_MANAGED",
        "CODING_PATH_ALIASES",
    )
    saved = {k: os.environ.get(k) for k in keys}
    for k in keys:
        os.environ.pop(k, None)
    os.environ.update(env)
    try:
        spec = importlib.util.spec_from_file_location("opencode_mcp_server", SERVER)
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        return mod
    finally:
        for k, v in saved.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v


def wait_in_thread(mod, task_id: str, timeout_sec: int, limit: float):
    """Run coding_wait_for_task in a thread; return its result or None if it hangs."""
    box: dict = {}

    def run():
        box["out"] = mod.coding_wait_for_task.fn(task_id, timeout_sec=timeout_sec)

    thread = threading.Thread(target=run, daemon=True)
    thread.start()
    thread.join(limit)
    return box.get("out")


def check_tasks(mod) -> None:
    mod.POLL_INTERVAL_SEC = 0.05
    started: list[str] = []
    mod._start_worker = started.append

    def finish(task_id: str, status: str = "completed", error=None) -> None:
        with mod._tasks_lock:
            task = mod._tasks[task_id]
            task.update(status=status, error=error, finished_at=time.time(), progress="done")
            if task["session_id"] is None:
                task["session_id"] = "ses-" + task_id[:4]

    out = mod.coding_start_task.fn("/Users/you/code/app", "  fix it  ")
    first = out["task_id"]
    checks.expect(started == [first], f"start should launch one worker: {started}")
    status = mod.coding_get_task_status.fn(first)
    checks.expect(
        set(status) == {"ok", "task_id", "status", "directory", "session_id"},
        f"status keys while pending: {sorted(status)}",
    )
    checks.expect(mod._tasks[first]["prompt"] == "fix it", "prompt should be stripped")

    # Waiting on a running task times out instead of hanging.
    out = wait_in_thread(mod, first, timeout_sec=1, limit=5)
    checks.expect(out is not None, "wait on a running task did not return")
    checks.expect(bool(out) and out.get("timed_out") is True, f"running wait: {out}")

    # Waiting on a finished task returns its status (this hung on the re-taken lock).
    finish(first)
    out = wait_in_thread(mod, first, timeout_sec=5, limit=3)
    checks.expect(out is not None, "wait on a completed task hung")
    if out:
        checks.expect(out.get("status") == "completed", f"completed wait: {out}")
        checks.expect(out.get("progress") == "done", f"completed wait progress: {out}")
        checks.expect(out == mod.coding_get_task_status.fn(first), "wait and status should agree")
    # A hung wait keeps the lock, and every check below would block on it.
    if not checks.expect(mod._tasks_lock.acquire(timeout=1), "task lock left held after wait"):
        return
    mod._tasks_lock.release()

    out = mod.coding_continue_task.fn(first, "and the docs")
    child = out.get("task_id")
    checks.expect(out.get("parent_task_id") == first, f"continue: {out}")
    checks.expect(child in mod._tasks, "continue should register a task")
    if child in mod._tasks:
        checks.expect(
            set(mod._tasks[child]) == set(mod._tasks[first]) | {"parent_task_id"},
            f"continue task keys: {sorted(mod._tasks[child])}",
        )
        checks.expect(mod._tasks[child]["session_id"] == mod._tasks[first]["session_id"],
                      "continue should reuse the session")
    finish(child, "failed", "boom")
    out = wait_in_thread(mod, child, timeout_sec=5, limit=3)
    checks.expect(bool(out) and out.get("status") == "failed" and out.get("error") == "boom",
                  f"failed wait: {out}")
    out = mod.coding_get_task_status.fn("nope")
    checks.expect(out == {"ok": False, "error": "unknown task_id: nope"}, f"unknown status: {out}")

    # Finished tasks are evicted oldest-first past the cap; running ones stay.
    keep = getattr(mod, "FINISHED_TASKS_KEPT", None)
    checks.expect(isinstance(keep, int) and keep > 0, "FINISHED_TASKS_KEPT should be a positive int")
    if isinstance(keep, int) and keep > 0:
        running = mod.coding_start_task.fn("/Users/you/code/app", "long job")["task_id"]
        for _ in range(keep + 5):
            finish(mod.coding_start_task.fn("/Users/you/code/app", "short job")["task_id"])
        mod.coding_start_task.fn("/Users/you/code/app", "one more")
        finished = [t for t in mod._tasks.values() if t["status"] in ("completed", "failed")]
        checks.expect(len(finished) <= keep, f"{len(finished)} finished tasks kept, cap {keep}")
        checks.expect(running in mod._tasks, "a running task was evicted")
        checks.expect(first not in mod._tasks, "the oldest finished task should be evicted")


def check_tasks_route(mod) -> None:
    """GET /tasks lists pending and running tasks only, without prompt or progress."""
    mod._start_worker = lambda task_id: None
    out = asyncio.run(mod.tasks(None))
    checks.expect(out == {"ok": True, "tasks": []}, f"/tasks with no tasks: {out}")
    pending = mod.coding_start_task.fn("/Users/you/code/app", "secret prompt")["task_id"]
    running = mod.coding_start_task.fn("/srv/bar", "another")["task_id"]
    done = mod.coding_start_task.fn("/srv/bar", "finished")["task_id"]
    with mod._tasks_lock:
        mod._tasks[running].update(status="running", progress="secret progress")
        mod._tasks[running]["started_at"] = 0.0
        mod._tasks[done].update(status="completed", finished_at=time.time())
    out = asyncio.run(mod.tasks(None))
    rows = out.get("tasks") or []
    checks.expect([r.get("task_id") for r in rows] == [pending, running], f"/tasks ids: {rows}")
    for row in rows:
        checks.expect(set(row) == {"task_id", "status", "directory", "started_at"}, f"/tasks keys: {row}")
    if len(rows) == 2:
        checks.expect(rows[0]["status"] == "pending" and rows[0]["directory"] == "/Users/you/code/app",
                      f"/tasks pending row: {rows[0]}")
        checks.expect(rows[1] == {"task_id": running, "status": "running", "directory": "/srv/bar",
                                  "started_at": "1970-01-01T00:00:00Z"}, f"/tasks running row: {rows[1]}")
    checks.expect("secret" not in repr(out), f"/tasks leaks task text: {out}")


class FakeResponse:
    def __init__(self, status_code: int, data=None):
        self.status_code = status_code
        self._data = data

    def json(self):
        return self._data

    def raise_for_status(self) -> None:
        if self.status_code >= 400:
            raise RuntimeError(f"HTTP {self.status_code}")


class FakeOpenCode:
    """A stand-in for the httpx client _run_prompt gets.

    Each GET of the message list returns the next of *snapshots* (the first is
    the list before the prompt), then the last one again. *status* is what
    GET /session/status answers for the session.
    """

    def __init__(self, snapshots, status=None, async_code=204, message_reply=None):
        self.snapshots = list(snapshots)
        self.status = status
        self.async_code = async_code
        self.message_reply = message_reply
        self.calls: list[tuple] = []
        self.listed = 0

    def get(self, path, params=None):
        self.calls.append(("GET", path, params))
        if path == "/session/status":
            if isinstance(self.status, Exception):
                raise self.status
            if isinstance(self.status, FakeResponse):
                return self.status
            return FakeResponse(200, {} if self.status is None else {"ses": self.status})
        i = min(self.listed, len(self.snapshots) - 1)
        self.listed += 1
        return FakeResponse(200, self.snapshots[i])

    def post(self, path, params=None, json=None):
        self.calls.append(("POST", path, params, json))
        if path.endswith("/prompt_async"):
            return FakeResponse(self.async_code)
        return FakeResponse(200, self.message_reply)


def user(text="do it"):
    return {"info": {"role": "user", "id": "u"}, "parts": [{"type": "text", "text": text}]}


def assistant(mid, finish=None, text="", completed=None):
    info = {"role": "assistant", "id": mid}
    if finish is not None:
        info["finish"] = finish
    if completed is not None:
        info["time"] = {"created": 1, "completed": completed}
    return {"info": info, "parts": [{"type": "text", "text": text}] if text else []}


def run_prompt(mod, fake, task_id="t1"):
    with mod._tasks_lock:
        mod._tasks[task_id] = {"status": "running", "progress": ""}
    try:
        return mod._run_prompt(fake, "ses", "do it", "/Users/you/code/app", task_id)
    finally:
        with mod._tasks_lock:
            mod._tasks.pop(task_id, None)


def check_completion(mod) -> None:
    mod.POLL_INTERVAL_SEC = 0
    mod.TASK_DEFAULT_TIMEOUT = 5
    old = assistant("a0", "stop", "old reply", completed=1)

    # _extract_text: text parts, completed tool output, nothing else.
    parts = [
        {"type": "text", "text": "plan"},
        {"type": "tool", "tool": "bash", "state": {"status": "completed", "output": "ok"}},
        {"type": "tool", "tool": "bash", "state": {"status": "running", "output": "half"}},
        {"type": "tool", "state": {"status": "completed", "output": "anon"}},
        {"type": "reasoning", "text": "hidden"},
        "junk",
    ]
    got = mod._extract_text(parts)
    checks.expect(got == "plan\n[bash] ok\n[tool] anon", f"_extract_text parts: {got!r}")
    checks.expect(mod._extract_text({"parts": parts[:1]}) == "plan", "_extract_text on a message dict")
    checks.expect(mod._extract_text(None) == "" and mod._extract_text("raw") == "raw",
                  "_extract_text on None and a string")

    # _assistant_snapshot: the latest assistant message, by info.role or role.
    snap = mod._assistant_snapshot([old, assistant("a1", "tool-calls", "mid"), user()])
    checks.expect(snap == {"id": "a1", "finish": "tool-calls", "completed": None, "text": "mid"},
                  f"snapshot skips a trailing user message: {snap}")
    snap = mod._assistant_snapshot([{"role": "model", "info": {"id": "m1"}, "parts": []}])
    checks.expect(snap["id"] == "m1", f"snapshot takes role model outside info: {snap}")
    checks.expect(mod._assistant_snapshot([user()])["id"] is None, "snapshot with no assistant message")

    # _prompt_finished: the finish vocabulary.
    def finished(before, **snap):
        return mod._prompt_finished(before, {"id": "a1", "finish": None, "completed": None, **snap})
    for finish in ("stop", "end_turn", "length", "error", "cancelled", "aborted", "STOP"):
        checks.expect(finished("a0", finish=finish), f"finish={finish} should end the turn")
    checks.expect(not finished("a0", finish="tool-calls", completed=5), "tool-calls is not the end")
    checks.expect(not finished("a0", finish="tool_calls", completed=5), "tool_calls is not the end")
    checks.expect(not finished("a0", completed=5), "time.completed without finish is not the end")
    checks.expect(finished("a0", finish="other", completed=5), "time.completed with another finish ends")
    checks.expect(not finished("a0", finish="other"), "an unknown finish without time.completed")
    checks.expect(not finished("a1", finish="stop"), "the assistant message from before the prompt")
    checks.expect(not mod._prompt_finished(None, {"id": None, "finish": "stop"}), "no assistant id")

    # _session_busy: each status shape.
    busy_cases = [
        ({"type": "busy"}, True), ({"status": "running"}, True), ("working", True),
        ({"type": "idle"}, False), ("done", False), ({"type": "retry"}, None), (None, None),
        (FakeResponse(500), None), (RuntimeError("down"), None),
    ]
    for status, want in busy_cases:
        got = mod._session_busy(FakeOpenCode([[]], status=status), "ses")
        checks.expect(got is want, f"_session_busy({status!r}): want {want}, got {got}")

    # A tool-call turn, then the stop turn: returns the stop turn's text.
    fake = FakeOpenCode([
        [user(), old],
        [user(), old, user(), assistant("a1", "tool-calls", "editing", completed=2)],
        [user(), old, user(), assistant("a1", "tool-calls", "editing", completed=2),
         assistant("a2", "stop", "all done", completed=3)],
    ])
    out = run_prompt(mod, fake)
    checks.expect(out == {"raw": None, "text": "all done"}, f"tool-calls then stop: {out}")
    checks.expect(fake.listed == 3, f"tool-calls then stop listed messages {fake.listed} times")
    post = [c for c in fake.calls if c[0] == "POST"]
    checks.expect(len(post) == 1 and post[0][1] == "/session/ses/prompt_async"
                  and post[0][2] == {"directory": "/Users/you/code/app"}
                  and post[0][3] == {"parts": [{"type": "text", "text": "do it"}]},
                  f"prompt_async request: {post}")

    # The previous reply is still the latest for a while: not mistaken for the answer.
    fake = FakeOpenCode([[user(), old], [user(), old], [user(), old, user()],
                         [user(), old, user(), assistant("a1", "end_turn", "new reply")]])
    out = run_prompt(mod, fake)
    checks.expect(out["text"] == "new reply" and fake.listed == 4, f"stale previous id: {out}, {fake.listed}")

    # time.completed alone never ends the turn; finish=stop on the same message does.
    fake = FakeOpenCode([[old], [old, assistant("a1", None, "almost", completed=4)],
                         [old, assistant("a1", "stop", "finished", completed=4)]])
    out = run_prompt(mod, fake)
    checks.expect(out["text"] == "finished" and fake.listed == 3, f"time.completed alone: {out}")

    # Progress while busy, in a session with no assistant text yet.
    seen: list[str] = []
    fake = FakeOpenCode([[user()], [user()], [user(), assistant("a1", "stop", "x")]], status={"type": "busy"})
    orig_list = mod._list_messages

    def spy(client, session_id, directory):
        with mod._tasks_lock:
            if "t1" in mod._tasks:
                seen.append(mod._tasks["t1"]["progress"])
        return orig_list(client, session_id, directory)
    mod._list_messages = spy
    try:
        run_prompt(mod, fake)
    finally:
        mod._list_messages = orig_list
    checks.expect("OpenCode session busy…" in seen, f"busy progress: {seen}")

    # prompt_async missing (404): the synchronous /message reply is used.
    reply = {"info": {"role": "assistant", "id": "a1"},
             "parts": [{"type": "text", "text": "sync reply"},
                       {"type": "tool", "tool": "bash", "state": {"status": "completed", "output": "ran"}}]}
    fake = FakeOpenCode([[old]], async_code=404, message_reply=reply)
    out = run_prompt(mod, fake)
    checks.expect(out == {"raw": reply, "text": "sync reply\n[bash] ran"}, f"/message fallback: {out}")
    post = [c for c in fake.calls if c[0] == "POST"]
    checks.expect([c[1] for c in post] == ["/session/ses/prompt_async", "/session/ses/message"]
                  and post[1][2] == {"directory": "/Users/you/code/app"} and post[1][3] == post[0][3],
                  f"/message fallback requests: {post}")
    fake = FakeOpenCode([[old]], async_code=404, message_reply={"info": {"id": "a1"}, "parts": []})
    out = run_prompt(mod, fake)
    checks.expect(out["text"] == str(fake.message_reply)[:2000], f"/message with no text: {out}")

    # Timeout: the latest assistant text, else TimeoutError.
    mod.TASK_DEFAULT_TIMEOUT = 0.05
    fake = FakeOpenCode([[old], [old, assistant("a1", "tool-calls", "partial work")]])
    out = run_prompt(mod, fake)
    checks.expect(out == {"raw": None, "text": "partial work"}, f"timeout with partial text: {out}")
    fake = FakeOpenCode([[user()]])
    try:
        out = run_prompt(mod, fake)
        checks.fail(f"timeout with no reply returned {out}")
    except TimeoutError as exc:
        checks.expect("timed out" in str(exc), f"timeout message: {exc}")


def main() -> int:
    install_stubs()
    base = {
        "OPENCODE_WORKSPACE_HOST": "/Users/you/code",
        "CODING_EXTRA_ROOTS": ":/srv/bar:/Users/other/foo",
    }

    # Default (developer stack): hint names the make target.
    dev = load(base)
    out = dev.coding_start_task.fn("/Users/you/elsewhere", "run the tests")
    checks.expect(out.get("needs_access") is True, f"dev: expected needs_access, got {out}")
    hint = out.get("hint", "")
    checks.expect("make coding-root-add DIR=/Users/you/elsewhere" in hint, f"dev hint: {hint}")
    checks.expect("hermes-worker" in hint, f"dev hint should name hermes-worker: {hint}")
    # HERMES_WRITE_SAFE_ROOT is on hermes, so the new root needs it recreated too.
    checks.expect("recreate hermes," in hint, f"dev hint should name hermes: {hint}")
    checks.expect(dev.coding_list_roots.fn()["aliases"] == {}, "dev: aliases should be empty")

    # App-managed: no commands, path named.
    for value in ("1", "true"):
        managed = load({**base, "CODING_ROOTS_APP_MANAGED": value})
        out = managed.coding_start_task.fn("/Users/you/elsewhere", "run the tests")
        hint = out.get("hint", "")
        checks.expect(out.get("needs_access") is True, f"managed={value}: expected needs_access")
        checks.expect("/Users/you/elsewhere" in hint, f"managed={value}: path missing: {hint}")
        for word in ("make", "docker", "compose", "recreate"):
            checks.expect(word not in hint, f"managed={value}: hint mentions {word!r}: {hint}")
    off = load({**base, "CODING_ROOTS_APP_MANAGED": "0"})
    checks.expect("make coding-root-add" in off._needs_access_hint("/x"), "managed=0 should keep dev text")

    # Aliases: two projects share a folder name (foo) under different roots.
    aliased = load({
        **base,
        "CODING_PATH_ALIASES": (
            "/opt/projects/foo=/Users/other/foo; /opt/projects/foo-app/=/Users/you/code/foo;"
            "/opt/projects/nested=/srv/bar;/opt/projects/nested/inner=/Users/you/code/inner;"
            "bad-entry;/opt/projects/rel=relative"
        ),
    })
    cases = {
        "/opt/projects/foo": "/Users/other/foo",
        "/opt/projects/foo/": "/Users/other/foo",
        "/opt/projects/foo/src": "/Users/other/foo/src",
        "/opt/projects/foo-app": "/Users/you/code/foo",
        "/opt/projects/foobar": "/opt/projects/foobar",
        "/opt/projects/nested/x": "/srv/bar/x",
        "/opt/projects/nested/inner/y": "/Users/you/code/inner/y",
        "/opt/projects/rel": "/opt/projects/rel",
        "/Users/you/code/app": "/Users/you/code/app",
    }
    for given, want in cases.items():
        got = aliased._resolve_alias(given)
        checks.expect(got == want, f"alias {given!r}: want {want!r}, got {got!r}")
    roots_out = aliased.coding_list_roots.fn()
    checks.expect(
        set(roots_out["aliases"]) == {
            "/opt/projects/foo", "/opt/projects/foo-app",
            "/opt/projects/nested", "/opt/projects/nested/inner",
        },
        f"coding_list_roots aliases: {roots_out['aliases']}",
    )

    # coding_start_task translates before the root check. Stop the worker
    # thread from starting; only the routing is under test.
    aliased._start_worker = lambda task_id: None
    out = aliased.coding_start_task.fn("/opt/projects/foo", "run the tests")
    checks.expect(out.get("ok") is True, f"aliased start: {out}")
    checks.expect(out.get("directory") == "/Users/other/foo", f"aliased start directory: {out}")
    out = aliased.coding_start_task.fn("/opt/projects/foobar", "run the tests")
    checks.expect(out.get("needs_access") is True, f"unaliased /opt path should need access: {out}")

    check_tasks(load(base))
    check_tasks_route(load(base))
    check_completion(load(base))

    checks.finish("ok")


if __name__ == "__main__":
    main()
