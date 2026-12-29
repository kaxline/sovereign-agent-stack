#!/usr/bin/env python3
"""Reject stop turns that claim a tool result no tool produced this turn, or
that ask the user for a password in chat.

Compatibility overlay (not for Hermes upstream). Copies fabricated_result.py
into /opt/hermes/agent/ and:

- continues the turn from turn_final_response.py (max 2) with an ephemeral
  placeholder, so the fabricated claim or password request is not stored as
  the assistant reply
- skips those rows in the durable transcript (session_persistence.py up to
  v0.23.2; v0.23.6 moved the flag list to session_rules/turns.py)
- treats the nudge as synthetic in context_compressor.py, in the copy of that
  check in session_rules/turns.py (v0.23.6) and in the user-role flag list in
  conversation_compression_scaffolding.py
"""
from __future__ import annotations

from overlay_patch import BOOTSTRAP, ROOT, FileEdit, edit_files, install, one_of

HELPER_SRC = BOOTSTRAP / "fabricated_result.py"
HELPER_DST = ROOT / "agent" / "fabricated_result.py"
TURN_FINAL = ROOT / "agent" / "turn_final_response.py"
PERSIST = ROOT / "agent" / "session_persistence.py"
COMPRESSOR = ROOT / "agent" / "context_compressor.py"
TURNS = ROOT / "session_rules" / "turns.py"  # v0.23.6
SCAFFOLDING = ROOT / "agent" / "conversation_compression_scaffolding.py"
# v1.1.2 moved the scaffolding flags here and left a shim behind. Its compressor asks
# session_rules/turns.py whether a user turn is synthetic, so it needs no edit of its own.
SCAFFOLDING_V112 = ROOT / "agent" / "compaction" / "_scaffolding.py"
TAG = "[patch-fabricated-result]"
MARKER = "# assistant-stack: fabricated result without a tool call"

OLD_FLAGS = """_EPHEMERAL_SCAFFOLDING_FLAGS = (
    "_thinking_prefill", "_empty_recovery_synthetic", "_empty_terminal_sentinel",
    "_dropped_toolcall_nudge",
)
"""

NEW_FLAGS = """_EPHEMERAL_SCAFFOLDING_FLAGS = (
    "_thinking_prefill", "_empty_recovery_synthetic", "_empty_terminal_sentinel",
    "_dropped_toolcall_nudge",
    "_fabricated_result_nudge",  # assistant-stack: claimed result with no tool call
)
"""

OLD_GENUINE = """    # Genuine turn end (no dropped-tool-call mismatch): clear stall budget.
    agent._dropped_toolcall_retries = 0
"""

NEW_GENUINE = """    # assistant-stack: fabricated result without a tool call
    # A stop turn that claims a write (or any <result>) when no tool did work
    # since the user's message, or asks the user for a password in chat, must
    # not become the durable answer. Keep a placeholder plus a nudge in memory
    # only, then continue.
    # Cap at 2 so a model that keeps doing it can still end the turn.
    if (
        not getattr(assistant_message, "tool_calls", None)
        and getattr(agent, "_fabricated_result_nudges", 0) < 2
    ):
        try:
            from agent.fabricated_result import did_work_this_turn, turn_end_nudge

            _turn_end_nudge = turn_end_nudge(
                final_response or "",
                has_tool_calls=did_work_this_turn(agent, messages),
            )
        except Exception:
            logger.debug("fabricated-result check failed", exc_info=True)
            _turn_end_nudge = None
        if _turn_end_nudge:
            _placeholder_content, _nudge_content = _turn_end_nudge
            agent._fabricated_result_nudges = (
                getattr(agent, "_fabricated_result_nudges", 0) + 1
            )
            logger.info(
                "%s — re-prompting (%d/2)",
                _placeholder_content.rstrip("."),
                agent._fabricated_result_nudges,
            )
            agent._emit_diagnostic_status(
                f"↻ {_placeholder_content.rstrip('.')} — "
                f"re-prompting ({agent._fabricated_result_nudges}/2)"
            )
            placeholder = dict(final_msg) if isinstance(final_msg, dict) else {
                "role": "assistant",
            }
            placeholder["role"] = "assistant"
            placeholder["content"] = _placeholder_content
            placeholder["_fabricated_result_nudge"] = True
            for _key in (
                "reasoning",
                "reasoning_content",
                "reasoning_details",
                "codex_reasoning_items",
                "codex_message_items",
                "anthropic_content_blocks",
                "bedrock_content_blocks",
                "tool_calls",
                "api_content",
            ):
                placeholder.pop(_key, None)
            append_message(messages, placeholder)
            append_message(messages, {
                "role": "user",
                "content": _nudge_content,
                "_fabricated_result_nudge": True,
            })
            agent._session_messages = messages
            final_response = None
            return _verdict("continue")

    # Genuine turn end (no dropped-tool-call mismatch): clear stall budget.
    agent._dropped_toolcall_retries = 0
    agent._fabricated_result_nudges = 0
"""

