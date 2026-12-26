"""
OpenCode MCP bridge for the assistant stack.

Exposes a small set of coding_* tools so Hermes can delegate implement/refactor
work to OpenCode's HTTP API without opening the OpenCode UI.
"""

from __future__ import annotations

import logging
import os
import posixpath
import json
import threading
import time
import uuid
from typing import Any, Dict, List, Optional, Union

import httpx
from fastmcp import FastMCP
from starlette.requests import Request
from starlette.responses import JSONResponse

logging.basicConfig(
    level=logging.INFO,
    format="[%(asctime)s][%(levelname)s] - %(message)s",
)
logger = logging.getLogger("opencode-mcp")

OPENCODE_BASE_URL = os.environ.get("OPENCODE_BASE_URL", "http://opencode:4096").rstrip("/")
# OpenCode 2.x has one fixed username.
OPENCODE_USER = "opencode"
OPENCODE_PASS = os.environ.get("OPENCODE_SERVER_PASSWORD", "")
PRIMARY_ROOT = os.environ.get("OPENCODE_WORKSPACE_HOST", "").rstrip("/")
EXTRA_ROOTS_RAW = os.environ.get("CODING_EXTRA_ROOTS", "")
# Set when an embedding app grants coding roots itself (a UI prompt instead of
# make coding-root-add). Changes only the needs_access hint text.
ROOTS_APP_MANAGED = os.environ.get("CODING_ROOTS_APP_MANAGED", "").strip().lower() in (
    "1", "true", "yes", "on",
)
# Hermes-visible paths that are the same folder as a host path, e.g. a project
# folder bound at /opt/projects/<slug> and at its host path. Format:
# "/opt/projects/foo=/Users/you/code/foo;/opt/projects/bar=/srv/bar".
PATH_ALIASES_RAW = os.environ.get("CODING_PATH_ALIASES", "")
TASK_DEFAULT_TIMEOUT = int(os.environ.get("TASK_DEFAULT_TIMEOUT_SEC", "600"))
POLL_INTERVAL_SEC = float(os.environ.get("TASK_POLL_INTERVAL_SEC", "2.0"))
# Newest messages read per poll; the 2.x API allows up to 200.
MESSAGE_PAGE = 50
# Levels of subagents below the task's session that are checked and whose
# diffs are merged.
SUBAGENT_DEPTH = 3
# How long an idle session must stay idle, with no subagent running, before
# its task counts as done: a finished subagent's result can take a moment to
# wake the parent.
IDLE_SETTLE_SEC = float(os.environ.get("TASK_IDLE_SETTLE_SEC", "5"))
# Longest a task past its time limit is held while OpenCode is being stopped,
# so a session that can't be stopped doesn't block coding_continue_task and
# coding-root.sh --apply for good.
STOP_WAIT_SEC = float(os.environ.get("TASK_STOP_WAIT_SEC", "30"))
STOP_REQUEST_TIMEOUT_SEC = 10.0

mcp = FastMCP(name="OpenCode Coding")

# Finished tasks kept for coding_get_task_result; older ones are dropped.
FINISHED_TASKS_KEPT = 50

# task_id -> task state, in start order
_tasks: Dict[str, Dict[str, Any]] = {}
_tasks_lock = threading.Lock()


def _coding_roots() -> List[str]:
    roots: List[str] = []
    if PRIMARY_ROOT:
        roots.append(PRIMARY_ROOT)
    for part in EXTRA_ROOTS_RAW.split(":"):
        part = part.strip().rstrip("/")
        if part and part not in roots:
            roots.append(part)
    return roots


def _normalize_directory(directory: str) -> str:
    """Resolve ``.``, ``..``, doubled and trailing slashes, lexically.

    The roots are the access gate, so a path is resolved before it is matched
    against them, and the resolved path is the one OpenCode gets. This container
    has no coding roots mounted, so symlinks can't be resolved here; a link
    inside a root is followed in the ``opencode`` container, which sees only the
    roots and its own files.
    """
    if not directory:
        return directory
    resolved = posixpath.normpath(directory)
    # POSIX keeps a leading "//" as its own root; nothing here means that.
    if resolved.startswith("//"):
        resolved = "/" + resolved.lstrip("/")
    return resolved


