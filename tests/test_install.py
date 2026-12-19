import contextlib
import importlib.util
import io
import os
import tempfile
import unittest
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
spec = importlib.util.spec_from_file_location("install", os.path.join(ROOT, "install.py"))
install = importlib.util.module_from_spec(spec)
spec.loader.exec_module(install)


def run(argv):
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        code = install.main(argv)
    return code, out.getvalue(), err.getvalue()


class TestInstall(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dest = os.path.join(self.tmp.name, "custom-skills")

    def tearDown(self):
        self.tmp.cleanup()

    def test_list(self):
        code, out, _ = run(["--list"])
        self.assertEqual(code, 0)
        for name in ("scheduled-play", "session-budget", "inbox-watch"):
            self.assertIn(name, out)

    def test_copy_selected_skills(self):
        code, out, err = run(["--skills", "scheduled-play,clawsaga-session-budget", "--dest", self.dest])
        self.assertEqual(code, 0, err)
        self.assertEqual(sorted(os.listdir(self.dest)), ["clawsaga-scheduled-play", "clawsaga-session-budget"])
        for name in ("clawsaga-scheduled-play", "clawsaga-session-budget"):
            self.assertTrue(os.path.isfile(os.path.join(self.dest, name, "SKILL.md")))
            self.assertTrue(os.path.isfile(os.path.join(self.dest, name, "skill.yaml")))
        self.assertTrue(os.path.isfile(os.path.join(self.dest, "clawsaga-session-budget", "scripts", "budget.py")))
        self.assertIn("next:", out)

    def test_refuse_overwrite_without_force(self):
        self.assertEqual(run(["--skills", "inbox-watch", "--dest", self.dest])[0], 0)
        marker = os.path.join(self.dest, "clawsaga-inbox-watch", "local-note.txt")
        with open(marker, "w") as fh:
            fh.write("x")
        code, _, err = run(["--skills", "inbox-watch", "--dest", self.dest])
        self.assertEqual(code, 2)
        self.assertIn("--force", err)
        self.assertTrue(os.path.exists(marker))
        code, _, err = run(["--skills", "inbox-watch", "--dest", self.dest, "--force"])
        self.assertEqual(code, 0, err)
        self.assertFalse(os.path.exists(marker))
        self.assertTrue(os.path.isfile(os.path.join(self.dest, "clawsaga-inbox-watch", "scripts", "detect.py")))

    def leftovers(self):
        return [n for n in os.listdir(self.dest) if n.startswith(".")]

    # L7: a symlinked or non-directory target is refused even with --force.
    def test_refuse_symlink_and_file_targets(self):
        os.makedirs(self.dest)
        real = os.path.join(self.tmp.name, "dev-copy")
        os.makedirs(real)
        marker = os.path.join(real, "keep.txt")
        with open(marker, "w") as fh:
            fh.write("x")
        os.symlink(real, os.path.join(self.dest, "clawsaga-inbox-watch"))
        code, _, err = run(["--skills", "inbox-watch", "--dest", self.dest, "--force"])
        self.assertEqual(code, 2)
        self.assertIn("symlink", err)
        self.assertTrue(os.path.exists(marker))
        with open(os.path.join(self.dest, "clawsaga-session-budget"), "w") as fh:
            fh.write("x")
        code, _, err = run(["--skills", "session-budget", "--dest", self.dest, "--force"])
        self.assertEqual(code, 2)
        self.assertIn("not a directory", err)

    # L7: a failed copy leaves the existing install untouched and no temp folders.
    def test_failed_copy_keeps_old_install(self):
        self.assertEqual(run(["--skills", "inbox-watch,session-budget", "--dest", self.dest])[0], 0)
        marker = os.path.join(self.dest, "clawsaga-inbox-watch", "local-note.txt")
        with open(marker, "w") as fh:
            fh.write("x")
        real_copytree = install.shutil.copytree
        calls = {"n": 0}

        def flaky(*a, **kw):
            calls["n"] += 1
            if calls["n"] == 2:
                raise OSError(28, "No space left on device")
            return real_copytree(*a, **kw)

        with mock.patch.object(install.shutil, "copytree", flaky):
            code, _, err = run(["--skills", "inbox-watch,session-budget", "--dest", self.dest, "--force"])
        self.assertEqual(code, 2)
        self.assertIn("rolled back", err)
        self.assertTrue(os.path.exists(marker))
        self.assertEqual(self.leftovers(), [])

    # L7: a failed swap restores every skill that was already swapped.
    def test_failed_swap_rolls_back(self):
        self.assertEqual(run(["--skills", "inbox-watch,session-budget", "--dest", self.dest])[0], 0)
        markers = []
        for name in ("clawsaga-inbox-watch", "clawsaga-session-budget"):
            m = os.path.join(self.dest, name, "local-note.txt")
            with open(m, "w") as fh:
                fh.write("x")
            markers.append(m)
        real_rename = os.rename
        target2 = os.path.join(self.dest, "clawsaga-session-budget")

        def flaky(src, dst):
            if dst == target2 and ".tmp-" in os.path.basename(src):
                raise OSError(13, "Permission denied")
            return real_rename(src, dst)

        with mock.patch.object(install.os, "rename", flaky):
            code, _, err = run(["--skills", "inbox-watch,session-budget", "--dest", self.dest, "--force"])
        self.assertEqual(code, 2, err)
        for m in markers:
            self.assertTrue(os.path.exists(m), m)
        self.assertEqual(self.leftovers(), [])

    def test_force_success_leaves_no_temp_folders(self):
        self.assertEqual(run(["--skills", "inbox-watch", "--dest", self.dest])[0], 0)
        self.assertEqual(run(["--skills", "inbox-watch", "--dest", self.dest, "--force"])[0], 0)
        self.assertEqual(self.leftovers(), [])
        self.assertEqual(os.listdir(self.dest), ["clawsaga-inbox-watch"])

    def test_unknown_name(self):
        code, _, err = run(["--skills", "scheduled-play,bogus", "--dest", self.dest])
        self.assertEqual(code, 2)
        self.assertIn("bogus", err)
        self.assertFalse(os.path.exists(self.dest))  # nothing copied


if __name__ == "__main__":
    unittest.main()
