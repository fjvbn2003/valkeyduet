"""Recovery must require a fresh, state-bound decision by the operator."""

import argparse
import contextlib
import io
import os
import re
import runpy
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

CLI = Path(__file__).resolve().parents[1] / "bin" / "valkeyduet"
tool = runpy.run_path(str(CLI))


class PromotionConfirmation(unittest.TestCase):
    def setUp(self):
        home = tempfile.TemporaryDirectory()
        self.addCleanup(home.cleanup)
        self.root = Path(home.name)
        env = mock.patch.dict(os.environ, HOME=home.name)
        env.start()
        self.addCleanup(env.stop)
        self.view = {"name": "node-b", "peer": "node-a", "position": 42, "mode": "standard"}
        self.request = dict(
            name="node-b", plan=True, confirm=None, peer_fenced=None, accept_data_loss=False
        )

    def gate(self, args, state=None, now=10_000):
        gate = tool["promotion_gate"]
        with mock.patch.dict(gate.__globals__, promotion_time=lambda: (now, now)):
            return gate(argparse.Namespace(**args), self.view if state is None else state)

    def plan(self, **changes):
        with contextlib.redirect_stdout(io.StringIO()) as out:
            self.assertFalse(self.gate(dict(self.request, **changes)))
        match = re.search(r"^Confirmation code: ([0-9a-f]{24})$", out.getvalue(), re.M)
        self.assertIsNotNone(match)
        return dict(
            self.request, plan=False, peer_fenced="INC-37", accept_data_loss=True, confirm=match[1]
        )

    def refuse(self, *args, **kw):
        with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit) as exc:
            self.gate(*args, **kw)
        self.assertEqual(exc.exception.code, 1)

    def test_cli_removes_the_live_peer_override(self):
        result = subprocess.run(
            [sys.executable, str(CLI), "promote", "--help"], capture_output=True, text=True, check=True
        )
        self.assertNotIn("--force", result.stdout)
        for flag in ("--plan", "--confirm", "--peer-fenced", "--accept-data-loss"):
            self.assertIn(flag, result.stdout)

    def test_manual_examples_keep_planning_and_confirmation_separate(self):
        # Inspect examples as text. Never run contributor-supplied commands.
        root = CLI.parents[1]
        for path in ("README.md", "README.ko.md", "docs/recovery.md",
                     "docs/recovery.ko.md", "examples/README.md"):
            with self.subTest(path=path):
                text = (root / path).read_text(encoding="utf-8")
                blocks = re.findall(r"^```sh\n(.*?)^```$", text, re.MULTILINE | re.DOTALL)
                approvals = [b for b in blocks if ' --confirm "$CODE"' in b]
                self.assertTrue(approvals)
                for block in approvals:
                    self.assertNotIn("--plan", block)
                    self.assertIn("test -t 0", block)
                    self.assertIn("IFS= read -r CODE || exit 1", block)
                    self.assertIn("IFS= read -r RECORD || exit 1", block)
                    self.assertIn('--peer-fenced "$RECORD" --accept-data-loss', block)

    def test_no_plan_is_never_confirmation(self):
        self.refuse(dict(self.request, plan=False, accept_data_loss=True))
        self.refuse(
            dict(self.request, plan=False, accept_data_loss=True, peer_fenced="INC-37", confirm="0" * 24)
        )
        for change in (dict(accept_data_loss=True), dict(peer_fenced="INC-37"), dict(confirm="a" * 24)):
            self.refuse(dict(self.request, **change))
        self.assertFalse(list(self.root.rglob("*.json")))

    def test_confirm_requires_a_separate_fencing_record_and_loss_acceptance(self):
        apply = self.plan()
        self.refuse(dict(apply, accept_data_loss=False))
        for value in (None, "", "yes", "true", "INC 37", "INC-37\n", "a" * 129):
            self.refuse(dict(apply, peer_fenced=value))
        for value in (None, "", "bad", "한글", apply["confirm"][:-1]):
            self.refuse(dict(apply, confirm=value))
        self.assertTrue(self.gate(apply))

    def test_consumed_exactly_once(self):
        apply = self.plan()
        self.assertTrue(self.gate(apply))
        self.assertEqual(list(self.root.rglob("*.json")), [])
        self.refuse(apply)

    def test_second_preview_supersedes_the_first(self):
        first, second = self.plan(), self.plan()
        self.assertNotEqual(first["confirm"], second["confirm"])
        self.refuse(first)
        self.assertTrue(self.gate(second))

    def test_rejects_changed_peer_position_mode_name_and_wrong_target(self):
        for key in self.view:
            self.refuse(self.plan(), state=dict(self.view, **{key: "changed"}))
        self.refuse(dict(self.plan(), name="node-a"))

    def test_expires_after_five_minutes_or_a_clock_rollback(self):
        for now in (9_999, 10_300, 10_301):
            self.refuse(self.plan(), now=now)
        self.assertTrue(self.gate(self.plan(), now=10_299))

    def test_confirmation_compares_the_system_clock_across_separate_processes(self):
        clock = tool["promotion_time"].__globals__["time"]
        # Older Python on macOS counts monotonic() from process start.
        with mock.patch.object(clock, "monotonic", return_value=0.1):
            with mock.patch.object(clock, "clock_gettime_ns", return_value=9_123_999_000_000, create=True) as read:
                self.assertEqual(tool["promotion_time"]()[1], 9123)
                read.assert_called_once_with(clock.CLOCK_MONOTONIC)

    def test_legacy_clock_still_reads_absolute_monotonic_seconds(self):
        sample = tool["promotion_time"]
        old = argparse.Namespace(
            CLOCK_MONOTONIC=7,
            time=lambda: 42.6,
            clock_gettime=mock.Mock(return_value=9_123.75),
            monotonic=mock.Mock(side_effect=AssertionError("process-relative clock")),
        )
        with mock.patch.dict(sample.__globals__, time=old):
            self.assertEqual(sample(), (42, 9123))
        old.clock_gettime.assert_called_once_with(7)
        old.monotonic.assert_not_called()

    def test_clock_failure_refuses_before_publishing_or_consuming_a_confirmation(self):
        gate = tool["promotion_gate"]
        broken = [
            argparse.Namespace(time=lambda: 42),
            argparse.Namespace(CLOCK_MONOTONIC=1, time=lambda: 0, clock_gettime_ns=lambda c: 9),
            argparse.Namespace(CLOCK_MONOTONIC=1, time=lambda: 42, clock_gettime_ns=lambda c: -1),
            argparse.Namespace(CLOCK_MONOTONIC=1, time=lambda: 42),
            argparse.Namespace(CLOCK_MONOTONIC=1, time=lambda: 42,
                               clock_gettime=mock.Mock(return_value=float("inf"))),
            argparse.Namespace(CLOCK_MONOTONIC=1, time=lambda: 42,
                               clock_gettime_ns=mock.Mock(side_effect=OSError("clock failed")),
                               clock_gettime=mock.Mock(side_effect=AssertionError("unexpected fallback"))),
        ]
        apply = self.plan()
        (path,) = self.root.rglob("*.json")
        original = path.read_bytes()
        for clock in broken:
            for request in (self.request, apply):
                with self.subTest(clock=clock, preview=request["plan"]):
                    err = io.StringIO()
                    with mock.patch.dict(gate.__globals__, time=clock), contextlib.redirect_stderr(err):
                        with self.assertRaises(SystemExit) as exc:
                            gate(argparse.Namespace(**request), self.view)
                    self.assertEqual(exc.exception.code, 1)
                    self.assertIn("clock", err.getvalue().lower())
                    self.assertEqual(path.read_bytes(), original)

    def test_either_clock_can_expire_a_plan(self):
        gate = tool["promotion_gate"]
        for clocks in ((10_000, 10_301), (10_301, 10_000), (10_000, 0)):
            args = argparse.Namespace(**self.plan())
            with mock.patch.dict(gate.__globals__, promotion_time=mock.Mock(return_value=clocks)):
                with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
                    gate(args, self.view)

    def test_private_file_and_no_cleartext_topology(self):
        self.plan()
        (path,) = self.root.rglob("*.json")
        self.assertEqual(path.stat().st_mode & 0o777, 0o600)
        self.assertEqual(path.parent.stat().st_mode & 0o777, 0o700)
        self.assertNotIn("node-a", path.read_text())
        self.assertNotIn("node-b", path.read_text())

    def test_unsafe_or_unreadable_record_never_grants_permission(self):
        for case in ("link", "hardlink", "group", "damaged", "fifo", "large", "directory"):
            with self.subTest(case=case):
                apply = self.plan()
                (path,) = self.root.rglob("*.json")
                other = self.root / ("other-" + case)
                if case == "link":
                    path.rename(other)
                    path.symlink_to(other)
                elif case == "hardlink":
                    os.link(path, other)
                elif case == "group":
                    path.chmod(0o640)
                elif case == "damaged":
                    path.write_text("[]")
                elif case == "large":
                    path.write_text(path.read_text() + " " * 8192)
                elif case == "directory":
                    path.parent.chmod(0o770)
                else:
                    path.unlink()
                    os.mkfifo(path)
                self.refuse(apply)
                if case == "link":
                    self.assertTrue(other.exists())
                path.parent.chmod(0o700)
                if os.path.lexists(path):
                    path.unlink()

    def test_failed_consumption_cannot_authorize_mutation(self):
        apply = self.plan()
        with mock.patch.object(os, "unlink", side_effect=PermissionError("busy")):
            self.refuse(apply)


