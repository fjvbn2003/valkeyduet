#!/usr/bin/env python3
# SPDX-License-Identifier: MIT-0
"""The parts of test/witness-faults.py that run inside containers. Not started by hand.

  agent     bin/duetwitness node, with a time on every log line and a fuse that kills it at a given line
  witness   bin/duetwitness witness, with a power cut at a chosen step of a write
  tap       stands between the agents and the witness: records every exchange, drops, holds or repeats some
  linktap   stands between the two Valkey nodes and can hold the bytes of one direction
  lb        a small TCP balancer that asks /primary and leaves open connections alone
  client    writes to BOTH nodes all the time, records every request, reply and WAIT result, and checks
  forge     requests that the witness must refuse
  docker    under this name: `docker exec` for the agent, over the socket of the engine

All times are CLOCK_MONOTONIC. All containers share one kernel, so the times of different ones compare.
Commands come as JSON lines on stdin, answers and events go as JSON lines to stdout.
"""
import collections
import importlib.machinery
import importlib.util
import json
import os
import select
import shutil
import signal
import socket
import struct
import subprocess
import sys
import threading
import time

now = time.monotonic
OUT = threading.Lock()


def emit(**d):
    with OUT:
        sys.stdout.write(json.dumps(d, sort_keys=True) + "\n")
        sys.stdout.flush()


def commands():
    for line in sys.stdin:
        if line.strip():
            yield json.loads(line)


def spawn(fn, *args):
    t = threading.Thread(target=fn, args=args, daemon=True)
    t.start()
    return t


def read_json(path):
    try:
        with open(path) as f:
            return json.load(f)
    except (OSError, ValueError):
        return None


def load_duetwitness():
    loader = importlib.machinery.SourceFileLoader("duetwitness", "/duet/bin/duetwitness")
    module = importlib.util.module_from_spec(importlib.util.spec_from_loader("duetwitness", loader))
    sys.dont_write_bytecode = True
    loader.exec_module(module)
    return module


def private_copy(source, target):
    fd = os.open(target, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "wb") as f, open(source, "rb") as g:
        f.write(g.read())
    return target


# ---------------------------------------------------------------- docker exec without a docker client

def docker_main(argv):
    """docker exec [-i] NAME COMMAND... for containers of this rig only."""
    if argv[:1] != ["exec"]:
        sys.exit("only exec is supported here")
    argv = argv[1:]
    stdin = argv[0] == "-i"
    if stdin:
        argv = argv[1:]
    name, cmd = argv[0], argv[1:]
    if not name.startswith(os.environ["RIG"] + "-"):
        sys.exit("not a container of this rig")

    def request(method, path, body=None, upgrade=False):
        s = socket.socket(socket.AF_UNIX)
        s.connect("/var/run/docker.sock")
        data = json.dumps(body).encode() if body is not None else b""
        head = "%s %s HTTP/1.1\r\nHost: docker\r\nContent-Type: application/json\r\nContent-Length: %d\r\n" % (method, path, len(data))
        head += "Connection: Upgrade\r\nUpgrade: tcp\r\n\r\n" if upgrade else "Connection: close\r\n\r\n"
        s.sendall(head.encode() + data)
        buf = b""
        while b"\r\n\r\n" not in buf:
            chunk = s.recv(65536)
            if not chunk:
                sys.exit("the engine closed the connection")
            buf += chunk
        head, buf = buf.split(b"\r\n\r\n", 1)
        status = int(head.split()[1])
        if upgrade and status in (101, 200):
            return s, buf
        while True:
            chunk = s.recv(65536)
            if not chunk:
                break
            buf += chunk
        if b"chunked" in head.lower():
            text, rest = b"", buf
            while rest:
                size, rest = rest.split(b"\r\n", 1)
                n = int(size, 16)
                if not n:
                    break
                text, rest = text + rest[:n], rest[n + 2:]
            buf = text
        if status >= 300:
            sys.stderr.write("Error response from daemon: %s\n" % buf.decode("utf-8", "replace").strip())
            sys.exit(1)
        return json.loads(buf.decode())
    made = request("POST", "/containers/%s/exec" % name,
                   {"AttachStdin": stdin, "AttachStdout": True, "AttachStderr": True, "Cmd": cmd})["Id"]
    s, buf = request("POST", "/exec/%s/start" % made, {"Detach": False, "Tty": False}, True)
    watch = [s, 0] if stdin else [s]
    while True:
        while len(buf) >= 8:
            size = struct.unpack(">I", buf[4:8])[0]
            if len(buf) < 8 + size:
                break
            os.write(2 if buf[0] == 2 else 1, buf[8:8 + size])
            buf = buf[8 + size:]
        for r in select.select(watch, [], [])[0]:
            if r == 0:
                data = os.read(0, 65536)
                if data:
                    s.sendall(data)
                else:
                    watch = [s]
                    s.shutdown(socket.SHUT_WR)
            else:
                data = s.recv(65536)
                if not data:
                    code = request("GET", "/exec/%s/json" % made).get("ExitCode")
                    sys.exit(code if isinstance(code, int) else 1)
                buf += data


