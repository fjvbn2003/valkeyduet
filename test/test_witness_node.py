"""The agent of duetwitness with a pretended Valkey, and with the real arbiter. No container is needed.

The second half is a random walk: two real agents and the real arbiter, while servers, agents and the
witness stop at arbitrary points, links are cut and requests are lost, late or repeated.
WITNESS_SEEDS sets how many walks are run (default 150).
"""
import argparse
import collections
import json
import os
import random
import runpy
import tempfile
import unittest
from pathlib import Path
from unittest import mock

CLI = Path(__file__).resolve().parents[1] / "bin" / "duetwitness"
tool = runpy.run_path(str(CLI))
GLOBALS = tool["cmd_node"].__globals__
DEAD, EngineError, WitnessError = tool["DEAD"], tool["EngineError"], tool["WitnessError"]
GATE = 7                                        # --max-lag 5 in whole seconds, checked once a second
TIMEOUT = 10                                    # repl-timeout: how long a primary lists a replica that is silent
OPTIONS = dict(automatic=True, interval=1, solo_after=3, failover_after=5, wait=10, cut_after=5, max_lag_bytes=None)


class Killed(Exception):
    """The agent process ends here."""


class Server:
    """What the agent can see of one Valkey: roles, positions, the write gate and who follows whom."""

    def __init__(self, world, name, role):
        self.world, self.name, self.saved, self.log = world, name, role, []
        self.up, self.settings = False, {"faults": [], "max_lag": 5}
        self.frozen, self.shift, self.pings = False, 0, 0       # paused, seconds added to its wall clock, bytes of pings
        self.start()

    def start(self, keep=None):
        self.run = "%040x" % self.world.random.getrandbits(160)
        self.log = self.log if keep is None else self.log[:keep]
        self.up, self.role, self.source, self.gate, self.bind = True, "replica", DEAD, True, "* -::*"
        self.replid, self.linked, self.heard, self.failover = self.run, False, self.world.now, "no-failover"
        self.ack = None                         # as a primary: (wall clock when the last acknowledgement came, position)

    @property
    def address(self):
        return "server-" + self.name, 6379

    @property
    def other(self):
        return self.world.servers["b" if self.name == "a" else "a"]

    def follow(self, where):
        if self.failover != "no-failover":
            raise EngineError("ERR REPLICAOF not allowed while failing over.")
        if self.role == "primary" or self.source != where:
            self.linked = False
        self.role, self.source, self.ack = "replica", where, None

    @property
    def wall(self):
        return int(self.world.now + self.shift)

    @property
    def offset(self):
        return 10 * len(self.log) + self.pings

    def lead(self):
        self.role, self.source, self.linked, self.replid = "primary", None, False, self.run + str(self.world.now)

    def replicate(self):
        """One moment of replication, for a replica."""
        p = self.other
        if self.failover != "no-failover" and self.up and p.up and self.world.link and p.bind != "127.0.0.1":
            if p.role == "replica" and p.replid == self.replid:
                p.lead()                        # PSYNC FAILOVER
                self.failover = "no-failover"
            else:
                self.stop_hand_over()           # the target rejected it
                return
        if not (self.up and self.role == "replica" and p.up and p.role == "primary" and self.source == p.address
                and self.world.link and (self.linked or p.bind != "127.0.0.1")) or self.frozen or p.frozen:
            if self.world.link and p.ack and not self.frozen and not p.frozen:
                p.ack = None                    # the connection was closed, and the primary was told
            self.linked = False
            return
        # A link that comes back goes on from what the replica has, or it copies everything.
        have = len(self.log) if self.log == p.log[:len(self.log)] else len(p.log)
        self.log = p.log[:max(have, len(p.log) - self.world.behind)]
        self.linked, self.replid, self.heard, self.pings = True, p.replid, self.world.now, p.pings
        p.ack = p.wall, self.offset

    def stop_hand_over(self):
        self.failover = "no-failover"
        self.lead()

    def write(self, value):
        """'alone' or 'confirmed' when the client may count on it, 'plain' for a bare OK, None when refused."""
        if not self.up or self.frozen or self.role != "primary" or self.bind == "127.0.0.1":
            return None
        if self.gate and not self.good():
            return None
        self.log.append(value)
        if not self.gate:
            return "alone"
        self.other.replicate()
        return "confirmed" if self.other.linked and len(self.other.log) == len(self.log) else "plain"

    def good(self):
        """What min-replicas-to-write looks at, with the wall clock as Valkey does."""
        return self.ack is not None and self.wall - self.ack[0] <= GATE

    def facts(self):
        o = self.other
        if self.ack and self.wall - self.ack[0] > TIMEOUT:
            self.ack = None
        f = dict(role=self.role, run_id=self.run, replid=self.replid, offset=self.offset, keys=len(self.log), time=self.wall,
                 loading=False, syncing=False, failover=self.failover, gate=self.gate, local_only=self.bind == "127.0.0.1",
                 source=self.source or (None, None), link="up" if self.linked else "down",
                 last_io=int(self.world.now - self.heard) if self.linked else -1, save_error=False, aof_error=False,
                 replicas=[dict(state="online", lag=self.wall - self.ack[0], offset=self.ack[1], host=o.address[0], port=6379)]
                 if self.ack and self.role == "primary" else [])
        return f


class Engine:
    """The interface of duetwitness.Engine over a Server. World.trip decides where a step breaks off."""

    def __init__(self, world, server):
        self.world, self.server, self.sample = world, server, (None, None, None)
        self.peer = server.other.address

    def local(self):
        return self.server.facts() if self.server.up and not self.server.frozen else None

    def poll(self):
        o = self.server.other
        seen = o.up and not o.frozen and self.world.link and o.bind != "127.0.0.1"
        self.sample = (o.facts() if seen else None, self.world.now, self.world.now)

    def inspect(self):
        if self.world.random.random() < self.world.blind:
            raise EngineError("no answer within 2 s")
        return dict(self.server.settings, faults=list(self.server.settings["faults"]), saved=self.server.saved)

    def bound_to(self):
        return self.server.bind

    def __getattr__(self, name):
        if name not in ("follow", "lead", "set_gate", "save_role", "set_bind", "kick_clients", "hand_over",
                        "stop_hand_over"):
            raise AttributeError(name)

        def call(*args):
            self.world.trip()
            if not self.server.up:
                raise EngineError("Valkey does not answer")
            self.world.calls.append((self.server.name, name) + args)
            getattr(self, "do_" + name)(*args)
            self.world.trip()
        return call

    def do_follow(self, where):
        self.server.follow(where)

    def do_lead(self):
        self.server.lead()

    def do_set_gate(self, closed):
        self.server.gate = closed

    def do_save_role(self):
        self.server.saved = self.server.role

    def do_set_bind(self, text):
        self.server.bind = text

    def do_kick_clients(self):
        pass

    def do_hand_over(self, host, port, ms):
        me, o, w = self.server, self.server.other, self.world
        w.behind = 0                    # FAILOVER holds writes until the replica has everything
        o.replicate()
        if not o.linked or w.stall:
            return
        fate = w.handover or (w.random.choice(("cut", "unanswered")) if w.random.random() < 3 * w.chance else "fine")
        w.handover = None
        w.link = w.link and fate != "cut"       # it had confirmed the last position, so Valkey does not wait for it
        me.follow(o.address)
        me.failover = "failover-in-progress"
        if fate == "unanswered":
            o.lead()                    # the connection broke before the answer
        me.replicate()

    def do_stop_hand_over(self):
        if self.server.failover == "no-failover":
            raise EngineError("ERR No failover in progress.")
        self.server.stop_hand_over()


