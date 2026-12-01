#!/usr/bin/env python3
"""scripts/lib/atomic_write.py: the mode rules, str and bytes data, and that a
failed write leaves the old file and no temp file behind.

    python3 scripts/test-atomic-write.py
"""

from __future__ import annotations

import os
import stat
import sys
import tempfile
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts" / "lib"))
from atomic_write import write_atomic  # noqa: E402
from testkit import expect  # noqa: E402


def mode(path: Path) -> int:
    return stat.S_IMODE(path.stat().st_mode)


def main() -> int:
    with tempfile.TemporaryDirectory() as tmp:
        d = Path(tmp)

        new = d / "sub" / "new.json"
        write_atomic(new, "{}\n")
        expect(new.read_text() == "{}\n", "str data written, parent created")
        expect(mode(new) == 0o644, f"a new file gets 0644 (got {oct(mode(new))})")

        secret = d / "secret"
        write_atomic(secret, b"\x00key", 0o600)
        expect(secret.read_bytes() == b"\x00key", "bytes data written as is")
        expect(mode(secret) == 0o600, "a given mode is set")

        kept = d / "kept.json"
        kept.write_text("old\n")
        os.chmod(kept, 0o640)
        write_atomic(kept, "new\n", keep_mode=True)
        expect(kept.read_text() == "new\n" and mode(kept) == 0o640, "keep_mode keeps the existing mode")

        write_atomic(d / "fresh", "x", keep_mode=True)
        expect(mode(d / "fresh") == 0o644, "keep_mode on a new file gives 0644")

        failing = d / "failing.json"
        failing.write_text("intact\n")
        with mock.patch("atomic_write.os.replace", side_effect=OSError("disk full")):
            try:
                write_atomic(failing, "half")
                expect(False, "a failed replace raises")
            except OSError:
                pass
        expect(failing.read_text() == "intact\n", "a failed write leaves the old file")
        leftovers = [p.name for p in d.iterdir() if p.name.endswith(".tmp")]
        expect(not leftovers, f"no temp file left behind (found {leftovers})")
    print("ok: atomic_write")
    return 0


if __name__ == "__main__":
    sys.exit(main())
