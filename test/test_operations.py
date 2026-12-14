"""Offline regression tests. No runtime or cluster is needed."""
import argparse
import json
from pathlib import Path
import os
import runpy
import subprocess
import sys
import tempfile
import unittest
from unittest import mock


CLI = Path(__file__).resolve().parents[1] / "bin" / "valkeyduet"
tool = runpy.run_path(str(CLI))
write = tool["write_private"]


class PrivateFiles(unittest.TestCase):
    def test_replace_preserves_previous_reader_and_unrelated_files(self):
        # A reader that already opened the old file must see a complete old version.
        with tempfile.TemporaryDirectory() as d:
            file = Path(d, "secret")
            other = Path(d, "other")
            other.write_text("unrelated")
            for suffix in (".tmp", ".new"):
                Path(str(file) + suffix).symlink_to(other)
            file.write_text("old")
            with file.open() as reader:
                write(str(file), "new")
                self.assertEqual(reader.read(), "old")
            self.assertEqual(other.read_text(), "unrelated")
            self.assertEqual(file.read_text(), "new")
            self.assertEqual(file.stat().st_mode & 0o777, 0o600)

    def test_failed_write_keeps_last_good_file_and_removes_scratch(self):
        with tempfile.TemporaryDirectory() as d:
            file = Path(d, "state.json")
            file.write_text("last good")
            with self.assertRaises(UnicodeError):
                write(str(file), "invalid: \ud800")
            self.assertEqual(file.read_text(), "last good")
            self.assertEqual(list(Path(d).iterdir()), [file])

    def test_existing_symlink_does_not_redirect_a_private_write(self):
        with tempfile.TemporaryDirectory() as d:
            other = Path(d, "other")
            other.write_text("unrelated")
            dest = Path(d, "secret")
            dest.symlink_to(other)
            write(str(dest), "new")
            self.assertFalse(dest.is_symlink())
            self.assertEqual(other.read_text(), "unrelated")


class CheckOutput(unittest.TestCase):
    def probe(self, *options):
        with tempfile.TemporaryDirectory() as d:
            # No real runtime can be contacted. A broken config/runtime must be
            # representable to an alert rule without copying stderr to a label.
            cmd = [sys.executable, str(CLI), "check"] + ["--name", "test", "--runtime", "docker"] + list(options)
            return subprocess.run(cmd, env={"PATH": d}, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                  universal_newlines=True, timeout=10)

    def test_missing_dependency_is_reported_as_degraded(self):
        p = self.probe("--json")
        self.assertEqual(p.returncode, 1, p.stderr)
        result = json.loads(p.stdout)
        self.assertIs(result["healthy"], False)
        self.assertEqual(result["schema"], 1)
        self.assertEqual(result["tool"], "valkeyduet")
        self.assertTrue(result["reasons"])
        self.assertFalse(any(result["nodes"].values()))
        self.assertEqual(p.stderr, "")

    def test_failure_emits_scrapable_zero(self):
        p = self.probe("--prometheus")
        self.assertEqual(p.returncode, 1, p.stderr)
        self.assertIn('duet_healthy{tool="valkeyduet"} 0', p.stdout.splitlines())
        for family in ("duet_healthy", "duet_node_up", "duet_fault"):
            self.assertIn("# TYPE %s gauge" % family, p.stdout.splitlines())
            self.assertIn("# HELP %s " % family, p.stdout)
        self.assertEqual(p.stderr, "")

    def test_refuses_invalid_limits_and_ambiguous_formats(self):
        for options in (("--json", "--prometheus"), ("--max-lag-bytes", "-1"), ("--timeout", "0")):
            self.assertEqual(self.probe(*options).returncode, 2)