class Witness:
    """duetwitness.Client without a network: requests can be lost, late or repeated, answers can be lost."""

    def __init__(self, world, name):
        self.world, self.name = world, name

    def call(self, op, gen=0, **fields):
        w = self.world
        if w.witness_down or self.name in w.cut:
            raise WitnessError("no answer")
        fate = w.fate(op)
        d = dict(fields, gen=gen)
        if fate == "lost":
            raise WitnessError("no answer")
        if fate in ("late", "repeated"):
            w.late.append((op, self.name, d))
            if fate == "late":
                raise WitnessError("no answer")
        reason = w.deliver(op, self.name, d)
        if fate == "unanswered":
            raise WitnessError("no answer")
        return dict(w.arbiter.view(self.name), done=reason is None, reason=reason)


class World:
    def __init__(self, root, seed=None, **options):
        self.root, self.random, self.now, self.turns = Path(root), random.Random(seed), 1000.0, 0
        self.options = dict(OPTIONS, **options)
        self.link, self.cut, self.witness_down, self.stall, self.behind, self.late, self.calls = True, set(), False, False, 0, [], []
        self.handover = None                        # what happens to the next FAILOVER: "cut", "unanswered" or by chance
        self.blind = 0.0                            # chance that the settings of a new process cannot be read
        self.pinging = False
        self.chance = 0.0                           # of a kill inside a step, and of a bad fate for a request
        self.servers = {}
        self.servers = {n: Server(self, n, r) for n, r in (("a", "primary"), ("b", "replica"))}
        self.start_witness()
        self.engines = {n: Engine(self, s) for n, s in self.servers.items()}
        self.agents = {}
        for n in "ab":
            self.start_agent(n)

    def clock(self):
        return self.now

    def start_witness(self):
        self.arbiter = tool["Arbiter"](str(self.root), "pair", ["a", "b"], clock=self.clock)

    def start_agent(self, n):
        self.agents[n] = tool["Agent"](self.engines[n], Witness(self, n), n, str(self.root / (n + ".state")),
                                       argparse.Namespace(**self.options), clock=self.clock)

    def trip(self):
        if self.random.random() < self.chance / 4:
            raise Killed()

    def fate(self, op):
        if self.random.random() >= self.chance:
            return "fine"
        return self.random.choice(("lost", "unanswered", "late", "repeated") if op != "beat" else ("lost", "unanswered"))

    def deliver(self, op, name, d):
        a = self.arbiter
        if op == "beat":
            reason = a.beat(name, d)
            a.seen(d["applied"], d["applied_mark"])
            return reason
        return a.change(op, name, d)

    def turn(self, seconds=1.0):
        """Everything that happens in one second."""
        self.turns += 1
        for s in self.servers.values():
            if self.pinging and self.turns % 2 and s.ack and s.role == "primary":
                s.pings += 1
        for s in self.servers.values():
            s.replicate()
        for n in ("ab" if self.random.random() < 0.5 else "ba"):
            if not self.servers[n].frozen:      # a pause stops the whole machine
                self.engines[n].poll()
                try:
                    self.agents[n].tick()
                except Killed:
                    self.start_agent(n)
            self.now += seconds / 2

    def until(self, test, turns=60):
        for i in range(turns):
            if test():
                return i
            self.turn()
        raise AssertionError("not reached: record %r, %r" % (self.arbiter.record, {n: s.facts() for n, s in self.servers.items()}))

    def record(self, mode, primary):
        r = self.arbiter.record
        return bool(r) and (r.mode, r.primary) == (mode, primary)

    def init(self):
        self.turn()
        assert self.arbiter.change("init", "operator", dict(node="a", gen=0)) is None
        self.until(lambda: self.record("PAIR", "a"))
        self.turn()

    def rejoin(self, n):
        """What `duetwitness rejoin --yes` does to the server."""
        s = self.servers[n]
        s.follow(s.other.address)
        s.saved = "replica"


def report(role, run, applied=0, mark=None, **more):
    """A beat as an agent sends it."""
    return dict(dict(role=role, run=run, offset=0, keys=0, applied=applied, applied_mark=mark, automatic=True, holds=False,
                     closed=False, conflict=False, faults=[], max_lag=5, wait=10), **more)


class Case(unittest.TestCase):
    options = {}

    def setUp(self):
        self.lines = []
        patch = mock.patch.dict(GLOBALS, log=self.lines.append)
        patch.start()
        self.addCleanup(patch.stop)
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.w = World(tmp.name, 1, **self.options)
        self.a, self.b = self.w.servers["a"], self.w.servers["b"]


