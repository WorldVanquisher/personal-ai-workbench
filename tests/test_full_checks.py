"""tools/full_checks.py: the release checks on a `git archive` copy of one commit, in a clean environment.

Every case builds a throwaway repository whose tools are stubs, so no real suite runs here."""
import hashlib
import importlib.util
import json
import os
import shutil
import signal
import subprocess
import sys
import tempfile
import time
import unittest
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TOOL = os.path.join(ROOT, "tools", "full_checks.py")

STEPS = ["publish-check", "verify", "strict-tests", "strict-workbench", "nogit-tests", "env-matrix", "inventory", "unittests",
         "smoke", "rehearsal", "doc-check", "diff-check"]

# A stub tool: says how it was called, then does what the environment-free control files in the tree ask.
STUB = """import os, sys, time
name = os.path.basename(sys.argv[0])
print("STUB", name, " ".join(sys.argv[1:]))
print("CWD", os.getcwd())
print("ENVKEYS", " ".join(sorted(os.environ)))
print("HOMEDIR", os.environ.get("HOME"))
ctl = os.path.join("ctl", name)
if os.path.exists(ctl):
    exec(open(ctl).read())
"""
STUB_SH = """#!/usr/bin/env bash
echo "STUB real_agent_smoke.sh $*"
echo "result: all checks passed (fake agent)"
"""
TREE_TEST = """import os, shutil, unittest


class T(unittest.TestCase):
    def test_path(self):
        found = [t for t in ("git", "tmux", "gh", "uv", "uvx") if shutil.which(t)]
        print("NOGIT-PATH-FOUND=%s PYTHON=%s EXTRA=%s" % (found, bool(shutil.which("python3")),
                                                          bool(shutil.which("extratool"))))
        self.assertEqual(found, [])
"""

# env-matrix probes: test modules that print how they were called, and fail in exactly one of the three environments
PROBE = """import os, shutil, signal, sys, unittest


class T(unittest.TestCase):
    def test_probe(self):
        ign = lambda n: signal.getsignal(getattr(signal, n)) == signal.SIG_IGN
        print("PROBE hup=%s int=%s quit=%s tty=%s tmpdir=%s git=%s" % (
            ign("SIGHUP"), ign("SIGINT"), ign("SIGQUIT"), sys.stdout.isatty(), os.environ.get("TMPDIR"),
            bool(shutil.which("git"))))
"""
NEEDS_HUP = """import signal, unittest


class T(unittest.TestCase):
    def test_sighup_acts(self):
        self.assertNotEqual(signal.getsignal(signal.SIGHUP), signal.SIG_IGN, "the caller ignored SIGHUP")
"""
NEEDS_TMPDIR = """import os, unittest


class T(unittest.TestCase):
    def test_default_tmpdir(self):
        self.assertIsNone(os.environ.get("TMPDIR"), "the caller set TMPDIR")
"""
NEEDS_GIT = """import subprocess, unittest


class T(unittest.TestCase):
    def test_git(self):
        subprocess.run(["git", "--version"], check=True, capture_output=True)
"""


def clean_python_runs():
    try:
        return subprocess.run([sys.executable, "-c", ""], env={}, capture_output=True).returncode == 0
    except OSError:
        return False


