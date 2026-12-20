#!/usr/bin/env python3
"""Test client for apt-cacher-ng, used by run.sh.

  client.py wait <acng>
  client.py concurrency <acng> [bursts] [parallel]
  client.py resume <acng> <good|broken>
  client.py probe <acng> <good|broken>
  client.py online <acng> [bursts] [parallel]

Every test prints PASS/FAIL lines and exits non-zero if anything failed.
The fake mirror (mirror.py) is expected at http://mirror/.
"""
import collections
import concurrent.futures
import http.client
import sys
import time
import uuid

MIRROR = "mirror"
TIMEOUT = 30
IMS_A = "Mon, 14 Dec 2026 10:00:00 GMT"  # Last-Modified of version A in mirror.py
failures = 0


def result(ok, msg):
    global failures
    if not ok:
        failures += 1
    print(f"  {'PASS' if ok else 'FAIL'}: {msg}", flush=True)


def get(host, port, path, headers=None):
    """GET path from host:port; returns (status, body) or (None, error text)."""
    conn = http.client.HTTPConnection(host, port, timeout=TIMEOUT)
    try:
        conn.request("GET", path, headers=headers or {})
        resp = conn.getresponse()
        return resp.status, resp.read()
    except Exception as exc:  # timeouts, resets, truncated bodies
        return None, f"{type(exc).__name__}: {exc}".encode()
    finally:
        conn.close()


def via_acng(acng, url, headers=None):
    return get(acng, 3142, url, headers)


def mirror_ctl(*args):
    status, body = get(MIRROR, 80, "/_ctl/" + "/".join(args))
    if status != 200:
        sys.exit(f"mirror control request {args} failed: {status} {body!r}")
    return body.decode()


def expected(name):
    return get(MIRROR, 80, f"/dists/{name}/InRelease", {"X-Test-Direct": "1"})[1]


def describe(body):
    counts = collections.Counter(c for c in body.decode(errors="replace") if c != "\n")
    return f"{len(body)} bytes: " + ", ".join(f"{n}x{c!r}" for c, n in counts.most_common(4))


def new_name(prefix):
    return f"{prefix}-{uuid.uuid4().hex[:8]}"


def cmd_wait(acng):
    deadline = time.time() + 90
    while time.time() < deadline:
        status, _ = via_acng(acng, "/acng-report.html")
        if status == 200:
            return
        time.sleep(1)
    sys.exit(f"apt-cacher-ng at {acng}:3142 did not become ready")


def burst(acng, urls, bursts, parallel, want):
    """Fire `parallel` simultaneous requests per URL, `bursts` times; tally outcomes."""
    tally = collections.Counter()
    with concurrent.futures.ThreadPoolExecutor(max_workers=parallel * len(urls)) as pool:
        for _ in range(bursts):
            jobs = [pool.submit(via_acng, acng, u) for u in urls for _ in range(parallel)]
            for url, job in zip([u for u in urls for _ in range(parallel)], jobs):
                status, body = job.result()
                if status == 200 and body == want[url]:
                    tally["ok"] += 1
                elif status is None:
                    tally[f"error ({body.decode()[:60]})"] += 1
                elif status == 200:
                    tally[f"200 with wrong body ({len(body)} of {len(want[url])} bytes)"] += 1
                else:
                    tally[f"HTTP {status}"] += 1
    return tally


def report_tally(tally, total, what):
    result(tally["ok"] == total, f"{what}: {tally['ok']}/{total} correct")
    for outcome, n in tally.most_common():
        if outcome != "ok":
            print(f"        {n:5d} x {outcome}")


def cmd_concurrency(acng, bursts=10, parallel=20):
    bursts, parallel = int(bursts), int(parallel)
    names = [new_name("burst") for _ in range(4)]
    urls = [f"http://{MIRROR}/dists/{n}/InRelease" for n in names]
    want = {u: expected(n) for u, n in zip(urls, names)}
    total = bursts * parallel * len(urls)
    tally = burst(acng, urls, bursts, parallel, want)
    report_tally(tally, total, f"{parallel} parallel clients x {len(urls)} files x {bursts} bursts")


def cmd_online(acng, bursts=10, parallel=20):
    bursts, parallel = int(bursts), int(parallel)
    urls = [
        "http://deb.debian.org/debian/dists/trixie/InRelease",
        "http://deb.debian.org/debian/dists/trixie-updates/InRelease",
        "http://deb.debian.org/debian/dists/bookworm/InRelease",
        "http://security.debian.org/debian-security/dists/trixie-security/InRelease",
    ]
    want = {}
    for u in urls:
        host, path = u[len("http://"):].split("/", 1)
        status, body = get(host, 80, "/" + path)
        if status != 200:
            sys.exit(f"cannot fetch {u} directly: {status}")
        want[u] = body
    total = bursts * parallel * len(urls)
    tally = burst(acng, urls, bursts, parallel, want)
    report_tally(tally, total, f"{parallel} parallel clients x {len(urls)} Debian InRelease files x {bursts} bursts")


def cmd_resume(acng, mode):
    """apt-style conditional requests leave a partial file; the mirror then changes."""
    mirror_ctl("mode", mode)
    name = new_name(f"resume-{mode}")
    url = f"http://{MIRROR}/dists/{name}/InRelease"
    for i in (1, 2):
        status, _ = via_acng(acng, url, {"If-Modified-Since": IMS_A})
        result(status == 304, f"conditional request {i} answered 304 (got {status})")
    mirror_ctl("set", name, "B")
    status, body = via_acng(acng, url)
    want = expected(name)
    result(status == 200 and body == want,
           f"after the mirror changed, client got the new version ({status}, {describe(body)})")
    status, body = via_acng(acng, url)
    result(status == 200 and body == want, f"cached copy is the new version too ({status}, {describe(body)})")


def cmd_probe(acng, mode):
    """Complete cached copy, then refresh unchanged, then refresh after a change."""
    mirror_ctl("mode", mode)
    name = new_name(f"probe-{mode}")
    url = f"http://{MIRROR}/dists/{name}/InRelease"
    status, body = via_acng(acng, url)
    result(status == 200 and body == expected(name), f"initial fetch ({status}, {describe(body)})")

    status, body = via_acng(acng, url)
    result(status == 200 and body == expected(name), f"refresh of unchanged file ({status}, {describe(body)})")
    log = mirror_ctl("log", name).splitlines()
    result(len(log) == 2 and log[1].startswith(f"bytes={len(body) - 1}-"),
           f"unchanged refresh used the 1-byte probe (mirror saw: {log[1:] or 'nothing'})")

    mirror_ctl("set", name, "B")
    status, body = via_acng(acng, url)
    result(status == 200 and body == expected(name), f"refresh after the mirror changed ({status}, {describe(body)})")


if __name__ == "__main__":
    if len(sys.argv) < 3:
        sys.exit(__doc__)
    cmd, args = sys.argv[1], sys.argv[2:]
    {"wait": cmd_wait, "concurrency": cmd_concurrency, "online": cmd_online,
     "resume": cmd_resume, "probe": cmd_probe}[cmd](*args)
    sys.exit(1 if failures else 0)
