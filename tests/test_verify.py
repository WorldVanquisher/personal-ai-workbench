"""tools/verify.py: a missing prerequisite is SKIPPED with its name, never FAIL (R6-COR-005),
and every step says whether CI runs it too (R6-COR-006)."""
import os
import stat
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "tools"))
import verify  # noqa: E402

FAKE_PY = """#!/bin/sh
# A python3 without pip (the owner's WSL host, 2026-11-22): `-m pip` fails, the rest works.
for a in "$@"; do [ "$a" = pip ] && { echo "No module named pip" >&2; exit 1; }; done
exec %s "$@"
"""


@unittest.skipIf(os.name == "nt", "a POSIX shell script stands in for python")
class PackagePrerequisites(unittest.TestCase):
    def fake_python(self):
        d = tempfile.mkdtemp(prefix="pai-verify-")
        self.addCleanup(__import__("shutil").rmtree, d, ignore_errors=True)
        path = os.path.join(d, "python3")
        with open(path, "w") as f:
            f.write(FAKE_PY % sys.executable)
        os.chmod(path, os.stat(path).st_mode | stat.S_IXUSR)
        return path

    def test_no_pip_is_named_as_missing(self):
        lacking = verify.package_missing(python=self.fake_python(), setuptools_dir=None)
        self.assertTrue(any(x.startswith("pip ") for x in lacking), lacking)

    def test_a_missing_interpreter_lacks_everything(self):
        lacking = verify.package_missing(python="/nonexistent/python3")
        self.assertEqual(len(lacking), 3, lacking)

    def test_setuptools_dir_is_checked_not_imported(self):
        with tempfile.TemporaryDirectory() as d:
            lacking = verify.package_missing(setuptools_dir=d)
        self.assertIn("setuptools in %s" % d, lacking)


class CiCoverage(unittest.TestCase):
    """The workflow, read as text, runs the suites that used to be local-only (R6-COR-001/002)."""

    def setUp(self):
        self.runs = verify.ci_runs(ROOT)

    def test_workbench_and_headless_run_in_ci(self):
        for step in ("core", "workbench", "headless", "archives", "bundle", "doc-check"):
            self.assertEqual(verify.ci_covers(step, self.runs), "yes", step)

    def test_doc_check_runs_with_the_schema(self):  # R6-COR-079
        cmd = verify.doc_check_cmd(ROOT)
        self.assertEqual(cmd[1:], ["--schema", os.path.join(ROOT, "docs", "frontmatter.schema.json")])
        with tempfile.TemporaryDirectory() as d:
            self.assertIsNone(verify.doc_check_cmd(d))
            os.makedirs(os.path.join(d, "tools"))
            open(os.path.join(d, "tools", "doc_check.py"), "w").close()
            self.assertEqual(verify.doc_check_cmd(d), [os.path.join(d, "tools", "doc_check.py")], "no schema: no flag")

    def test_the_doc_check_step_in_ci_uses_the_schema(self):  # R6-COR-079
        self.assertIn("doc_check.py --schema docs/frontmatter.schema.json", self.runs)

    def test_local_only_steps_say_so(self):
        for step in ("quickstart", "console", "path-zsh", "no-such-step"):
            self.assertEqual(verify.ci_covers(step, self.runs), "no", step)

    def test_the_workbench_job_installs_tmux_and_sets_a_test_identity(self):
        with open(os.path.join(ROOT, ".github", "workflows", "ci.yml"), encoding="utf-8") as f:
            text = f.read()
        job = text.split("\n  workbench:\n", 1)[1].split("\n  userspace:\n", 1)[0]
        self.assertIn("apt-get install -y -qq tmux", job)
        # an unrelated apt source failing must not fail the step; the install and tmux -V still gate it
        self.assertRegex(job, r"apt-get update -qq \|\| sudo apt-get update -qq \|\| echo")
        self.assertNotIn("continue-on-error", job)
        # the order is read from the command lines (the comment above them mentions the update too), and the
        # install itself must stay a hard failure: no "|| true", no "; true"
        lines = [l.strip() for l in job.splitlines() if not l.strip().startswith("#")]
        upd = [i for i, l in enumerate(lines) if l.startswith("sudo apt-get update")]
        ins = [i for i, l in enumerate(lines) if l.startswith("sudo apt-get install")]
        tv = [i for i, l in enumerate(lines) if l == "tmux -V"]
        self.assertEqual((len(upd), len(ins), len(tv)), (1, 1, 1))
        self.assertLess(upd[0], ins[0])
        self.assertLess(ins[0], tv[0])
        self.assertEqual(lines[ins[0]], "sudo apt-get install -y -qq tmux > /dev/null")
        for k in ("GIT_AUTHOR_NAME", "GIT_AUTHOR_EMAIL", "GIT_COMMITTER_NAME", "GIT_COMMITTER_EMAIL"):
            self.assertIn(k + ":", job)
        self.assertIn("example.invalid", job)
        self.assertNotIn("\t", job, "YAML indentation is spaces only")
        self.assertIn("python -B tools/strict_unittest.py swarm/tests", job)
        self.assertIn("bash swarm/tests/run_tests.sh", job)

    def test_comments_do_not_count_as_coverage(self):
        with tempfile.TemporaryDirectory() as d:
            os.makedirs(os.path.join(d, ".github", "workflows"))
            with open(os.path.join(d, ".github", "workflows", "x.yml"), "w") as f:
                f.write("# runs console_walkthrough.py one day\njobs:\n  a:\n    steps:\n      - run: echo hi  # package_check.py\n")
            runs = verify.ci_runs(d)
        self.assertEqual(verify.ci_covers("console", runs), "no")
        self.assertEqual(verify.ci_covers("package", runs), "no")


