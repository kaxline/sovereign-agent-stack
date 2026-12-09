"""Session export and import for scripts/sessions.sh, run inside the hermes
container (python from /opt/hermes/.venv) as the hermes user.

    sessions_move.py profiles          profile names, one per line
    sessions_move.py export NAME       NAME's sessions as JSON lines on stdout
    sessions_move.py import NAME       JSON lines from stdin into NAME's store
    sessions_move.py manifest          manifest.json from stdin -> TSV lines

NAME is `default` for the store at the Hermes home, or a directory under
profiles/. export uses export_all(include_inactive=True), the shape
`hermes sessions export --format jsonl` writes: every stored row with its
active/compacted flags, so compaction-archived turns come back archived.

Hermes v0.23.3 put the store behind a storage interface (persistence_assembly)
and v0.23.6 took import_sessions off hermes_state.SessionDB. _Store uses that
interface where it exists and SessionDB before it.

import calls import_sessions in batches. One call writes nothing
when any entry in it is invalid or was deleted here, so ids are checked first:
present ids are skipped, ids deleted here are refused, and sessions over
Hermes' per-session limits are reported as too_large. Parents go before their
children, so a child whose parent landed in an earlier batch still attaches.

Titles are unique in a store, and import_sessions inserts them unchanged, so
one clash raises and rolls back the whole call. A session whose title the
target or an earlier session in the import already holds gets the suffix
Hermes' own import paths use, " (<last 12 characters of the id>)", and is
counted as renamed once imported. A batch that still raises is retried one
session at a time, so only the sessions that raise again are failed.

The import's profile line lists every id it read under exactly one of
imported_ids, skipped_ids, refused_ids, too_large_ids, invalid_ids and
failed_ids (a repeated id is also in invalid_ids); renamed_ids is a subset
of imported_ids. export's summary line carries the profile's manifest entry,
which lists the ids it wrote.

Only counts and session ids reach stdout; titles and message text never do.
Anything Hermes prints while working goes to stderr.
"""
import json
import os
import sqlite3
import sys
from pathlib import Path

sys.path.insert(0, "/opt/hermes")

HOME = Path(os.environ.get("HERMES_HOME", "/opt/data"))
# Below Hermes' 25 MB per-call cap: each batch holds the write lock for one
# transaction, and a live gateway waits on it.
BATCH_BYTES = 8 * 1024 * 1024
SUMMARY_TAG = "@@sessions_move "


def _real_stdout():
    """A writer on the original stdout, after pointing fd 1 at stderr so log
    output from Hermes modules can't mix with the data or result lines."""
    fd = os.dup(1)
    os.dup2(2, 1)
    sys.stdout = os.fdopen(1, "w", buffering=1)
    return os.fdopen(fd, "w", encoding="utf-8")


def _db_path(name):
    if name == "default":
        return HOME / "state.db"
    if "/" in name or name in ("", ".", ".."):
        raise SystemExit(f"bad profile name: {name!r}")
    return HOME / "profiles" / name / "state.db"


class _Store:
    """One profile's store: export_all, import_sessions (returning the v0.23.2
    result dict) and the import limits, on whichever API the image has."""

    def __init__(self, path, read_only=False):
        self.path = path
        try:
            import persistence_assembly as pa
        except ImportError:
            pa = None
        if pa is not None:
            from persistence.conversation.sessions import MAX_TITLE_LENGTH
            from persistence.housekeeping import maintenance as m
            self.MAX_TITLE_LENGTH = MAX_TITLE_LENGTH
            self._IMPORT_MAX_SESSIONS = m.IMPORT_MAX_SESSIONS
            self._IMPORT_MAX_TOTAL_MESSAGES = m.IMPORT_MAX_TOTAL_MESSAGES
            self._IMPORT_MAX_SESSION_BYTES = m.IMPORT_MAX_SESSION_BYTES
            self._IMPORT_MAX_MESSAGES_PER_SESSION = m.IMPORT_MAX_MESSAGES_PER_SESSION
            if read_only:
                self._reader = pa.open_persistence_reader(path)
                self._handle = self._reader.__enter__()
            else:
                self._reader = None
                self._handle = pa.open_persistence(pa.profile_scope(home=path.parent))
            self._db = None
        else:
            from hermes_state import SessionDB
            self._db = SessionDB(db_path=path, read_only=read_only)
            for k in ("MAX_TITLE_LENGTH", "_IMPORT_MAX_SESSIONS", "_IMPORT_MAX_TOTAL_MESSAGES",
                      "_IMPORT_MAX_SESSION_BYTES", "_IMPORT_MAX_MESSAGES_PER_SESSION"):
                setattr(self, k, getattr(self._db, k))

    def export_all(self):
        if self._db is not None:
            yield from self._db.export_all(include_inactive=True)
            return
        from hermes_cli.session_export import to_legacy_export_dict
        for export in self._handle.maintenance.export_all(None, include_inactive=True):
            yield to_legacy_export_dict(export)

    def import_sessions(self, sessions):
        if self._db is not None:
            return self._db.import_sessions(sessions)
        res = self._handle.maintenance.import_sessions(sessions)
        out = {"ok": res.ok, "imported": res.imported, "skipped": res.skipped,
               "detached": res.detached, "errors": list(res.errors)}
        if res.ok:
            out.update(imported_ids=list(res.imported_ids), skipped_ids=list(res.skipped_ids))
        return out

    def taken(self, ids):
        """(titles in the store, ids of IDS present, ids of IDS deleted here), read
        on a read-only connection; deleted ids carry a state_meta fence key
        (RETIRED_PREFIX in Hermes' retirement module)."""
        if not self.path.is_file():
            return set(), set(), set()
        conn = sqlite3.connect(f"file:{self.path}?mode=ro", uri=True, timeout=30)
        try:
            titles = {r[0] for r in conn.execute("SELECT title FROM sessions WHERE title IS NOT NULL")}
            present, retired = set(), set()
            for sid in ids:
                if conn.execute("SELECT 1 FROM sessions WHERE id = ? LIMIT 1", (sid,)).fetchone():
                    present.add(sid)
                elif conn.execute("SELECT 1 FROM state_meta WHERE key = ?",
                                  ("gateway.retired_session.v1." + sid,)).fetchone():
                    retired.add(sid)
            return titles, present, retired
        finally:
            conn.close()

    def close(self):
        if self._db is not None:
            self._db.close()
        elif self._reader is not None:
            self._reader.__exit__(None, None, None)
        else:
            self._handle.close()


