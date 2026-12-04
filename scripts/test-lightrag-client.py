#!/usr/bin/env python3
"""scripts/lib/lightrag_client.py against a fake LightRAG on 127.0.0.1.

Covers track_verdict, ingest (scan and wait, on v1.5 and older track
replies), and the kb-eval fixture's status, insert (fresh, reused, leftover
cleanup, failed track) and delete (busy retry, already gone), including the X-API-Key header and paging
through POST /documents/paginated (GET /documents answers 405, as in v1.5).
"""

from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
LIB = ROOT / "scripts" / "lib"
sys.path.insert(0, str(LIB))
import lightrag_client as lc  # noqa: E402
from testkit import Checks  # noqa: E402

KEY = "test-key"
TMP = Path(tempfile.mkdtemp(prefix="lightrag-client-test-"))
SRC = TMP / "kb-fixture.md"
SRC.write_text("Aurora fixture text\n")
STATE = TMP / "state" / "kb-fixture-state.json"
FILE_SOURCE = "aurora-kb-eval.md"


class Fake:
    """The fake server's documents and what it answers next."""
    docs: dict[str, dict] = {}
    calls: list[str] = []
    pages: list[int] = []  # pages asked of /documents/paginated
    ingest_status = "processed"  # status a newly inserted document gets
    track_reply: dict | list = {"status": "running"}  # a list answers in turn, then repeats its last
    scan_start: dict = {"status": "scanning_started", "track_id": "scan_1"}
    scan_status: list | None = None  # replies to /documents/scan/status; None answers 404
    busy = False  # pipeline_status busy
    busy_deletes = 0  # delete_document answers busy this many times first
    seq = 0

    @classmethod
    def reset(cls) -> None:
        cls.docs = {}
        cls.calls = []
        cls.pages = []
        cls.ingest_status = "processed"
        cls.track_reply = {"status": "running"}
        cls.scan_start = {"status": "scanning_started", "track_id": "scan_1"}
        cls.scan_status = None
        cls.busy = False
        cls.busy_deletes = 0


def answer(reply):
    """reply itself, or a list's next item (its last once used up)."""
    if isinstance(reply, list):
        return reply.pop(0) if len(reply) > 1 else reply[0]
    return reply


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def _json(self, status: int, body: object) -> None:
        data = json.dumps(body).encode()
        self.send_response(status)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def _body(self) -> dict:
        n = int(self.headers.get("Content-Length") or 0)
        return json.loads(self.rfile.read(n)) if n else {}

    def _authorized(self) -> bool:
        Fake.calls.append(f"{self.command} {self.path}")
        if self.headers.get("X-API-Key") != KEY:
            self._json(401, {"detail": "bad key"})
            return False
        return True

    def do_GET(self):
        if not self._authorized():
            return
        if self.path == "/documents":
            self._json(405, {"detail": "Method Not Allowed"})  # gone in v1.5
        elif self.path == "/documents/pipeline_status":
            self._json(200, {"busy": Fake.busy})
        elif self.path.startswith("/documents/track_status/"):
            self._json(200, answer(Fake.track_reply))
        elif self.path.startswith("/documents/scan/status/") and Fake.scan_status is not None:
            self._json(200, answer(Fake.scan_status))
        else:
            self._json(404, {"detail": "not found"})

    def do_POST(self):
        if not self._authorized():
            return
        body = self._body()
        if self.path == "/documents/scan":
            self._json(200, Fake.scan_start)
            return
        if self.path == "/documents/paginated":
            docs = list(Fake.docs.values())
            size, page = body["page_size"], body["page"]
            Fake.pages.append(page)
            self._json(200, {
                "documents": docs[(page - 1) * size:page * size],
                "pagination": {"page": page, "has_next": page * size < len(docs)},
            })
            return
        if self.path != "/documents/text":
            self._json(404, {"detail": "not found"})
            return
        Fake.seq += 1
        doc_id, track_id = f"doc-{Fake.seq}", f"track-{Fake.seq}"
        Fake.docs[doc_id] = {
            "id": doc_id,
            "track_id": track_id,
            "file_path": body["file_source"],
            "status": Fake.ingest_status,
        }
        self._json(200, {"status": "success", "track_id": track_id})

    def do_DELETE(self):
        if not self._authorized():
            return
        body = self._body()
        if Fake.busy_deletes:
            Fake.busy_deletes -= 1
            self._json(200, {"status": "busy"})
            return
        for doc_id in body["doc_ids"]:
            Fake.docs.pop(doc_id, None)
        self._json(200, {"status": "deletion_started"})


