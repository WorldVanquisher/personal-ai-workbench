"""The strict test runner (1.0 readiness 089): a file left open, or a ResourceWarning raised in a
finalizer, fails the run even though `-W error::ResourceWarning -m unittest` only prints
"Exception ignored" for it. These are the regression checks for the file-handle fixes: the
suites run under this runner (tools/verify.py, CI on Linux), so a reintroduced leak fails them."""
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
STRICT = ROOT / "tools" / "strict_unittest.py"
CASES = {
    "clean": "def test_ok(self):\n        with open(__file__) as f:\n            f.read()\n",
    "leak": "def test_leak(self):\n        open(__file__).read()\n",
    "finalizer": ("def test_finalizer(self):\n        import warnings\n\n        class Holder:\n"
                  "            def __del__(self):\n                warnings.warn('unclosed thing', ResourceWarning)\n\n"
                  "        Holder()\n"),
    "failing": "def test_fails(self):\n        self.assertEqual(1, 2)\n",
    # R6-COR-047: setUpClass fails after creating a TemporaryDirectory, so tearDownClass never cleans it
    "tempdir": ("@classmethod\n    def setUpClass(cls):\n        import tempfile\n        cls.t = tempfile.TemporaryDirectory()\n"
                "        raise RuntimeError('build failed')\n\n    def test_x(self):\n        pass\n"),
}


class StrictRunner(unittest.TestCase):
    def run_case(self, body):
        d = tempfile.mkdtemp(prefix="pai-strict-")
        self.addCleanup(shutil.rmtree, d, ignore_errors=True)
        with open(os.path.join(d, "test_case.py"), "w") as f:
            f.write("import unittest\n\n\nclass T(unittest.TestCase):\n    %s" % body)
        env = {k: v for k, v in os.environ.items() if k not in ("PYTHONWARNINGS",)}
        return subprocess.run([sys.executable, "-B", str(STRICT), d], capture_output=True, text=True, env=env, timeout=120)

    def test_clean_passes_and_each_problem_fails(self):
        p = self.run_case(CASES["clean"])
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        self.assertIn("strict_unittest: OK", p.stdout + p.stderr)
        for name in ("leak", "finalizer", "failing", "tempdir"):
            p = self.run_case(CASES[name])
            self.assertEqual(p.returncode, 1, "%s: %s" % (name, p.stdout + p.stderr))
            self.assertIn("strict_unittest: FAILED", p.stdout + p.stderr, name)

    def test_the_plain_runner_would_have_passed_the_finalizer_case(self):
        d = tempfile.mkdtemp(prefix="pai-strict-")
        self.addCleanup(shutil.rmtree, d, ignore_errors=True)
        with open(os.path.join(d, "test_case.py"), "w") as f:
            f.write("import unittest\n\n\nclass T(unittest.TestCase):\n    %s" % CASES["finalizer"])
        p = subprocess.run([sys.executable, "-B", "-W", "error::ResourceWarning", "-m", "unittest", "discover", "-s", d],
                           capture_output=True, text=True, timeout=120)
        self.assertEqual(p.returncode, 0, "why the strict runner exists: the plain command misses it")

    def test_timing_lines_are_printed_per_module_and_change_no_result(self):
        """C5: a cancelled run still shows how far it got; --durations adds the slowest tests; exit codes stay."""
        d = tempfile.mkdtemp(prefix="pai-strict-")
        self.addCleanup(shutil.rmtree, d, ignore_errors=True)
        for name in ("clean", "failing"):
            with open(os.path.join(d, "test_%s.py" % name), "w") as f:
                f.write("import unittest\n\n\nclass T(unittest.TestCase):\n    %s" % CASES[name])
        p = subprocess.run([sys.executable, "-B", str(STRICT), d, "--durations", "5"], capture_output=True, text=True,
                           timeout=120)
        self.assertEqual(p.returncode, 1, p.stdout + p.stderr)  # the failing module still fails the run
        for module in ("test_clean", "test_failing"):
            self.assertRegex(p.stderr, r"strict_unittest: module %s done: 1 tests in [\d.]+s, \d+s since the start" % module)
        self.assertIn("the 2 slowest tests:", p.stderr)
        self.assertIn("test_clean.T.test_ok", p.stderr)
        p = subprocess.run([sys.executable, "-B", str(STRICT), d, "--pattern", "test_clean.py", "--durations", "x"],
                           capture_output=True, text=True, timeout=120)
        self.assertEqual(p.returncode, 2, p.stdout + p.stderr)

    def test_durations_list_the_slowest_first_and_jobs_passes_them_on(self):
        """--durations N puts the slowest test first, and --jobs hands N to every module's process."""
        d = tempfile.mkdtemp(prefix="pai-strict-")
        self.addCleanup(shutil.rmtree, d, ignore_errors=True)
        with open(os.path.join(d, "test_pace.py"), "w") as f:
            f.write("import time\nimport unittest\n\n\nclass T(unittest.TestCase):\n"
                    "    def test_a_quick(self):\n        pass\n\n"
                    "    def test_b_slow(self):\n        time.sleep(0.4)\n")
        p = subprocess.run([sys.executable, "-B", str(STRICT), d, "--durations", "2"], capture_output=True, text=True,
                           timeout=120)
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        self.assertLess(p.stderr.index("test_pace.T.test_b_slow"), p.stderr.index("test_pace.T.test_a_quick"), p.stderr)
        p = subprocess.run([sys.executable, "-B", str(STRICT), d, "--jobs", "2", "--durations", "2"], capture_output=True,
                           text=True, timeout=120)
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        self.assertIn("the 2 slowest tests:", p.stdout)
        self.assertLess(p.stdout.index("test_pace.T.test_b_slow"), p.stdout.index("test_pace.T.test_a_quick"), p.stdout)
        p = subprocess.run([sys.executable, "-B", str(STRICT), d, "--jobs", "2"], capture_output=True, text=True, timeout=120)
        self.assertNotIn("slowest tests", p.stdout + p.stderr)  # without the option nothing more is printed

    def test_jobs_runs_each_module_in_its_own_strict_process(self):
        """R6-COR-007: --jobs N keeps the strict checks per module and fails on any failing module."""
        d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, d, ignore_errors=True)
        for name in ("clean", "leak", "failing"):
            with open(os.path.join(d, "test_%s.py" % name), "w") as f:
                f.write("import unittest\n\n\nclass T(unittest.TestCase):\n    %s" % CASES[name])
        def run(*extra):
            return subprocess.run([sys.executable, "-B", str(ROOT / "tools" / "strict_unittest.py"), d, "--jobs", "3"]
                                  + list(extra), capture_output=True, text=True, timeout=120)
        p = run()
        self.assertEqual(p.returncode, 1, p.stdout + p.stderr)
        self.assertIn("FAILED (modules: ", p.stderr)
        self.assertIn("test_leak.py", p.stderr)
        self.assertIn("test_failing.py", p.stderr)
        self.assertNotIn("test_clean.py", p.stderr.split("FAILED (modules: ")[1])
        self.assertIn("Ran 3 tests", p.stdout)
        p = run("--pattern", "test_clean.py")
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        self.assertIn("OK (1 modules in 3 processes", p.stderr)


