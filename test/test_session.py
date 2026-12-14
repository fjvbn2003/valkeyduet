"""Simulate runtime output split across reads without relying on container timing."""

import runpy
import unittest
from pathlib import Path
from unittest import mock

tool = runpy.run_path(str(Path(__file__).resolve().parents[1] / "bin" / "valkeyduet"))
Session = tool["Session"]
Error = tool["VkError"]


class SessionErrors(unittest.TestCase):
    def message(self, chunks):
        session = Session.__new__(Session)
        session.where = "peer"
        session.timeout = 2
        session.err = session.out = b""
        session.fds = [1, 2]
        session.p = mock.MagicMock()
        with (
            mock.patch("select.select", return_value=([2], [], [])),
            mock.patch("os.read", side_effect=chunks) as read,
        ):
            with self.assertRaises(Error) as error:
                session.q("INFO")
            self.assertEqual(read.call_count, len(chunks))
            session.p.kill.assert_called_once_with()
            return error.exception.msg

    def test_waits_for_complete_diagnostic_even_when_a_word_is_split(self):
        line = b"Could not connect to Valkey at old:6379: Connection timed out\n"
        for i in range(1, len(line)):
            with self.subTest(position=i):
                self.assertEqual(self.message([line[:i], line[i:]]), line.decode().strip())

    def test_prior_warning_does_not_terminate_a_partial_error_line(self):
        message = self.message(
            [b"runtime warning\nCould not connect to Valkey at", b" old:6379: Connection refused\r\n"]
        )
        self.assertEqual(message, "Could not connect to Valkey at old:6379: Connection refused")

    def test_read_deadline_and_truncated_output_never_count_as_an_outage(self):
        msg = self.message([b"Could not connect to Valkey at old:6379: Connection refused", b""])
        self.assertNotIn("Connection refused", msg)

    def test_authentication_errors_cannot_be_confused_with_a_network_error(self):
        msg = self.message([b"AUTH failed: sensitive server message: Connection refused\n"])
        self.assertNotIn("sensitive", msg)
        self.assertIn("AUTH failed", msg)
        fn = tool["require_missing_peer"]
        for why in [msg, "AUTH failed: Connection refused", "remote login: Connection timed out"]:
            with mock.patch.dict(
                fn.__globals__,
                try_facts=lambda *a, m=why, **kw: (None, m),
                die=mock.Mock(side_effect=SystemExit(1)),
            ):
                with self.assertRaises(SystemExit):
                    fn(mock.Mock())


if __name__ == "__main__":
    unittest.main()