@unittest.skipIf(os.name == "nt", "full_checks.py runs the release checks on a POSIX machine")
@unittest.skipUnless(shutil.which("git") and shutil.which("bash"), "needs git and bash")
@unittest.skipUnless(clean_python_runs(), "this python does not start with an empty environment")
class FullChecks(unittest.TestCase):
    def setUp(self):
        self.tmp = os.path.realpath(tempfile.mkdtemp(prefix="pai-fc-"))
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.repo = os.path.join(self.tmp, "repo")
        self.home = os.path.join(self.tmp, "userhome")
        os.makedirs(self.home)
        self.bin = self.tool_dir("bin", ("git", "bash"), fakes=("tmux",))
        self.git_env = dict(os.environ, HOME=self.home, GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_COUNT="2",
                            GIT_CONFIG_KEY_0="maintenance.auto", GIT_CONFIG_VALUE_0="false", GIT_CONFIG_KEY_1="gc.auto",
                            GIT_CONFIG_VALUE_1="0",
                            GIT_AUTHOR_NAME="t", GIT_AUTHOR_EMAIL="t@example.invalid", GIT_COMMITTER_NAME="t",
                            GIT_COMMITTER_EMAIL="t@example.invalid")
        os.makedirs(self.repo)
        self.git("init", "-q", "-b", "main")
        files = {"swarm/publish_check.py": STUB, "tools/verify.py": STUB, "tools/strict_unittest.py": STUB,
                 "tools/command_inventory.py": STUB, "tools/doc_check.py": STUB,
                 "tools/worktree_rehearsal.py": STUB, "tools/real_agent_smoke.sh": STUB_SH,
                 "docs/frontmatter.schema.json": "{}\n", "tests/test_tree.py": TREE_TEST,
                 "swarm/tests/test_other.py": "import unittest\n\n\nclass T(unittest.TestCase):\n"
                                              "    def test_ok(self):\n        pass\n",
                 "README.md": "base\n"}
        self.base = self.commit(files, "base")
        self.ref = self.commit({"README.md": "changed\n"}, "change")

    # -- helpers
    def tool_dir(self, name, tools, fakes=()):
        d = os.path.join(self.tmp, name)
        os.makedirs(d)
        os.symlink(sys.executable, os.path.join(d, "python3"))
        for t in tools:
            os.symlink(shutil.which(t), os.path.join(d, t))
        for t in fakes:
            with open(os.path.join(d, t), "w") as f:
                f.write("#!/bin/sh\nexit 0\n")
            os.chmod(os.path.join(d, t), 0o755)
        return d

    def git(self, *args):
        p = subprocess.run(["git", "-C", self.repo] + list(args), env=self.git_env, capture_output=True, text=True)
        self.assertEqual(p.returncode, 0, p.stderr)
        return p.stdout.strip()

    def write(self, rel, text):
        path = os.path.join(self.repo, rel)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w") as f:
            f.write(text)

    def commit(self, files, message):
        for rel, text in files.items():
            self.write(rel, text)
        self.git("add", "-A")
        self.git("commit", "-q", "-m", message)
        return self.git("rev-parse", "HEAD")

    def control(self, tool, code):
        self.ref = self.commit({"ctl/" + tool: code}, "control " + tool)

    @staticmethod
    def default_signals_then(preexec):
        """A child that starts with default signals, whatever the caller of the tests ignored (nohup, a
        background shell ignore SIGHUP/SIGQUIT/SIGINT); then only what the test asks for is ignored."""
        def start():
            for name in ("SIGHUP", "SIGINT", "SIGQUIT", "SIGTERM"):
                signal.signal(getattr(signal, name), signal.SIG_DFL)
            if preexec:
                preexec()
        return start

    def run_checks(self, *extra, path=None, env=None, work=None, base=None, ref=None, preexec=None):
        self.work = work or os.path.join(self.tmp, "w%d" % len(os.listdir(self.tmp)))
        argv = [sys.executable, "-B", TOOL, "--repo", self.repo, "--base", base or self.base, "--ref",
                ref or self.ref, "--work", self.work, "--path", path or self.bin] + list(extra)
        return subprocess.run(argv, env=dict(os.environ, HOME=self.home, **(env or {})), capture_output=True,
                              text=True, stdin=subprocess.DEVNULL, timeout=120,
                              preexec_fn=self.default_signals_then(preexec))

    def report(self):
        with open(os.path.join(self.work, "report.json")) as f:
            return {s["step"]: s for s in json.load(f)["steps"]}

    def log(self, step):
        with open(os.path.join(self.work, "logs", step + ".log")) as f:
            return f.read()

    def results(self):
        return {k: v["result"] for k, v in self.report().items()}

    def tmux_bin(self):
        return self.tool_dir("bin-tmux", ("git", "bash"), fakes=("tmux", "gh", "uv", "uvx", "extratool"))

    # -- cases
    def test_all_twelve_steps_in_order(self):
        p = self.run_checks("--tests", "tests.test_tree", path=self.tmux_bin())
        # unittests runs tests.test_tree with the normal PATH, where git is present, so that one fails
        self.assertEqual(list(self.report()), STEPS, p.stdout + p.stderr)
        want = {s: "PASS" for s in STEPS}
        want["unittests"] = "FAIL"
        want["env-matrix"] = "SKIPPED"  # the range changed no test module
        self.assertEqual(self.results(), want, p.stdout + p.stderr)
        self.assertEqual(p.returncode, 1)
        sha, base = self.ref, self.base
        self.assertIn("--range %s..%s" % (base, sha), self.log("publish-check"))
        self.assertIn("verify.py --work ", self.log("verify"))
        self.assertIn("strict_unittest.py tests\n", self.log("strict-tests"))
        self.assertIn("strict_unittest.py swarm/tests --jobs 4", self.log("strict-workbench"))
        self.assertIn("command_inventory.py --check-examples", self.log("inventory"))
        self.assertIn("real_agent_smoke.sh --fake", self.log("smoke"))
        self.assertIn("worktree_rehearsal.py --publish --dir ", self.log("rehearsal"))
        self.assertIn("doc_check.py --schema docs/frontmatter.schema.json", self.log("doc-check"))

    def test_without_modules_unittests_is_skipped_and_the_rest_passes(self):
        p = self.run_checks("--tests", "swarm.tests.test_other")
        self.assertEqual(self.results()["unittests"], "PASS", p.stdout + p.stderr)
        p = self.run_checks()
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        self.assertEqual(self.report()["unittests"]["result"], "SKIPPED")
        self.assertIn("--tests", self.report()["unittests"]["detail"])
        self.assertIn("10 passed, 0 failed, 2 skipped", p.stdout)

    def test_one_failing_step_fails_the_run_and_the_others_still_run(self):
        self.control("verify.py", "print('verify: 9 passed, 1 failed, 0 skipped'); sys.exit(1)")
        p = self.run_checks()
        self.assertEqual(p.returncode, 1, p.stdout + p.stderr)
        res = self.results()
        self.assertEqual(res.pop("verify"), "FAIL")
        self.assertEqual(res.pop("unittests"), "SKIPPED")
        self.assertEqual(res.pop("env-matrix"), "SKIPPED")
        self.assertEqual(set(res.values()), {"PASS"})
        self.assertRegex(p.stdout, r"FAIL\s+verify\s.*exit 1.*verify: 9 passed, 1 failed, 0 skipped")

    def test_the_summary_of_the_parallel_run_is_its_own_last_lines(self):
        module = "==== test_a.py: OK (1s)\\nstrict_unittest: OK (no failed test, no leaked resource)\\n\\nOK\\n"
        self.control("strict_unittest.py", "if '--jobs' in sys.argv:\n    sys.stdout.write('%s')\n" % module)
        self.run_checks("--only", "strict-workbench")
        self.assertEqual(self.report()["strict-workbench"]["detail"], "")  # one module's line is not the result
        self.control("strict_unittest.py", "if '--jobs' in sys.argv:\n    sys.stdout.write('%s' 'Ran 7 tests in 1.0s"
                     "\\nslowest modules: x\\nstrict_unittest: OK (2 modules in 4 processes; no failed test, no "
                     "leaked resource)\\n')\n" % module)
        self.run_checks("--only", "strict-workbench")
        self.assertEqual(self.report()["strict-workbench"]["detail"], "Ran 7 tests; strict_unittest: OK (2 modules in "
                         "4 processes; no failed test, no leaked resource)")

    def test_a_missing_tool_is_skipped_by_name_never_passed(self):
        p = self.run_checks(path=self.tool_dir("bin-nobash", ("git",)))
        rep = self.report()
        self.assertEqual(rep["smoke"]["result"], "SKIPPED", p.stdout + p.stderr)
        self.assertIn("bash", rep["smoke"]["detail"])
        self.assertEqual(rep["strict-workbench"]["result"], "SKIPPED")
        self.assertIn("tmux", rep["strict-workbench"]["detail"])
        self.assertRegex(p.stdout, r"SKIPPED\s+smoke\s")
        self.assertIn("8 passed, 0 failed, 4 skipped", p.stdout)
        self.assertEqual(p.returncode, 0)

    def test_a_tool_the_commit_does_not_have_is_skipped(self):
        self.git("rm", "-q", "tools/doc_check.py")
        self.ref = self.commit({}, "no doc_check")
        self.run_checks()
        self.assertEqual(self.report()["doc-check"]["result"], "SKIPPED")
        self.assertIn("tools/doc_check.py", self.report()["doc-check"]["detail"])

    def test_a_run_that_checked_nothing_is_not_a_success(self):
        p = self.run_checks("--only", "unittests")
        self.assertEqual(p.returncode, 1, p.stdout + p.stderr)
        self.assertIn("nothing was checked", p.stdout)

    def test_only_and_skip(self):
        p = self.run_checks("--only", "verify,doc-check", "--only", "diff-check", "--skip", "doc-check")
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        ran = [s for s, r in self.results().items() if r == "PASS"]
        self.assertEqual(ran, ["verify", "diff-check"])
        self.assertEqual(sorted(os.listdir(os.path.join(self.work, "logs"))), ["diff-check.log", "verify.log"])
        p = self.run_checks("--skip", "verify")
        self.assertEqual(self.report()["verify"], dict(self.report()["verify"], result="SKIPPED", detail="--skip"))
        p = self.run_checks("--only", "verfy")
        self.assertEqual(p.returncode, 2)
        self.assertIn("verfy", p.stderr)
        self.assertFalse(os.path.exists(self.work))

    def test_it_checks_the_commit_and_leaves_the_repository_alone(self):
        self.control("verify.py", "print(open('README.md').read()); print(os.path.exists('untracked.txt'))")
        self.write("README.md", "uncommitted\n")
        self.write("untracked.txt", "x\n")
        self.write("staged.txt", "y\n")
        self.git("add", "staged.txt")

        def snapshot():
            files = {}
            for root, _, names in os.walk(self.repo):
                for n in names:
                    path = os.path.join(root, n)
                    with open(path, "rb") as f:
                        files[os.path.relpath(path, self.repo)] = (hashlib.sha256(f.read()).hexdigest(),
                                                                   os.stat(path).st_mtime_ns)
            return files

        before = snapshot()
        p = self.run_checks(ref="HEAD", base="HEAD~1")
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        self.assertEqual(snapshot(), before)  # every file: working tree, index, refs, objects
        self.assertIn("changed\n\nFalse", self.log("verify"))

    def test_the_environment_is_clean_and_no_value_is_printed(self):
        secret = "sekrit-VALUE-81c2"
        p = self.run_checks(env={"PAI_SWARM_HOME": "/nowhere/" + secret, "CLAUDECODE": secret,
                                 "ANTHROPIC_API_KEY": secret, "GIT_DIR": "/nowhere/" + secret, "FC_OTHER": secret})
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        logs = "".join(self.log(s) for s, r in self.results().items() if r == "PASS")
        self.assertNotIn(secret, logs + p.stdout + p.stderr)
        keys = [line.split()[1:] for line in self.log("verify").splitlines() if line.startswith("ENVKEYS")][0]
        keys = [k for k in keys if not k.startswith("__CF_")]  # macOS gives every process __CF_USER_TEXT_ENCODING
        self.assertLessEqual(set(keys), {"HOME", "PATH", "LANG", "TERM", "LC_CTYPE"})
        self.assertIn("HOMEDIR %s\n" % os.path.join(self.work, "home"), self.log("verify"))
        self.assertIn("CWD %s\n" % os.path.join(self.work, "src"), self.log("verify"))

    def test_no_absolute_path_outside_home_is_printed(self):
        self.control("verify.py", "print('verify: 1 passed, 0 failed, 0 skipped   (logs: %s)' % os.getcwd())")
        self.control("worktree_rehearsal.py",
                     "print('REHEARSAL FAILED at a check: exit 1 from %s/x (folder kept: /srv/else/where)' "
                     "% os.getcwd()); sys.exit(1)")
        for extra in ((), ("--json",)):
            p = self.run_checks(*extra)
            out = p.stdout + p.stderr
            self.assertIn("REHEARSAL FAILED", out)
            self.assertNotIn(self.tmp, out.replace(self.home, ""))
            self.assertNotIn("/srv/else", out)
        # under HOME it is shown from ~
        p = self.run_checks(work=os.path.join(self.home, "checks"))
        self.assertIn("~/checks", p.stdout)
        self.assertNotIn(self.home, p.stdout + p.stderr)

    def test_the_no_git_step_cannot_find_git(self):
        p = self.run_checks("--only", "nogit-tests", path=self.tmux_bin())
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr + self.log("nogit-tests"))
        self.assertIn("NOGIT-PATH-FOUND=[] PYTHON=True EXTRA=True", self.log("nogit-tests"))

    def test_json(self):
        p = self.run_checks("--json")
        data = json.loads(p.stdout)
        self.assertEqual([s["step"] for s in data["steps"]], STEPS)
        self.assertEqual((data["ok"], data["ref"], data["base"]), (True, self.ref, self.base))
        self.assertEqual((data["passed"], data["failed"], data["skipped"]), (10, 0, 2))
        with open(os.path.join(self.work, "report.json")) as f:
            self.assertEqual(json.load(f), data)

    # -- the environment matrix (V1)
    def matrix_range(self, modules, before=None):
        """A base that holds the real strict_unittest.py (and BEFORE), and a ref that adds MODULES on top of it."""
        with open(os.path.join(ROOT, "tools", "strict_unittest.py")) as f:
            self.base = self.commit(dict(before or {}, **{"tools/strict_unittest.py": f.read()}),
                                    "the real strict_unittest")
        self.ref = self.commit(modules, "tests")

    def matrix(self, *extra):
        p = self.run_checks("--only", "env-matrix", *extra)
        return p, self.report()["env-matrix"]

    def test_env_matrix_is_skipped_with_its_reason_when_no_test_module_changed(self):
        p, row = self.matrix()
        self.assertEqual(row["result"], "SKIPPED", p.stdout + p.stderr)
        self.assertIn("no test module", row["detail"])
        self.assertNotIn("environments", row)
        self.assertEqual(p.returncode, 1)  # nothing was checked

    def test_a_deleted_or_a_non_test_file_is_not_run(self):
        self.matrix_range({"tests/helper.py": "x = 1\n", "swarm/tests/data.txt": "x\n"})
        self.git("rm", "-q", "tests/test_tree.py")  # in the range: a test module that is gone is not run
        self.ref = self.commit({}, "delete a test module")
        p, row = self.matrix()
        self.assertEqual(row["result"], "SKIPPED", p.stdout + p.stderr)

    def test_a_renamed_test_module_is_run(self):
        self.matrix_range({"README.md": "x\n"}, before={"tests/test_old.py": PROBE})
        self.git("mv", "tests/test_old.py", "tests/test_new.py")
        self.ref = self.commit({}, "rename a test module")
        p, row = self.matrix()
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        self.assertEqual([(e["environment"], e["modules"]) for e in row["environments"]],
                         [("nohup", 1), ("tmpdir", 1), ("nogit", 1)])

    def test_a_module_that_passes_runs_in_the_three_environments_and_each_is_not_clean(self):
        self.matrix_range({"tests/test_probe.py": PROBE})
        p, row = self.matrix()
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        self.assertEqual([(e["environment"], e["result"], e["modules"], e["failed"]) for e in row["environments"]],
                         [("nohup", "PASS", 1, []), ("tmpdir", "PASS", 1, []), ("nogit", "PASS", 1, [])])
        for env in ("nohup", "tmpdir", "nogit"):
            self.assertRegex(p.stdout, r"(?m)^\s+%s\s+PASS\s+1 module" % env)

        def probe(env):
            with open(os.path.join(self.work, "logs", "env-matrix", env, "tests-test_probe.py.log")) as f:
                return f.read()
        # SIGINT is ignored when the step starts; strict_unittest then takes it back, as it does for any caller
        self.assertIn("PROBE hup=True int=False quit=True tty=False tmpdir=None git=True", probe("nohup"))
        self.assertRegex(probe("tmpdir"), r"PROBE hup=False int=False quit=False tty=False tmpdir=/\S+ git=True")
        self.assertIn("hup=False int=False quit=False tty=False tmpdir=None git=False", probe("nogit"))
        tmp = probe("tmpdir").split("tmpdir=")[1].split(" ")[0]
        self.assertFalse(tmp.startswith(self.work), "TMPDIR is inside WORK")
        self.assertFalse(os.path.exists(tmp), "the TMPDIR folder was left behind")

    def test_a_module_that_needs_the_caller_s_environment_fails_only_in_the_one_it_needs(self):
        self.matrix_range({"tests/test_hup.py": NEEDS_HUP, "tests/test_tmp.py": NEEDS_TMPDIR,
                           "swarm/tests/test_git.py": NEEDS_GIT, "tests/test_fine.py": PROBE})
        p, row = self.matrix()
        self.assertEqual(p.returncode, 1, p.stdout + p.stderr)
        self.assertEqual(row["result"], "FAIL")
        got = {e["environment"]: (e["result"], e["failed"]) for e in row["environments"]}
        self.assertEqual(got, {"nohup": ("FAIL", ["tests/test_hup.py"]), "tmpdir": ("FAIL", ["tests/test_tmp.py"]),
                               "nogit": ("FAIL", ["swarm/tests/test_git.py"])})
        self.assertRegex(p.stdout, r"(?m)^\s+nohup\s+FAIL\s+tests/test_hup.py$")
        self.assertRegex(p.stdout, r"(?m)^\s+nogit\s+FAIL\s+swarm/tests/test_git.py$")
        for name in ("tests/test_hup.py", "tests/test_tmp.py", "swarm/tests/test_git.py"):
            self.assertIn(name, row["detail"])
        self.assertNotIn("test_fine", row["detail"])

    def test_all_runs_the_modules_the_range_did_not_change(self):
        self.git("rm", "-q", "tests/test_tree.py")  # it would fail anywhere: strict_unittest's `gh` guard is on PATH
        self.matrix_range({"README.md": "again\n"}, before={"tests/test_unchanged_git.py": NEEDS_GIT})
        p, row = self.matrix()
        self.assertEqual(row["result"], "SKIPPED", p.stdout + p.stderr)
        p, row = self.matrix("--env-matrix", "all")
        got = {e["environment"]: (e["result"], e["modules"], e["failed"]) for e in row["environments"]}
        # the module nobody changed needs git, so it fails where there is none; swarm/tests/test_other.py never fails
        self.assertEqual(got, {"nohup": ("PASS", 2, []), "tmpdir": ("PASS", 2, []),
                               "nogit": ("FAIL", 2, ["tests/test_unchanged_git.py"])})

    def test_a_bad_env_matrix_value_is_refused(self):
        p = self.run_checks("--env-matrix", "everything")
        self.assertEqual(p.returncode, 2)
        self.assertIn("env-matrix", p.stderr)

    # -- the fingerprint of the environment (X5)
    def environment(self):
        with open(os.path.join(self.work, "report.json")) as f:
            return json.load(f)["environment"]

    def test_the_report_holds_the_environment_of_the_run(self):
        self.run_checks()
        e = self.environment()
        self.assertEqual(sorted(e), ["cpus", "git", "ignored_signals", "load_average", "nohup", "ulimit_n", "umask"])
        self.assertEqual(e["ignored_signals"], [])
        self.assertIs(e["nohup"], False)
        self.assertRegex(e["git"], r"^git version ")
        self.assertRegex(e["umask"], r"^0\d{3}$")
        self.assertEqual(len(e["load_average"]), 3)
        self.assertGreaterEqual(e["cpus"], 1)

    @unittest.skipUnless(os.path.exists("/proc/self/status"), "needs /proc")
    def test_an_ignored_sighup_is_written_in_the_report(self):
        self.run_checks(preexec=lambda: signal.signal(signal.SIGHUP, signal.SIG_IGN))
        e = self.environment()
        self.assertEqual(e["ignored_signals"], ["SIGHUP"])
        self.assertIs(e["nohup"], True)  # SIGHUP ignored and the output is a pipe

    @unittest.skipUnless(os.path.exists("/proc/self/status"), "needs /proc")
    def test_a_step_starts_with_the_default_signals_whatever_the_caller_ignored(self):
        self.control("verify.py", "import re\nm = open('/proc/self/status').read()\n"
                                  "print('STEP-SIGIGN', re.search(r'SigIgn:\\s+(\\w+)', m).group(1))\n")
        caller = (signal.SIGHUP, signal.SIGQUIT, signal.SIGTERM)  # SIGHUP and SIGQUIT: what `nohup cmd &` leaves
        self.run_checks(preexec=lambda: [signal.signal(s, signal.SIG_IGN) for s in caller])
        self.assertEqual(self.environment()["ignored_signals"], ["SIGHUP", "SIGQUIT", "SIGTERM"])
        got = int(next(l for l in self.log("verify").splitlines() if l.startswith("STEP-SIGIGN")).split()[1], 16)
        for sig in caller + (signal.SIGINT,):
            self.assertEqual(got & (1 << (sig - 1)), 0, signal.Signals(sig).name)

    @unittest.skipUnless(os.path.exists("/proc/self/status"), "ignored signals are read from /proc/self/status (Linux)")
    def test_a_failure_in_a_different_environment_gets_a_hint_line(self):
        self.run_checks()
        first = os.path.join(self.work, "report.json")
        self.control("verify.py", "sys.exit(1)\n")
        p = self.run_checks("--previous", first, preexec=lambda: signal.signal(signal.SIGHUP, signal.SIG_IGN))
        lines = p.stdout.splitlines()
        i = next(n for n, l in enumerate(lines) if l.startswith("FAIL") and "verify" in l)
        self.assertIn("note: the environment differs from the previous report", lines[i + 1])
        self.assertIn("ignored_signals: [] -> ['SIGHUP']", lines[i + 1])
        self.assertEqual(self.report()["verify"]["environment_differs"][0], "ignored_signals: [] -> ['SIGHUP']")
        self.assertTrue(any(x.startswith("nohup") for x in self.report()["verify"]["environment_differs"]))

    def test_a_failure_in_the_same_environment_has_no_hint_line(self):
        self.run_checks()
        first = os.path.join(self.work, "report.json")
        self.control("verify.py", "sys.exit(1)\n")
        p = self.run_checks("--previous", first)
        self.assertEqual(self.results()["verify"], "FAIL")
        self.assertNotIn("environment differs", p.stdout)
        self.assertNotIn("environment_differs", self.report()["verify"])

    def previous_with(self, environment):
        """A previous report holding the given `environment` (None: the key is left out, like in a report of
        before the fingerprint existed)."""
        self.run_checks()
        path = os.path.join(self.tmp, "previous.json")
        with open(os.path.join(self.work, "report.json")) as f:
            data = json.load(f)
        data.pop("environment", None)
        if environment is not None:
            data["environment"] = environment
        with open(path, "w") as f:
            json.dump(data, f)
        return path

    def test_a_previous_report_without_an_environment_is_not_compared(self):
        previous = self.previous_with(None)
        self.control("verify.py", "sys.exit(1)\n")
        p = self.run_checks("--previous", previous, preexec=lambda: signal.signal(signal.SIGHUP, signal.SIG_IGN))
        self.assertEqual(self.results()["verify"], "FAIL")
        self.assertEqual(p.returncode, 1)
        self.assertNotIn("Traceback", p.stderr)
        self.assertNotIn("environment differs", p.stdout)
        self.assertNotIn("environment_differs", self.report()["verify"])

    def test_a_previous_report_with_a_broken_environment_is_not_compared_and_does_not_crash(self):
        self.control("verify.py", "sys.exit(1)\n")
        for broken in ("a string", ["not", "an", "object"], 7):
            with self.subTest(environment=broken):
                previous = self.previous_with(broken)
                p = self.run_checks("--previous", previous)
                self.assertNotIn("Traceback", p.stderr)
                self.assertEqual(p.returncode, 1)  # the failed step, not a crash
                self.assertTrue(os.path.exists(os.path.join(self.work, "report.json")))
                self.assertNotIn("environment differs", p.stdout)

    # -- the fingerprint, field by field (env review R5): the shape tests above would pass with a wrong value
    def test_the_fingerprint_holds_the_values_of_the_process_not_just_their_shape(self):
        import resource
        soft, hard = resource.getrlimit(resource.RLIMIT_NOFILE)
        low = 300 if hard == resource.RLIM_INFINITY or hard > 300 else None
        if low is None:
            self.skipTest("the hard limit of open files is too low to set a lower soft limit")

        def child():
            resource.setrlimit(resource.RLIMIT_NOFILE, (low, hard))  # soft below hard: the two cannot be mixed up
            os.umask(0o027)
        self.run_checks(preexec=child, env={"PYTHON_CPU_COUNT": "3"} if sys.version_info >= (3, 13) else None)
        e = self.environment()
        self.assertEqual(e["ulimit_n"], low)
        self.assertEqual(e["umask"], "0027")
        if sys.version_info >= (3, 13):
            self.assertEqual(e["cpus"], 3)
        else:
            self.assertEqual(e["cpus"], os.cpu_count())
        want = subprocess.run([shutil.which("git", path=self.bin), "--version"], capture_output=True, text=True).stdout.strip()
        self.assertEqual(e["git"], want)

    @unittest.skipUnless(os.path.exists("/proc/self/status"), "needs /proc")
    def test_a_terminal_is_not_a_nohup_run_even_with_sighup_ignored(self):
        import pty
        import threading
        master, slave = pty.openpty()
        self.addCleanup(os.close, master)

        def drain():  # the output of the run goes to the terminal; read it so that nothing blocks
            try:
                while os.read(master, 4096):
                    pass
            except OSError:
                pass
        t = threading.Thread(target=drain, daemon=True)
        t.start()
        self.work = os.path.join(self.tmp, "wtty")
        argv = [sys.executable, "-B", TOOL, "--repo", self.repo, "--base", self.base, "--ref", self.ref, "--work", self.work,
                "--path", self.bin]
        try:
            subprocess.run(argv, env=dict(os.environ, HOME=self.home), stdin=subprocess.DEVNULL, stdout=slave,
                           stderr=subprocess.DEVNULL, timeout=120,
                           preexec_fn=self.default_signals_then(lambda: signal.signal(signal.SIGHUP, signal.SIG_IGN)))
        finally:
            os.close(slave)
        e = self.environment()
        self.assertEqual(e["ignored_signals"], ["SIGHUP"])
        self.assertIs(e["nohup"], False, "SIGHUP ignored but the output is a terminal: not a nohup run")

    @unittest.skipUnless(os.path.exists("/proc/self/status"), "ignored signals are read from /proc/self/status (Linux)")
    def test_a_step_that_passes_in_a_different_environment_gets_no_hint(self):
        self.run_checks()
        first = os.path.join(self.work, "report.json")
        self.control("verify.py", "sys.exit(1)\n")  # one step fails, the others pass
        p = self.run_checks("--previous", first, preexec=lambda: signal.signal(signal.SIGHUP, signal.SIG_IGN))
        self.assertEqual(self.results()["verify"], "FAIL")
        notes = [l for l in p.stdout.splitlines() if "environment differs" in l]
        self.assertEqual(len(notes), 1, p.stdout)
        passed = [k for k, v in self.report().items() if v["result"] == "PASS"]
        self.assertTrue(passed)
        for k in passed:
            self.assertNotIn("environment_differs", self.report()[k], k)

    def test_the_load_average_and_the_cpu_count_are_not_compared(self):
        self.run_checks()
        with open(os.path.join(self.work, "report.json")) as f:
            data = json.load(f)
        data["environment"]["load_average"] = [99.0, 99.0, 99.0]
        data["environment"]["cpus"] = 9999
        previous = os.path.join(self.tmp, "moved.json")
        with open(previous, "w") as f:
            json.dump(data, f)
        self.control("verify.py", "sys.exit(1)\n")
        p = self.run_checks("--previous", previous)
        self.assertEqual(self.results()["verify"], "FAIL")
        self.assertNotIn("environment differs", p.stdout)
        self.assertNotIn("environment_differs", self.report()["verify"])

    def test_a_previous_environment_that_is_empty_or_partial_is_compared_only_where_it_has_fields(self):
        # fix review R7: `{}` has nothing to compare; `{"x": 1}` has no compared field; a partial one is compared on
        # the fields it does hold and never reports "name: None -> ..." for the ones it lacks.
        spec = importlib.util.spec_from_file_location("fc_under_test", TOOL)
        fc = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(fc)
        now = {"ignored_signals": ["SIGHUP"], "nohup": True, "umask": "0022", "ulimit_n": 1024, "git": "git version 2.0"}
        self.assertEqual(fc.differs(now, {}), [])
        self.assertEqual(fc.differs(now, {"x": 1}), [])
        self.assertEqual(fc.differs(now, {"umask": "0077"}), ["umask: 0077 -> 0022"])
        self.assertEqual(fc.differs(now, {"umask": "0022", "git": "git version 2.0"}), [])
        self.assertEqual(fc.differs(now, dict(now)), [])
        self.assertEqual(fc.differs(now, {"ignored_signals": [], "nohup": False, "umask": "0022", "ulimit_n": 1024,
                                          "git": "git version 2.0"}), ["ignored_signals: [] -> ['SIGHUP']", "nohup: False -> True"])
        self.control("verify.py", "sys.exit(1)\n")
        for odd in ({}, {"x": 1}):
            with self.subTest(environment=odd):
                previous = self.previous_with(odd)
                p = self.run_checks("--previous", previous, preexec=lambda: signal.signal(signal.SIGHUP, signal.SIG_IGN))
                self.assertEqual(self.results()["verify"], "FAIL")
                self.assertNotIn("None", "".join(l for l in p.stdout.splitlines() if "environment differs" in l))
                self.assertNotIn("environment differs", p.stdout)
                self.assertNotIn("environment_differs", self.report()["verify"])

    def test_an_unreadable_previous_report_is_said_and_the_run_goes_on(self):
        self.control("verify.py", "sys.exit(1)\n")
        p = self.run_checks("--previous", os.path.join(self.tmp, "nothing.json"))
        self.assertIn("not a readable report", p.stderr)
        self.assertEqual(self.results()["verify"], "FAIL")

    def test_whitespace_errors_fail_diff_check(self):
        self.ref = self.commit({"README.md": "trailing \n"}, "space")
        p = self.run_checks("--only", "diff-check")
        self.assertEqual(p.returncode, 1, p.stdout + p.stderr)
        self.assertIn("trailing whitespace", self.log("diff-check"))

    def test_cannot_start(self):
        p = self.run_checks(ref="no-such-ref")
        self.assertEqual(p.returncode, 2, p.stdout + p.stderr)
        self.assertIn("no-such-ref", p.stderr)
        p = self.run_checks(base="--output=x")
        self.assertEqual(p.returncode, 2, p.stdout + p.stderr)
        full = os.path.join(self.tmp, "full")
        os.makedirs(os.path.join(full, "keep"))
        p = self.run_checks(work=full)
        self.assertEqual(p.returncode, 2)
        self.assertEqual(os.listdir(full), ["keep"])
        inside = os.path.join(self.repo, "checks")
        p = self.run_checks(work=inside)
        self.assertEqual(p.returncode, 2)
        self.assertFalse(os.path.exists(inside))
        p = self.run_checks(path=self.tool_dir("bin-nogit", ()))
        self.assertEqual(p.returncode, 2)
        self.assertIn("git", p.stderr)

    def test_a_step_past_its_time_limit_fails_and_leaves_no_process(self):
        pidfile = os.path.join(self.tmp, "child.pid")
        self.control("verify.py", "import subprocess\nc = subprocess.Popen(['python3', '-c', 'import time; "
                                  "time.sleep(60)'])\nopen(%r, 'w').write(str(c.pid))\ntime.sleep(60)" % pidfile)
        started = time.time()
        p = self.run_checks("--only", "verify,doc-check", "--timeout", "3")
        self.assertLess(time.time() - started, 40)
        self.assertEqual(p.returncode, 1, p.stdout + p.stderr)
        self.assertIn("timeout", self.report()["verify"]["detail"])
        self.assertEqual(self.report()["doc-check"]["result"], "PASS")
        with open(pidfile) as f:
            pid = int(f.read())
        self.assert_gone(pid)

    def test_a_step_that_exits_leaves_no_process_of_its_group(self):
        pidfile = os.path.join(self.tmp, "child.pid")
        self.control("verify.py", "import subprocess\nc = subprocess.Popen(['python3', '-c', 'import time; "
                                  "time.sleep(60)'])\nopen(%r, 'w').write(str(c.pid))" % pidfile)
        p = self.run_checks("--only", "verify")
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        with open(pidfile) as f:
            self.assert_gone(int(f.read()))

    def test_ctrl_c_stops_the_step_and_still_writes_the_report(self):
        pidfile = os.path.join(self.tmp, "child.pid")
        self.control("verify.py", "import subprocess\nc = subprocess.Popen(['python3', '-c', 'import time; "
                                  "time.sleep(60)'])\nopen(%r, 'w').write(str(c.pid) + '.')\ntime.sleep(60)" % pidfile)
        self.work = os.path.join(self.tmp, "stopped")
        p = subprocess.Popen([sys.executable, "-B", TOOL, "--repo", self.repo, "--base", self.base, "--ref", self.ref,
                              "--work", self.work, "--path", self.bin], env=dict(os.environ, HOME=self.home),
                             stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        self.addCleanup(lambda: p.poll() is None and p.kill())
        pid = None
        for _ in range(600):
            if os.path.exists(pidfile):
                with open(pidfile) as f:
                    text = f.read()
                if text.endswith("."):
                    pid = int(text[:-1])
                    break
            time.sleep(0.1)
        self.assertIsNotNone(pid, "the verify stub never started")
        p.send_signal(signal.SIGINT)
        out, err = p.communicate(timeout=60)
        self.assertEqual(p.returncode, 130, out + err)
        rep = self.report()
        self.assertEqual((rep["verify"]["result"], rep["strict-tests"]["result"], rep["strict-tests"]["detail"]),
                         ("FAIL", "SKIPPED", "interrupted"))
        self.assert_gone(pid)

    def start(self, name, *extra, path=None, stdout=subprocess.PIPE):
        self.work = os.path.join(self.tmp, name)
        p = subprocess.Popen([sys.executable, "-B", TOOL, "--repo", self.repo, "--base", self.base, "--ref", self.ref,
                              "--work", self.work, "--path", path or self.bin] + list(extra),
                             env=dict(os.environ, HOME=self.home), stdin=subprocess.DEVNULL, stdout=stdout,
                             stderr=subprocess.PIPE, text=True,
                             # the tool leaves a signal that was ignored when it started ignored (nohup, a
                             # daemon launcher): these tests need the default, whatever started the test run
                             preexec_fn=lambda: [signal.signal(s, signal.SIG_DFL) for s in
                                                 (signal.SIGHUP, signal.SIGTERM, signal.SIGINT)])
        self.addCleanup(lambda: p.poll() is None and p.kill())
        return p

    def test_a_signal_between_two_steps_still_ends_as_interrupted_with_a_report(self):
        # stdout is a full pipe nobody reads: the tool sits in its first line of output, which is the gap between
        # steps (no step is running). The signal must not end it there with a traceback and no report.
        for sig in (signal.SIGTERM, signal.SIGHUP, signal.SIGINT):
            with self.subTest(signal=sig.name):
                r, w = os.pipe()
                os.set_blocking(w, False)
                try:
                    while True:
                        os.write(w, b"x" * 4096)
                except BlockingIOError:
                    pass
                os.set_blocking(w, True)
                p = self.start("gap-" + sig.name, stdout=w)
                os.close(w)
                try:
                    for _ in range(600):  # the tool has made its work folder and is blocked after the export
                        if os.path.isdir(os.path.join(self.work, "src", ".git")):
                            break
                        time.sleep(0.1)
                    time.sleep(1.0)
                    p.send_signal(sig)
                    time.sleep(0.5)
                    while True:  # let the tool go on
                        if not os.read(r, 1 << 16):
                            break
                        if p.poll() is not None:
                            break
                except OSError:
                    pass
                finally:
                    os.close(r)
                err = p.communicate(timeout=60)[1]
                self.assertEqual(p.returncode, 130, err)
                self.assertNotIn("Traceback", err)
                rep = self.report()
                self.assertTrue(all(s["result"] == "SKIPPED" and s["detail"] == "interrupted" for s in rep.values()), rep)
                with open(os.path.join(self.work, "report.json")) as f:
                    self.assertTrue(json.load(f)["interrupted"])

    def test_a_signal_while_the_commit_is_exported_ends_the_run_cleanly(self):
        slow = self.tool_dir("bin-slow", ("bash",))
        real = shutil.which("git")
        marker = os.path.join(self.tmp, "archive.started")
        with open(os.path.join(slow, "git"), "w") as f:
            f.write('#!/bin/sh\ncase " $* " in *" archive "*) echo $$ > %s; exec %s 60;; esac\nexec %s "$@"\n'
                    % (marker, shutil.which("sleep"), real))
        os.chmod(os.path.join(slow, "git"), 0o755)
        for sig in (signal.SIGTERM, signal.SIGHUP):
            with self.subTest(signal=sig.name):
                if os.path.exists(marker):
                    os.remove(marker)
                p = self.start("export-" + sig.name, path=slow)
                child = None
                for _ in range(600):
                    if os.path.exists(marker):
                        with open(marker) as f:
                            text = f.read().strip()
                        if text:
                            child = int(text)
                            break
                    time.sleep(0.1)
                self.assertIsNotNone(child, "git archive never started")
                p.send_signal(sig)
                out, err = p.communicate(timeout=60)
                self.assertEqual(p.returncode, 130, out + err)
                self.assertNotIn("Traceback", err)
                self.assertIn("interrupted", err)
                self.assert_gone(child)

    def test_a_signal_remembered_before_a_step_started_stops_that_step_at_once(self):
        # The window between "no step is running" (a signal is only remembered) and the first line of run() that
        # may raise: a signal that came while the step was being started. A pipe cannot hold the tool inside that
        # window on purpose (a blocked write frees a whole page at a time), so run() is called here directly.
        spec = importlib.util.spec_from_file_location("full_checks_under_test", TOOL)
        tool = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(tool)
        self.addCleanup(lambda: (tool.PENDING.clear(), tool.ARMED.__setitem__(0, False)))
        sleeper = [sys.executable, "-c", "import os, time; print(os.getpid(), flush=True); time.sleep(60)"]
        log = os.path.join(self.tmp, "window.log")

        # 1. nothing armed: the handler only remembers the signal
        tool.ARMED[0] = False
        tool.interrupt(signal.SIGTERM, None)
        self.assertEqual(tool.PENDING, [signal.SIGTERM])
        # 2. the step is then started: run() must raise, stop the step and its group, and not wait 60 seconds
        started, real_popen = [], subprocess.Popen

        def popen(*a, **k):
            started.append(real_popen(*a, **k))
            return started[-1]
        t0 = time.time()
        with mock.patch.object(tool.subprocess, "Popen", popen), self.assertRaises(KeyboardInterrupt):
            tool.run(sleeper, self.tmp, dict(os.environ), log, 120)
        self.assertLess(time.time() - t0, 30)
        self.assertEqual(len(started), 1)
        self.assertIsNotNone(started[0].poll(), "the step is still running")
        self.assert_gone(started[0].pid)
        self.assertFalse(tool.ARMED[0])
        # 3. without a remembered signal the same call waits for the step (here: it ends by its timeout)
        tool.PENDING.clear()
        self.assertEqual(tool.run(sleeper, self.tmp, dict(os.environ), log, 1), "timeout after 1s")

    def assert_gone(self, pid):
        for _ in range(50):
            try:
                os.kill(pid, 0)
            except ProcessLookupError:
                return
            if _zombie(pid):  # it has exited; in a container without an init its new parent (PID 1) never reaps it
                return
            time.sleep(0.1)
        os.kill(pid, signal.SIGKILL)
        self.fail("a step's child process outlived the step")


def _zombie(pid):
    """True if the process has exited and only waits to be reaped (state Z in /proc; False where there is no /proc)."""
    try:
        with open("/proc/%d/stat" % pid) as f:
            return f.read().rsplit(")", 1)[1].split()[0] == "Z"
    except (OSError, IndexError):
        return False


if __name__ == "__main__":
    unittest.main()
