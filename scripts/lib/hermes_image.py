"""Run a Python driver inside the pinned Hermes image for overlay tests.

compose/hermes is mounted at /bootstrap, as in the real container, so a
driver can run the patch scripts and then import the patched Hermes code.
Tests call ``maybe_run`` after their host checks: it skips when Docker or the
image is missing, unless ``--image`` or HERMES_IMAGE_REQUIRED=1 makes that a
failure. scripts/lib/hermes-image.sh is the same gate for shell tests.
"""

from __future__ import annotations

import inspect
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
HERMES_DIR = ROOT / "compose" / "hermes"


def compose_default_tag() -> str:
    """The HERMES_AGENT_IMAGE_TAG default in docker-compose.yml, the one pin.

    Read on call, not at import: drivers import this module inside the image,
    where only scripts/ is mounted.
    """
    text = (ROOT / "docker-compose.yml").read_text()
    m = re.search(r"hermes-agent:\$\{HERMES_AGENT_IMAGE_TAG:-([^}]+)\}", text)
    if not m:
        raise SystemExit("FAIL docker-compose.yml has no hermes-agent:${HERMES_AGENT_IMAGE_TAG:-...} pin")
    return m.group(1)


def overlay_order(path, group=None) -> list[str]:
    """Patch script names in overlays.list order, optionally only one cont-init group.

    PATCH_PRELUDE copies this function's source into image drivers, so it needs no imports.
    """
    names = []
    with open(path) as f:
        for line in f:
            fields = line.split("#", 1)[0].split()
            if len(fields) >= 2 and (group is None or fields[0] == group):
                names.append(fields[1])
    return names


OVERLAY_LIST = HERMES_DIR / "overlays.list"

# Prelude for drivers that apply overlays. Defines:
# - ``run_patch(name, env=None, ok=True)``: runs /bootstrap/<name> (or <name>
#   itself when it is an absolute path) with ``env`` as its environment. It fails
#   the driver on a non-zero exit and returns stdout; with ``ok=False`` it fails
#   the driver on a zero exit and returns stdout and stderr together.
# - ``assert_applies_once(name, env=None)``: runs it twice; the first run must
#   print "patched" and no "not patched", the second "already applied" and no
#   "patched". Returns the first run's stdout.
# - ``run_patches(names)``: runs each of ``names`` once in the container's
#   order (overlays.list) and returns {name: stdout}.
# - ``overlay_order(path, group=None)``.
# scripts/test-run-patch-guard.py fails on tests that run patches any other way.
PATCH_PRELUDE = inspect.getsource(overlay_order) + r'''
import subprocess as _patch_subprocess
import sys as _patch_sys

def run_patch(name, env=None, ok=True):
    path = name if name.startswith("/") else "/bootstrap/" + name
    out = _patch_subprocess.run([_patch_sys.executable, path], capture_output=True, text=True, env=env)
    if ok and out.returncode != 0:
        raise SystemExit(f"FAIL {name}: {out.stdout}{out.stderr}")
    if not ok:
        if out.returncode == 0:
            raise SystemExit(f"FAIL {name} exited 0, expected a refusal: {out.stdout}{out.stderr}")
        return out.stdout + out.stderr
    return out.stdout

def assert_applies_once(name, env=None):
    first = run_patch(name, env)
    if "patched" not in first or "not patched" in first:
        raise SystemExit(f"FAIL {name} first run did not patch: {first}")
    again = run_patch(name, env)
    if "already applied" not in again or "patched" in again:
        raise SystemExit(f"FAIL {name} second run was not a no-op: {again}")
    return first

def run_patches(names):
    order = overlay_order("/bootstrap/overlays.list")
    unknown = [name for name in names if name not in order]
    if unknown:
        raise SystemExit(f"FAIL not in overlays.list: {unknown}")
    return {name: run_patch(name) for name in order if name in names}

'''

# Prelude for drivers that run Hermes against a scripted model: the source of
# scripts/lib/fake_model.py, which defines ``serve_fake_model(port, pick_reply)``
# and ``model_config(port, extra="")``. Read on import, beside this file.
FAKE_MODEL_PRELUDE = (Path(__file__).resolve().parent / "fake_model.py").read_text() + "\n"


