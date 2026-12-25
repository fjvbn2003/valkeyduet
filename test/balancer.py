#!/usr/bin/env python3
# SPDX-License-Identifier: MIT-0
"""Clients, stopwatches and stand-ins for test/routing.sh.

probe.py reaches Valkey inside the container. The clients here connect the way
an application does: over TCP, through the balancer.

  balancer.py fill SRC DST "OLD=>NEW*COUNT"...  copy an example, replacing addresses and ports, each exactly COUNT times
  balancer.py answer SECONDS PATH CODE A         poll PATH on the `serve` at A (HOST:PORT) until it answers CODE
  balancer.py answers SECONDS PATH WANT A B      poll PATH on the `serve` at A and B until a, b, none or both answer 200
  balancer.py until SECONDS KIND WANT PORT       new KIND (write or read) connections until each one ends as WANT
  balancer.py clients PORT LOG                   one new writing connection after another, logged until LOG.stop exists
  balancer.py hold PORT LOG                      one connection that stays open and writes, logged until it is closed
  balancer.py moved LOG SINCE OLD NEW            when the writes in a `clients` log moved from OLD to NEW
  balancer.py accepted LOG SINCE                 how many writes a `clients` log accepted after SINCE
  balancer.py event LOG SINCE WORD SECONDS       wait for a line of a `hold` log
  balancer.py role PORT FILE                     stand-in for `serve`: answers every GET with the status in FILE
  balancer.py holders NS_A NS_B ADDRESS LOG      which network namespace has ADDRESS, logged until LOG.stop exists
  balancer.py holder LOG SINCE WANT SECONDS      wait until the last line of a `holders` log is WANT

Times are milliseconds since the epoch in the logs and since SINCE in the output.
Exit status 1 means that it did not happen; the output then says what was seen.
"""
import collections
import http.client
import http.server
import os
import socket
import subprocess
import sys
import time

# The addresses that test/lib.sh announces for the two nodes. They tell which node a balancer chose.
NODES = {"10.94.0.11": "a", "10.94.0.12": "b"}
STEADY = 3                  # seconds a result has to stay before it counts


def ms():
    return int(time.time() * 1000)


def endpoint(text):
    host, port = text.rsplit(":", 1)
    return host.strip("[]"), int(port)


# ---------------------------------------------------------------- examples

def fill(text, changes):
    """TEXT with every "OLD=>NEW*COUNT" applied. Another number of hits means the example changed."""
    for change in changes:
        old, rest = change.split("=>", 1)
        new, count = rest.rsplit("*", 1)
        if text.count(old) != int(count):
            raise ValueError("%r is in the example %d times, not %s" % (old, text.count(old), count))
        text = text.replace(old, new)
    return text


def cmd_fill(source, target, *changes):
    with open(source, encoding="utf-8") as f:
        text = f.read()
    try:
        text = fill(text, changes)
    except ValueError as e:
        print("%s: %s" % (source, e))
        return 1
    with open(target, "w", encoding="utf-8") as f:
        f.write(text)
    return 0


# ---------------------------------------------------------------- HTTP answers

def status(address, path):
    host, port = endpoint(address)
    c = http.client.HTTPConnection(host, port, timeout=3)
    try:
        c.request("GET", path)
        return c.getresponse().status
    except (OSError, http.client.HTTPException):
        return 0
    finally:
        c.close()


def cmd_answer(seconds, path, code, address):
    t0 = time.monotonic()
    while True:
        got = status(address, path)
        if got == int(code):
            print(int((time.monotonic() - t0) * 1000))
            return 0
        if time.monotonic() - t0 > float(seconds):
            print("%s answered %s, 0 is no answer" % (path, got))
            return 1
        time.sleep(0.05)


def cmd_answers(seconds, path, want, a, b):
    t0 = time.monotonic()
    while True:
        got = status(a, path), status(b, path)
        # 0 is no answer at all: a `serve` that died must not pass for one that says 503.
        name = {(200, 503): "a", (503, 200): "b", (503, 503): "none", (200, 200): "both"}.get(got)
        if name == want:
            print(int((time.monotonic() - t0) * 1000))
            return 0
        if time.monotonic() - t0 > float(seconds):
            print("%s answered %s (A) and %s (B), 0 is no answer" % ((path,) + got))
            return 1
        time.sleep(0.05)


# ---------------------------------------------------------------- Valkey clients

