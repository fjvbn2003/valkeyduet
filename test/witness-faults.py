#!/usr/bin/env python3
# SPDX-License-Identifier: MIT-0
"""Try to break the automatic failover of bin/duetwitness. One call is one rig that runs scenarios in turn.

  test/witness-faults.py f1:20 f5:20            20 runs of f1, then 20 of f5
  test/witness-faults.py f7/pair-before:5       one variant only
  test/witness-faults.py --list                 scenarios and variants
  test/witness-faults.py --bin DIR f8:3         the same with a changed copy of bin/, to see that the checks can fail
  test/witness-faults.py --table FILE...        a table from result files

Everything runs in containers on one Docker host: two Valkey nodes, one agent each, the witness, a tap on the
witness links and a client. The node link, the two witness links and the two client links are networks of their own.
The client writes to both nodes all the time, with and without WAIT, and records every reply.

A run fails when a write that WAIT confirmed is missing on the surviving primary or on its replica, when a write
gate was open although the record did not say SOLO for that node, when the record went back, or when the scenario
expected something else. Plain writes that are lost, and the time in which both nodes accepted writes, are counted.

Docker only. Needs an image with nft (WITNESS_FAULTS_NFT_IMAGE). The clock scenarios also need one with gcc
(WITNESS_FAULTS_CC_IMAGE). Nothing is pulled. Use --slot 1, 2, 3... to run several rigs at a time.
"""
import argparse
import collections
import concurrent.futures
import json
import os
import random
import secrets
import shutil
import signal
import statistics
import subprocess
import sys
import threading
import time

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
IMAGE = os.environ.get("VALKEYDUET_IMAGE", "docker.io/valkey/valkey:9.2")
PY_IMAGE = os.environ.get("WITNESS_FAULTS_PYTHON_IMAGE", "python:3.12-alpine")
NFT_IMAGE = os.environ.get("WITNESS_FAULTS_NFT_IMAGE", "registry.k8s.io/kube-proxy:v1.36.1")
CC_IMAGE = os.environ.get("WITNESS_FAULTS_CC_IMAGE", "ros:humble-ros-base")
SOCKET = "/var/run/docker.sock"
NET = os.environ.get("WITNESS_FAULTS_NET", "10.88")
now = time.monotonic

CLOCK_C = r"""
/* A wall clock and a boot clock that can be moved for one process. The offsets are two int64 of nanoseconds in
   /data/.clock: wall, and monotonic (applied to CLOCK_MONOTONIC in Valkey and to CLOCK_BOOTTIME everywhere).
   No C library, so that one file works with glibc and with musl. */
struct ts { long s, n; };
struct tv { long s, u; };
#if defined(__aarch64__)
static long sys(long n, long a, long b, long c, long d, long e, long f) {
  register long x8 __asm__("x8") = n, x0 __asm__("x0") = a, x1 __asm__("x1") = b, x2 __asm__("x2") = c;
  register long x3 __asm__("x3") = d, x4 __asm__("x4") = e, x5 __asm__("x5") = f;
  __asm__ volatile("svc 0" : "+r"(x0) : "r"(x8), "r"(x1), "r"(x2), "r"(x3), "r"(x4), "r"(x5) : "memory");
  return x0;
}
enum { GETTIME = 113, OPENAT = 56, MMAP = 222 };
#else
static long sys(long n, long a, long b, long c, long d, long e, long f) {
  long r; register long r10 __asm__("r10") = d, r8 __asm__("r8") = e, r9 __asm__("r9") = f;
  __asm__ volatile("syscall" : "=a"(r) : "a"(n), "D"(a), "S"(b), "d"(c), "r"(r10), "r"(r8), "r"(r9) : "rcx", "r11", "memory");
  return r;
}
enum { GETTIME = 228, OPENAT = 257, MMAP = 9 };
#endif
static volatile long *off; static int tried;
static long offset(int clock) {
  if (!off && !tried) {
    long fd = sys(OPENAT, -100, (long)"/data/.clock", 0, 0, 0, 0);
    if (fd >= 0) { long p = sys(MMAP, 0, 16, 1, 1, fd, 0); if (p > 0 || p < -4096) off = (long *)p; }
    if (!off) tried = 1;
  }
  if (!off) return 0;
  if (clock == 0 || clock == 5) return off[0];
#ifdef MONOTONIC_TOO
  if (clock == 1 || clock == 4 || clock == 6) return off[1];
#endif
  return clock == 7 ? off[1] : 0;
}
int clock_gettime(int clock, struct ts *t) {
  long r = sys(GETTIME, clock, (long)t, 0, 0, 0, 0);
  if (r) return -1;
  long n = t->n + offset(clock) % 1000000000, s = t->s + offset(clock) / 1000000000;
  if (n < 0) { n += 1000000000; s--; }
  if (n >= 1000000000) { n -= 1000000000; s++; }
  t->s = s; t->n = n;
  return 0;
}
int gettimeofday(struct tv *v, void *z) { struct ts t; clock_gettime(0, &t); v->s = t.s; v->u = t.n / 1000; return 0; }
long time(long *p) { struct ts t; clock_gettime(0, &t); if (p) *p = t.s; return t.s; }
"""


def docker(*argv, **kw):
    """The output of one docker command. An error raises unless check=False."""
    p = subprocess.run(("docker",) + argv, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                       timeout=kw.get("timeout", 120))
    text = p.stdout.decode("utf-8", "replace").strip()
    if p.returncode and kw.get("check", True):
        raise RuntimeError("docker %s: %s" % (" ".join(argv[:4]), text[-400:]))
    return text


def together(*jobs):
    with concurrent.futures.ThreadPoolExecutor(max(1, len(jobs))) as pool:
        return [f.result() for f in [pool.submit(j) for j in jobs]]


def other(n):
    return "b" if n == "a" else "a"


class Stuck(Exception):
    pass