def _parse_path_aliases(raw: str) -> Dict[str, str]:
    aliases: Dict[str, str] = {}
    for entry in raw.split(";"):
        alias, sep, host = entry.partition("=")
        alias = _normalize_directory(alias.strip())
        host = _normalize_directory(host.strip())
        if not sep or not alias.startswith("/") or not host.startswith("/"):
            if entry.strip():
                logger.warning("ignoring malformed CODING_PATH_ALIASES entry: %r", entry)
            continue
        aliases[alias] = host
    return aliases


_PATH_ALIASES = _parse_path_aliases(PATH_ALIASES_RAW)


def _path_aliases() -> Dict[str, str]:
    return dict(_PATH_ALIASES)


def _resolve_alias(directory: str) -> str:
    """Map a path under an alias (or the alias itself) to its host path."""
    directory = _normalize_directory(directory)
    if not directory:
        return directory
    # Longest alias first so a nested alias wins over its parent.
    for alias, host in sorted(_path_aliases().items(), key=lambda kv: -len(kv[0])):
        if directory == alias:
            return host
        if directory.startswith(alias + "/"):
            return host + directory[len(alias):]
    return directory


def _path_allowed(directory: str) -> bool:
    directory = _normalize_directory(directory)
    if not directory or not directory.startswith("/"):
        return False
    for root in _coding_roots():
        if directory == root or directory.startswith(root + "/"):
            return True
    return False


def _needs_access_payload(directory: str) -> Dict[str, Any]:
    directory = _normalize_directory(directory)
    return {
        "ok": False,
        "needs_access": True,
        "path": directory,
        "roots": _coding_roots(),
        "hint": _needs_access_hint(directory),
    }


def _needs_access_hint(directory: str) -> str:
    if ROOTS_APP_MANAGED:
        return (
            f"The app will ask the user to grant access to {directory}. Stop and "
            f"wait for the user; don't suggest commands."
        )
    return (
        f"Path {directory!r} is outside the coding roots. Ask the user to grant "
        f"access, then have them run: make coding-root-add DIR={directory} "
        f"(or the nearest parent they want to share), recreate hermes, "
        f"hermes-worker, opencode and opencode-mcp (no hermes-worker when the "
        f"terminal backend is local), and retry."
    )


def _client() -> httpx.Client:
    auth = (OPENCODE_USER, OPENCODE_PASS) if OPENCODE_PASS else None
    # Coding jobs often run for minutes; keep connect short, read long.
    read_timeout = float(max(TASK_DEFAULT_TIMEOUT, 120))
    return httpx.Client(
        base_url=OPENCODE_BASE_URL,
        auth=auth,
        timeout=httpx.Timeout(read_timeout, connect=15.0, write=60.0, pool=30.0),
    )


def _data(resp: Any) -> Any:
    """The `data` member of a 2.x `{data: ...}` reply, or None on an error status."""
    if resp.status_code != 200:
        return None
    body = resp.json()
    return body.get("data") if isinstance(body, dict) else None


def _tool_text(tool: Dict[str, Any]) -> str:
    state = tool.get("state")
    if not isinstance(state, dict) or state.get("status") != "completed":
        return ""
    out = [
        str(item["text"])
        for item in state.get("content") or []
        if isinstance(item, dict) and item.get("type") == "text" and item.get("text")
    ]
    return "\n".join(out)


def _extract_text(message: Any) -> str:
    """Text and completed tool output of one 2.x assistant message. Reasoning is left out."""
    if not isinstance(message, dict):
        return ""
    chunks: List[str] = []
    for item in message.get("content") or []:
        if not isinstance(item, dict):
            continue
        if item.get("type") == "text" and item.get("text"):
            chunks.append(str(item["text"]))
        elif item.get("type") == "tool":
            out = _tool_text(item)
            if out:
                chunks.append(f"[{item.get('name') or 'tool'}] {out}")
    return "\n".join(chunks).strip()


