"""The protocol holds in every state within small bounds, and each rule is needed. See witness_model.py."""
import argparse
import unittest

import witness_model as model


def bounds(name):
    names = ("writes", "crashes", "generations", "messages", "switch")
    return argparse.Namespace(states=3000000, **dict(zip(names, model.SMALL[name])))


class Protocol(unittest.TestCase):
    def test_no_violation_in_any_state(self):
        problem, path, count, done = model.explore(bounds("protocol"))
        self.assertIsNone(problem, path)
        self.assertTrue(done, "stopped after %d states" % count)

    def test_a_switch_can_end_from_every_state(self):
        problem, path, count, done = model.ends(bounds("ends"))
        self.assertIsNone(problem, path)
        self.assertTrue(done, "stopped after %d states" % count)

    def test_every_rule_is_needed(self):
        for name in model.MUTANTS:
            with self.subTest(rule=model.MUTANTS[name]):
                problem, path, _, _ = (model.ends if name in model.ENDS else model.explore)(bounds(name), name)
                self.assertTrue(problem, "the model does not notice that this rule is missing")
                self.assertEqual(problem[:2], "E:" if name in model.ENDS else "R2" if name in ("attached", "open-start") else "R1", path)


if __name__ == "__main__":
    unittest.main()
