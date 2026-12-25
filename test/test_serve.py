"""Every answer of `serve`, over real sockets on loopback. No container runtime is needed."""
import argparse
import contextlib
import json
import os
import re
import runpy
import signal
import socket
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

CLI = Path(__file__).resolve().parents[1] / "bin" / "valkeyduet"
tool = runpy.run_path(str(CLI))
GLOBALS = tool["cmd_serve"].__globals__


def node(role, run, **change):
    f = dict(role=role, run_id=run, replid="history-one", offset=1000, loading=False, failover="no-failover",
             require_replica=False, good_replicas=0, local_only=False, save_error=False, aof_error=False,
             memory_full=False, write_error=None, replicas=[])
    if role == "primary":
        f["replicas"] = [dict(host="b", port=6379, state="online", offset=1000, lag=0)]
    else:
        f.update(link="up", syncing=False, primary_host="a", primary_port=6379)
    f.update(change)
    return f


class Served(unittest.TestCase):
    def setUp(self):
        self.args = argparse.Namespace(name="n", runtime="docker", interval=1, stale_after=10, max_lag_bytes=None)
        self.watch = tool["RoleWatch"](self.args)
        self.set("local", node("primary", "a"))
        self.set("peer", node("replica", "b"))
        self.listener = tool["open_listener"]("127.0.0.1", 0)
        self.address = self.listener.getsockname()
        self.thread = threading.Thread(target=tool["http_loop"],
                                       args=(self.listener, self.watch.state, self.watch.stop))
        self.thread.start()
        self.addCleanup(self.finish)

    def finish(self):
        self.watch.stop.set()
        self.thread.join(5)
        self.assertFalse(self.thread.is_alive())

    def set(self, side, f, age=0.0):
        self.watch.record(side, f, time.monotonic() - age)

    def raw(self, data, timeout=8):
        with socket.create_connection(self.address, timeout) as s:
            s.sendall(data)
            out = b""
            while True:
                chunk = s.recv(65536)
                if not chunk:
                    return out
                out += chunk

    def get(self, path, method="GET"):
        reply = self.raw(("%s %s HTTP/1.0\r\n\r\n" % (method, path)).encode())
        head, body = reply.decode("ascii").split("\r\n\r\n", 1)
        return int(head.split(" ")[1]), head, body

    def expect(self, primary, replica, reason=None):
        got = self.get("/primary"), self.get("/replica")
        self.assertEqual((got[0][0], got[1][0]), (primary, replica), got)
        if reason:
            self.assertIn(reason, got[0][2] + got[1][2])


