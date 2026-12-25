#!/usr/bin/env python3
# SPDX-License-Identifier: MIT-0
"""A client that knows both nodes, for test/witness.sh. It talks to the published ports, as an application would.

  witness_client.py write --node a:PORT:PWFILE --node b:PORT:PWFILE --seconds N --out LOG
  witness_client.py check --node a:PORT:PWFILE --out LOG
  witness_client.py relay PORT HOST:PORT CUTFILE     pass connections on, unless CUTFILE exists

`write` sends SET and then WAIT 1, one key after another, and moves to the other node after an error.
Every SET that was answered with OK is one line in LOG: number, time, node, and the reply of WAIT.
`check` counts the keys of LOG that the given node does not hold, by what the client had been told.
"""
import argparse
import json
import os
import select
import socket
import sys
import threading
import time


class Conn:
    def __init__(self, node, timeout):
        _, port, path = node.split(":", 2)
        with open(path) as f:
            password = f.read().strip()
        self.s = socket.create_connection(("127.0.0.1", int(port)), timeout)
        self.s.settimeout(timeout)
        self.data = b""
        self.ask("AUTH", password)

    def ask(self, *cmd):
        """The reply as int, str or list. An error reply raises ValueError."""
        out = b"*%d\r\n" % len(cmd)
        for c in cmd:
            c = str(c).encode()
            out += b"$%d\r\n%s\r\n" % (len(c), c)
        self.s.sendall(out)
        return self.reply()

    def line(self):
        while b"\r\n" not in self.data:
            self.more()
        ln, self.data = self.data.split(b"\r\n", 1)
        return ln.decode()

    def more(self):
        chunk = self.s.recv(65536)
        if not chunk:
            raise OSError("closed")
        self.data += chunk

    def reply(self):
        ln = self.line()
        kind, rest = ln[0], ln[1:]
        if kind == "-":
            raise ValueError(rest)
        if kind == ":":
            return int(rest)
        if kind == "$":
            n = int(rest)
            if n < 0:
                return None
            while len(self.data) < n + 2:
                self.more()
            text, self.data = self.data[:n], self.data[n + 2:]
            return text.decode()
        if kind == "*":
            return [self.reply() for _ in range(int(rest))]
        return rest


def write(args):
    names = [node.split(":", 1)[0] for node in args.node]
    conns, cur, seq, start = {}, 0, 0, time.monotonic()
    ok, errors, told, longest, last = 0, 0, 0, (0, 0), None
    kinds, wrote = {}, None
    with open(args.out, "w") as log:
        while time.monotonic() - start < args.seconds:
            seq += 1
            try:
                if cur not in conns:
                    conns[cur] = Conn(args.node[cur], 1)
                conns[cur].ask("SET", "%s%d" % (args.prefix, seq), seq)
                now = time.monotonic()
                if last is not None:
                    longest = max(longest, (now - last, last - start))
                last, wrote = now, names[cur]
                ok += 1
                n = "?"
                try:
                    n = conns[cur].ask("WAIT", 1, 200)
                finally:
                    told += n == 1
                    log.write("%d %.0f %s %s\n" % (seq, (now - start) * 1000, names[cur], n))
                    log.flush()
            except (OSError, ValueError) as e:
                errors += 1
                word = str(e).split(" ")[0] if isinstance(e, ValueError) else "connection"
                kinds[word] = kinds.get(word, 0) + 1
                if not isinstance(e, ValueError):
                    conns.pop(cur, None)
                cur = 1 - cur
                time.sleep(0.02)
            if args.rate:
                time.sleep(1.0 / args.rate)
    print(json.dumps({"accepted": ok, "confirmed": told, "errors": errors, "kinds": kinds, "last_write_on": wrote,
                      "longest_gap_ms": round(longest[0] * 1000), "gap_began_ms": round(longest[1] * 1000)}, sort_keys=True))
    return 0


def check(args):
    """WAIT said 1: confirmed. WAIT said less: the node wrote alone, or the reply is only a plain one."""
    c = Conn(args.node[0], 5)
    with open(args.out) as f:
        rows = [ln.split() for ln in f]
    missing = {"confirmed": 0, "plain": 0}
    total = {"confirmed": 0, "plain": 0}
    lost = []
    for i in range(0, len(rows), 500):
        part = rows[i:i + 500]
        for row, value in zip(part, c.ask("MGET", *[args.prefix + r[0] for r in part])):
            kind = "confirmed" if row[3] == "1" else "plain"
            total[kind] += 1
            if value != row[0]:
                missing[kind] += 1
                lost.append(row[2])
    print(json.dumps({"confirmed": total["confirmed"], "confirmed_missing": missing["confirmed"], "plain": total["plain"],
                      "plain_missing": missing["plain"], "missing_written_on": sorted(set(lost))}, sort_keys=True))
    return 1 if missing["confirmed"] else 0


def relay(args):
    host, port = args.target.rsplit(":", 1)
    ear = socket.socket()
    ear.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    ear.bind(("127.0.0.1", args.port))
    ear.listen(32)

    def pump(a):
        try:
            if os.path.exists(args.cut):
                time.sleep(3)               # a cut link gives no answer, it does not refuse
                return
            with socket.create_connection((host, int(port)), 3) as b:
                end = time.monotonic() + 10
                while time.monotonic() < end:
                    for s in select.select([a, b], [], [], 1)[0]:
                        chunk = s.recv(65536)
                        if not chunk:
                            return
                        (b if s is a else a).sendall(chunk)
        except OSError:
            pass
        finally:
            a.close()
    while True:
        threading.Thread(target=pump, args=(ear.accept()[0],), daemon=True).start()


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd")
    for name, fn in (("write", write), ("check", check)):
        p = sub.add_parser(name)
        p.add_argument("--node", action="append", required=True)
        p.add_argument("--out", required=True)
        p.add_argument("--prefix", default="w:")
        p.add_argument("--seconds", type=float, default=10)
        p.add_argument("--rate", type=float, default=200)
        p.set_defaults(fn=fn)
    p = sub.add_parser("relay")
    p.add_argument("port", type=int)
    p.add_argument("target")
    p.add_argument("cut")
    p.set_defaults(fn=relay)
    args = ap.parse_args()
    if not args.cmd:
        ap.print_help()
        return 2
    return args.fn(args)


if __name__ == "__main__":
    sys.exit(main())