server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
PORT = server.server_address[1]
threading.Thread(target=server.serve_forever, daemon=True).start()

c = Checks()


def cli(*args: str) -> subprocess.CompletedProcess:
    return subprocess.run(
        [sys.executable, str(LIB / "lightrag_client.py"), *args],
        capture_output=True,
        text=True,
        timeout=60,
    )


def fixture_cli(action: str, key: str = KEY) -> subprocess.CompletedProcess:
    return cli(
        "fixture", action, "--port", str(PORT), "--key", key, "--src", str(SRC),
        "--file-source", FILE_SOURCE, "--state", str(STATE), "--timeout", "5",
        "--workspace", "ws",
    )


def fixture(timeout: int = 5) -> lc.Fixture:
    fx = lc.Fixture(lc.Client(PORT, KEY), FILE_SOURCE, STATE, timeout=timeout, workspace="ws", src=SRC)
    fx.pause = 0.01
    fx.busy_pause = 0.01
    return fx


# --- track_verdict ----------------------------------------------------------

cases = [
    ({"status": "failed"}, "failed"),
    ({"status": "processing", "error": None, "documents": [{"status": "error"}]}, "failed"),
    ({"documents": [{"status": "cancelled"}]}, "failed"),
    ({"status": "Completed"}, "done"),
    ({"pipeline_status": "idle"}, "done"),
    ({"track_status": "finished"}, "done"),
    ({"documents": [{"status": "processed"}, {"status": "indexed"}]}, "done"),
    ({"documents": [{"status": "processed"}, {"status": "pending"}]}, "pending"),
    ({"status": "processing"}, "pending"),
    ({}, "pending"),
    ([], "pending"),
    # The test matches whole JSON strings, so longer keys such as error_msg do not count.
    ({"status": "processing", "error_msg": None, "failed_count": 0}, "pending"),
]
for payload, want in cases:
    got = lc.track_verdict(payload)
    c.expect(got == want, f"track_verdict({payload}) = {got}, want {want}")

# --- ingest (scan and wait) ---------------------------------------------------

def docs(*states: str) -> dict:
    """A v1.5 track_status reply holding documents in these states."""
    return {
        "track_id": "scan_1",
        "documents": [{"status": st, "track_id": "scan_1", "error_msg": None} for st in states],
        "total_count": len(states),
        "status_summary": {f"DocStatus.{st.upper()}": 1 for st in states},
    }


def scan(timeout: int = 5) -> tuple[lc.Scan, list[str]]:
    lines: list[str] = []
    sc = lc.Scan(lc.Client(PORT, KEY), timeout=timeout, out=lines.append)
    sc.pause = 0.01
    return sc, lines


c.expect(lc.doc_counts(docs("processed", "processing", "processed")) == {"processed": 2, "processing": 1},
         "doc_counts should count documents by status")

# v1.5: the scan job runs, its document is processed, then the job completes.
Fake.reset()
Fake.scan_status = [{"status": "running"}, {"status": "running"}, {"status": "completed"}]
Fake.track_reply = [docs(), docs("processing"), docs("processed")]
sc, lines = scan()
got = sc.run()
c.expect(got == "1 document processed", f"v1.5 ingest summary: {got!r}")
c.expect(lines == ["  track scan_1", "  scan=running no documents yet", "  scan=running processing=1",
                   "  scan=completed processed=1"], f"v1.5 progress lines: {lines}")