class Client:
    """One connection to PORT on 127.0.0.1, or to HOST:PORT. Every failure is an OSError; ConnectionError when the other side closed it."""

    def __init__(self, port, timeout=1.0):
        address = endpoint(port) if ":" in port else ("127.0.0.1", int(port))
        self.sock = socket.create_connection(address, timeout)
        self.file = self.sock.makefile("rb")

    def ask(self, *words):
        parts = [str(w).encode() for w in words]
        self.sock.sendall(b"*%d\r\n" % len(parts) + b"".join(b"$%d\r\n%s\r\n" % (len(p), p) for p in parts))
        return self.reply()

    def reply(self):
        line = self.file.readline()
        if not line.endswith(b"\r\n"):
            raise ConnectionResetError("closed")
        kind, rest = line[:1], line[1:-2].decode("utf-8", "replace")
        if kind == b"$":
            return None if rest == "-1" else self.file.read(int(rest) + 2)[:-2].decode("utf-8", "replace")
        if kind == b"*":
            return [self.reply() for _ in range(int(rest))]
        return "-" + rest if kind == b"-" else rest

    def close(self):
        self.file.close()
        self.sock.close()

    def node(self):
        """Log in and return which node this is."""
        user, password = os.environ["VALKEYDUET_TEST_LOGIN"].split(":", 1)
        got = self.ask("AUTH", user, password)
        if got != "OK":
            raise ValueError("login: %s" % got)
        return NODES[self.ask("CONFIG", "GET", "replica-announce-ip")[1]]


def attempt(port, kind):
    """How one new connection ends: a or b (the node that did the work), a:READONLY, closed, refused or timeout."""
    c = None
    try:
        c = Client(port)
        node = c.node()
        got = c.ask("SET", "routing:probe", ms()) if kind == "write" else c.ask("GET", "routing:probe")
        return node + ":" + got[1:].split(" ")[0] if got and got.startswith("-") else node
    except socket.timeout:
        return "timeout"
    except ConnectionRefusedError:
        return "refused"
    except OSError:
        return "closed"
    except (ValueError, KeyError, IndexError, TypeError) as e:
        return "unexpected:%s" % str(e).replace(" ", "_")[:60]
    finally:
        if c:
            c.close()


def cmd_until(seconds, kind, want, port):
    t0 = time.monotonic()
    since, seen = None, collections.Counter()
    while True:
        began = time.monotonic()
        got = attempt(port, kind)
        seen[got] += 1
        since = (since or began) if got == want else None
        if since and time.monotonic() - since >= STEADY:
            print(int((since - t0) * 1000))
            return 0
        if not since and time.monotonic() - t0 > float(seconds):
            print("wanted %s, saw %s, the last was %s" % (want, tally(seen), got))
            return 1
        time.sleep(0.05)


def tally(counter):
    return ", ".join("%s %d times" % pair for pair in sorted(counter.items())) or "nothing"


def cmd_clients(port, log):
    with open(log, "w", buffering=1) as f:
        while not os.path.exists(log + ".stop"):
            began = ms()
            got = attempt(port, "write")
            f.write("%d %d %s\n" % (began, ms(), got))
            time.sleep(0.02)
    return 0


def cmd_hold(port, log):
    with open(log, "w", buffering=1) as f:
        try:
            c = Client(port, 10)                    # a switch holds writes for a moment
            f.write("%d open %s\n" % (ms(), c.node()))
            said = None
            while True:
                got = c.ask("SET", "routing:held", ms()).split(" ")[0]
                if got != said:
                    said = got
                    f.write("%d write %s\n" % (ms(), got))
                # Nothing is due now, so the end of the stream here is the other side closing.
                c.sock.settimeout(0.5)
                try:
                    if not c.sock.recv(1):
                        raise ConnectionResetError("closed")
                except socket.timeout:
                    c.sock.settimeout(10)
        except socket.timeout:
            f.write("%d timeout\n" % ms())
        except OSError:
            f.write("%d closed\n" % ms())
        except (ValueError, KeyError, IndexError, TypeError, AttributeError) as e:
            f.write("%d unexpected %s\n" % (ms(), e))
    return 0


def read_clients(log, since):
    rows = []
    with open(log) as f:
        for line in f:
            part = line.split()
            if line.endswith("\n") and len(part) == 3 and int(part[1]) >= int(since):
                rows.append((int(part[0]), int(part[1]), part[2]))
    return rows


