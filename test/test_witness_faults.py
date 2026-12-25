"""The checker of witness-faults.py notices what it is there for. No container is started."""
import importlib.machinery
import importlib.util
import os
import sys
import unittest

import witness_faults_inside as inside

sys.dont_write_bytecode = True
PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "witness-faults.py")
LOADER = importlib.machinery.SourceFileLoader("witness_faults", PATH)
faults = importlib.util.module_from_spec(importlib.util.spec_from_loader("witness_faults", LOADER))
LOADER.exec_module(faults)


def client(rows, held):
    """A client with ROWS of (node, seconds, reply, reply of WAIT). HELD: the numbers that the survivor holds."""
    c = inside.Client({"a": (), "b": ()}, None)
    c.run_name = "r"
    c.rows = [[i + 1, n, "w", t - 0.001, t, reply, wait, t] for i, (n, t, reply, wait) in enumerate(rows)]

    class Conn:
        def __init__(self, *args, **kw):
            pass

        def ask(self, *cmd, **kw):
            return [k.split(":")[1].encode() if int(k.split(":")[1]) in held else None for k in cmd[1:]]

        def close(self):
            pass

    before, inside.Conn = inside.Conn, Conn
    try:
        return c.analyse("a", None)
    finally:
        inside.Conn = before


class Writes(unittest.TestCase):
    def test_missing_writes_are_told_apart(self):
        rows = [("a", 1, "OK", 1), ("a", 2, "OK", 0), ("a", 3, None, None), ("a", 4, inside.Err("READONLY x"), None), ("a", 5, "OK", 1)]
        r = client(rows, {5})
        self.assertEqual((r["confirmed"], r["confirmed_missing"], r["plain"], r["plain_lost"]), (2, 1, 1, 1))
        self.assertEqual((r["unknown"], r["refused"]), (1, 1))
        r = client(rows, {1, 2, 5})
        self.assertEqual((r["confirmed_missing"], r["plain_lost"]), (0, 0))

    def test_an_error_reply_to_wait_confirms_nothing(self):
        self.assertEqual(client([("a", 1, "OK", inside.Err("UNBLOCKED"))], set())["confirmed_missing"], 0)

    def test_two_writers_are_measured(self):
        old = [("b", t / 10.0, "OK", 0) for t in range(0, 31)]
        new = [("a", t / 10.0, "OK", 0) for t in range(20, 60)]
        r = client(old + new, set())
        self.assertEqual(r["both_ms"], 1000)
        self.assertEqual(r["both_accepted"], {"a": 11, "b": 11})

    def test_one_late_answer_counts(self):
        r = client([("b", 3.05, "OK", 0)] + [("a", t / 10.0, "OK", 0) for t in range(20, 60)], set())
        self.assertIsNotNone(r["both_span"])

    def test_a_handover_is_not_two_writers(self):
        old = [("b", t / 10.0, "OK", 0) for t in range(0, 20)] + [("b", 2.1, inside.Err("READONLY"), None)]
        r = client(old + [("a", t / 10.0, "OK", 0) for t in range(25, 60)], set())
        self.assertIsNone(r["both_span"])


def record(gen, mode, primary):
    return {"gen": gen, "mode": mode, "primary": primary, "primary_run": "1", "replica_run": None}


def rig(steps):
    """STEPS of (time of the request, time of the answer, record)."""
    r = faults.Rig.__new__(faults.Rig)
    r.timeline, r.first_step, r.first_call = steps, 0, 0
    r.calls = [{"t0": a, "t": b, "record": x} for a, b, x in steps]
    return r


class Ownership(unittest.TestCase):
    STEPS = [(0, 0.1, record(1, "SOLO", "a")), (5, 5.1, record(2, "PAIR", "a")), (9, 9.1, record(3, "SOLO", "b"))]

    def test_open_gate(self):
        def seen(t, node, closed, role="master"):
            return rig(self.STEPS).gate_violations([[t, t + 0.01, node, role, closed, "run", 0, None]])
        self.assertFalse(seen(3, "a", False))
        self.assertTrue(seen(7, "a", False))
        self.assertFalse(seen(7, "a", True))
        self.assertTrue(seen(12, "a", False))
        self.assertFalse(seen(12, "a", False, "slave"))
        self.assertFalse(seen(12, "b", False))

    def test_record_goes_back(self):
        self.assertFalse(rig(self.STEPS).record_faults())
        self.assertTrue(rig(self.STEPS + [(11, 11.1, record(2, "PAIR", "a"))]).record_faults())
        self.assertTrue(rig(self.STEPS + [(11, 11.1, record(3, "SOLO", "a"))]).record_faults())


if __name__ == "__main__":
    unittest.main()
