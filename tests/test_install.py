import contextlib
import importlib.util
import io
import os
import tempfile
import unittest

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

    def test_unknown_name(self):
        code, _, err = run(["--skills", "scheduled-play,bogus", "--dest", self.dest])
        self.assertEqual(code, 2)
        self.assertIn("bogus", err)
        self.assertFalse(os.path.exists(self.dest))  # nothing copied


if __name__ == "__main__":
    unittest.main()
