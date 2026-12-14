"""Exercise the actual shell entry points without touching a real runtime."""

import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
TOOL = "valkeyduet"
PREFIX = "vd"


class SandboxTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        for name in ["test", "bin"]:
            shutil.copytree(ROOT / name, self.root / name)
        shutil.copyfile(ROOT / "Makefile", self.root / "Makefile")
        self.log = self.root / "calls"
        self.log.touch()
        self.work = self.root / ".work"
        self.sentinel = self.work / "conf-a" / "foreign"
        self.sentinel.parent.mkdir(parents=True)
        self.sentinel.write_text("untouched")
        (self.work / "secret").write_text("unrelated")
        for name in ("docker", "podman"):
            fake = self.root / name
            fake.write_text('#!/bin/sh\necho "$*" >> "$LOG"\n')
            fake.chmod(0o700)

    def call(self, *args, **env):
        settings = {
            "PATH": str(self.root) + os.pathsep + os.environ["PATH"],
            "HOME": str(self.root),
            "LOG": str(self.log),
            TOOL.upper() + "_TEST_DIR": str(self.work),
            TOOL.upper() + "_RUNTIME": "docker",
            **env,
        }
        return subprocess.run(
            args, cwd=self.root, env=settings, text=True, capture_output=True, timeout=30
        )

    def preserved(self):
        self.assertEqual(self.sentinel.read_text(), "untouched")
        self.assertEqual((self.work / "secret").read_text(), "unrelated")

    def new(self):
        result = self.call("bash", "-uc", '. test/lib.sh; echo "$WORK"', KEEP="1", RIG="foreign")
        self.assertEqual(result.returncode, 0, result.stderr)
        directory = Path(result.stdout.strip())
        self.assertEqual(directory.parent, self.work)
        self.assertRegex(directory.name, "^" + PREFIX + "-[a-f0-9]{24}$")
        self.assertEqual(directory.stat().st_mode & 0o777, 0o700)
        return directory

    def test_plain_make_clean_never_sweeps_the_checkout_or_host(self):
        result = self.call("make", "clean")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.preserved()
        self.assertFalse(self.log.read_text())

    def test_multiple_runs_and_explicit_cleanup(self):
        one, two = self.new(), self.new()
        self.assertNotEqual(one, two)
        (one / "output").symlink_to(self.sentinel)
        result = self.call("make", "clean", RUN=one.name)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertFalse(one.exists())
        self.assertTrue(two.is_dir())
        self.preserved()

    def test_bad_name_missing_marker_and_symlink_are_refused_before_runtime(self):
        fake = PREFIX + "-" + "1" * 24
        dest = self.work / fake
        dest.symlink_to(self.sentinel.parent)
        for name in ("..", ".", "../" + fake, "other", fake):
            self.assertNotEqual(self.call("make", "clean", RUN=name).returncode, 0, name)
        dest.unlink()
        dest.mkdir()
        self.assertNotEqual(self.call("make", "clean", RUN=fake).returncode, 0)
        self.assertFalse(self.log.read_text())
        self.preserved()

    def test_timing_probe_uses_the_same_container_as_the_scenarios(self):
        result = self.call("bash", "-uc", '. test/lib.sh; echo "$RIG"; $P info a role')
        self.assertIn("exec -i " + result.stdout.splitlines()[0] + "-a sh ", self.log.read_text())
        self.assertNotIn("exec -i vd-a ", self.log.read_text())

    def test_interrupted_run_uses_only_its_private_prefix(self):
        result = self.call("bash", "-uc", '. test/lib.sh; echo "$WORK"; rig_down; exit 23')
        self.assertEqual(result.returncode, 23, result.stderr)
        run = Path(result.stdout.strip())
        self.assertFalse(run.exists())
        self.preserved()
        calls = self.log.read_text()
        self.assertIn(run.name + "-a", calls)
        names = [word for word in calls.split() if word.startswith(PREFIX + "-")]
        self.assertTrue(names)
        self.assertTrue(all(name.startswith(run.name + "-") for name in names))
        self.assertNotIn("volume rm -f", calls)
        self.assertNotIn("network rm -f", calls)

    def test_swapping_directories_invalidates_the_record(self):
        first, second = self.new(), self.new()
        marker = first / ".owner"
        marker.write_bytes((second / ".owner").read_bytes())
        self.assertNotEqual(self.call("make", "clean", RUN=first.name).returncode, 0)
        self.assertFalse(self.log.read_text())
        self.assertTrue(second.exists())

    def test_remove_by_confirmed_container_id_and_ignore_nearby_names(self):
        directory = self.new()
        runtime = self.root / "docker"
        runtime.write_text(
            '#!/bin/sh\necho "$*" >> "$LOG"\n'
            'case "$1 $2" in\n'
            '  "container ls") printf "%s\\n" "$RUN-a" "$RUN-b-extra" "unrelated" ;;\n'
            '  "container inspect") echo "$IDENTITY /$RUN-a" ;;\n'
            '  "volume ls") printf "%s\\n" "$RUN-a-data" "other" ;;\n'
            '  "network ls") printf "%s\\n" "$RUN-link" "$RUN-other" ;;\n'
            "esac\n"
        )
        failed = self.call("make", "clean", RUN=directory.name, IDENTITY="abc")
        self.assertNotEqual(failed.returncode, 0)
        self.assertNotIn("rm ", self.log.read_text())
        self.assertTrue(directory.is_dir())
        cid = "a" * 64
        passed = self.call("make", "clean", RUN=directory.name, IDENTITY=cid)
        self.assertEqual(passed.returncode, 0, passed.stderr)
        commands = self.log.read_text().splitlines()
        self.assertIn("rm -f -v " + cid, commands)
        self.assertIn("volume rm " + directory.name + "-a-data", commands)
        self.assertIn("network rm " + directory.name + "-link", commands)
        self.assertNotIn("extra", self.log.read_text())
        self.assertNotIn("other", self.log.read_text())
        self.assertFalse(directory.exists())
        self.preserved()

    def test_bundle_uses_a_private_image_name(self):
        result = self.call("bash", "-uc", '. test/lib.sh; echo "$RIG"; sandbox_image')
        name = result.stdout.splitlines()[0]
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout.splitlines()[-1], f"localhost/{name}:offline")
        self.assertIn(" localhost/" + name + ":offline", self.log.read_text())

    def test_restart_while_original_shell_is_active_is_refused(self):
        command = '. test/lib.sh; make clean RUN="$RIG" >/dev/null 2>&1 && exit 1; test -d "$WORK"'
        result = self.call("bash", "-uc", command, KEEP="1")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.preserved()


if __name__ == "__main__":
    unittest.main()
