"""Stand-in for a project's `node_modules/.bin/vite`.

Real Vite 8.4.6 is run by tests/live/test_vite.py. This copies what preview relies on there: the
arguments, one process that serves and stays in its group, and a 403 for unknown hostnames.

It writes `server.pid` and `child.pid` to its working folder, adds a line to `launches`, and ends
by itself after two minutes, so a failing test can't leave it behind. A file named `mode` changes
how it behaves.
"""

import argparse
import os
import signal
import subprocess
import sys
import threading
from http.server import BaseHTTPRequestHandler
from pathlib import Path
from socketserver import ThreadingTCPServer

LIFETIME = 120


class Server(ThreadingTCPServer):
    """Not http.server's own class: that looks up its hostname first, which can take seconds."""

    allow_reuse_address = True
    daemon_threads = True


class Handler(BaseHTTPRequestHandler):
    def do_GET(self) -> None:
        hostname = self.headers["Host"].partition(":")[0]
        allowed = os.environ.get("__VITE_ADDITIONAL_SERVER_ALLOWED_HOSTS", "").split(",")
        self.send_response(200 if hostname in ("127.0.0.1", *allowed) else 403)
        self.end_headers()
        self.wfile.write(b"stand-in page")


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--host", required=True)
    parser.add_argument("--port", type=int, required=True)
    parser.add_argument("--strictPort", action="store_true", required=True)
    args = parser.parse_args()
    mode = Path("mode").read_text() if Path("mode").exists() else ""
    lifetime = threading.Timer(LIFETIME, os._exit, [1])
    lifetime.daemon = True
    lifetime.start()
    child = subprocess.Popen(["/bin/sleep", str(LIFETIME)])
    Path("child.pid").write_text(str(child.pid))
    Path("server.pid").write_text(str(os.getpid()))
    with Path("launches").open("a") as launches:
        launches.write(f"{os.getpid()}\n")
    print("stand-in vite: starting", flush=True)
    if mode == "exits":
        sys.exit("stand-in vite: broken config")
    if mode == "silent":
        signal.pause()
    everywhere = "0.0.0.0"  # noqa: S104 - the mistake that preview must catch
    server = Server((everywhere if mode == "exposed" else args.host, args.port), Handler)
    if mode == "exposed on another port":
        extra = Server((everywhere, 0), Handler)
        print(f"also on {extra.server_address[1]}", flush=True)
    server.serve_forever()


if __name__ == "__main__":
    main()