def _profile_exists(name):
    return name == "default" or (HOME / "profiles" / name).is_dir()


def cmd_profiles():
    names = ["default"]
    root = HOME / "profiles"
    if root.is_dir():
        names += sorted(p.name for p in root.iterdir() if p.is_dir() and not p.name.startswith("."))
    for name in names:
        print(name)


def cmd_export(name):
    out = _real_stdout()
    path = _db_path(name)
    sessions = messages = 0
    ids = []
    if path.is_file():
        db = _Store(path, read_only=True)
        try:
            for row in db.export_all():
                out.write(json.dumps(row, ensure_ascii=False, default=str) + "\n")
                sessions += 1
                messages += len(row.get("messages") or [])
                ids.append(str(row.get("id") or ""))
        finally:
            db.close()
    out.flush()
    # The two counts for sessions.sh to add up, then NAME's manifest entry,
    # which it copies into manifest.json as it is.
    entry = {"name": name, "file": f"{name}.jsonl", "sessions": sessions, "messages": messages,
             "session_ids": ids}
    entry_json = json.dumps(entry, ensure_ascii=False, separators=(",", ":"))
    print(f"{SUMMARY_TAG}{sessions} {messages} {entry_json}", file=sys.stderr)


def _measure(raw):
    # As Hermes' import validation measures it: without `timings`.
    measured = {k: v for k, v in raw.items() if k != "timings"}
    return len(json.dumps(measured, ensure_ascii=False, separators=(",", ":")).encode("utf-8"))


def _parents_first(items):
    """items: [(id, raw)] -> same items, each parent in the payload before its children."""
    by_id = dict(items)
    done, ordered = set(), []

    def visit(sid, trail):
        if sid in done or sid in trail:
            return
        trail.add(sid)
        parent = str(by_id[sid].get("parent_session_id") or "").strip()
        if parent in by_id:
            visit(parent, trail)
        done.add(sid)
        ordered.append((sid, by_id[sid]))

    for sid, _ in items:
        visit(sid, set())
    return ordered


def _free_title(title, sid, taken, max_len):
    """TITLE, or with the id-tail suffix (cut to fit MAX_TITLE_LENGTH, as
    import_moved_session does) when TAKEN already holds it."""
    if not isinstance(title, str) or title not in taken:
        return title
    suffix = f" ({sid[-12:]})"
    renamed = title[:max_len - len(suffix)] + suffix
    if renamed in taken:  # the suffixed title is taken too: fall back to the whole id
        suffix = f" ({sid})"
        renamed = title[:max(0, max_len - len(suffix))] + suffix
    return renamed


def _batches(items, db):
    batch, nbytes, nmsgs = [], 0, 0
    for sid, raw, size in items:
        count = len(raw.get("messages") or [])
        if batch and (len(batch) >= db._IMPORT_MAX_SESSIONS or nbytes + size > BATCH_BYTES
                      or nmsgs + count > db._IMPORT_MAX_TOTAL_MESSAGES):
            yield batch
            batch, nbytes, nmsgs = [], 0, 0
        batch.append((sid, raw))
        nbytes += size
        nmsgs += count
    if batch:
        yield batch