class OperatorLock(unittest.TestCase):
    def test_busy_node_refuses_mutations_but_still_reports_health(self):
        with tempfile.TemporaryDirectory() as home:
            env = {"HOME": home, "PATH": home}
            options = ["--name", "test"]  # no container runtime on PATH
            with mock.patch.dict(os.environ, env):
                with tool["operation_lock"]("test"):
                    p = subprocess.run([sys.executable, str(CLI), "down"] + options, env=env,
                                       stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=5)
                    self.assertEqual(p.returncode, 1, p.stderr)
                    self.assertIn(b"busy", p.stderr)
                    p = subprocess.run([sys.executable, str(CLI), "check", "--json"] + options, env=env,
                                       stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=5)
                    self.assertIs(json.loads(p.stdout)["healthy"], False)
                    with tool["operation_lock"]("another-node"):
                        pass
                with tool["operation_lock"]("test"):
                    pass


class TransitionSafety(unittest.TestCase):
    def setUp(self):
        self.command = tool["cmd_rejoin"]
        self.args = mock.Mock(yes=True, no_diff=True, force=False, accept_data_loss=True)
        self.primary = dict(role="primary", run_id="a", replid="one", replid2="old", second_offset=-1)
        self.peer = dict(self.primary, run_id="b", replid="two")
        self.replica = dict(role="replica", run_id="a", replid="one", link="down", down_for=11,
                            offset=12, loading=False, syncing=False)

    def test_truncated_info_is_not_treated_as_a_disconnected_replica(self):
        for text in ("", "role:slave\nrun_id:123", "role:master\n", "role:unknown\nrun_id:123"):
            with mock.patch.dict(self.command.__globals__, ask=mock.Mock(return_value=text)):
                with self.assertRaises(tool["VkError"]):
                    tool["facts"](self.args, "local")

    def test_rejoin_rechecks_the_roles_and_processes_after_snapshot(self):
        for local, peer in ((self.primary, dict(self.peer, role="replica")),
                            (dict(self.primary, run_id="restarted"), self.peer),
                            (self.primary, dict(self.peer, run_id="restarted"))):
            ask = mock.Mock()

            with mock.patch.dict(self.command.__globals__, ask=ask, say=mock.Mock(), describe=str,
                                 duet_env=mock.Mock(return_value={"PEER_HOST": "b", "PEER_PORT": 6379}),
                                 try_facts=mock.Mock(return_value=(self.peer, None)),
                                 facts=mock.Mock(side_effect=[self.primary, local, peer]),
                                 backup=mock.Mock(return_value=("snapshot", 100)), die=mock.Mock(side_effect=SystemExit(1))):
                with self.assertRaises(SystemExit):
                    self.command(self.args)
                ask.assert_not_called()

    def test_promote_aborts_if_replication_resumed_during_the_probe(self):
        ask = mock.Mock()
        with mock.patch.dict(self.command.__globals__, ask=ask, say=mock.Mock(), describe=str,
                             try_facts=mock.Mock(return_value=(None, "connection timed out")),
                             facts=mock.Mock(side_effect=[self.replica, dict(self.replica, link="up")]),
                             die=mock.Mock(side_effect=SystemExit(1))):
            with self.assertRaises(SystemExit):
                tool["cmd_promote"](self.args)
            ask.assert_not_called()

    def test_promote_refuses_an_incomplete_copy(self):
        for field in ("loading", "syncing"):
            ask = mock.Mock()
            with mock.patch.dict(self.command.__globals__, ask=ask, say=mock.Mock(), describe=str,
                                 try_facts=mock.Mock(return_value=(None, "unreachable")),
                                 facts=mock.Mock(return_value=dict(self.replica, **{field: True})),
                                 die=mock.Mock(side_effect=SystemExit(1))):
                with self.assertRaises(SystemExit):
                    tool["cmd_promote"](self.args)
                ask.assert_not_called()

    def test_rejoin_without_confirmation_never_changes_a_disconnected_replica(self):
        ask = mock.Mock(side_effect=AssertionError("attempted to mutate the replica"))
        with mock.patch.dict(self.command.__globals__, ask=ask, say=mock.Mock(), describe=str,
                             duet_env=mock.Mock(return_value={"PEER_HOST": "b", "PEER_PORT": 6379}),
                             try_facts=mock.Mock(return_value=(self.peer, None)),
                             facts=mock.Mock(side_effect=[self.replica, self.replica, self.peer])):
            self.args.yes = False
            self.assertEqual(self.command(self.args), 1)
        ask.assert_not_called()

    def test_rejoin_refuses_to_follow_the_local_process_by_an_alias(self):
        snapshot = mock.Mock(side_effect=AssertionError("must reject the alias before BGSAVE"))
        with mock.patch.dict(self.command.__globals__, say=mock.Mock(), describe=str,
                             duet_env=mock.Mock(return_value={"PEER_HOST": "b", "PEER_PORT": 6379}),
                             try_facts=mock.Mock(return_value=(self.primary, None)),
                             facts=mock.Mock(return_value=self.primary), backup=snapshot,
                             die=mock.Mock(side_effect=SystemExit(1))):
            with self.assertRaises(SystemExit):
                self.command(self.args)
        snapshot.assert_not_called()

    def test_malformed_info_cannot_be_used_for_a_role_change(self):
        base = "role:master\nrun_id:id\nmaster_replid:id\nloading:0\nmaster_repl_offset:3\n"
        for response in (base + "db0:unknown", base + "slave0:invalid", base + "slave0:port:oops",
                         base.replace("offset:3", "offset:invalid"), None):
            with mock.patch.dict(self.command.__globals__, ask=mock.Mock(return_value=response)):
                with self.assertRaises(tool["VkError"]):
                    tool["facts"](self.args, "local")

    def test_snapshot_in_the_same_second_and_unusable_backup(self):
        info = ("rdb_saves:%s\nrdb_last_save_time:123\nrdb_bgsave_in_progress:0\n"
                "rdb_last_bgsave_status:ok\n")
        self.args.wait = 0
        for code, output in ((0, b"1024"), (1, b"1024"), (0, b"0")):
            ask = mock.Mock(side_effect=[info % 15, "Background saving started", info % 16])
            with mock.patch.dict(self.command.__globals__, ask=ask, die=mock.Mock(side_effect=SystemExit(1))), \
                 mock.patch.object(subprocess, "run", return_value=subprocess.CompletedProcess([], code, output, b"")) as run:
                if code or output == b"0":
                    with self.assertRaises(SystemExit):
                        tool["backup"](self.args, {})
                else:
                    path, size = tool["backup"](self.args, {})
                    self.assertEqual(size, 1024)
                    self.assertIn("before-rejoin-", path)
                self.assertIn("valkey-check-rdb", " ".join(map(str, run.call_args[0][0])))

    def test_snapshot_must_have_finished_successfully(self):
        self.args.wait = 0
        before = "rdb_saves:15\nrdb_bgsave_in_progress:0\nrdb_last_bgsave_status:ok"
        for after in (before, before.replace("15", "16").replace("ok", "err"),
                      before.replace("15", "16").replace("progress:0", "progress:1")):
            ask = mock.Mock(side_effect=[before, "Background saving started", after])
            with mock.patch.dict(self.command.__globals__, ask=ask, die=mock.Mock(side_effect=SystemExit(1))), \
                 mock.patch.object(subprocess, "run") as run:
                with self.assertRaises(SystemExit):
                    tool["backup"](self.args, {})
                run.assert_not_called()