class Decisions(Served):
    def test_a_healthy_pair_from_both_sides(self):
        self.expect(200, 503, "not_replica")
        self.assertEqual(self.get("/health")[0], 200)
        self.set("local", node("replica", "b"))
        self.set("peer", node("primary", "a"))
        self.expect(503, 200, "not_primary")
        self.assertEqual(self.get("/health")[0], 200)

    def test_nothing_is_ready_before_the_first_answer(self):
        self.watch.last["local"] = self.watch.answered["local"] = (None, None)
        self.expect(503, 503, "local_unavailable")

    def test_two_primaries_that_see_each_other_are_both_refused(self):
        self.set("peer", node("primary", "b"))
        self.expect(503, 503, "split_brain")
        self.assertIn("split_brain", self.get("/health")[2])
        # One lost probe does not open this node again. Only an old answer does.
        self.set("peer", None)
        self.expect(503, 503, "split_brain")
        self.watch.answered["peer"] = (node("primary", "b"), time.monotonic() - 11)
        self.expect(200, 503)

    def test_a_peer_that_does_not_answer_leaves_the_primary_in_service(self):
        self.set("peer", None)
        self.expect(200, 503)
        self.assertEqual(self.get("/health")[2], "no: peer_unavailable\n")

    def test_the_peer_address_must_not_lead_back_to_this_node(self):
        self.set("peer", node("primary", "a"))
        self.expect(503, 503, "node_identity")

    def test_stale_and_failed_answers(self):
        self.set("local", node("primary", "a"), age=9)
        self.expect(200, 503)
        self.set("local", node("primary", "a"), age=10.5)
        self.expect(503, 503, "local_stale")
        self.set("local", None)
        self.expect(503, 503, "local_unavailable")

    def test_the_age_does_not_follow_the_wall_clock(self):
        with mock.patch.object(time, "time", return_value=0):
            self.expect(200, 503)

    def test_a_primary_that_refuses_writes(self):
        for change in (dict(write_error="MISCONF"), dict(write_error="OOM"), dict(write_error="TIMEOUT"),
                       dict(require_replica=True, good_replicas=0)):
            self.set("local", node("primary", "a", **change))
            self.expect(503, 503, "writes_blocked")
        # A failed save alone does not stop writes when the site chose so. It is still a health fault.
        self.set("local", node("primary", "a", save_error=True))
        self.expect(200, 503)
        self.assertEqual(self.get("/health")[2], "no: persistence_error\n")

    def test_loading_and_local_only_nodes_get_no_clients(self):
        self.set("local", node("primary", "a", loading=True))
        self.expect(503, 503, "synchronizing")
        self.set("local", node("primary", "a", local_only=True))
        self.expect(503, 503, "local_only")
        self.set("peer", node("primary", "a"))
        for change, reason in ((dict(loading=True), "synchronizing"), (dict(syncing=True), "synchronizing"),
                               (dict(local_only=True), "local_only"), (dict(link="down"), "link_down"),
                               (dict(replid="other"), "replication_id_mismatch")):
            self.set("local", node("replica", "b", **change))
            self.expect(503, 503, reason)

    def test_a_lagging_replica(self):
        self.set("local", node("replica", "b", offset=900))
        self.set("peer", node("primary", "a"))
        self.expect(503, 200)
        self.args.max_lag_bytes = 100
        self.expect(503, 200)
        self.args.max_lag_bytes = 99
        self.expect(503, 503, "lag_exceeded")
        # With a limit an unknown lag is not within it. Without a limit the link decides.
        self.set("peer", None)
        self.expect(503, 503, "lag_unknown")
        self.args.max_lag_bytes = None
        self.expect(503, 200)

    def test_a_replica_whose_peer_is_a_replica_too(self):
        self.set("local", node("replica", "a"))
        self.expect(503, 503, "no_primary")

    def test_state_is_complete_and_holds_no_identifiers(self):
        self.set("local", node("primary", "secret-run-a", primary_host="10.0.0.1"))
        code, head, body = self.get("/state")
        self.assertEqual(code, 200)
        self.assertIn("Content-Type: application/json", head)
        state = json.loads(body)
        self.assertEqual((state["schema"], state["tool"], state["lag_bytes"]), (1, "valkeyduet", 0))
        self.assertEqual(state["nodes"]["local"]["role"], "primary")
        self.assertEqual(state["nodes"]["peer"]["role"], "replica")
        self.assertLess(state["nodes"]["local"]["age_seconds"], 5)
        self.assertEqual(state["replica"], {"ready": False, "reasons": ["not_replica"]})
        for word in ("secret-run-a", "history-one", "10.0.0.1"):
            self.assertNotIn(word, body)
        self.set("local", None)
        self.assertEqual(self.get("/state")[0], 200)


