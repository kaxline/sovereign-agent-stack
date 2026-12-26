#!/usr/bin/env python3
"""Checks for opencode-mcp: root handling (needs_access hint, path aliases),
task bookkeeping (status, wait, continue, eviction of finished tasks) and
task completion (_run_prompt against a scripted fake OpenCode 2.x: when a turn
counts as finished, background subagents, failed turns and the timeout paths).

Stdlib only. fastmcp, httpx and starlette are stubbed so server.py imports
without the container's dependencies; no tool talks to OpenCode here. The
fastmcp stub matches 4.x (requirements.txt), where @mcp.tool() returns the
function itself, so tests call the tools directly.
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
    class FastMCP:
        def __init__(self, *args, **kwargs):
            pass

        def tool(self, *args, **kwargs):
            return lambda fn: fn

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
        box["out"] = mod.coding_wait_for_task(task_id, timeout_sec=timeout_sec)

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

    out = mod.coding_start_task("/Users/you/code/app", "  fix it  ")
    first = out["task_id"]
    checks.expect(started == [first], f"start should launch one worker: {started}")
    status = mod.coding_get_task_status(first)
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
        checks.expect(out == mod.coding_get_task_status(first), "wait and status should agree")
    # A hung wait keeps the lock, and every check below would block on it.
    if not checks.expect(mod._tasks_lock.acquire(timeout=1), "task lock left held after wait"):
        return
    mod._tasks_lock.release()

    # A follow-up waits until nothing runs on the session.
    with mod._tasks_lock:
        mod._tasks[first]["status"] = "running"
    out = mod.coding_continue_task(first, "too soon")
    checks.expect(out.get("ok") is False and "still running" in out.get("error", ""),
                  f"continue while running: {out}")
    with mod._tasks_lock:
        mod._tasks[first]["status"] = "completed"

    out = mod.coding_continue_task(first, "and the docs")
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
    # Two continues racing on one session: exactly one starts a task.
    finish(child)
    started.clear()
    barrier = threading.Barrier(2)
    results: list = []
    real_new_task = mod._new_task

    def meeting_new_task(*args, **kwargs):
        # Hold both callers here, between any busy check made before registering
        # and the registration itself, so a check outside the lock would let both pass.
        try:
            barrier.wait(0.5)
        except threading.BrokenBarrierError:
            pass
        return real_new_task(*args, **kwargs)

    mod._new_task = meeting_new_task

    def race() -> None:
        results.append(mod.coding_continue_task(first, "race"))

    threads = [threading.Thread(target=race) for _ in range(2)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(5)
    mod._new_task = real_new_task
    oks = [r for r in results if r.get("ok")]
    checks.expect(len(results) == 2 and len(oks) == 1 and len(started) == 1,
                  f"concurrent continues: {results}, workers {started}")
    racer = oks[0]["task_id"] if oks else None
    if racer:
        finish(racer)
    finish(child, "failed", "boom")
    out = wait_in_thread(mod, child, timeout_sec=5, limit=3)
    checks.expect(bool(out) and out.get("status") == "failed" and out.get("error") == "boom",
                  f"failed wait: {out}")
    out = mod.coding_get_task_status("nope")
    checks.expect(out == {"ok": False, "error": "unknown task_id: nope"}, f"unknown status: {out}")

    # Finished tasks are evicted oldest-first past the cap; running ones stay.
    keep = getattr(mod, "FINISHED_TASKS_KEPT", None)
    checks.expect(isinstance(keep, int) and keep > 0, "FINISHED_TASKS_KEPT should be a positive int")
    if isinstance(keep, int) and keep > 0:
        running = mod.coding_start_task("/Users/you/code/app", "long job")["task_id"]
        for _ in range(keep + 5):
            finish(mod.coding_start_task("/Users/you/code/app", "short job")["task_id"])
        mod.coding_start_task("/Users/you/code/app", "one more")
        finished = [t for t in mod._tasks.values() if t["status"] in ("completed", "failed")]
        checks.expect(len(finished) <= keep, f"{len(finished)} finished tasks kept, cap {keep}")
        checks.expect(running in mod._tasks, "a running task was evicted")
        checks.expect(first not in mod._tasks, "the oldest finished task should be evicted")


def check_tasks_route(mod) -> None:
    """GET /tasks lists pending and running tasks only, without prompt or progress."""
    mod._start_worker = lambda task_id: None
    out = asyncio.run(mod.tasks(None))
    checks.expect(out == {"ok": True, "tasks": []}, f"/tasks with no tasks: {out}")
    pending = mod.coding_start_task("/Users/you/code/app", "secret prompt")["task_id"]
    running = mod.coding_start_task("/srv/bar", "another")["task_id"]
    done = mod.coding_start_task("/srv/bar", "finished")["task_id"]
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


def frame(messages, active=(), children=None):
    """One poll's view of OpenCode: messages newest first, the active session
    ids, and child sessions by parent id (an Exception makes that call fail)."""
    return {"messages": messages, "active": active, "children": children or {}}


class FakeOpenCode:
    """A stand-in for the httpx client, speaking the OpenCode 2.x /api shapes.

    Each GET of the message list moves to the next of *frames* (the first is
    the session before the prompt), then stays on the last one. The active map
    and child lists answer from the frame the last message list came from.

    Interrupting a session takes it out of that frame, and as in 2.5.1 the
    result of a stopped subagent wakes its parent, which has to be stopped
    again. With interrupt_code set, interrupts fail and stop nothing.
    """

    def __init__(self, frames, prompt_code=200, interrupt_code=200):
        self.frames = list(frames)
        self.prompt_code = prompt_code
        self.interrupt_code = interrupt_code
        self.calls: list[tuple] = []
        self.listed = 0
        self.current = self.frames[0]

    @staticmethod
    def _answer(value, wrap):
        if isinstance(value, Exception):
            raise value
        if isinstance(value, FakeResponse):
            return value
        return FakeResponse(200, {"data": wrap(value)})

    def get(self, path, params=None):
        self.calls.append(("GET", path, params))
        if path == "/api/session/active":
            return self._answer(self.current["active"],
                                lambda ids: {i: {"type": "running"} for i in ids})
        if path == "/api/session":
            kids = self.current["children"].get(params["parentID"], [])
            return self._answer(kids, list)
        if path.endswith("/message"):
            self.current = self.frames[min(self.listed, len(self.frames) - 1)]
            self.listed += 1
            if isinstance(self.current["messages"], (Exception, FakeResponse)):
                return self._answer(self.current["messages"], list)
            return FakeResponse(200, {"data": self.current["messages"], "cursor": {}})
        if path.endswith("/diff"):
            sid = path.split("/")[3]
            # Every session also lists shared.py with the same patch, as OpenCode
            # does when parent and subagent edit one file.
            return FakeResponse(200, {"data": [
                {"file": f"{sid}.py", "patch": "+x", "additions": 1, "deletions": 0, "status": "modified"},
                {"file": "shared.py", "patch": "+y", "additions": 1, "deletions": 0, "status": "modified"},
            ]})
        return FakeResponse(404, {"_tag": "NotFound"})

    def post(self, path, params=None, json=None):
        self.calls.append(("POST", path, params, json))
        if path == "/api/session":
            return FakeResponse(200, {"data": {"id": "ses_new", "location": json["location"]}})
        if path.endswith("/interrupt"):
            if self.interrupt_code != 200:
                return FakeResponse(self.interrupt_code)
            sid = path.split("/")[3]
            stopped = sid in self.current["active"]
            active, children = set(self.current["active"]) - {sid}, {}
            for parent, kids in self.current["children"].items():
                children[parent] = [child(k["id"], False) if k["id"] == sid else k for k in kids]
                if stopped and sid in [k["id"] for k in kids]:
                    active.add(parent)
            self.current = dict(self.current, active=active, children=children)
            self.frames = self.frames[:self.listed] + [self.current]
            return FakeResponse(200, {"interrupted": stopped})
        return FakeResponse(self.prompt_code, {"data": {"id": "msg_u", "type": "user"}})

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


def user(mid="u1", text="do it"):
    return {"id": mid, "type": "user", "text": text, "time": {"created": 100}}


def assistant(mid, text="", finish=None, tools=()):
    content = [{"type": "reasoning", "text": "thinking"}]
    if text:
        content.append({"type": "text", "text": text})
    content.extend(tools)
    out = {"id": mid, "type": "assistant", "agent": "build", "model": {"id": "m"},
           "content": content, "time": {"created": 1}}
    if finish:
        out["finish"] = finish
    return out


def idle(mid, outcome="succeeded", error=None, created=100):
    out = {"id": mid, "type": "idle", "outcome": outcome, "time": {"created": created}}
    if error:
        out["error"] = {"type": "ProviderError", "message": error}
    return out


def child(cid, running, created=200):
    times = {"created": created, "updated": created, "busy": created + 1}
    if not running:
        times["idle"] = created + 2
    return {"id": cid, "parentID": "ses", "time": times, "location": {"directory": "/x"}}


def run_prompt(mod, fake, task_id="t1"):
    with mod._tasks_lock:
        mod._tasks[task_id] = {"status": "running", "progress": ""}
    try:
        return mod._run_prompt(fake, "ses", "do it", task_id)
    finally:
        with mod._tasks_lock:
            mod._tasks.pop(task_id, None)


def check_completion(mod) -> None:
    mod.POLL_INTERVAL_SEC = 0
    mod.IDLE_SETTLE_SEC = 0
    mod.TASK_DEFAULT_TIMEOUT = 5
    old = [idle("i0", created=150), assistant("a0", "old reply", "stop"), user("u0")]

    # _extract_text: text items and completed tool output; no reasoning.
    tools = [
        {"type": "tool", "id": "c1", "name": "bash", "time": {"created": 1},
         "state": {"status": "completed", "input": {}, "content": [{"type": "text", "text": "ok"},
                                                                    {"type": "file", "uri": "x"}]}},
        {"type": "tool", "id": "c2", "name": "bash", "time": {"created": 1},
         "state": {"status": "running", "input": {}}},
        {"type": "tool", "id": "c3", "time": {"created": 1},
         "state": {"status": "completed", "input": {}, "content": [{"type": "text", "text": "anon"}]}},
        "junk",
    ]
    got = mod._extract_text(assistant("a", "plan", tools=tools))
    checks.expect(got == "plan\n[bash] ok\n[tool] anon", f"_extract_text: {got!r}")
    checks.expect(mod._extract_text(None) == "" and mod._extract_text(user()) == "",
                  "_extract_text on None and a user message")

    # A tool-call turn, then the stop turn and idle: the stop turn's text, after
    # the idle message is seen twice.
    fake = FakeOpenCode([
        frame(old),
        frame([assistant("a1", "editing", "tool-calls"), user()] + old, active={"ses"}),
        frame([idle("i1"), assistant("a2", "all done", "stop"),
               assistant("a1", "editing", "tool-calls"), user()] + old),
    ])
    out = run_prompt(mod, fake)
    checks.expect(out == {"text": "all done", "outcome": "succeeded"}, f"tool-calls then idle: {out}")
    checks.expect(fake.listed == 4, f"tool-calls then idle listed messages {fake.listed} times")
    post = [c for c in fake.calls if c[0] == "POST"]
    checks.expect(post == [("POST", "/api/session/ses/prompt", None, {"text": "do it"})],
                  f"prompt request: {post}")
    listing = [c for c in fake.calls if c[1].endswith("/message")]
    checks.expect(all(c[2] == {"order": "desc", "limit": mod.MESSAGE_PAGE} for c in listing),
                  f"message list params: {listing[:1]}")

    # The idle message from before the prompt is not the answer.
    fake = FakeOpenCode([frame(old), frame(old), frame([user()] + old, active={"ses"}),
                         frame([idle("i1"), assistant("a1", "new reply", "stop"), user()] + old)])
    out = run_prompt(mod, fake)
    checks.expect(out["text"] == "new reply" and fake.listed == 5, f"stale idle: {out}, {fake.listed}")

    # A background subagent: the parent says "launched" and goes idle while the
    # child runs, then the child's result wakes it. Only the second idle ends it.
    launched = [idle("i1"), assistant("a1", "launched", "stop"), user()] + old
    woken = [assistant("a2", "", None), {"id": "s1", "type": "synthetic", "text": "<background-result>",
                                          "time": {"created": 1}}] + launched
    fake = FakeOpenCode([
        frame(old),
        frame(launched, active={"ses_kid"}, children={"ses": [child("ses_kid", True)]}),
        frame(launched, children={"ses": [child("ses_kid", True)]}),
        frame(launched, children={"ses": [child("ses_kid", False)]}),
        frame(woken, active={"ses"}, children={"ses": [child("ses_kid", False)]}),
        frame([idle("i2"), assistant("a3", "subagent wrote b.txt", "stop")] + woken,
              children={"ses": [child("ses_kid", False)]}),
    ])
    out = run_prompt(mod, fake)
    checks.expect(out == {"text": "subagent wrote b.txt", "outcome": "succeeded"},
                  f"background subagent: {out}")
    checks.expect(fake.listed == 7, f"background subagent listed messages {fake.listed} times")

    # A grandchild still running keeps the task open, like a child does.
    done = [idle("i1"), assistant("a1", "done", "stop"), user()] + old
    fake = FakeOpenCode([
        frame(old),
        frame(done, children={"ses": [child("ses_kid", False)], "ses_kid": [child("ses_gk", True)]}),
        frame(done, children={"ses": [child("ses_kid", False)], "ses_kid": [child("ses_gk", True)]}),
        frame(done, children={"ses": [child("ses_kid", False)], "ses_kid": [child("ses_gk", False)]}),
    ])
    out = run_prompt(mod, fake)
    checks.expect(out["text"] == "done" and fake.listed == 5, f"grandchild: {out}, {fake.listed}")

    # When the active map or the child list cannot be read, the task is not done.
    for broken in ({"active": RuntimeError("down")}, {"active": FakeResponse(500)},
                   {"children": {"ses": RuntimeError("down")}}):
        bad = dict(frame(done), **broken)
        fake = FakeOpenCode([frame(old), bad, bad, frame(done), frame(done)])
        out = run_prompt(mod, fake)
        checks.expect(out["text"] == "done" and fake.listed == 5,
                      f"unknown state {sorted(broken)}: {out}, {fake.listed}")

    # A subagent started before this prompt that never got time.idle (cut off
    # by a restart) does not hold the task open; one that is active does.
    stuck = {"ses": [child("ses_old", True, created=10)]}
    fake = FakeOpenCode([frame(old, children=stuck), frame(done, children=stuck)])
    out = run_prompt(mod, fake)
    checks.expect(out["text"] == "done" and fake.listed == 3, f"stuck old child: {out}, {fake.listed}")
    fake = FakeOpenCode([frame(old), frame(done, active={"ses_old"}, children=stuck),
                         frame(done, children=stuck)])
    out = run_prompt(mod, fake)
    checks.expect(fake.listed == 4, f"active old child should hold the task: {fake.listed}")

    # Subagents are followed SUBAGENT_DEPTH levels down and no further.
    chain = {"ses": [child("k1", False)], "k1": [child("k2", False)], "k2": [child("k3", False)],
             "k3": [child("k4", True)]}
    fake = FakeOpenCode([frame(old), frame(done, children=chain)])
    out = run_prompt(mod, fake)
    asked = [c[2]["parentID"] for c in fake.calls if c[1] == "/api/session"]
    checks.expect(out["text"] == "done" and "k3" not in asked, f"depth: {out}, asked {asked}")
    chain["k2"] = [child("k3", True)]
    fake = FakeOpenCode([frame(old), frame(done, children=chain), frame(done, children={"ses": []})])
    out = run_prompt(mod, fake)
    checks.expect(fake.listed == 4, f"a running third-level subagent should hold the task: {fake.listed}")

    # The idle must also hold for IDLE_SETTLE_SEC, not just two polls.
    mod.IDLE_SETTLE_SEC = 0.2
    fake = FakeOpenCode([frame(old), frame(done)])
    started = time.time()
    run_prompt(mod, fake)
    checks.expect(time.time() - started >= 0.2 and fake.listed > 3,
                  f"settle window: {time.time() - started:.2f}s, {fake.listed} listings")
    mod.IDLE_SETTLE_SEC = 0

    # A failed read before the prompt fails the task instead of letting the
    # previous turn's idle pass for the answer.
    for broken in (FakeResponse(500), RuntimeError("down")):
        fake = FakeOpenCode([frame(broken), frame(old)])
        try:
            out = run_prompt(mod, fake)
            checks.fail(f"failed first listing ({broken!r}) returned {out}")
        except Exception:  # noqa: BLE001
            pass
        checks.expect(not [c for c in fake.calls if c[0] == "POST"],
                      f"prompt sent after a failed first listing: {fake.calls}")

    # A failed turn: completed, with the outcome and OpenCode's error.
    failed = [idle("i1", "failed", "model unavailable"), user()] + old
    out = run_prompt(mod, FakeOpenCode([frame(old), frame(failed)]))
    checks.expect(out == {"text": "", "outcome": "failed", "error": "model unavailable"},
                  f"failed outcome: {out}")

    # A prompt the server refuses raises, so the task fails.
    try:
        out = run_prompt(mod, FakeOpenCode([frame(old)], prompt_code=404))
        checks.fail(f"refused prompt returned {out}")
    except RuntimeError as exc:
        checks.expect("404" in str(exc), f"refused prompt: {exc}")

    # Progress while busy, in a session with no assistant text yet.
    seen: list[str] = []
    orig_list = mod._list_messages

    def spy(client, session_id, strict=False):
        with mod._tasks_lock:
            if "t1" in mod._tasks:
                seen.append(mod._tasks["t1"]["progress"])
        return orig_list(client, session_id, strict)
    mod._list_messages = spy
    try:
        run_prompt(mod, FakeOpenCode([frame(old), frame([user()] + old, active={"ses"}),
                                      frame([idle("i1"), assistant("a1", "x", "stop"), user()] + old)]))
    finally:
        mod._list_messages = orig_list
    checks.expect("OpenCode session busy…" in seen, f"busy progress: {seen}")

    # Timeout: the latest assistant text since the prompt, else TimeoutError.
    # Either way OpenCode is stopped first, with its subagents, and stopped
    # again when a stopped subagent's result wakes the parent.
    mod.TASK_DEFAULT_TIMEOUT = 0.05
    mod.IDLE_SETTLE_SEC = 0.02
    mod.STOP_WAIT_SEC = 2
    busy = {"active": {"ses", "ses_kid", "ses_gk"},
            "children": {"ses": [child("ses_kid", True)], "ses_kid": [child("ses_gk", True)]}}
    fake = FakeOpenCode([frame(old), frame([assistant("a1", "partial work"), user()] + old, **busy)])
    out = run_prompt(mod, fake)
    checks.expect(out == {"text": "partial work", "outcome": "timed_out"}, f"timeout with text: {out}")
    checks.expect(fake.current["active"] == set(), f"still running after the timeout: {fake.current['active']}")
    fake = FakeOpenCode([frame(old), frame([user()] + old, **busy)])
    try:
        out = run_prompt(mod, fake)
        checks.fail(f"timeout with no reply returned {out}")
    except TimeoutError as exc:
        checks.expect("timed out" in str(exc) and "still be working" not in str(exc), f"timeout message: {exc}")
    checks.expect(fake.current["active"] == set(), f"no reply, still running: {fake.current['active']}")

    # A session that can't be stopped, or whose state can't be read, holds the
    # task for STOP_WAIT_SEC at most, and the result says so.
    mod.STOP_WAIT_SEC = 0.2
    for name, kwargs, state in (("interrupt refused", {"interrupt_code": 500}, busy),
                                ("state unreadable", {}, {"active": RuntimeError("down")}),
                                ("subagents unreadable", {}, {"children": {"ses": RuntimeError("down")}})):
        fake = FakeOpenCode([frame(old), frame([assistant("a1", "partial"), user()] + old, **state)], **kwargs)
        started = time.time()
        out = run_prompt(mod, fake)
        took = time.time() - started
        checks.expect(out["outcome"] == "timed_out" and "still be working" in out.get("error", "")
                      and 0.2 <= took < 1.5, f"{name}: {took:.2f}s {out}")
    mod.IDLE_SETTLE_SEC = 0
    mod.TASK_DEFAULT_TIMEOUT = 5


def check_worker(mod) -> None:
    """_worker creates a 2.x session in the task's directory and records the outcome and diff."""
    mod.POLL_INTERVAL_SEC = 0
    mod.IDLE_SETTLE_SEC = 0
    mod._start_worker = lambda task_id: None
    fake = FakeOpenCode([frame([]), frame([idle("i1"), assistant("a1", "fixed", "stop"), user()])])
    mod._client = lambda: fake
    task_id = mod.coding_start_task("/Users/you/code/app", "fix it")["task_id"]
    mod._worker(task_id)
    create = [c for c in fake.calls if c[:2] == ("POST", "/api/session")]
    checks.expect(len(create) == 1 and create[0][3]["location"] == {"directory": "/Users/you/code/app"},
                  f"session create: {create}")
    status = mod.coding_get_task_status(task_id)
    checks.expect(status.get("status") == "completed" and status.get("outcome") == "succeeded"
                  and status.get("session_id") == "ses_new", f"worker status: {status}")
    result = mod.coding_get_task_result(task_id)
    checks.expect(result.get("summary") == "fixed" and result.get("outcome") == "succeeded"
                  and isinstance(result.get("diff"), list) and result["diff"][0]["file"] == "ses_new.py",
                  f"worker result: {result}")
    checks.expect(("GET", "/api/session/ses_new/diff", None) in fake.calls, "diff should be fetched")

    # A subagent's edits are in its own session's diff: added after the parent's.
    fake = FakeOpenCode([frame([]), frame([idle("i1"), assistant("a1", "done", "stop"), user()],
                                          children={"ses_new": [child("ses_kid", False)],
                                                    "ses_kid": [child("ses_gk", False)]})])
    mod._client = lambda: fake
    task_id = mod.coding_start_task("/Users/you/code/app", "fix it")["task_id"]
    mod._worker(task_id)
    diff = mod.coding_get_task_result(task_id).get("diff") or []
    got = [(d.get("file"), d.get("subagent_session_id")) for d in diff]
    checks.expect(got == [("ses_new.py", None), ("shared.py", None),
                          ("ses_kid.py", "ses_kid"), ("ses_gk.py", "ses_gk")],
                  f"subagent diffs: {got}")

    # Past its time limit a task stays listed, and its session refuses a
    # second prompt, until OpenCode has been stopped.
    mod.TASK_DEFAULT_TIMEOUT = 0.05
    mod.STOP_WAIT_SEC = 2
    fake = FakeOpenCode([frame([]), frame([assistant("a1", "partial"), user()], active={"ses_new"})])
    mod._client = lambda: fake
    task_id = mod.coding_start_task("/Users/you/code/app", "fix it")["task_id"]
    during: list = []
    post = fake.post

    def spy_post(path, params=None, json=None):
        if path.endswith("/interrupt"):
            during.append(([t["task_id"] for t in asyncio.run(mod.tasks(None))["tasks"]],
                           mod.coding_continue_task(task_id, "more").get("ok")))
        return post(path, params, json)
    fake.post = spy_post
    mod._worker(task_id)
    checks.expect(during and all(d == ([task_id], False) for d in during), f"while stopping: {during}")
    checks.expect(asyncio.run(mod.tasks(None))["tasks"] == [] and fake.current["active"] == set(),
                  f"after stopping: {asyncio.run(mod.tasks(None))} {fake.current['active']}")
    result = mod.coding_get_task_result(task_id)
    checks.expect(result.get("outcome") == "timed_out" and result.get("summary") == "partial"
                  and "error" not in result, f"timed-out result: {result}")
    mod.TASK_DEFAULT_TIMEOUT = 5

    # A failed turn still completes, with outcome and error in the result.
    fake = FakeOpenCode([frame([]), frame([idle("i1", "failed", "no model"), user()])])
    mod._client = lambda: fake
    task_id = mod.coding_start_task("/Users/you/code/app", "fix it")["task_id"]
    mod._worker(task_id)
    result = mod.coding_get_task_result(task_id)
    checks.expect(result.get("ok") is True and result.get("outcome") == "failed"
                  and result.get("error") == "no model", f"failed turn result: {result}")