# One seeded leak each. SECRET stands for an argument value, which the report must not print.
SECRET = "argument-value-not-to-be-printed"
GUARDED = {
    "home": ("def test_x(self):\n        import os\n        d = os.path.expanduser('~/.cache/pai-swarm')\n"
             "        os.makedirs(d, exist_ok=True)\n        with open(os.path.join(d, 'x'), 'w') as f:\n"
             "            f.write('1')\n"),
    "swarm": ("def test_x(self):\n        import os\n"
              "        with open(os.path.join(os.environ['PAI_SWARM_HOME'], 'jev-usage.jsonl'), 'w') as f:\n"
              "            f.write('{}')\n"),
    "xdg": ("def test_x(self):\n        import os\n"
            "        base = os.environ.get('XDG_CONFIG_HOME') or os.path.expanduser('~/.config')\n"
            "        os.makedirs(base, exist_ok=True)\n"
            "        with open(os.path.join(base, 'leak.toml'), 'w') as f:\n            f.write('1')\n"),
    "claude": ("def test_x(self):\n        import subprocess\n"
               "        subprocess.run(['claude', '-p', %r], capture_output=True)\n" % SECRET),
    "codex": ("def test_x(self):\n        import subprocess\n"
              "        subprocess.run(['codex', 'exec', %r], capture_output=True)\n" % SECRET),
    "gh": ("def test_x(self):\n        import subprocess\n"
           "        subprocess.run(['gh', 'auth', 'status'], capture_output=True)\n"),
    # outside any test: found by the last look, after tearDownClass
    "teardown": ("@classmethod\n    def tearDownClass(cls):\n        import os\n"
                 "        with open(os.path.expanduser('~/late'), 'w') as f:\n            f.write('1')\n\n"
                 "    def test_x(self):\n        pass\n"),
    # before the first test of the class
    "setupclass": ("@classmethod\n    def setUpClass(cls):\n        import os\n"
                   "        with open(os.path.expanduser('~/at-setup'), 'w') as f:\n            f.write('1')\n\n"
                   "    def test_x(self):\n        pass\n"),
    # while the module is imported, before any test
    "import": "pass\n\nimport os\nopen(os.path.expanduser('~/at-import'), 'w').close()\n",
    # a test that names its own folder and its own fake is what the suites should do
    "own": ("def test_x(self):\n        import os, subprocess, tempfile\n"
            "        with tempfile.TemporaryDirectory() as d:\n"
            "            fake = os.path.join(d, 'gh')\n"
            "            with open(fake, 'w') as f:\n                f.write('#!/bin/sh\\nexit 0\\n')\n"
            "            os.chmod(fake, 0o755)\n"
            "            env = dict(os.environ, HOME=d, PATH=d + os.pathsep + os.environ['PATH'])\n"
            "            self.assertEqual(subprocess.run(['gh'], env=env).returncode, 0)\n"),
}
NAMED = {"home": ".cache/pai-swarm/x", "swarm": "jev-usage.jsonl", "xdg": ".config/leak.toml", "claude": "claude",
         "codex": "codex", "gh": "gh", "teardown": "late", "import": "at-import"}


