"""Stand-in for a project's `node_modules/.bin/vite`, and for `next`.

The real ones are run by tests/live. This copies what preview relies on there: the arguments, one
process that serves and stays in its group, and Vite's 403 for unknown hostnames. In a project with
a next.config.js it copies Next.js 16.5.3 instead, whose dev server answers 403 to requests for
`/_next` when the hostname in Origin is another one than its own and isn't in that file.

It writes `server.pid`, `child.pid` and its environment to its working folder, adds a line to
`launches` and `requests`, and ends by itself after two minutes, so a failing test can't leave it
behind. A file named `mode` changes how it behaves.
"""

import argparse
import json
import os
import signal
import subprocess
import sys
import threading
from http.server import BaseHTTPRequestHandler
from pathlib import Path
from socketserver import ThreadingTCPServer
from urllib.parse import urlsplit

LIFETIME = 120


class Server(ThreadingTCPServer):
    """Not http.server's own class: that looks up its hostname first, which can take seconds."""

    allow_reuse_address = True
    daemon_threads = True


class Handler(BaseHTTPRequestHandler):
    def do_GET(self) -> None:
        with Path("requests").open("a") as requests:
            requests.write(f"{self.path}\n")
        self.send_response(self._status())
        self.end_headers()
        self.wfile.write(b"stand-in page")

    def _status(self) -> int:
        if Path("mode").exists() and Path("mode").read_text() == "refuses everyone":
            return 403
        next_config = Path("next.config.js")
        if next_config.exists():
            if not self.path.startswith("/_next/"):
                return 200
            origin = urlsplit(self.headers.get("Origin", "http://127.0.0.1")).hostname or ""
            return 404 if origin == "127.0.0.1" or origin in next_config.read_text() else 403
        hostname = self.headers["Host"].partition(":")[0]
        allowed = os.environ.get("__VITE_ADDITIONAL_SERVER_ALLOWED_HOSTS", "").split(",")
        return 200 if hostname in ("127.0.0.1", *allowed) else 403


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("subcommand", nargs="?", choices=["dev"])
    parser.add_argument("--host", "--hostname", required=True)
    parser.add_argument("--port", type=int, required=True)
    parser.add_argument("--strictPort", action="store_true")
    args = parser.parse_args()
    if not args.subcommand and not args.strictPort:
        parser.error("without --strictPort, Vite would move to another port")
    mode = Path("mode").read_text() if Path("mode").exists() else ""
    child = subprocess.Popen(["/bin/sleep", str(LIFETIME)])
    Path("child.pid").write_text(str(child.pid))
    Path("server.pid").write_text(str(os.getpid()))
    Path("environment.json").write_text(json.dumps(dict(os.environ)))
    with Path("launches").open("a") as launches:
        launches.write(f"{os.getpid()}\n")
    print("stand-in vite: starting", flush=True)
    if mode == "exits":
        sys.exit("stand-in vite: broken config")
    if mode == "prints its password":
        sys.exit(f"can't connect with {os.environ['PASSWORD']}")
    if mode == "daemon":
        # The parent leaves once the child, in a session of its own, listens on the port.
        server = Server((args.host, args.port), Handler)
        if os.fork():
            os._exit(0)
        os.setsid()
        Path("server.pid").write_text(str(os.getpid()))
    end = threading.Timer(LIFETIME, os._exit, [1])
    end.daemon = True
    end.start()
    if mode == "silent":
        signal.pause()
    everywhere = "0.0.0.0"  # noqa: S104 - the mistake that preview must catch
    if mode != "daemon":
        server = Server((everywhere if mode == "exposed" else args.host, args.port), Handler)
    if mode == "exposed on another port":
        extra = Server((everywhere, 0), Handler)
        print(f"also on {extra.server_address[1]}", flush=True)
    server.serve_forever()


if __name__ == "__main__":
    main()
