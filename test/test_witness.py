"""The witness: its record on disk and its answers over real sockets on loopback. No container is needed."""
import io
import json
import os
import runpy
import socket
import stat
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

CLI = Path(__file__).resolve().parents[1] / "bin" / "duetwitness"
tool = runpy.run_path(str(CLI))
GLOBALS = tool["cmd_witness"].__globals__
RUN = {"a": "a" * 40, "b": "b" * 40, "a2": "c" * 40, "b2": "d" * 40}
KEYS = {("pair", "a"): b"A" * 32, ("pair", "b"): b"B" * 32, ("pair", "operator"): b"O" * 32,
        ("other", "a"): b"1" * 32, ("other", "b"): b"2" * 32, ("other", "operator"): b"3" * 32}


class Quiet(unittest.TestCase):
    def setUp(self):
        patch = mock.patch.dict(GLOBALS, log=lambda text: None)
        patch.start()
        self.addCleanup(patch.stop)
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.now = 1000.0


def beat(role, run, applied=0, automatic=True, offset=5, **more):
    return dict(dict(role=role, run=run, offset=offset, keys=1, applied=applied, applied_mark=None, automatic=automatic,
                     holds=False, closed=False, conflict=False, faults=[], max_lag=5, wait=10), **more)


class OneRecord(Quiet):
    """The arbiter without a network."""

    def arbiter(self):
        return tool["Arbiter"](str(self.root), "pair", ["a", "b"], clock=lambda: self.now)

    def ask(self, op, sender, gen, run=None, other=None, on=None, **more):
        return (on or self.w).change(op, sender, dict(more, gen=gen, run=run, replica_run=other))

    def setUp(self):
        Quiet.setUp(self)
        self.w = self.arbiter()
        self.w.beat("a", beat("replica", RUN["a"]))
        self.w.beat("b", beat("replica", RUN["b"]))
        self.assertIsNone(self.ask("init", "operator", 0, node="a"))
        self.assertIsNone(self.ask("pair", "a", 1, RUN["a"], RUN["b"]))
        self.assertEqual(self.w.record, (2, "PAIR", "a", RUN["a"], RUN["b"]))

    def test_every_change_raises_the_generation_and_survives_a_restart(self):
        for op, sender, run, other, want in (
                ("solo", "a", "a", None, (3, "SOLO", "a", RUN["a"], None)),
                ("pair", "a", "a", "b2", (4, "PAIR", "a", RUN["a"], RUN["b2"])),
                ("promote", "b", "b2", None, (5, "SOLO", "b", RUN["b2"], None)),
                ("pair", "b", "b2", "a2", (6, "PAIR", "b", RUN["b2"], RUN["a2"])),
                ("switch", "operator", None, None, (7, "SWITCHING", "b", RUN["b2"], RUN["a2"])),
                ("finish", "a", "a2", "b2", (8, "PAIR", "a", RUN["a2"], RUN["b2"]))):
            with self.subTest(op=op):
                if op in ("pair", "switch"):
                    b = {"a2": "b2", "b2": "a2", "a": "b2"}[run or "b2"]
                    self.w.beat("a", beat("replica", RUN[run if run and run[0] == "a" else b]))
                    self.w.beat("b", beat("replica", RUN[run if run and run[0] == "b" else "b2"]))
                self.assertIsNone(self.ask(op, sender, self.w.record.gen, RUN.get(run), RUN.get(other)))
                self.assertEqual(self.w.record, want)
                self.w = self.arbiter()
                self.assertEqual(self.w.record, want)

    def refused(self, *args, **more):
        before = self.w.record, Path(self.w.path).read_bytes()
        self.assertIsNotNone(self.ask(*args, **more), args)
        self.assertEqual((self.w.record, Path(self.w.path).read_bytes()), before)

    def test_in_pair_only_the_recorded_processes_may_ask(self):
        self.refused("promote", "b", 2, RUN["b2"])          # restarted: may have lost its tail
        self.refused("promote", "a", 2, RUN["a"])
        self.refused("solo", "a", 2, RUN["a2"])             # a restarted primary does not resume
        self.refused("solo", "b", 2, RUN["b"])
        self.refused("pair", "a", 2, RUN["a"], RUN["b2"])   # only from SOLO
        self.refused("finish", "b", 2, RUN["b"], RUN["a"])

    def test_a_stale_generation_and_a_repeated_request_change_nothing(self):
        for gen in (0, 1, 3):
            self.refused("promote", "b", gen, RUN["b"])
        self.assertIsNone(self.ask("promote", "b", 2, RUN["b"]))
        self.refused("promote", "b", 2, RUN["b"])
        self.refused("solo", "a", 2, RUN["a"])              # the old primary came second
        self.w.beat("a", beat("replica", RUN["a2"]))
        self.assertIsNone(self.ask("pair", "b", 3, RUN["b"], RUN["a2"]))
        self.refused("pair", "b", 3, RUN["b"], RUN["a2"])

    def test_while_switching_nobody_may_take_over_or_go_on_alone(self):
        self.assertIsNone(self.ask("switch", "operator", 2))
        self.refused("promote", "b", 3, RUN["b"])
        self.refused("solo", "a", 3, RUN["a"])
        self.refused("switch", "operator", 3)
        self.refused("finish", "b", 3, RUN["b2"], RUN["a"])
        self.refused("finish", "b", 3, RUN["b"], RUN["a2"])
        self.assertIsNone(self.ask("finish", "a", 3, RUN["a"], RUN["b"]))       # given up: the primary stays
        self.assertEqual(self.w.record, (4, "PAIR", "a", RUN["a"], RUN["b"]))

    def test_a_switch_ends_alone_only_when_the_other_process_was_restarted(self):
        for op, sender, run, victim, new in (("solo", "a", "a", "b", "b2"), ("promote", "b", "b", "a", "a2")):
            with self.subTest(op=op):
                self.setUp()
                self.assertIsNone(self.ask("switch", "operator", 2))
                self.refused(op, sender, 3, RUN[run])                   # it reports the recorded process
                self.w.beat(victim, beat("replica", RUN[new]))
                self.refused(op, sender, 3, RUN[run + "2"])             # and this one was restarted too
                self.refused(op, victim, 3, RUN[new])
                self.now += 6
                self.refused(op, sender, 3, RUN[run])                   # an old report proves nothing
                self.w.beat(victim, beat("replica", RUN[new]))
                self.assertIsNone(self.ask(op, sender, 3, RUN[run]))
                self.assertEqual(self.w.record, (4, "SOLO", sender, RUN[run], None))

    def test_settings_of_both_nodes_are_compared_before_they_become_a_pair(self):
        self.assertIsNone(self.ask("solo", "a", 2, RUN["a"]))
        good = dict(a={}, b={})
        for change in (dict(a=dict(max_lag=30, wait=40)), dict(b=dict(max_lag=30, wait=40)), dict(a=dict(max_lag=8)),
                       dict(b=dict(wait=7.5)), dict(b=dict(faults=["diskless_load"])), dict(a=dict(faults=["wait_too_short"]))):
            with self.subTest(change=change):
                for n in "ab":
                    self.assertIsNone(self.w.beat(n, beat("replica", RUN[n], **dict(good, **change)[n])))
                self.assertEqual(self.ask("pair", "a", 3, RUN["a"], RUN["b"]), "settings")
        for n in "ab":
            self.w.beat(n, beat("replica", RUN[n], max_lag=30, wait=33))
        self.assertIsNone(self.ask("pair", "a", 3, RUN["a"], RUN["b"]))
        self.w.beat("b", beat("replica", RUN["b"], max_lag=30, wait=10))
        self.assertEqual(self.ask("switch", "operator", 4), "settings")
        self.now += 6
        self.assertEqual(self.ask("switch", "operator", 4), "node_silent")

    def test_a_failure_before_the_rename_grants_nothing(self):
        for call in ("fsync", "replace"):
            with self.subTest(call=call):
                with mock.patch.object(GLOBALS["os"], call, side_effect=OSError(28, "No space left on device")):
                    with self.assertRaises(OSError):
                        self.ask("promote", "b", 2, RUN["b"])
                self.w.ready()
                self.assertEqual(self.w.record.gen, 2)
                self.assertEqual(self.arbiter().record.gen, 2)

    def test_a_record_that_may_not_survive_a_power_loss_is_not_reported(self):
        # The rename worked and the directory could not be synced: the next power loss may undo it.
        with mock.patch.dict(GLOBALS, sync_directory=mock.Mock(side_effect=OSError(5, "Input/output error"))):
            with self.assertRaises(OSError):
                self.ask("promote", "b", 2, RUN["b"])
            for _ in range(2):
                with self.assertRaises(OSError):
                    self.w.ready()
        self.w.ready()
        self.assertEqual(self.w.record, (3, "SOLO", "b", RUN["b"], None))

    def test_killed_between_write_and_rename(self):
        # A real process that dies inside os.replace. Its temporary file must never become the record.
        code = ("import os, runpy, sys\n"
                "t = runpy.run_path(sys.argv[1])\n"
                "a = t['Arbiter'](sys.argv[2], 'pair', ['a', 'b'])\n"
                "os.replace = lambda *x: os._exit(9)\n"
                "a.change('promote', 'b', dict(gen=2, run='b' * 40))\n")
        p = subprocess.run([sys.executable, "-B", "-c", code, str(CLI), str(self.root)])
        self.assertEqual(p.returncode, 9)
        self.assertTrue(list(self.root.glob(".tmp-*")))
        self.assertEqual(self.arbiter().record, (2, "PAIR", "a", RUN["a"], RUN["b"]))

    def test_a_damaged_file_refuses_everything_until_an_operator_decides(self):
        path = Path(self.w.path)
        good = path.read_text()
        for text in ("", good[:40], good.replace('"gen":2', '"gen":3'), good.replace("PAIR", "SOLO"), "[" * 5000,
                     good.replace('"cluster":"pair"', '"cluster":"other"')):
            with self.subTest(text=text[:20]):
                path.write_text(text)
                self.w = self.arbiter()
                self.assertEqual((self.w.record, self.w.problem), (None, "unreadable"))
                for op, sender, run in (("promote", "b", "b"), ("solo", "a", "a"), ("switch", "operator", None),
                                        ("force", "operator", "b")):
                    self.assertEqual(self.ask(op, sender, 2, RUN.get(run), node="b", incident="INC-1",
                                              accept_data_loss=True), "unreadable")
        self.w.beat("a", beat("primary", RUN["a"], applied=2))
        self.w.beat("b", beat("replica", RUN["b"], applied=2))
        self.assertEqual(self.ask("init", "operator", 0, node="b"), "not_the_primary")
        self.assertIsNone(self.ask("init", "operator", 0, node="a"))
        self.assertEqual(self.w.record, (3, "SOLO", "a", RUN["a"], None))
        self.assertTrue(Path(self.w.path + ".unreadable").exists())

    def test_an_old_copy_of_the_record_freezes_the_witness(self):
        old = Path(self.w.path).read_text()
        self.assertIsNone(self.ask("solo", "a", 2, RUN["a"]))
        Path(self.w.path).write_text(old)
        self.w = self.arbiter()
        self.w.seen(2, tool["digest"](self.w.record))
        self.w.seen(0)                                      # a node that has applied nothing yet
        self.assertIsNone(self.w.problem)
        self.w.seen(3)                                      # the primary has applied generation 3
        for w in (self.w, self.arbiter()):
            self.assertEqual(w.problem, "frozen")
            self.assertEqual(self.ask("promote", "b", 2, RUN["b"], on=w), "frozen")
        self.w.beat("a", beat("primary", RUN["a"], applied=3))
        self.w.beat("b", beat("replica", RUN["b"], applied=2))
        self.assertIsNone(self.ask("init", "operator", 0, node="a"))
        self.assertEqual(self.w.record, (4, "SOLO", "a", RUN["a"], None))

    def test_another_record_with_the_same_generation_freezes_it_too(self):
        old = Path(self.w.path).read_text()
        self.assertIsNone(self.ask("solo", "a", 2, RUN["a"]))
        lost = tool["digest"](self.w.record)
        Path(self.w.path).write_text(old)
        self.w = self.arbiter()
        self.assertIsNone(self.ask("promote", "b", 2, RUN["b"]))        # only the stale node reached it
        mark = tool["digest"](self.w.record)
        self.assertNotEqual(lost, mark)
        self.w.seen(3, mark)
        self.assertIsNone(self.w.problem)
        self.w.seen(3, lost)
        for w in (self.w, self.arbiter()):
            self.assertEqual((w.problem, w.record), ("frozen", (3, "SOLO", "b", RUN["b"], None)))
        self.w.beat("a", beat("primary", RUN["a"], applied=3, applied_mark=lost))
        self.w.beat("b", beat("primary", RUN["b"], applied=3, applied_mark=mark))
        self.assertEqual(self.ask("init", "operator", 0, node="a"), "two_primaries")
        good = dict(node="a", incident="INC-7", accept_data_loss=True)
        self.assertIsNone(self.ask("force", "operator", 3, RUN["a"], **good))
        self.assertEqual((self.w.record, self.w.problem), ((4, "SOLO", "a", RUN["a"], None), None))

    def test_force_on_a_frozen_record_is_newer_than_what_froze_it(self):
        self.w.seen(9, "0" * 16)
        self.w.beat("b", beat("primary", RUN["b"], applied=12))
        good = dict(node="b", incident="INC-7", accept_data_loss=True)
        self.assertIsNone(self.ask("force", "operator", 2, RUN["b"], **good))
        self.assertEqual(self.w.record.gen, 13)
        self.w.seen(20, "0" * 16)
        self.now += 6
        self.w.beat("b", beat("primary", RUN["b"], applied=13))
        self.assertIsNone(self.ask("force", "operator", 13, RUN["b"], **good))
        self.assertEqual(self.w.record.gen, 1021)           # the silent node may have applied more than it told

    def test_one_surviving_node_can_get_a_new_record(self):
        """The primary is dead and the witness lost its file."""
        self.now += 60
        for text, problem in ((None, "no_record"), ("{", "unreadable")):
            with self.subTest(problem=problem):
                path = Path(self.w.path)
                path.unlink() if text is None else path.write_text(text)
                self.w = self.arbiter()
                self.assertEqual(self.w.problem, problem)
                self.w.beat("b", beat("replica", RUN["b"], applied=2))
                good = dict(node="b", accept_data_loss=True, incident="INC-9")
                for change in (dict(incident=None), dict(incident="yes"), dict(accept_data_loss=False), dict(node="a")):
                    self.assertEqual(self.ask("init", "operator", 0, **dict(good, **change)), "node_silent")
                self.assertIsNone(self.ask("init", "operator", 0, **good))
                self.assertEqual(self.w.record, (1003, "SOLO", "b", RUN["b"], None))
                self.assertIn("INC-9", Path(self.w.audit).read_text())
                self.w.seen(5, "0" * 16)                    # the other node returns with what it had
                self.assertIsNone(self.w.problem)

    def test_an_impossible_generation_is_refused(self):
        limit = tool["MAX_GEN"]
        self.assertEqual(self.w.beat("b", beat("replica", RUN["b"], applied=limit - 1)), "bad_request")
        self.assertIsNone(self.w.beat("b", beat("replica", RUN["b"], applied=1000)))
        self.w.record = None
        self.assertEqual(self.w.beat("b", beat("replica", RUN["b"], applied=limit - 1)), "bad_request")
        self.w.problem = "no_record"
        self.assertIsNone(self.w.beat("b", beat("replica", RUN["b"], applied=limit - 2 * tool["REACH"])))
        self.assertIsNone(self.ask("init", "operator", 0, node="b", accept_data_loss=True))
        self.assertEqual(self.arbiter().record, self.w.record)          # the witness can read what it wrote

    def test_a_beat_with_a_wrong_field_is_refused(self):
        good = beat("replica", RUN["b"])
        for change in (dict(faults=["x"]), dict(faults="diskless_load"), dict(faults=["wait_too_short"] * 9), dict(wait=None),
                       dict(wait=float("nan")), dict(max_lag="5"), dict(max_lag=True), dict(closed=None), dict(applied_mark="x"),
                       dict(applied_mark=5), dict(conflict=None), dict(offset=2 ** 63), dict(offset=-2 ** 63), dict(keys=10 ** 3000),
                       dict(max_lag=10 ** 9), dict(max_lag=-1)):
            with self.subTest(change=change):
                self.assertEqual(self.w.beat("b", dict(good, **change)), "bad_request")

    def test_the_largest_reply_fits_into_what_a_client_accepts(self):
        """Otherwise the holder of one node key could lock out the other node and the operator."""
        n, m, o = "n" * 32, "m" * 32, "operator"
        keys = {("c" * 32, x): x.encode() * 4 for x in (n, m, o)}
        w = tool["Witness"](str(self.root), keys).arbiters["c" * 32]
        big = beat("primary", RUN["a"], applied=tool["MAX_GEN"] - 2 * tool["REACH"], applied_mark="f" * 16, automatic=False,
                   offset=-2 ** 63 + 1, keys=-2 ** 63 + 1, max_lag=10 ** 9 - 1, wait=1234.567890123456,
                   faults=["not_under_witness"] * 4)
        for x in (n, m):
            self.assertIsNone(w.beat(x, big))
        w.record = tool["Record"](tool["MAX_GEN"] - 1, "SWITCHING", n, RUN["a"], RUN["b"])
        w.clock = lambda: 1e12 + 1 / 3
        reply = dict(w.view(o, both=True), done=False, reason="generation_limit", cluster="c" * 32, op="promote", to=n,
                     gen=tool["MAX_GEN"] - 1, nonce="f" * 32, challenge="f" * 32)
        reply["from"] = "witness"
        self.assertLess(len(tool["compact"](reply)), tool["MAX_BODY"] * 3 // 4)

    def test_a_new_record_needs_both_nodes_and_never_replaces_a_good_one(self):
        self.assertEqual(self.ask("init", "operator", 0, node="a"), "record_exists")
        os.unlink(self.w.path)
        self.w = self.arbiter()
        self.assertEqual(self.ask("init", "operator", 0, node="a"), "node_silent")
        self.w.beat("a", beat("replica", RUN["a"], applied=7))
        self.assertEqual(self.ask("init", "operator", 0, node="a"), "node_silent")
        self.w.beat("b", beat("replica", RUN["b"], applied=7, automatic=False))
        self.assertEqual(self.ask("init", "operator", 0, node="a"), "observe_only")
        self.w.beat("b", beat("replica", RUN["b"], applied=9))
        self.assertEqual(self.ask("init", "operator", 0, node="a"), "no_primary")
        self.assertEqual(self.ask("init", "operator", 0, node="c"), "unknown_node")
        self.now += 6
        self.assertEqual(self.ask("init", "operator", 0, node="a", accept_data_loss=True), "node_silent")
        self.w.beat("a", beat("primary", RUN["a"], applied=7))
        self.w.beat("b", beat("primary", RUN["b"], applied=9))
        self.assertEqual(self.ask("init", "operator", 0, node="b", accept_data_loss=True), "two_primaries")
        self.w.beat("a", beat("replica", RUN["a"], applied=7))
        self.assertIsNone(self.ask("init", "operator", 0, node="b"))
        self.assertEqual(self.w.record, (10, "SOLO", "b", RUN["b"], None))

    def test_a_primary_that_missed_a_record_is_not_taken_without_a_confirmation(self):
        """It was cut off and stays closed. The other node took over, was restarted, and the witness lost its file."""
        os.unlink(self.w.path)
        self.w = self.arbiter()
        self.w.beat("a", beat("primary", RUN["a"], applied=2, closed=True))
        self.w.beat("b", beat("replica", RUN["b2"], applied=3, holds=True))
        self.assertEqual(self.ask("init", "operator", 0, node="a"), "newer_elsewhere")
        self.assertIsNone(self.ask("init", "operator", 0, node="a", accept_data_loss=True))
        self.assertEqual(self.w.record, (4, "SOLO", "a", RUN["a"], None))

    def test_force_needs_an_incident_a_confirmation_and_the_same_process(self):
        good = dict(node="b", incident="INC-7", accept_data_loss=True)
        self.w.beat("b", beat("replica", RUN["b2"]))
        for change in (dict(incident=None), dict(incident="yes"), dict(accept_data_loss=False), dict(node="c"),
                       dict(node="operator")):
            self.refused("force", "operator", 2, RUN["b2"], **dict(good, **change))
        self.refused("force", "operator", 2, RUN["b"], **good)
        self.refused("force", "operator", 1, RUN["b2"], **good)
        self.assertIsNone(self.ask("force", "operator", 2, RUN["b2"], **good))
        self.assertEqual(self.w.record, (3, "SOLO", "b", RUN["b2"], None))
        self.assertIn("INC-7", Path(self.w.audit).read_text())


class Served(Quiet):
    """Requests over a socket."""

    def setUp(self):
        Quiet.setUp(self)
        self.serve()

    def serve(self):
        self.witness = tool["Witness"](str(self.root), dict(KEYS))
        self.stop = threading.Event()
        self.listener = tool["open_listener"](("127.0.0.1", 0))
        self.address = self.listener.getsockname()[:2]
        self.thread = threading.Thread(target=tool["accept_loop"], args=(self.listener, self.witness.serve_one, self.stop))
        self.thread.start()
        self.addCleanup(self.close)

    def close(self):
        self.stop.set()
        self.thread.join(5)

    def client(self, name, cluster="pair", key=None):
        return tool["Client"](self.address, cluster, name, key or KEYS[cluster, name], timeout=5)

    def start_pair(self):
        a, b, op = self.client("a"), self.client("b"), self.client("operator")
        a.call("beat", **beat("replica", RUN["a"]))
        b.call("beat", **beat("replica", RUN["b"]))
        self.assertTrue(op.call("init", node="a")["done"])
        self.assertTrue(a.call("pair", 1, run=RUN["a"], replica_run=RUN["b"])["done"])
        return a, b, op

    def record(self):
        return self.witness.arbiters["pair"].record

    def raw(self, data, timeout=6):
        with socket.create_connection(self.address, timeout) as s:
            s.sendall(data)
            out = b""
            while True:
                chunk = s.recv(65536)
                if not chunk:
                    return out
                out += chunk

    def capture(self, client, *args, **fields):
        """The exact bytes of a request that the witness carried out."""
        sent = []
        real = client.exchange

        def spy(path, body, mac):
            sent.append(("POST %s HTTP/1.0\r\nContent-Length: %d\r\nX-Duet-MAC: %s\r\n\r\n" % (path, len(body), mac)).encode()
                        + body)
            return real(path, body, mac)
        client.exchange = spy
        try:
            client.call(*args, **fields)
        finally:
            client.exchange = real
        return sent[-1]

    def test_first_request_wins_and_the_other_node_learns_the_record(self):
        a, b, _ = self.start_pair()
        won, lost = b.call("promote", 2, run=RUN["b"]), a.call("solo", 2, run=RUN["a"])
        self.assertTrue(won["done"])
        self.assertEqual((lost["done"], lost["reason"]), (False, "stale_generation"))
        self.assertEqual(lost["record"]["primary"], "b")

    def test_a_recorded_request_is_worth_nothing_later(self):
        a, b, _ = self.start_pair()
        solo = self.capture(a, "solo", 2, run=RUN["a"])
        promote = self.capture(b, "promote", 3, run=RUN["b"])       # refused: SOLO(a)
        report = self.capture(b, "beat", **beat("replica", RUN["b"], offset=77))
        b.call("beat", **beat("replica", RUN["b"], offset=88))
        before = self.record()
        for data in (solo, promote, report):
            self.assertIn(b" 409 ", self.raw(data).split(b"\r\n")[0])
        self.assertEqual(self.record(), before)
        self.assertEqual(self.witness.arbiters["pair"].beats["b"][0]["offset"], 88)
        self.close()                                                 # and also not after a restart
        self.serve()
        for data in (solo, promote, report):
            self.assertIn(b" 409 ", self.raw(data).split(b"\r\n")[0])
        self.assertEqual(self.record(), before)

    def test_a_repeated_request_does_not_take_the_token_of_the_real_node(self):
        a, _, _ = self.start_pair()
        old = self.capture(a, "beat", **beat("primary", RUN["a"], offset=1))
        real, stop = a.exchange, []

        def replayed(path, body, mac):              # before every exchange, as often as an attacker likes
            for _ in range(5):
                self.assertIn(b" 409 ", self.raw(old).split(b"\r\n")[0])
            stop.append(1)
            return real(path, body, mac)
        a.exchange = replayed
        for i in range(10):
            self.assertTrue(a.call("beat", **beat("primary", RUN["a"], offset=100 + i))["done"])
            self.assertEqual(self.witness.arbiters["pair"].beats["a"][0]["offset"], 100 + i)
        self.assertEqual(len(stop), 10)             # one exchange each: the token was still good

    def test_a_request_of_a_stranger_never_ends_in_a_traceback(self):
        err = io.StringIO()
        with mock.patch.object(sys, "stderr", err):
            for body in (b'{"cluster":"\\ud800","from":"a"}', b'{"cluster":"pair","from":"a","nonce":"\\udfff"}',
                         b'{"cluster":["x"],"from":{}}', b'{"cluster":"pair","from":"a","gen":1e999}', b'"x"', b"\xff", b"[" * 4000):
                with self.subTest(body=body[:40]):
                    data = b"POST /1/beat HTTP/1.0\r\nContent-Length: %d\r\nX-Duet-MAC: \xff\r\n\r\n" % len(body) + body
                    self.assertRegex(self.raw(data).split(b"\r\n")[0], b" 40[03] ")
        self.assertEqual(err.getvalue(), "")

    def test_wrong_key_wrong_cluster_and_wrong_role_are_refused(self):
        a, b, _ = self.start_pair()
        before = self.record()
        for client in (self.client("b", key=KEYS["pair", "a"]), self.client("b", key=KEYS["other", "b"]),
                       self.client("b", key=b"x" * 32), self.client("c", key=b"x" * 32)):
            with self.assertRaisesRegex(tool["WitnessError"], "403"):
                client.call("promote", 2, run=RUN["b"])
        with self.assertRaisesRegex(tool["WitnessError"], "403"):
            b.call("force", 2, node="b", run=RUN["b"], incident="INC-1", accept_data_loss=True)
        with self.assertRaisesRegex(tool["WitnessError"], "403"):
            self.client("operator").call("promote", 2, run=RUN["b"])
        # The same bytes for another cluster or operation do not carry a valid signature.
        data = self.capture(a, "beat", **beat("primary", RUN["a"]))
        for old, new in ((b'"cluster":"pair"', b'"cluster":"othr"'), (b"/1/beat", b"/1/solo"), (b'"from":"a"', b'"from":"b"')):
            self.assertIn(b" 403 ", self.raw(data.replace(old, new)).split(b"\r\n")[0])
        self.assertEqual(self.record(), before)

    def test_an_answer_must_be_signed_and_belong_to_the_question(self):
        a, _, _ = self.start_pair()
        real = a.exchange
        old = []

        def other_nonce(path, body, mac):
            answer = real(path, body, mac)
            old.append(answer)
            return old[0]
        a.exchange = other_nonce
        a.call("state")
        with self.assertRaisesRegex(tool["WitnessError"], "not authentic"):
            a.call("state")

        def changed(path, body, mac):
            status, headers, reply = real(path, body, mac)
            return status, headers, reply.replace(b'"PAIR"', b'"SOLO"')
        a.exchange = changed
        with self.assertRaisesRegex(tool["WitnessError"], "not authentic"):
            a.call("state")

    def test_limits(self):
        def first(data):
            return self.raw(data).split(b"\r\n")[0]
        self.assertIn(b" 405 ", first(b"GET /1/state HTTP/1.0\r\n\r\n"))
        self.assertIn(b" 404 ", first(b"POST /other HTTP/1.0\r\n\r\n"))
        self.assertIn(b" 400 ", first(b"nonsense\r\n\r\n"))
        self.assertIn(b" 400 ", first(b"POST /1/state HTTP/1.0\r\nContent-Length: 2\r\n\r\n[]"))
        self.assertIn(b" 413 ", first(b"POST /1/state HTTP/1.0\r\nContent-Length: 5000\r\n\r\n"))
        self.assertIn(b" 413 ", first(b"POST /1/state HTTP/1.0\r\nX: " + b"x" * 9000))
        began = time.monotonic()
        with socket.create_connection(self.address, 10) as s:       # one byte at a time does not extend the deadline
            s.sendall(b"POST /1/state HTTP/1.0\r\n")
            s.settimeout(0.5)
            reply = b""
            while not reply and time.monotonic() - began < 8:
                try:
                    s.sendall(b"x")
                    reply = s.recv(100)
                except socket.timeout:
                    pass
        self.assertIn(b" 408 ", reply)
        self.assertLess(time.monotonic() - began, 5)

    def test_a_disk_error_is_not_an_answer(self):
        _, b, _ = self.start_pair()
        with mock.patch.object(GLOBALS["os"], "fsync", side_effect=OSError(28, "No space left on device")):
            with self.assertRaisesRegex(tool["WitnessError"], "disk"):
                b.call("promote", 2, run=RUN["b"])
            with self.assertRaisesRegex(tool["WitnessError"], "disk"):
                b.call("state")
        self.assertEqual(b.call("state")["record"]["gen"], 2)

    def test_status_command(self):
        self.start_pair()
        self.client("a").call("beat", **beat("primary", RUN["a"]))
        key = self.root / "operator.key"
        key.write_text("pair operator %s\n" % (b"O" * 32).hex())
        key.chmod(0o600)
        run = [sys.executable, "-B", str(CLI), "status", "--json", "--witness", "%s:%d" % self.address, "--key-file", str(key)]
        p = subprocess.run(run, stdout=subprocess.PIPE)
        out = json.loads(p.stdout.decode())
        self.assertEqual((p.returncode, out["healthy"], out["schema"], out["reasons"]), (0, True, 1, []))
        self.assertEqual(out["record"]["mode"], "PAIR")
        self.client("b").call("beat", **beat("replica", RUN["b"], faults=["wait_too_short"]))
        self.client("a").call("beat", **beat("primary", RUN["a"], keys=17, closed=True, max_lag=30))
        p = subprocess.run(run, stdout=subprocess.PIPE)
        self.assertEqual((p.returncode, json.loads(p.stdout.decode())["reasons"]), (1, ["closed_to_clients", "wait_too_short"]))
        text = subprocess.run([x for x in run if x != "--json"], stdout=subprocess.PIPE).stdout.decode()
        for part in ("primary, 17 keys", "closed to clients", "--wait of this agent must be at least 3 s longer"):
            self.assertIn(part, text)
        self.client("a").call("solo", 2, run=RUN["a"])
        self.client("b").call("beat", **beat("primary", RUN["b"], holds=True))
        p = subprocess.run(run, stdout=subprocess.PIPE)
        self.assertEqual((p.returncode, json.loads(p.stdout.decode())["reasons"]), (1, ["closed_to_clients", "not_paired", "two_primaries"]))

    def status(self, name="operator"):
        code, text = self.operate("status", "--json", key=name)
        d = json.loads(text)
        return code, d["reasons"], sorted(d["nodes"])

    def test_status_is_the_same_with_a_node_key(self):
        self.start_pair()
        self.client("a").call("beat", **beat("primary", RUN["a"]))
        for name in ("operator", "a", "b"):
            with self.subTest(key=name):
                self.assertEqual(self.status(name), (0, [], ["a", "b"]))
        self.close()                                # a new witness has heard from b only
        self.serve()
        self.client("b").call("beat", **beat("replica", RUN["b"]))
        for name in ("operator", "a", "b"):
            with self.subTest(key=name, silent="a"):
                self.assertEqual(self.status(name), (1, ["node_silent"], ["a", "b"]))

    def test_status_compares_the_reports_with_the_record(self):
        self.start_pair()
        a, b = self.client("a"), self.client("b")
        needs = "A person has to decide"
        for mine, other, reasons, person in (
                (dict(), dict(), [], False),
                (dict(run=RUN["a2"], role="replica"), dict(), ["no_primary"], False),       # b will take over
                (dict(run=RUN["a2"], role="replica"), dict(run=RUN["b2"]), ["no_primary", "replica_restarted"], True),
                (dict(role="replica"), dict(), ["no_primary"], False),
                (dict(), dict(run=RUN["b2"]), ["replica_restarted"], False),
                (dict(closed=True), dict(), ["closed_to_clients"], False),
                (dict(closed=True, conflict=True), dict(), ["closed_to_clients", "record_conflict"], False)):
            with self.subTest(a=mine, b=other):
                a.call("beat", **dict(beat("primary", RUN["a"]), **mine))
                b.call("beat", **dict(beat("replica", RUN["b"]), **other))
                self.assertEqual(self.status()[:2], (int(bool(reasons)), reasons))
                text = self.operate("status")[1]
                self.assertEqual((needs in text.replace("See `duetwitness status`", "") and "none of the recorded" in text), person)
        a.call("beat", **beat("primary", RUN["a"]))
        a.call("solo", 2, run=RUN["a"])
        for mine, reasons, person in ((dict(), ["not_paired"], False), (dict(role="replica"), ["no_primary", "not_paired"], False),
                                      (dict(role="replica", run=RUN["a2"]), ["no_primary", "not_paired"], True)):
            with self.subTest(solo=mine):
                a.call("beat", **dict(beat("primary", RUN["a"]), **mine))
                b.call("beat", **beat("replica", RUN["b2"], closed=True))
                self.assertEqual(self.status()[1], reasons)
                self.assertEqual("none of the recorded" in self.operate("status")[1], person)

    def test_an_incident_that_is_not_accepted_is_named(self):
        self.start_pair()
        for command in (("force", "--node"), ("init", "--primary")):
            for bad in ("INC 7", "RECORD", "yes"):
                with self.subTest(command=command[0], incident=bad):
                    code, text = self.operate(*(command + ("b", "--peer-fenced", bad, "--accept-data-loss")))
                    self.assertEqual((code, "takes an incident" in text, "Then add" in text), (2, True, False), text)
        self.assertEqual(self.record().gen, 2)

    def test_a_number_without_an_end_does_not_lock_out_the_others(self):
        a, b, op = self.start_pair()
        self.assertEqual(b.call("beat", **beat("replica", RUN["b"], offset=int("9" * 3700)))["reason"], "bad_request")
        self.assertTrue(a.call("beat", **beat("primary", RUN["a"]))["done"])
        self.assertEqual(op.call("state")["record"]["gen"], 2)

    def operate(self, *args, **kw):
        name = kw.get("key", "operator")
        key = self.root / (name + ".key")
        key.write_text("pair %s %s\n" % (name, KEYS["pair", name].hex()))
        key.chmod(0o600)
        p = subprocess.run([sys.executable, "-B", str(CLI), args[0], "--witness", "%s:%d" % self.address, "--key-file", str(key)]
                           + list(args[1:]), stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        return p.returncode, p.stdout.decode()

    def test_force_shows_both_copies_first(self):
        self.start_pair()
        self.client("a").call("beat", **beat("primary", RUN["a"], keys=17))
        self.client("b").call("beat", **beat("replica", RUN["b"], keys=5, holds=True))
        code, text = self.operate("force", "--node", "b")
        self.assertEqual(code, 1)
        for part in ("Nothing changed", "17 keys", "5 keys", "may hold data of its own", "do not compare"):
            self.assertIn(part, text)
        self.assertEqual(self.record().gen, 2)

    def test_a_switch_with_a_short_timeout_ends_in_a_message(self):
        self.start_pair()
        code, text = self.operate("switch", "--timeout", "0.001")
        self.assertEqual((code, self.record().mode), (1, "SWITCHING"))
        self.assertIn("NOT FINISHED", text)
        self.assertNotIn("Traceback", text)

    def test_init_for_one_node_after_the_file_was_lost(self):
        self.start_pair()
        self.close()
        os.unlink(str(self.root / "pair.json"))
        self.serve()
        self.client("b").call("beat", **beat("replica", RUN["b"], applied=2, keys=5))
        code, text = self.operate("force", "--node", "b")
        self.assertEqual(code, 1)
        self.assertIn("duetwitness init", text)
        code, text = self.operate("init", "--primary", "b")
        self.assertEqual(code, 1)
        for part in ("5 keys", "--peer-fenced RECORD --accept-data-loss"):
            self.assertIn(part, text)
        code, text = self.operate("init", "--primary", "b", "--peer-fenced", "INC-1", "--accept-data-loss")
        self.assertEqual(code, 0, text)
        self.assertEqual((self.record().mode, self.record().primary), ("SOLO", "b"))


class Files(Quiet):
    def test_an_agent_takes_no_name_for_the_witness(self):
        """A name lookup has no time limit, and an isolated primary has to be closed in time."""
        key = self.root / "a.key"
        key.write_text("pair a " + "0" * 64 + "\n")
        key.chmod(0o644)                            # a good address gets as far as the key file
        for where, code in (("witness.example:8010", 2), ("0.0:8010", 2), ("127.0.0.1:8010", 1), ("[::1]:8010", 1)):
            with self.subTest(witness=where):
                self.assertEqual(self.cli("node", "--witness", where, "--key-file", str(key))[0], code)

    def cli(self, *args):
        p = subprocess.run([sys.executable, "-B", str(CLI)] + list(args), stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                           timeout=20)
        return p.returncode, (p.stdout + p.stderr).decode()

    def test_keygen_writes_private_files_and_never_replaces_one(self):
        out = self.root / "keys"
        self.assertEqual(self.cli("keygen", "--cluster", "pair", "--out", str(out))[0], 0)
        files = sorted(p.name for p in out.iterdir())
        self.assertEqual(files, ["a.key", "b.key", "operator.key", "witness.keys"])
        for p in out.iterdir():
            self.assertEqual(stat.S_IMODE(p.stat().st_mode), 0o600)
        keys = tool["read_keys"](str(out / "witness.keys"))
        self.assertEqual(sorted(n for _, n in keys), ["a", "b", "operator"])
        self.assertEqual(len(set(keys.values())), 3)
        self.assertTrue(all(len(k) == 32 for k in keys.values()))
        before = (out / "a.key").read_text()
        self.assertEqual(self.cli("keygen", "--cluster", "pair", "--out", str(out))[0], 1)
        self.assertEqual((out / "a.key").read_text(), before)

    def test_an_open_or_wrong_key_file_is_refused(self):
        path = self.root / "a.key"
        path.write_text("pair a " + "0" * 64 + "\n")
        for mode in (0o644, 0o640, 0o400):
            path.chmod(mode)
            code, text = self.cli("node", "--witness", "127.0.0.1:1", "--key-file", str(path))
            self.assertEqual(code, 1)
            self.assertIn("0600", text)
        path.chmod(0o600)
        link = self.root / "link.key"
        link.symlink_to(path)
        self.assertEqual(self.cli("status", "--witness", "127.0.0.1:1", "--key-file", str(link))[0], 1)
        code, text = self.cli("switch", "--witness", "127.0.0.1:1", "--key-file", str(path))
        self.assertEqual(code, 1)
        self.assertIn("operator", text)

    def test_one_address_and_one_witness_per_directory(self):
        keys = self.root / "keys"
        self.cli("keygen", "--cluster", "pair", "--out", str(keys))
        state = self.root / "state"
        for bad in ("0.0.0.0:1", "[::]:1", "8010", "0.0:1", "0:1", "000.0.0.0:1", "[::0]:1", "[0:0:0:0:0:0:0:0]:1", "[::ffff:0.0.0.0]:1"):
            with self.subTest(address=bad):
                code, text = self.cli("witness", "--keys", str(keys / "witness.keys"), "--state", str(self.root / "other"), "--listen", bad)
                self.assertEqual(code, 2, text)
        with mock.patch.object(GLOBALS["socket"], "getaddrinfo", return_value=[(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("0.0.0.0", 0))]):
            with self.assertRaises(SystemExit):             # a name that stands for all addresses
                tool["open_listener"](("everywhere", 0))
        state.mkdir(mode=0o700)
        lock = tool["lock_file"](str(state / "lock"), "witness")
        self.addCleanup(os.close, lock)
        code, text = self.cli("witness", "--keys", str(keys / "witness.keys"), "--state", str(state), "--listen", "127.0.0.1:1")
        self.assertEqual(code, 1)
        self.assertIn("already uses", text)

    def test_one_agent_per_container(self):
        """Also with another state directory. Each of the two would not know what the other one has asked for."""
        self.cli("keygen", "--cluster", "pair", "--out", str(self.root / "keys"))
        node = ["node", "--witness", "127.0.0.1:1", "--key-file", str(self.root / "keys" / "a.key"), "--runtime", "docker",
                "--name", "sample", "--listen", "127.0.0.1:1"]
        with mock.patch.dict(os.environ, HOME=str(self.root)):
            args = mock.Mock(runtime="docker")
            args.name = "sample"
            held = tool["lock_file"](tool["container_lock"](args), "agent")
            self.addCleanup(os.close, held)
            code, text = self.cli(*(node + ["--state", str(self.root / "another")]))
            self.assertEqual(code, 1)
            self.assertIn("already runs for container sample", text)
            args.name = "other"
            self.assertNotEqual(tool["container_lock"](args), None)
            os.close(tool["lock_file"](tool["container_lock"](args), "agent"))


if __name__ == "__main__":
    unittest.main()