OLD_PERSIST = """    "_dropped_toolcall_nudge",  # internal retry instruction; must not replay as user context
)
"""

NEW_PERSIST = """    "_dropped_toolcall_nudge",  # internal retry instruction; must not replay as user context
    "_fabricated_result_nudge",  # assistant-stack: claimed result with no tool call
)
"""

OLD_COMPRESS = """        from agent.conversation_loop import (
            _CODEX_ACK_CONTINUATION_NUDGE, _CODEX_INCOMPLETE_NUDGE, _DEGENERATE_FINAL_NUDGE,
            _DROPPED_TOOLCALL_NUDGE_CONTENT, _EMPTY_TOOL_RESPONSE_NUDGE, _LENGTH_CONTINUATION_DROPPED_TOOLS_PREFIX,
            _LEGACY_LENGTH_CONTINUATION_NETWORK_STUB, _LENGTH_CONTINUATION_NETWORK_STUB,
            _LENGTH_CONTINUATION_OUTPUT_LIMIT,
        )
        return text in {
            COMPRESSION_CONTINUATION_USER_CONTENT, _LEGACY_COMPRESSION_CONTINUATION_USER_CONTENT,
            MAX_ITERATIONS_SUMMARY_REQUEST, _CODEX_INCOMPLETE_NUDGE, _CODEX_ACK_CONTINUATION_NUDGE,
            _DEGENERATE_FINAL_NUDGE, _DROPPED_TOOLCALL_NUDGE_CONTENT, _EMPTY_TOOL_RESPONSE_NUDGE,
            _LENGTH_CONTINUATION_NETWORK_STUB, _LEGACY_LENGTH_CONTINUATION_NETWORK_STUB,
            _LENGTH_CONTINUATION_OUTPUT_LIMIT,
        } or text.startswith((
"""

NEW_COMPRESS = """        from agent.conversation_loop import (
            _CODEX_ACK_CONTINUATION_NUDGE, _CODEX_INCOMPLETE_NUDGE, _DEGENERATE_FINAL_NUDGE,
            _DROPPED_TOOLCALL_NUDGE_CONTENT, _EMPTY_TOOL_RESPONSE_NUDGE, _LENGTH_CONTINUATION_DROPPED_TOOLS_PREFIX,
            _LEGACY_LENGTH_CONTINUATION_NETWORK_STUB, _LENGTH_CONTINUATION_NETWORK_STUB,
            _LENGTH_CONTINUATION_OUTPUT_LIMIT,
        )
        from agent.fabricated_result import (
            FABRICATED_RESULT_NUDGE, LEGACY_SECRET_REQUEST_NUDGE, SECRET_REQUEST_NUDGE,
        )
        return text in {
            COMPRESSION_CONTINUATION_USER_CONTENT, _LEGACY_COMPRESSION_CONTINUATION_USER_CONTENT,
            MAX_ITERATIONS_SUMMARY_REQUEST, _CODEX_INCOMPLETE_NUDGE, _CODEX_ACK_CONTINUATION_NUDGE,
            _DEGENERATE_FINAL_NUDGE, _DROPPED_TOOLCALL_NUDGE_CONTENT, _EMPTY_TOOL_RESPONSE_NUDGE,
            _LENGTH_CONTINUATION_NETWORK_STUB, _LEGACY_LENGTH_CONTINUATION_NETWORK_STUB,
            _LENGTH_CONTINUATION_OUTPUT_LIMIT,
            FABRICATED_RESULT_NUDGE, SECRET_REQUEST_NUDGE, LEGACY_SECRET_REQUEST_NUDGE,
        } or text.startswith((
"""