def _list_messages(client: httpx.Client, session_id: str, strict: bool = False) -> List[Dict[str, Any]]:
    """The latest messages of a session, newest first.

    A failed read gives [] unless strict, which raises instead: before the
    prompt, an empty list would make the previous turn's idle look new.
    """
    try:
        resp = client.get(
            f"/api/session/{session_id}/message",
            params={"order": "desc", "limit": MESSAGE_PAGE},
        )
        data = _data(resp)
        if strict and not isinstance(data, list):
            raise RuntimeError(f"OpenCode message list answered HTTP {resp.status_code}")
        return [m for m in data if isinstance(m, dict)] if isinstance(data, list) else []
    except Exception as exc:  # noqa: BLE001
        if strict:
            raise
        logger.warning("message list failed: %s", exc)
        return []


def _active_sessions(client: httpx.Client) -> Optional[set]:
    """Ids of the sessions this OpenCode is running, or None when unknown."""
    try:
        data = _data(client.get("/api/session/active"))
        return set(data) if isinstance(data, dict) else None
    except Exception as exc:  # noqa: BLE001
        logger.debug("active session probe failed: %s", exc)
        return None


def _children(client: httpx.Client, session_id: str) -> Optional[List[Dict[str, Any]]]:
    """Child sessions (subagents) of a session, or None when unknown."""
    try:
        data = _data(client.get("/api/session", params={"parentID": session_id}))
        return [s for s in data if isinstance(s, dict)] if isinstance(data, list) else None
    except Exception as exc:  # noqa: BLE001
        logger.debug("child session list failed: %s", exc)
        return None


def _session_running(info: Dict[str, Any], active: set, since: float) -> bool:
    """Whether a child session runs. One created before since (the prompt, in
    OpenCode's milliseconds) counts only while active: an older child that was
    cut off may never get time.idle, and would hold every later task open."""
    if info.get("id") in active:
        return True
    times = info.get("time") if isinstance(info.get("time"), dict) else {}
    if (times.get("created") or 0) < since:
        return False
    busy, idle = times.get("busy"), times.get("idle")
    return bool(busy) and (not idle or idle < busy)


def _subagents_running(
    client: httpx.Client, session_id: str, active: set, since: float, depth: int = 1
) -> Optional[bool]:
    """True while a subagent (or one it started, SUBAGENT_DEPTH levels down)
    still runs, None when unknown."""
    kids = _children(client, session_id)
    if kids is None:
        return None
    for kid in kids:
        if _session_running(kid, active, since):
            return True
        if depth < SUBAGENT_DEPTH and kid.get("id"):
            nested = _subagents_running(client, kid["id"], active, since, depth + 1)
            if nested is not False:
                return nested
    return False


def _running_sessions(client: httpx.Client, session_id: str, since: float) -> Optional[List[str]]:
    """Ids of the session and its subagents that run now, or None when unknown."""
    active = _active_sessions(client)
    if active is None:
        return None
    running = [session_id] if session_id in active else []
    level = [session_id]
    for _ in range(SUBAGENT_DEPTH):
        kids: List[Dict[str, Any]] = []
        for parent in level:
            found = _children(client, parent)
            if found is None:
                return None
            kids += [k for k in found if k.get("id")]
        running += [k["id"] for k in kids if _session_running(k, active, since)]
        level = [k["id"] for k in kids]
    return running


def _stop_session(client: httpx.Client, session_id: str, since: float) -> bool:
    """Interrupt the session and its subagents; True once all of them are idle.

    An interrupt stops one session and none of its subagents, and the result
    of a stopped subagent wakes its parent for another turn. So whatever runs
    is interrupted again until nothing has run for IDLE_SETTLE_SEC. Gives up
    after STOP_WAIT_SEC.
    """
    deadline = time.time() + STOP_WAIT_SEC
    quiet_since: Optional[float] = None
    while True:
        running = _running_sessions(client, session_id, since)
        now = time.time()
        if running == []:
            quiet_since = now if quiet_since is None else quiet_since
            if now - quiet_since >= IDLE_SETTLE_SEC:
                return True
        else:
            quiet_since = None
            for sid in [session_id] if running is None else running:
                try:
                    client.post(f"/api/session/{sid}/interrupt").raise_for_status()
                except Exception as exc:  # noqa: BLE001
                    logger.warning("interrupt failed: %s", exc)
        if now >= deadline:
            return False
        time.sleep(POLL_INTERVAL_SEC)


