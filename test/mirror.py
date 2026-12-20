#!/usr/bin/env python3
"""Fake Debian mirror for testing apt-cacher-ng.

Serves /dists/<name>/InRelease for any <name>. Each name has its own published
version (A or B, same size, different content and Last-Modified), so every test
scenario can use a fresh name instead of clearing the cache.

Behaviour that matters for the tests:
  * response headers are delayed (HEADER_DELAY_MS) like a real remote mirror,
    which is what makes parallel requests overlap inside apt-cacher-ng
  * the body trickles out in small chunks so a client can go away mid-transfer
  * Range is honoured; If-Range is honoured in "good" mode and ignored in
    "broken" mode (like some CDNs and proxies)

Control endpoints (not logged):
  GET /_ctl/mode/<good|broken>     switch If-Range handling
  GET /_ctl/set/<name>/<A|B>       publish a version for <name>
  GET /_ctl/log/<name>             requests seen for <name>, one per line:
                                   "<range or -> <if-range or ->"
Requests carrying "X-Test-Direct: 1" (the client reading the expected content)
are not logged.
"""
import http.server
import os
import socketserver
import sys
import threading
import time

SIZE = 150000
HEADER_DELAY = int(os.environ.get("HEADER_DELAY_MS", "50")) / 1000.0
CHUNK, CHUNK_DELAY = 4096, 0.01
VERSIONS = {
    "A": "Mon, 14 Dec 2026 10:00:00 GMT",
    "B": "Tue, 15 Dec 2026 10:00:00 GMT",
}


def body_for(version):
    line = (version * 70 + "\n").encode()
    return (line * (SIZE // len(line) + 1))[:SIZE]


BODIES = {v: body_for(v) for v in VERSIONS}
state = {"mode": "good", "published": {}, "log": {}}
lock = threading.Lock()


class Handler(http.server.BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, fmt, *args):
        pass

    def reply(self, code, text):
        data = text.encode()
        self.send_response(code)
        self.send_header("Content-Type", "text/plain")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        parts = self.path.strip("/").split("/")
        if parts[0] == "_ctl":
            return self.control(parts[1:])
        if len(parts) != 3 or parts[0] != "dists" or parts[2] != "InRelease":
            return self.reply(404, "not found\n")
        name = parts[1]
        rng, if_range = self.headers.get("Range"), self.headers.get("If-Range")
        with lock:
            version = state["published"].get(name, "A")
            broken = state["mode"] == "broken"
            if self.headers.get("X-Test-Direct") != "1":
                state["log"].setdefault(name, []).append(f"{rng or '-'} {if_range or '-'}")
        body, last_mod = BODIES[version], VERSIONS[version]

        time.sleep(HEADER_DELAY)
        if rng and (broken or not if_range or if_range == last_mod):
            start = int(rng.split("=", 1)[1].split("-", 1)[0])
            part = body[start:]
            self.send_response(206)
            self.send_header("Content-Range", f"bytes {start}-{len(body) - 1}/{len(body)}")
        else:
            part = body
            self.send_response(200)
        self.send_header("Last-Modified", last_mod)
        self.send_header("Content-Length", str(len(part)))
        self.send_header("Content-Type", "text/plain")
        self.end_headers()
        try:
            for i in range(0, len(part), CHUNK):
                self.wfile.write(part[i:i + CHUNK])
                self.wfile.flush()
                time.sleep(CHUNK_DELAY)
        except (BrokenPipeError, ConnectionResetError):
            pass

    def control(self, args):
        with lock:
            if len(args) == 2 and args[0] == "mode" and args[1] in ("good", "broken"):
                state["mode"] = args[1]
                return self.reply(200, "ok\n")
            if len(args) == 3 and args[0] == "set" and args[2] in VERSIONS:
                state["published"][args[1]] = args[2]
                return self.reply(200, "ok\n")
            if len(args) == 2 and args[0] == "log":
                return self.reply(200, "".join(l + "\n" for l in state["log"].get(args[1], [])))
        return self.reply(400, "bad control request\n")


class Server(socketserver.ThreadingMixIn, http.server.HTTPServer):
    daemon_threads = True
    allow_reuse_address = True
    request_queue_size = 256


if __name__ == "__main__":
    port = int(sys.argv[1]) if len(sys.argv) > 1 else 80
    print(f"fake mirror listening on :{port}, header delay {HEADER_DELAY * 1000:.0f}ms", flush=True)
    Server(("", port), Handler).serve_forever()
