"""write_atomic: replace a file in one step, for the host-side stack scripts.

The data goes to a temp file beside the target (.NAME.XXXXXXXX.tmp), which is
flushed to disk and renamed over the target, so a reader never sees half a
file and a crash leaves the old one in place. The temp file is removed when
anything fails.

The mode is set on the temp file before any data is written, so a secret is
never readable with a wider mode: `mode` when given, else the existing file's
mode when `keep_mode` is set, else 0644.

coding_roots.py (piped to python on stdin) and project_sources.py (mounted
alone into hermes-webui) cannot import a sibling, so they keep their own copy.
The Bitwarden broker image has its own in broker/atomic.py.
"""

from __future__ import annotations

import os
import stat
import tempfile
from pathlib import Path


def write_atomic(path: Path | str, data: bytes | str, mode: int | None = None,
                 keep_mode: bool = False) -> None:
    path = Path(path)
    if mode is None:
        mode = 0o644
        if keep_mode:
            try:
                mode = stat.S_IMODE(path.stat().st_mode)
            except FileNotFoundError:
                pass
    raw = data.encode("utf-8") if isinstance(data, str) else data
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.", suffix=".tmp")
    try:
        os.fchmod(fd, mode)
        with os.fdopen(fd, "wb") as fh:
            fh.write(raw)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise
