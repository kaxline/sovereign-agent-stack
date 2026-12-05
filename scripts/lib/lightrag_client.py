#!/usr/bin/env python3
"""LightRAG REST calls for scripts/corpus.sh and scripts/kb-eval-fixture.sh.

    lightrag_client.py ingest --port PORT --key KEY [--timeout S]
        Start POST /documents/scan and wait for it. Prints the scan's track id
        and a progress line whenever it changes (the scan job's status and the
        track's documents counted by status) on stderr, then a one-line summary
        on stdout. Exits 0 when the scan has finished and every document it
        picked up is processed, including when it found no new files. Reads
        /documents/scan/status (LightRAG v1.5); on older servers, where that
        answers 404, it waits on /documents/track_status alone and takes a
        track that stays empty while the pipeline is idle as "no new files".

    lightrag_client.py fixture {status,insert,delete} --port PORT --key KEY
            --file-source NAME --state PATH [--src PATH] [--timeout S]
            [--workspace W]
        The kb-query eval fixture: one text document inserted with
        POST /documents/text and removed with DELETE /documents/delete_document.
        insert reuses a processed copy, deletes any other leftover copies first
        and waits until the new one is processed; delete waits until no copy is
        left and the pipeline is idle. Both record the document in the --state
        file (delete removes it) and print a JSON summary. status prints the
        copies LightRAG holds.

Every request sends KEY as X-API-Key to http://127.0.0.1:PORT. A failure exits
1 with the reason on stderr.
"""

from __future__ import annotations

import argparse
import json
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

DONE_MARKERS = ("completed", "complete", "success", "finished", "done", "idle")
READY_DOC_STATES = ("processed", "preprocessed")
PAGE_SIZE = 200  # LightRAG's maximum
DELETE_BODY_FLAGS = {"delete_file": True, "delete_llm_cache": True}


class LightRAGError(Exception):
    """A request or wait that the caller cannot recover from."""


def track_status(payload: dict) -> str:
    """The track's top-level status, under whichever key this LightRAG uses."""
    return str(
        payload.get("status")
        or payload.get("pipeline_status")
        or payload.get("track_status")
        or ""
    )


def track_verdict(payload: object) -> str:
    """"done", "failed" or "pending" for one /documents/track_status reply.

    LightRAG's reply shape varies by version, so a track counts as failed when
    "failed", "error" or "cancelled" appears anywhere in it as a JSON string,
    and as done when its status is a done marker or every listed document is.
    """
    text = json.dumps(payload).lower()
    if any(x in text for x in ('"failed"', '"error"', '"cancelled"')):
        return "failed"
    if not isinstance(payload, dict):
        return "pending"
    if track_status(payload).lower() in DONE_MARKERS:
        return "done"
    # Some versions omit the top-level status when idle and list documents.
    docs = payload.get("documents") or payload.get("docs") or []
    if isinstance(docs, list) and docs:
        states = [str(x.get("status", "")).lower() for x in docs if isinstance(x, dict)]
        if states and all(s in DONE_MARKERS or s in ("processed", "indexed") for s in states):
            return "done"
    return "pending"


def doc_counts(payload: object) -> dict[str, int]:
    """The track's documents counted by status, e.g. {"processed": 2}."""
    counts: dict[str, int] = {}
    docs = payload.get("documents") if isinstance(payload, dict) else None
    for doc in docs if isinstance(docs, list) else []:
        if isinstance(doc, dict):
            status = str(doc.get("status") or "unknown").lower().removeprefix("docstatus.")
            counts[status] = counts.get(status, 0) + 1
    return counts


