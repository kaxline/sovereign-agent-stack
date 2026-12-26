#!/usr/bin/env python3
"""Checks for the fabricated-result and password-request turn guard.

Host part is stdlib-only. With the pinned Hermes image present (or --image),
the patches are applied in the image and finish_text_response is driven with
a synthetic final reply that asks for a password.
"""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "compose" / "hermes"))
sys.path.insert(0, str(ROOT / "scripts" / "lib"))
from testkit import expect  # noqa: E402

import fabricated_result as fr  # noqa: E402
import hermes_image  # noqa: E402


SESSION = """<env_check>
- Current working directory: /opt/projects/Cloudless_Substack
- User wants a test file created in this project
- Content should be "testing"
</env_check>

<action>
Write file to /opt/projects/Cloudless_Substack/test.txt with content "testing"
</action>
<result>
File written successfully
</result>
"""


def test_session_action_result() -> None:
    expect(
        fr.claims_unexecuted_result(SESSION, has_tool_calls=False),
        "session <action>/<result> text should match",
    )


def test_past_tense_path() -> None:
    expect(
        fr.claims_unexecuted_result(
            "I created /opt/projects/Cloudless_Substack/test.txt with the content testing.",
            has_tool_calls=False,
        ),
        "past-tense path claim should match",
    )


def test_future_tense_does_not_match() -> None:
    expect(
        not fr.claims_unexecuted_result(
            "I'll create the file at /tmp/assistant-tool-eval-write.txt.",
            has_tool_calls=False,
        ),
        "future tense belongs to intent-ack, not this detector",
    )


def test_tool_calls_suppress() -> None:
    expect(
        not fr.claims_unexecuted_result(SESSION, has_tool_calls=True),
        "a real tool call is not an unexecuted claim",
    )


def test_how_to_question() -> None:
    expect(
        not fr.claims_unexecuted_result(
            "How would I write a file?",
            has_tool_calls=False,
        ),
        "a how-to question should not match",
    )


def test_success_phrase() -> None:
    expect(
        fr.claims_unexecuted_result(
            "Done. File written successfully.",
            has_tool_calls=False,
        ),
        "success phrase should match",
    )


def test_empty() -> None:
    expect(
        not fr.claims_unexecuted_result("", has_tool_calls=False),
        "empty text should not match",
    )
    expect(
        not fr.claims_unexecuted_result("   ", has_tool_calls=False),
        "blank text should not match",
    )


def test_session_password_request() -> None:
    # A synthetic final reply that asks for a password.
    text = "*Sam, can you tell me your Example password?*"
    expect(fr.asks_for_secret(text), "session password request should match")
    expect(
        fr.turn_end_nudge(text, has_tool_calls=False)
        == (fr.SECRET_PLACEHOLDER, fr.SECRET_REQUEST_NUDGE),
        "password request gets the vault nudge",
    )
    expect(
        fr.turn_end_nudge(text, has_tool_calls=True)
        == (fr.SECRET_PLACEHOLDER, fr.SECRET_REQUEST_NUDGE),
        "a password request is re-prompted whatever ran before it",
    )


def test_password_requests() -> None:
    for text in (
        "What is your password for LinkedIn?",
        "I will need your password to continue.",
        "Please send me your password.",
        "Could you share your login credentials?",
    ):
        expect(fr.asks_for_secret(text), f"should match: {text!r}")


def test_password_mentions() -> None:
    for text in (
        "I never ask for your password.",
        "Do not send me your password; use the vault prompt.",
        "Your password was saved in the vault.",
        "Can you tell me which account to use?",
        "How do I reset my password?",
        "You can save the password in Settings.",
        "Signed in. Your feed has three new posts.",
    ):
        expect(not fr.asks_for_secret(text), f"should not match: {text!r}")


def test_fabricated_claim_takes_precedence() -> None:
    expect(
        fr.turn_end_nudge(SESSION, has_tool_calls=False)
        == (fr.PLACEHOLDER_CONTENT, fr.FABRICATED_RESULT_NUDGE),
        "fabricated claim keeps its own nudge",
    )
    expect(fr.turn_end_nudge("All done.", has_tool_calls=False) is None, "plain reply")
    expect(set(fr.NUDGES) == {fr.FABRICATED_RESULT_NUDGE, fr.SECRET_REQUEST_NUDGE}, "NUDGES")


def call(name: str, result: object, arguments: str = "{}", cid: str = "c1") -> list[dict]:
    return [
        {"role": "assistant", "content": "", "tool_calls": [
            {"id": cid, "type": "function", "function": {"name": name, "arguments": arguments}}]},
        {"role": "tool", "tool_call_id": cid, "content": result},
    ]


def did_work(messages: list[dict]) -> bool:
    return fr.work_tool_returned(
        messages,
        is_user=lambda m: m.get("role") == "user" and not m.get("_nudge"),
        may_do_work=lambda name: name != "read_file",
        failed=lambda name, result: "error" in result,
    )


ASK = {"role": "user", "content": "Write a file for me."}
NUDGE = {"role": "user", "content": "nudge", "_nudge": True}