# ---------------------------------------------------------------- the agent and the witness, wrapped

def run_child(argv, on_line, extra_env=None):
    p = subprocess.Popen(argv, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, env=dict(os.environ, **(extra_env or {})))
    signal.signal(signal.SIGTERM, lambda *_: p.terminate())
    for raw in iter(p.stdout.readline, b""):
        line = raw.decode("utf-8", "replace").rstrip("\n")
        print("%.3f %s" % (now(), line), flush=True)
        on_line(p, line)
    return p.wait()


def agent_main(argv):
    """agent NODE WITNESS CONTAINER [options]. /fuse is {"text", "delay"}: kill -9 when a line contains the text."""
    node, witness, container = argv[:3]
    os.makedirs("/state", 0o700, exist_ok=True)
    key = private_copy("/keys/%s.key" % node, "/state.key")

    def fuse(p, line):
        f = read_json("/fuse")
        if f and f["text"] in line:
            time.sleep(f.get("delay", 0))
            p.kill()
            os.unlink("/fuse")
            print("%.3f FUSE: killed at this line" % now(), flush=True)
    env = {"LD_PRELOAD": os.environ["AGENT_PRELOAD"]} if os.environ.get("AGENT_PRELOAD") else {}
    return run_child([sys.executable, "-u", "/duet/bin/duetwitness", "node", "--witness", witness, "--key-file", key,
                      "--name", container, "--runtime", "docker", "--state", "/state", "--listen", "0.0.0.0:8009",
                      "--experimental-automatic"] + argv[3:], fuse, env)


STATE = "/vol/state"            # what the operating system shows
DISK = "/disk"                  # what would be left after a power cut: the last content that was synced


def sync_image():
    shutil.rmtree(DISK, ignore_errors=True)
    shutil.copytree(STATE, DISK)


def witness_child(argv):
    """The real arbiter in this process, with os.fsync and os.replace counted. /cut is {"step", "keep"}."""
    m = load_duetwitness()
    real_fsync, real_replace = os.fsync, os.replace
    pending = []

    def dead(step):
        cut = read_json("/cut")
        if cut and cut["step"] == step:
            print("POWER CUT at %s" % step, flush=True)
            os.kill(os.getpid(), signal.SIGKILL)

    def fsync(fd):
        import stat
        if stat.S_ISDIR(os.fstat(fd).st_mode):
            dead("before-dirsync")
            real_fsync(fd)
            sync_image()
            if pending:
                pending.pop()
                dead("before-reply")
        else:
            dead("before-fsync")
            real_fsync(fd)

    def replace(a, b):
        dead("before-rename")
        real_replace(a, b)
        pending.append(1)
    os.fsync, os.replace = fsync, replace
    sys.argv = ["duetwitness", "witness"] + argv
    return m.main()


def witness_main(argv):
    os.makedirs(STATE, 0o700, exist_ok=True)
    os.chmod(STATE, 0o700)
    private_copy("/keys/witness.keys", "/witness.keys")

    def after_reply(p, line):
        cut = read_json("/cut")
        if cut and cut["step"] == "after-reply" and " SOLO from " in line:
            time.sleep(0.1)
            p.kill()

    code = run_child([sys.executable, "-u", __file__, "witness-child", "--keys", "/witness.keys", "--state", STATE,
                      "--listen", argv[0]], after_reply)
    cut = read_json("/cut")
    if cut:
        os.unlink("/cut")
        if not cut["keep"]:             # everything that was not synced is gone
            for name in os.listdir(STATE):
                os.unlink(os.path.join(STATE, name))
            for name in os.listdir(DISK) if os.path.isdir(DISK) else []:
                shutil.copy2(os.path.join(DISK, name), os.path.join(STATE, name))
    return code


# ---------------------------------------------------------------- the tap on the witness links