def _since(messages: List[Dict[str, Any]], before_id: Optional[str]) -> List[Dict[str, Any]]:
    """Messages newer than before_id, newest first (all of them when it is not seen)."""
    out = []
    for message in messages:
        if before_id and message.get("id") == before_id:
            break
        out.append(message)
    return out


def _reply_text(messages: List[Dict[str, Any]]) -> str:
    """Text of the newest assistant message that has any."""
    for message in messages:
        if message.get("type") == "assistant":
            text = _extract_text(message)
            if text:
                return text
    return ""


def _finished_idle(
    client: httpx.Client,
    session_id: str,
    before_id: Optional[str],
    messages: List[Dict[str, Any]],
    since: float = 0,
) -> Optional[Dict[str, Any]]:
    """The idle message that ends the task, or None while work goes on.

    Since OpenCode 2.3 a subagent runs in the background: the parent replies
    "launched", goes idle, and is woken again by the subagent's result. So an
    idle message counts only when it is the newest message, the session is not
    active and no subagent still runs.
    """
    newest = messages[0] if messages else None
    if not newest or newest.get("type") != "idle" or newest.get("id") == before_id:
        return None
    active = _active_sessions(client)
    if active is None or session_id in active:
        return None
    if _subagents_running(client, session_id, active, since) is not False:
        return None
    return newest


def _run_prompt(
    client: httpx.Client,
    session_id: str,
    prompt: str,
    task_id: str,
) -> Dict[str, Any]:
    """Send the prompt and poll until the session is done (see _finished_idle).

    The same idle message has to be seen on two polls in a row and for at
    least IDLE_SETTLE_SEC, which covers a subagent that has just ended but
    whose result has not woken the parent yet. Past the time limit OpenCode is
    stopped before this returns or raises, so the task counts as running until
    then.
    """
    previous = _list_messages(client, session_id, strict=True)
    before_id = previous[0].get("id") if previous else None
    created = (previous[0].get("time") or {}).get("created") if previous else None
    since = float(created) if isinstance(created, (int, float)) else 0.0

    resp = client.post(f"/api/session/{session_id}/prompt", json={"text": prompt})
    resp.raise_for_status()

    deadline = time.time() + TASK_DEFAULT_TIMEOUT
    candidate: Optional[str] = None
    candidate_at = 0.0
    while time.time() < deadline:
        messages = _since(_list_messages(client, session_id), before_id)
        text = _reply_text(messages)
        with _tasks_lock:
            if task_id in _tasks:
                _tasks[task_id]["progress"] = (text or "OpenCode session busy…")[:500]

        idle = _finished_idle(client, session_id, before_id, messages, since)
        if idle is None:
            candidate = None
        elif idle.get("id") == candidate and time.time() - candidate_at >= IDLE_SETTLE_SEC:
            out: Dict[str, Any] = {"text": text, "outcome": idle.get("outcome") or "succeeded"}
            error = idle.get("error")
            if isinstance(error, dict) and error.get("message"):
                out["error"] = str(error["message"])
            return out
        elif idle.get("id") != candidate:
            candidate = idle.get("id")
            candidate_at = time.time()
        time.sleep(POLL_INTERVAL_SEC)

    # Read before stopping: a stopped subagent can wake the parent, whose cut-off
    # turn would then be the newest text.
    text = _reply_text(_since(_list_messages(client, session_id), before_id))
    with _tasks_lock:
        if task_id in _tasks:
            _tasks[task_id]["progress"] = "Time limit reached; stopping OpenCode…"
    usual_timeout = getattr(client, "timeout", None)
    client.timeout = STOP_REQUEST_TIMEOUT_SEC
    stopped = _stop_session(client, session_id, since)
    client.timeout = usual_timeout
    note = "" if stopped else (
        f"OpenCode did not stop within {STOP_WAIT_SEC:g}s and may still be working in this session"
    )
    if not text:
        raise TimeoutError(
            f"OpenCode task timed out after {TASK_DEFAULT_TIMEOUT}s without a final reply"
            + (f". {note}" if note else "")
        )
    out = {"text": text, "outcome": "timed_out"}
    if note:
        out["error"] = note
    return out