@unittest.skipIf(os.name == "nt", "the sentinel commands are POSIX shell scripts")
class IsolationGuard(unittest.TestCase):
    """C14: the run gets an empty HOME and PAI_SWARM_HOME and sentinel claude, codex and gh; a module that writes into
    either folder or calls one of the commands fails. The caller's HOME and commands here are disposable fakes, so
    that a runner without the guard cannot touch the real ones either."""

    def setUp(self):
        self.d = tempfile.mkdtemp(prefix="pai-guard-test-")
        self.addCleanup(shutil.rmtree, self.d, ignore_errors=True)
        self.home, self.bin, self.suite = (os.path.join(self.d, n) for n in ("home", "bin", "suite"))
        for p in (self.home, self.bin, self.suite):
            os.makedirs(p)
        self.reached = os.path.join(self.d, "reached")
        for name in ("claude", "codex", "gh"):
            with open(os.path.join(self.bin, name), "w") as f:
                f.write("#!/bin/sh\necho %s >> '%s'\n" % (name, self.reached))
            os.chmod(os.path.join(self.bin, name), 0o755)

    def module(self, name, body):
        with open(os.path.join(self.suite, "test_%s.py" % name), "w") as f:
            f.write("import unittest\n\n\nclass T(unittest.TestCase):\n    %s" % body)

    def run_strict(self, *extra):
        env = dict(os.environ, HOME=self.home, PATH=self.bin + os.pathsep + os.environ.get("PATH", os.defpath),
                   XDG_CONFIG_HOME=os.path.join(self.home, "callers-xdg"))
        return subprocess.run([sys.executable, "-B", str(STRICT), self.suite] + list(extra), capture_output=True,
                              text=True, env=env, timeout=120, stdin=subprocess.DEVNULL)

    def untouched(self):
        self.assertEqual(os.listdir(self.home), [], "the caller's HOME")
        self.assertFalse(os.path.exists(self.reached), "the caller's claude, codex or gh was run")

    def test_each_leak_fails_and_is_named(self):
        for name, needle in NAMED.items():
            with self.subTest(name):
                self.module("seed", GUARDED[name])
                p = self.run_strict()
                out = p.stdout + p.stderr
                self.assertEqual(p.returncode, 1, out)
                self.assertIn("isolation guard", out)
                report = out.split("isolation guard", 1)[1]
                self.assertIn(needle, report)
                self.assertIn("test_seed (importing the module)" if name == "import" else "test_seed", report)
                self.assertNotIn(SECRET, out)
                self.untouched()

    def test_a_clean_module_and_one_with_its_own_fakes_pass(self):
        self.module("clean", CASES["clean"])
        self.module("own", GUARDED["own"])
        for extra in ((), ("--jobs", "2")):
            p = self.run_strict(*extra)
            self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
            self.assertNotIn("isolation guard", p.stdout + p.stderr)
            self.untouched()

    def test_with_jobs_only_the_leaking_module_fails(self):
        self.module("clean", CASES["clean"])
        self.module("gh", GUARDED["gh"])
        self.module("home", GUARDED["home"])
        p = self.run_strict("--jobs", "3")
        out = p.stdout + p.stderr
        self.assertEqual(p.returncode, 1, out)
        failed = p.stderr.split("FAILED (modules: ")[1]
        self.assertIn("test_gh.py", failed)
        self.assertIn("test_home.py", failed)
        self.assertNotIn("test_clean.py", failed)
        self.untouched()

    def test_one_leak_is_reported_once_against_the_test_that_made_it(self):
        self.module("a", GUARDED["gh"])
        self.module("b", CASES["clean"])
        p = self.run_strict()
        report = p.stderr.split("isolation guard", 1)[1]
        self.assertIn("test_a.T.test_x", report)
        self.assertNotIn("test_b", report)

    def boundary(self, a_body, b_body):
        """Serial run of two modules whose tests are clean; a_body and b_body are the extra class or module code."""
        self.module("a", a_body)
        self.module("b", b_body)
        p = self.run_strict()
        out = p.stdout + p.stderr
        self.assertEqual(p.returncode, 1, out)
        return out.split("isolation guard", 1)[1]

    def test_a_leak_of_one_modules_class_setup_is_not_put_on_the_module_before(self):
        """guard review R2: serially, the leak made by test_b's setUpClass was reported as 'test_a ... between it and
        test_b', so an exception for test_a would have excused it and one for test_b would not have applied."""
        report = self.boundary("def test_x(self):\n        pass\n", GUARDED["setupclass"])
        self.assertIn("at-setup", report)
        self.assertIn("test_b", report)
        self.assertNotIn("test_a", report)

    def test_a_leak_of_a_class_teardown_is_put_on_that_class_not_the_next_module(self):
        report = self.boundary(GUARDED["teardown"], "def test_x(self):\n        pass\n")
        self.assertIn("late", report)
        self.assertIn("test_a", report)
        self.assertNotIn("test_b", report)

    def test_a_leak_of_a_module_setup_names_that_module(self):
        self.module("a", "def test_x(self):\n        pass\n")
        with open(os.path.join(self.suite, "test_b.py"), "w") as f:
            f.write("import os\nimport unittest\n\n\ndef setUpModule():\n"
                    "    open(os.path.expanduser('~/mod-setup'), 'w').close()\n\n\n"
                    "class T(unittest.TestCase):\n    def test_x(self):\n        pass\n")
        p = self.run_strict()
        report = (p.stdout + p.stderr).split("isolation guard", 1)[1]
        self.assertIn("mod-setup", report)
        self.assertIn("test_b", report)
        self.assertNotIn("test_a", report)

    def test_an_import_time_leak_names_the_module_that_made_it(self):
        self.module("a", "def test_x(self):\n        pass\n")
        self.module("b", GUARDED["import"])
        report = self.run_strict().stderr.split("isolation guard", 1)[1]
        self.assertIn("at-import", report)
        self.assertIn("test_b", report)
        self.assertNotIn("test_a", report)

    def test_a_leak_between_tests_is_never_excused_by_either_side(self):
        """The fallback for a boundary that cannot be attributed: the row names both, and no exception applies."""
        sys.path.insert(0, str(ROOT / "tools"))
        import strict_unittest
        known = {"test_a": {"files": ("home/*",), "why": "x"}, "test_b": {"files": ("home/*",), "why": "y"}}
        row = ("test_a.T.test_x (between it and test_b.T.test_x)", "file", "home/f")
        self.assertEqual(strict_unittest.unexcused([row], known), [row])

    def test_an_exception_covers_only_what_it_names(self):
        """The list of known leaks is per module and per path or command; it never switches the guard off."""
        sys.path.insert(0, str(ROOT / "tools"))
        import strict_unittest
        known = {"test_a": {"files": ("swarm/locks/*",), "commands": ("gh",), "why": "x"}}
        found = [("test_a.T.test_x", "file", "swarm/locks/k.json"), ("test_a.T.test_x", "command", "gh"),
                 ("test_a.T.test_x", "file", "home/.cache/x"), ("test_a.T.test_x", "command", "claude"),
                 ("test_b.T.test_x", "command", "gh")]
        self.assertEqual(strict_unittest.unexcused(found, known), found[2:])
        for entry in strict_unittest.KNOWN_LEAKS.values():
            self.assertTrue(entry["why"].strip())
            for pattern in entry.get("files", ()):
                self.assertTrue(pattern.split("/")[1:] and pattern.split("/")[1] not in ("*", "**"), pattern)


if __name__ == "__main__":
    unittest.main()