class Http(Served):
    def test_head_and_options_answer_like_get(self):
        for path, code in (("/primary", 200), ("/replica", 503)):
            for method in ("GET", "HEAD", "OPTIONS"):
                status, head, body = self.get(path, method)
                self.assertEqual(status, code)
                self.assertEqual(body == "", method == "HEAD")
                length = int(re.search(r"Content-Length: (\d+)", head).group(1))
                self.assertGreater(length, 0)
                self.assertEqual("Allow: GET, HEAD, OPTIONS" in head, method == "OPTIONS")

    def test_paths_and_methods(self):
        for path in ("/", "/primary/", "/PRIMARY", "/state.json", "http://x/primary"):
            self.assertEqual(self.get(path)[0], 404)
        self.assertEqual(self.get("/primary?from=haproxy")[0], 200)
        for method in ("POST", "PUT", "DELETE", "get"):
            status, head, _ = self.get("/primary", method)
            self.assertEqual(status, 405)
            self.assertIn("Allow: GET, HEAD, OPTIONS", head)
        self.assertEqual(self.get("/nowhere", "POST")[0], 404)
        self.assertTrue(self.raw(b"POST /primary HTTP/1.1\r\nContent-Length: 30000\r\n\r\n" + b"x" * 30000)
                        .startswith(b"HTTP/1.1 405 "))

    def test_malformed_requests(self):
        for data in (b"\r\n\r\n", b"GET\r\n\r\n", b"GET /primary\r\n\r\n", b"GET  /primary HTTP/1.1\r\n\r\n",
                     b"GET /primary HTTP/2.0\r\n\r\n", b"\x16\x03\x01\x02\r\n\r\n", b"GET /\xff HTTP/1.1\r\n\r\n",
                     b"GET /primary HTTP/1.1\nX: y\r\n\r\n"):
            self.assertTrue(self.raw(data).startswith(b"HTTP/1.1 400 "), data)
        self.assertEqual(self.get("/primary")[0], 200)

    def test_an_oversized_request_is_refused(self):
        for data in (b"GET /" + b"a" * 20000, b"GET /primary HTTP/1.1\r\nX: " + b"a" * 9000 + b"\r\n\r\n",
                     b"GET /primary HTTP/1.1\r\n" + b"A: b\r\n" * 3000):
            self.assertTrue(self.raw(data).startswith(b"HTTP/1.1 431 "))

    def test_a_slow_header_does_not_extend_its_own_deadline(self):
        with mock.patch.dict(GLOBALS, REQUEST_SECONDS=0.6):
            began = time.monotonic()
            with socket.create_connection(self.address, 5) as s:
                with contextlib.suppress(OSError):
                    for _ in range(20):
                        s.sendall(b"G")
                        time.sleep(0.1)
                reply = s.recv(100)
            self.assertTrue(reply.startswith(b"HTTP/1.1 408 "))
            self.assertLess(time.monotonic() - began, 4)

    def test_connections_above_the_limit_are_closed_and_the_slots_come_back(self):
        self.finish()
        self.watch.stop.clear()
        with mock.patch.dict(GLOBALS, MAX_CONNECTIONS=2, REQUEST_SECONDS=1):
            self.listener = tool["open_listener"]("127.0.0.1", 0)
            self.address = self.listener.getsockname()
            self.thread = threading.Thread(target=tool["http_loop"],
                                           args=(self.listener, self.watch.state, self.watch.stop))
            self.thread.start()
            with socket.create_connection(self.address, 5), socket.create_connection(self.address, 5):
                time.sleep(0.3)
                with socket.create_connection(self.address, 5) as third:
                    try:
                        self.assertEqual(third.recv(10), b"")
                    except ConnectionResetError:
                        pass
            for _ in range(20):
                try:
                    if self.get("/primary")[0] == 200:
                        break
                except (OSError, ValueError, IndexError):
                    pass
                time.sleep(0.2)
            else:
                self.fail("the slots were not released")
            self.finish()

    def test_a_request_never_starts_a_probe(self):
        with mock.patch.dict(GLOBALS, check_facts=mock.Mock(side_effect=AssertionError("probe"))), \
             mock.patch.object(subprocess, "Popen", side_effect=AssertionError("process")):
            for _ in range(20):
                self.assertEqual(self.get("/primary")[0], 200)

    def test_ipv6_literal(self):
        try:
            listener = tool["open_listener"]("::1", 0)
        except OSError:
            self.skipTest("no IPv6 loopback here")
        self.addCleanup(listener.close)
        self.assertEqual(listener.family, socket.AF_INET6)