def main() -> int:
    install_stubs()
    base = {
        "OPENCODE_WORKSPACE_HOST": "/Users/you/code",
        "CODING_EXTRA_ROOTS": ":/srv/bar:/Users/other/foo",
    }

    # Default (developer stack): hint names the make target.
    dev = load(base)
    out = dev.coding_start_task("/Users/you/elsewhere", "run the tests")
    checks.expect(out.get("needs_access") is True, f"dev: expected needs_access, got {out}")
    hint = out.get("hint", "")
    checks.expect("make coding-root-add DIR=/Users/you/elsewhere" in hint, f"dev hint: {hint}")
    checks.expect("hermes-worker" in hint, f"dev hint should name hermes-worker: {hint}")
    # HERMES_WRITE_SAFE_ROOT is on hermes, so the new root needs it recreated too.
    checks.expect("recreate hermes," in hint, f"dev hint should name hermes: {hint}")
    checks.expect(dev.coding_list_roots()["aliases"] == {}, "dev: aliases should be empty")

    # App-managed: no commands, path named.
    for value in ("1", "true"):
        managed = load({**base, "CODING_ROOTS_APP_MANAGED": value})
        out = managed.coding_start_task("/Users/you/elsewhere", "run the tests")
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
    roots_out = aliased.coding_list_roots()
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
    out = aliased.coding_start_task("/opt/projects/foo", "run the tests")
    checks.expect(out.get("ok") is True, f"aliased start: {out}")
    checks.expect(out.get("directory") == "/Users/other/foo", f"aliased start directory: {out}")
    out = aliased.coding_start_task("/opt/projects/foobar", "run the tests")
    checks.expect(out.get("needs_access") is True, f"unaliased /opt path should need access: {out}")

    # `.`, `..` and doubled slashes are resolved before the root check, and the
    # resolved path is what OpenCode gets. Roots: /Users/you/code, /srv/bar,
    # /Users/other/foo.
    refused = {
        "/Users/you/code/../../../etc": "/etc",
        "/Users/you/code/..": "/Users/you",
        "/Users/you/code/../elsewhere": "/Users/you/elsewhere",
        "/Users/you/code/a/../../code-other": "/Users/you/code-other",
        # Through an alias: the alias must not carry `..` past its host root.
        "/opt/projects/foo/../../../etc": "/etc",
        "/opt/projects/foo/../../etc": "/opt/etc",
    }
    for given, path in refused.items():
        out = aliased.coding_start_task(given, "run the tests")
        checks.expect(out.get("needs_access") is True and out.get("path") == path,
                      f"{given!r} should need access as {path!r}: {out}")
    allowed = {
        "/Users/you/code/./a//b/": "/Users/you/code/a/b",
        "//Users/you/code/a": "/Users/you/code/a",
        "/Users/you/code/a/../b": "/Users/you/code/b",
        # A sibling root reached through `..` is still a root.
        "/srv/bar/../../Users/other/foo/x": "/Users/other/foo/x",
        "/opt/projects/foo/src/..": "/Users/other/foo",
    }
    for given, directory in allowed.items():
        out = aliased.coding_start_task(given, "run the tests")
        checks.expect(out.get("ok") is True and out.get("directory") == directory,
                      f"{given!r} should start in {directory!r}: {out}")
    with aliased._tasks_lock:
        sent = {t["directory"] for t in aliased._tasks.values()}
    checks.expect(not any(".." in d or "//" in d or "/./" in d for d in sent),
                  f"tasks hold only resolved directories: {sorted(sent)}")

    check_tasks(load(base))
    check_tasks_route(load(base))
    check_completion(load(base))
    check_worker(load(base))

    checks.finish("ok")


if __name__ == "__main__":
    main()
