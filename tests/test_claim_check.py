"""tools/claim_check.py: the verdicts on small throwaway repositories, and each mutation operator by itself."""
import importlib.util
import json
import os
import shutil
import subprocess
import sys
import tempfile
import textwrap
import time
import unittest
import unittest.mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
spec = importlib.util.spec_from_file_location("claim_check", os.path.join(ROOT, "tools", "claim_check.py"))
cc = importlib.util.module_from_spec(spec)
spec.loader.exec_module(cc)

CALC = textwrap.dedent('''\
    def add(a, b):
        return a + b


    def limit(n):
        if n > 10:
            return 10
        return n
''')
BUGGY = CALC.replace("n > 10", "n > 20")
GUARD = textwrap.dedent('''\
    import unittest
    import calc


    class T(unittest.TestCase):
        def test_add(self):
            self.assertEqual(calc.add(2, 3), 5)

        def test_limit(self):
            self.assertEqual(calc.limit(11), 10)
            self.assertEqual(calc.limit(3), 3)
            self.assertEqual(calc.limit(10), 10)
''')
WEAK = GUARD.split("    def test_limit")[0]  # does not look at limit() at all


needs_git = unittest.skipUnless(shutil.which("git"), "git is not installed")  # as tests/test_cold_start_kit.py


@needs_git  # inherited by every class built on Repo
@unittest.skipIf(os.name == "nt", "claim_check runs the tests in a POSIX process group (os.killpg) and handles SIGHUP")
class Repo(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="pai-claim-check-")
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.repo = os.path.join(self.tmp, "repo")
        os.makedirs(self.repo)
        self.env = dict(os.environ, GIT_CONFIG_GLOBAL=os.path.join(self.tmp, "gitconfig"), GIT_CONFIG_NOSYSTEM="1",
                        GIT_AUTHOR_NAME="t", GIT_AUTHOR_EMAIL="t@example.invalid", GIT_COMMITTER_NAME="t",
                        GIT_COMMITTER_EMAIL="t@example.invalid")
        for args in (["init", "-q", "-b", "main"], ["config", "maintenance.auto", "false"],
                     ["config", "gc.auto", "0"]):
            self.git(*args)

    def git(self, *args):
        p = subprocess.run(["git", "-C", self.repo] + list(args), capture_output=True, text=True, env=self.env)
        self.assertEqual(p.returncode, 0, p.stderr)
        return p.stdout.strip()

    def commit(self, subject, **files):
        for name, text in files.items():
            with open(os.path.join(self.repo, name.replace("__", "/")), "w") as f:
                f.write(text)
        self.git("add", "-A")
        self.git("commit", "-q", "-m", subject)
        return self.git("rev-parse", "HEAD")

    def check(self, base, *extra, timeout=60):
        argv = ["--repo", self.repo, "--range", base + "..HEAD", "--json", "--timeout", str(timeout)] + list(extra)
        p = subprocess.run([sys.executable, "-B", os.path.join(ROOT, "tools", "claim_check.py")] + argv,
                           capture_output=True, text=True, env=dict(self.env, TMPDIR=self.tmp))
        self.assertIn(p.returncode, (0, 1), p.stdout + p.stderr)
        return p.returncode, json.loads(p.stdout)