class Tap:
    def __init__(self, target):
        self.target, self.rules, self.lock = target, [], threading.Lock()
        self.gates, self.raw, self.late = {}, {}, {}

    def ask(self, raw):
        """The raw reply of the witness, or b"" when it does not answer."""
        try:
            with socket.create_connection(self.target, 2) as s:
                s.settimeout(4)
                s.sendall(raw)
                data = b""
                while True:
                    chunk = s.recv(65536)
                    if not chunk:
                        return data
                    data += chunk
                    if b"\r\n\r\n" in data:
                        head, body = data.split(b"\r\n\r\n", 1)
                        size = [int(ln.split(b":")[1]) for ln in head.split(b"\r\n") if ln.lower().startswith(b"content-length")]
                        if size and len(body) >= size[0]:
                            return data
        except OSError:
            return b""

    def match(self, sender, op):
        with self.lock:
            for r in self.rules:
                if r["n"] and r.get("from") in (None, sender) and (op in r["op"] or "*" in r["op"]):
                    r["n"] -= 1
                    if r.get("then_beats"):         # from now on the sender does not hear about it in another way
                        r["op"] = r["op"] + ["beat"]
                    return dict(r)
        return None

    def barrier(self, name, rule):
        g = self.gates[name] = threading.Event()
        emit(ev="barrier", name=name, t=now())
        g.wait(rule.get("max", 15))

    def serve(self, conn):
        try:
            conn.settimeout(4)
            raw = b""
            while b"\r\n\r\n" not in raw or len(raw) < raw.index(b"\r\n\r\n") + 4 + self.size(raw):
                chunk = conn.recv(65536)
                if not chunk:
                    return
                raw += chunk
            t0 = now()
            try:
                d = json.loads(raw.split(b"\r\n\r\n", 1)[1].decode())
            except ValueError:
                d = {}
            sender, op = d.get("from"), d.get("op")
            self.raw[sender, op] = raw
            rule = self.match(sender, op) or {"do": "pass"}
            do = rule["do"]
            if do == "barrier-before":
                self.barrier(rule["name"], rule)
                emit(ev="call", t0=t0, t=now(), op=op, sender=sender, gen=d.get("gen"), status=0, note="request dropped")
                return
            if do == "drop-request":
                emit(ev="call", t0=t0, t=now(), op=op, sender=sender, gen=d.get("gen"), status=0, note="request dropped")
                time.sleep(2)
                return
            if do == "late":
                self.late[rule["name"]] = raw
                emit(ev="late", name=rule["name"], op=op, sender=sender, gen=d.get("gen"), t=now())
                time.sleep(2)
                return
            reply = self.ask(raw)
            self.note(t0, d, reply, None if do == "pass" else do)
            if do == "barrier-after":
                self.barrier(rule["name"], rule)
            if do == "drop-reply":
                time.sleep(2)
                return
            if do == "old-reply":
                reply = self.old or reply
            else:
                self.old = reply
            conn.sendall(reply)
        except OSError:
            pass
        finally:
            conn.close()
    old = None

    @staticmethod
    def size(raw):
        for ln in raw.split(b"\r\n\r\n", 1)[0].split(b"\r\n"):
            if ln.lower().startswith(b"content-length:"):
                return int(ln.split(b":")[1])
        return 0

    @staticmethod
    def note(t0, d, reply, note):
        status, r = 0, {}
        if reply:
            status = int(reply.split()[1])
            try:
                r = json.loads(reply.split(b"\r\n\r\n", 1)[1].decode())
            except ValueError:
                pass
        beat = {k: d.get(k) for k in ("role", "run", "offset", "applied", "holds", "keys", "closed", "faults")} if d.get("op") == "beat" else None
        emit(ev="call", t0=t0, t=now(), op=d.get("op"), sender=d.get("from"), gen=d.get("gen"), status=status, beat=beat,
             run=d.get("run"), done=r.get("done"), reason=r.get("reason"), record=r.get("record"), problem=r.get("problem"),
             note=note)

    def main(self, listen):
        for host in listen:
            ear = socket.socket()
            ear.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            ear.bind((host, 8010))
            ear.listen(64)
            spawn(self.loop, ear)
        emit(ev="ready")
        for c in commands():
            if c["do"] == "rules":
                with self.lock:
                    self.rules = c["rules"]
            elif c["do"] == "go":
                self.gates[c["name"]].set()
            elif c["do"] == "release":
                raw = self.late.pop(c["name"], None)
                if raw:
                    d = json.loads(raw.split(b"\r\n\r\n", 1)[1].decode())
                    t0 = now()
                    reply = self.ask(raw)
                    self.note(t0, d, reply, "delivered late")
                    emit(ev="released", name=c["name"], status=int(reply.split()[1]) if reply else 0)
                else:
                    emit(ev="released", name=c["name"], status=None)
            elif c["do"] == "flood":
                spawn(self.flood, c["seconds"], c["threads"])
            elif c["do"] == "replay":
                out = []
                for (sender, op), raw in sorted(self.raw.items(), key=str):
                    for _ in range(c.get("times", 2)):
                        reply = self.ask(raw)
                        r = json.loads(reply.split(b"\r\n\r\n", 1)[1].decode() or "{}") if reply else {}
                        out.append([sender, op, int(reply.split()[1]) if reply else 0, r.get("done")])
                emit(ev="replayed", results=out)
        return 0

    def flood(self, seconds, threads):
        """One recorded beat of each agent, again and again, straight to the witness."""
        old, end, sent = [self.raw[n, "beat"] for n in "ab"], now() + seconds, []

        def run(raw):
            while now() < end:
                sent.append(b'"done":true' in self.ask(raw))
        jobs = [spawn(run, old[i % 2]) for i in range(threads)]
        for t in jobs:
            t.join()
        emit(ev="flooded", sent=len(sent), done=sum(sent))

    def loop(self, ear):
        while True:
            spawn(self.serve, ear.accept()[0])