class Steps(Case):
    def setUp(self):
        Case.setUp(self)
        self.w.init()
        self.assertEqual((self.a.role, self.b.role, self.a.gate, self.b.gate), ("primary", "replica", True, True))
        self.w.calls.clear()

    def ready(self, n, part="primary"):
        return self.w.agents[n].state()[part]

    def test_nothing_happens_to_a_healthy_pair(self):
        gen = self.w.arbiter.record.gen
        for _ in range(100):
            self.w.turn()
        self.assertEqual((self.w.calls, self.w.arbiter.record.gen), ([], gen))
        self.assertTrue(self.ready("a")["ready"] and self.ready("b", "replica")["ready"] and self.ready("a", "health")["ready"])
        self.assertEqual(self.ready("b")["reasons"], ["not_elected", "not_primary"])

    def test_the_primary_dies(self):
        self.a.write("x")
        self.w.turn()
        self.a.up = False
        died = self.w.now
        self.w.until(lambda: self.b.source == DEAD)
        detached = self.w.now
        self.assertGreaterEqual(detached - died, 4)
        self.assertFalse(self.b.write("while waiting"))
        self.w.until(lambda: self.b.role == "primary")
        # Detached first, then asked, then waited, then opened the gate.
        self.assertEqual([c[1:] for c in self.w.calls[:4]],
                         [("follow", DEAD), ("set_gate", False), ("lead",), ("save_role",)])
        self.assertGreaterEqual(self.w.now - detached, 9.5)
        self.assertEqual(self.b.log, ["x"])
        self.assertEqual(self.b.write("y"), "alone")
        self.w.turn()
        self.assertTrue(self.ready("b")["ready"])

    def test_the_old_primary_stays_passive_until_it_rejoins(self):
        self.a.up = False
        self.w.until(lambda: self.b.role == "primary")
        self.b.write("new")
        self.a.start()
        for _ in range(30):
            self.w.turn()
        self.assertEqual((self.a.role, self.a.source, self.a.bind), ("replica", DEAD, "127.0.0.1"))
        self.assertTrue(self.w.record("SOLO", "b"))
        self.w.rejoin("a")
        self.w.until(lambda: self.w.record("PAIR", "b"))
        self.w.turn()
        self.assertEqual((self.a.log, self.a.bind, self.b.gate), (["new"], "* -::*", True))
        self.assertTrue(self.ready("a", "replica")["ready"])

    def test_an_old_primary_stays_closed_until_it_has_the_copy(self):
        self.w.link, self.w.cut = False, {"a"}
        self.w.until(lambda: self.b.role == "primary")
        self.a.log.append("only here")
        self.w.cut = set()
        self.w.until(lambda: self.a.role == "replica")
        self.w.rejoin("a")                                  # the copy has not arrived, and may never arrive
        for _ in range(10):
            self.w.turn()
            self.assertEqual((self.a.source, self.a.bind, self.a.log), (self.b.address, "127.0.0.1", ["only here"]))
        self.w.link = True
        self.w.until(lambda: self.w.record("PAIR", "b"), 10)
        self.w.turn()
        self.assertEqual((self.a.log, self.a.bind), ([], "* -::*"))

    def test_a_restarted_primary_does_not_resume(self):
        self.a.start(keep=0)
        self.w.until(lambda: self.b.role == "primary")
        self.assertEqual(self.a.role, "replica")

    def test_the_replica_dies_and_returns_without_an_operator(self):
        self.b.up = False
        self.assertLess(self.w.until(lambda: not self.a.gate), 6)
        self.assertEqual(self.a.write("solo"), "alone")
        self.b.start(keep=0)
        self.w.until(lambda: self.w.record("PAIR", "a"))
        self.assertEqual(self.w.arbiter.record.replica_run, self.b.run)
        self.assertEqual((self.b.log, self.a.gate), (["solo"], True))

    def test_a_quick_restart_of_the_replica_is_noticed(self):
        before = self.b.run
        self.b.start(keep=0)
        self.w.until(lambda: self.w.record("PAIR", "a") and self.w.arbiter.record.replica_run == self.b.run)
        self.assertNotEqual(before, self.b.run)

    def test_the_link_between_the_nodes_is_cut(self):
        self.w.link = False
        self.w.until(lambda: not self.a.gate)
        for _ in range(20):
            self.w.turn()
        self.assertTrue(self.w.record("SOLO", "a"))         # the primary asked first
        self.assertEqual((self.a.role, self.b.role), ("primary", "replica"))
        self.w.link = True
        self.w.until(lambda: self.w.record("PAIR", "a"))

    def test_the_witness_is_down(self):
        self.w.witness_down = True
        for _ in range(20):
            self.assertEqual(self.a.write("x"), "confirmed")
            self.w.turn()
        self.assertTrue(self.ready("a")["ready"])
        self.assertIn("witness_unavailable", self.ready("a", "health")["reasons"])
        self.assertEqual(self.w.calls, [])
        self.a.up = False                                   # and now nobody may take over
        for _ in range(20):
            self.w.turn()
        self.assertEqual((self.b.role, self.w.calls), ("replica", []))
        self.assertFalse(self.ready("b")["ready"])

    def test_the_primary_is_cut_off_from_everything(self):
        self.w.link, self.w.cut = False, {"a"}
        self.w.until(lambda: self.a.bind == "127.0.0.1")
        self.assertFalse(self.ready("a")["ready"])
        self.w.until(lambda: self.b.role == "primary")
        self.assertIsNone(self.a.write("old"))
        self.w.link, self.w.cut = True, set()
        self.w.until(lambda: self.a.role == "replica")
        self.w.turn()
        self.assertEqual((self.a.source, self.a.bind), (DEAD, "127.0.0.1"))

    def test_a_short_cut_from_everything_ends_without_a_change(self):
        self.w.cut, self.w.link, self.w.agents["b"].args.failover_after = {"a"}, False, 99
        self.w.until(lambda: self.a.bind == "127.0.0.1")
        self.w.link = True                                  # only the node link is back, and only outwards
        self.w.until(lambda: self.a.bind != "127.0.0.1")
        self.w.until(lambda: self.a.write("x") == "confirmed")
        self.assertTrue(self.w.record("PAIR", "a"))

    def test_the_replica_attaches_again_when_the_primary_was_only_slow(self):
        agent = self.w.agents["b"]
        real, agent.client.call = agent.client.call, mock.Mock(side_effect=WitnessError("no answer"))
        agent.witness_at = self.w.now + 100                 # it still counts the witness as reachable
        self.w.agents["a"].args.cut_after = 99
        self.w.link, self.w.cut = False, {"a"}
        self.w.until(lambda: self.b.source == DEAD)
        self.w.link = True
        self.w.until(lambda: self.b.linked, 5)
        agent.client.call = real
        self.assertEqual((self.a.write("x"), self.w.arbiter.record.gen), ("confirmed", 2))

    def test_a_planned_switch_and_back(self):
        self.a.write("x")
        for old, new in (("a", "b"), ("b", "a")):
            self.assertIsNone(self.w.arbiter.change("switch", "operator", dict(gen=self.w.arbiter.record.gen)))
            self.w.until(lambda: self.w.record("PAIR", new), 5)
            self.assertEqual((self.w.servers[new].role, self.w.servers[old].role), ("primary", "replica"))
            self.assertEqual(self.w.servers[new].write(new), "confirmed")
            self.w.until(lambda: self.w.servers[old].saved == "replica" and self.w.servers[new].saved == "primary", 5)
            self.w.until(lambda: not self.w.agents[old].holds, 5)
        self.assertEqual(self.a.log, ["x", "b", "a"])
        self.assertNotIn("set_bind", [c[1] for c in self.w.calls])          # no client was cut off

    def test_force_ends_a_handover_to_a_server_that_is_gone(self):
        self.a.write("x")
        self.w.handover = "cut"
        self.assertIsNone(self.w.arbiter.change("switch", "operator", dict(gen=self.w.arbiter.record.gen)))
        self.w.until(lambda: self.a.failover != "no-failover", 5)
        self.b.up = False
        for _ in range(30):
            self.w.turn()
        self.assertEqual((self.a.failover, self.w.arbiter.record.mode), ("failover-in-progress", "SWITCHING"))
        force = dict(gen=self.w.arbiter.record.gen, node="a", run=self.a.run, incident="INC-1", accept_data_loss=True)
        self.assertIsNone(self.w.arbiter.change("force", "operator", force))
        self.w.until(lambda: self.a.write("y") == "alone", 5)
        self.assertEqual((self.a.log, self.a.failover), (["x", "y"], "no-failover"))

    def test_the_other_node_can_be_forced_out_of_a_handover_too(self):
        self.a.write("x")
        self.w.handover = "cut"
        self.assertIsNone(self.w.arbiter.change("switch", "operator", dict(gen=self.w.arbiter.record.gen)))
        self.w.until(lambda: self.a.failover != "no-failover", 5)
        force = dict(gen=self.w.arbiter.record.gen, node="b", run=self.b.run, incident="INC-1", accept_data_loss=True)
        self.assertIsNone(self.w.arbiter.change("force", "operator", force))
        self.w.until(lambda: self.a.source == DEAD, 5)      # the old primary gives up the role although it was failing over
        self.assertEqual((self.a.role, self.a.gate, self.a.bind), ("replica", True, "127.0.0.1"))
        self.w.until(lambda: self.b.write("y") == "alone", 20)
        self.assertEqual(self.b.log, ["x", "y"])

    def test_a_handover_whose_answer_was_lost_ends_by_itself(self):
        """The new primary has the role, and the old one took it back because it heard nothing."""
        self.a.write("x")
        self.w.handover = "unanswered"
        self.assertIsNone(self.w.arbiter.change("switch", "operator", dict(gen=self.w.arbiter.record.gen)))
        self.w.until(lambda: (self.a.role, self.b.role) == ("primary", "primary"), 5)
        # Until the lost connection is noticed the new primary counts it as a replica and accepts plain writes.
        self.b.log.append("plain")
        self.assertEqual((self.a.write("y"), self.b.write("z")), (None, None))
        self.w.until(lambda: self.w.record("PAIR", "b"), 15)
        self.w.until(lambda: self.b.write("y") == "confirmed", 5)
        self.assertEqual((self.a.log, self.b.log, self.a.role), (["x", "plain", "y"], ["x", "plain", "y"], "replica"))
        self.assertNotIn("set_bind", [c[1] for c in self.w.calls])

    def test_a_handover_that_fails_leaves_the_primary_in_place(self):
        self.w.stall = True
        self.assertIsNone(self.w.arbiter.change("switch", "operator", dict(gen=self.w.arbiter.record.gen)))
        self.w.until(lambda: self.w.record("PAIR", "a"), 5)
        self.assertEqual((self.a.role, [c[1] for c in self.w.calls].count("hand_over")), ("primary", 1))

    def test_a_restart_during_a_switch_ends_it(self):
        for victim, handed_over, new in (("b", False, "a"), ("a", False, "b"), ("b", True, "a"), ("a", True, "b")):
            with self.subTest(restarted=victim, handed_over=handed_over):
                self.setUp()
                self.assertEqual(self.a.write("x"), "confirmed")
                self.assertIsNone(self.w.arbiter.change("switch", "operator", dict(gen=self.w.arbiter.record.gen)))
                if handed_over:
                    self.w.engines["a"].do_hand_over("server-b", 6379, 5000)
                    self.assertEqual(self.b.write("y"), "confirmed")
                kept = self.w.servers[new].log[:]
                self.w.servers[victim].start(keep=0)
                self.w.until(lambda: self.w.record("SOLO", new), 10)
                self.w.until(lambda: self.w.servers[new].write("z") == "alone", 20)
                self.assertEqual(self.w.servers[new].log[:len(kept)], kept)
                self.w.servers[victim].saved = "replica"
                if self.w.agents[victim].holds:
                    self.w.rejoin(victim)
                self.w.until(lambda: self.w.record("PAIR", new), 30)

    def test_a_switch_does_not_end_while_the_other_process_may_be_alive(self):
        self.assertIsNone(self.w.arbiter.change("switch", "operator", dict(gen=self.w.arbiter.record.gen)))
        gen = self.w.arbiter.record.gen
        self.assertEqual(self.w.arbiter.change("solo", "a", dict(gen=gen, run=self.a.run)), "not_allowed")
        self.assertEqual(self.w.arbiter.change("promote", "b", dict(gen=gen, run=self.b.run)), "not_allowed")

    def test_an_interrupted_switch_waits_for_an_operator(self):
        self.b.up = False
        self.assertIsNone(self.w.arbiter.change("switch", "operator", dict(gen=self.w.arbiter.record.gen)))
        for _ in range(30):
            self.w.turn()
        self.assertTrue(self.w.record("SWITCHING", "a"))
        self.assertIsNone(self.a.write("x"))
        force = dict(gen=self.w.arbiter.record.gen, node="a", run=self.a.run, incident="INC-1", accept_data_loss=True)
        self.assertIsNone(self.w.arbiter.change("force", "operator", force))
        self.w.until(lambda: self.a.write("x") == "alone", 5)

    def test_force_after_the_only_writer_died(self):
        self.b.up = False
        self.w.until(lambda: not self.a.gate)
        self.assertEqual(self.a.write("only here"), "alone")
        self.b.start()
        self.w.link = False
        self.a.up = False
        for _ in range(30):
            self.w.turn()
        self.assertEqual(self.b.role, "replica")            # its data is old, so it waits
        force = dict(gen=self.w.arbiter.record.gen, node="b", run=self.b.run, incident="INC-1", accept_data_loss=True)
        self.assertIsNone(self.w.arbiter.change("force", "operator", force))
        self.w.until(lambda: self.b.role == "primary")
        self.a.start()
        self.w.link = True
        for _ in range(20):
            self.w.turn()
        self.assertEqual((self.a.role, self.a.source, self.a.log), ("replica", DEAD, ["only here"]))

    def test_the_gate_stays_closed_while_a_request_for_pair_may_be_on_its_way(self):
        self.b.up = False
        self.w.until(lambda: not self.a.gate)
        self.b.start()
        self.w.until(lambda: self.b.linked)
        agent = self.w.agents["a"]
        real = agent.client.call

        def no_answer(op, gen=0, **fields):
            if op == "pair":
                raise WitnessError("no answer")
            return real(op, gen, **fields)
        agent.client.call = no_answer
        self.w.until(lambda: self.a.gate, 10)
        gen = self.w.arbiter.record.gen
        for _ in range(10):
            self.w.turn()
            self.assertTrue(self.a.gate)
        self.w.start_agent("a")                             # a new agent process knows it too
        self.w.agents["a"].client.call = no_answer
        self.w.turn()
        self.assertTrue(self.a.gate)
        self.b.up = False                                   # now it needs SOLO, which ends that generation
        self.w.until(lambda: not self.a.gate, 10)
        self.assertGreater(self.w.arbiter.record.gen, gen)

    def test_the_replica_becomes_eligible_only_with_everything(self):
        self.b.up = False
        self.w.until(lambda: not self.a.gate)
        for i in range(5):
            self.a.write(i)
        self.b.start()
        self.w.behind = 2
        self.w.until(lambda: self.b.linked and self.a.gate)
        for _ in range(2):
            self.w.turn()
            self.assertTrue(self.w.record("SOLO", "a"))
        self.assertEqual(self.w.agents["a"].mark, (self.b.run, 50))
        # Another server process answers with the same position. What the first one confirmed may be after the mark.
        self.b.start()
        self.a.log.append("confirmed by the first process")
        self.b.source, self.w.behind = self.a.address, 1
        self.w.turn()
        self.assertTrue(self.w.record("SOLO", "a"))
        self.assertEqual(self.w.agents["a"].mark, (self.b.run, 60))
        self.w.behind = 0
        self.w.until(lambda: self.w.record("PAIR", "a"), 5)
        self.assertEqual(len(self.b.log), 6)

    def test_an_older_record_is_ignored(self):
        agent = self.w.agents["b"]
        now = agent.record
        old = now._replace(gen=now.gen - 1, mode="SOLO", primary="b", primary_run=self.b.run, replica_run=None)
        self.assertFalse(agent.absorb({"record": old._asdict(), "problem": None, "nodes": {}}))
        self.assertEqual((agent.record, agent.conflict), (now, False))
        self.assertFalse(agent.absorb({"record": old._replace(gen=now.gen)._asdict(), "problem": None, "nodes": {}}))
        self.assertEqual((agent.record, agent.conflict), (now, True))

    def test_a_conflict_is_reported_and_stays_when_the_right_witness_is_back(self):
        """Somebody else had a record with this generation, and may have acted on it. Only a person can know."""
        agent = self.w.agents["a"]
        now = agent.record
        wrong = now._replace(primary="b", primary_run=self.b.run, replica_run=self.a.run)
        self.assertFalse(self.w.arbiter.beats["a"][0]["conflict"])
        agent.absorb({"record": wrong._asdict(), "problem": None, "nodes": {}})
        for _ in range(10):
            self.w.turn()
        self.assertEqual((self.w.arbiter.record, self.w.arbiter.problem), (now, None))
        self.assertEqual((self.a.bind, self.w.arbiter.beats["a"][0]["conflict"]), ("127.0.0.1", True))
        force = dict(gen=now.gen, node="a", run=self.a.run, incident="INC-1", accept_data_loss=True)
        self.assertIsNone(self.w.arbiter.change("force", "operator", force))
        self.w.until(lambda: self.a.write("x"), 5)
        self.w.turn()
        self.assertFalse(self.w.arbiter.beats["a"][0]["conflict"])

    # ---- contact

    def isolate(self):
        self.w.link, self.w.cut, self.w.pinging = False, {"a"}, True

    def overlap(self, seconds, each=lambda i: None):
        """For how many turns both nodes accepted a plain write."""
        both = 0
        for i in range(seconds):
            each(i)
            self.w.turn()
            both += bool(self.a.write(("a", i))) and bool(self.b.write(("b", i)))
        return both

    def test_a_clock_that_is_set_back_does_not_keep_an_isolated_primary_open(self):
        self.w.pinging = True
        self.w.turn()
        self.isolate()
        self.a.shift = -60
        self.assertEqual(self.overlap(40), 0)
        self.assertEqual((self.a.bind, self.b.role), ("127.0.0.1", "primary"))
        self.assertTrue(self.a.good())                      # Valkey's own gate is still open, so this was the agent

    def test_a_clock_that_is_set_back_does_not_replace_a_healthy_primary(self):
        self.w.link, self.w.pinging, self.a.shift = False, True, -60
        self.w.until(lambda: self.w.record("SOLO", "a"), 8)
        for _ in range(20):
            self.w.turn()
        self.assertEqual((self.a.role, self.a.gate, self.b.role), ("primary", False, "replica"))

    def test_what_one_acknowledgement_proves(self):
        agent = self.w.agents["a"]
        me = dict(agent.me, time=5000, offset=700)

        def listen(lag, offset, at, before, trail, **more):
            agent.heard = agent.contact = 0
            agent.ack = more.get("last", (1, 1))
            agent.trail.clear()
            agent.trail.extend(trail)
            agent.listen(dict(me, replicas=[dict(state="online", lag=lag, offset=offset)]), at, before)
            return agent.heard, agent.contact
        even = [(97, 400), (98, 500), (99, 600), (100, 700)]
        self.assertEqual(listen(0, 700, 100, 99, even), (100, 99))
        self.assertEqual(listen(1, 600, 100, 99, even), (99, 99))
        self.assertEqual(listen(0, 450, 100, 99, even), (100, 97))          # it was written long ago
        self.assertEqual(listen(-56, 700, 100, 99, even), (99, 99))         # the clock was set back since
        self.assertEqual(listen(0, 700, 100, 70, [(69, 600), (70, 700), (100, 700)]), (100, 70))    # a pause of 30 s
        self.assertEqual(listen(0, 300, 100, 99, even), (100, 0))           # older than anything that is known
        self.assertEqual(listen(-56, 700, 100, 99, even, last=(5056, 700)), (0, 0))     # the same one again
        self.assertEqual(listen(3, 700, 100, 99, even, last=(4997, 700)), (0, 0))

    def test_only_an_answer_to_a_new_question_opens_a_closed_primary(self):
        self.isolate()
        self.w.agents["b"].args.failover_after = 99
        self.w.until(lambda: self.a.bind == "127.0.0.1")
        for _ in range(3):                                  # fresh acknowledgements, and nothing else
            self.a.ack = self.a.wall, self.a.offset
            self.w.turn()
            self.assertEqual(self.a.bind, "127.0.0.1")
        self.w.cut = set()
        self.w.turn()
        self.assertEqual(self.a.bind, "* -::*")

    def test_a_negative_lag_is_not_a_good_replica(self):
        self.w.link, self.a.shift = False, -60
        self.w.agents["a"].look()
        self.assertLess(self.w.agents["a"].me["replicas"][0]["lag"], 0)
        self.assertIsNone(self.w.agents["a"].good_replica())

    def test_after_a_pause_an_isolated_primary_is_closed_at_the_first_look(self):
        for shift in (0, -20):
            with self.subTest(shift=shift):
                self.setUp()
                self.w.pinging = True
                self.w.turn()
                self.isolate()
                self.a.frozen = True
                position = self.a.offset
                for _ in range(30):
                    self.w.turn()
                self.assertEqual(self.b.role, "primary")
                self.a.frozen, self.a.shift = False, shift
                self.a.ack = self.a.wall, position          # it waited in the socket buffer
                self.assertTrue(self.a.write("in the queue"))
                self.w.calls.clear()
                agent = self.w.agents["a"]
                real, bound = agent.client.call, []

                def call(op, gen=0, **fields):              # this can take a while when nobody answers
                    bound.append(self.a.bind)
                    return real(op, gen, **fields)
                with mock.patch.object(agent.client, "call", call):
                    agent.tick()
                self.assertEqual(self.w.calls[0], ("a", "set_bind", "127.0.0.1"))
                self.assertEqual(bound[0], "127.0.0.1")
                self.assertEqual(self.overlap(20), 0)

    def test_late_acknowledgements_neither_keep_a_primary_open_nor_open_it_again(self):
        self.w.pinging = True
        self.w.turn()
        self.isolate()
        position = self.a.offset

        def each(i):
            if i % 3 == 0:                                  # a stalled proxy lets one old acknowledgement through
                self.a.ack = self.a.wall, position
        self.assertEqual(self.overlap(40, each), 0)
        self.assertEqual([c[1:] for c in self.w.calls if c[:2] == ("a", "set_bind")], [("set_bind", "127.0.0.1")])
        self.assertTrue(self.a.good())

    def test_a_closed_primary_is_demoted_before_anything_else(self):
        self.isolate()
        self.w.until(lambda: self.b.role == "primary")
        self.assertEqual(self.a.bind, "127.0.0.1")
        self.w.calls.clear()
        self.w.link, self.w.cut = True, set()
        self.w.until(lambda: self.a.role == "replica", 5)
        mine = [c[1:] for c in self.w.calls if c[0] == "a"]
        self.assertEqual(mine[0], ("follow", DEAD))
        self.assertNotIn(("set_bind", "* -::*"), mine)

    def test_a_pause_of_a_healthy_pair_ends_with_an_open_primary(self):
        self.w.pinging = True
        self.a.frozen = self.b.frozen = True
        for _ in range(30):
            self.w.turn()
        self.a.frozen = self.b.frozen = False
        for _ in range(3):
            self.w.turn()
        self.assertEqual((self.a.role, self.a.bind, self.w.record("PAIR", "a")), ("primary", "* -::*", True))
        self.assertTrue(self.ready("a")["ready"])

    def test_without_the_witness_the_probe_of_the_replica_is_enough(self):
        self.w.witness_down, self.w.pinging = True, True
        for _ in range(60):
            self.w.turn()
            self.assertTrue(self.ready("a")["ready"], self.ready("a"))
        self.assertEqual(self.w.calls, [])

    # ---- one process or another

    def test_a_restart_that_was_not_understood_yet_is_never_promoted(self):
        """b was elected for what it had confirmed. It restarts in the waiting time and loses that."""
        self.assertEqual(self.a.write("confirmed"), "confirmed")
        self.a.up = False
        self.w.until(lambda: self.w.record("SOLO", "b"))
        self.b.start(keep=0)
        self.w.blind = 1.0
        for _ in range(30):
            self.w.turn()
        self.assertEqual((self.b.role, self.b.write("alone")), ("replica", None))
        self.assertIsNone(self.w.arbiter.beats["b"][0]["run"])
        self.w.blind = 0.0
        for _ in range(30):
            self.w.turn()
        self.assertEqual(self.b.role, "replica")

    def test_the_process_is_compared_again_right_before_the_promotion(self):
        self.a.up = False
        self.w.until(lambda: self.w.record("SOLO", "b"))
        agent = self.w.agents["b"]
        self.b.start(keep=0)
        self.w.calls.clear()
        for step in (agent.promote, agent.gate(False)):
            with self.assertRaises(EngineError):
                step()
        self.assertEqual(self.w.calls, [])

    # ---- an old copy of the witness

    def test_two_records_with_one_generation_close_one_node_and_freeze_the_witness(self):
        old = Path(self.w.arbiter.path).read_text()
        self.w.link, self.w.cut = False, {"b"}
        self.w.until(lambda: self.a.write("solo") == "alone")
        Path(self.w.arbiter.path).write_text(old)           # restored, and only the stale node reaches it
        self.w.cut = {"a"}
        self.w.start_witness()
        self.w.until(lambda: self.b.role == "primary")
        self.assertEqual((self.a.write("x"), self.b.write("y")), ("alone", "alone"))    # nothing can prevent this
        self.assertEqual(self.w.agents["a"].record.gen, self.w.agents["b"].record.gen)
        self.w.link, self.w.cut = True, set()
        self.w.turn()
        self.w.turn()
        self.assertEqual(self.w.arbiter.problem, "frozen")
        self.assertEqual((self.a.write("x"), self.b.write("y")), (None, "alone"))
        self.assertIn("record_conflict", self.ready("a")["reasons"])
        self.w.start_agent("a")                             # a new agent process does not forget it
        for cut in ({"a"}, set()):
            self.w.cut = cut
            for _ in range(10):
                self.w.turn()
                self.assertEqual(self.a.bind, "127.0.0.1")
        self.assertEqual(self.w.arbiter.change("init", "operator", dict(node="b", gen=0)), "two_primaries")
        for node in "ab":
            force = dict(gen=self.w.arbiter.record.gen, node=node, run=self.w.servers[node].run, incident="INC-1",
                         accept_data_loss=True)
            self.assertIsNone(self.w.arbiter.change("force", "operator", force))
            other = "b" if node == "a" else "a"
            self.w.until(lambda: self.w.servers[node].write("z") == "alone" and self.w.servers[other].role == "replica", 25)
            self.assertFalse(self.w.agents["a"].conflict)
            self.assertIsNone(self.w.servers[other].write("z"))

    def test_an_isolated_primary_without_a_state_file_opens_again(self):
        self.isolate()
        self.w.agents["b"].args.failover_after = 99
        self.w.until(lambda: self.a.bind == "127.0.0.1")
        os.unlink(str(self.w.root / "a.state"))
        self.w.start_agent("a")
        self.w.link, self.w.cut = True, set()
        self.w.until(lambda: self.a.bind == "* -::*", 5)
        self.w.until(lambda: self.ready("a")["ready"], 10)

    def test_a_lost_state_file_never_opens_the_gate_in_the_same_generation(self):
        self.b.up = False
        self.w.until(lambda: not self.a.gate)
        self.a.gate = True
        os.unlink(str(self.w.root / "a.state"))
        self.w.start_agent("a")
        gen = self.w.arbiter.record.gen
        self.w.until(lambda: not self.a.gate, 10)
        self.assertGreater(self.w.arbiter.record.gen, gen)

    def test_settings_that_break_the_protocol_make_the_replica_ineligible(self):
        for change in ("diskless", "wait"):
            with self.subTest(change=change):
                self.setUp()
                if change == "diskless":
                    self.b.settings["faults"] = ["diskless_load"]
                    self.w.agents["b"].run = None           # as after a restart of the agent
                else:
                    self.w.agents["b"].args.wait = 7        # less than the 5 s of the other Valkey and 3 more
                self.w.turn()
                self.w.turn()
                fault = {"diskless": "diskless_load", "wait": "wait_too_short"}[change]
                self.assertIn(fault, self.ready("b", "health")["reasons"])
                self.assertEqual(self.w.arbiter.beats["b"][0]["faults"], [fault])
                self.assertEqual(self.w.arbiter.change("switch", "operator", dict(gen=self.w.arbiter.record.gen)), "settings")
                self.a.up = False
                for _ in range(30):
                    self.w.turn()
                self.assertEqual((self.b.role, self.w.calls), ("replica", []))
                self.assertTrue([x for x in self.lines if x.startswith("no failover to this node. ")], self.lines)

    def test_the_wait_is_compared_with_the_lag_limit_of_the_other_server(self):
        """a: --max-lag 30 --wait 40, b: the defaults. Each one alone looks right."""
        self.w.agents["a"].args.wait, self.a.settings["max_lag"] = 40, 30
        self.b.start()                                      # a new process has to be paired anew
        self.w.agents["a"].run = None
        for _ in range(20):
            self.w.turn()
        self.assertTrue(self.w.record("SOLO", "a"))
        self.assertFalse(self.a.gate)                       # it did not close its gate in vain
        self.assertEqual(self.w.agents["b"].faults(), ["wait_too_short"])
        self.assertEqual(self.w.agents["a"].faults(), [])
        ask = dict(gen=self.w.arbiter.record.gen, run=self.a.run, replica_run=self.b.run)
        self.assertEqual(self.w.arbiter.change("pair", "a", ask), "settings")
        self.w.agents["b"].args.wait = 33
        self.w.until(lambda: self.w.record("PAIR", "a"))
        # The limit is on disk: a new agent process knows it while the other node is dead and the witness is new.
        self.a.up = False
        self.w.start_witness()
        self.w.agents["b"].args.wait = 10
        self.w.start_agent("b")
        self.assertEqual(self.w.agents["b"].peer_lag, 30)
        for _ in range(30):
            self.w.turn()
        self.assertEqual(self.b.role, "replica")

    def test_no_pair_with_a_replica_whose_agent_is_not_there(self):
        self.b.start()
        self.w.cut = {"b"}
        self.w.until(lambda: self.w.record("SOLO", "a"))
        self.b.follow(self.a.address)
        for _ in range(20):
            self.w.turn()
        self.assertTrue(self.w.record("SOLO", "a"))
        self.assertEqual(self.a.write("x"), "alone")
        self.w.cut = set()
        self.w.until(lambda: self.w.record("PAIR", "a"))

    def test_a_container_without_the_marker_is_left_alone(self):
        self.b.settings["faults"] = ["not_under_witness"]
        self.w.agents["b"].run = None
        self.w.turn()
        self.a.up = False
        for _ in range(30):
            self.w.turn()
        self.assertEqual(self.w.calls, [])


