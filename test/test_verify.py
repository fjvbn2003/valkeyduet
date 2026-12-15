"""Offline checks for point-in-time identity and key coverage."""
import argparse
import json
import runpy
import unittest
from pathlib import Path
from unittest import mock


tool = runpy.run_path(str(Path(__file__).resolve().parents[1] / "bin" / "valkeyduet"))
compare = tool["compare"]
digests = tool["digests"]
cmd = tool["cmd_verify"]
VkError = tool["VkError"]


def facts(node):
    return dict(run_id=node, role="primary" if node == "a" else "replica", replid="pair",
                version="9.2.2", keys=1, dbs=[0], key_counts={0: 1}, loading=False, syncing=False)


class Coverage(unittest.TestCase):
    def setUp(self):
        self.a, self.b = facts("a"), facts("b")
        self.args = argparse.Namespace(ignore_ttl=False, min_keys=0, summary=False, wait=0, json=True, limit=5)
        self.items = {(0, b"invoice-42"): ("string", "a" * 40)}
        self.answers = self.items, self.items
        self.printed = []

        def query(fn, *_):
            if fn is tool["facts"]:
                return self.a, self.b
            self.assertIs(fn, digests)
            return self.answers

        patch = mock.patch.dict(compare.__globals__, both=query, say=self.printed.append)
        patch.start()
        self.addCleanup(patch.stop)

    def test_same_process_and_incomplete_startup_are_not_comparable(self):
        for field, value in (("run_id", "a"), ("syncing", True), ("loading", True)):
            self.b = facts("b")
            self.b[field] = value
            with self.subTest(field=field), self.assertRaises(VkError):
                compare(self.args)

    def test_minimum_keys_can_reject_two_empty_keyspaces(self):
        self.answers = {}, {}
        for site in self.a, self.b:
            site.update(keys=0, dbs=[], key_counts={})
        self.assertEqual(cmd(self.args), 0)
        self.args.min_keys = 1
        self.assertEqual(cmd(self.args), 2)
        result = json.loads(self.printed[-1])
        self.assertIs(result["identical"], False)
        self.assertEqual(result["error"], "below_min_keys")

    def test_distinct_primaries_still_allow_loss_preview(self):
        self.b.update(role="primary", replid="new")
        self.args.min_keys = 12
        self.answers = {}, self.items
        self.assertEqual(cmd(self.args), 1)
        self.assertEqual(json.loads(self.printed[-1])["only_peer"], ["invoice-42"])

    def test_summary_never_displays_key_names(self):
        self.answers = self.items, {(0, b"customer"): ("hash", "b" * 40)}
        self.args.summary = True
        for self.args.json in (True, False):
            self.printed.clear()
            self.assertEqual(cmd(self.args), 1)
            self.assertNotIn("invoice", str(self.printed))
            self.assertNotIn("customer", str(self.printed))
            if self.args.json:
                result = json.loads(self.printed[-1])
                self.assertEqual(result["counts"], {"only_here": 1, "only_peer": 1, "differ": 0})

    def test_comparison_errors_in_json_do_not_expose_response_details(self):
        with mock.patch.dict(cmd.__globals__, compare=mock.Mock(side_effect=VkError("local", "private"))):
            self.assertEqual(cmd(self.args), 2)
            result = json.loads(self.printed[-1])
            self.assertEqual(result, {"identical": False, "error": "cannot_compare"})

    def run_scan(self, pages, last=None, select="OK"):
        session = mock.Mock()
        session.q.side_effect = [select] + pages
        info = mock.Mock(side_effect=[self.a, self.a if last is None else last])
        with mock.patch.dict(digests.__globals__, Session=mock.Mock(return_value=session), session_facts=info):
            try:
                return digests(self.args, "local", [0], True, {"local": self.a})
            finally:
                session.close.assert_called_once()

    def test_missing_ambiguous_or_truncated_keyspace_is_not_an_empty_database(self):
        base = "role:master\nrun_id:a\nmaster_replid:b\nmaster_repl_offset:0\nloading:0\n"
        block = "# Keyspace\ndb3:keys=1,expires=0,avg_ttl=0\n"
        for partial in ("", "db3:keys=1,expires=0\n", block + block, block + "db3:keys=2,expires=1",
                        "# Keyspace\ndb1:expires=1", "# Keyspace\ndb0:keys=-1,expires=1",
                        "# Keyspace\ndb", "# Keyspace\ndb01:keys=1,expires=0", "role:slave\n" + block,
                        "run_id:b\n" + block, block + "db4:keys=1,expires=2"):
            with self.subTest(partial=partial), self.assertRaises(VkError):
                tool["parse_facts"]("peer", base + partial)
        self.assertEqual(tool["parse_facts"]("peer", base + "# Keyspace\r\n")["key_counts"], {})
        joined = block + "db5:keys=2,expires=1,avg_ttl=0,keys_with_volatile_items=0\r\n"
        self.assertEqual(tool["parse_facts"]("peer", base + joined)["key_counts"], {3: 1, 5: 2})

    def test_a_matching_grand_total_cannot_hide_an_incomplete_database(self):
        self.a.update(keys=3, dbs=[0, 2], key_counts={0: 2, 2: 1})
        one, two, three = (x + " string " + "a" * 40 for x in ("61", "62", "63"))
        for mismatch in (True, False):
            session = mock.Mock()
            session.q.side_effect = (["OK", ["0", one], "OK", ["0", two, three]] if mismatch else
                                     ["OK", ["0", one, two], "OK", ["0", three]])
            with mock.patch.dict(digests.__globals__, Session=mock.Mock(return_value=session),
                                 session_facts=mock.Mock(return_value=self.a)):
                if mismatch:
                    with self.assertRaises(VkError):
                        digests(self.args, "local", [0, 2], True, {"local": self.a})
                else:
                    self.assertEqual(len(digests(self.args, "local", [0, 2], True, {"local": self.a})), 3)
            session.close.assert_called_once()

    def test_matching_repeats_from_scan_are_allowed(self):
        entry = "00ff string " + "a" * 40
        self.assertEqual(self.run_scan([["10", entry], ["0", entry]]), {(0, b"\x00\xff"): ("string", "a" * 40)})

    def test_changed_process_or_keyspace_during_scan_cannot_pass(self):
        entry = "6100 string " + "a" * 40
        for field, value in (("run_id", "new"), ("role", "replica"), ("replid", "new"),
                             ("dbs", [0, 3]), ("keys", 2), ("loading", True)):
            with self.subTest(field=field), self.assertRaises(VkError):
                self.run_scan([["0", entry]], last=dict(self.a, **{field: value}))

    def test_invalid_or_inconsistent_pages_never_certify_an_empty_scan(self):
        entry = "61 string " + "a" * 40
        for pages in ([[]], [["-1"]], [["0"]], [["1"], ["1"]], [["0", "zz string wrong"]],
                      [["0", entry, "61 string " + "b" * 40]], [["0", "bad reply"]], [None]):
            with self.subTest(pages=pages), self.assertRaises(VkError):
                self.run_scan(pages)
        with self.assertRaises(VkError):
            self.run_scan([["0", entry]], select=None)


if __name__ == "__main__":
    unittest.main()