# ---------------------------------------------------------------- requests that must be refused

def forge_main(argv):
    """forge HOST:PORT. Prints [what, status, done] for each. The caller checks that the record did not move."""
    m = load_duetwitness()
    host, port = argv[0].split(":")
    keys = {n: m.own_key(private_copy("/keys/%s.key" % n, "/forge-%s.key" % n)) for n in ("a", "b", "operator")}
    other = m.own_key(private_copy("/keys-other/a.key", "/forge-other.key"))
    state = m.Client((host, int(port)), keys["operator"][0], "operator", keys["operator"][2], 4).call("state")
    rec = state["record"]
    gen, prim = rec["gen"], rec["primary"]
    repl = "b" if prim == "a" else "a"
    run = {prim: rec["primary_run"], repl: rec["replica_run"] or "0" * 40}

    def send(what, key, d, path=None, signed=None):
        body = m.compact(d).encode()
        mac = m.signature(key, "request", signed or d, m.compact(signed or d).encode())
        try:
            s = socket.create_connection((host, int(port)), 3)
            s.settimeout(4)
            s.sendall(("POST %s HTTP/1.0\r\nContent-Length: %d\r\nX-Duet-MAC: %s\r\n\r\n" % (path or "/1/" + d["op"], len(body), mac)).encode() + body)
            data = b""
            while True:
                chunk = s.recv(65536)
                if not chunk:
                    break
                data += chunk
            s.close()
            r = json.loads(data.split(b"\r\n\r\n", 1)[1].decode() or "{}")
            emit(what=what, status=int(data.split()[1]), done=r.get("done"), reason=r.get("reason"))
            return r
        except (OSError, ValueError, IndexError) as e:
            emit(what=what, status=0, done=None, reason=str(e))
            return {}

    def req(sender, op, **kw):
        d = {"cluster": keys["a"][0], "op": op, "gen": gen, "to": "witness", "nonce": os.urandom(16).hex(), "challenge": "", "from": sender}
        d.update(kw)
        return d

    def primed(what, key, d, **kw):
        """Ask twice: the first answer hands out the token of the next request, so only the rules are left to refuse."""
        r = send(what + " (no token)", key, d, **kw)
        if r.get("challenge"):
            send(what + " (with token)", key, dict(d, challenge=r["challenge"], nonce=os.urandom(16).hex()), **kw)
    a, b, o = keys["a"][2], keys["b"][2], keys["operator"][2]
    k = {"a": a, "b": b}
    primed("the replica's key signs PROMOTE as the primary", k[repl], req(prim, "promote", run=run[prim]))
    primed("the replica's key signs SOLO as the primary", k[repl], req(prim, "solo", run=run[prim]))
    primed("the key of another cluster signs SOLO", other[2], req(prim, "solo", run=run[prim]))
    primed("the key of another cluster under its own name", other[2], req("a", "solo", run=run[prim], cluster=other[0]))
    primed("a node key runs FORCE", k[repl], req(repl, "force", node=repl, run=run[repl], incident="X-1", accept_data_loss=True))
    primed("a node key runs INIT", k[repl], req(repl, "init", node=repl, accept_data_loss=True))
    primed("the operator key runs PROMOTE", o, req("operator", "promote", run=run[repl]))
    primed("the primary asks PROMOTE for itself", k[prim], req(prim, "promote", run=run[prim]))
    primed("the replica asks SOLO", k[repl], req(repl, "solo", run=run[repl]))
    primed("PROMOTE for another process", k[repl], req(repl, "promote", run="1" * 40))
    primed("PROMOTE for an old generation", k[repl], req(repl, "promote", run=run[repl], gen=gen - 1))
    primed("PROMOTE for a future generation", k[repl], req(repl, "promote", run=run[repl], gen=gen + 1))
    d = req(repl, "beat", role="replica", run=run[repl], offset=1, keys=0, applied=gen, automatic=True, holds=False)
    send("the body was changed after signing", k[repl], dict(d, run="2" * 40), signed=d)
    send("a BEAT sent to the address of PROMOTE", k[repl], d, path="/1/promote")
    r = send("a request for another receiver", k[repl], dict(req(repl, "promote", run=run[repl]), to="b"))
    r = m.Client((host, int(port)), keys["operator"][0], "operator", o, 4).call("state")["record"]
    emit(what="END", before=rec, after=r, same=r == rec)
    return 0