class Poller(unittest.TestCase):
    def watch(self, check):
        args = argparse.Namespace(name="n", interval=0.05, stale_after=0.5, max_lag_bytes=None)
        watch = tool["RoleWatch"](args)
        threads = [threading.Thread(target=watch.poll, args=(side,)) for side in ("local", "peer")]
        patch = mock.patch.dict(GLOBALS, check_facts=check, say=self.say)
        patch.start()
        for t in threads:
            t.start()

        def finish():
            watch.stop.set()
            for t in threads:
                t.join(5)
            patch.stop()
        self.addCleanup(finish)
        return watch

    def setUp(self):
        self.lines = []
        self.say = self.lines.append

    def test_a_peer_that_hangs_neither_ages_this_node_nor_piles_up_probes(self):
        release, running, peak = threading.Event(), [], []

        def check(args, side):
            if side == "local":
                return node("primary", "a")
            running.append(1)
            peak.append(len(running))
            release.wait(3)
            running.pop()
            return None
        watch = self.watch(check)
        self.addCleanup(release.set)
        time.sleep(1)
        self.assertTrue(watch.state()["primary"]["ready"])
        self.assertEqual(max(peak), 1)

    def test_a_local_probe_that_hangs_makes_the_last_answer_stale(self):
        release, calls = threading.Event(), []

        def check(args, side):
            if side == "peer":
                return node("replica", "b")
            calls.append(1)
            if len(calls) > 1:
                release.wait(3)
            return node("primary", "a")
        watch = self.watch(check)
        self.addCleanup(release.set)
        time.sleep(0.2)
        self.assertTrue(watch.state()["primary"]["ready"])
        time.sleep(0.6)
        self.assertEqual(watch.state()["primary"]["reasons"], ["local_stale"])

    def order_of_probes(self, *replies):
        """Poll this node once per item of REPLIES: P for each probe and w for each wait until the next interval."""
        order, left = [], list(replies)

        def check(args, side):
            order.append("P")
            return left.pop(0)
        watch = tool["RoleWatch"](argparse.Namespace(name="n", interval=1, stale_after=3, max_lag_bytes=None))
        watch.stop = mock.Mock(is_set=lambda: not left, wait=lambda seconds: order.append("w"))
        with mock.patch.dict(GLOBALS, check_facts=check, say=self.say):
            watch.poll("local")
        return "".join(order)

    def test_a_lost_probe_is_repeated_at_once_and_only_once(self):
        up = node("primary", "a")
        self.assertEqual(self.order_of_probes(up, None, up, up), "PwPPwPw")
        # While a node is down it is asked once per interval. After an answer the next loss is repeated again.
        self.assertEqual(self.order_of_probes(up, None, None, None, None, up, None, up), "PwPPwPwPwPwPPw")

    def test_a_probe_that_is_lost_in_its_write_check_is_repeated_too(self):
        up, cut = node("primary", "a"), node("primary", "a", write_error="TIMEOUT")
        self.assertEqual(self.order_of_probes(up, cut, up, cut, cut, cut, up), "PwPPwPPwPwPw")
        self.assertEqual(self.order_of_probes(up, None, cut, up), "PwPPwPw")
        # A primary that says why it refuses writes has answered.
        self.assertEqual(self.order_of_probes(up, *[node("primary", "a", write_error="MISCONF")] * 2), "PwPwPw")

    def test_no_old_answer_is_given_while_a_lost_probe_is_repeated(self):
        repeated, release, calls = threading.Event(), threading.Event(), []

        def check(args, side):
            if side == "peer":
                return None
            calls.append(1)
            if len(calls) == 1:
                return node("primary", "a")
            if len(calls) == 2:
                return None
            repeated.set()
            release.wait(3)
            return node("replica", "a")     # the role changed meanwhile
        watch = self.watch(check)
        self.addCleanup(release.set)
        self.assertTrue(repeated.wait(3))
        self.assertEqual(watch.state()["primary"]["reasons"], ["local_unavailable"])
        release.set()
        time.sleep(0.2)
        self.assertEqual(watch.state()["primary"]["reasons"], ["not_primary"])

    def test_a_broken_probe_or_log_is_no_answer_and_polling_goes_on(self):
        replies = [KeyError("bug"), node("primary", "a")]

        def check(args, side):
            r = replies.pop(0) if side == "local" and len(replies) > 1 else replies[-1] if side == "local" else None
            if isinstance(r, Exception):
                raise r
            return r

        def say(line):
            self.lines.append(line)
            raise BrokenPipeError()
        self.say = say
        watch = self.watch(check)
        time.sleep(0.4)
        self.assertTrue(watch.state()["primary"]["ready"])
        # Only changes are logged.
        self.assertLessEqual(len(self.lines), 4)

    def test_a_node_under_a_witness_is_never_offered_as_the_primary_here(self):
        for marker, ready, reasons in ((lambda: True, False, ["under_witness"]), (lambda: False, True, []),
                                       (mock.Mock(side_effect=SystemExit(2)), False, ["local_unavailable"])):
            with self.subTest(reasons=reasons):
                watch = self.watch(lambda args, side: node("primary", "a") if side == "local" else node("replica", "b"))
                watch.read_marker, watch.marked = marker, None
                time.sleep(0.3)
                self.assertEqual(watch.state()["primary"], {"ready": ready, "reasons": reasons})
                watch.stop.set()

    def test_a_runtime_client_that_hangs_once_does_not_close_the_node_for_good(self):
        """The first `exec ... cat duet.env` never returns. The node has to be served after its time limit."""
        with tempfile.TemporaryDirectory() as d:
            runtime = Path(d) / "docker"
            runtime.write_text("#!/bin/sh\nif [ ! -e %s/hung ]; then : > %s/hung; exec sleep 60; fi\n"
                               "printf 'PEER_HOST=b\\nPEER_PORT=6379\\n'\n" % (d, d))
            runtime.chmod(0o755)
            args = argparse.Namespace(name="n", runtime=str(runtime), interval=1, stale_after=1, max_lag_bytes=None,
                                      listen=("127.0.0.1", 0))
            seen = []

            def serve(listener, state, stop):
                listener.close()
                end = time.monotonic() + 12
                while time.monotonic() < end and not state()["primary"]["ready"]:
                    time.sleep(0.05)
                seen.append(state()["primary"])
                stop.set()
            before = [(n, signal.getsignal(n)) for n in (signal.SIGTERM, signal.SIGINT)]
            facts = lambda args, side: node("primary", "a") if side == "local" else node("replica", "b")
            try:
                with mock.patch.dict(GLOBALS, http_loop=serve, check_facts=facts, say=lambda line: None):
                    tool["cmd_serve"](args)
            finally:
                for n, handler in before:
                    signal.signal(n, handler)
            self.assertTrue((Path(d) / "hung").exists())
            self.assertEqual(seen, [{"ready": True, "reasons": []}])

    def test_a_probe_is_limited_inside_the_container_too(self):
        args = argparse.Namespace(runtime="docker", name="n", connect_timeout=2)
        self.assertNotIn("timeout", tool["cli"](args, "peer"))
        args.exec_limit = 12
        self.assertIn(" n timeout 12 sh /etc/valkeyduet/cli.sh peer ", " ".join(tool["cli"](args, "peer")))