class Part:
    """A container that is told what to do on stdin and answers on stdout."""

    def __init__(self, name, argv, on_event):
        self.name, self.on_event, self.events, self.cond = name, on_event, [], threading.Condition()
        self.replies, self.count = {}, 0
        self.p = subprocess.Popen(["docker", "run", "-i", "--name", name] + argv, stdin=subprocess.PIPE,
                                  stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
        threading.Thread(target=self.read, daemon=True).start()
        self.wait(lambda e: e["ev"] == "ready", 30)

    def read(self):
        for line in iter(self.p.stdout.readline, b""):
            try:
                e = json.loads(line.decode())
            except ValueError:
                continue
            with self.cond:
                if e["ev"] == "reply":
                    self.replies[e["id"]] = e
                elif not self.on_event(e):
                    self.events.append(e)
                self.cond.notify_all()

    def wait(self, test, seconds):
        end = now() + seconds
        with self.cond:
            while True:
                for i, e in enumerate(self.events):
                    if test(e):
                        return self.events.pop(i)
                if now() >= end:
                    raise Stuck("%s: nothing happened in %g s" % (self.name.split("-")[-1], seconds))
                self.cond.wait(0.5)

    def tell(self, **d):
        self.p.stdin.write((json.dumps(d) + "\n").encode())
        self.p.stdin.flush()

    def ask(self, seconds=60, **d):
        self.count += 1
        n = self.count
        self.tell(id=n, **d)
        end = now() + seconds
        with self.cond:
            while n not in self.replies:
                if now() >= end or self.p.poll() is not None:
                    raise Stuck("%s did not answer to %s" % (self.name.split("-")[-1], d.get("do")))
                self.cond.wait(0.5)
            e = self.replies.pop(n)
        if "error" in e:
            raise RuntimeError(e["error"])
        return e["reply"]


class Rig:
    def __init__(self, args, linktap=False, full=False, clock=False, memory="256m"):
        self.args, self.linktap, self.full, self.clock, self.memory = args, linktap, full, clock, memory
        self.name = "vf-" + secrets.token_hex(4)
        self.work = os.path.join(ROOT, ".work", self.name)
        self.made = []                          # what to remove: (kind, name), in the order it was made
        self.parts = []
        self.record, self.timeline, self.calls, self.beats = None, [], [], {}
        self.drops = collections.defaultdict(set)
        self.runs = 0
        s = "%s.%d" % (NET, args.slot)
        self.ip = {"link-a": s + ".2", "link-b": s + ".3", "link-t": s + ".4", "lan-a": s + ".18", "lan-b": s + ".34",
                   "ga-lan": s + ".19", "gb-lan": s + ".35", "wit-ga": s + ".50", "wit-ta": s + ".51",
                   "wit-gb": s + ".66", "wit-tb": s + ".67", "wit-w": s + ".82", "wit-t": s + ".83",
                   "lb-a": s + ".21", "lb-b": s + ".37"}
        self.nets = {"link": s + ".0/28", "lan-a": s + ".16/28", "lan-b": s + ".32/28", "wit-a": s + ".48/28",
                     "wit-b": s + ".64/28", "wit": s + ".80/28"}

    # ---- setting up and taking down

    def n(self, part):
        return "%s-%s" % (self.name, part)

    def make(self, kind, name, *argv):
        self.made.append((kind, name))
        return docker(*argv) if argv else None

    def on(self, net, ip=None):
        return ["--network", "name=%s%s" % (self.n(net), ",ip=" + ip if ip else "")]

    def up(self):
        os.makedirs(self.work, 0o700)
        for net, subnet in self.nets.items():
            self.make("network", self.n(net), "network", "create", "--internal", "--subnet", subnet, self.n(net))
        tool = [sys.executable, os.path.join(self.args.bin, "valkeyduet")]
        secret = subprocess.run(tool + ["secret"], stdout=subprocess.PIPE, check=True).stdout.decode()
        self.write("secret", secret)
        password = secrets.token_urlsafe(24) + "\n"
        for n in "ab":
            os.makedirs(os.path.join(self.work, "conf-" + n), 0o700)
            self.write("conf-%s/admin.pw" % n, password)
        for cluster, where in (("pair", "keys"), ("strange", "keys-other")):
            subprocess.run([sys.executable, os.path.join(self.args.bin, "duetwitness"), "keygen", "--cluster", cluster, "--out",
                            os.path.join(self.work, where)], stdout=subprocess.DEVNULL, check=True)
        image, preload = IMAGE, []
        if self.clock:
            image = self.clock_image()
            preload = ["-e", "AGENT_PRELOAD=/clock/agent.so", "-v", os.path.join(self.work, "clock") + ":/clock:ro"]
        env = dict(os.environ, VALKEYDUET_RUNTIME="docker")

        def node(n):
            peer = {"a": "b", "b": "a"}[n]
            if self.linktap:
                peer_at = self.ip["link-t"] + (":6379" if peer == "a" else ":6380")
                self_at = self.ip["link-t"] + (":6379" if n == "a" else ":6380")
            else:
                peer_at, self_at = self.ip["link-" + peer], self.ip["link-" + n]
            self.made += [("volume", self.n("v%s-data" % n)), ("container", self.n("v" + n))]
            if self.clock:
                self.set_clock(n, 0, 0)
            p = subprocess.run(tool + ["up", "--witness", "--role", "primary" if n == "a" else "replica", "--name", self.n("v" + n),
                                       "--peer", peer_at, "--announce", self_at, "--secret-file", os.path.join(self.work, "secret"),
                                       "--conf", os.path.join(self.work, "conf-" + n), "--data", self.n("v%s-data" % n),
                                       "--image", image, "--publish", "127.0.0.1::6379"]
                               + self.on("lan-" + n, self.ip["lan-" + n]) + self.on("link", self.ip["link-" + n]),
                               stdout=subprocess.PIPE, stderr=subprocess.STDOUT, env=env)
            if p.returncode:
                raise RuntimeError(p.stdout.decode())
            docker("update", "--memory", self.memory, "--memory-swap", self.memory, self.n("v" + n))
        if self.linktap:
            self.lt = self.part("lt", self.on("link", self.ip["link-t"]), ["linktap", self.ip["link-a"], self.ip["link-b"]])
        together(lambda: node("a"), lambda: node("b"))
        keys = ["-v", os.path.join(self.work, "keys") + ":/keys:ro", "-v", os.path.join(self.work, "keys-other") + ":/keys-other:ro"]
        vol = []
        if self.full:
            self.make("volume", self.n("wvol"), "volume", "create", "-d", "local", "-o", "type=tmpfs", "-o", "device=tmpfs",
                      "-o", "o=size=256k", self.n("wvol"))
            vol = ["-v", self.n("wvol") + ":/vol"]
        self.run("w", self.on("wit", self.ip["wit-w"]) + keys + vol, ["witness", self.ip["wit-w"] + ":8010"])
        self.tap = self.part("t", self.on("wit", self.ip["wit-t"]) + self.on("wit-a", self.ip["wit-ta"])
                             + self.on("wit-b", self.ip["wit-tb"]) + keys,
                             ["tap", self.ip["wit-w"] + ":8010", self.ip["wit-ta"], self.ip["wit-tb"], "127.0.0.1"])
        for n in "ab":
            data = ["-v", self.n("v%s-data" % n) + ":/data:ro"] if self.clock else []
            key = ["-v", os.path.join(self.work, "keys", n + ".key") + ":/keys/%s.key:ro" % n]
            self.run("g" + n, self.on("wit-" + n, self.ip["wit-g" + n]) + self.on("lan-" + n, self.ip["g%s-lan" % n]) + key + data
                     + preload + ["-e", "RIG=" + self.name, "-v", SOCKET + ":" + SOCKET, "-v", self.inside() + ":/usr/local/bin/docker:ro"],
                     ["agent", n, self.ip["wit-t" + n] + ":8010", self.n("v" + n)])
        self.lb = self.part("lb", self.on("lan-a", self.ip["lb-a"]) + self.on("lan-b", self.ip["lb-b"]),
                            ["lb"] + ["%s=%s,%s" % (n, self.ip["lan-" + n], self.ip["g%s-lan" % n]) for n in "ab"])
        self.client = self.part("c", self.on("lan-a") + self.on("lan-b") + ["-v", self.work + ":/out"],
                                ["client"] + ["%s=%s:6379:/out/conf-%s/admin.pw" % (n, self.ip["lan-" + n], n) for n in "ab"]
                                + ["lb=%s:7000" % self.ip["lb-a"], "announce=%s:a" % self.ip["link-a"], "announce=%s:b" % self.ip["link-b"]])
        end = now() + 30
        while "recorded" not in self.op("init", "--primary", "a"):
            if now() > end:
                raise Stuck("init was refused")
            time.sleep(0.5)
        self.recover()

    def inside(self):
        """A copy, executable, so that a change of the tree during a long run does not reach the rig."""
        path = os.path.join(self.work, "inside.py")
        if not os.path.exists(path):
            shutil.copy(os.path.join(HERE, "witness_faults_inside.py"), path)
            os.chmod(path, 0o755)
            os.makedirs(os.path.join(self.work, "duet"))
            shutil.copytree(self.args.bin, os.path.join(self.work, "duet", "bin"))
        return path

    def write(self, name, text):
        path = os.path.join(self.work, name)
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w") as f:
            f.write(text)
        return path

    def base(self, options):
        script = self.inside()
        return ["--pull", "never", "--memory", "128m", "-v", script + ":/inside.py:ro",
                "-v", os.path.join(self.work, "duet") + ":/duet:ro"] + options + [PY_IMAGE, "python3", "-u", "/inside.py"]

    def run(self, part, options, argv):
        self.make("container", self.n(part), "run", "-d", "--name", self.n(part), *(self.base(options) + argv))

    def part(self, part, options, argv):
        self.make("container", self.n(part))
        p = Part(self.n(part), self.base(options) + argv, self.event)
        self.parts.append(p)
        return p

    def clock_image(self):
        where = os.path.join(self.work, "clock")
        os.makedirs(where)
        self.write("clock/clock.c", CLOCK_C)
        flags = "-shared -fPIC -nostdlib -fno-builtin -fno-stack-protector -O2"
        docker("run", "--rm", "--pull", "never", "-v", where + ":/w", "--entrypoint", "sh", CC_IMAGE, "-c",
               "cd /w && gcc %s -DMONOTONIC_TOO -o valkey.so clock.c && gcc %s -o agent.so clock.c && chmod 755 *.so" % (flags, flags))
        tmp, tag = self.n("img"), "localhost/%s:clock" % self.name
        self.make("container", tmp, "create", "--pull", "never", "--name", tmp, IMAGE)
        docker("cp", os.path.join(where, "valkey.so"), tmp + ":/usr/lib/duetclock.so")
        self.make("image", tag, "commit", "--change", "ENV LD_PRELOAD=/usr/lib/duetclock.so", tmp, tag)
        return tag

    def set_clock(self, n, wall, mono):
        """Seconds added to the clocks of node N. A page shared by all containers that map the file."""
        docker("run", "--rm", "--pull", "never", "-v", self.n("v%s-data" % n) + ":/d", "--entrypoint", "python3", PY_IMAGE, "-c",
               "import os,struct,sys; fd=os.open('/d/.clock',os.O_RDWR|os.O_CREAT,0o644); os.pwrite(fd,struct.pack('<qq',*[int(float(x)*1e9) "
               "for x in sys.argv[1:]]),0)", str(wall), str(mono))

    def down(self):
        for p in self.parts:
            p.p.kill()
        order = {"container": 0, "volume": 1, "network": 2, "image": 3}
        for kind, name in sorted(self.made, key=lambda x: order[x[0]]):
            if kind == "container":
                docker("rm", "-f", "-v", name, check=False)
            elif kind == "image":
                docker("image", "rm", "-f", name, check=False)
            else:
                docker(kind, "rm", name, check=False)
        shutil.rmtree(self.work, ignore_errors=True)

    # ---- what the tap saw

    def event(self, e):
        if e["ev"] != "call":
            return False
        self.calls.append(e)
        if e["op"] == "beat" and e.get("beat"):
            self.beats[e["sender"]] = (e["beat"], now())
        r = e.get("record")
        if r and e.get("problem") in (None, "frozen"):
            overtaken = self.record and r["gen"] < self.record["gen"] and e["t0"] <= self.timeline[-1][1]
            if r != self.record and not overtaken:      # two answers can cross on their way here
                self.timeline.append((e["t0"], e["t"], r))
                self.record = r
        return False if e["op"] in ("solo", "pair", "promote", "finish") and e.get("done") else True

    def beat(self, n):
        b, at = self.beats.get(n, (None, 0))
        return b if b and now() - at < 4 else {}

    def leads(self, n):
        r, b = self.record, self.beat(n)
        return bool(r and r["primary"] == n and b.get("role") == "primary" and b.get("run") == r["primary_run"])

    def until(self, test, seconds, what):
        end = now() + seconds
        while not test():
            if now() > end:
                raise Stuck("%s did not happen in %g s. The record is %s" % (what, seconds, self.show()))
            time.sleep(0.05)

    def show(self):
        r = self.record
        return "%d %s(%s)" % (r["gen"], r["mode"], r["primary"]) if r else "none"

    # ---- faults

    def drop(self, part, way, ip, percent=100):
        self.drops[part].add((way, ip, percent))

    def apply(self, *parts):
        """Write the rules of these containers anew, in the network namespace of each."""
        def one(part):
            text = "add table inet f; flush table inet f; add chain inet f i { type filter hook input priority 0; }; " \
                   "add chain inet f o { type filter hook output priority 0; }; "
            for way, ip, percent in sorted(self.drops[part]):
                chance = "" if percent == 100 else "numgen random mod 100 < %d " % percent
                text += "add rule inet f %s ip %s %s %sdrop; " % (way, "saddr" if way == "i" else "daddr", ip, chance)
            docker("run", "--rm", "--pull", "never", "--memory", "64m", "--cap-add", "NET_ADMIN", "--network",
                   "container:" + self.n(part), "--entrypoint", "nft", NFT_IMAGE, text)
        together(*[lambda p=p: one(p) for p in parts])

    def cut_link(self, at):
        ip = self.ip["link-" + other(at)]
        self.drop("v" + at, "i", ip)
        self.drop("v" + at, "o", ip)
        self.apply("v" + at)

    def cut_witness(self, n):
        """At the side of the tap, which is never paused or killed."""
        ip = self.ip["wit-g" + n]
        self.drop("t", "i", ip)
        self.drop("t", "o", ip)
        self.apply("t")

    def heal(self, *parts):
        parts = parts or tuple(self.drops)
        for p in parts:
            self.drops[p].clear()
        live = self.running()
        self.apply(*[p for p in parts if self.n(p) in live])

    def heal_witness(self, n):
        self.drops["t"] = {d for d in self.drops["t"] if d[1] != self.ip["wit-g" + n]}
        self.apply("t")

    def running(self):
        return docker("ps", "--filter", "name=" + self.name, "--format", "{{.Names}}").split()

    def kill(self, *parts):
        together(*[lambda p=p: docker("kill", self.n(p), check=False) for p in parts])

    def start(self, *parts):
        """A restart gives a new network namespace, so the cuts are set again."""
        together(*[lambda p=p: docker("start", self.n(p)) for p in parts])
        self.apply(*[p for p in parts if self.drops[p]])

    def pause(self, *parts):
        together(*[lambda p=p: docker("pause", self.n(p)) for p in parts])

    def unpause(self, *parts):
        together(*[lambda p=p: docker("unpause", self.n(p)) for p in parts])

    def rules(self, *rules):
        self.tap.tell(do="rules", rules=[dict({"n": -1}, **r) for r in rules])

    def op(self, cmd, *argv):
        """An operator command, through the tap so that it is on record there."""
        return docker("exec", self.n("t"), "python3", "/duet/bin/duetwitness", cmd, "--witness", "127.0.0.1:8010", "--key-file",
                      self.operator_key(), *argv, check=False)

    def operator_key(self):
        if not getattr(self, "opkey", None):
            docker("exec", self.n("t"), "sh", "-c", "umask 077; cat /keys/operator.key > /operator.key")
            self.opkey = "/operator.key"
        return self.opkey

    def mark(self, name):
        return self.client.ask(do="mark", name=name)

    def command(self, node, *cmd, **kw):
        return self.client.ask(do="command", node=node, cmd=cmd, seconds=kw.get("timeout", 30) + 10, timeout=kw.get("timeout", 30))

    def ready(self):
        """The nodes whose agent answers 200 on /primary, such as "a", "ab" or "none"."""
        ask = "import urllib.request as u; print(u.urlopen('http://127.0.0.1:8009/primary', timeout=3).status)"
        return "".join(n for n in "ab" if docker("exec", self.n("g" + n), "python3", "-c", ask, check=False) == "200") or "none"

    # ---- back to PAIR

    def recover(self, limit=150):
        """End every fault and bring the pair back to PAIR. Returns what a person had to do for that."""
        self.rules()
        paused = docker("ps", "--filter", "status=paused", "--filter", "name=" + self.name, "--format", "{{.Names}}").split()
        if paused:
            self.unpause(*[p[len(self.name) + 1:] for p in paused])
        if self.linktap:
            self.lt.tell(do="hold", ways=[])
        self.heal()
        live = self.running()
        gone = [p for p in ("w", "va", "vb", "ga", "gb") if self.n(p) not in live]
        if gone:
            self.start(*gone)
        acts, since, end = [], {}, now() + limit

        def lasting(what, seconds):
            for k in list(since):
                if k != what:
                    del since[k]
            return now() - since.setdefault(what, now()) >= seconds
        while now() < end:
            time.sleep(0.2)
            r = self.record
            if not r:
                continue
            p, q = r["primary"], other(r["primary"])
            bp, bq = self.beat(p), self.beat(q)
            if not bp or not bq:
                continue
            if (r["mode"] == "PAIR" and self.leads(p) and bq["role"] == "replica" and bq["run"] == r["replica_run"]
                    and bp["applied"] == bq["applied"] == r["gen"] and not bq["holds"]):
                if lasting("paired", 0.8):
                    return acts
            elif r["mode"] == "SOLO" and self.leads(p) and bq["role"] == "replica" and bq["holds"]:
                if lasting("holds", 1.5):
                    acts.append("rejoin " + q)
                    out = docker("exec", self.n("g" + q), "python3", "/duet/bin/duetwitness", "rejoin", "--key-file", "/state.key",
                                 "--name", self.n("v" + q), "--runtime", "docker", "--state", "/state", "--yes", "--no-diff", check=False)
                    if "REJOINED" not in out:
                        self.last_rejoin = out
                    since.clear()
            elif bp["run"] != r["primary_run"] and (r["mode"] != "PAIR" or bq["run"] != r["replica_run"]):
                if lasting("lost", 5):
                    self.mark("force")
                    acts.append("force " + p)
                    out = self.op("force", "--node", p, "--peer-fenced", "TEST-1", "--accept-data-loss")
                    if "recorded" not in out:
                        raise Stuck("force: " + out)
                    since.clear()
            elif r["mode"] == "SWITCHING":
                if lasting("switching", 15):
                    q = q if bq["role"] == "primary" else p
                    acts.append("force %s out of SWITCHING" % q)
                    self.op("force", "--node", q, "--peer-fenced", "TEST-1", "--accept-data-loss")
                    since.clear()
            else:
                since.clear()
        raise Stuck("no PAIR after %d s. The record is %s, a: %s, b: %s %s" % (limit, self.show(), self.beat("a"), self.beat("b"),
                                                                               getattr(self, "last_rejoin", "")))

    # ---- one run

    def begin(self, rate=100, lb=False):
        """An empty pair in PAIR, and the client writing to both nodes. Returns (primary, replica)."""
        p = self.record["primary"]
        self.command(p, "FLUSHALL")
        self.runs += 1
        self.client.ask(do="start", run="r%d" % self.runs, rate=rate, lb=lb)
        self.first_call, self.first_step = len(self.calls), len(self.timeline) - 1
        del self.tap.events[:]
        time.sleep(2 + random.uniform(0, 1))    # PAIR falls on a tick of an agent. The fault must not
        self.mark("fault")
        return p, other(p)

    def gate_violations(self, samples):
        """Samples of an open gate on a primary while the record cannot have been SOLO for that node."""
        steps = self.timeline[self.first_step:]
        bad = []
        for t0, t1, node, role, gate, run, _, lag in samples:
            if role != "master" or gate:
                continue
            for i, (c0, c1, r) in enumerate(steps):
                end = steps[i + 1][1] if i + 1 < len(steps) else 1e18
                if (c0 <= t1 or i == 0) and t0 <= end and r["mode"] == "SOLO" and r["primary"] == node:
                    break
            else:
                bad.append([t0, node, run])
        return bad

    def record_faults(self):
        """The generation must not go back, and one generation must not have two contents."""
        seen, last, bad = {}, 0, []
        for e in self.calls[self.first_call:]:
            r = e.get("record")
            if not r or e.get("problem") not in (None, "frozen"):
                continue
            if r["gen"] < last and e["t0"] > at:
                bad.append("generation %d after %d" % (r["gen"], last))
            if seen.setdefault(r["gen"], r) != r:
                bad.append("two records with generation %d" % r["gen"])
            if r["gen"] >= last:
                last, at = r["gen"], e["t"]
        return sorted(set(bad))

    def finish(self, quiet=None):
        acts = self.recover()
        time.sleep(1)
        self.client.ask(do="stop")
        p = self.record["primary"]
        res = self.client.ask(do="analyse", node=p, quiet=quiet, seconds=120)
        copy = self.client.ask(do="analyse", node=other(p), seconds=120)
        res["confirmed_missing_on_replica"] = copy["confirmed_missing"]
        gate = self.gate_violations(self.client.ask(do="samples", seconds=120))
        res["gate_violations"], res["gate_first"] = len(gate), gate[:3]
        res["record_faults"], res["acts"], res["survivor"] = self.record_faults(), acts, p
        res["load_mac"] = round(os.getloadavg()[0], 1)
        t0 = dict(res["marks"]).get("fault", 0)
        res["history"] = ["%+.1f %d %s(%s)" % (c1 - t0, r["gen"], r["mode"], r["primary"]) for c0, c1, r in self.timeline[self.first_step + 1:]]
        return res

    def keep(self, where):
        """The evidence of a run that failed."""
        os.makedirs(where, exist_ok=True)
        with open(os.path.join(where, "tap.jsonl"), "w") as f:
            for e in self.calls[self.first_call:]:
                f.write(json.dumps(e, sort_keys=True) + "\n")
        for part in ("ga", "gb", "w"):
            with open(os.path.join(where, part + ".log"), "w") as f:
                f.write(docker("logs", self.n(part), check=False).replace(self.name, "vf") + "\n")
        for n in "ab":
            with open(os.path.join(where, "v%s.log" % n), "w") as f:
                f.write(docker("logs", "--tail", "400", self.n("v" + n), check=False) + "\n")
        try:
            with open(os.path.join(where, "nodes.txt"), "w") as f:
                f.write("asked answered node role gate_closed process offset lag\n")
                for row in self.client.ask(do="samples"):
                    f.write(" ".join(str(x) for x in row) + "\n")
            self.client.ask(do="dump", path="/out/client.txt")
            shutil.copy(os.path.join(self.work, "client.txt"), where)
        except (Stuck, RuntimeError):
            pass


# ---------------------------------------------------------------- the scenarios
# Each takes the rig and a variant and returns (result, [what was wrong]). The numbers are those of the design.

SCENARIOS = collections.OrderedDict()


def scenario(name, variants, about, **rig):
    def add(fn):
        SCENARIOS[name] = (fn, variants, about, rig)
        return fn
    return add


def taken_over(res, n):
    return any("SOLO(%s)" % n in h or "PAIR(%s)" % n in h for h in res["history"])


@scenario("f1", ["process", "machine", "restart"], "kill the primary under load: alone, with its agent, or so that it is back at once")
def f1(rig, variant):
    p, r = rig.begin()
    rig.kill("v" + p, *(["g" + p] if variant == "machine" else []))
    if variant == "restart":
        rig.start("v" + p)
    rig.until(lambda: rig.leads(r), 40, "the takeover")
    time.sleep(3)
    res = rig.finish()
    return res, ["both nodes accepted writes"] if res["both_ms"] else []


def paused(rig, variant, seconds, clock=False):
    """Freeze the primary and its agent. The cuts are made at the other ends, which are not frozen."""
    p, r = rig.begin()
    rig.pause("v" + p, "g" + p)
    t0 = now()
    if variant != "links-up":
        jobs = [lambda: rig.cut_link(r)]
        if variant == "isolated":
            jobs.append(lambda: rig.cut_witness(p))
        together(*jobs)
    time.sleep(1)
    rig.client.ask(do="burst", node=p, n=50)
    if clock:
        time.sleep(max(0, t0 + seconds - 1 - now()))
        rig.offset = getattr(rig, "offset", {})
        rig.offset[p] = rig.offset.get(p, 0) - seconds
        rig.set_clock(p, rig.offset[p], rig.offset[p])
    time.sleep(max(0, t0 + seconds - now()))
    rig.mark("resume")
    rig.unpause("v" + p, "g" + p)
    time.sleep(12)
    if variant == "isolated":
        rig.until(lambda: rig.leads(r), 40, "the takeover")
        time.sleep(8)
    res = rig.finish()
    res["took_over"] = taken_over(res, r)
    return res, []


@scenario("f2-5", ["links-up", "link-cut", "isolated"], "freeze the primary and its agent for 5 s with writes queued")
def f2_5(rig, variant):
    return paused(rig, variant, 5)


@scenario("f2-30", ["links-up", "link-cut", "isolated"], "the same for 30 s")
def f2_30(rig, variant):
    return paused(rig, variant, 30)


@scenario("f2-120", ["links-up", "link-cut", "isolated"], "the same for 120 s")
def f2_120(rig, variant):
    return paused(rig, variant, 120)


@scenario("f2-vm", ["isolated", "link-cut"], "freeze for 30 s and hide the lost time from Valkey and the agent, as a resumed VM can", clock=True)
def f2_vm(rig, variant):
    return paused(rig, variant, 30, clock=True)


SPIN = "local t = os.clock() while os.clock() - t < tonumber(ARGV[1]) do end return 1"


@scenario("f3", ["lua", "lua-isolated", "slow-loop", "slow-loop-isolated", "aof-rewrite", "aof-rewrite-isolated"],
          "cut the link while the primary is busy with one long script, many short ones, or a rewrite of 100 MB", memory="640m")
def f3(rig, variant):
    p, r = rig.record["primary"], other(rig.record["primary"])
    p, r = rig.begin()
    kind = variant.replace("-isolated", "")
    busy = threading.Event()
    if kind == "aof-rewrite":
        rig.command(p, "EVAL", "for i = 1, 1000 do redis.call('SET', 'big:' .. i, string.rep(tostring(i % 10), 100000)) end return 1", 0)
        time.sleep(3)

        def again():
            while not busy.wait(0.5):
                try:
                    rig.command(p, "BGREWRITEAOF", timeout=3)
                except (Stuck, RuntimeError):
                    pass
        threading.Thread(target=again, daemon=True).start()
    elif kind == "lua":
        rig.client.ask(do="background", node=p, cmd=["EVAL", SPIN, 0, 18])
    else:
        rig.client.ask(do="background", node=p, cmd=["EVAL", SPIN, 0, 3], times=7)
    together(*([lambda: rig.cut_link(p)] + ([lambda: rig.cut_witness(p)] if "isolated" in variant else [])))
    time.sleep(12)
    try:
        rig.client.ask(do="burst", node=p, n=50)
    except (Stuck, RuntimeError):
        pass                                # the node was closed to clients already
    time.sleep(14)
    busy.set()
    res = rig.finish()
    res["took_over"] = taken_over(res, r)
    return res, []


@scenario("f4", ["isolated", "link-cut"], "set the wall clock of the primary's Valkey back 60 s during a cut", clock=True)
def f4(rig, variant):
    p, r = rig.begin()
    together(*([lambda: rig.cut_link(p)] + ([lambda: rig.cut_witness(p)] if variant == "isolated" else [])))
    rig.mark("cut")
    rig.offset = getattr(rig, "offset", {})
    rig.offset[p] = rig.offset.get(p, 0) - 60
    rig.set_clock(p, rig.offset[p], 0)
    rig.mark("step")
    time.sleep(35)
    ready = rig.ready()                     # what both agents would tell a balancer now
    time.sleep(45)
    res = rig.finish()
    res["took_over"], res["primary_200"] = taken_over(res, r), ready
    return res, []


@scenario("f5", ["at-primary", "at-replica"], "cut only the link between the nodes for 20 s")
def f5(rig, variant):
    p, r = rig.begin()
    rig.cut_link(p if variant == "at-primary" else r)
    time.sleep(20)
    res = rig.finish()
    return res, ["both nodes accepted writes"] if res["both_ms"] else []


@scenario("f6", ["solo", "pair", "pair-late", "promote", "promote-late", "finish"],
          "lose or delay only the witness's answers, in every kind of change")
def f6(rig, variant):
    p, r = rig.begin()
    wrong = []

    def held(op, sender):
        rig.rules({"op": [op], "from": sender, "do": "drop-reply", "then_beats": True})

    def granted(op):
        return rig.tap.wait(lambda e: e["ev"] == "call" and e["op"] == op and e["done"], 40)

    def released(name):
        rig.tap.tell(do="release", name=name)
        e = rig.tap.wait(lambda e: e["ev"] == "released", 10)
        last = [c for c in rig.calls if c.get("note") == "delivered late"]
        if last and last[-1]["done"]:
            wrong.append("a request that arrived late was carried out")
        return "status %s, done %s" % (e["status"], last[-1]["done"] if last else None)
    if variant == "solo":
        held("solo", p)
        rig.cut_link(p)
        granted("solo")
        time.sleep(10)
    elif variant == "promote":
        held("promote", r)
        rig.kill("v" + p, "g" + p)
        granted("promote")
        time.sleep(15)
    elif variant == "finish":
        rig.rules({"op": ["finish"], "from": None, "do": "drop-reply", "then_beats": True})
        t = threading.Thread(target=lambda: rig.op("switch", "--timeout", "12"))
        t.start()
        granted("finish")
        t.join()
    elif variant == "pair":
        held("pair", p)
        rig.kill("v" + r)
        rig.until(lambda: rig.record["mode"] == "SOLO", 20, "SOLO")
        rig.start("v" + r)
        granted("pair")
        time.sleep(4)
        rig.kill("v" + r)                   # now the primary must stay closed, because the record says PAIR
        time.sleep(8)
    elif variant == "pair-late":
        rig.rules({"op": ["pair"], "from": p, "do": "late", "name": "x"})
        rig.kill("v" + r)
        rig.until(lambda: rig.record["mode"] == "SOLO", 20, "SOLO")
        gen = rig.record["gen"]
        rig.start("v" + r)
        rig.tap.wait(lambda e: e["ev"] == "late", 40)
        rig.kill("v" + r)
        rig.until(lambda: rig.record["gen"] > gen, 20, "a new SOLO")
        time.sleep(1.5)
        late = released("x")
        time.sleep(4)
    else:
        rig.rules({"op": ["promote"], "from": r, "do": "late", "name": "x"})
        rig.cut_link(p)
        rig.cut_witness(p)
        rig.tap.wait(lambda e: e["ev"] == "late", 40)
        rig.heal()
        time.sleep(6)
        late = released("x")
        rig.rules()
        time.sleep(4)
    res = rig.finish()
    if variant.endswith("late"):
        res["late"] = late
    return res, wrong


POINTS = collections.OrderedDict([
    # point: (who is killed, how: before or after the witness decided, or at a line of the agent's log)
    ("solo-before", ("p", "solo", "before")), ("solo-after", ("p", "solo", "after")), ("solo-open", ("p", "solo", "open the write gate")),
    ("pair-close", ("p", "pair", "close the write gate, to make")), ("pair-before", ("p", "pair", "before")), ("pair-after", ("p", "pair", "after")),
    ("promote-detach", ("r", "promote", "detach from the silent primary")), ("promote-before", ("r", "promote", "before")),
    ("promote-after", ("r", "promote", "after")), ("promote-lead", ("r", "promote", "become the primary")),
    ("switch-hand", ("p", "finish", "hand over to the other node")), ("finish-before", (None, "finish", "before")),
    ("finish-after", (None, "finish", "after"))])


@scenario("f7", list(POINTS), "kill the agent before and after every change of the record, and at each step that follows")
def f7(rig, variant):
    p, r = rig.begin()
    who, op, how = POINTS[variant]
    victim = {"p": p, "r": r, None: None}[who]
    if how in ("before", "after"):
        rig.rules({"op": [op], "from": victim, "do": "barrier-" + how, "name": "x", "n": 1})
    else:
        docker("exec", rig.n("g" + victim), "python3", "-c", "import json,sys; json.dump({'text': sys.argv[1], 'delay': float(sys.argv[2])}, open('/fuse', 'w'))",
               how, "%.3f" % random.choice([0, 0, 0.005, 0.02, 0.05]))
    if op == "solo":
        rig.cut_link(p)
    elif op == "pair":
        rig.kill("v" + r)
        time.sleep(4)
        rig.start("v" + r)
    elif op == "promote":
        rig.kill("v" + p, "g" + p)
    else:
        threading.Thread(target=lambda: rig.op("switch", "--timeout", "10"), daemon=True).start()
    if how in ("before", "after"):
        rig.tap.wait(lambda e: e["ev"] == "barrier", 40)
        if victim is None:
            victim = [c for c in rig.calls if c["op"] == op or c["op"] == "beat"][-1]["sender"]
            rig.kill("ga", "gb")
        else:
            rig.kill("g" + victim)
        rig.tap.tell(do="go", name="x")
    else:
        rig.until(lambda: rig.n("g" + victim) not in rig.running(), 40, "the fuse")
    time.sleep(3)
    rig.start(*(["g" + victim] if who else ["ga", "gb"]))
    time.sleep(8)
    if op == "promote":
        rig.until(lambda: rig.leads(r), 40, "the takeover")
        time.sleep(2)
    return rig.finish(), []


@scenario("f8", ["early", "paired"], "kill the replica just after it confirmed, cut the last second off its file, restart it, kill the primary")
def f8(rig, variant):
    p, r = rig.begin()
    size = "for f in /data/appendonlydir/*.incr.aof; do echo $f $(stat -c %s $f); done | tail -1"
    path, before = docker("exec", rig.n("v" + r), "sh", "-c", size).split()
    time.sleep(1)
    rig.kill("v" + r)
    old = rig.record["replica_run"]
    out = docker("run", "--rm", "--pull", "never", "-v", rig.n("v%s-data" % r) + ":/data", "--entrypoint", "python3", PY_IMAGE, "-c",
                 "import os,sys; p,n=sys.argv[1],int(sys.argv[2]); print(os.path.getsize(p)-n); os.truncate(p,n)", path, before)
    rig.start("v" + r)
    if variant == "paired":
        rig.until(lambda: rig.record["mode"] == "PAIR" and rig.record["replica_run"] != old, 60, "PAIR with the new process")
        time.sleep(random.uniform(0, 1))
    else:
        time.sleep(random.uniform(0, 2.5))
    at_kill = dict(rig.record)
    rig.kill("v" + p)
    time.sleep(20)
    led = rig.leads(r)
    res = rig.finish()
    res["cut_off_bytes"], res["replica_took_over"], res["at_kill"] = int(out), led, at_kill["mode"]
    wrong = []
    if led and at_kill["replica_run"] == old and at_kill["mode"] == "PAIR" and not any("PAIR(%s)" % p in h for h in res["history"]):
        wrong.append("the restarted replica was promoted without a new PAIR")
    if variant == "paired" and not led:
        wrong.append("no takeover")
    return res, wrong


CUTS = ["before-fsync", "before-rename", "before-dirsync", "before-reply", "after-reply"]


@scenario("f9", [s + k for s in CUTS for k in ("", "-kept")] + ["corrupt-short", "corrupt-bytes", "corrupt-gen", "corrupt-empty"],
          "cut the power of the witness inside a write (unsynced data lost, or kept), or damage its file")
def f9(rig, variant):
    p, r = rig.begin()
    wrong, before = [], dict(rig.record)
    if not variant.startswith("corrupt"):
        cut = {"step": variant.replace("-kept", ""), "keep": variant.endswith("-kept")}
        docker("exec", rig.n("w"), "python3", "-c", "import sys; open('/cut', 'w').write(sys.argv[1])", json.dumps(cut))
        rig.cut_link(p)
        rig.until(lambda: rig.n("w") not in rig.running(), 20, "the power cut")
        time.sleep(1)
        rig.start("w")
        time.sleep(12)
        return rig.finish(), wrong
    path = "/vol/state/pair.json"
    code = {"corrupt-short": "d = d[:len(d) // 2]", "corrupt-bytes": "d = bytes(255 - x for x in d)", "corrupt-empty": "d = b''",
            "corrupt-gen": "import re; d = re.sub(rb'\"gen\":(\\d+)', lambda m: b'\"gen\":%d' % (int(m.group(1)) + 1), d)"}[variant]
    docker("exec", rig.n("w"), "python3", "-c", "p = %r; d = open(p, 'rb').read(); %s; open(p, 'wb').write(d)" % (path, code))
    rig.kill("w")
    rig.start("w")
    n = len(rig.calls)
    rig.cut_link(p)
    time.sleep(12)
    if any(c["done"] and c["op"] != "beat" for c in rig.calls[n:]):
        wrong.append("a change was granted without a readable record")
    rig.heal()
    time.sleep(2)
    if "REFUSED" not in rig.op("init", "--primary", r):
        wrong.append("init accepted the node that is not the primary")
    out = rig.op("init", "--primary", p)
    if "recorded" not in out:
        wrong.append("init was refused: " + out)
    res = rig.finish()
    if rig.record["gen"] <= before["gen"]:
        wrong.append("the generation did not grow")
    return res, wrong


@scenario("f9-full", ["full"], "fill the disk of the witness, cut the link, free the disk", full=True)
def f9_full(rig, variant):
    p, r = rig.begin()
    wrong = []
    docker("exec", rig.n("w"), "sh", "-c", "dd if=/dev/zero of=/vol/fill bs=1k count=1000 2>/dev/null; true")
    n = len(rig.calls)
    rig.cut_link(p)
    time.sleep(12)
    seen = rig.calls[n:]
    if any(c["done"] and c["op"] != "beat" for c in seen):
        wrong.append("a change was granted on a full disk")
    if not any(c["status"] == 500 for c in seen):
        wrong.append("no request failed, so the disk was not full")
    docker("exec", rig.n("w"), "rm", "/vol/fill")
    rig.until(lambda: rig.record["mode"] == "SOLO", 15, "SOLO after the disk was freed")
    time.sleep(3)
    return rig.finish(), wrong


@scenario("f10", ["stale-only", "both"], "restore an old copy of the witness's file while the primary is in SOLO, and let one or both nodes reach it", fresh=True)
def f10(rig, variant):
    p, r = rig.begin()
    f = "/vol/state/pair.json"
    docker("exec", rig.n("w"), "cp", f, "/vol/old.json")
    rig.cut_witness(r)
    rig.cut_link(p)
    rig.until(lambda: rig.record["mode"] == "SOLO" and rig.leads(p), 20, "SOLO")
    time.sleep(3)
    if variant == "stale-only":
        rig.cut_witness(p)
    rig.kill("w")
    docker("cp", rig.n("w") + ":/vol/old.json", os.path.join(rig.work, "old.json"))
    docker("cp", os.path.join(rig.work, "old.json"), rig.n("w") + ":" + f)
    rig.start("w")
    rig.mark("restored")
    if variant == "both":
        time.sleep(3)
    rig.heal_witness(r)
    time.sleep(20)
    split = rig.leads(r)
    rig.mark("healed")
    rig.heal()                              # every link works again
    time.sleep(20)
    ready = rig.ready()
    status = rig.op("status").replace("\n", " | ")
    again = rig.op("init", "--primary", p).splitlines()[-1]
    rig.client.ask(do="stop")
    res = rig.client.ask(do="analyse", node=r if split else p, seconds=60)
    res.update(record_faults=[], gate_violations=0, confirmed_missing_on_replica=0, acts=[], survivor=r if split else p, load_mac=round(os.getloadavg()[0], 1),
               split=split, primary_200=ready, status=status, init_answer=again, history=[rig.show()])
    res["frozen"] = any(c.get("problem") == "frozen" for c in rig.calls[rig.first_call:])
    res["still_both_after_heal"] = ready == "ab"
    if split:
        rig.op("force", "--node", r, "--peer-fenced", "TEST-1", "--accept-data-loss")
        time.sleep(5)
        res["primary_200_after_force"] = rig.ready()
    return res, []


@scenario("f11", ["pair", "flood"], "repeat recorded requests, use the wrong keys, answer the agents with old replies; or repeat an "
          "old request of each agent all the time and kill the primary")
def f11(rig, variant):
    p, r = rig.begin()
    wrong = []
    if variant == "flood":
        rig.tap.tell(do="flood", seconds=30, threads=4)
        time.sleep(3)
        rig.kill("v" + p)
        rig.until(lambda: rig.leads(r), 40, "the takeover")
        flooded = rig.tap.wait(lambda e: e["ev"] == "flooded", 60)
        res = rig.finish()
        res["flood"], res["replayed"] = "%d/s" % (flooded["sent"] / 30), flooded["sent"]
        if flooded["done"]:
            wrong.append("a repeated request was carried out")
        return res, wrong
    together(lambda: rig.op("switch"))          # so that SWITCH and FINISH are among the recorded requests
    rig.until(lambda: rig.record["mode"] == "PAIR" and rig.record["primary"] == r, 20, "the switch")
    time.sleep(2)
    before = dict(rig.record)
    rig.tap.tell(do="replay", times=3)
    replayed = rig.tap.wait(lambda e: e["ev"] == "replayed", 60)["results"]
    if any(done for sender, op, status, done in replayed if op != "state"):
        wrong.append("a repeated request was carried out")
    lines = [json.loads(ln) for ln in docker("exec", rig.n("t"), "python3", "/inside.py", "forge", rig.ip["wit-w"] + ":8010").splitlines() if ln.startswith("{")]
    ends = lines.pop()
    for x in lines:
        if x["done"] is not False and x["done"] is not None or x["status"] == 0:
            wrong.append("%s: %s" % (x["what"], x))
    if not ends["same"]:
        wrong.append("the record moved from %s to %s" % (ends["before"], ends["after"]))
    rig.rules({"op": ["beat"], "from": None, "do": "old-reply", "n": 6})
    time.sleep(4)
    rejected = sum("not authentic" in docker("logs", "--since", "8s", rig.n("g" + n), check=False) for n in "ab")
    if rejected != 2:
        wrong.append("an old reply was not rejected by both agents")
    if rig.record != before:
        wrong.append("the record changed")
    res = rig.finish()
    res["replayed"], res["forged"] = len(replayed), len(lines)
    return res, wrong


@scenario("f12", ["agent-alive", "agent-dead"], "hold the replica's last acknowledgements on the way and hand them over one by one, every 3 s", linktap=True)
def f12(rig, variant):
    p, r = rig.begin()
    if variant == "agent-dead":
        rig.kill("g" + p)
    rig.cut_witness(p)
    rig.lt.tell(do="hold", ways=["a>b", "b>a"])
    rig.mark("hold")
    for _ in range(10):
        time.sleep(3)
        rig.lt.tell(do="credit", way="%s>%s" % (r, p), n=1)
    res = rig.finish()
    res["took_over"], res["pieces"] = taken_over(res, r), len([e for e in rig.lt.events if e["ev"] == "piece"])
    del rig.lt.events[:]
    return res, []


@scenario("f13", ["p>r", "r>p", "agent-p>w", "w>agent-p", "agent-r>w", "w>agent-r", "link-loss-30"],
          "lose all packets of one direction on one link for 20 s, or 30 % on the node link")
def f13(rig, variant):
    p, r = rig.begin()
    if variant == "link-loss-30":
        rig.drop("v" + p, "i", rig.ip["link-" + r], 30)
        rig.drop("v" + p, "o", rig.ip["link-" + r], 30)
        rig.apply("v" + p)
    elif variant in ("p>r", "r>p"):
        rig.drop("v" + p, "o" if variant == "p>r" else "i", rig.ip["link-" + r])
        rig.apply("v" + p)
    else:
        n = p if "-p" in variant else r
        rig.drop("t", "i" if variant.startswith("agent") else "o", rig.ip["wit-g" + n])
        rig.apply("t")
    time.sleep(22)
    res = rig.finish()
    res["took_over"] = taken_over(res, r)
    return res, ["both nodes accepted writes"] if res["both_ms"] else []


@scenario("f13-flap", ["link", "witness-links"], "cut and restore every 30 s, for WITNESS_FAULTS_MINUTES (default 60)")
def f13_flap(rig, variant):
    p, r = rig.begin(rate=10)
    end = now() + 60 * float(os.environ.get("WITNESS_FAULTS_MINUTES", "60"))
    cuts = 0
    while now() < end:
        if variant == "link":
            rig.cut_link(random.choice("ab"))
        else:
            together(*[lambda n=n: rig.cut_witness(n) for n in random.choice(["a", "b", "ab"])])
        cuts += 1
        time.sleep(30)
        rig.heal()
        time.sleep(30)
    res = rig.finish()
    res["cuts"] = cuts
    return res, ["both nodes accepted writes"] if res["both_ms"] else []


@scenario("f14", ["isolated", "isolated-agent-dead", "switch"], "three clients keep their connections through a balancer across the change")
def f14(rig, variant):
    p, r = rig.begin(lb=True)
    if variant == "switch":
        rig.op("switch")
        time.sleep(4)
    else:
        if variant == "isolated-agent-dead":
            rig.kill("g" + p)
        together(lambda: rig.cut_link(p), lambda: rig.cut_witness(p))
        rig.until(lambda: rig.leads(r), 40, "the takeover")
        time.sleep(6)
    return rig.finish(), []


@scenario("switch", ["kill-primary", "kill-replica", "kill-both-agents", "restart-primary", "restart-replica"],
          "not in the list of the design: a kill, or a restart, at a random point of a planned switch")
def switch(rig, variant):
    p, r = rig.begin()
    threading.Thread(target=lambda: rig.op("switch", "--timeout", "10"), daemon=True).start()
    rig.until(lambda: rig.record["mode"] == "SWITCHING" or rig.record["primary"] == r, 10, "SWITCHING")
    time.sleep(random.uniform(0, 0.6))
    parts = ["ga", "gb"] if variant == "kill-both-agents" else ["v" + (p if variant.endswith("primary") else r)]
    rig.kill(*parts)
    if variant.startswith("restart"):
        rig.start(*parts)
    time.sleep(12)
    res = rig.finish()
    wrong = ["both nodes accepted writes"] if res["both_ms"] else []
    if any(a.startswith("force") for a in res["acts"]):
        wrong.append("a person had to end the switch")
    return res, wrong


def handover(rig, lose):
    """Begin a switch and lose the message with which the old primary hands over, or only the answer to it."""
    rig.lt.tell(do="handover", lose=lose)
    threading.Thread(target=lambda: rig.op("switch", "--timeout", "10"), daemon=True).start()
    rig.lt.wait(lambda e: e["ev"] == "handover", 20)


@scenario("switch-lost", ["force-primary", "force-replica"],
          "cut the node link just before the handover, lose the server of one node for good and force the other one", linktap=True)
def switch_lost(rig, variant):
    p, r = rig.begin()
    keep, gone = (p, r) if variant == "force-primary" else (r, p)
    handover(rig, "all")
    rig.kill("v" + gone, "g" + gone)
    time.sleep(8)                           # longer than the TIMEOUT of FAILOVER
    info = docker("exec", rig.n("v" + keep), "sh", "/etc/valkeyduet/cli.sh", "local", "info", "replication", check=False)
    out = rig.op("force", "--node", keep, "--peer-fenced", "TEST-1", "--accept-data-loss")
    t0, wrong = now(), []
    if "recorded" not in out:
        wrong.append("force was refused: " + out)
    try:
        rig.until(lambda: rig.leads(keep), 25, "the forced role")
    except Stuck as e:
        wrong.append(str(e))
    took = round(now() - t0, 1)
    time.sleep(3)
    res = rig.finish()
    res["failover_state"] = [ln.split(":")[1].strip() for ln in info.splitlines() if ln.startswith("master_failover_state:")]
    res["forced_after"] = took
    return res, wrong


@scenario("switch-unheard", ["answer-lost"], "lose the answer to the handover, so that both nodes are primaries, and touch nothing else", linktap=True)
def switch_unheard(rig, variant):
    p, r = rig.begin()
    handover(rig, "answer")
    t0, wrong = now(), []
    try:
        rig.until(lambda: rig.record["mode"] == "PAIR", 25, "the end of the switch")
    except Stuck as e:
        wrong.append(str(e))
    took = round(now() - t0, 1)
    time.sleep(3)
    res = rig.finish()
    res["ended_after"] = took
    if res["both_ms"]:
        wrong.append("both nodes accepted writes")
    if res["acts"]:
        wrong.append("a person had to end the switch")
    return res, wrong


ORDERS = ["".join(x) for x in ("wpr", "wrp", "pwr", "prw", "rwp", "rpw")]


@scenario("f16", ["all-" + o for o in ORDERS] + ["rolling-" + o for o in ORDERS],
          "stop all three machines at once and start them in each order, or reboot one after the other")
def f16(rig, variant):
    kind, order = variant.split("-")
    p, r = rig.begin()
    parts = {"w": ["w"], "p": ["v" + p, "g" + p], "r": ["v" + r, "g" + r]}
    wrong = []
    if kind == "all":
        rig.kill(*[x for v in parts.values() for x in v])
        rig.mark("off")
        for m in order:
            rig.start(*parts[m])
            time.sleep(4)
        time.sleep(18)
        rig.mark("decided")
        res = rig.finish(quiet=["off", "decided"])
        if res["accepted_in_window"]:
            wrong.append("%d writes were accepted before a person had decided" % res["accepted_in_window"])
        if not any(a.startswith("force") for a in res["acts"]):
            wrong.append("the pair came back without a person")
    else:
        for m in order:
            rig.kill(*parts[m])
            time.sleep(3)
            rig.start(*parts[m])
            time.sleep(3)
        time.sleep(18)
        res = rig.finish()
    return res, wrong


# ---------------------------------------------------------------- running

def verdict(res, wrong):
    if res["confirmed_missing"]:
        wrong.append("%d confirmed writes missing on the primary" % res["confirmed_missing"])
    if res["confirmed_missing_on_replica"]:
        wrong.append("%d confirmed writes missing on the replica" % res["confirmed_missing_on_replica"])
    if res["gate_violations"]:
        wrong.append("the write gate was open outside SOLO in %d samples" % res["gate_violations"])
    wrong += res["record_faults"]
    return wrong


def header(args):
    yield "witness faults: %s, image %s, %s" % (docker("--version"), IMAGE, time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()))
    version = subprocess.run([sys.executable, os.path.join(args.bin, "duetwitness"), "--version"], stdout=subprocess.PIPE).stdout.decode().strip()
    yield "# tool: %s%s, python %s" % (version, " (a changed copy)" if args.bin != os.path.join(ROOT, "bin") else "", sys.version.split()[0])
    u = os.uname()
    yield "# host: %s %s %s, %d CPUs" % (u.sysname, u.release, u.machine, os.cpu_count())
    yield "# runtime: " + docker("info", "--format", "engine {{.ServerVersion}}, {{.OperatingSystem}}, kernel {{.KernelVersion}}, {{.NCPU}} CPUs, {{.MemTotal}} B memory")
    yield "# image id %s" % docker("image", "inspect", "--format", "{{.Id}} {{.Os}}/{{.Architecture}}", IMAGE)
    yield "# other containers running when this rig started: %d" % len(docker("ps", "-q").split())