# Prelude for drivers that call finish_text_response with a bare AIAgent.
# Put it AFTER the driver runs the patch scripts: it imports the patched modules.
# Defines ``records`` (captured log lines), ``make_agent(holds)`` and
# ``drive(holds, reasoning, content="")`` -> (agent, msg, messages, verdict, err).
TURN_DRIVER_PRELUDE = r'''
import logging
import sys
from types import SimpleNamespace

sys.path.insert(0, "/opt/hermes")
from run_agent import AIAgent
from agent.turn_final_response import finish_text_response

records = []
class Capture(logging.Handler):
    def emit(self, record):
        records.append(record.getMessage())
logging.getLogger().addHandler(Capture())
logging.getLogger().setLevel(logging.INFO)

def make_agent(holds):
    agent = object.__new__(AIAgent)
    defaults = dict(
        _reasoning_markup_holds=holds, _current_streamed_assistant_text="",
        _last_content_with_tools=None, _last_content_tools_all_housekeeping=False,
        _post_tool_empty_retried=False, _thinking_prefill_retries=0,
        _empty_content_retries=0, _mute_post_response=False, _fallback_chain=[],
        _stall_guards=True, valid_tool_names={"browser_exec"}, model="qwen/qwen3.6-35b-a3b",
        provider="custom", api_mode="chat_completions", _intent_ack_continuation="off",
        _session_messages=[], _status_buffer=[], verbose_logging=False, quiet_mode=True,
        reasoning_callback=None, status_callback=None, _fabricated_result_nudges=0,
        _dropped_toolcall_retries=0,
    )
    for k, v in defaults.items():
        setattr(agent, k, v)
    agent._buffer_status = lambda *a, **k: None
    agent._emit_status = lambda *a, **k: None
    return agent

# Hermes v0.22 added required keyword-only arguments to finish_text_response.
import inspect as _inspect
_DRIVE_EXTRA_KWARGS = {}
if "effective_task_id" in _inspect.signature(finish_text_response).parameters:
    _DRIVE_EXTRA_KWARGS["effective_task_id"] = "turn-driver"

def drive(holds, reasoning, content="", messages=None):
    agent = make_agent(holds)
    msg = SimpleNamespace(
        content=content, tool_calls=None, reasoning=reasoning, reasoning_content=reasoning,
        reasoning_details=None, codex_reasoning_items=None, codex_message_items=None,
        reasoning_promotion_veto=False,  # read by v1.1.2
        finish_reason="stop",
    )
    messages = messages or [
        {"role": "user", "content": "Can you log in to example.com for me and read the dashboard?"},
        {"role": "assistant", "content": "", "tool_calls": [{"id": "1", "type": "function",
            "function": {"name": "browser_exec", "arguments": "{}"}}]},
        {"role": "tool", "tool_call_id": "1", "content": "{\"success\": true}"},
    ]
    records.clear()
    verdict = err = None
    try:
        verdict = finish_text_response(
            agent, assistant_message=msg, response=None, finish_reason="stop",
            messages=messages, api_messages=list(messages), conversation_history=[],
            api_call_count=6, user_message=messages[0]["content"], active_system_prompt="",
            final_response=content, _turn_exit_reason=None, _preflight_compression_blocked=False,
            codex_ack_continuations=0, truncated_response_parts=[], length_continue_retries=0,
            _pending_verification_response=None, _pending_verification_response_previewed=False,
            **_DRIVE_EXTRA_KWARGS,
        )
    except Exception as exc:  # later stop gates need more agent; promotion already ran
        err = exc
    return agent, msg, messages, verdict, err

'''


def image_tag() -> str:
    return os.environ.get("HERMES_AGENT_IMAGE_TAG") or compose_default_tag()


def image_available(tag: str) -> bool:
    if not shutil.which("docker"):
        return False
    probe = subprocess.run(
        ["docker", "image", "inspect", f"nousresearch/hermes-agent:{tag}"],
        capture_output=True,
    )
    return probe.returncode == 0


def run_driver(driver: str, stdin: str = "", tag: str = "", mounts=(), image: str = "",
               python: str = "/opt/hermes/.venv/bin/python", docker_args=()) -> None:
    """Run ``driver``; it must print "image ok" on success.

    ``mounts`` adds read-only ``(host_path, container_path)`` bind mounts.
    ``image`` names another image in place of the Hermes one, with ``python``
    as its interpreter. ``docker_args`` go to ``docker run`` before the image
    (for example ``--network none``).
    """
    image = image or f"nousresearch/hermes-agent:{tag or image_tag()}"
    extra = []
    for host, container in mounts:
        extra += ["-v", f"{host}:{container}:ro"]
    cmd = [
        "docker", "run", "--rm", "-i", "--entrypoint", python,
        "-v", f"{HERMES_DIR}:/bootstrap:ro",
        # The hermes service mounts it at /bootstrap/hermes_profiles.py; a file
        # can't be mounted inside the read-only /bootstrap here, so it gets a folder
        # of its own on PYTHONPATH. testkit.py (stdlib only) is there too, so a
        # driver does `from testkit import expect, fail, fn_source, free_port`.
        "-v", f"{ROOT / 'scripts' / 'lib' / 'hermes_profiles.py'}:/stack-lib/hermes_profiles.py:ro",
        "-v", f"{ROOT / 'scripts' / 'lib' / 'testkit.py'}:/stack-lib/testkit.py:ro",
        "-e", "PYTHONPATH=/stack-lib",
        *extra, *docker_args, image, "-c", driver,
    ]
    out = subprocess.run(cmd, input=stdin, capture_output=True, text=True)
    if out.returncode != 0 or "image ok" not in out.stdout:
        print(f"FAIL image checks ({image}):\n{out.stdout}{out.stderr}", file=sys.stderr)
        raise SystemExit(1)
    print(f"image ok ({image})")


def image_gate(argv: list[str] | None = None) -> str | None:
    """The tag to run image checks with, or None to skip them.

    --host-only skips. A missing image skips with a line saying so, unless
    --image is given (run_driver then fails on its own) or
    HERMES_IMAGE_REQUIRED=1 is set, which fails here so a CI job that is meant
    to run image checks cannot pass without them.
    """
    args = sys.argv[1:] if argv is None else argv
    if "--host-only" in args:
        return None
    tag = image_tag()
    if "--image" in args or image_available(tag):
        return tag
    if os.environ.get("HERMES_IMAGE_REQUIRED") == "1":
        print(f"FAIL image checks: nousresearch/hermes-agent:{tag} not present "
              "and HERMES_IMAGE_REQUIRED=1", file=sys.stderr)
        raise SystemExit(1)
    print(f"skip image checks (nousresearch/hermes-agent:{tag} not present)")
    return None


def maybe_run(driver: str, stdin: str = "", argv: list[str] | None = None, mounts=(), docker_args=()) -> None:
    tag = image_gate(argv)
    if tag is not None:
        run_driver(driver, stdin, tag, mounts, docker_args=docker_args)
