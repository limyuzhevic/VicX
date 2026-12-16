#!/usr/bin/env python3
"""Tiny TCP relay 127.0.0.1:8766 -> 127.0.0.1:8765 for the standby
tunnel, so its tunnelmole cmdline (port 8766) is distinct from the
primary fallback tunnel (8765) and kill patterns can't hit both."""
import socket, sys, threading
src, dst = int(sys.argv[1]), int(sys.argv[2])
def pipe(a, b):
    try:
        while True:
            d = a.recv(65536)
            if not d: break
            b.sendall(d)
    except Exception: pass
    finally:
        for s in (a, b):
            try: s.shutdown(socket.SHUT_RDWR)
            except Exception: pass
srv = socket.socket(); srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
srv.bind(("127.0.0.1", src)); srv.listen(64)
while True:
    c, _ = srv.accept()
    try:
        u = socket.create_connection(("127.0.0.1", dst), timeout=10)
    except Exception:
        c.close(); continue
    threading.Thread(target=pipe, args=(c, u), daemon=True).start()
    threading.Thread(target=pipe, args=(u, c), daemon=True).start()
