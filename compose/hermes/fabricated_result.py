"""Detect turn-ending assistant text that must not stand as the answer.

Compatibility overlay for this stack. Some models close the loop in prose
(``<action>`` / ``<result>``, "file written successfully") and stop. Others
give up on a login and ask the user for their password in chat. The
conversation loop uses this to re-prompt instead of persisting the reply.

This module imports only the stdlib at the top, so host tests can import it
without Hermes; did_work_this_turn imports Hermes when it runs.
"""

from __future__ import annotations

import json
import re
from typing import Any, Callable, List, Optional, Tuple

PLACEHOLDER_CONTENT = "No tool was called."

FABRICATED_RESULT_NUDGE = (
    "No tool was called. Your previous message was not executed and no file "
    "was written. Call the tool now. Do not claim a result until a tool returns one."
)

SECRET_PLACEHOLDER = "Asked for a password in chat."

SECRET_REQUEST_NUDGE = (
    "Do not ask the user for a password; they must never type one in chat. "
    "Use the browser_vault tool: action list for a saved login, action fill "
    "with its handle on the site's sign-in form, or action save_login on that "
    "form when none is saved. If the vault cannot be used, say what failed and stop."
)

# The nudge before Hermes v0.22 folded the browser_vault_* tools into one browser_vault.
# Histories saved then still hold it, and compaction must keep treating it as synthetic.
LEGACY_SECRET_REQUEST_NUDGE = (
    "Do not ask the user for a password; they must never type one in chat. "
    "Use the vault: browser_vault_list for a saved login, browser_vault_fill "
    "with its handle on the site's sign-in form, or browser_vault_save_login "
    "on that form when none is saved. If the vault cannot be used, say what "
    "failed and stop."
)

# Every nudge this module can add, for callers that filter them out.
NUDGES = (FABRICATED_RESULT_NUDGE, SECRET_REQUEST_NUDGE)

_SECRET_WORD = r"(?:password|passphrase|passcode|login credentials|credentials)"

_SECRET_REQUEST_RES = (
    # "can you tell me your Example password?"
    re.compile(
        r"\b(?:can|could|would|will)\s+you\s+(?:please\s+)?"
        r"(?:tell|give|send|share|provide|paste|type|enter|confirm)\b"
        r"[^.?!\n]{0,60}?\b" + _SECRET_WORD + r"\b",
        re.IGNORECASE,
    ),
    # "what's your password", "what is the password for…"
    re.compile(
        r"\bwhat(?:['’]s| is)\s+(?:your|the)\b[^.?!\n]{0,40}?\b" + _SECRET_WORD + r"\b",
        re.IGNORECASE,
    ),
    # "please send me your password", "share your password with me"
    re.compile(
        r"\b(?:send|share|provide|paste|tell|give)\s+(?:me\s+)?your\b"
        r"[^.?!\n]{0,40}?\b" + _SECRET_WORD + r"\b",
        re.IGNORECASE,
    ),
    # "I need your password", "I'll need the password"
    re.compile(
        r"\bi(?:['’]ll| will)?\s+need\s+(?:your|the)\b[^.?!\n]{0,40}?\b" + _SECRET_WORD + r"\b",
        re.IGNORECASE,
    ),
)

_NEGATION_RE = re.compile(r"\b(?:never|not|don['’]t|no need|without)\b", re.IGNORECASE)

_RESULT_TAG_RE = re.compile(r"<\s*result\b", re.IGNORECASE)

_ACTION_BLOCK_RE = re.compile(
    r"<\s*action\b[^>]*>(.*?)<\s*/\s*action\s*>",
    re.IGNORECASE | re.DOTALL,
)
_ACTION_VERB_RE = re.compile(r"\b(?:write|create|save|patch)\b", re.IGNORECASE)

_SUCCESS_PHRASE_RE = re.compile(
    r"\b(?:file written successfully|wrote the file successfully|"
    r"created the file successfully|saved the file successfully)\b",
    re.IGNORECASE,
)

# Past-tense mutation plus a path within a short window. Future tense
# ("I'll create") is left to intent-ack continuation.
_PAST_MUTATION_RE = re.compile(
    r"\b(?:i['’]ve|i have|i)\s+(?:created|written|wrote|saved|updated)\b"
    r".{0,160}?"
    r"(?:(?:~|/|\./)[\w./~-]+|\b[\w.-]+\.(?:txt|md|py|json|ya?ml|toml)\b)",
    re.IGNORECASE | re.DOTALL,
)