class PlannedSwitch(unittest.TestCase):
    def setUp(self):
        self.args = mock.Mock(timeout=2, wait=1)
        self.primary = dict(role="primary", run_id="a", replid="one", offset=42, loading=False, failover="no-failover",
                            replicas=[dict(host="b", port=6379, state="online")])
        self.replica = dict(role="replica", run_id="b", replid="one", link="up", offset=42,
                            loading=False, syncing=False, sync_partial_ok=0, sync_full=1)
        self.left = mock.Mock()
        self.right = mock.Mock()
        self.right.q.return_value = "PONG"
        self.say = mock.Mock()
        self.command = tool["cmd_switch"]

    def run_switch(self, **options):
        stubs = dict(duet_env=mock.Mock(return_value={"PEER_HOST": "b", "PEER_PORT": "6379"}),
                     try_facts=mock.Mock(side_effect=[(self.primary, None), (self.replica, None)]),
                     Session=mock.Mock(side_effect=[self.left, self.right]),
                     die=mock.Mock(side_effect=SystemExit(1)), say=self.say)
        stubs.update(options)
        with mock.patch.dict(self.command.__globals__, stubs):
            return self.command(self.args)

    def test_loss_of_contact_during_failover_never_claims_unchanged_roles(self):
        for replies in (["PONG"], ["PONG", "OK"]):
            self.left.reset_mock()
            self.right.reset_mock()
            self.say.reset_mock()
            self.left.q.side_effect = replies + [tool["VkError"]("local", "lost contact")]
            self.assertEqual(self.run_switch(), 1)
            output = str(self.say.call_args_list)
            self.assertNotIn("unchanged", output)
            self.assertIn("unknown", output)
            self.assertIn("check", output)
            self.left.close.assert_called_once()
            self.right.close.assert_called_once()

    def test_an_unexpected_process_after_handover_is_never_reported_as_success(self):
        self.left.q.side_effect = ["PONG", "OK", "role:slave", "OK", "master_link_status:up"]
        self.right.q.side_effect = ["PONG", "role:master", "OK"]
        other = dict(self.primary, run_id="different", sync_partial_ok=1, sync_full=1)
        self.assertEqual(self.run_switch(facts=mock.Mock(return_value=other)), 1)
        self.assertIn("check", str(self.say.call_args_list))

    def test_save_on_new_primary_is_attempted_even_if_old_primary_disconnects(self):
        self.left.q.side_effect = ["PONG", "OK", "role:slave", tool["VkError"]("local", "lost")]
        self.right.q.side_effect = ["PONG", "role:master", "OK"]
        self.assertEqual(self.run_switch(), 1)
        self.right.q.assert_called_with("CONFIG", "REWRITE")
        self.assertIn("check", str(self.say.call_args_list))

    def test_timeout_does_not_imply_a_rollback(self):
        self.left.q.side_effect = ["PONG", "OK"]
        self.assertEqual(self.run_switch(wait_for=mock.Mock(return_value=(None, 13))), 1)
        self.assertIn("unknown", str(self.say.call_args_list))
        self.left.close.assert_called_once()
        self.right.close.assert_called_once()

    def test_switch_refuses_an_incomplete_replica_or_another_failover(self):
        for record, key, value in ((self.replica, "loading", True), (self.replica, "syncing", True),
                                   (self.primary, "failover", "waiting-for-sync"),
                                   (self.replica, "run_id", "a")):
            self.left.q.return_value = "PONG"
            with mock.patch.dict(record, {key: value}), self.assertRaises(SystemExit):
                self.run_switch()
            self.left.q.assert_not_called()

    def test_invalid_switch_deadline_is_refused_before_connecting(self):
        for args in (["--timeout", "nan"], ["--timeout", "0.0001"], ["--timeout", "-1"],
                     ["--wait", "inf"], ["--wait", "-2"]):
            p = subprocess.run([sys.executable, str(CLI), "switch"] + args, env={"PATH": ""},
                               stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=5)
            self.assertEqual(p.returncode, 2, p.stderr)
            self.assertIn(args[0].encode(), p.stderr)