class Verdicts(Repo):
    def base(self):
        return self.commit("base", **{"calc.py": BUGGY, "test_calc.py": WEAK})

    def test_a_test_that_fails_without_the_fix_is_verified(self):
        base = self.base()
        self.commit("fix: clamp at ten", **{"calc.py": CALC, "test_calc.py": GUARD})
        code, res = self.check(base)
        self.assertEqual([r["verdict"] for r in res], ["verified"], res)
        self.assertEqual(res[0]["kind"], "fix")
        self.assertEqual(code, 0)

    def test_one_added_test_that_passes_without_the_fix_is_named(self):
        base = self.base()
        two = GUARD + "\n    def test_add_again(self):\n        self.assertEqual(calc.add(0, 0), 0)\n"
        self.commit("fix: clamp at ten", **{"calc.py": CALC, "test_calc.py": two})
        code, res = self.check(base)
        self.assertEqual(res[0]["verdict"], "contradicted", res)
        self.assertEqual(len(res[0]["contradictions"]), 1, res)
        self.assertIn("test_add_again", res[0]["contradictions"][0])
        self.assertIn("1 of 2", res[0]["contradictions"][0])  # test_add is not new; test_limit is red
        self.assertNotIn("test_limit", res[0]["contradictions"][0])

    def test_a_changed_test_counts_as_well_as_a_new_one(self):
        base = self.base()
        changed = GUARD.replace("calc.add(2, 3)", "calc.add(3, 2)")
        self.commit("fix: clamp at ten", **{"calc.py": CALC, "test_calc.py": changed})
        _, res = self.check(base)
        self.assertEqual(res[0]["verdict"], "contradicted", res)
        self.assertIn("test_add", res[0]["contradictions"][0])
        self.assertIn("1 of 2", res[0]["contradictions"][0])

    def test_a_test_that_passes_without_the_fix_is_contradicted(self):
        base = self.base()
        self.commit("fix: clamp at ten", **{"calc.py": CALC, "test_calc.py": WEAK + "\n# touched\n"})
        code, res = self.check(base)
        self.assertEqual(res[0]["verdict"], "contradicted", res)
        self.assertIn("still pass", res[0]["contradictions"][0])
        self.assertEqual(code, 1)

    def test_a_commit_whose_own_tests_fail_is_not_judged(self):
        base = self.base()
        self.commit("fix: broken", **{"calc.py": CALC.replace("a + b", "a - b"), "test_calc.py": GUARD})
        _, res = self.check(base)
        self.assertEqual(res[0]["verdict"], "unverifiable", res)
        self.assertIn("do not pass", res[0]["details"][0])

    def test_a_timeout_is_unverifiable_and_the_run_is_stopped(self):
        base = self.base()
        slow = GUARD.replace("def test_add(self):", "def test_add(self):\n        import time; time.sleep(30)")
        self.commit("fix: slow", **{"calc.py": CALC, "test_calc.py": slow})
        started = time.time()
        _, res = self.check(base, timeout=2)
        self.assertEqual(res[0]["verdict"], "unverifiable", res)
        self.assertLess(time.time() - started, 20)

    def test_product_without_test_and_docs_only(self):
        base = self.base()
        self.commit("feat: more", **{"calc.py": CALC})
        self.commit("docs: words", **{"README.md": "hello\n"})
        _, res = self.check(base)
        self.assertEqual([(r["kind"], r["verdict"]) for r in res], [("product-only", "unverifiable"),
                                                                   ("docs", "unverifiable")])

    def test_the_repository_is_left_as_it_was(self):
        base = self.base()
        self.commit("fix: clamp", **{"calc.py": CALC, "test_calc.py": GUARD})
        before = self.git("status", "--porcelain=v1", "--ignored"), self.git("rev-parse", "HEAD")
        work = os.path.join(self.tmp, "work")
        self.check(base, "--workdir", work)
        self.assertEqual((self.git("status", "--porcelain=v1", "--ignored"), self.git("rev-parse", "HEAD")), before)
        self.assertEqual(os.listdir(work), [], "the folder the run made inside --workdir is removed")

    def test_a_constant_assertion_is_contradicted(self):
        base = self.base()
        vacuous = GUARD.replace("self.assertEqual(calc.limit(10), 10)", 'self.assertEqual(calc.NAME, "calc")')
        self.commit("test: name", **{"test_calc.py": vacuous, "calc.py": CALC + 'NAME = "calc"\n'})
        _, res = self.check(base)
        self.assertEqual(res[0]["verdict"], "contradicted", res)
        self.assertTrue(any("constant-assertion" in c for c in res[0]["contradictions"]), res)