class LogNames(unittest.TestCase):
    """A test folder below the top level gives a step name with slashes; its log must still be one file."""

    def test_a_nested_test_folder_gets_a_flat_log_name(self):
        name = verify.log_name("tests:docs/benchmarks/holdout")
        self.assertNotIn("/", name)
        self.assertNotIn("\\", name)
        self.assertNotIn(":", name)
        self.assertTrue(name.endswith(".log"))

    def test_plain_step_names_keep_their_name(self):
        self.assertEqual(verify.log_name("core"), "core.log")
        self.assertEqual(verify.log_name("doc-check"), "doc-check.log")

    def test_different_folders_get_different_logs(self):
        self.assertNotEqual(verify.log_name("tests:a/b"), verify.log_name("tests:a_b"))


class TmuxSocketLength(unittest.TestCase):
    """R6-FIN-007 (round NOTES-FOR-core cp-K): a long --work makes tmux's socket path too long."""

    def test_the_limit_is_107_bytes(self):
        tail = "/tmp/tmux-1000/default"
        ok = "/" + "w" * (107 - len(tail) - 1)
        self.assertEqual(len(ok + tail), 107)
        self.assertIsNone(verify.tmux_socket_warning(ok, uid=1000))
        msg = verify.tmux_socket_warning(ok + "x", uid=1000)
        self.assertIn("108 bytes (at most 107)", msg)
        self.assertIn('"no window"', msg)

    def test_main_warns_before_it_creates_anything(self):
        import contextlib
        import io
        from unittest import mock
        work = os.path.join(tempfile.gettempdir(), "pai-verify-never-created-" + "w" * 100)
        err = io.StringIO()
        with mock.patch.object(verify, "groups", return_value={}), \
                mock.patch.object(verify.os, "makedirs", side_effect=SystemExit(9)) as mk:
            with contextlib.redirect_stderr(err), self.assertRaises(SystemExit):
                verify.main(["--work", work])
        self.assertIn("WARNING: --work is too long for tmux", err.getvalue())
        self.assertEqual(mk.call_count, 1, "the warning comes before the first folder is made")
        self.assertFalse(os.path.exists(work))


@unittest.skipIf(os.name == "nt", "the sentinel commands are POSIX shell scripts")
class GuardedSteps(unittest.TestCase):
    """C14: every verify step runs behind the same isolation guard as the suites, so the steps that are plain scripts
    (headless, onboarding, console, ...) cannot write the user's HOME or reach a real claude, codex or gh either."""

    def run_step(self, code):
        with tempfile.TemporaryDirectory(prefix="pai-verify-guard-") as d:
            home, log = os.path.join(d, "home"), os.path.join(d, "log")
            os.makedirs(home)
            env = dict(os.environ, HOME=home)
            with open(log, "w") as f:
                rc = verify.run_guarded([sys.executable, "-B", "-c", code], ROOT, env, f, 60)
            with open(log) as f:
                out = f.read()
            self.assertEqual(os.listdir(home), [])
        return rc, out

    def test_a_clean_step_keeps_its_exit_code(self):
        self.assertEqual(self.run_step("pass")[0], 0)
        self.assertEqual(self.run_step("raise SystemExit(3)")[0], 3)

    def test_a_step_that_leaks_fails_even_when_it_exits_zero(self):
        rc, out = self.run_step("import os, subprocess; open(os.path.expanduser('~/leak'), 'w').close(); "
                                "subprocess.run(['gh', 'auth', 'status'], capture_output=True)")
        self.assertNotEqual(rc, 0, out)
        report = out.split("isolation guard", 1)[1]
        self.assertIn("leak", report)
        self.assertIn("gh", report)
        self.assertNotIn("auth", report)


if __name__ == "__main__":
    unittest.main()
