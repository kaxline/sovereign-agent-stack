#!/usr/bin/env python3
"""Forward container localhost:PORT to host.docker.internal:PORT.

Buzz communities are keyed by URL host. Hermes must keep BUZZ_RELAY_URL as
ws://localhost:3000 (same community as Desktop), but Docker's localhost is not
the host relay — so we proxy loopback to host.docker.internal.

Each client gets its own upstream connection, so the proxy starts whether or
not the relay is up yet.
"""
from __future__ import annotations

import os
import select
import socket
import threading

LISTEN_HOST = os.environ.get("BUZZ_LOCAL_PROXY_LISTEN", "127.0.0.1")
LISTEN_PORT = int(os.environ.get("BUZZ_LOCAL_PROXY_PORT", "3000"))
UPSTREAM_HOST = os.environ.get("BUZZ_LOCAL_PROXY_UPSTREAM", "host.docker.internal")
UPSTREAM_PORT = LISTEN_PORT


def _pipe(src: socket.socket, dst: socket.socket) -> None:
    try:
        while True:
            r, _, _ = select.select([src], [], [], 60.0)
            if not r:
                continue
            data = src.recv(65536)
            if not data:
                break
            dst.sendall(data)
    except OSError:
        pass
    finally:
        try:
            src.shutdown(socket.SHUT_RD)
        except OSError:
            pass
        try:
            dst.shutdown(socket.SHUT_WR)
        except OSError:
            pass


def _handle(client: socket.socket) -> None:
    upstream = None
    try:
        upstream = socket.create_connection((UPSTREAM_HOST, UPSTREAM_PORT), timeout=5)
        t1 = threading.Thread(target=_pipe, args=(client, upstream), daemon=True)
        t2 = threading.Thread(target=_pipe, args=(upstream, client), daemon=True)
        t1.start()
        t2.start()
        t1.join()
        t2.join()
    except OSError:
        pass
    finally:
        try:
            client.close()
        except OSError:
            pass
        if upstream is not None:
            try:
                upstream.close()
            except OSError:
                pass


def main() -> None:
    srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    srv.bind((LISTEN_HOST, LISTEN_PORT))
    srv.listen(128)
    print(
        f"buzz-localhost-proxy listening on {LISTEN_HOST}:{LISTEN_PORT} "
        f"→ {UPSTREAM_HOST}:{UPSTREAM_PORT}",
        flush=True,
    )
    while True:
        client, _ = srv.accept()
        threading.Thread(target=_handle, args=(client,), daemon=True).start()


if __name__ == "__main__":
    main()