# v1.5: a scan with no new files completes with an empty track.
Fake.reset()
Fake.scan_status = [{"status": "running"}, {"status": "completed"}]
Fake.track_reply = docs()
got = scan()[0].run()
c.expect(got == "no new files", f"empty v1.5 scan: {got!r}")

# v1.5: the job completes before its documents finish; wait for them.
Fake.reset()
Fake.scan_status = {"status": "completed"}
Fake.track_reply = [docs("processing", "processed"), docs("processed", "processed")]
got = scan()[0].run()
c.expect(got == "2 documents processed", f"documents still processing after completion: {got!r}")

# A failed document or a failed scan job fails the ingest.
for label, scan_status, track in [
    ("failed document", {"status": "running"}, docs("processed", "failed")),
    ("abandoned job", {"status": "abandoned", "message": "owner died"}, docs()),
]:
    Fake.reset()
    Fake.scan_status = scan_status
    Fake.track_reply = track
    try:
        scan()[0].run()
        c.fail(f"{label} should fail the ingest")
    except lc.LightRAGError as e:
        c.expect("failed" in str(e) or "abandoned" in str(e), f"{label} message: {e}")

# LightRAG refuses the scan while busy.
Fake.reset()
Fake.scan_start = {"status": "scanning_skipped_pipeline_busy", "message": "pipeline busy", "track_id": "scan_1"}
try:
    scan()[0].run()
    c.fail("a skipped scan should fail")
except lc.LightRAGError as e:
    c.expect("busy" in str(e), f"skipped scan message: {e}")

# Before v1.5 (no /scan/status): an empty track counts as no new files only once
# the pipeline is idle, and a track whose documents are all done finishes.
Fake.reset()
Fake.track_reply = docs()
Fake.busy = True
try:
    scan(timeout=1)[0].run()
    c.fail("an empty track should keep waiting while the pipeline is busy")
except lc.LightRAGError as e:
    c.expect("timed out" in str(e), f"busy empty track: {e}")
Fake.busy = False
got = scan()[0].run()
c.expect(got == "no new files", f"pre-1.5 empty idle track: {got!r}")
Fake.track_reply = [docs("processing"), docs("processed")]
got = scan()[0].run()
c.expect(got == "1 document processed", f"pre-1.5 processed track: {got!r}")

# Through the CLI: progress on stderr, the summary alone on stdout.
Fake.reset()
Fake.scan_status = {"status": "completed"}
Fake.track_reply = docs("processed")
r = cli("ingest", "--port", str(PORT), "--key", KEY, "--timeout", "5")
c.expect(r.returncode == 0 and r.stdout == "1 document processed\n", f"ingest CLI stdout: {r.returncode} {r.stdout!r}")
c.expect("scan=completed processed=1" in r.stderr, f"ingest CLI progress: {r.stderr!r}")
Fake.scan_status = {"status": "failed", "message": "boom"}
r = cli("ingest", "--port", str(PORT), "--key", KEY, "--timeout", "5")
c.expect(r.returncode == 1 and "boom" in r.stderr, f"failed ingest CLI: {r.returncode} {r.stderr!r}")


# --- fixture through the CLI ------------------------------------------------

Fake.reset()
r = fixture_cli("status")
c.expect(r.returncode == 0 and json.loads(r.stdout)["count"] == 0, f"empty status: {r.returncode} {r.stdout}")

r = fixture_cli("insert", key="wrong")
c.expect(r.returncode == 1 and "401" in r.stderr, f"wrong key should fail with 401: {r.returncode} {r.stderr!r}")

r = fixture_cli("insert")
c.expect(r.returncode == 0, f"insert failed: {r.stderr}")
out = json.loads(r.stdout or "{}")
c.expect(out.get("reused") is False and out.get("doc_id") in Fake.docs, f"insert output: {out}")
state = json.loads(STATE.read_text()) if STATE.is_file() else {}
c.expect(
    state.get("doc_id") == out.get("doc_id") and state.get("workspace") == "ws"
    and state.get("file_source") == FILE_SOURCE,
    f"state after insert: {state}",
)
c.expect("POST /documents/text" in Fake.calls, f"insert never posted: {Fake.calls}")