def moved(rows, since, old, new):
    """(True, a sentence) if the accepted writes went from OLD to NEW and never back."""
    since = int(since)
    first = next((r for r in rows if r[2] == new), None)
    if not first:
        return False, "no write was accepted by %s; saw %s" % (new, tally(collections.Counter(r[2] for r in rows)))
    late = [r for r in rows if r[2] == old and r[0] > first[1]]
    if late:
        return False, "%s accepted %d writes after %s had accepted one" % (old, len(late), new)
    before = [r for r in rows if r[2] == old]
    last = before[-1][1] if before else since
    between = collections.Counter(r[2] for r in rows if r[1] > last and r[1] < first[1])
    return True, ("last write accepted by %s at %+d ms, first by %s at %+d ms, gap %d ms; new connections in between: %s"
                  % (old, last - since, new, first[1] - since, first[1] - last, tally(between)))


def cmd_moved(log, since, old, new):
    good, text = moved(read_clients(log, since), since, old, new)
    print(text)
    return 0 if good else 1


def cmd_accepted(log, since):
    rows = read_clients(log, since)
    seen = collections.Counter(r[2] for r in rows if r[0] >= int(since))
    print("%d accepted of %d (%s)" % (seen["a"] + seen["b"], sum(seen.values()), tally(seen)))
    return 0 if sum(seen.values()) and not seen["a"] + seen["b"] else 1


def cmd_event(log, since, word, seconds):
    end = time.monotonic() + float(seconds)
    text = ""
    while True:
        if os.path.exists(log):
            with open(log) as f:
                text = f.read()
            for line in text.splitlines():
                when, what = line.split(" ", 1)
                if what == word and int(when) >= int(since):
                    print(int(when) - int(since))
                    return 0
        if time.monotonic() > end:
            print("no '%s' in: %s" % (word, "; ".join(text.splitlines()[-4:]) or "nothing"))
            return 1
        time.sleep(0.05)


# ---------------------------------------------------------------- keepalived

def cmd_role(port, path):
    class Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            with open(path) as f:
                code = 200 if f.read().strip() == "200" and self.path == "/primary" else 503
            self.send_response(code)
            self.send_header("Content-Length", "0")
            self.end_headers()

        def log_message(self, *_):
            pass
    # Every address, so that the other namespace can be reached to prove that a cut is a cut.
    http.server.HTTPServer(("0.0.0.0", int(port)), Handler).serve_forever()


def cmd_holders(ns_a, ns_b, address, log):
    names = {(True, False): "a", (False, True): "b", (False, False): "none", (True, True): "both"}
    end = time.monotonic() + 900
    with open(log, "w", buffering=1) as f:
        while not os.path.exists(log + ".stop") and time.monotonic() < end:
            has = []
            for ns in (ns_a, ns_b):
                out = subprocess.run(["ip", "-n", ns, "-4", "-o", "addr", "show"],
                                     stdout=subprocess.PIPE, stderr=subprocess.PIPE, universal_newlines=True)
                if out.returncode:
                    f.write("%d error %s\n" % (ms(), out.stderr.strip().replace("\n", " ")))
                    return 1
                has.append(" " + address + "/" in out.stdout)
            f.write("%d %s\n" % (ms(), names[tuple(has)]))
            time.sleep(0.05)
    return 0


def read_holders(log, since=0):
    with open(log) as f:
        rows = [line.split(" ", 1) for line in f if line.endswith("\n")]
    return [(int(t), what.strip()) for t, what in rows if int(t) >= int(since)]


def cmd_holder(log, since, want, seconds):
    end = time.monotonic() + float(seconds)
    while True:
        rows = read_holders(log, since)
        if rows and rows[-1][1] == want:
            streak = rows[-1][0]
            for when, what in reversed(rows):
                if what != want:
                    break
                streak = when
            if rows[-1][0] - streak >= STEADY * 1000:
                before = [r for r in rows if r[0] < streak]
                changes = [w for i, (_, w) in enumerate(before) if i == 0 or before[i - 1][1] != w]
                none = [t for t, w in before if w == "none"]
                print("%d ms (before that: %s; on neither side for %d ms)"
                      % (streak - int(since), " ".join(changes) or "no change", streak - none[0] if none else 0))
                return 0
        if time.monotonic() > end + STEADY:
            stale = "" if rows and ms() - rows[-1][0] < 3000 else " (the monitor stopped)"
            print("wanted %s, the last lines are: %s%s" % (want, " ".join(w for _, w in rows[-5:]) or "none", stale))
            return 1
        time.sleep(0.1)


def main(args):
    commands = {name[4:]: f for name, f in globals().items() if name.startswith("cmd_")}
    if not args or args[0] not in commands:
        print(__doc__)
        return 2
    return commands[args[0]](*args[1:])


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