class TestsOnly(Repo):
    def test_survivors_are_listed_and_a_complete_test_has_none(self):
        base = self.commit("base", **{"calc.py": CALC, "test_calc.py": WEAK})
        self.commit("test: more", **{"test_calc.py": WEAK.replace("5)", "5)\n        self.assertEqual(calc.add(1, 1), 2)")})
        code, res = self.check(base, "--mutate", "calc.py")
        survivors = [m for m in res[0]["mutants"] if m["outcome"] == "survived"]
        self.assertEqual(res[0]["verdict"], "contradicted", res)
        self.assertTrue(any(m["line"] == 6 for m in survivors), survivors)  # `n > 10` is never looked at
        self.assertEqual(code, 1)
        self.commit("test: limit", **{"test_calc.py": GUARD})
        base2 = self.git("rev-parse", "HEAD~1")
        _, res2 = self.check(base2, "--mutate", "calc.py")
        left = [m for m in res2[0]["mutants"] if m["outcome"] == "survived"]
        # nothing that changes limit() or add() survives except changes that cannot be seen: `return None` in add
        self.assertTrue(res2[0]["mutants"] and all(m["line"] not in (2, 6, 7) for m in left), left)

    def test_lines_limits_where_mutants_are_made(self):
        base = self.commit("base", **{"calc.py": CALC, "test_calc.py": WEAK})
        self.commit("test: more", **{"test_calc.py": GUARD})
        _, res = self.check(base, "--mutate", "calc.py", "--lines", "1-2")
        self.assertTrue(res[0]["mutants"])
        self.assertEqual({m["line"] for m in res[0]["mutants"]} - {1, 2}, set())
        _, res = self.check(base, "--mutate", "calc.py", "--lines", "5-8")
        self.assertTrue({m["line"] for m in res[0]["mutants"]} & {6, 7})

    def test_without_mutate_the_commit_is_unverifiable(self):
        base = self.commit("base", **{"calc.py": CALC, "test_calc.py": WEAK})
        self.commit("test: more", **{"test_calc.py": GUARD})
        _, res = self.check(base)
        self.assertEqual(res[0]["verdict"], "unverifiable")