def _session_diff(client: httpx.Client, session_id: str) -> Optional[List[Any]]:
    try:
        data = _data(client.get(f"/api/session/{session_id}/diff"))
        return data if isinstance(data, list) else None
    except Exception as exc:  # noqa: BLE001
        logger.warning("diff fetch failed: %s", exc)
        return None


def _get_diff(client: httpx.Client, session_id: str) -> Optional[List[Any]]:
    """The session's file diffs, then those of its subagents.

    OpenCode keeps a subagent's edits in the child session's diff, not the
    parent's, so each child's entries are added with subagent_session_id set.
    Both diffs span the snapshots around the edits, so a parent that edited the
    same file can already list the same patch; that entry is not repeated.
    """
    diff = _session_diff(client, session_id)
    seen = {(d.get("file"), d.get("patch")) for d in diff or [] if isinstance(d, dict)}
    pending = [(session_id, 0)]
    while pending:
        parent, depth = pending.pop(0)
        if depth >= SUBAGENT_DEPTH:
            continue
        for kid in _children(client, parent) or []:
            kid_id = kid.get("id")
            if not kid_id:
                continue
            for entry in _session_diff(client, kid_id) or []:
                key = (entry.get("file"), entry.get("patch")) if isinstance(entry, dict) else None
                if key and key not in seen:
                    seen.add(key)
                    diff = (diff or []) + [{**entry, "subagent_session_id": kid_id}]
            pending.append((kid_id, depth + 1))
    return diff


def _create_session(client: httpx.Client, directory: str, task_id: str) -> str:
    resp = client.post(
        "/api/session",
        json={
            "location": {"directory": directory},
            "metadata": {"title": f"hermes-delegate-{task_id[:8]}"},
        },
    )
    resp.raise_for_status()
    sess = _data(resp)
    session_id = sess.get("id") if isinstance(sess, dict) else None
    if not session_id:
        raise RuntimeError(f"OpenCode session create returned no id: {resp.json()}")
    return session_id


def _worker(task_id: str) -> None:
    with _tasks_lock:
        task = _tasks[task_id]
        task["status"] = "running"
        directory = task["directory"]
        prompt = task["prompt"]
        session_id = task.get("session_id")

    try:
        with _client() as client:
            if not session_id:
                session_id = _create_session(client, directory, task_id)
                with _tasks_lock:
                    _tasks[task_id]["session_id"] = session_id

            result = _run_prompt(client, session_id, prompt, task_id)
            diff = _get_diff(client, session_id)
            with _tasks_lock:
                _tasks[task_id]["status"] = "completed"
                _tasks[task_id]["outcome"] = result["outcome"]
                _tasks[task_id]["result_text"] = result.get("text") or ""
                _tasks[task_id]["diff"] = diff
                _tasks[task_id]["finished_at"] = time.time()
                _tasks[task_id]["progress"] = (result.get("text") or "")[:500]
                if result.get("error"):
                    _tasks[task_id]["error"] = result["error"]
    except Exception as exc:  # noqa: BLE001
        logger.exception("task %s failed", task_id)
        with _tasks_lock:
            _tasks[task_id]["status"] = "failed"
            _tasks[task_id]["error"] = str(exc)
            _tasks[task_id]["finished_at"] = time.time()


