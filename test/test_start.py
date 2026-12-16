"""Run the generated startup scripts with private data and a controlled peer."""

import argparse
import contextlib
import io
import os
import runpy
import subprocess
import sys
import tempfile
import unittest
from unittest import mock
from pathlib import Path
from unittest import mock

CLI = Path(__file__).resolve().parents[1] / "bin" / "valkeyduet"
tool = runpy.run_path(str(CLI))
HEADER = "# valkeyduet: the role of this node. Valkey rewrites this file on switch, promote and rejoin."
PEER = """# Server
role:slave
master_host:node-a
master_port:6379
master_sync_in_progress:0
master_link_status:down
master_failover_state:no-failover
connected_slaves:0
loading:0
"""


class Startup(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.data = self.root / "data"
        self.conf = self.root / "conf"
        self.conf.mkdir()
        self.data.mkdir()
        self.file = self.data / "valkeyduet.conf"
        self.file.write_text(HEADER + "\n\n")
        self.manifest = self.data / "appendonlydir" / "appendonly.aof.manifest"
        self.manifest.parent.mkdir()
        self.manifest.write_text("file appendonly.aof.1.base.rdb seq 1 type b\n")
        (self.manifest.parent / "appendonly.aof.1.base.rdb").write_text("base")
        self.settings()
        (self.conf / "node.conf").write_text("port 6379\n")
        (self.conf / "cli.sh").write_text('printf "%s" "$REPLY"\nexit "$RESULT"\n')
        (self.conf / "secret").write_text("only-used-for-a-local-dry-run")
        timer = self.root / "timeout"
        timer.write_text('#!/bin/sh\nshift\nexec "$@"\n')
        timer.chmod(0o700)
        entry = self.root / "docker-entrypoint.sh"
        entry.write_text('#!/bin/sh\nprintf "%s\\n" "$@" > "$RECORD"\ncat >> "$RECORD"\n')
        entry.chmod(0o700)
        self.record = self.root / "started"
        check = self.root / "valkey-check-aof"
        check.write_text(
            '#!/bin/sh\n[ "$#" = 1 ] && [ -s "$1" ] && test ! -e "$(dirname "$1")"/bad-tail\n'
        )
        check.chmod(0o700)

    def settings(self, persistence="aof", announce=True):
        cfg = "PEER_HOST=node-b\nPEER_PORT=6379\nPERSISTENCE=" + persistence + "\n"
        if announce:
            cfg += "ANNOUNCE_HOST=node-a\nANNOUNCE_PORT=6379\n"
        (self.conf / "duet.env").write_text(cfg)

    def invoke(self, script, *args, peer=PEER, rc=0):
        text = tool[script].replace("/data", str(self.data)).replace("/etc/valkeyduet", str(self.conf))
        return subprocess.run(
            ["sh", "-c", text, "startup", *args],
            text=True,
            capture_output=True,
            timeout=5,
            env=dict(
                os.environ,
                PATH=str(self.root) + ":" + os.environ["PATH"],
                RECORD=str(self.record),
                REPLY=peer.replace("\n", "\r\n"),
                RESULT=str(rc),
            ),
        )

    def refused(self, *args, **kwargs):
        p = self.invoke("START_SH", *args, **kwargs)
        self.assertNotEqual(p.returncode, 0, p.stdout)
        self.assertIn("not starting", p.stderr)
        self.assertFalse(self.record.exists())

    def test_missing_or_damaged_segments_must_not_be_automatically_repaired(self):
        mark = self.manifest.parent / "bad-tail"
        mark.write_text("preserve")
        before = self.manifest.read_bytes()
        self.refused()
        self.assertEqual(self.manifest.read_bytes(), before)
        self.assertEqual(mark.read_text(), "preserve")

    def test_never_bootstrap_an_unmarked_primary_over_existing_storage(self):
        self.file.unlink()
        for kind in ("0", "1"):
            with self.subTest(kind=kind):
                result = self.invoke("INIT_SH", "", kind, "normal")
                self.assertNotEqual(result.returncode, 0)
                self.assertFalse(self.file.exists())

    def test_primary_requires_an_authenticated_replica_of_this_node(self):
        for key, value in (
            ("role:slave", "role:master"),
            ("master_host:node-a", "master_host:node-c"),
            ("master_port:6379", "master_port:6380"),
            ("connected_slaves:0", "connected_slaves:1"),
            ("master_sync_in_progress:0", "master_sync_in_progress:1"),
            ("master_link_status:down", "master_link_status:up"),
            ("master_failover_state:no-failover", "master_failover_state:in-progress"),
            ("loading:0", "loading:1"),
            ("loading:0", "loading:0\nloading:0"),
            ("master_host:node-a", ""),
        ):
            with self.subTest(key=key):
                self.refused(peer=PEER.replace(key, value))
        self.refused(peer="AUTH failed\n" + PEER)
        self.refused(peer=PEER, rc=1)
        self.refused(peer="", rc=1)
        self.settings(announce=False)
        self.refused()

    def test_matching_replica_allows_the_saved_primary_to_return(self):
        p = self.invoke("START_SH")
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertTrue(self.record.read_text().startswith("valkey-server\n"))

    def test_primary_cannot_come_back_with_missing_durable_storage(self):
        self.manifest.unlink()
        self.refused()
        for mode in ("rdb", "none"):
            self.settings(mode)
            self.refused()

    def test_rdb_cannot_rewind_a_replica(self):
        self.settings("rdb")
        (self.data / "dump.rdb").write_text("stand-in")
        checker = self.root / "valkey-check-rdb"
        checker.write_text("""#!/bin/sh
echo "[offset 136] AUX FIELD repl-id = '0123456789012345678901234567890123456789'"
echo "[offset 151] AUX FIELD repl-offset = '9007199254740992'"
echo "[offset 186] Checksum OK"
""")
        checker.chmod(0o700)
        peer = PEER + "master_replid:0123456789012345678901234567890123456789\nslave_repl_offset:"
        self.refused(peer=peer + "9007199254740993\n")
        self.refused(peer=peer.replace("1234", "123a") + "9007199254740992\n")
        self.refused(peer=PEER)
        p = self.invoke("START_SH", peer=peer + "9007199254740992\n")
        self.assertEqual(p.returncode, 0, p.stderr)
        self.record.unlink()
        checker.write_text(checker.read_text() + "exit 1\n")
        self.refused(peer=peer + "9007199254740992\n")

    def test_replica_restarts_when_primary_is_unavailable(self):
        for source in ('"node-b"', "node-b"):
            self.file.write_text(
                HEADER + "\n# Generated by CONFIG REWRITE\nreplicaof " + source + " 6379\n"
            )
            p = self.invoke("START_SH", peer="", rc=1)
            self.assertEqual(p.returncode, 0, p.stderr)
            self.assertIn("replicaof node-b 6379", self.file.read_text())

    def test_untrusted_role_file_does_not_turn_a_replica_into_a_primary(self):
        for content in (
            "",
            "\n",
            "port 6379\n",
            HEADER + "\nreplicaof nodex 6379\n",
            HEADER + "\nreplicaof node-b\n",
            HEADER + "\nreplicaof node-b 6379\n" * 2,
            HEADER + "\nslaveof node-b 6379\n",
        ):
            with self.subTest(content=content):
                self.file.write_text(content)
                self.refused()
                self.assertEqual(self.file.read_text(), content)
        other = self.root / "other"
        self.file.rename(other)
        self.file.symlink_to(other)
        self.refused()

    def test_first_start_permission_cannot_be_replayed(self):
        self.file.unlink()
        (self.manifest.parent / "appendonly.aof.1.base.rdb").unlink()
        self.manifest.unlink()
        self.manifest.parent.rmdir()
        self.assertEqual(self.invoke("INIT_SH", "", "0", "normal").returncode, 0)
        down = {"peer": "Could not connect to Valkey at node-b:6379: Connection refused\n", "rc": 1}
        p = self.invoke("START_SH", **down)
        self.assertEqual(p.returncode, 0, p.stderr)
        self.record.unlink()
        self.refused(**down)

    def test_new_primary_refuses_to_displace_a_live_peer(self):
        self.file.unlink()
        (self.manifest.parent / "appendonly.aof.1.base.rdb").unlink()
        self.manifest.unlink()
        self.manifest.parent.rmdir()
        self.assertEqual(self.invoke("INIT_SH", "", "0", "normal").returncode, 0)
        self.refused(peer=PEER.replace("role:slave", "role:master"))
        self.refused(peer=PEER)
        self.refused(peer="AUTH failed: invalid user\n", rc=1)

    def test_rejoin_requires_an_existing_copy_and_never_publishes_a_port(self):
        p = self.invoke("START_SH", "rejoin", peer=PEER.replace("role:slave", "role:master"))
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertTrue(self.record.read_text().endswith("\nbind 127.0.0.1\nprotected-mode yes\n"))
        self.assertIn("\n-\nport 6379", self.record.read_text())
        self.file.unlink()
        p = self.invoke("INIT_SH", "", "0", "rejoin")
        self.assertNotEqual(p.returncode, 0)
        self.assertFalse(self.file.exists())
        p = subprocess.run(
            [
                sys.executable,
                str(CLI),
                "up",
                "--role",
                "primary",
                "--announce",
                "node-a",
                "--peer",
                "node-b",
                "--secret-file",
                str(self.conf / "secret"),
                "--for-rejoin",
                "--publish",
                "6379:6379",
                "--dry-run",
            ],
            capture_output=True,
            text=True,
        )
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertNotIn("-p 6379", p.stdout)
        self.assertTrue(p.stdout.rstrip().endswith("start.sh rejoin"))

    def test_rejoin_mode_prevents_switch_and_promotion(self):
        role = {"role": "replica"}
        for cmd in ("cmd_switch", "cmd_promote"):
            fn = tool[cmd]
            with mock.patch.dict(
                fn.__globals__,
                duet_env=lambda _: {"REJOIN_ONLY": "1"},
                facts=lambda *args: role,
                try_facts=mock.Mock(side_effect=AssertionError),
                recovery_view=mock.Mock(side_effect=AssertionError),
            ):
                with self.assertRaises(SystemExit):
                    fn(argparse.Namespace())


class Reconfiguration(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        home = mock.patch.dict(os.environ, HOME=str(self.root))
        home.start()
        self.addCleanup(home.stop)
        self.cfg = self.root / "conf"
        self.cfg.mkdir(mode=0o700)
        self.secret = self.root / "secret"
        self.secret.write_text("local-secret-for-this-test-only\n")
        self.original = self.cfg / "node.conf"
        self.original.write_text("saved value\n")
        self.command = [
            "--name",
            "saved-node",
            "--conf",
            str(self.cfg),
            "--secret-file",
            str(self.secret),
            "--role",
            "primary",
            "--announce",
            "node-a",
            "--peer",
            "node-b",
            "--runtime",
            "podman",
        ]

    def refuse(self, cmd, *flags, listing=b"", rc=0):
        def runtime(argv, **kw):
            if argv[1:3] != ["container", "ls"]:
                raise AssertionError("unexpected side effect: " + argv[1])
            return subprocess.CompletedProcess(argv, rc, listing, b"")

        with (
            mock.patch.object(subprocess, "run", side_effect=runtime),
            mock.patch.object(sys, "argv", [str(CLI), cmd, *self.command, *flags]),
            contextlib.redirect_stderr(io.StringIO()),
            self.assertRaises(SystemExit),
        ):
            tool["main"]()
        self.assertEqual(self.original.read_text(), "saved value\n")
        self.assertFalse((self.cfg / "admin.pw").exists())

    def test_existing_name_or_runtime_error_preserves_current_credentials_and_configuration(self):
        for cmd in ("up", "quadlet"):
            with self.subTest(command=cmd):
                self.refuse(cmd, listing=b"other\nsaved-node\n")
                self.refuse(cmd, rc=1)
        # Both calls for the same node must use the same disposable lock.
        locks = self.root / ".cache" / "valkeyduet" / "locks"
        self.assertEqual(len(list(locks.glob("*"))), 1)

    def test_invalid_settings_cannot_overwrite_a_working_configuration(self):
        for flag, value in (
            ("--announce", "bad address"),
            ("--max-lag", "0"),
            ("--start-timeout", "-1"),
            ("--peer", "node-b\n"),
            ("--data", "name:wrong"),
            ("--backlog-size", "0mb"),
        ):
            with self.subTest(flag=flag):
                self.refuse("up", flag, value)
        path = self.root / "extra"
        for line in (
            "appendonly no",
            "aof-load-truncated yes",
            "dbfilename other",
            '"replicaof" node 6379',
        ):
            path.write_text(line + "\n")
            with self.subTest(line=line):
                self.refuse("up", "--extra-config", str(path))

    def test_symlink_to_another_config_or_admin_file_is_not_followed(self):
        here = self.root / "link"
        here.symlink_to(self.cfg)
        self.refuse("up", "--conf", str(here))
        pw = self.cfg / "admin.pw"
        pw.symlink_to(self.secret)
        with (
            mock.patch.object(
                subprocess, "run", return_value=subprocess.CompletedProcess([], 0, b"", b"")
            ),
            mock.patch.object(sys, "argv", [str(CLI), "up", *self.command]),
            contextlib.redirect_stderr(io.StringIO()),
            self.assertRaises(SystemExit),
        ):
            tool["main"]()
        self.assertTrue(pw.is_symlink())
        self.assertEqual(self.original.read_text(), "saved value\n")

    def test_failed_start_does_not_echo_arbitrary_runtime_logs(self):
        wait = tool["wait_ready"]
        args = argparse.Namespace(runtime="podman", name="test")
        output = io.StringIO()
        with (
            mock.patch.dict(
                wait.__globals__,
                facts=mock.Mock(side_effect=tool["VkError"]("local", "internal diagnostics")),
            ),
            mock.patch.object(
                subprocess,
                "run",
                side_effect=[
                    subprocess.CompletedProcess([], 0, b"exited", b""),
                    subprocess.CompletedProcess([], 0, b"primaryauth private-value", b""),
                ],
            ) as runner,
            contextlib.redirect_stderr(output),
            self.assertRaises(SystemExit),
        ):
            wait(args, 1)
        self.assertNotIn("private-value", output.getvalue())
        self.assertIn("logs", output.getvalue())
        self.assertEqual(runner.call_count, 1)


if __name__ == "__main__":
    unittest.main()
