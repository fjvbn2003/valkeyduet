"""Only accept a specific loss of majority on a healthy two-server pair."""

import subprocess
import unittest
from pathlib import Path

SCRIPT = Path(__file__).with_name("compare-sentinel.sh")
TWO = "OK 2 usable Sentinels. Quorum and failover authorization can be reached"
ONE = "NOQUORUM 1 usable Sentinels. Not enough available Sentinels to reach the majority and authorize a failover"
PRIMARY = "ip\n10.94.0.11\nport\n6379\nflags\nmaster\nnum-slaves\n1\nnum-other-sentinels\n1\nquorum\n1\n"


def accepts(response=ONE, primary=PRIMARY, mode="one"):
    result = subprocess.run(
        [
            "bash",
            "-c",
            '. "$1" || exit 2; valid_quorum "$2" "$3" "$4" 10.94.0.11',
            "fixture",
            SCRIPT,
            mode,
            response,
            primary,
        ],
        timeout=5,
        capture_output=True,
        text=True,
    )
    if result.returncode not in (0, 1):
        raise AssertionError(result.stderr)
    return result.returncode == 0


class Voting(unittest.TestCase):
    def test_accepts_two_voters_and_one_voter_without_majority(self):
        self.assertTrue(accepts(TWO, mode="both"))
        self.assertTrue(accepts())

    def test_monitor_count_and_error_are_both_required(self):
        for text in (
            "",
            "OK",
            ONE.replace("1 usable", "0 usable"),
            TWO,
            "NOQUORUM 1 usable Sentinels. Not enough available Sentinels to reach the specified quorum",
            "NOAUTH Authentication required.",
            ONE + " hidden",
        ):
            with self.subTest(text=text):
                self.assertFalse(accepts(text))
        self.assertFalse(accepts(ONE, mode="both"))
        self.assertFalse(accepts(TWO.replace("2 usable", "3 usable"), mode="both"))
        self.assertFalse(accepts(TWO, mode="unknown"))

    def test_quorum_one_healthy_primary_and_known_peer_required(self):
        for old, new in (
            ("ip\n10.94.0.11", "ip\n10.94.0.12"),
            ("port\n6379", "port\n0"),
            ("flags\nmaster", "flags\nmaster,s_down"),
            ("num-slaves\n1", "num-slaves\n0"),
            ("num-other-sentinels\n1", "num-other-sentinels\n2"),
            ("quorum\n1", "quorum\n2"),
            ("quorum\n1", "quorum\n2\nquorum\n1"),
            ("quorum\n1", "quorum\n1\nunpaired"),
        ):
            with self.subTest(new=new):
                self.assertFalse(accepts(primary=PRIMARY.replace(old, new)))


if __name__ == "__main__":
    unittest.main()