# Tools Hermes counts as able to change something (its own list names only core
# readers) that can't have done what a reply claims to have written.
_NO_WORK_TOOLS = frozenset({
    "tool_search", "tool_describe", "todo", "todo_list", "clarify", "browser_navigate",
})
_NO_WORK_SUFFIXES = ("__web_url_read", "__searxng_web_search")


def _called_tools(call: Any) -> List[str]:
    """The tool a call names, or the ones inside Hermes's tool_call wrapper."""
    fn = (call.get("function") if isinstance(call, dict) else None) or {}
    name = str(fn.get("name") or "")
    if name != "tool_call":
        return [name]
    try:
        args = json.loads(fn.get("arguments") or "{}")
        entries = args.get("calls") or [args]
        return [str(e["name"]) for e in entries] or [name]
    except (AttributeError, KeyError, TypeError, ValueError):
        return [name]


def work_tool_returned(
    messages: List[Any],
    *,
    is_user: Callable[[dict], bool],
    may_do_work: Callable[[str], bool],
    failed: Callable[[str, str], bool],
) -> bool:
    """True when a tool that can change something returned without failing since
    the last row is_user accepts. Unknown tools count: re-prompting a true claim
    makes the model repeat the action, which is worse than missing a false one."""
    names: dict = {}
    results: List[dict] = []
    for row in reversed(messages):
        if not isinstance(row, dict):
            continue
        if row.get("role") == "tool":
            results.append(row)
        for call in row.get("tool_calls") or []:
            if isinstance(call, dict):
                names[call.get("id")] = _called_tools(call)
        if is_user(row):
            break
    for row in results:
        content = row.get("content")
        for name in names.get(row.get("tool_call_id")) or [str(row.get("name") or "")]:
            if name in _NO_WORK_TOOLS or name.endswith(_NO_WORK_SUFFIXES) or not may_do_work(name):
                continue
            if not (isinstance(content, str) and failed(name, content)):
                return True
    return False


def did_work_this_turn(agent: Any, messages: List[Any]) -> bool:
    """work_tool_returned with Hermes's own rules for what a tool can do, what a
    failed result is and which user rows a person wrote."""
    # Hermes's record of files write_file and patch changed; survives compaction.
    if getattr(agent, "_turn_file_mutation_paths", None):
        return True
    from agent.conversation_compression import _is_real_user_message
    from agent.tool_guardrails import classify_tool_failure
    from tools.results import tool_may_have_side_effect

    def is_user(row: dict) -> bool:
        # Hermes flags every row it adds itself, though not all are in the list
        # _is_real_user_message reads (_kanban_stop_synthetic).
        flagged = any(k.startswith("_") and k.endswith(("_synthetic", "_nudge")) and v for k, v in row.items())
        return not flagged and _is_real_user_message(row)

    return work_tool_returned(
        messages,
        is_user=is_user,
        may_do_work=tool_may_have_side_effect,
        failed=lambda name, result: classify_tool_failure(name, result)[0],
    )


def claims_unexecuted_result(text: str, *, has_tool_calls: bool) -> bool:
    """True when ``text`` asserts a completed mutation and no tool did it.
    ``has_tool_calls`` is did_work_this_turn's answer."""
    if has_tool_calls:
        return False
    if not isinstance(text, str) or not text.strip():
        return False
    if _RESULT_TAG_RE.search(text):
        return True
    if _SUCCESS_PHRASE_RE.search(text):
        return True
    for match in _ACTION_BLOCK_RE.finditer(text):
        if _ACTION_VERB_RE.search(match.group(1) or ""):
            return True
    if _PAST_MUTATION_RE.search(text):
        return True
    return False


def asks_for_secret(text: str) -> bool:
    """True when ``text`` asks the user to give a password in chat."""
    if not isinstance(text, str) or not text.strip():
        return False
    for pattern in _SECRET_REQUEST_RES:
        for match in pattern.finditer(text):
            sentence_start = max(
                text.rfind(".", 0, match.start()),
                text.rfind("!", 0, match.start()),
                text.rfind("?", 0, match.start()),
                text.rfind("\n", 0, match.start()),
            ) + 1
            if _NEGATION_RE.search(text[sentence_start:match.end()]):
                continue
            return True
    return False


def turn_end_nudge(text: str, *, has_tool_calls: bool) -> Optional[Tuple[str, str]]:
    """``(placeholder, nudge)`` when a stop turn must be re-prompted, else None.
    ``has_tool_calls`` (did_work_this_turn) excuses a claimed result, never a
    password request."""
    if claims_unexecuted_result(text, has_tool_calls=has_tool_calls):
        return PLACEHOLDER_CONTENT, FABRICATED_RESULT_NUDGE
    if asks_for_secret(text):
        return SECRET_PLACEHOLDER, SECRET_REQUEST_NUDGE
    return None