def cmd_import(name):
    out = _real_stdout()
    result = {"phase": "profile", "profile": name, "sessions": 0, "imported": 0, "skipped": 0,
              "detached": 0, "renamed": 0, "refused": 0, "too_large": 0, "invalid": 0, "failed": 0,
              "imported_ids": [], "skipped_ids": [], "refused_ids": [], "too_large_ids": [],
              "invalid_ids": [], "failed_ids": [], "renamed_ids": []}

    def add(kind, sid):
        result[kind] += 1
        if sid:
            result[kind + "_ids"].append(sid)

    if not _profile_exists(name):
        raise SystemExit(f"profile {name} does not exist")
    rows, seen = [], set()
    for line in sys.stdin:
        if not line.strip():
            continue
        result["sessions"] += 1
        try:
            raw = json.loads(line)
            sid = str(raw.get("id") or "").strip() if isinstance(raw, dict) else ""
        except ValueError:
            raw, sid = None, ""
        if not sid or sid in seen:
            add("invalid", sid)
            continue
        seen.add(sid)
        rows.append((sid, raw))

    db = _Store(_db_path(name))
    try:
        pending = []
        taken, present, retired = db.taken([sid for sid, _ in rows])
        for sid, raw in rows:
            if sid in present:
                add("skipped", sid)
            elif sid in retired:
                add("refused", sid)
            else:
                pending.append((sid, raw))
        sized, renamed = [], set()
        for sid, raw in _parents_first(pending):
            title = _free_title(raw.get("title"), sid, taken, db.MAX_TITLE_LENGTH)
            clash = title != raw.get("title")
            if clash:
                raw = {**raw, "title": title}
            try:
                size = _measure(raw)
            except (TypeError, ValueError):
                add("invalid", sid)
                continue
            if (size > db._IMPORT_MAX_SESSION_BYTES
                    or len(raw.get("messages") or []) > db._IMPORT_MAX_MESSAGES_PER_SESSION):
                add("too_large", sid)
                continue
            if isinstance(title, str):
                taken.add(title)
            if clash:
                renamed.add(sid)
            sized.append((sid, raw, size))
        for batch in _batches(sized, db):
            _import_batch(db, batch, result, add, renamed)
    finally:
        db.close()
    out.write(json.dumps(result, separators=(",", ":")) + "\n")
    out.flush()


def _import_batch(db, batch, result, add, renamed=frozenset()):
    """import_sessions on BATCH; entries it rejects as invalid are dropped and
    the rest retried once. A batch of more than one session that raises is
    retried one session at a time. Any other refusal fails the batch. Ids in
    RENAMED that get imported are counted as renamed."""
    for attempt in (1, 2):
        try:
            res = db.import_sessions([raw for _, raw in batch])
        except Exception as exc:  # sqlite lock timeout, a cap we mismeasured, a constraint
            print(f"import batch failed: {type(exc).__name__}", file=sys.stderr)
            if len(batch) > 1:
                for item in batch:
                    _import_batch(db, [item], result, add, renamed)
                return
            for sid, _ in batch:
                add("failed", sid)
            return
        if res.get("ok"):
            for sid in res.get("imported_ids") or []:
                add("imported", sid)
                if sid in renamed:
                    add("renamed", sid)
            for sid in res.get("skipped_ids") or []:  # created here since the id check
                add("skipped", sid)
            result["detached"] += res.get("detached", 0)
            return
        bad = {err["index"] for err in res.get("errors") or [] if isinstance(err, dict) and "index" in err}
        if attempt == 2 or not bad or len(bad) != len(res.get("errors") or []):
            break
        for i in sorted(bad):
            add("invalid", batch[i][0])
        batch = [item for i, item in enumerate(batch) if i not in bad]
        if not batch:
            return
    for sid, _ in batch:
        add("failed", sid)


def cmd_manifest():
    data = json.load(sys.stdin)
    if not isinstance(data, dict) or data.get("format") != "assistant-sessions/1":
        raise SystemExit("not a sessions export manifest")
    for entry in data.get("profiles") or []:
        name, file = str(entry.get("name") or ""), str(entry.get("file") or "")
        if not name or "/" in name or "\t" in name or "/" in file or not file.endswith(".jsonl"):
            raise SystemExit("bad profile entry in manifest")
        print(f"{name}\t{file}\t{int(entry.get('sessions') or 0)}")


def main(argv):
    if argv[:1] == ["profiles"]:
        cmd_profiles()
    elif argv[:1] == ["manifest"]:
        cmd_manifest()
    elif len(argv) == 2 and argv[0] == "export":
        cmd_export(argv[1])
    elif len(argv) == 2 and argv[0] == "import":
        cmd_import(argv[1])
    else:
        raise SystemExit("usage: sessions_move.py profiles|manifest|export NAME|import NAME")


if __name__ == "__main__":
    main(sys.argv[1:])
