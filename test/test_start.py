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

    def test_under_a_witness_every_start_is_passive(self):
        with (self.conf / "duet.env").open("a") as f:
            f.write("WITNESS=1\n")
        (self.conf / "node.conf").write_text("port 6379\nmin-replicas-to-write 1\n")
        for saved, role in ((HEADER + "\n\n", ""), ("# valkeyduet: first primary\n\n", ""),
                            (HEADER + "\nreplicaof node-b 6379\n", "replicaof node-b 6379")):
            with self.subTest(saved=saved):
                self.file.write_text(saved)
                # A peer that would allow a normal start changes nothing, and neither does one that is gone.
                for reply in (dict(peer=PEER), dict(peer="", rc=1)):
                    p = self.invoke("START_SH", **reply)
                    self.assertEqual(p.returncode, 0, p.stderr)
                    lines = self.record.read_text().splitlines()
                    self.assertEqual(lines[-1], "replicaof 127.0.0.1 1")
                    self.assertIn("min-replicas-to-write 1", lines)
                # The agent still learns which role was saved.
                self.assertEqual(self.file.read_text().splitlines()[1], role)
        self.record.unlink()
        self.refused("rejoin")

    def test_under_a_witness_no_node_starts_empty_over_data_that_valkey_ignores(self):
        with (self.conf / "duet.env").open("a") as f:
            f.write("WITNESS=1\n")
        primary, replica = HEADER + "\n\n", HEADER + "\nreplicaof node-b 6379\n"
        snapshot = self.data / "dump.rdb"
        mark = self.manifest.parent / "bad-tail"
        mark.write_text("preserve")                                 # a torn or damaged file, on either role
        for saved in (primary, replica):
            self.file.write_text(saved)
            self.refused()
        mark.unlink()
        self.manifest.unlink()                                      # segments without a manifest
        for saved in (primary, replica):
            self.file.write_text(saved)
            self.refused()
            self.assertEqual(self.invoke("INIT_SH", "", "0", "witness").stdout.strip(), "noaof")
        (self.manifest.parent / "appendonly.aof.1.base.rdb").unlink()
        self.manifest.parent.rmdir()
        snapshot.write_text("five keys")                            # a pair that ran with --persistence rdb
        for saved in (primary, replica):
            self.file.write_text(saved)
            self.refused()
            p = self.invoke("INIT_SH", "", "0", "witness")
            self.assertEqual((p.returncode, p.stdout.strip()), (3, "noaof"))
            self.assertEqual(self.invoke("INIT_SH", "", "0", "normal").stdout.strip(), "existing")
        self.assertEqual(snapshot.read_text(), "five keys")
        snapshot.unlink()
        self.file.write_text(primary)                               # a primary that lost everything
        self.refused()
        self.file.write_text(replica)                               # a new replica has nothing yet
        self.assertEqual(self.invoke("START_SH").returncode, 0)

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

    def test_the_only_remaining_primary_starts_alone_once(self):
        gone = "Could not connect to Valkey at node-b:6379: "
        mark = self.data / "valkeyduet.alone"
        self.refused("alone", peer=gone + "Connection refused\n", rc=1)          # no permission was given
        for reason in ("Connection refused", "Connection timed out", "No route to host", "Network is unreachable"):
            self.assertEqual(self.invoke("INIT_SH", "", "0", "alone").stdout.strip(), "existing")
            self.assertTrue(mark.exists())
            p = self.invoke("START_SH", "alone", peer=gone + reason + "\n", rc=1)
            self.assertEqual(p.returncode, 0, p.stderr)
            self.assertTrue(self.record.read_text().startswith("valkey-server\n"))
            self.record.unlink()
            # The runtime starts the same container again.
            self.refused("alone", peer=gone + reason + "\n", rc=1)
        # A peer that came back is checked as usual then.
        self.assertEqual(self.invoke("START_SH", "alone").returncode, 0)

    def test_alone_needs_an_unreachable_peer(self):
        gone = "Could not connect to Valkey at node-b:6379: "
        for reply in (dict(peer=PEER), dict(peer=PEER.replace("role:slave", "role:master")),
                      dict(peer="AUTH failed: WRONGPASS\n", rc=1), dict(peer="", rc=124), dict(peer="", rc=1),
                      dict(peer=gone + "Name or service not known\n", rc=1),
                      dict(peer=gone.replace("node-b", "node-c") + "Connection refused\n", rc=1)):
            with self.subTest(reply=reply):
                self.invoke("INIT_SH", "", "0", "alone")
                self.refused("alone", **reply)
                self.assertFalse((self.data / "valkeyduet.alone").exists())

    def test_alone_keeps_the_checks_of_storage_and_role(self):
        down = {"peer": "Could not connect to Valkey at node-b:6379: Connection refused\n", "rc": 1}
        bad = self.manifest.parent / "bad-tail"
        bad.write_text("preserve")
        self.invoke("INIT_SH", "", "0", "alone")
        self.refused("alone", **down)
        bad.unlink()
        self.settings("rdb")
        (self.data / "dump.rdb").write_text("stand-in")
        checker = self.root / "valkey-check-rdb"
        for code, works in ((1, False), (0, True)):
            checker.write_text("#!/bin/sh\nexit %d\n" % code)
            checker.chmod(0o700)
            self.invoke("INIT_SH", "", "0", "alone")
            self.assertEqual(self.invoke("START_SH", "alone", **down).returncode == 0, works)
        self.record.unlink()
        self.settings("none")
        self.invoke("INIT_SH", "", "0", "alone")
        self.refused("alone", **down)
        self.settings()
        for saved in (HEADER + "\nreplicaof node-b 6379\n", "# valkeyduet: first primary\n\n"):
            self.file.write_text(saved)
            self.invoke("INIT_SH", "", "0", "alone")
            self.refused("alone", **down)

    def test_a_permission_that_was_not_used_ends_with_the_next_start(self):
        down = {"peer": "Could not connect to Valkey at node-b:6379: Connection refused\n", "rc": 1}
        mark = self.data / "valkeyduet.alone"
        self.invoke("INIT_SH", "", "0", "alone")
        self.refused(**down)                                    # a unit or another container
        self.assertFalse(mark.exists())
        self.invoke("INIT_SH", "", "0", "alone")
        self.invoke("INIT_SH", "", "0", "normal")               # an `up` without --alone
        self.assertFalse(mark.exists())
        self.file.unlink()
        self.assertEqual(self.invoke("INIT_SH", "", "0", "alone").returncode, 3)
        self.assertFalse(mark.exists() or self.file.exists())

    def test_alone_is_an_explicit_decision_of_the_operator(self):
        def up(*more):
            return subprocess.run([sys.executable, str(CLI), "up", "--announce", "node-a", "--peer", "node-b",
                                   "--secret-file", str(self.conf / "secret"), "--dry-run", *more],
                                  capture_output=True, text=True)
        fence = ("--peer-fenced", "INC-1", "--accept-data-loss")
        p = up("--role", "primary", "--alone", *fence)
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertTrue(p.stdout.rstrip().endswith("start.sh alone"))
        for wrong in (("--role", "primary", "--alone"), ("--role", "primary", "--alone", "--accept-data-loss"),
                      ("--role", "primary", "--alone", "--peer-fenced", "yes", "--accept-data-loss"),
                      ("--role", "replica", "--alone") + fence, ("--role", "primary") + fence,
                      ("--role", "primary", "--alone", "--for-rejoin") + fence,
                      ("--role", "primary", "--alone", "--witness") + fence):
            with self.subTest(options=wrong):
                p = up(*wrong)
                self.assertEqual((p.returncode, p.stdout), (1, ""), p.stderr)

    def test_a_failed_up_alone_leaves_no_permission(self):
        """The runtime is a stand-in. It runs the real init.sh and fails to start the node."""
        init = self.root / "init.sh"
        init.write_text(tool["INIT_SH"].replace("/data", str(self.data)))
        runtime = self.root / "docker"
        runtime.write_text("""#!/bin/sh
echo "$*" >> "%(root)s/calls"
case "$*" in
  "container inspect"*) [ -e "%(root)s/exists" ]; exit ;;
  *init.sh*) for last; do :; done; exec sh "%(root)s/init.sh" "" 0 "$last" ;;
  *start.sh*) [ ! -e "%(data)s/valkeyduet.alone" ] || touch "%(root)s/permitted"; echo "port is taken" >&2; exit 125 ;;
esac
""" % dict(root=self.root, data=self.data))
        runtime.chmod(0o700)

        def up():
            return subprocess.run([sys.executable, str(CLI), "up", "--role", "primary", "--announce", "node-a",
                                   "--peer", "node-b", "--conf", str(self.root / "node"), "--data", str(self.data),
                                   "--secret-file", str(self.conf / "secret"), "--runtime", "docker", "--alone",
                                   "--peer-fenced", "INC-1", "--accept-data-loss"], capture_output=True, text=True,
                                  env=dict(os.environ, PATH=str(self.root) + ":" + os.environ["PATH"]))
        p = up()
        self.assertEqual(p.returncode, 1, p.stderr)
        self.assertIn("port is taken", p.stderr)
        self.assertTrue((self.root / "permitted").exists())
        self.assertFalse((self.data / "valkeyduet.alone").exists())
        # A container that is still there keeps its data untouched.
        (self.root / "exists").touch()
        (self.root / "calls").unlink()
        p = up()
        self.assertEqual(p.returncode, 1, p.stderr)
        self.assertIn("valkeyduet down", p.stderr)
        self.assertNotIn("init.sh", (self.root / "calls").read_text())
        self.assertFalse((self.data / "valkeyduet.alone").exists())

    def restore(self, content, peer="Could not connect to Valkey at node-b:6379: Connection refused\n", rc=1,
                size=None, loaded=5, expired=2, sync="exit 0"):
        """Run restore.sh. Valkey is a stand-in that loads whatever does not say otherwise."""
        def program(name, text):
            path = self.root / name
            path.write_text("#!/bin/sh\n" + text.replace("ROOT", str(self.root)))
            path.chmod(0o700)
        program("valkey-check-rdb", """grep -q '^VALKEY' "$1" && exit 0
echo '--- RDB ERROR DETECTED ---'; echo '[offset 9] Unexpected EOF reading RDB file'
echo "[additional info] Reading key 'private'"; exit 1
""")
        program("docker-entrypoint.sh", """cat > ROOT/server.conf
if grep -q '^VALKEY999' ROOT/data/valkeyduet-restore/dump.rdb; then
  echo "1:M 1 Jan 2026 00:00:00.000 # Can't handle RDB format version 999"; exit 1
fi
touch ROOT/serving
while [ ! -e ROOT/stop ]; do sleep 0.05; done
rm ROOT/serving ROOT/stop
""")
        program("sync", sync)
        program("valkey-cli", """[ -e ROOT/serving ] || exit 1
case "$*" in
  *"--raw INFO") cat ROOT/info ;;
  *"CONFIG SET appendonly yes")
    mkdir ROOT/data/valkeyduet-restore/appendonlydir
    echo 'file appendonly.aof.1.base.rdb seq 1 type b' > ROOT/data/valkeyduet-restore/appendonlydir/appendonly.aof.manifest
    echo OK ;;
  *"SHUTDOWN NOSAVE") touch ROOT/stop ;;
esac
""")
        (self.conf / "admin.pw").write_text("only-used-for-a-local-dry-run")
        (self.root / "info").write_text("loading:0\r\nrdb_last_load_keys_loaded:%d\r\nrdb_last_load_keys_expired:%d\r\n"
                                        "aof_rewrite_in_progress:0\r\naof_rewrite_scheduled:0\r\n"
                                        "aof_last_bgrewrite_status:ok\r\nexpired_keys:1\r\n"
                                        "db0:keys=4,expires=1,avg_ttl=9,keys_with_volatile_items=3\r\n"
                                        "db7:keys=1,expires=0,avg_ttl=0,keys_with_volatile_items=1\r\n"
                                        % (loaded, expired))
        text = tool["RESTORE_SH"].replace("/tmp/", str(self.root) + "/").replace("/data", str(self.data))
        return subprocess.run(["sh", "-c", text.replace("/etc/valkeyduet", str(self.conf)), "restore",
                               str(len(content) if size is None else size)], input=content, text=True,
                              stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=20,
                              env=dict(os.environ, PATH=str(self.root) + ":" + os.environ["PATH"], REPLY=peer,
                                       RESULT=str(rc)))

    def empty_data(self):
        self.file.unlink()
        for path in self.manifest.parent.iterdir():
            path.unlink()
        self.manifest.parent.rmdir()

    def test_restore_puts_the_kind_of_file_in_place_that_valkey_reads(self):
        self.empty_data()
        gone = {"peer": "Could not connect to Valkey at node-b:6379: Connection refused\n", "rc": 1}
        for mode, other, name in (("aof", "rdb", "appendonlydir"), ("rdb", "aof", "dump.rdb")):
            with self.subTest(persistence=mode):
                self.settings(mode)
                p = self.restore("VALKEY080 five keys")
                self.assertEqual((p.returncode, p.stderr), (0, ""))
                self.assertEqual(p.stdout, "restored 5 2 %d 4\n" % (mode == "aof"))
                self.assertEqual(sorted(f.name for f in self.data.iterdir()), [name, "valkeyduet.conf"])
                conf = (self.root / "server.conf").read_text().splitlines()
                self.assertLess(conf.index("port 6379"), conf.index("port 0"))      # the later line counts
                self.assertIn("appendonly no", conf)
                # It starts as a new primary. Another --persistence would make Valkey start empty.
                entry = self.root / "docker-entrypoint.sh"
                entry.write_text('#!/bin/sh\ntouch "$RECORD"\n')
                for wrong in (other, "none"):
                    self.settings(wrong)
                    self.refused(**gone)
                self.settings(mode)
                self.assertEqual(self.invoke("START_SH", **gone).returncode, 0)
                self.record.unlink()
                self.assertEqual(self.restore("VALKEY080 five keys").returncode, 3)     # now it is a node
                self.file.unlink()
                if mode == "aof":
                    self.manifest.unlink()
                    self.manifest.parent.rmdir()

    def test_a_restore_that_fails_leaves_the_directory_empty(self):
        self.empty_data()
        self.settings("aof")
        for says, content, more in (
                ("[offset 9] Unexpected EOF", "nonsense", {}),
                ("size of the file changed", "VALKEY080 five", {"size": 99}),
                ("RDB format version 999", "VALKEY999 five keys", {}),
                ("no key that is still valid, and 2 expired", "VALKEY080 five keys", {"loaded": 0}),
                ("the other node answers", "VALKEY080 five keys", {"peer": PEER, "rc": 0}),
                ("the other node answers", "VALKEY080 five keys", {"peer": "AUTH failed: WRONGPASS\n"}),
                ("the other node answers", "VALKEY080 five keys", {"peer": "", "rc": 124})):
            with self.subTest(says=says, more=more):
                p = self.restore(content, **more)
                self.assertEqual((p.returncode, p.stdout), (1, ""), p.stderr)
                self.assertIn(says, p.stderr)
                self.assertNotIn("private", p.stderr)
                self.assertEqual(list(self.data.iterdir()), [])

    def test_restore_keeps_other_files_and_takes_up_an_interrupted_run(self):
        self.empty_data()
        for name in ("dump.rdb", "appendonly.aof", ".hidden", "notes.txt"):
            (self.data / name).write_text("precious")
            p = self.restore("VALKEY080 five keys")
            self.assertEqual((p.returncode, p.stdout), (3, "notempty\n"))
            self.assertEqual((self.data / name).read_text(), "precious")
            (self.data / name).unlink()
        elsewhere = self.root / "elsewhere"
        elsewhere.mkdir()
        (elsewhere / "file").write_text("precious")
        (self.data / "valkeyduet-restore").symlink_to(elsewhere)
        self.assertEqual(self.restore("VALKEY080 five keys").returncode, 1)
        self.assertEqual((elsewhere / "file").read_text(), "precious")
        (self.data / "valkeyduet-restore").unlink()
        # A host that lost power leaves part of the copy. A node must not start empty on it.
        (self.data / "valkeyduet-restore").mkdir()
        (self.data / "valkeyduet-restore" / "dump.rdb").write_text("VALK")
        (self.data / "lost+found").mkdir()
        for role in ("", "replicaof node-b 6379"):
            p = self.invoke("INIT_SH", role, "0", "normal")
            self.assertEqual((p.returncode, p.stdout), (3, "hasdata\n"))
        p = self.restore("VALKEY080 five keys")
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertEqual(sorted(f.name for f in self.data.iterdir()), ["appendonlydir", "lost+found", "valkeyduet.conf"])

    def test_restore_can_be_repeated_after_a_kill_while_the_data_are_flushed(self):
        self.empty_data()
        for mode in ("aof", "rdb"):
            with self.subTest(persistence=mode):
                self.settings(mode)
                self.assertEqual(self.restore("VALKEY080 five keys", sync="kill -KILL $PPID").returncode, -9)
                self.assertEqual([f.name for f in self.data.iterdir()], ["valkeyduet-restore"])
                self.assertEqual(self.invoke("INIT_SH", "", "0", "normal").stdout, "hasdata\n")
                p = self.restore("VALKEY080 five keys")
                self.assertEqual((p.returncode, p.stderr), (0, ""))
                self.file.unlink()
                if mode == "aof":
                    self.manifest.unlink()
                    self.manifest.parent.rmdir()

    def test_restore_does_not_replace_a_node_that_started_in_the_meantime(self):
        self.empty_data()
        for mode, name in (("aof", "appendonlydir"), ("rdb", "dump.rdb")):
            with self.subTest(persistence=mode):
                self.settings(mode)
                p = self.restore("VALKEY080 five keys", sync="echo live | tee ROOT/data/valkeyduet.conf > ROOT/data/" + name)
                self.assertEqual((p.returncode, p.stdout), (1, ""))
                self.assertIn("in the meantime", p.stderr)
                self.assertEqual(sorted(f.name for f in self.data.iterdir()), [name, "valkeyduet.conf"])
                for path in list(self.data.iterdir()):
                    self.assertEqual(path.read_text(), "live\n")
                    path.unlink()

    def test_a_taken_address_is_not_reported_as_another_restore(self):
        args = argparse.Namespace(restore="dump.rdb", name="node", runtime="docker", network=[], image="i", data="d")

        def message(text):
            p = subprocess.CompletedProcess([], 125, b"", text.encode())
            with mock.patch.object(tool["subprocess"], "run", return_value=p), \
                    contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()) as err, \
                    self.assertRaises(SystemExit):
                tool["restore_data"](args, "/conf", None, 9)
            return err.getvalue()
        self.assertIn("may still run", message('Conflict. The container name "/node-restore" is already in use by'))
        self.assertIn("may still run", message('the container name "node-restore" is already in use by'))
        self.assertIn("Address already in use", message("docker: failed to set up container networking: Address already in use\n\n"
                                                        "Run 'docker run --help' for more information\n"))

    def test_restore_is_for_a_new_primary_and_a_readable_file(self):
        backup = self.root / "dump of may.rdb"
        backup.write_text("VALKEY080 five keys")
        os.mkfifo(str(self.root / "pipe"))
        (self.root / "empty").touch()

        def up(file, *more):
            return subprocess.run([sys.executable, str(CLI), "up", "--announce", "node-a", "--peer", "node-b",
                                   "--secret-file", str(self.conf / "secret"), "--dry-run", "--restore", str(file), *more],
                                  stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, timeout=20)
        p = up(backup, "--role", "primary", "--network", "link:ip=10.0.0.1")
        self.assertEqual(p.returncode, 0, p.stderr)
        first = p.stdout.splitlines()[0]
        self.assertIn("--network link:ip=10.0.0.1 ", first)
        self.assertTrue(first.endswith("/restore.sh 19 < '%s'" % backup), first)
        for file in (self.root / "missing", self.root / "pipe", self.root / "empty", self.root, ""):
            self.assertEqual(up(file, "--role", "primary").returncode, 1)
        for wrong in (("--role", "replica"), ("--role", "primary", "--replace-data"), ("--role", "primary", "--witness"),
                      ("--role", "primary", "--for-rejoin"), ("--role", "primary", "--persistence", "none"),
                      ("--role", "primary", "--alone", "--peer-fenced", "INC-1", "--accept-data-loss")):
            with self.subTest(options=wrong):
                p = up(backup, *wrong)
                self.assertEqual((p.returncode, p.stdout), (1, ""), p.stderr)

    def test_the_restored_number_comes_from_the_running_server(self):
        args = argparse.Namespace(restore="dump.rdb")
        expected = (990, 1000, 1002)

        def report(loaded, expired, now=2000):
            info = "# Persistence\nrdb_last_load_keys_loaded:%s\nrdb_last_load_keys_expired:%s\n" % (loaded, expired)
            out, err = io.StringIO(), io.StringIO()
            with mock.patch.dict(tool["report_restore"].__globals__, ask=lambda *a: info,
                                 facts=lambda *a: {"keys": now}), contextlib.redirect_stdout(out), \
                    contextlib.redirect_stderr(err):
                tool["report_restore"](args, expected)
            return out.getvalue()
        self.assertIn("restored 995 keys from dump.rdb, without 7 that had expired\n", report(995, 0))
        self.assertNotIn("left now", report(995, 0))
        self.assertIn("12 keys are left now", report(995, 0, 12))
        for wrong in ((989, 0), (1001, 0), (0, 0), ("", 0)):
            with self.subTest(wrong=wrong), self.assertRaises(SystemExit) as stop:
                report(*wrong)
            self.assertEqual(stop.exception.code, 1)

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


    def test_under_a_witness_no_command_changes_the_role_by_hand(self):
        role = {"role": "replica"}
        for cmd in ("cmd_switch", "cmd_promote", "cmd_rejoin"):
            fn = tool[cmd]
            err = io.StringIO()
            with mock.patch.dict(
                fn.__globals__,
                duet_env=lambda _: {"WITNESS": "1"},
                facts=lambda *args: role,
                try_facts=mock.Mock(side_effect=AssertionError),
                recovery_view=mock.Mock(side_effect=AssertionError),
            ):
                with self.subTest(command=cmd), contextlib.redirect_stderr(err), self.assertRaises(SystemExit) as stop:
                    fn(argparse.Namespace())
            self.assertEqual(stop.exception.code, 1)
            self.assertIn("under a witness", err.getvalue())
            self.assertIn("duetwitness", err.getvalue())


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

    def test_a_node_under_a_witness_leaves_it_only_on_request(self):
        env = self.cfg / "duet.env"
        env.write_text("PEER_HOST=node-b\nWITNESS=1\n")
        for cmd in ("up", "quadlet"):
            self.refuse(cmd)
            self.refuse(cmd, "--dry-run")
            self.refuse(cmd, "--witness", "--without-witness")
        self.refuse("up", "--witness", "--for-rejoin")
        for persistence in ("rdb", "none"):
            self.refuse("up", "--witness", "--persistence", persistence)
        path = self.root / "extra"
        for line in ("repl-diskless-load swapdb", "bind 127.0.0.1", "replica-serve-stale-data no"):
            path.write_text(line + "\n")
            self.refuse("up", "--witness", "--extra-config", str(path))
        self.assertEqual(env.read_text(), "PEER_HOST=node-b\nWITNESS=1\n")

    def test_settings_of_a_node_under_a_witness(self):
        for flags, gate, lag, restart in (
            (["--witness"], 1, 5, "unless-stopped"),
            (["--witness", "--max-lag", "4"], 1, 4, "unless-stopped"),
            (["--without-witness"], 0, 10, "no"),
        ):
            with self.subTest(flags=flags):
                started = []

                def runtime(argv, **kw):
                    started.append(argv)
                    out = b"existing" if argv[-5:-4] == ["/etc/valkeyduet/init.sh"] or "--entrypoint" in argv else b""
                    return subprocess.CompletedProcess(argv, 0, out, b"")

                with (
                    mock.patch.object(subprocess, "run", side_effect=runtime),
                    mock.patch.object(sys, "argv", [str(CLI), "up", *self.command, *flags]),
                    mock.patch.dict(tool["main"].__globals__, wait_ready=lambda *a: None, report_start=lambda *a: 0),
                    contextlib.redirect_stdout(io.StringIO()),
                ):
                    self.assertEqual(tool["main"](), 0)
                lines = self.original.read_text().splitlines()
                self.assertIn("min-replicas-to-write %d" % gate, lines)
                self.assertIn("min-replicas-max-lag %d" % lag, lines)
                self.assertEqual("WITNESS=1" in (self.cfg / "duet.env").read_text(), bool(gate))
                run = [a for a in started if "-d" in a][0]
                self.assertEqual(run[run.index("--restart") + 1], restart)

    def test_up_names_the_reason_when_the_data_cannot_be_used_under_a_witness(self):
        def runtime(argv, **kw):
            asked.append(argv)
            return subprocess.CompletedProcess(argv, 3 if "--entrypoint" in argv else 0,
                                               b"noaof" if "--entrypoint" in argv else b"", b"")
        asked, err = [], io.StringIO()
        with (
            mock.patch.object(subprocess, "run", side_effect=runtime),
            mock.patch.object(sys, "argv", [str(CLI), "up", *self.command, "--witness"]),
            contextlib.redirect_stderr(err), self.assertRaises(SystemExit) as stop,
        ):
            tool["main"]()
        self.assertEqual(stop.exception.code, 1)
        self.assertIn("Convert the pair to the append-only file first", err.getvalue())
        self.assertEqual([a[-1] for a in asked if "--entrypoint" in a], ["witness"])
        self.assertFalse([a for a in asked if "-d" in a])           # no container was started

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

    def test_a_restart_loop_is_seen_with_both_runtimes(self):
        """Between two starts Docker says "restarting" and Podman says "stopped"."""
        wait = tool["wait_ready"]
        for state in (b"restarting", b"stopped"):
            with self.subTest(state=state):
                failing = mock.Mock(side_effect=tool["VkError"]("local", "down"))
                output = io.StringIO()
                with mock.patch.dict(wait.__globals__, facts=failing), contextlib.redirect_stderr(output), \
                        mock.patch.object(subprocess, "run", return_value=subprocess.CompletedProcess([], 0, state, b"")):
                    with self.assertRaises(SystemExit):
                        wait(argparse.Namespace(runtime="podman", name="test"), 1)
                self.assertIn("stopped during startup", output.getvalue())

    def test_every_abbreviation_of_wait_still_works(self):
        for option in ("--w", "--wa", "--wai", "--wait"):
            with self.subTest(option=option):
                seen = []
                argv = ["valkeyduet", "up", "--role", "primary", "--peer", "192.0.2.12", "--secret-file", "s", option, "7"]
                with mock.patch.object(sys, "argv", argv), \
                        mock.patch.dict(tool["main"].__globals__, cmd_up=lambda args: seen.append(args.wait) or 0):
                    tool["main"]()
                self.assertEqual(seen, [7.0])


if __name__ == "__main__":
    unittest.main()