# ---------------------------------------------------------------- the tap on the replication link

class LinkTap:
    """Port 6379 leads to node a, 6380 to node b. A held direction keeps its bytes, and its end, until released."""

    def __init__(self, a, b):
        self.to, self.held, self.credit, self.cond = {"a": a, "b": b}, {}, {}, threading.Condition()
        self.handover = None            # what to do with the next PSYNC ... FAILOVER: lose its "answer", or "all"

    def pump(self, src, dst, way):
        """One thread reads, one writes. While a direction is held each piece that was read stays a piece of its own."""
        waiting = collections.deque()

        def read():
            while True:
                try:
                    chunk = src.recv(65536)
                except OSError:
                    chunk = b""
                with self.cond:
                    waiting.append(chunk)
                    self.cond.notify_all()
                if not chunk:
                    return

        spawn(read)
        try:
            while True:
                with self.cond:
                    while not waiting or self.held.get(way) and self.credit.get(way, 0) <= 0:
                        self.cond.wait(0.5)
                    if self.held.get(way):
                        self.credit[way] -= 1
                        emit(ev="piece", way=way, size=len(waiting[0]), t=now())
                    chunk = waiting.popleft()
                if not chunk:
                    dst.shutdown(socket.SHUT_WR)
                    return
                if self.handover and b"PSYNC" in chunk and b"FAILOVER" in chunk:
                    lose, self.handover = self.handover, None
                    if lose == "all":                   # as if the link was cut right before it
                        with self.cond:
                            self.held = {"a>b": True, "b>a": True}
                            waiting.appendleft(chunk)
                        emit(ev="handover", way=way, t=now())
                        continue
                    src.shutdown(socket.SHUT_RDWR)      # the sender hears nothing any more
                    dst.sendall(chunk)
                    emit(ev="handover", way=way, t=now())
                    time.sleep(0.5)
                    raise OSError("cut")
                dst.sendall(chunk)
        except OSError:
            for s in (src, dst):
                try:
                    s.shutdown(socket.SHUT_RDWR)
                except OSError:
                    pass

    def serve(self, conn, target):
        other = "b" if target == "a" else "a"
        try:
            up = socket.create_connection((self.to[target], 6379), 3)
            up.settimeout(None)
        except OSError:
            conn.close()
            return
        t = spawn(self.pump, conn, up, other + ">" + target)
        self.pump(up, conn, target + ">" + other)
        t.join()
        conn.close()
        up.close()

    def loop(self, ear, target):
        while True:
            spawn(self.serve, ear.accept()[0], target)

    def main(self):
        for port, target in ((6379, "a"), (6380, "b")):
            ear = socket.socket()
            ear.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            ear.bind(("0.0.0.0", port))
            ear.listen(64)
            spawn(self.loop, ear, target)
        emit(ev="ready")
        for c in commands():
            with self.cond:
                if c["do"] == "hold":
                    self.held = {w: True for w in c["ways"]}
                    self.credit = {}
                elif c["do"] == "handover":
                    self.handover = c["lose"]
                elif c["do"] == "credit":           # let some of the held pieces through
                    self.credit[c["way"]] = self.credit.get(c["way"], 0) + c["n"]
                self.cond.notify_all()
        return 0


# ---------------------------------------------------------------- a balancer

class Balancer:
    """Asks /primary of both agents once a second, two failures mark a server down. New connections go to the
    server that is up. Connections that are open stay open, which is also what HAProxy does by default."""

    def __init__(self, nodes):
        self.nodes, self.up = nodes, {}

    def watch(self, name, agent):
        bad = 0
        while True:
            code = 0
            try:
                with socket.create_connection((agent, 8009), 1) as s:
                    s.settimeout(1)
                    s.sendall(b"GET /primary HTTP/1.0\r\n\r\n")
                    code = int(s.recv(4096).split()[1])
            except (OSError, ValueError, IndexError):
                pass
            bad = 0 if code == 200 else bad + 1
            up = code == 200 or (bad < 2 and self.up.get(name, False))
            if up != self.up.get(name):
                emit(ev="lb", node=name, up=up, t=now())
            self.up[name] = up
            time.sleep(1)

    def pipe(self, a, b):
        try:
            while True:
                chunk = a.recv(65536)
                if not chunk:
                    break
                b.sendall(chunk)
        except OSError:
            pass
        for s in (a, b):
            try:
                s.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass

    def serve(self, conn):
        up = [n for n in self.nodes if self.up.get(n)]
        try:
            if up:
                s = socket.create_connection((self.nodes[up[0]][0], 6379), 2)
                s.settimeout(None)
                spawn(self.pipe, conn, s)
                self.pipe(s, conn)
                s.close()
        except OSError:
            pass
        conn.close()

    def main(self):
        for n, (_, agent) in self.nodes.items():
            spawn(self.watch, n, agent)
        ear = socket.socket()
        ear.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        ear.bind(("0.0.0.0", 7000))
        ear.listen(64)
        emit(ev="ready")
        while True:
            spawn(self.serve, ear.accept()[0])