def _new_task(
    directory: str,
    prompt: str,
    session_id: Optional[str] = None,
    parent_task_id: Optional[str] = None,
) -> Union[str, Dict[str, Any]]:
    """Register a pending task, drop the oldest finished ones past the cap, return its id.

    With a session_id, the busy check and the insert share one lock section, so two
    callers cannot both start a prompt on one session. A busy session returns an
    error payload instead of an id.
    """
    task_id = str(uuid.uuid4())
    task: Dict[str, Any] = {
        "status": "pending",
        "directory": directory,
        "prompt": prompt.strip(),
        "session_id": session_id,
        "result_text": None,
        "outcome": None,
        "diff": None,
        "error": None,
        "progress": None,
        "started_at": time.time(),
        "finished_at": None,
    }
    if parent_task_id:
        task["parent_task_id"] = parent_task_id
    with _tasks_lock:
        if session_id:
            busy = [
                tid for tid, t in _tasks.items()
                if t.get("session_id") == session_id and t["status"] in ("pending", "running")
            ]
            if busy:
                return {
                    "ok": False,
                    "error": f"task {busy[0]} is still running on this session; wait for it first",
                }
        _tasks[task_id] = task
        finished = [tid for tid, t in _tasks.items() if t["status"] in ("completed", "failed")]
        for tid in finished[: max(0, len(finished) - FINISHED_TASKS_KEPT)]:
            del _tasks[tid]
    return task_id


def _status_view(task_id: str, include_progress: bool) -> Dict[str, Any]:
    """Status payload for a task. The caller holds _tasks_lock."""
    task = _tasks.get(task_id)
    if not task:
        return {"ok": False, "error": f"unknown task_id: {task_id}"}
    out: Dict[str, Any] = {
        "ok": True,
        "task_id": task_id,
        "status": task["status"],
        "directory": task["directory"],
        "session_id": task.get("session_id"),
    }
    if task.get("outcome"):
        out["outcome"] = task["outcome"]
    if task.get("error"):
        out["error"] = task["error"]
    if include_progress and task.get("progress"):
        out["progress"] = task["progress"]
    return out


def _running_tasks() -> List[Dict[str, Any]]:
    """Tasks still pending or running, oldest first: id, status, directory and
    start time (UTC, ISO 8601). No prompt, progress or result text."""
    with _tasks_lock:
        rows = [(tid, dict(t)) for tid, t in _tasks.items() if t["status"] in ("pending", "running")]
    return [
        {
            "task_id": tid,
            "status": t["status"],
            "directory": t["directory"],
            "started_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(t["started_at"])),
        }
        for tid, t in rows
    ]


def _start_worker(task_id: str) -> None:
    thread = threading.Thread(target=_worker, args=(task_id,), daemon=True)
    thread.start()


@mcp.tool()
def coding_list_roots() -> Dict[str, Any]:
    """List absolute filesystem roots where coding tasks are allowed.

    aliases maps Hermes-visible folders (e.g. /opt/projects/<slug>) to the host
    path they share; coding_start_task accepts either form.
    """
    out = {"ok": True, "roots": _coding_roots(), "aliases": _path_aliases()}
    return out


@mcp.tool()
def coding_start_task(directory: str, prompt: str) -> Dict[str, Any]:
    """
    Start a coding task in OpenCode for the given directory.

    directory must be an absolute path under a coding root. Returns a task_id
    to poll with coding_wait_for_task / coding_get_task_status.
    A folder listed in coding_list_roots aliases is translated to its host
    path. If the path is outside coding roots, returns needs_access=true instead.
    """
    directory = _resolve_alias(directory)
    if not prompt or not prompt.strip():
        return {"ok": False, "error": "prompt is required"}
    if not _path_allowed(directory):
        payload = _needs_access_payload(directory)
        return payload

    task_id = _new_task(directory, prompt)
    _start_worker(task_id)
    out = {
        "ok": True,
        "task_id": task_id,
        "directory": directory,
        "status": "pending",
        "hint": "Poll coding_get_task_status or coding_wait_for_task, then coding_get_task_result.",
    }
    return out


@mcp.tool()
def coding_get_task_status(
    task_id: str,
    include_progress: bool = True,
) -> Dict[str, Any]:
    """Return status of a coding task: pending, running, completed, or failed.

    A completed task also has an outcome: succeeded, failed or interrupted as
    OpenCode reports it, or timed_out when the task ran past its time limit
    and was stopped; its work so far is kept. An error on a timed_out task
    means OpenCode could not be stopped and may still be editing files.
    A task that started subagents counts as running until they have finished
    and OpenCode has replied to their results.
    """
    with _tasks_lock:
        return _status_view(task_id, include_progress)