class CommandLine(unittest.TestCase):
    def test_addresses(self):
        parse = tool["listen_address"]
        self.assertEqual(parse("127.0.0.1:8009"), ("127.0.0.1", 8009))
        self.assertEqual(parse("[::1]:8009"), ("::1", 8009))
        self.assertEqual(parse("[fe80::1%eth0]:80"), ("fe80::1%eth0", 80))
        self.assertEqual(parse("server-1:80"), ("server-1", 80))
        for text in ("", "8009", ":8009", "::1:8009", "127.0.0.1", "[::1]", "a:0", "a:65536", "a b:80", "[x]:80"):
            with self.assertRaises(argparse.ArgumentTypeError, msg=text):
                parse(text)

    def run_cli(self, *options, **kw):
        return subprocess.run([sys.executable, "-B", str(CLI), "serve", "--runtime", "docker"] + list(options),
                              stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=10, **kw)

    def test_refuses_limits_that_make_no_sense(self):
        for options in (("--interval", "0"), ("--interval", "nan"), ("--stale-after", "2"), ("--stale-after", "inf"),
                        ("--interval", "5", "--stale-after", "4"), ("--max-lag-bytes", "-1"), ("--listen", "::1:80"),
                        ("--stale-after", "3.9"), ("--interval", "5", "--stale-after", "9"),
                        ("--interval", "0.2", "--stale-after", "1.1")):
            p = self.run_cli(*options, env={"PATH": ""})
            self.assertEqual(p.returncode, 2, p.stderr)

    def test_accepts_the_smallest_limits(self):
        with socket.socket() as s:
            s.bind(("127.0.0.1", 0))
            s.listen(1)
            for options in (("--stale-after", "4"), ("--interval", "0.2", "--stale-after", "1.2"),
                            ("--interval", "0.64", "--stale-after", "1.64")):
                # The used port ends it, after the options were accepted.
                p = self.run_cli("--listen", "127.0.0.1:%d" % s.getsockname()[1], *options, env={"PATH": ""})
                self.assertIn(b"cannot listen", p.stderr)

    def test_a_used_port_is_an_error(self):
        with socket.socket() as s:
            s.bind(("127.0.0.1", 0))
            s.listen(1)
            p = self.run_cli("--listen", "127.0.0.1:%d" % s.getsockname()[1], env={"PATH": ""})
        self.assertEqual(p.returncode, 1)
        self.assertIn(b"cannot listen", p.stderr)

    def test_without_a_runtime_it_answers_503_and_stops_cleanly_on_sigterm(self):
        with socket.socket() as s:
            s.bind(("127.0.0.1", 0))
            port = s.getsockname()[1]
        with tempfile.TemporaryDirectory() as home:
            for number in (signal.SIGTERM, signal.SIGINT):
                p = subprocess.Popen([sys.executable, "-B", str(CLI), "serve", "--runtime", "docker", "--listen",
                                      "127.0.0.1:%d" % port], env={"PATH": "", "HOME": home},
                                     stdout=subprocess.PIPE, stderr=subprocess.PIPE)
                try:
                    for _ in range(100):
                        with contextlib.suppress(OSError):
                            with socket.create_connection(("127.0.0.1", port), 5) as c:
                                c.sendall(b"GET /primary HTTP/1.0\r\n\r\n")
                                self.assertIn(b" 503 ", c.recv(100))
                                break
                        time.sleep(0.05)
                    else:
                        self.fail("no answer")
                    p.send_signal(number)
                    out, err = p.communicate(timeout=8)
                finally:
                    if p.poll() is None:
                        p.kill()
                        p.communicate()
                self.assertEqual((p.returncode, err), (0, b""))
                self.assertIn(b"stopped", out)
            self.assertEqual(os.listdir(home), [])


if __name__ == "__main__":
    unittest.main()