class Connection(unittest.TestCase):
    """The real Engine, over a pretended valkey-cli."""

    def setUp(self):
        self.vk = tool["load_valkeyduet"]()
        self.replies, self.opened = [], []
        test = self

        class Session:
            def __init__(self, args, where, timeout):
                test.opened.append(where)
                self.p = mock.Mock()

            def q(self, *cmd):
                r = test.replies.pop(0)
                if isinstance(r, Exception):
                    raise r
                return r

            def close(self):
                pass
        self.vk.Session = Session
        self.engine = tool["Engine"](self.vk, "n", "docker")

    INFO = ("# Server\nvalkey_version:9.2.2\nrun_id:%s\nlistener0:name=tcp,bind=*,bind=-::*,port=6379\nloading:0\n"
            "role:slave\nmaster_host:127.0.0.1\nmaster_port:1\nmaster_link_status:down\nmaster_sync_in_progress:0\n"
            "slave_repl_offset:7\nmin_slaves_good_slaves:0\nmaster_replid:abc\nmaster_repl_offset:7\n# Keyspace\n" % ("e" * 40))

    def test_a_connection_is_kept_and_replaced_after_an_error(self):
        self.replies[:] = [self.INFO, self.INFO]
        for _ in range(2):
            f = self.engine.local()
        self.assertEqual((f["source"], f["gate"], f["role"], f["offset"]), (DEAD, True, "replica", 7))
        self.assertEqual(self.opened, ["local"])
        for bad in (None, "", "# Server\nrole:slave\n", [], self.vk.Err("LOADING"), self.vk.VkError("local", "gone"), OSError()):
            with self.subTest(reply=bad):
                self.replies[:] = [bad, self.INFO]
                self.assertIsNone(self.engine.local())
                self.assertEqual(self.engine.local()["run_id"], "e" * 40)

    def test_only_an_ok_counts_as_done(self):
        for bad in (None, "QUEUED", self.vk.Err("ERR no")):
            self.replies[:] = [bad]
            with self.assertRaises(EngineError):
                self.engine.follow(DEAD)
        self.replies[:] = ["OK", 3, 0]
        self.engine.follow(DEAD)
        self.engine.kick_clients()