r = fixture_cli("insert")
out = json.loads(r.stdout or "{}")
c.expect(r.returncode == 0 and out.get("reused") is True, f"second insert should reuse: {r.stdout} {r.stderr}")
c.expect(len(Fake.docs) == 1, f"reuse should not add a document: {Fake.docs}")

r = fixture_cli("delete")
out = json.loads(r.stdout or "{}")
c.expect(r.returncode == 0 and out.get("deleted"), f"delete: {r.stdout} {r.stderr}")
c.expect(not Fake.docs and not STATE.exists(), f"delete left {Fake.docs} / state {STATE.exists()}")

r = fixture_cli("delete")
out = json.loads(r.stdout or "{}")
c.expect(r.returncode == 0 and out.get("already_gone") is True, f"second delete: {r.stdout} {r.stderr}")


# --- fixture in process (short pauses) --------------------------------------

# A leftover copy that never finished is deleted before the new insert.
Fake.reset()
Fake.docs["old"] = {"id": "old", "file_path": FILE_SOURCE, "status": "pending"}
out = fixture().insert()
c.expect("old" not in Fake.docs and out.get("doc_id") in Fake.docs, f"leftover not replaced: {Fake.docs}")
c.expect("DELETE /documents/delete_document" in Fake.calls, f"leftover never deleted: {Fake.calls}")

# A track that reports failure stops the wait.
Fake.reset()
Fake.ingest_status = "processing"
Fake.track_reply = {"status": "processing", "documents": [{"status": "failed"}]}
try:
    fixture().insert()
    c.fail("insert should fail when the track fails")
except lc.LightRAGError as e:
    c.expect("track track-" in str(e) and "failed" in str(e), f"failed-track message: {e}")

# A document that stays pending times out.
Fake.reset()
Fake.ingest_status = "processing"
try:
    fixture(timeout=1).insert()
    c.fail("insert should time out while the document stays processing")
except lc.LightRAGError as e:
    c.expect("timed out" in str(e), f"timeout message: {e}")

# delete retries while LightRAG answers busy, and gives up after eight tries.
Fake.reset()
Fake.docs["d1"] = {"id": "d1", "file_path": FILE_SOURCE, "status": "processed"}
Fake.busy_deletes = 2
out = fixture().delete()
c.expect(out == {"deleted": ["d1"]} and not Fake.docs, f"busy delete: {out} {Fake.docs}")

Fake.reset()
Fake.docs["d1"] = {"id": "d1", "file_path": FILE_SOURCE, "status": "processed"}
Fake.busy_deletes = 8
try:
    fixture().delete()
    c.fail("delete should give up after eight busy answers")
except lc.LightRAGError as e:
    c.expect("stayed busy" in str(e), f"busy message: {e}")

# The document list is read across every page.
Fake.reset()
for i in range(lc.PAGE_SIZE + 5):
    Fake.docs[f"n{i}"] = {"id": f"n{i}", "file_path": f"notes-{i}.md", "status": "processed"}
Fake.docs["mine"] = {"id": "mine", "file_path": FILE_SOURCE, "status": "processed"}
st = fixture().status()
c.expect([d["id"] for d in st["docs"]] == ["mine"], f"second page not read: {st}")
c.expect(Fake.pages == [1, 2], f"pages asked: {Fake.pages}")

# Only documents named for the fixture count.
Fake.reset()
Fake.docs["other"] = {"id": "other", "file_path": "notes.md", "status": "processed"}
Fake.docs["mine"] = {"id": "mine", "file_path": f"inputs/ws/{FILE_SOURCE}", "status": "processed"}
st = fixture().status()
c.expect([d["id"] for d in st["docs"]] == ["mine"], f"status matched {st}")

server.shutdown()
c.finish("lightrag client: ok")
