"""Recalculate the published rejection window from both sets of replies."""
import json
import unittest
from pathlib import Path

RESULTS = Path(__file__).resolve().parent / "results"


class WriteLimit(unittest.TestCase):
    def test_both_tables_follow_the_same_twelve_cuts(self):
        record = json.loads((RESULTS / "write-limit.json").read_text(encoding="utf-8"))
        guide = (RESULTS / "write-limit.md").read_text(encoding="utf-8")
        self.assertEqual(record["service_nodes"], 2)
        self.assertEqual(record["min_replicas_to_write"], 1)
        self.assertEqual(len(record["trials"]), 12)
        total = sum(len(t["accepted_ms"]) for t in record["trials"])
        self.assertEqual(total, 315)
        for limit in (1, 2, 5, 10):
            trials = [t for t in record["trials"] if t["lag_seconds"] == limit]
            self.assertEqual([t["trial"] for t in trials], ["a", "b", "c"])
            for trial in trials:
                accepted = trial["accepted_ms"]
                rejected = trial["refused_ms"]
                self.assertTrue(accepted)
                self.assertEqual(len(rejected), 5)
                replies = accepted + rejected
                self.assertTrue(all(type(ms) is int and ms > 0 for ms in replies))
                self.assertEqual(replies, sorted(replies))
                self.assertLess(accepted[-1], rejected[0])
                # One control write before the cut and another after recovery.
                self.assertEqual(trial["payloads_both"], len(accepted) + 2)
                for key in ("replica_readonly", "no_replay", "unchanged_processes", "clean"):
                    self.assertIs(trial[key], True)
            counts = ", ".join(str(len(t["accepted_ms"])) for t in trials)
            times = ", ".join(str(t["refused_ms"][0]) for t in trials)
            row = "| {} | {} | {} |".format(limit, counts, times)
            for section in guide.split("\n## 한국어\n"):
                self.assertEqual(section.splitlines().count(row), 1)
                self.assertIn(str(total), section)
        self.assertEqual(guide.count("\n## 한국어\n"), 1)


if __name__ == "__main__":
    unittest.main()