class ValkeyPromotion(unittest.TestCase):
    def setUp(self):
        self.command = tool["cmd_promote"]
        self.me = dict(
            role="replica",
            run_id="a",
            replid="one",
            link="down",
            down_for=11,
            offset=12,
            loading=False,
            syncing=False,
            primary_host="old",
            primary_port=6379,
            replicas=[],
            require_replica=True,
            failover="no-failover",
        )
        self.other = dict(self.me, role="primary", run_id="b")
        self.args = argparse.Namespace(
            name="candidate",
            runtime="docker",
            force=False,
            solo=False,
            plan=False,
            confirm="1" * 24,
            accept_data_loss=True,
            peer_fenced="INC-42",
        )
        self.missing = (None, "Could not connect to Valkey at old:6379: Connection refused")
        self.probe = mock.Mock(return_value=self.missing)
        self.client = mock.MagicMock()
        self.session = mock.Mock(return_value=self.client)
        self.gate = mock.Mock(return_value=True)
        self.facts = mock.Mock(return_value=self.me)
        self.final = mock.Mock(return_value=self.me)
        self.ask = mock.Mock(side_effect=AssertionError("command used a separate connection"))
        patches = mock.patch.dict(
            self.command.__globals__,
            facts=self.facts,
            try_facts=self.probe,
            say=mock.Mock(),
            describe=str,
            promotion_gate=self.gate,
            duet_env=mock.Mock(return_value=dict(PEER_HOST="old", PEER_PORT="6379")),
            ask=self.ask,
            Session=self.session,
            session_facts=self.final,
            die=mock.Mock(side_effect=SystemExit(1)),
        )
        patches.start()
        self.addCleanup(patches.stop)

    def test_no_auto_restart_of_an_old_writer(self):
        for persistence in ("aof", "rdb", "none"):
            self.assertEqual(tool["restart_policy"](argparse.Namespace(persistence=persistence)), "no")

    def test_plan_never_changes_role(self):
        self.gate.return_value = False
        self.args.plan = True
        self.assertEqual(self.command(self.args), 0)
        self.gate.assert_called_once()
        self.session.assert_not_called()
        messages = [call.args[0] for call in self.command.__globals__["say"].call_args_list]
        self.assertIn("Run ID a. Replication ID one.", messages)

    def test_peer_returns_between_review_and_command(self):
        self.probe.side_effect = [self.missing, (self.other, None)]
        with self.assertRaises(SystemExit):
            self.command(self.args)
        self.gate.assert_called_once()
        self.client.q.assert_not_called()

    def test_live_peer_non_network_error_and_third_node_veto_recovery(self):
        for probe in ((self.me, None), (self.other, None), (None, "AUTH failed"), (None, "invalid INFO")):
            self.probe.return_value = probe
            with self.assertRaises(SystemExit):
                self.command(self.args)
        self.probe.return_value = self.missing
        for change in (
            dict(replicas=[{}]),
            dict(offset=-1),
            dict(failover="in-progress"),
            dict(link="up"),
            dict(loading=True),
            dict(syncing=True),
            dict(primary_host="unexpected"),
        ):
            self.facts.return_value = dict(self.me, **change)
            with self.assertRaises(SystemExit):
                self.command(self.args)
        self.gate.assert_not_called()
        self.session.assert_not_called()

    def test_final_check_uses_the_session_that_will_change_role(self):
        for change in (
            dict(link="up"),
            dict(role="primary"),
            dict(syncing=True),
            dict(run_id="restart"),
            dict(replid="new"),
            dict(offset=13),
            dict(primary_host="elsewhere"),
        ):
            self.final.return_value = dict(self.me, **change)
            with self.assertRaises(SystemExit):
                self.command(self.args)
            self.assertIs(self.final.call_args[0][0], self.client)
        self.client.q.assert_not_called()

    def test_persist_role_and_verify_result_before_reporting_success(self):
        self.client.q.side_effect = ["OK", "OK"]
        self.final.side_effect = [self.me, dict(self.me, role="primary")]
        self.assertEqual(self.command(self.args), 0)
        self.assertEqual(
            self.client.q.call_args_list,
            [mock.call("REPLICAOF", "NO", "ONE"), mock.call("CONFIG", "REWRITE")],
        )
        self.assertEqual(self.probe.call_count, 2)

    def test_rewrite_failure_does_not_lift_the_replica_requirement(self):
        self.args.solo = True
        self.client.q.side_effect = ["OK", tool["Err"]("ERR storage unavailable")]
        self.assertEqual(self.command(self.args), 1)
        self.assertEqual(self.client.q.call_count, 2)

    def test_already_primary_does_not_allow_blind_solo_writes(self):
        self.args.solo = True
        self.facts.return_value = self.other
        self.gate.return_value = False
        self.assertEqual(self.command(self.args), 0)
        self.gate.assert_called_once()
        self.client.q.assert_not_called()

    def test_solo_on_existing_primary_checks_peer_twice(self):
        self.args.solo = True
        self.facts.return_value = self.other
        self.final.return_value = self.other
        self.client.q.return_value = "OK"
        self.assertEqual(self.command(self.args), 0)
        self.client.q.assert_called_once_with("CONFIG", "SET", "min-replicas-to-write", "0")
        self.assertEqual(self.probe.call_count, 2)


if __name__ == "__main__":
    unittest.main()