class Hardening(Repo):
    def test_a_child_that_left_the_group_does_not_hold_up_the_timeout(self):
        started = time.time()
        rc, _ = cc.run(["sh", "-c", "setsid sleep 12 & sleep 1000"], ROOT, 2, self.tmp)  # the sleep keeps its stdout
        self.assertIsNone(rc)
        self.assertLess(time.time() - started, 8)

    def test_mutate_files_outside_the_copy_are_not_touched(self):
        base = self.commit("base", **{"calc.py": CALC, "test_calc.py": WEAK})
        self.commit("test: more", **{"test_calc.py": GUARD})
        outside = os.path.join(self.tmp, "outside.py")
        with open(outside, "w") as f:
            f.write(CALC)
        record = os.path.join(self.tmp, "seen")
        cmd = "sh -c 'cat %s >> %s; python3 -m unittest {modules}'" % (outside, record)
        for target in (outside, "../outside.py"):
            _, res = self.check(base, "--mutate", target, "--test-cmd", cmd)
            self.assertEqual(res[0]["mutants"], [], target)
        with open(outside) as f:
            self.assertEqual(f.read(), CALC)
        with open(record) as f:  # one baseline run per call, and no mutant run: the file was never different
            self.assertEqual(f.read(), CALC * 2)

    def test_a_missing_test_command_is_a_bad_call(self):
        base = self.commit("base", **{"calc.py": CALC, "test_calc.py": WEAK})
        self.commit("test: more", **{"test_calc.py": GUARD})
        p = subprocess.run([sys.executable, "-B", os.path.join(ROOT, "tools", "claim_check.py"), "--repo", self.repo,
                            "--range", base + "..HEAD", "--test-cmd", "no-such-command-here"],
                           capture_output=True, text=True, env=self.env)
        self.assertEqual(p.returncode, 2, p.stderr)
        self.assertNotIn("Traceback", p.stderr)

    @staticmethod
    def slurp(path):
        try:
            with open(path) as f:
                return f.read()
        except OSError:
            return ""

    def test_a_signal_ends_the_test_run_and_removes_the_copies(self):  # claims review R4, with real processes
        import signal
        base = self.commit("base", **{"calc.py": BUGGY, "test_calc.py": WEAK})
        self.commit("fix: clamp", **{"calc.py": CALC, "test_calc.py": GUARD})
        for sig, code in ((signal.SIGTERM, 143), (signal.SIGHUP, 129)):  # not SIGINT: a background shell starts us with it ignored
            with self.subTest(signal=sig.name):
                work = os.path.join(self.tmp, "work-" + sig.name)
                mark = os.path.join(self.tmp, "mark-" + sig.name)
                # the "test command": records its pid and where it is running, then waits for a long time
                cmd = "sh -c 'echo $$ > %s; pwd >> %s; exec sleep 300'" % (mark, mark)
                p = subprocess.Popen([sys.executable, "-B", os.path.join(ROOT, "tools", "claim_check.py"), "--repo", self.repo,
                                      "--range", base + "..HEAD", "--test-cmd", cmd, "--workdir", work, "--timeout", "120"],
                                     stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, env=dict(self.env, TMPDIR=self.tmp),
                                     # the tool keeps a signal the caller ignores ignored (nohup); this test is about one it
                                     # does not, so the child starts with the default whatever the test runner inherited
                                     preexec_fn=lambda: [signal.signal(s, signal.SIG_DFL) for s in (signal.SIGTERM, signal.SIGHUP)])
                child = None
                self.addCleanup(p.kill)
                try:
                    deadline = time.time() + 30
                    while time.time() < deadline and child is None:
                        text = self.slurp(mark)
                        if len(text.splitlines()) == 2:
                            child = int(text.split()[0])
                        else:
                            time.sleep(0.05)
                    self.assertIsNotNone(child, "the test command did not start")
                    cwd = self.slurp(mark).splitlines()[1]
                    self.assertTrue(cwd.startswith(os.path.realpath(work)), cwd)
                    self.assertTrue(os.path.isdir(cwd))
                    p.send_signal(sig)
                    out, err = p.communicate(timeout=30)
                    self.assertEqual(p.returncode, code, out + err)
                    self.assertNotIn("Traceback", err)
                    self.assertIn("interrupted", err)
                    gone = False
                    for _ in range(100):  # the killed child is a zombie of the reaper for a moment
                        try:
                            os.kill(child, 0)
                        except ProcessLookupError:
                            gone = True
                            break
                        time.sleep(0.05)
                    self.assertTrue(gone, "the test command (pid %d) is still running" % child)
                    self.assertEqual(os.listdir(work), [], "the folder this run made is removed")
                    self.assertFalse(os.path.exists(cwd), "the test process is not left in a folder that stays behind")
                finally:
                    if child is not None:
                        try:
                            os.kill(child, signal.SIGKILL)  # only the pid this test recorded, and only if it is still there
                        except ProcessLookupError:
                            pass

    def test_a_signal_the_caller_ignores_stays_ignored(self):  # nohup: SIGHUP is ignored on entry and must stay so
        import signal
        base = self.commit("base", **{"calc.py": BUGGY, "test_calc.py": WEAK})
        self.commit("fix: clamp", **{"calc.py": CALC, "test_calc.py": GUARD})
        work = os.path.join(self.tmp, "work-nohup")
        mark = os.path.join(self.tmp, "mark-nohup")
        cmd = "sh -c 'echo $$ > %s; pwd >> %s; exec sleep 300'" % (mark, mark)
        p = subprocess.Popen([sys.executable, "-B", os.path.join(ROOT, "tools", "claim_check.py"), "--repo", self.repo,
                              "--range", base + "..HEAD", "--test-cmd", cmd, "--workdir", work, "--timeout", "120"],
                             stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, env=dict(self.env, TMPDIR=self.tmp),
                             preexec_fn=lambda: signal.signal(signal.SIGHUP, signal.SIG_IGN))
        child = None
        self.addCleanup(p.kill)
        try:
            deadline = time.time() + 30
            while time.time() < deadline and child is None:
                text = self.slurp(mark)
                if len(text.splitlines()) == 2:
                    child = int(text.split()[0])
                else:
                    time.sleep(0.05)
            self.assertIsNotNone(child, "the test command did not start")
            p.send_signal(signal.SIGHUP)
            time.sleep(1.5)
            self.assertIsNone(p.poll(), "a SIGHUP that the caller ignored ended the run")
            os.kill(child, 0)  # the test run is still there
            p.send_signal(signal.SIGTERM)  # SIGTERM was not ignored: it still ends the run in the usual way
            out, err = p.communicate(timeout=30)
            self.assertEqual(p.returncode, 143, out + err)
        finally:
            if child is not None:
                try:
                    os.kill(child, signal.SIGKILL)
                except ProcessLookupError:
                    pass

    def test_a_test_that_writes_to_stderr_is_still_read(self):
        out = ("test_a (m.T.test_a) ... warning noise\nok\ntest_b (m.T.test_b)\ndoc line ... FAIL\n"
               "test_c (m.T.test_c) ... skipped 'x'\n")
        self.assertEqual(cc.outcomes(out), {"m.T.test_a": "ok", "m.T.test_b": "FAIL", "m.T.test_c": "skipped"})

    def test_tests_in_a_package_directory_are_run_by_dotted_name(self):
        os.makedirs(os.path.join(self.repo, "tests"))
        with open(os.path.join(self.repo, "tests", "__init__.py"), "w"):
            pass
        for name, text in (("calc.py", BUGGY), ("tests/test_calc.py", WEAK)):
            with open(os.path.join(self.repo, name), "w") as f:
                f.write(text)
        self.git("add", "-A")
        self.git("commit", "-q", "-m", "base")
        base = self.git("rev-parse", "HEAD")
        for name, text in (("calc.py", CALC), ("tests/test_calc.py", GUARD)):
            with open(os.path.join(self.repo, name), "w") as f:
                f.write(text)
        self.git("commit", "-q", "-am", "fix: clamp")
        _, res = self.check(base)
        self.assertEqual(res[0]["verdict"], "verified", res)

    def test_merge_commits_are_not_judged(self):
        base = self.commit("base", **{"calc.py": BUGGY, "test_calc.py": WEAK})
        self.git("checkout", "-q", "-b", "side")
        self.commit("fix: clamp", **{"calc.py": CALC, "test_calc.py": GUARD})
        self.git("checkout", "-q", "main")
        self.commit("docs: words", **{"README.md": "hi\n"})
        self.git("merge", "-q", "--no-ff", "-m", "merge side", "side")
        _, res = self.check(base)
        self.assertEqual(sorted(r["subject"] for r in res), ["docs: words", "fix: clamp"])


