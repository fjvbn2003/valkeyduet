"""Command success alone does not establish which side can accept writes."""

import subprocess
import unittest
from pathlib import Path


def validate(source):
    observations = (
        """
. test/compare-roles.sh
observe_test_case() {
  local before="master slave up"
  local final="slave master up"
  local policy=failover
  local action=OK
  local a="READONLY You can't write against a read only replica."
  local b=OK
  local left=B right=B
  local state=healthy
  %s
  validate_outcome "$policy" "$before" "$action" "$final" "$a" "$b" "$left" "$right" "$state"
}
observe_test_case
"""
        % source
    )
    result = subprocess.run(
        ["bash", "-eu", "-c", observations],
        text=True,
        stdin=subprocess.DEVNULL,
        capture_output=True,
        cwd=Path(__file__).resolve().parents[1],
    )
    if result.returncode not in (0, 1) or result.stderr:
        raise AssertionError((result.returncode, result.stderr))
    return result.returncode == 0


class RoleComparisonTests(unittest.TestCase):
    def test_planned_methods_agree_after_healthy_handoff(self):
        self.assertTrue(validate("policy=failover"))
        self.assertTrue(validate("policy=switch"))
        for wrong in (
            "policy=typo",
            "before='master slave down'",
            "action=ERR",
            "final='slave master down'",
            "a=''",
            "a=NOAUTH",
            "a='READONLYX'",
            "b=READONLY",
            "left=base",
            "right=base",
            "state=split_brain",
        ):
            with self.subTest(wrong=wrong):
                self.assertFalse(validate(wrong))

    def test_live_replica_refusal_must_leave_only_a_writable(self):
        refused = 'policy=plan; action=live_link; final=$before; b="$a"; a=OK; left=A; right=A'
        self.assertTrue(validate(refused))
        for wrong in (
            "action=ERR",
            "action=OK",
            "a=READONLY",
            "b=OK",
            "left=B",
            "right=B",
            "state=unknown",
        ):
            with self.subTest(wrong=wrong):
                self.assertFalse(validate(refused + "; " + wrong))

    def test_split_requires_two_distinct_values_and_two_writable_primaries(self):
        split = 'policy=detach; final="master master none"; a=OK; left=A; state=split_brain'
        self.assertTrue(validate(split))
        for wrong in (
            "action=ERR",
            "final=$before",
            "a=NOAUTH",
            "b=ERR",
            "left=B",
            "right=A",
            "state=degraded",
        ):
            with self.subTest(wrong=wrong):
                self.assertFalse(validate(split + "; " + wrong))

    def test_unknown_modes_are_rejected_before_starting_a_sandbox(self):
        result = subprocess.run(
            ["bash", "-eu", "test/compare-roles.sh", "unknown"],
            cwd=Path(__file__).resolve().parents[1],
            stdin=subprocess.DEVNULL,
            capture_output=True,
        )
        self.assertEqual(result.returncode, 2)
        self.assertNotIn(b"Test run", result.stderr)


if __name__ == "__main__":
    unittest.main()