class Limit(Case):
    options = dict(max_lag_bytes=15)

    def test_no_failover_beyond_the_known_gap(self):
        self.w.init()
        for gap, promoted in ((2, False), (1, True)):
            with self.subTest(gap=gap):
                agent = self.w.agents["b"]
                self.a.write("x")
                self.w.turn()
                self.a.up = False
                self.w.agents["a"].tick()
                agent.tick()
                agent.reported = (10 * len(self.b.log) + 10 * gap, self.w.now)
                for _ in range(30):
                    self.w.turn()
                self.assertEqual(self.b.role == "primary", promoted)
                self.a.up = True
                self.w.turn()


class Observe(Case):
    options = dict(automatic=False)

    def test_it_says_what_it_would_do_and_touches_nothing(self):
        self.a.lead()
        self.a.gate = self.b.gate = False                   # a manual pair, without a record
        self.b.follow(self.a.address)
        for _ in range(5):
            self.w.turn()
        self.assertFalse([x for x in self.lines if "would" in x])
        self.a.up = False
        for _ in range(30):
            self.w.turn()
        self.assertEqual([x for x in self.lines if "would now" in x],
                         ["would now: detach from the silent primary and ask for PROMOTE"])
        self.a.up, self.b.up = True, False
        for _ in range(10):
            self.w.turn()
        self.assertIn("would now: ask for SOLO, to accept writes alone", self.lines)
        self.assertEqual((self.w.calls, self.w.arbiter.record), ([], None))
        self.assertFalse(self.w.agents["a"].state()["primary"]["ready"])

    def test_an_ordinary_pair_with_the_default_lag_limit_gets_the_same_line(self):
        """The other Valkey has --max-lag 10 there. Under a witness it would be 5, so it does not count here."""
        for n in "ab":
            self.w.servers[n].settings.update(faults=["not_under_witness"], max_lag=10)
            self.w.agents[n].run = None
        self.a.lead()
        self.b.follow(self.a.address)
        for _ in range(5):
            self.w.turn()
        self.assertEqual(self.w.agents["b"].peer_lag, 10)
        self.a.up = False
        for _ in range(30):
            self.w.turn()
        self.assertIn("would now: detach from the silent primary and ask for PROMOTE", self.lines)
        self.assertEqual(self.w.calls, [])

    def test_the_load_balancer_never_sees_the_record_that_was_made_up(self):
        self.a.lead()
        self.b.follow(self.a.address)
        for _ in range(3):
            self.w.turn()
        agent, seen = self.w.agents["a"], []
        real = tool["Agent"].plan

        def plan(twin):
            seen.append(agent.state()["primary"])
            return real(twin)
        with mock.patch.object(tool["Agent"], "plan", plan):
            agent.observe()
        self.assertEqual(seen, [{"ready": False, "reasons": ["no_record", "observe_only"]}])