# ---------------------------------------------------------------- the client and the checker

def encode(*cmd):
    out = b"*%d\r\n" % len(cmd)
    for c in cmd:
        c = c if isinstance(c, bytes) else str(c).encode()
        out += b"$%d\r\n%s\r\n" % (len(c), c)
    return out


class Gone(Exception):
    pass


class Err(str):
    pass


class Conn:
    def __init__(self, host, port, password, timeout=1):
        self.s = socket.create_connection((host, port), timeout)
        self.s.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        self.data, self.expect = b"", collections.deque()
        self.send([("AUTH", password)], [None])

    def send(self, cmds, what):
        """Send without waiting. WHAT says for each command what its reply is for."""
        self.expect.extend(what)
        self.s.settimeout(5)
        self.s.sendall(b"".join(encode(*c) for c in cmds))

    def more(self, end):
        left = 3600 if end is None else end - now()
        if left <= 0:
            raise socket.timeout()
        self.s.settimeout(left)
        chunk = self.s.recv(65536)
        if not chunk:
            raise Gone()
        self.data += chunk

    def reply(self, end):
        """One reply. The buffer is left alone until the reply is complete, so a timeout loses nothing."""
        while True:
            got = self.parse(0)
            if got:
                self.data = self.data[got[1]:]
                return got[0]
            self.more(end)

    def parse(self, at):
        i = self.data.find(b"\r\n", at)
        if i < 0:
            return None
        kind, rest, i = self.data[at:at + 1], self.data[at + 1:i], i + 2
        if kind == b"$":
            n = int(rest)
            if n < 0:
                return None, i
            if len(self.data) < i + n + 2:
                return None
            return self.data[i:i + n], i + n + 2
        if kind == b"*":
            out = []
            for _ in range(int(rest)):
                got = self.parse(i)
                if not got:
                    return None
                out.append(got[0])
                i = got[1]
            return out, i
        if kind == b":":
            return int(rest), i
        return (Err(rest.decode()) if kind == b"-" else rest.decode()), i

    def ask(self, *cmd, **kw):
        self.send([cmd], [None])
        r = None
        while self.expect:
            r = self.reply(now() + kw.get("timeout", 5))
            self.expect.popleft()
        return r

    def close(self):
        self.s.close()


ID, NODE, KIND, SENT, TOLD, REPLY, WAITED, WAIT_TOLD = range(8)