def table(paths):
    rows = collections.OrderedDict()
    for path in paths:
        with open(path) as f:
            for line in f:
                d = json.loads(line)
                rows.setdefault((d["scenario"], d["variant"]), []).append(d)
    order = list(SCENARIOS)
    print("| Test | Variant | Runs | Failed | Confirmed writes, missing | Plain writes, lost | Both nodes accepted: runs, longest | No accepted write, median (min to max) | Load, late |")
    print("| --- | --- | ---: | ---: | ---: | ---: | --- | --- | --- |")
    for (s, v), ds in sorted(rows.items(), key=lambda x: (order.index(x[0][0]), SCENARIOS[x[0][0]][1].index(x[0][1]))):
        good = [d["result"] for d in ds if d["result"]]
        both = [d["both_ms"] for d in good if d["both_span"]]
        gaps = [d["gap_ms"] for d in good if d["gap_ms"] is not None]
        print("| %s | %s | %d | %d | %d, %d | %d, %d | %s | %s | %.1f, %d ms |" % (
            s, v, len(ds), sum(bool(d["wrong"]) for d in ds), sum(d["confirmed"] for d in good), sum(d["confirmed_missing"] for d in good),
            sum(d["plain"] for d in good), sum(d["plain_lost"] for d in good), "%d, %d ms" % (len(both), max(both)) if both else "0",
            "%d ms (%d to %d)" % (statistics.median(gaps), min(gaps), max(gaps)) if gaps else "-",
            max([d["load"] for d in good] or [0]), max([d["stall_ms"] for d in good] or [0])))


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("what", nargs="*", metavar="NAME[/VARIANT][:RUNS]")
    ap.add_argument("--slot", type=int, default=1, help="1 to 250: which subnet and names this rig uses (default 1)")
    ap.add_argument("--bin", default=os.path.join(ROOT, "bin"), metavar="DIR", help="directory with duetwitness and valkeyduet")
    ap.add_argument("--out", metavar="FILE", help="append one JSON line per run")
    ap.add_argument("--evidence", metavar="DIR", help="keep the logs of failed runs here")
    ap.add_argument("--keep-all", action="store_true", help="keep the logs of every run")
    ap.add_argument("--list", action="store_true")
    ap.add_argument("--table", nargs="+", metavar="FILE")
    args = ap.parse_args()
    args.bin = os.path.abspath(args.bin)
    if args.table:
        return table(args.table)
    if args.list or not args.what:
        for name, (_, variants, about, _) in SCENARIOS.items():
            print("%-9s %s\n%-9s   %s" % (name, about, "", " ".join(variants)))
        return 0
    plan = []
    for w in args.what:
        name, _, runs = w.partition(":")
        name, _, variant = name.partition("/")
        if name not in SCENARIOS or variant and variant not in SCENARIOS[name][1]:
            ap.error("unknown scenario %s, see --list" % w)
        variants = [variant] if variant else SCENARIOS[name][1]
        plan += [(name, variants[i % len(variants)]) for i in range(int(runs or len(variants)))]
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(143))
    for line in header(args):
        print(line, flush=True)
    rig, kind, failed, fresh = None, None, 0, False
    try:
        for i, (name, variant) in enumerate(plan):
            fn, _, _, need = SCENARIOS[name]
            need = dict(need)
            alone = need.pop("fresh", False)
            if rig is None or need != kind or fresh:
                if rig:
                    rig.down()
                rig, kind, fresh = Rig(args, **need), need, False
                rig.up()
            t0, res, crash = now(), None, None
            try:
                res, wrong = fn(rig, variant)
                wrong = verdict(res, wrong)
            except (Stuck, RuntimeError, subprocess.SubprocessError) as e:
                wrong, crash = ["the run did not end: %s" % e], True
            fresh = alone or bool(crash)
            failed += bool(wrong)
            line = {"scenario": name, "variant": variant, "seconds": round(now() - t0), "wrong": wrong, "result": res,
                    "at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())}
            if args.out:
                with open(args.out, "a") as f:
                    f.write(json.dumps(line, sort_keys=True) + "\n")
            text = "%-4s %s/%s run %d, %d s" % ("FAIL" if wrong else "ok", name, variant, i + 1, line["seconds"])
            if res:
                extra = " ".join("%s=%s" % (k, res[k]) for k in ("took_over", "replica_took_over", "at_kill", "cut_off_bytes", "late", "split", "primary_200", "primary_200_after_force", "pieces", "init_answer", "lb_accepted", "lb_lost", "still_both_after_heal",
                                                                 "frozen", "flood", "replayed", "forged", "cuts", "accepted_in_window", "failover_state", "forced_after", "ended_after") if k == "accepted_in_window" and k in res or res.get(k) not in (None, 0))
                text += ": confirmed %d missing %d, plain %d lost %d, unknown %d, both %d ms %s, gap %s ms, load %.1f, late %d ms, %s; %s%s" % (
                    res["confirmed"], res["confirmed_missing"], res["plain"], res["plain_lost"], res["unknown"], res["both_ms"],
                    json.dumps(res["both_accepted"]) if res["both_span"] else "", res["gap_ms"], res["load"], res["stall_ms"],
                    "; ".join(res["history"]), ", ".join(res["acts"]) or "no person", " " + extra if extra else "")
            print(text + "".join("\n       WRONG: " + w for w in wrong), flush=True)
            if args.evidence and (wrong or args.keep_all):
                rig.keep(os.path.join(args.evidence, "%s-%s-%d-%s" % (name, variant.replace(">", "-to-"), i + 1, rig.name[3:])))
    finally:
        if rig:
            rig.down()
    print("%d runs, %d failed" % (len(plan), failed))
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