class Client:
    def __init__(self, port: str | int, key: str) -> None:
        self.base = f"http://127.0.0.1:{port}"
        self.key = key

    def req(self, method: str, path: str, body: object = None, timeout_s: int = 30):
        """(HTTP status, decoded JSON body). HTTP errors return their status."""
        data = None
        headers = {"X-API-Key": self.key}
        if body is not None:
            data = json.dumps(body).encode()
            headers["Content-Type"] = "application/json"
        request = urllib.request.Request(self.base + path, data=data, headers=headers, method=method)
        try:
            with urllib.request.urlopen(request, timeout=timeout_s) as resp:
                raw = resp.read()
                return resp.status, json.loads(raw) if raw else {}
        except urllib.error.HTTPError as e:
            raw = e.read()
            try:
                payload = json.loads(raw) if raw else {"detail": str(e)}
            except json.JSONDecodeError:
                payload = {"detail": raw.decode("utf-8", "replace")[:400]}
            return e.code, payload

    def all_docs(self) -> list[dict]:
        """Every document, paged through POST /documents/paginated.

        LightRAG v1.5 dropped GET /documents (it answers 405).
        """
        found: list[dict] = []
        page = 1
        while True:
            status, data = self.req(
                "POST",
                "/documents/paginated",
                {"page": page, "page_size": PAGE_SIZE, "sort_field": "created_at", "sort_direction": "asc"},
            )
            if status != 200:
                raise LightRAGError(f"POST /documents/paginated failed ({status}): {data}")
            found.extend(x for x in data.get("documents") or [] if isinstance(x, dict))
            if not (data.get("pagination") or {}).get("has_next"):
                return found
            page += 1

    def delete_docs(self, doc_ids: list[str]):
        return self.req("DELETE", "/documents/delete_document", {"doc_ids": doc_ids, **DELETE_BODY_FLAGS})

    def pipeline_busy(self) -> bool:
        """True while the pipeline is busy, or when its status cannot be read."""
        st, pipe = self.req("GET", "/documents/pipeline_status")
        if st != 200:
            return True
        pipe = pipe or {}
        return bool(pipe.get("busy") or pipe.get("destructive_busy"))


