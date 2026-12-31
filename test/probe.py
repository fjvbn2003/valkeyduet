#!/usr/bin/env python3
# SPDX-License-Identifier: MIT-0
"""Clients and stopwatches for test/scenarios.sh.

The shell cannot time anything shorter than starting a process, and macOS has
no `date +%N`, so everything that needs a clock or a client that keeps its
connection lives here. Like the tool itself, it reaches Valkey only through
valkey-cli inside the node's container.

  probe.py now                                  milliseconds since the epoch
  probe.py lag A B N                            N writes on A; time until each is readable on B, and until WAIT 1 returns
  probe.py until NODE SECONDS EXPECT CMD...     poll CMD on NODE until it prints EXPECT; prints elapsed ms
  probe.py info NODE FIELD                      one field of INFO
  probe.py load ...                             a writing client that logs what was acknowledged (see --help)
  probe.py present NODE PREFIX ACKFILE          how many acknowledged keys NODE holds
"""
import argparse
import json
import os
import re
import statistics
import subprocess
import sys
import threading
import time
import uuid

CT = os.environ.get("VALKEYDUET_RUNTIME", "docker")


class S:
    """valkey-cli on node a or b as the local admin, kept open."""

    def __init__(self, node):
        self.node = node
        run = os.environ.get("VALKEYDUET_TEST_RUN", "")
        if not re.fullmatch(r"vd-[a-f0-9]{24}", run) or node not in ("a", "b"):
            sys.exit("Run the probe through test/lib.sh using the current test pair.")
        self.p = subprocess.Popen([CT, "exec", "-i", run + "-" + node, "sh", "/etc/valkeyduet/cli.sh", "local"],
                                  stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)

    def send(self, text):
        self.p.stdin.write(text.encode())
        self.p.stdin.flush()

    def line(self):
        ln = self.p.stdout.readline()
        if not ln:
            raise EOFError(self.node)
        return ln.decode("utf-8", "replace").rstrip("\n")

    def replies(self, text):
        """Send commands and yield every non-empty output line up to an end mark.

        Replies are not counted by lines: in its plain output mode valkey-cli prints an empty line
        after an error reply, and a client that assumes one line per reply slips out of step.
        """
        mark = "vd" + uuid.uuid4().hex
        self.send(text + "ECHO " + mark + "\n")
        while True:
            ln = self.line()
            if ln == mark:
                return
            if ln:
                yield ln

    def one(self, cmd):
        """A command whose reply is one line."""
        got = list(self.replies(cmd + "\n"))
        return got[0] if got else ""

    def ask(self, cmd):
        """A command with a reply of any length."""
        return "\n".join(self.replies(cmd + "\n"))

    def close(self):
        try:
            self.p.stdin.close()
            self.p.wait(timeout=3)
        except Exception:
            self.p.kill()


def now_ms():
    return time.time() * 1000


def cmd_now(a):
    print(int(now_ms()))


def cmd_info(a):
    s = S(a.node)
    for ln in s.ask("INFO").splitlines():
        if ln.startswith(a.field + ":"):
            print(ln.split(":", 1)[1].strip())
            return 0
    return 1


def cmd_until(a):
    """Poll until the command prints EXPECT. A client that dies (node down) is started again."""
    t0 = time.monotonic()
    s = None
    while True:
        try:
            s = s or S(a.node)
            # `docker exec` right after a restart was once seen to never answer. Then start another client.
            silent = threading.Timer(10, s.p.kill)
            silent.start()
            try:
                got = s.ask(" ".join(a.cmd))
            finally:
                silent.cancel()
            if got == a.expect:
                print(int((time.monotonic() - t0) * 1000))
                return 0
        except (EOFError, OSError):
            s = None
            time.sleep(0.05)
        if time.monotonic() - t0 > a.seconds:
            print(int((time.monotonic() - t0) * 1000))
            return 1
        time.sleep(0.002)


def cmd_lag(a):
    src, dst = S(a.src), S(a.dst)
    src.one("PING")
    dst.one("PING")
    seen, acked = [], []
    for i in range(a.n):
        tok = uuid.uuid4().hex
        t0 = time.monotonic()
        src.one("SET vd:lag " + tok)
        while dst.one("GET vd:lag") != tok:
            if time.monotonic() - t0 > 10:
                print(json.dumps({"error": "write %d not seen on %s within 10 s" % (i, a.dst)}))
                return 1
        seen.append((time.monotonic() - t0) * 1000)
        t0 = time.monotonic()
        src.one("SET vd:lag " + tok)
        n = src.one("WAIT 1 10000")
        acked.append((time.monotonic() - t0) * 1000)
        if n != "1":
            print(json.dumps({"error": "WAIT returned %s" % n}))
            return 1
    t0 = time.monotonic()
    for i in range(a.n):
        src.one("PING")
    ping = (time.monotonic() - t0) * 1000 / a.n
    src.one("DEL vd:lag")

    def summary(v):
        return {"median": round(statistics.median(v), 2), "min": round(min(v), 2), "max": round(max(v), 2)}
    print(json.dumps({"n": a.n, "readable_on_replica_ms": summary(seen), "set_plus_wait1_ms": summary(acked),
                      "one_round_trip_ms": round(ping, 2)}))
    return 0