class Client:
    """Kinds of writes: w is SET then WAIT 1 200, p is a plain SET, q was sent in a pipeline without waiting,
    l went through the balancer on a connection that stays open."""

    def __init__(self, nodes, lb):
        self.nodes, self.lb = nodes, lb             # {name: (host, password)}
        self.lock, self.seq, self.rows, self.run = threading.Lock(), 0, [], None
        self.samples, self.marks, self.stall, self.queue = [], [], 0, {}
        self.names = {}

    # ---- writing

    def new(self, node, kind):
        with self.lock:
            self.seq += 1
            row = [self.seq, node, kind, None, None, None, None, None]
            self.rows.append(row)
        return row

    def put(self, conn, node, kind, wait):
        row = self.new(node, kind)
        key = "%s:%d" % (self.run, row[ID])
        cmds, what = [("SET", key, row[ID])], [(row, REPLY)]
        if wait:
            cmds.append(("WAIT", 1, wait))
            what.append((row, WAITED))
        row[SENT] = now()
        conn.send(cmds, what)

    def take(self, conn, end):
        """Read all replies that are due. Raises socket.timeout, Gone or OSError."""
        last = None
        while conn.expect:
            r = conn.reply(end)
            what = conn.expect.popleft()
            if what:
                row, field = what
                row[field] = r
                row[TOLD if field == REPLY else WAIT_TOLD] = now()
                if field == REPLY:
                    last = r
            elif isinstance(r, Err):
                raise Gone()
        return last

    def late(self, conn):
        """A node that is frozen answers later. Those answers count like any other."""
        try:
            self.take(conn, None)
        except (OSError, Gone, ValueError):
            pass
        finally:
            conn.close()

    def writer(self, run, node, kind, wait, rate):
        conn = None
        while self.run == run:
            t0 = now()
            try:
                if conn is None:
                    host, port, password = self.nodes[node] if node in self.nodes else self.lb
                    conn = Conn(host, port, password)
                    where = node
                    if node not in self.nodes:
                        r = conn.ask("CONFIG", "GET", "replica-announce-ip", timeout=1)
                        where = self.names.get(r[1].decode() if isinstance(r, list) and len(r) == 2 else "", "?")
                self.put(conn, where, kind, wait)
                self.take(conn, now() + 1)
            except socket.timeout:
                spawn(self.late, conn)
                conn = None
            except (OSError, Gone, ValueError, TypeError):
                if conn:
                    conn.close()
                conn = None
                time.sleep(0.05)
            time.sleep(max(0, t0 + 1.0 / rate - now()))
        if conn:
            conn.close()

    def watch(self, run, node):
        """Role, process and gate, ten times a second, while the node answers clients."""
        conn = None
        while self.run == run:
            try:
                conn = conn or Conn(*self.nodes[node])
                t = now()
                text = conn.ask("INFO", timeout=1)
                if isinstance(text, bytes):
                    d = dict(ln.split(":", 1) for ln in text.decode().split("\r\n") if ":" in ln)
                    lag = [x for x in d.get("slave0", "").split(",") if x.startswith("lag=")]
                    self.samples.append([round(t, 3), round(now(), 3), node, d.get("role"), "min_slaves_good_slaves" in d,
                                         d.get("run_id", "")[:8], int(d.get("master_repl_offset", 0)), lag[0][4:] if lag else None])
            except (OSError, Gone, ValueError):
                if conn:
                    conn.close()
                conn = None
            time.sleep(0.1)
        if conn:
            conn.close()

    def pulse(self, run):
        """How late a sleep of 10 ms can end here: the sign of a machine that is short of CPU."""
        while self.run == run:
            t = now()
            time.sleep(0.01)
            self.stall = max(self.stall, now() - t - 0.01)

    def start(self, c):
        self.rows, self.samples, self.marks, self.stall = [], [], [], 0
        self.run = run = c["run"]
        for n in self.nodes:
            spawn(self.writer, run, n, "w", 200, c["rate"])
            spawn(self.writer, run, n, "p", 0, c["rate"])
            spawn(self.watch, run, n)
        if self.lb and c.get("lb"):
            for _ in range(3):
                spawn(self.writer, run, "lb", "l", 0, c["rate"])
        spawn(self.pulse, run)

    def burst(self, node, n):
        """N plain writes and ten with WAIT, sent at once and answered whenever the node gets to it."""
        conn = Conn(*self.nodes[node])
        self.queue[node] = conn
        for i in range(n):
            self.put(conn, node, "q", 0)
        for i in range(10):
            self.put(conn, node, "q", 1000)
        spawn(self.late, conn)

    # ---- checking

    def segments(self, rows, node):
        """When this node was seen accepting writes: stretches of OK without a refusal or 0.5 s of silence between."""
        seen = sorted((r[TOLD], r[REPLY] == "OK") for r in rows if r[NODE] == node and r[TOLD] is not None)
        out = []
        open_ = None
        for t, good in seen:
            if good and open_ and t - open_[1] <= 0.5:
                open_[1] = t
            elif good:
                open_ = [t, t]
                out.append(open_)
            else:
                open_ = None
        return out

    def analyse(self, node, quiet):
        rows = [r for r in self.rows if r[SENT] is not None]
        ok = [r for r in rows if r[REPLY] == "OK"]
        out = {"requests": len(rows), "accepted": len(ok), "refused": sum(isinstance(r[REPLY], Err) for r in rows),
               "unknown": sum(r[REPLY] is None for r in rows)}
        conn = Conn(*self.nodes[node], timeout=5)
        missing, wrong = [], 0
        for i in range(0, len(ok), 500):
            part = ok[i:i + 500]
            for r, v in zip(part, conn.ask("MGET", *["%s:%d" % (self.run_name, r[ID]) for r in part], timeout=20)):
                if v != str(r[ID]).encode():
                    missing.append(r)
                    wrong += v is not None
        conn.close()
        sure = lambda r: isinstance(r[WAITED], int) and not isinstance(r[WAITED], Err) and r[WAITED] >= 1
        out["confirmed"] = sum(map(sure, ok))
        out["confirmed_missing"] = sum(map(sure, missing))
        out["plain"] = len(ok) - out["confirmed"]
        out["plain_lost"] = len(missing) - out["confirmed_missing"]
        out["wrong_value"] = wrong
        out["lost"] = [r for r in missing if sure(r)][:20] + [r for r in missing if not sure(r)][:20]
        out["lost_span"] = [min(r[TOLD] for r in missing), max(r[TOLD] for r in missing)] if missing else None
        seg = {n: self.segments(rows, n) for n in self.nodes}
        a, b = sorted(self.nodes)
        both = [(max(x[0], y[0]), min(x[1], y[1])) for x in seg[a] for y in seg[b] if max(x[0], y[0]) <= min(x[1], y[1])]
        out["both_ms"] = round(1000 * sum(e - s for s, e in both))
        out["both_span"] = [both[0][0], both[-1][1]] if both else None
        out["both_accepted"] = {n: sum(any(s <= r[TOLD] <= e for s, e in both) for r in ok if r[NODE] == n) for n in seg}
        out["segments"] = {n: [[round(s, 2), round(e, 2)] for s, e in v if e - s > 0.2 or len(v) < 6][:40] for n, v in seg.items()}
        times = sorted(r[TOLD] for r in ok)
        gaps = [(y - x, x) for x, y in zip(times, times[1:])]
        out["gap_ms"] = round(1000 * max(gaps)[0]) if gaps else None
        out["stall_ms"] = round(1000 * self.stall)
        out["marks"] = self.marks
        at = dict(self.marks)
        if quiet and all(m in at for m in quiet):
            out["accepted_in_window"] = sum(at[quiet[0]] < r[TOLD] < at[quiet[1]] for r in ok)
        out["load"] = round(os.getloadavg()[0], 1)
        lb = [r for r in ok if r[KIND] == "l"]
        out["lb_accepted"], out["lb_lost"] = len(lb), sum(r[KIND] == "l" for r in missing)
        return out

    def main(self):
        emit(ev="ready")
        for c in commands():
            do = c["do"]
            try:
                if do == "start":
                    self.run_name = c["run"]
                    self.start(c)
                elif do == "stop":
                    self.run = None
                    time.sleep(1.5)
                elif do == "mark":
                    self.marks.append([c["name"], round(now(), 3)])
                elif do == "burst":
                    self.burst(c["node"], c["n"])
                elif do == "command":
                    r = Conn(*self.nodes[c["node"]], timeout=5).ask(*c["cmd"], timeout=c.get("timeout", 30))
                    emit(ev="reply", id=c["id"], reply=r.decode("utf-8", "replace")[:500] if isinstance(r, bytes) else r)
                    continue
                elif do == "background":                # a command whose reply nobody waits for
                    conn = Conn(*self.nodes[c["node"]], timeout=5)
                    conn.send([c["cmd"]] * c.get("times", 1), [None] * c.get("times", 1))
                    spawn(self.late, conn)
                elif do == "analyse":
                    emit(ev="reply", id=c["id"], reply=self.analyse(c["node"], c.get("quiet")))
                    continue
                elif do == "samples":
                    emit(ev="reply", id=c["id"], reply=self.samples)
                    continue
                elif do == "dump":
                    with open(c["path"], "w") as f:
                        f.write("id node kind sent told reply waited wait_told\n")
                        for r in self.rows:
                            f.write(" ".join("-" if x is None else "%.4f" % x if isinstance(x, float) else str(x).split(" ")[0] for x in r) + "\n")
                emit(ev="reply", id=c.get("id"), reply=round(now(), 3))
            except Exception as e:
                emit(ev="reply", id=c.get("id"), error="%s: %r" % (do, e))
        return 0