class ReviewGaps(Repo):
    """Claims review R7: five behaviours that nothing guarded (found by putting each back by hand)."""

    def test_no_static_skips_the_static_checks(self):  # E10
        base = self.commit("base", **{"calc.py": BUGGY, "test_calc.py": WEAK})
        vacuous = GUARD.replace("self.assertEqual(calc.limit(10), 10)", 'self.assertEqual(calc.NAME, "calc")')
        self.commit("test: name", **{"test_calc.py": vacuous, "calc.py": CALC + 'NAME = "calc"\n'})
        _, with_static = self.check(base)
        self.assertTrue(any("constant-assertion" in c for c in with_static[0]["contradictions"]), with_static)
        _, without = self.check(base, "--no-static")
        self.assertFalse(any("constant-assertion" in c for c in without[0]["contradictions"]), without)
        self.assertNotIn("constant-assertion", json.dumps(without))

    def test_a_mutant_that_times_out_counts_as_killed(self):  # E11
        base = self.commit("base", **{"calc.py": CALC, "test_calc.py": WEAK})
        self.commit("test: more", **{"test_calc.py": GUARD})
        # a "test command" that runs the tests on the original file and hangs on every changed one
        orig = os.path.join(self.tmp, "calc.orig")
        shutil.copy(os.path.join(self.repo, "calc.py"), orig)
        cmd = "sh -c 'if cmp -s calc.py %s; then python3 -m unittest {modules}; else sleep 60; fi'" % orig
        started = time.time()
        _, res = self.check(base, "--mutate", "calc.py", "--test-cmd", cmd, "--timeout", "4", "--max-mutants", "2")
        self.assertLess(time.time() - started, 40)
        self.assertEqual(sorted(m["outcome"] for m in res[0]["mutants"]), ["timeout", "timeout"], res)
        self.assertEqual(res[0]["verdict"], "verified", res)
        self.assertEqual(res[0]["contradictions"], [], res)
        self.assertIn("2 killed, 0 survived", " ".join(res[0]["details"]))

    def test_an_archive_member_outside_the_copy_is_refused(self):  # E12
        import io
        import tarfile
        for name in ("../escape.txt", "/tmp/pai-claim-check-absolute.txt", "a/../../escape.txt"):  # publish-check: allow
            with self.subTest(member=name):
                buf = io.BytesIO()
                with tarfile.open(fileobj=buf, mode="w") as tf:
                    info = tarfile.TarInfo(name)
                    info.size = 2
                    tf.addfile(info, io.BytesIO(b"hi"))
                dest = os.path.join(self.tmp, "dest")
                os.makedirs(dest, exist_ok=True)
                with unittest.mock.patch.object(cc, "git", lambda *a, **k: buf.getvalue()):
                    with self.assertRaises(cc.Failure):
                        cc.extract(self.repo, "HEAD", dest)
                self.assertEqual(os.listdir(dest), [])
                self.assertFalse(os.path.exists(os.path.join(self.tmp, "escape.txt")))
                self.assertFalse(os.path.exists("/tmp/pai-claim-check-absolute.txt"))  # publish-check: allow

    def test_a_new_product_file_is_said_to_fail_by_import_error(self):  # E19
        base = self.commit("base", **{"calc.py": CALC, "test_calc.py": GUARD})
        newtest = "import unittest\nimport extra\n\n\nclass T(unittest.TestCase):\n    def test_x(self):\n        self.assertEqual(extra.one(), 1)\n"
        self.commit("feat: extra", **{"extra.py": "def one():\n    return 1\n", "test_extra.py": newtest})
        _, res = self.check(base)
        self.assertEqual(res[0]["verdict"], "verified", res)
        self.assertTrue(any("an import error: the product file is new in this commit" in d for d in res[0]["details"]), res)
        # and a change to a file that already existed is not described that way
        self.commit("fix: clamp", **{"calc.py": CALC.replace("return 10", "return 10  # still ten"), "test_calc.py": GUARD + "\n# more\n"})
        _, res = self.check(self.git("rev-parse", "HEAD~1"))
        self.assertNotIn("import error", json.dumps(res))

    def test_a_missing_name_in_an_existing_product_file_is_said_to_fail_by_import_error(self):
        # the other branch of the import-error note: the file exists in the parent, the name the new test imports does not
        base = self.commit("base", **{"calc.py": CALC, "test_calc.py": GUARD})
        newtest = ("import unittest\nfrom calc import mul\n\n\nclass T(unittest.TestCase):\n    def test_mul(self):\n"
                   "        self.assertEqual(mul(2, 3), 6)\n")
        self.commit("feat: mul", **{"calc.py": CALC + "\n\ndef mul(a, b):\n    return a * b\n", "test_mul.py": newtest})
        _, res = self.check(base)
        self.assertEqual(res[0]["verdict"], "verified", res)
        notes = [d for d in res[0]["details"] if "put back to the parent's version the tests fail" in d]
        self.assertTrue(notes and "an import error" in notes[0], res)  # ImportError: cannot import name 'mul'
        self.assertNotIn("ModuleNotFoundError", json.dumps(res))
        # the file is not new, so it is not said to be; the note names what is missing instead
        self.assertIn("an import error: cannot import name 'mul' from calc: the name is not in the parent's version",
                      notes[0])
        self.assertNotIn("the product file is new", json.dumps(res))

    def test_the_import_error_note_names_the_kind_of_import_error(self):
        # unittest's loader prints "ImportError: Failed to import test module" for both kinds; the last error decides
        loader = "ImportError: Failed to import test module: test_x\nTraceback (most recent call last):\n"
        missing = loader + "ModuleNotFoundError: No module named 'extra'\n"
        self.assertEqual(cc.import_error_note(missing, ["extra.py"]),
                         " (an import error: the product file is new in this commit)")
        self.assertEqual(cc.import_error_note(loader + "ModuleNotFoundError: No module named 'pkg.extra'\n",
                                              ["pkg/extra/__init__.py"]),
                         " (an import error: the product file is new in this commit)")
        # a module that is not one of the commit's new files: not said to be one
        self.assertEqual(cc.import_error_note(missing, ["calc.py"]), " (an import error: no module named 'extra')")
        self.assertEqual(cc.import_error_note(missing, []), " (an import error: no module named 'extra')")
        name = loader + "ImportError: cannot import name 'mul' from 'calc' (/opt/copy/calc.py)\n"
        self.assertEqual(cc.import_error_note(name, ["calc.py"]),
                         " (an import error: cannot import name 'mul' from calc: the name is not in the parent's "
                         "version)")
        self.assertEqual(cc.import_error_note(loader + "ImportError: something else\n", []), " (an import error)")
        self.assertEqual(cc.import_error_note("AssertionError: 1 != 2\n", ["extra.py"]), "")
        # `from pkg import mod` with pkg/mod.py new: Python says "cannot import name", but the file is what is new
        sub = loader + "ImportError: cannot import name 'mod' from 'pkg' (/opt/copy/pkg/__init__.py)\n"
        self.assertEqual(cc.import_error_note(sub, ["pkg/mod.py"]),
                         " (an import error: the product file is new in this commit)")
        self.assertEqual(cc.import_error_note(sub, ["pkg/__init__.py"]),
                         " (an import error: cannot import name 'mod' from pkg: the name is not in the parent's "
                         "version)")

    def test_a_new_module_imported_from_its_package_is_said_to_be_a_new_product_file(self):
        # from pkg import core, pkg/core.py new in the commit (the `from pai import handoff` form of this repo's tests)
        os.makedirs(os.path.join(self.repo, "pkg"))
        base = self.commit("base", **{"calc.py": CALC, "test_calc.py": GUARD, "pkg/base.py": "B = 1\n"})
        newtest = ("import unittest\nfrom pkg import core\n\n\nclass T(unittest.TestCase):\n    def test_one(self):\n"
                   "        self.assertEqual(core.one(), 1)\n")
        self.commit("feat: core", **{"pkg/core.py": "def one():\n    return 1\n", "test_core.py": newtest})
        _, res = self.check(base)
        self.assertEqual(res[0]["verdict"], "verified", res)
        notes = [d for d in res[0]["details"] if "put back to the parent's version the tests fail" in d]
        self.assertTrue(notes and "an import error: the product file is new in this commit" in notes[0], res)
        self.assertNotIn("the name is not in the parent's version", json.dumps(res))

    def test_a_root_commit_has_nothing_to_compare_with(self):  # E23
        self.commit("root", **{"calc.py": CALC, "test_calc.py": GUARD})
        p = subprocess.run([sys.executable, "-B", os.path.join(ROOT, "tools", "claim_check.py"), "--repo", self.repo,
                            "--range", "HEAD", "--json"], capture_output=True, text=True,
                           env=dict(self.env, TMPDIR=self.tmp))  # a range that reaches back to the root commit
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        res = json.loads(p.stdout)
        self.assertEqual([(r["kind"], r["verdict"]) for r in res], [("root", "unverifiable")], res)
        self.assertTrue(any("root commit" in d for d in res[0]["details"]), res)