def cmd_load(a):
    """Write PREFIX1, PREFIX2, ... one after another and log every acknowledged write.

    An acknowledged write is one whose reply was OK and, with --wait-ms, whose WAIT 1 returned 1.
    --follow: on an error try the other node, the way a client with both addresses would.
    --pipeline K: send K writes before reading the K replies.
    """
    nodes = [a.node, "b" if a.node == "a" else "a"]
    sess = {}

    def s(n):
        if n not in sess:
            sess[n] = S(n)
        return sess[n]

    cur = 0
    t_start = time.monotonic()
    wall0 = now_ms()
    acks, errors, unconfirmed = [], [], 0
    first_error = first_error_at = None
    seq = 0
    ack_f = open(a.out, "w")
    ev_f = open(a.out + ".events", "w")

    def event(text):
        ev_f.write("%.1f %s\n" % ((time.monotonic() - t_start) * 1000, text))

    def ack(i):
        t = (time.monotonic() - t_start) * 1000
        acks.append(t)
        ack_f.write("%d %.1f %s\n" % (i, t, nodes[cur]))

    val = "x" * a.value_size if a.value_size else None
    stop = False
    while not stop and time.monotonic() - t_start < a.seconds and (not a.count or seq < a.count):
        if a.pipeline > 1:
            batch = list(range(seq + 1, seq + 1 + a.pipeline))
            left = list(batch)
            try:
                for r in s(nodes[cur]).replies("".join("SET %s%d %s\n" % (a.prefix, i, val or i) for i in batch)):
                    i = left.pop(0)
                    if r == "OK":
                        ack(i)
                    else:
                        errors.append(r)
                        if first_error is None:
                            first_error, first_error_at = r, round((time.monotonic() - t_start) * 1000, 1)
                        stop = True
            except (EOFError, OSError):
                event("connection to %s lost" % nodes[cur])
                errors.append("connection lost")
                first_error = first_error or "connection lost"
                stop = True
            seq = batch[-1]
            continue
        seq += 1
        while True:
            try:
                r = s(nodes[cur]).one("SET %s%d %s" % (a.prefix, seq, val or seq))
                if r == "OK" and a.wait_ms:
                    w = s(nodes[cur]).one("WAIT 1 %d" % a.wait_ms)
                    if w != "1":
                        unconfirmed += 1
                        r = "UNCONFIRMED (WAIT returned %s)" % w
            except (EOFError, OSError):
                sess.pop(nodes[cur], None)
                r = "connection lost"
            if r == "OK":
                ack(seq)
                break
            if not errors or errors[-1] != r:
                event("%s: %s" % (nodes[cur], r))
            errors.append(r)
            if first_error is None:
                first_error, first_error_at = r, round((time.monotonic() - t_start) * 1000, 1)
            if a.follow:
                cur = 1 - cur
                time.sleep(0.001)
                if time.monotonic() - t_start > a.seconds + 30:
                    stop = True
                    break
                continue
            if r == "connection lost" or a.stop_on_error:
                stop = True
            break
        if a.rate:
            time.sleep(1.0 / a.rate)
    ack_f.close()
    ev_f.close()
    gaps = [b - x for x, b in zip(acks, acks[1:])]
    big = max(range(len(gaps)), key=gaps.__getitem__) if gaps else None
    print(json.dumps({
        "sent": seq, "acked": len(acks), "errors": len(errors), "unconfirmed": unconfirmed,
        "refused": len([e for e in errors if e != "connection lost" and not e.startswith("UNCONFIRMED")]),
        "first_error": first_error, "first_error_at_ms": first_error_at, "seconds": round(time.monotonic() - t_start, 2),
        "acked_per_s": round(len(acks) / max(0.001, (acks[-1] - acks[0]) / 1000), 0) if len(acks) > 1 else 0,
        "median_gap_ms": round(statistics.median(gaps), 3) if gaps else None,
        "max_gap_ms": round(gaps[big], 1) if gaps else None,
        "max_gap_at_ms": round(acks[big], 0) if gaps else None,
        "started_at_ms": int(wall0), "ended_on": nodes[cur]}))
    return 0


def cmd_present(a):
    seqs = [int(ln.split()[0]) for ln in open(a.ackfile) if ln.strip()]
    s = S(a.node)
    n = 0
    for i in range(0, len(seqs), 500):
        n += int(s.one("EXISTS " + " ".join("%s%d" % (a.prefix, x) for x in seqs[i:i + 500])))
    print(json.dumps({"acked": len(seqs), "present": n, "missing": len(seqs) - n}))
    return 0


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd")
    sub.add_parser("now").set_defaults(fn=cmd_now)
    p = sub.add_parser("info")
    p.add_argument("node")
    p.add_argument("field")
    p.set_defaults(fn=cmd_info)
    p = sub.add_parser("until")
    p.add_argument("node")
    p.add_argument("seconds", type=float)
    p.add_argument("expect")
    p.add_argument("cmd", nargs="+")
    p.set_defaults(fn=cmd_until)
    p = sub.add_parser("lag")
    p.add_argument("src")
    p.add_argument("dst")
    p.add_argument("n", type=int)
    p.set_defaults(fn=cmd_lag)
    p = sub.add_parser("load", description=cmd_load.__doc__)
    p.add_argument("--node", default="a")
    p.add_argument("--seconds", type=float, default=5)
    p.add_argument("--count", type=int, default=0)
    p.add_argument("--prefix", default="w:")
    p.add_argument("--out", required=True)
    p.add_argument("--wait-ms", type=int, default=0)
    p.add_argument("--pipeline", type=int, default=1)
    p.add_argument("--rate", type=float, default=0)
    p.add_argument("--value-size", type=int, default=0)
    p.add_argument("--follow", action="store_true")
    p.add_argument("--stop-on-error", action="store_true")
    p.set_defaults(fn=cmd_load)
    p = sub.add_parser("present")
    p.add_argument("node")
    p.add_argument("prefix")
    p.add_argument("ackfile")
    p.set_defaults(fn=cmd_present)
    a = ap.parse_args()
    if not a.cmd:
        ap.print_help()
        return 2
    return a.fn(a) or 0


if __name__ == "__main__":
    sys.exit(main())
