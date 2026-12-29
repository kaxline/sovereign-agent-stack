#!/usr/bin/env python3
"""Summary and refresh checks for the history budget glue (history_budget_hook.py).

Stdlib-only. The hook imports from Hermes' ``agent`` package, so the host
``history_budget`` and a one-token-per-character estimator stand in for it. The
compressor and session database are fakes, and the conversation is made up.
"""

from __future__ import annotations

import inspect
import logging
import sys
import types
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "compose" / "hermes"))
sys.path.insert(0, str(ROOT / "scripts" / "lib"))
from testkit import expect, fail  # noqa: E402

import history_budget as hb  # noqa: E402


def estimate(messages) -> int:
    return sum(len(message.get("content") or "") for message in messages)


agent_pkg = types.ModuleType("agent")
agent_pkg.__path__ = []
model_metadata = types.ModuleType("agent.model_metadata")
model_metadata.estimate_messages_tokens_rough = estimate
sys.modules.update({
    "agent": agent_pkg,
    "agent.history_budget": hb,
    "agent.model_metadata": model_metadata,
})

import history_budget_hook as hook  # noqa: E402

# The failure paths log on purpose.
logging.disable(logging.CRITICAL)

SESSION = "demo-session"
SYSTEM = {"role": "system", "content": "be brief"}


class FakeDb:
    def __init__(self, **config) -> None:
        self.config = dict(config)
        self.patches: list = []

    def get_session_model_config_value(self, session_id, key):
        expect(session_id == SESSION, f"read for the wrong session: {session_id!r}")
        return self.config.get(key)

    def patch_session_model_config(self, session_id, patch) -> None:
        expect(session_id == SESSION, f"write for the wrong session: {session_id!r}")
        self.patches.append(dict(patch))
        self.config.update(patch)


class FakeCompressor:
    """``replies`` are returned, or raised, by successive ``_generate_summary`` calls."""

    context_length = 0

    def __init__(self, budget, *replies, db=None) -> None:
        if budget is not None:
            self._history_budget_agent = types.SimpleNamespace(history_budget=budget)
        self._session_db = db if db is not None else FakeDb()
        self._session_id = SESSION
        self.replies = list(replies)
        self.calls: list = []

    def _generate_summary(self, turns):
        self.calls.append(([hb.message_row_id(turn) for turn in turns], self._previous_summary))
        if not self.replies:
            fail("the summarizer was called more often than expected")
        reply = self.replies.pop(0)
        if isinstance(reply, BaseException):
            raise reply
        return reply


def conversation(*sizes) -> list:
    """Rows 1..n of the given sizes, alternating so that the last is a user row."""
    rows = []
    for index, size in enumerate(sizes):
        role = "user" if (len(sizes) - index) % 2 else "assistant"
        rows.append({"role": role, "content": chr(ord("a") + index) * size, "_row_id": index + 1})
    return rows


def select(compressor, rows):
    sent = [{"role": row["role"], "content": row["content"]} for row in rows]
    return hook.select_context(compressor, [SYSTEM, *sent], conversation_messages=rows)


def contents(request) -> list:
    return [message["content"] for message in request]


def test_one_refresh_pass() -> None:
    rows = conversation(10, 10, 10)
    compressor = FakeCompressor(25, "  SSSS  ")
    request = select(compressor, rows)
    expect(compressor.calls == [([1], "")], f"one call over the excluded row: {compressor.calls}")
    expect(request is not None, "the request is rewritten")
    expect(contents(request) == ["be brief", "SSSS", "b" * 10, "c" * 10], f"system, summary, tail: {request}")
    expect(all("_row_id" not in message and "row_id" not in message for message in request), "row ids are stripped")
    expect(rows[0]["_row_id"] == 1 and len(rows) == 3, "the conversation is not modified")
    expect(compressor._history_budget_report == {
        "history_budget": 25, "history_tokens": 24,
        "history_first_row_id": 2, "history_summarised": True,
    }, f"report: {compressor._history_budget_report}")
    expect(compressor._session_db.patches == [
        {"history_summary": "SSSS", "history_summary_through_row_id": 1},
    ], f"the summary is persisted: {compressor._session_db.patches}")
    expect(compressor._history_budget_blocks_archive is True, "a budgeted session blocks archiving")

    again = select(compressor, rows)
    expect(again == request, "the next call sends the same window")
    expect(len(compressor.calls) == 1, "a covering summary is not regenerated")


def test_cached_summary_from_the_database() -> None:
    db = FakeDb(history_budget=25, history_summary="SSSS", history_summary_through_row_id=1)
    compressor = FakeCompressor(None, db=db)
    request = select(compressor, conversation(10, 10, 10))
    expect(request is not None and request[1]["content"] == "SSSS", f"the stored summary is sent: {request}")
    expect(compressor.calls == [] and db.patches == [], "no summarizer call and no write")
    expect(compressor._history_summary == "SSSS", "the summary is cached on the compressor")
    expect(compressor._history_summary_through_row_id == 1, "and so is its coverage")
    expect(compressor._history_budget_report["history_budget"] == 25, "the budget came from the database")