class Shutdown(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.args = argparse.Namespace(runtime="docker", name="sample", conf=directory.name, data="sample-data")
        Path(directory.name, "state.json").write_text(json.dumps(
            dict(name="sample", runtime="docker", data="sample-data", initialised=True)))
        self.changes = []
        self.running = True
        self.missing = False
        self.failure = ""
        self.removed = set()
        self.respawn = False

    def runtime(self, cmd, **opts):
        action = cmd[1]
        rc, data = 0, b""
        if self.failure == "runtime":
            return subprocess.CompletedProcess(cmd, 1, b"", b"unavailable")
        if action == "container" and cmd[2] == "ls":
            return subprocess.CompletedProcess(cmd, 0, b"", b"")
        if action == "container" and cmd[2] == "inspect":
            name = cmd[-1]
            names = {'sample': ['/etc/valkeyduet', '/data']}
            ids = {n: ("%064x" % (i + 1)) for i, n in enumerate(names)}
            name = next((n for n, cid in ids.items() if name == cid), name)
            if self.missing or name in self.removed:
                return subprocess.CompletedProcess(cmd, 1, b"", b"missing")
            mounts = [] if self.failure == "other" else [dict(Destination=p) for p in names[name]]
            policy = "always" if self.respawn else "no"
            data = json.dumps([dict(Id=ids[name], Name="/" + name, Mounts=mounts,
                                   HostConfig=dict(RestartPolicy=dict(Name=policy)),
                                   State=dict(Status="running" if self.running else "exited"))]).encode()
        else:
            self.changes.append(cmd[1:])
            rc = int(action == self.failure)
            if action == "stop" and not rc and self.failure != "still running":
                self.running = False
                self.respawn = False
            if action == "rm" and self.respawn:
                self.running = True
                rc = 1
            if action == "rm" and not rc:
                self.removed.add(cmd[-1])
        return subprocess.CompletedProcess(cmd, rc, data, b"error")

    def down(self):
        with mock.patch.object(subprocess, "run", side_effect=self.runtime), \
             mock.patch("shutil.which", return_value="docker"), mock.patch("builtins.print"):
            return tool["cmd_down"](self.args)

    def test_runtime_or_stop_failure_never_reports_success_or_forces_removal(self):
        for failure in ("runtime", "other", "stop", "still running", "rm"):
            with self.subTest(failure=failure):
                self.failure, self.running, self.changes = failure, True, []
                with self.assertRaises(SystemExit) as e:
                    self.down()
                self.assertEqual(e.exception.code, 1)
                if failure in ("runtime", "other"):
                    self.assertEqual(self.changes, [])
                if failure != "rm":
                    self.assertFalse(any(cmd[0] == "rm" for cmd in self.changes))
                for cmd in self.changes:
                    self.assertNotIn("-f", cmd)

    def test_only_a_confirmed_stopped_container_is_removed_by_id(self):
        self.assertEqual(self.down(), 0)
        self.assertTrue(any(cmd[0] == "rm" for cmd in self.changes))
        for cmd in self.changes:
            self.assertRegex(cmd[-1], "^[0-9a-f]{64}$")
            self.assertNotIn("-f", cmd)

    def test_exited_between_restarts_needs_an_explicit_stop_by_id(self):
        # Under Podman an exited container can return to running before rm.
        self.args.runtime = "podman"
        self.running = False
        self.respawn = True
        self.assertEqual(self.down(), 0)
        self.assertEqual([cmd[0] for cmd in self.changes], ["stop", "rm"])
        self.assertEqual(self.changes[0][-1], self.changes[1][-1])
        self.assertNotIn("-f", self.changes[1])

    def test_failed_stop_between_restarts_does_not_remove_anything(self):
        self.args.runtime = "podman"
        self.running = False
        self.respawn = True
        self.failure = "stop"
        with self.assertRaises(SystemExit):
            self.down()
        self.assertEqual([cmd[0] for cmd in self.changes], ["stop"])

    def test_an_already_absent_container_does_not_require_a_stop(self):
        self.missing = True
        self.assertEqual(self.down(), 0)
        self.assertEqual(self.changes, [])

    def test_rejects_path_components_in_node_names_before_opening_state(self):
        with tempfile.TemporaryDirectory() as home:
            cmd = [sys.executable, str(CLI), "down", "--name", "../elsewhere", "--runtime", "docker"]
            p = subprocess.run(cmd, env={"PATH": "", "HOME": home}, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
            self.assertEqual(p.returncode, 2)
            self.assertIn(b"--name", p.stderr)



class UnitSettings(unittest.TestCase):
    def test_multiline_quadlet_values_are_refused_before_opening_the_config_directory(self):
        with tempfile.TemporaryDirectory() as home:
            cmd = [sys.executable, "-B", str(CLI), "quadlet", "--out", "unit\nvalue"] + ['--role', 'primary', '--peer', 'two']
            p = subprocess.run(cmd, env={"HOME": home, "PATH": ""}, cwd=home, timeout=5,
                               stdout=subprocess.PIPE, stderr=subprocess.PIPE)
            self.assertEqual(p.returncode, 2)
            self.assertIn(b"line", p.stderr)
            self.assertFalse(list(Path(home).iterdir()))


if __name__ == "__main__":
    unittest.main()