class Environment(unittest.TestCase):
    def test_pai_variables_do_not_reach_the_test_command(self):
        with unittest.mock.patch.dict(os.environ, {"PAI_ROUND_CONFIG": "x", "KEEP_ME": "y"}):
            rc, out = cc.run([sys.executable, "-c", "import os; print(sorted(k for k in os.environ if "
                              "k in ('PAI_ROUND_CONFIG', 'KEEP_ME')), os.environ['TMPDIR'])"], ROOT, 30, "/x")
        self.assertEqual((rc, out.strip()), (0, "['KEEP_ME'] /x"))


@unittest.skipIf(os.name == "nt", "claim_check runs the tests in a POSIX process group (os.killpg) and handles SIGHUP")
class Signals(unittest.TestCase):
    """_catch_signals and the way main() puts the handlers back (no repository needed). The process's own handlers are
    set to the defaults for the test and restored after it, whatever the caller (nohup, a terminal) left there."""
    NAMES = ("SIGTERM", "SIGHUP")

    def setUp(self):
        import signal
        self.signal = signal
        self.sigs = [getattr(signal, n) for n in self.NAMES]
        saved = {s: signal.getsignal(s) for s in self.sigs}
        for s in self.sigs:
            signal.signal(s, signal.SIG_DFL)
        self.addCleanup(lambda: [signal.signal(s, h) for s, h in saved.items()])

    def test_the_first_signal_raises_and_the_second_is_ignored_during_the_clean_up(self):
        old = cc._catch_signals()
        self.assertEqual(set(old), set(self.sigs))
        handler = self.signal.getsignal(self.signal.SIGTERM)
        self.assertTrue(callable(handler) and handler not in (self.signal.SIG_DFL, self.signal.SIG_IGN))
        with self.assertRaises(cc.Interrupted) as ctx:
            handler(self.signal.SIGTERM, None)
        self.assertEqual(ctx.exception.signum, self.signal.SIGTERM)
        for s in self.sigs:  # the clean-up that follows must not be cut short by the next signal
            self.assertEqual(self.signal.getsignal(s), self.signal.SIG_IGN, s)

    def test_a_caller_that_ignored_a_signal_keeps_it_ignored(self):
        self.signal.signal(self.signal.SIGHUP, self.signal.SIG_IGN)
        old = cc._catch_signals()
        self.assertEqual(set(old), {self.signal.SIGTERM})
        self.assertEqual(self.signal.getsignal(self.signal.SIGHUP), self.signal.SIG_IGN)

    def test_main_puts_the_handlers_back_on_the_way_out(self):
        marker = lambda n, f: None  # noqa: E731
        for s in self.sigs:
            self.signal.signal(s, marker)
        with unittest.mock.patch.object(cc, "run_range", side_effect=cc.Interrupted(self.signal.SIGTERM)), \
                unittest.mock.patch.object(cc, "git", return_value=""), \
                unittest.mock.patch("sys.stderr", new_callable=__import__("io").StringIO):
            code = cc.main(["--repo", ".", "--range", "a..b"])
        self.assertEqual(code, 128 + self.signal.SIGTERM)
        for s in self.sigs:
            self.assertIs(self.signal.getsignal(s), marker, s)
        for argv in (["--repo", "/nonexistent-claim-check-repo", "--range", "a..b"],):  # the ordinary failure path too
            with unittest.mock.patch.object(cc, "git", side_effect=cc.Failure("no repository")), \
                    unittest.mock.patch("sys.stderr", new_callable=__import__("io").StringIO):
                self.assertEqual(cc.main(argv), 2)
            for s in self.sigs:
                self.assertIs(self.signal.getsignal(s), marker, s)