# v0.23.6 keeps a second copy of the synthetic-turn check in session_rules/turns.py; it
# defines the nudge constants itself, so the stack nudges are added through a helper.
OLD_TURNS_COMPRESS = """        _LENGTH_CONTINUATION_OUTPUT_LIMIT,
    } or text.startswith((
        _BACKGROUND_PROCESS_NOTIFICATION_PREFIX,"""

NEW_TURNS_COMPRESS = """        _LENGTH_CONTINUATION_OUTPUT_LIMIT,
        *_stack_fabricated_nudges(),
    } or text.startswith((
        _BACKGROUND_PROCESS_NOTIFICATION_PREFIX,"""

# v1.1.2 dropped the underscore.
TURNS_ANCHORS = ("def _is_synthetic_compression_user_turn(", "def is_synthetic_compression_user_turn(")

TURNS_HELPER = '''def _stack_fabricated_nudges() -> tuple:
    """assistant-stack: nudges from agent.fabricated_result."""
    from agent.fabricated_result import (
        FABRICATED_RESULT_NUDGE, LEGACY_SECRET_REQUEST_NUDGE, SECRET_REQUEST_NUDGE,
    )
    return FABRICATED_RESULT_NUDGE, SECRET_REQUEST_NUDGE, LEGACY_SECRET_REQUEST_NUDGE


'''

OLD_SCAFFOLD = """    "_dropped_toolcall_nudge",
)


def has_scaffolding_flag("""

OLD_SCAFFOLD_V112 = """    "_dropped_toolcall_nudge", "_kanban_stop_synthetic",
)


def has_scaffolding_flag("""

NEW_SCAFFOLD_V112 = """    "_dropped_toolcall_nudge", "_kanban_stop_synthetic",
    "_fabricated_result_nudge",  # assistant-stack: claimed result with no tool call
)


def has_scaffolding_flag("""

NEW_SCAFFOLD = """    "_dropped_toolcall_nudge",
    "_fabricated_result_nudge",  # assistant-stack: claimed result with no tool call
)


def has_scaffolding_flag("""


def main() -> None:
    install(HELPER_SRC, HELPER_DST, TAG)
    files = [FileEdit(TURN_FINAL, [(OLD_FLAGS, NEW_FLAGS), (OLD_GENUINE, NEW_GENUINE)])]
    if TURNS.is_file():
        files.append(FileEdit(TURNS, [
            (OLD_PERSIST, NEW_PERSIST),
            (OLD_TURNS_COMPRESS, NEW_TURNS_COMPRESS),
            one_of(*[(anchor, TURNS_HELPER + anchor) for anchor in TURNS_ANCHORS]),
        ], marker="_stack_fabricated_nudges"))
    else:
        files.append(FileEdit(PERSIST, [(OLD_PERSIST, NEW_PERSIST)], marker="_fabricated_result_nudge"))
    if SCAFFOLDING_V112.is_file():
        files.append(FileEdit(SCAFFOLDING_V112, [(OLD_SCAFFOLD_V112, NEW_SCAFFOLD_V112)],
                              marker="_fabricated_result_nudge"))
    else:
        files.append(FileEdit(COMPRESSOR, [(OLD_COMPRESS, NEW_COMPRESS)], marker="FABRICATED_RESULT_NUDGE"))
        files.append(FileEdit(SCAFFOLDING, [(OLD_SCAFFOLD, NEW_SCAFFOLD)], marker="_fabricated_result_nudge"))
    edit_files(files, MARKER, TAG)


if __name__ == "__main__":
    main()