class Fixture:
    """The kb-query eval document, matched by its file_source name."""

    pause = 2.0  # seconds between polls
    busy_pause = 3.0  # seconds before retrying a delete LightRAG answered busy

    def __init__(
        self,
        client: Client,
        file_source: str,
        state_path: Path,
        timeout: int = 600,
        workspace: str = "",
        src: Path | None = None,
    ) -> None:
        self.client = client
        self.file_source = file_source
        self.state_path = state_path
        self.timeout = timeout
        self.workspace = workspace
        self.src = src

    def matches(self, doc: dict) -> bool:
        path = str(doc.get("file_path") or "")
        summary = str(doc.get("content_summary") or "")
        if path.endswith(self.file_source):
            return True
        return "aurora-kb-eval" in path.lower() or "aurora-kb-eval" in summary.lower()

    def docs(self) -> list[dict]:
        return [d for d in self.client.all_docs() if self.matches(d)]

    def write_state(self, extra: dict) -> None:
        self.state_path.parent.mkdir(parents=True, exist_ok=True)
        payload = {"file_source": self.file_source, "workspace": self.workspace, **extra}
        self.state_path.write_text(json.dumps(payload, indent=2) + "\n")

    def load_state(self) -> dict:
        if not self.state_path.is_file():
            return {}
        try:
            data = json.loads(self.state_path.read_text())
        except json.JSONDecodeError:
            return {}
        return data if isinstance(data, dict) else {}

    def drop_state(self) -> None:
        self.state_path.unlink(missing_ok=True)

    def wait_processed(self, track_id: str | None) -> dict:
        deadline = time.time() + self.timeout
        while time.time() < deadline:
            docs = self.docs()
            if track_id:
                docs = [d for d in docs if d.get("track_id") == track_id] or docs
            if docs:
                doc = docs[0]
                status = str(doc.get("status") or "").lower()
                if status in READY_DOC_STATES:
                    return doc
                if status == "failed":
                    raise LightRAGError(f"fixture ingest failed: {doc.get('error_msg') or doc}")
            if track_id:
                st, payload = self.client.req("GET", f"/documents/track_status/{track_id}")
                if st == 200 and track_verdict(payload) == "failed":
                    raise LightRAGError(f"track {track_id} failed: {payload}")
            time.sleep(self.pause)
        raise LightRAGError(f"timed out after {self.timeout}s waiting for fixture ingest")

    def wait_gone(self, doc_ids: list[str]) -> None:
        deadline = time.time() + self.timeout
        wanted = set(doc_ids)
        while time.time() < deadline:
            remaining = [d for d in self.docs() if d.get("id") in wanted or self.matches(d)]
            if not remaining and not self.client.pipeline_busy():
                return
            time.sleep(self.pause)
        raise LightRAGError(f"timed out after {self.timeout}s waiting for fixture delete")

    def status(self) -> dict:
        docs = self.docs()
        return {"count": len(docs), "docs": docs}

    def insert(self) -> dict:
        if self.src is None:
            raise LightRAGError("insert needs --src")
        text = self.src.read_text(encoding="utf-8")
        existing = self.docs()
        ready = [d for d in existing if str(d.get("status") or "").lower() in READY_DOC_STATES]
        if ready:
            self.write_state({"doc_id": ready[0].get("id"), "track_id": ready[0].get("track_id")})
            return {"reused": True, "doc_id": ready[0].get("id")}
        leftover = [d.get("id") for d in existing if d.get("id")]
        if leftover:
            st, payload = self.client.delete_docs(leftover)
            if st == 200 and payload.get("status") in ("deletion_started", "busy"):
                if payload.get("status") == "busy":
                    time.sleep(self.busy_pause)
                    self.client.delete_docs(leftover)
                self.wait_gone(leftover)
        st, payload = self.client.req(
            "POST",
            "/documents/text",
            {"text": text, "file_source": self.file_source},
            timeout_s=60,
        )
        if st == 409:
            raise LightRAGError(f"insert conflict (409): {payload}")
        if st != 200 or payload.get("status") == "failure":
            raise LightRAGError(f"insert failed ({st}): {payload}")
        track_id = payload.get("track_id")
        self.write_state({"track_id": track_id})
        doc = self.wait_processed(track_id)
        self.write_state({"doc_id": doc.get("id"), "track_id": track_id or doc.get("track_id")})
        return {"reused": False, "doc_id": doc.get("id"), "track_id": track_id}

    def delete(self) -> dict:
        state = self.load_state()
        ids = [d.get("id") for d in self.docs() if d.get("id")]
        if state.get("doc_id") and state["doc_id"] not in ids:
            ids.append(state["doc_id"])
        if not ids:
            self.drop_state()
            return {"deleted": [], "already_gone": True}
        last: dict = {}
        for _ in range(8):
            st, last = self.client.delete_docs(ids)
            if st == 200 and last.get("status") == "deletion_started":
                break
            if st == 200 and last.get("status") == "busy":
                time.sleep(self.busy_pause)
                continue
            raise LightRAGError(f"delete failed ({st}): {last}")
        else:
            raise LightRAGError(f"delete stayed busy: {last}")
        self.wait_gone(ids)
        self.drop_state()
        return {"deleted": ids}


SCAN_FAILED = ("failed", "cancelled", "abandoned")