def client_main(argv):
    """client NAME=HOST:PORT:PWFILE... [lb=HOST:PORT]"""
    nodes, lb = {}, None
    names = {}
    for a in argv:
        name, rest = a.split("=")
        part = rest.split(":")
        if name == "lb":
            lb = (part[0], int(part[1]))
        elif name == "announce":
            names[part[0]] = part[1]
        else:
            with open(part[2]) as f:
                nodes[name] = (part[0], int(part[1]), f.read().strip())
    c = Client(nodes, lb and lb + (nodes["a"][2],))     # the rig gives both nodes the same password
    c.names = names
    return c.main()


def main():
    if os.path.basename(sys.argv[0]) == "docker":
        return docker_main(sys.argv[1:])
    what, argv = sys.argv[1], sys.argv[2:]
    if what == "agent":
        return agent_main(argv)
    if what == "witness":
        return witness_main(argv)
    if what == "witness-child":
        return witness_child(argv)
    if what == "tap":
        host, port = argv[0].split(":")
        return Tap((host, int(port))).main(argv[1:])
    if what == "linktap":
        return LinkTap(*argv).main()
    if what == "lb":
        return Balancer({a.split("=")[0]: a.split("=")[1].split(",") for a in argv}).main()
    if what == "client":
        return client_main(argv)
    if what == "forge":
        return forge_main(argv)
    sys.exit("unknown part")


if __name__ == "__main__":
    sys.exit(main())