def test_stale_summary_is_extended() -> None:
    db = FakeDb(history_summary="old", history_summary_through_row_id=1)
    compressor = FakeCompressor(25, "new", db=db)
    request = select(compressor, conversation(10, 10, 10, 10))
    expect(compressor.calls == [([2], "old")], f"only uncovered rows, on top of the old text: {compressor.calls}")
    expect(request is not None and request[1]["content"] == "new", f"the new summary is sent: {request}")
    expect(db.config["history_summary_through_row_id"] == 2, "coverage advances")


def test_two_pass_cap() -> None:
    # The second summary is long enough to push one more row out, so the
    # window still wants a refresh when the passes are used up.
    rows = conversation(10, 4, 4, 12, 12)
    compressor = FakeCompressor(32, "S", "T" * 8)
    request = select(compressor, rows)
    expect(compressor.calls == [([1], ""), ([2], "S")], f"two passes, then stop: {compressor.calls}")
    expect(request is not None and contents(request) == ["be brief", *[row["content"] for row in rows[1:]]],
           f"the wider tail goes out without a summary: {request}")
    expect(compressor._history_budget_report["history_summarised"] is False, "reported as not summarised")
    expect(compressor._history_summary_through_row_id == 2, "the last summary is kept for the next call")


def test_failed_summary_leaves_the_window() -> None:
    rows = conversation(10, 10, 10)
    for reply in (RuntimeError("summarizer down"), "   ", None):
        compressor = FakeCompressor(25, reply)
        request = select(compressor, rows)
        expect(len(compressor.calls) == 1, f"{reply!r}: no retry within the call")
        expect(request is not None and contents(request) == ["be brief", "b" * 10, "c" * 10],
               f"{reply!r}: the tail without a summary: {request}")
        expect(compressor._history_budget_report["history_summarised"] is False, f"{reply!r}: report")
        expect(compressor._session_db.patches == [], f"{reply!r}: nothing persisted")
        expect(not hasattr(compressor, "_history_summary"), f"{reply!r}: nothing cached")


def test_failed_persist_still_sends_the_summary() -> None:
    class ReadOnlyDb(FakeDb):
        def patch_session_model_config(self, session_id, patch) -> None:
            raise OSError("read-only")

    compressor = FakeCompressor(25, "SSSS", db=ReadOnlyDb())
    request = select(compressor, conversation(10, 10, 10))
    expect(request is not None and request[1]["content"] == "SSSS", f"summary sent: {request}")
    expect(compressor._history_summary == "SSSS", "and cached in memory")


def test_nothing_to_cut() -> None:
    compressor = FakeCompressor(100)
    expect(select(compressor, conversation(10, 10, 10)) is None, "a short thread is left alone")
    expect(compressor._history_budget_report["history_tokens"] == 30, "but still reported")

    compressor = FakeCompressor(None)
    expect(select(compressor, conversation(10, 10, 10)) is None, "no budget leaves the request alone")
    expect(compressor._history_budget_report == hb.empty_report(None), "with an empty report")
    expect(compressor._history_budget_blocks_archive is False, "and archiving allowed")


def test_budget_stops_tool_result_prune() -> None:
    compressor = FakeCompressor(None)
    compressor.prune_tool_results_only = lambda messages, tokens=None, *, accept=None: (["stub"], 1)
    agent = SimpleNamespace(context_compressor=compressor)
    rows = ["original"]
    for budget, want in ((25, (rows, 0)), (None, (["stub"], 1)), (25, (rows, 0))):
        hook.stamp_agent_budget(agent, {"history_budget": budget}, None, "s1")
        got = compressor.prune_tool_results_only(rows, 10, accept=None)
        expect(got == want, f"budget {budget}: {got}")
    expect("accept" in inspect.signature(compressor.prune_tool_results_only).parameters,
           "upstream still sees the accept parameter")


def test_exception_returns_none() -> None:
    compressor = FakeCompressor(25)
    compressor.context_length = "not a number"
    compressor._history_budget_report = {"history_tokens": 999}
    expect(select(compressor, conversation(10, 10, 10)) is None, "an internal error leaves the request alone")
    report = compressor._history_budget_report
    expect(report["history_tokens"] is None and report["history_summarised"] is False,
           f"the previous report is cleared: {report}")
    expect(report["history_budget"] == 25, f"the session still reports its budget: {report}")


def test_cancellation_propagates() -> None:
    # Hermes derives it from BaseException so that ``except Exception`` lets it through.
    class AuxiliaryExplicitCancellation(BaseException):
        pass

    compressor = FakeCompressor(25, AuxiliaryExplicitCancellation())
    try:
        select(compressor, conversation(10, 10, 10))
    except AuxiliaryExplicitCancellation:
        return
    fail("a host stop during the summary must not be swallowed")


def main() -> None:
    test_one_refresh_pass()
    test_cached_summary_from_the_database()
    test_stale_summary_is_extended()
    test_two_pass_cap()
    test_failed_summary_leaves_the_window()
    test_failed_persist_still_sends_the_summary()
    test_nothing_to_cut()
    test_budget_stops_tool_result_prune()
    test_exception_returns_none()
    test_cancellation_propagates()
    print("ok")


if __name__ == "__main__":
    main()