class Scan:
    """One POST /documents/scan and the wait for what it picked up."""

    pause = 2.0  # seconds between polls
    idle_polls = 3  # empty, idle polls that mean "no new files" without /scan/status

    def __init__(self, client: Client, timeout: int = 1800, out=print) -> None:
        self.client = client
        self.timeout = timeout
        self.out = out

    def start(self) -> str | None:
        """The scan's track id, or None when LightRAG returned none."""
        st, payload = self.client.req("POST", "/documents/scan")
        if st != 200:
            raise LightRAGError(f"POST /documents/scan failed ({st}): {payload}")
        if payload.get("status") == "scanning_skipped_pipeline_busy":
            raise LightRAGError(
                f"LightRAG skipped the scan because it is busy: {payload.get('message') or payload}. "
                "Run ingest again once GET /documents/pipeline_status shows busy: false."
            )
        return payload.get("track_id") or payload.get("tracking_id") or None

    def wait(self, track_id: str) -> str:
        """Poll until the scan is done; returns a one-line summary."""
        deadline = time.time() + self.timeout
        last_line = None
        idle_empty = 0
        while time.time() < deadline:
            st_scan, scan = self.client.req("GET", f"/documents/scan/status/{track_id}")
            st_track, track = self.client.req("GET", f"/documents/track_status/{track_id}")
            scan_state = str(scan.get("status") or "") if st_scan == 200 else ""
            counts = doc_counts(track) if st_track == 200 else {}
            line = " ".join(f"{k}={v}" for k, v in sorted(counts.items())) or "no documents yet"
            if scan_state:
                line = f"scan={scan_state} {line}"
            if line != last_line:
                self.out(f"  {line}")
                last_line = line
            if st_track == 200 and track_verdict(track) == "failed":
                raise LightRAGError(f"track {track_id} failed: {json.dumps(track)[:500]}")
            if scan_state in SCAN_FAILED:
                raise LightRAGError(f"scan {track_id} {scan_state}: {scan.get('message') or scan}")
            total = sum(counts.values())
            if st_scan == 200:
                if scan_state == "completed" and (total == 0 or track_verdict(track) == "done"):
                    return self.summary(total)
            elif st_track == 200:
                # No scan job record (LightRAG before v1.5).
                if total and track_verdict(track) == "done":
                    return self.summary(total)
                if total == 0 and not self.client.pipeline_busy():
                    idle_empty += 1
                    if idle_empty >= self.idle_polls:
                        return self.summary(0)
                else:
                    idle_empty = 0
            time.sleep(self.pause)
        raise LightRAGError(
            f"timed out after {self.timeout}s waiting for scan {track_id}; "
            "LightRAG keeps processing, see GET /documents/pipeline_status"
        )

    @staticmethod
    def summary(total: int) -> str:
        if total == 0:
            return "no new files"
        return f"{total} document{'s' if total != 1 else ''} processed"

    def run(self) -> str:
        track_id = self.start()
        if not track_id:
            return "scan accepted without a track id; check GET /documents/pipeline_status"
        self.out(f"  track {track_id}")
        return self.wait(track_id)


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(prog="lightrag_client.py")
    sub = parser.add_subparsers(dest="cmd", required=True)
    ingest = sub.add_parser("ingest")
    ingest.add_argument("--port", required=True)
    ingest.add_argument("--key", required=True)
    ingest.add_argument("--timeout", type=int, default=1800)
    fixture = sub.add_parser("fixture")
    fixture.add_argument("action", choices=("status", "insert", "delete"))
    fixture.add_argument("--port", required=True)
    fixture.add_argument("--key", required=True)
    fixture.add_argument("--file-source", required=True)
    fixture.add_argument("--state", required=True, type=Path)
    fixture.add_argument("--src", type=Path)
    fixture.add_argument("--timeout", type=int, default=600)
    fixture.add_argument("--workspace", default="")
    args = parser.parse_args(argv)

    if args.cmd == "ingest":
        try:
            progress = lambda line: print(line, file=sys.stderr, flush=True)  # noqa: E731
            print(Scan(Client(args.port, args.key), timeout=args.timeout, out=progress).run())
        except (LightRAGError, OSError) as e:
            print(e, file=sys.stderr)
            return 1
        return 0
    fx = Fixture(
        Client(args.port, args.key),
        args.file_source,
        args.state,
        timeout=args.timeout,
        workspace=args.workspace,
        src=args.src,
    )
    try:
        result = getattr(fx, args.action)()
    except (LightRAGError, OSError) as e:
        print(e, file=sys.stderr)
        return 1
    print(json.dumps(result, indent=2 if args.action == "status" else None))
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