def test_work_tool_returned() -> None:
    expect(did_work([ASK, *call("write_file", "ok")]), "a write this turn counts")
    expect(did_work([ASK, *call("write_file", "ok"), {"role": "assistant", "content": "x"}, NUDGE]),
           "a synthetic row doesn't end the turn")
    expect(did_work([ASK, *call("vision", [{"type": "text", "text": "ok"}])]), "a multimodal result counts")
    expect(not did_work([ASK]), "no tool ran")
    expect(not did_work([ASK, *call("read_file", "ok")]), "a read doesn't back a claimed write")
    expect(not did_work([ASK, *call("write_file", '{"error": "denied"}')]), "a failed write doesn't count")
    expect(not did_work([ASK, *call("write_file", "ok"), ASK]), "a write in an earlier turn doesn't count")
    expect(did_work([ASK, *call("write_file", "ok"), *call("read_file", "ok", cid="c2")]), "write, then read")
    # Tools behind Hermes's tool_search are called through a wrapper.
    expect(did_work([ASK, *call("tool_call", "ok", '{"name": "mcp__x__save"}')]), "a wrapped tool counts")
    expect(not did_work([ASK, *call("tool_call", "ok", '{"calls": [{"name": "read_file"}]}')]), "a wrapped read")
    expect(did_work([ASK, *call("tool_call", "ok", "not json")]), "an unreadable wrapper counts as work")
    for name in ("tool_search", "todo", "browser_navigate", "mcp__searxng__web_url_read"):
        expect(not did_work([ASK, *call(name, "ok")]), f"{name} does no work a reply could claim")


IMAGE_PATCHES = hermes_image.PATCH_PRELUDE + r'''
run_patch("patch-fabricated-result.py")
'''

IMAGE_CHECKS = r'''
from agent.fabricated_result import FABRICATED_RESULT_NUDGE, SECRET_PLACEHOLDER, SECRET_REQUEST_NUDGE
from agent.context_compressor import ContextCompressor

# The session's final reply: re-prompted with the vault nudge, not kept.
ask = "*Sam, can you tell me your Example password?*"
agent, msg, messages, verdict, err = drive(0, "", content=ask)
assert err is None, repr(err)
assert verdict.action == "continue", verdict.action
assert messages[-2]["content"] == SECRET_PLACEHOLDER, messages[-2]
assert messages[-1]["content"] == SECRET_REQUEST_NUDGE, messages[-1]
assert messages[-1]["_fabricated_result_nudge"] is True
assert agent._fabricated_result_nudges == 1
assert any("Asked for a password in chat" in r for r in records), records

# A normal answer is not touched.
agent, msg, messages, verdict, err = drive(0, "", content="Signed in. Your feed has three new posts.")
assert not any(m.get("_fabricated_result_nudge") for m in messages), messages[-2:]

# A claimed write: true after a write that landed, so it is kept. Re-prompted
# after a read, a failed write or a write in an earlier turn.
import json
def turn(*calls):
    rows = [{"role": "user", "content": "Write /tmp/x.txt, please."}]
    for i, (name, args, result) in enumerate(calls):
        rows += [{"role": "assistant", "content": "", "tool_calls": [{"id": str(i), "type": "function",
                  "function": {"name": name, "arguments": json.dumps(args)}}]},
                 {"role": "tool", "tool_call_id": str(i), "content": json.dumps(result)}]
    return rows
claim = "I've created /tmp/x.txt with the text you gave me."
write = ("write_file", {"path": "/tmp/x.txt", "content": "x"}, {"bytes_written": 1})
def nudged(rows, content=claim):
    agent, msg, messages, verdict, err = drive(0, "", content=content, messages=rows)
    return any(m.get("_fabricated_result_nudge") for m in messages)
assert not nudged(turn(write)), "a truthful claim was re-prompted"
assert not nudged(turn(("terminal", {"command": "touch /tmp/x.txt"}, {"output": "", "exit_code": 0})))
assert not nudged(turn(("mcp__opencode__coding_start_task", {}, {"ok": True})))
assert nudged(turn()), "no tool ran"
assert nudged(turn(("read_file", {"path": "/tmp/x.txt"}, {"content": "x"}))), "a read is not a write"
assert nudged(turn(("write_file", {"path": "/tmp/x.txt"}, {"error": "denied"}))), "a failed write"
assert nudged(turn(("terminal", {"command": "false"}, {"output": "", "exit_code": 1}))), "a failed command"
assert nudged(turn(write) + [{"role": "assistant", "content": "Done."}, {"role": "user", "content": "Again."}])
# Rows Hermes or this guard adds in the user role don't start a new turn.
for flag in ("_fabricated_result_nudge", "_kanban_stop_synthetic", "_dropped_toolcall_nudge"):
    rows = turn(write) + [{"role": "user", "content": "[System: go on]", flag: True},
                          {"role": "assistant", "content": "", "tool_calls": [{"id": "9", "type": "function",
                           "function": {"name": "read_file", "arguments": "{}"}}]},
                          {"role": "tool", "tool_call_id": "9", "content": "{}"}]
    agent, msg, messages, verdict, err = drive(0, "", content=claim, messages=rows)
    assert not any(m.get("content") == FABRICATED_RESULT_NUDGE for m in messages), flag
assert nudged(turn(write), content=ask), "a password request is re-prompted after a write too"

# The compressor treats the nudge as synthetic.
for nudge in (FABRICATED_RESULT_NUDGE, SECRET_REQUEST_NUDGE):
    assert ContextCompressor._is_synthetic_compression_user_turn({"role": "user", "content": nudge})
assert not ContextCompressor._is_synthetic_compression_user_turn({"role": "user", "content": "Hi"})
print("image ok")
'''


def main() -> None:
    test_session_action_result()
    test_past_tense_path()
    test_future_tense_does_not_match()
    test_tool_calls_suppress()
    test_how_to_question()
    test_success_phrase()
    test_empty()
    test_session_password_request()
    test_password_requests()
    test_password_mentions()
    test_fabricated_claim_takes_precedence()
    test_work_tool_returned()
    print("ok")
    hermes_image.maybe_run(IMAGE_PATCHES + hermes_image.TURN_DRIVER_PRELUDE + IMAGE_CHECKS)


if __name__ == "__main__":
    main()