class MutateFile(Repo):
    def test_the_file_is_put_back_after_the_mutants(self):
        path = os.path.join(self.repo, "calc.py")
        with open(path, "w") as f:
            f.write(CALC)
        with open(os.path.join(self.repo, "test_calc.py"), "w") as f:
            f.write(GUARD)
        argv = [sys.executable, "-B", "-m", "unittest", "test_calc"]
        res = cc.mutate_file("calc.py", CALC, argv, self.repo, 60, self.tmp, 0)
        self.assertGreaterEqual(len(res), 4)
        with open(path) as f:
            self.assertEqual(f.read(), CALC)


class Operators(unittest.TestCase):
    def made(self, source):
        src = source.encode()
        return [(op, what, (src[:s] + r + src[e:]).decode()) for _, op, what, s, e, r in cc.mutations(source)]

    def ops(self, source):
        return {op: text for op, _, text in self.made(source)}

    def test_delete_call(self):
        self.assertIn("pass\n", self.ops("def f():\n    g()\n    return 1\n")["delete-call"])

    def test_flip_compare_each_operator(self):
        for old, new in (("==", "!="), ("!=", "=="), ("<", ">="), ("<=", ">"), (">", "<="), (">=", "<"),
                         ("is", "is not"), ("is not", "is"), ("in", "not in"), ("not in", "in")):
            text = self.ops("x = a %s b\n" % old)["flip-compare"]
            self.assertEqual(text, "x = a %s b\n" % new, old)

    def test_constants(self):
        got = self.made("a = 7\nb = True\nc = 'text'\n")
        self.assertEqual(sorted(w for o, w, _ in got), ["7 became 8", "True became False"])

    def test_early_return_at_the_first_statement_after_a_docstring(self):
        text = self.ops('def f(x):\n    """doc"""\n    y = x\n    return y\n')["early-return"]
        self.assertEqual(text, 'def f(x):\n    """doc"""\n    return None\n    y = x\n    return y\n')

    def test_no_early_return_in_a_generator_or_an_empty_function(self):
        self.assertNotIn("early-return", self.ops("def g():\n    yield 1\n"))
        self.assertNotIn("early-return", self.ops("def h():\n    pass\n"))

    def test_every_mutant_compiles_and_differs(self):
        with open(os.path.join(ROOT, "swarm", "round_testdiff.py")) as f:
            source = f.read()
        found = self.made(source)
        self.assertGreater(len(found), 100)
        for op, what, text in found[::37]:
            compile(text, "x", "exec")
            self.assertNotEqual(text, source, what)

    def test_sampling_is_even_and_repeatable(self):
        items = list(range(100))
        self.assertEqual(cc.sample(items, 4), [0, 25, 50, 75])
        self.assertEqual(cc.sample(items, 0), items)

    def test_a_module_constant_against_a_literal_is_a_constant_assertion(self):
        src = 'import m\nimport unittest\n\nclass T(unittest.TestCase):\n    def test_a(self):\n' \
              '        self.assertIn(m.MARK, "<!-- x")\n        self.assertIn(m.MARK, m.read())\n'
        self.assertEqual([l for l, _ in cc.constant_assertions(src)], [6])
        self.assertEqual(cc.constant_assertions(src, src), [], "an assertion that was already there is not new")


if __name__ == "__main__":
    unittest.main()