class RandomWalk(unittest.TestCase):
    """R1: the elected node has every confirmed write. R2: never two nodes that accept writes, as long as
    the time assumption of W holds, which it does here because no server is paused."""

    def walk(self, root, seed, turns=250):
        w = World(root, seed)
        w.init()
        w.chance, w.blind, w.pinging = 0.15, 0.2, True
        rnd, confirmed, seen = w.random, set(), collections.Counter()
        for i in range(turns):
            event = rnd.random()
            r = w.arbiter.record
            alone = r.primary if r.mode == "SOLO" else None
            n = rnd.choice("ab")
            s = w.servers[n]
            if event < 0.03 and s.up and (n != alone or rnd.random() < 0.3):
                s.up = False
                s.keep = rnd.randint(0, len(s.log))
            elif event < 0.12 and not s.up:
                s.start(keep=s.keep)
            elif event < 0.15:
                w.link = not w.link
            elif event < 0.18:
                w.cut ^= {n}
            elif event < 0.20:
                w.witness_down = not w.witness_down
                w.start_witness()
            elif event < 0.24:
                w.start_agent(n)
            elif event < 0.27 and not w.witness_down:
                w.arbiter.change("switch", "operator", dict(gen=r.gen))
            elif event < 0.32:
                w.behind = rnd.randint(0, 3)
            elif event < 0.45:
                w.link, w.cut, w.witness_down, w.behind = True, set(), False, 0
            if rnd.random() < 0.03:
                s.shift = rnd.choice((0, 0, -3, -60, 60))   # somebody sets the wall clock
            if w.late and rnd.random() < 0.3:
                w.deliver(*w.late.pop(rnd.randrange(len(w.late))))
            old = w.agents[n]
            if s.up and s.role == "replica" and s.source == DEAD and old.holds and old.record.primary != n and w.link \
                    and s.other.up and s.other.role == "primary" and rnd.random() < 0.3:
                w.rejoin(n)
            r = w.arbiter.record
            if r.mode == "SWITCHING" and rnd.random() < 0.1:
                # The operator chooses a server that both sides of the switch confirmed everything to.
                for m, run in ((r.primary, r.primary_run), ("b" if r.primary == "a" else "a", r.replica_run)):
                    if w.servers[m].up and w.servers[m].run == run:
                        w.arbiter.beat(m, report(w.servers[m].role, run, r.gen, tool["digest"](r)))
                        w.arbiter.change("force", "operator", dict(gen=r.gen, node=m, run=run, incident="INC-1",
                                                                   accept_data_loss=True))
                        break
            if r.mode == "SOLO" and w.servers[r.primary].run != r.primary_run and rnd.random() < 0.05:
                # The only writer is gone, and nobody may go on. Losing its copy is a declared loss.
                m = rnd.choice("ab")
                if w.servers[m].up and m not in w.cut and not w.witness_down:
                    w.arbiter.beat(m, report(w.servers[m].role, w.servers[m].run, w.agents[m].record.gen,
                                             tool["digest"](w.agents[m].record)))
                    if not w.arbiter.change("force", "operator", dict(gen=r.gen, node=m, run=w.servers[m].run, incident="INC-1",
                                                                      accept_data_loss=True)):
                        confirmed &= set(w.servers[m].log)
                        seen["forced"] += 1
            for m in "ab":
                got = w.servers[m].write((i, m))
                seen[got] += 1
                if got in ("alone", "confirmed"):
                    confirmed.add((i, m))
            w.turn()
            r = w.arbiter.record
            elected = w.servers[r.primary]
            if r.mode == "SOLO" and elected.run == r.primary_run:
                self.assertLessEqual(confirmed, set(elected.log), "seed %d turn %d: %r" % (seed, i, r))
                seen["solo"] += 1
            both = [m for m in "ab" if w.servers[m].up and w.servers[m].role == "primary" and w.servers[m].bind != "127.0.0.1"
                    and (not w.servers[m].gate or w.servers[m].good())]
            self.assertLess(len(both), 2, "seed %d turn %d: %r" % (seed, i, r))
            seen["elections"] = r.gen
            # Nobody could go on from here in reality without `force`. Start over from a decision by hand.
            if r.mode == "PAIR" and all(s.up for s in w.servers.values()) and rnd.random() < 0.02 and \
                    w.servers[r.primary].run != r.primary_run and w.servers["b" if r.primary == "a" else "a"].run != r.replica_run:
                break
        return seen

    def test_random_faults(self):
        total = collections.Counter()

        def log(text):
            total["stopped handovers"] += text.startswith("stop the handover")
            total["followed"] += text.startswith("follow the other node, it has taken over")
        with mock.patch.dict(GLOBALS, log=log, write_durable=lambda p, t: Path(p).write_text(t)):
            for seed in range(int(os.environ.get("WITNESS_SEEDS", "150"))):
                with tempfile.TemporaryDirectory() as root:
                    total += self.walk(root, seed)
        # The walk has to reach the interesting states, or it proves nothing.
        self.assertGreater(total["elections"], 500, total)
        self.assertGreater(total["alone"], 500, total)
        self.assertGreater(total["confirmed"], 500, total)
        self.assertGreater(total["forced"], 20, total)
        self.assertGreater(total["stopped handovers"], 0, total)
        self.assertGreater(total["followed"], 0, total)
        if os.environ.get("WITNESS_SEEDS"):
            print(json.dumps({str(k): v for k, v in total.items()}))


if __name__ == "__main__":
    unittest.main()