@mcp.tool()
def coding_wait_for_task(
    task_id: str,
    timeout_sec: Optional[int] = None,
    include_progress: bool = True,
) -> Dict[str, Any]:
    """Block until a coding task finishes or timeout_sec elapses."""
    timeout = timeout_sec if timeout_sec is not None else TASK_DEFAULT_TIMEOUT
    deadline = time.time() + max(1, int(timeout))
    while time.time() < deadline:
        with _tasks_lock:
            task = _tasks.get(task_id)
            if not task:
                return {"ok": False, "error": f"unknown task_id: {task_id}"}
            if task["status"] in ("completed", "failed"):
                return _status_view(task_id, include_progress)
        time.sleep(POLL_INTERVAL_SEC)
    return {
        "ok": True,
        "task_id": task_id,
        "status": "running",
        "timed_out": True,
        "hint": "Task still running; call coding_wait_for_task again or coding_get_task_status.",
    }


@mcp.tool()
def coding_get_task_result(task_id: str) -> Dict[str, Any]:
    """Fetch the final assistant summary and session diff for a completed task."""
    with _tasks_lock:
        task = _tasks.get(task_id)
        if not task:
            return {"ok": False, "error": f"unknown task_id: {task_id}"}
        if task["status"] == "failed":
            out = {
                "ok": False,
                "task_id": task_id,
                "status": "failed",
                "error": task.get("error"),
            }
            return out
        if task["status"] != "completed":
            return {
                "ok": False,
                "task_id": task_id,
                "status": task["status"],
                "error": "task not completed yet",
            }
        out = {
            "ok": True,
            "task_id": task_id,
            "status": "completed",
            "directory": task["directory"],
            "session_id": task.get("session_id"),
            "outcome": task.get("outcome"),
            "summary": task.get("result_text") or "",
            "diff": task.get("diff"),
        }
        if task.get("error"):
            out["error"] = task["error"]
        return out


@mcp.tool()
def coding_continue_task(task_id: str, prompt: str) -> Dict[str, Any]:
    """
    Send a follow-up prompt on the same OpenCode session as an earlier task.

    Creates a new task_id that reuses the prior session_id.
    """
    if not prompt or not prompt.strip():
        return {"ok": False, "error": "prompt is required"}
    with _tasks_lock:
        parent = _tasks.get(task_id)
        if not parent:
            return {"ok": False, "error": f"unknown task_id: {task_id}"}
        session_id = parent.get("session_id")
        directory = parent["directory"]
        if not session_id:
            return {
                "ok": False,
                "error": "parent task has no session_id yet; wait for it to start",
            }

    new_id = _new_task(directory, prompt, session_id=session_id, parent_task_id=task_id)
    if isinstance(new_id, dict):
        return new_id
    _start_worker(new_id)
    return {
        "ok": True,
        "task_id": new_id,
        "parent_task_id": task_id,
        "session_id": session_id,
        "directory": directory,
        "status": "pending",
    }


# Health endpoint for compose healthcheck (FastMCP ASGI mount)
@mcp.custom_route("/health", methods=["GET"])
async def health(_request: Request) -> JSONResponse:
    return JSONResponse(
        {
            "ok": True,
            "service": "opencode-mcp",
            "opencode_base_url": OPENCODE_BASE_URL,
            "roots": _coding_roots(),
        }
    )


# Running tasks for scripts/coding-root.sh --apply, which recreates this
# service (and loses the task table) only when nothing is running. Like
# /health, the port is reachable only on the compose network.
@mcp.custom_route("/tasks", methods=["GET"])
async def tasks(_request: Request) -> JSONResponse:
    return JSONResponse({"ok": True, "tasks": _running_tasks()})


if __name__ == "__main__":
    host = os.environ.get("MCP_HOST", "0.0.0.0")
    port = int(os.environ.get("MCP_PORT", "8000"))
    transport = os.environ.get("MCP_TRANSPORT", "sse")
    logger.info(
        "Starting opencode-mcp on %s:%s transport=%s roots=%s",
        host,
        port,
        transport,
        _coding_roots(),
    )
    # fastmcp 4.x: run the SSE server
    mcp.run(transport=transport, host=host, port=port)
