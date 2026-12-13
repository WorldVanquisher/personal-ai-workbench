#!/usr/bin/env python3
"""unittest discovery that fails on leaked resources, not only on failed tests.

    python3 -B tools/strict_unittest.py DIR [-v] [--jobs N] [--pattern GLOB] [--durations N]

`python -W error::ResourceWarning -m unittest` does not catch the common leak: a file left
open is noticed only when it is garbage-collected, inside a finalizer, where the error turns
into an "Exception ignored ..." message on stderr and the run still exits 0. Here every
ResourceWarning is an error, every exception ignored in a finalizer (sys.unraisablehook) is
recorded, and the run exits 1 when there was any, after printing where each came from.
Leaks in child processes (the CLIs the tests start) are not seen; this covers the test process.

The caller's agent and pai variables are dropped, and the run gets an isolation guard: HOME and PAI_SWARM_HOME are empty
temporary folders (the XDG_*, CLAUDE_CONFIG_DIR and CODEX_HOME variables are unset, so their defaults land there too),
and the first `claude`, `codex` and `gh` on PATH only record that they were called and exit 97. A file or link left in
either folder, or such a call, fails the run (with --jobs, that module), naming the test, the path or the command, never
its arguments. A test therefore names its own folder and puts its own fake first on PATH. Known leaks that cannot be
fixed yet are listed in KNOWN_LEAKS, per module and path or command, each with its reason; there is no switch that turns
the guard off. Not seen: a program started by its full path, a process that drops HOME or PATH, a write made after the
run ended, a file removed again before its test ended, anything under a folder made unreadable, and an empty folder. The
sentinel commands are POSIX shell scripts (not made on native Windows).

--jobs N runs each test module of DIR in its own process, N at a time (longest first), with the
same strict checks in every process, and prints each module's output whole when it ends. The run
fails if any module fails or leaks. Modules share nothing: every fixture works in its own
temporary folder, tmux socket and pai home. --pattern limits discovery (default test*.py).

Timing, which never changes a result or the exit code: a run in one process prints a line on stderr as each test module
finishes ("strict_unittest: module NAME done: N tests in Xs, Ys since the start"), so a run that is cancelled still shows
how far it got and which module was running; --jobs prints each module's time as it ends. --durations N also prints the
N slowest tests (the module's, with --jobs) once the run ends.
"""
import atexit
import fnmatch
import gc
import glob
import os
import re
import shlex
import shutil
import signal
import site
import subprocess
import sys
import tempfile
import time
import traceback
import unittest
import warnings
import weakref

IGNORED = []  # (kind, message, where) of every exception ignored in a finalizer


def record(u):
    where = ""
    if u.exc_traceback is not None:
        frames = traceback.extract_tb(u.exc_traceback)
        if frames:
            where = "%s:%d" % (frames[-1].filename, frames[-1].lineno)
    IGNORED.append((u.exc_type.__name__ if u.exc_type else "?", str(u.exc_value), where))
    sys.__unraisablehook__(u)  # still printed as usual


RAN_RE = re.compile(r"^Ran (\d+) tests? in ([\d.]+)s", re.M)


def parallel(folder, jobs, verbose, pattern, durations=0):
    """Run every module of FOLDER in its own strict process, JOBS at a time; 0 when all pass."""
    mods = sorted(glob.glob(os.path.join(folder, pattern)), key=lambda p: (-os.path.getsize(p), p))
    if not mods:
        print("strict_unittest: no test modules matching %s in %s" % (pattern, folder), file=sys.stderr)
        return 1
    me = os.path.abspath(__file__)
    pending, running, results = list(mods), [], []
    started = time.time()
    while pending or running:
        while pending and len(running) < jobs:
            mod = pending.pop(0)
            argv = [sys.executable, "-B", me, folder, "--pattern", os.path.basename(mod)] + (["-v"] if verbose > 1 else []) + (
                ["--durations", str(durations)] if durations else [])
            log = tempfile.TemporaryFile(mode="w+", encoding="utf-8", errors="replace")  # not a pipe: no full-buffer stall
            running.append((mod, time.time(), log, subprocess.Popen(argv, stdout=log, stderr=subprocess.STDOUT,
                                                                    stdin=subprocess.DEVNULL)))
        for item in list(running):
            mod, t0, log, proc = item
            if proc.poll() is None:
                continue
            log.seek(0)
            out = log.read()
            log.close()
            running.remove(item)
            name = os.path.basename(mod)
            ran = RAN_RE.search(out)
            results.append((name, proc.returncode, int(ran.group(1)) if ran else 0, time.time() - t0))
            sys.stdout.write("==== %s: %s (%.0fs)\n%s" % (name, "OK" if proc.returncode == 0 else "FAILED",
                                                          time.time() - t0, out if (verbose > 1 or proc.returncode or durations) else
                                                          "".join(out.splitlines(True)[-3:])))
            sys.stdout.flush()
        time.sleep(0.05)
    failed = [r for r in results if r[1] != 0]
    total = sum(r[2] for r in results)
    print("\nRan %d tests in %.3fs" % (total, time.time() - started))
    print("slowest modules: %s" % ", ".join("%s %.0fs" % (r[0], r[3]) for r in sorted(results, key=lambda r: -r[3])[:5]))
    print("strict_unittest: %s" % ("OK (%d modules in %d processes; no failed test, no leaked resource)" % (len(results), jobs)
                                   if not failed else "FAILED (modules: %s)" % ", ".join(r[0] for r in failed)), file=sys.stderr)
    return 1 if failed else 0


# The caller's own setup, which must not decide a test result: an agent session (`pai decide` answers differently in
# one) and pai's configuration variables (a test that wants one sets it itself).
CALLER_ENV = ("CLAUDECODE", "CLAUDE_CODE_ENTRYPOINT", "CLAUDE_CODE_SESSION_ID", "CODEX_SANDBOX", "PAI_CONFIG",
              "PAI_HOME", "PAI_WORKBENCH_HOME", "PAI_ROUND_HOME", "PAI_ROUND_CONFIG", "PAI_VAULT_DIR", "PAI_ROUND_CLAUDE",
              "PAI_ROUND_TMUX_SOCKET", "PAI_SWARM_HOME", "PAI_JEV_USAGE_LOG", "PAI_WORKBENCH_DATA", "PAI_ROUND_JEV_USAGE",
              "PAI_CLAUDE_BIN", "PAI_SWARM_GH")


def drop_caller_env(environ=os.environ):
    for k in CALLER_ENV:
        environ.pop(k, None)


GUARD_COMMANDS = ("claude", "codex", "gh")  # real ones cost money, use the user's login or reach the network
# Unset in a guarded run: each names a folder of the user's that would be written past the sentinel HOME.
HOME_VARS = ("XDG_CONFIG_HOME", "XDG_DATA_HOME", "XDG_CACHE_HOME", "XDG_STATE_HOME", "CLAUDE_CONFIG_DIR", "CODEX_HOME")
# Leaks that are known and cannot be fixed yet: {module: {"files": (patterns such as "swarm/locks/*",),
# "commands": (names,), "why": reason}}. An entry excuses only what it names, in that module. Keep it empty if you can.
KNOWN_LEAKS = {}


class Guard:
    """An empty HOME and PAI_SWARM_HOME and sentinel commands for one run; take() says what reached them."""

    def __init__(self):
        self.root = tempfile.mkdtemp(prefix="pai-guard-")
        self.dirs = {"home": os.path.join(self.root, "home"), "swarm": os.path.join(self.root, "swarm")}
        self.bin, self.calls = os.path.join(self.root, "bin"), os.path.join(self.root, "calls")
        for d in list(self.dirs.values()) + [self.bin]:
            os.makedirs(d)
        if os.name != "nt":
            for name in GUARD_COMMANDS:
                path = os.path.join(self.bin, name)
                with open(path, "w") as f:  # the name only: arguments may hold prompts or secrets
                    f.write("#!/bin/sh\necho %s >> %s\necho 'pai isolation: %s is a sentinel here; a test must put its "
                            "own fake first on PATH' >&2\nexit 97\n" % (name, shlex.quote(self.calls), name))
                os.chmod(path, 0o755)

    def apply(self, environ):
        """Point ENVIRON (os.environ, or the environment of a child) at the sentinels."""
        if "PYTHONUSERBASE" not in environ and os.path.isdir(site.getusersitepackages()):
            environ["PYTHONUSERBASE"] = site.getuserbase()  # packages installed with --user stay importable
        for k in HOME_VARS:
            environ.pop(k, None)
        environ["HOME"] = environ["USERPROFILE"] = self.dirs["home"]
        environ["PAI_SWARM_HOME"] = self.dirs["swarm"]
        environ["PATH"] = self.bin + os.pathsep + environ.get("PATH", os.defpath)

    def take(self):
        """[(kind, value)] since the last call: ("file", "home/..." or "swarm/...") and ("command", name). Each is
        reported once: the files are removed and the record of calls is emptied."""
        found = []
        for label, top in sorted(self.dirs.items()):
            for root, dirs, files in os.walk(top):
                dirs.sort()
                for name in sorted(files + [d for d in dirs if os.path.islink(os.path.join(root, d))]):
                    path = os.path.join(root, name)
                    found.append(("file", "%s/%s" % (label, os.path.relpath(path, top).replace(os.sep, "/"))))
                    try:
                        os.remove(path)
                    except OSError:
                        pass
        try:
            with open(self.calls) as f:
                names = f.read().split()
            os.remove(self.calls)
        except OSError:
            names = []
        return found + [("command", n) for n in dict.fromkeys(names)]

    def close(self):
        shutil.rmtree(self.root, ignore_errors=True)


def unexcused(found, known):
    """The (where, kind, value) of FOUND that no entry of KNOWN covers; WHERE starts with the module's name."""
    def covered(where, kind, value):
        if " (between it and " in where:
            return False  # cannot be told apart from the other side of the boundary: no entry applies
        entry = known.get(where.split(".")[0].split(" ")[0], {})
        if kind == "command":
            return value in entry.get("commands", ())
        return any(fnmatch.fnmatchcase(value, p) for p in entry.get("files", ()))
    return [f for f in found if not covered(*f)]


def describe_leaks(guard, found):
    """The report lines for (where, kind, value) rows."""
    lines = []
    for where, kind, value in found:
        if kind == "command":
            what = "called the command %s (the sentinel; arguments are not recorded)" % value
        else:
            label, rel = value.split("/", 1)
            what = "wrote %s/%s (sentinel %s)" % ({"home": "$HOME", "swarm": "$PAI_SWARM_HOME"}[label], rel,
                                                 os.path.join(guard.dirs[label], rel))
        lines.append("  %s: %s" % (where, what))
    return lines


class GuardedResult(unittest.TextTestResult):
    """Looks at the guard around every test, so that a leak is reported against the test that made it."""
    guard = None

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.leaks, self.last = [], None
        self.began, self.module, self.module_began, self.module_tests = time.time(), None, None, 0
        self.test_began, self.durations = None, []

    def module_done(self):
        if self.module is not None:
            now = time.time()
            print("strict_unittest: module %s done: %d tests in %.1fs, %.0fs since the start"
                  % (self.module, self.module_tests, now - self.module_began, now - self.began), file=sys.stderr, flush=True)

    def look(self, where):
        self.leaks.extend((where, kind, value) for kind, value in self.guard.take())

    def startTest(self, test):
        # Anything still there was made between tests by a class or module fixture that the hooks of `watch_fixtures`
        # could not see (a unittest without those private methods): both sides are named and no exception applies.
        self.look("%s (between it and %s)" % (self.last, test.id()) if self.last else "%s (setup before it)" % test.id())
        module = type(test).__module__
        if module != self.module:
            self.module_done()
            self.module, self.module_began, self.module_tests = module, time.time(), 0
        self.module_tests += 1
        self.test_began = time.time()
        super().startTest(test)

    def stopTest(self, test):
        super().stopTest(test)
        self.durations.append((time.time() - self.test_began, test.id()))
        self.last = test.id()
        self.look(self.last)


def watch_fixtures():
    """Look at the guard right after each class or module fixture, so that what it wrote is put on the module that
    owns the fixture and not on the test before or after it (guard review R2). Wraps the private fixture methods of
    unittest's TestSuite; if a Python lacks them the "between it and" rows stay, and no exception applies to those."""
    suite = unittest.suite.TestSuite
    hooks = (("_handleModuleFixture", "setUpModule", False), ("_handleClassSetUp", "setUpClass", False),
             ("_tearDownPreviousClass", "tearDownClass", True), ("_handleModuleTearDown", "tearDownModule", True))
    if not all(hasattr(suite, name) for name, _, _ in hooks):
        return

    def wrap(name, phase, leaving):
        original = getattr(suite, name)

        def run(self, *args, **kwargs):
            # a teardown belongs to the class that is being left, a setup to the class of the test about to run
            cls = getattr(args[-1], "_previousTestClass", None) if leaving else args[0].__class__
            returned = original(self, *args, **kwargs)
            result = args[-1]  # every one of the four is called with the result last
            if cls is not None and hasattr(result, "look"):
                result.look("%s.%s (%s)" % (cls.__module__, cls.__qualname__, phase))
            return returned
        setattr(suite, name, run)

    for hook in hooks:
        wrap(*hook)


class GuardedLoader(unittest.TestLoader):
    """Takes what the guard saw after each module is imported, so that an import-time leak names its module."""
    guard = None

    def __init__(self):
        super().__init__()
        self.imported = []

    def loadTestsFromModule(self, module, *args, **kwargs):
        self.imported.extend(("%s (importing the module)" % module.__name__, kind, value) for kind, value in self.guard.take())
        return super().loadTestsFromModule(module, *args, **kwargs)


def default_sigint():
    """A job started with `&` from a script ignores Ctrl-C, and every child inherits that: the tests that press Ctrl-C
    would then wait for a command that cannot be interrupted. Put Python's own handler back (children get the default)."""
    if signal.getsignal(signal.SIGINT) == signal.SIG_IGN:
        signal.signal(signal.SIGINT, signal.default_int_handler)


def main(argv=None):
    default_sigint()
    drop_caller_env()
    argv = list(sys.argv[1:] if argv is None else argv)
    verbose = 2 if any(a in ("-v", "--verbose") for a in argv) else 1
    jobs, pattern, dirs, i, durations = 1, "test*.py", [], 0, 0
    while i < len(argv):
        a = argv[i]
        if a in ("--jobs", "-j", "--pattern", "--durations") and i + 1 < len(argv):
            if a == "--pattern":
                pattern = argv[i + 1]
            elif a == "--durations":
                try:
                    durations = max(0, int(argv[i + 1]))
                except ValueError:
                    print("strict_unittest: --durations takes a number", file=sys.stderr)
                    return 2
            else:
                try:
                    jobs = max(1, int(argv[i + 1]))
                except ValueError:
                    print("strict_unittest: --jobs takes a number", file=sys.stderr)
                    return 2
            i += 2
            continue
        if not a.startswith("-"):
            dirs.append(a)
        i += 1
    if len(dirs) != 1:
        print(__doc__.strip().split("\n\n")[1], file=sys.stderr)
        return 2
    if jobs > 1:
        return parallel(dirs[0], jobs, verbose, pattern, durations)  # every module's own process guards itself
    guard = Guard()
    atexit.register(guard.close)
    guard.apply(os.environ)
    GuardedResult.guard = guard
    sys.unraisablehook = record
    warnings.simplefilter("error", ResourceWarning)
    # unittest.main() would install its own warning filter for the run (replacing the one above),
    # so the loader and the runner are used directly; warnings=None leaves the filters as set.
    GuardedLoader.guard = guard
    loader = GuardedLoader()
    suite = loader.discover(dirs[0], pattern=pattern)
    imported = loader.imported + [("importing the test modules (--jobs or --pattern says which)", kind, value)
                                  for kind, value in guard.take()]
    runner = unittest.TextTestRunner(verbosity=verbose, warnings=None, resultclass=GuardedResult)
    watch_fixtures()
    result = runner.run(suite)
    result.module_done()
    if durations:
        print("strict_unittest: the %d slowest tests:" % min(durations, len(result.durations)), file=sys.stderr)
        for took, name in sorted(result.durations, reverse=True)[:durations]:
            print("  %7.2fs  %s" % (took, name), file=sys.stderr)
    gc.collect()
    result.look("%s (teardown after it)" % result.last if result.last else "setup or teardown, with no test run")
    leaks = unexcused(imported + result.leaks, KNOWN_LEAKS)
    # A TemporaryDirectory nobody cleaned up is only reported at interpreter exit ("Implicitly cleaning
    # up"), after this summary: count every one still waiting for its finalizer (R6-COR-047).
    for fin, info in list(getattr(weakref.finalize, "_registry", {}).items()):
        if fin.alive and getattr(info.func, "__qualname__", "").endswith("TemporaryDirectory._cleanup"):
            IGNORED.append(("ResourceWarning", "TemporaryDirectory %s was never cleaned up (it would be removed only at "
                            "exit)" % (info.args[0] if info.args else "?"), ""))
    if IGNORED:
        print("\nstrict_unittest: %d exception(s) ignored in finalizers (leaked files, sockets, processes...):"
              % len(IGNORED), file=sys.stderr)
        for kind, msg, where in IGNORED:
            print("  %s: %s%s" % (kind, msg[:200], "  (%s)" % where if where else ""), file=sys.stderr)
        if not os.environ.get("PYTHONTRACEMALLOC"):
            print("  (PYTHONTRACEMALLOC=5 shows where each leaked object was allocated)", file=sys.stderr)
    if leaks:
        print("\nstrict_unittest: isolation guard: %d leak(s) past a test's own folders and fakes:\n%s"
              % (len(leaks), "\n".join(describe_leaks(guard, leaks))), file=sys.stderr)
    ok = result.wasSuccessful() and not IGNORED and not leaks
    print("strict_unittest: %s" % ("OK (no failed test, no leaked resource)" if ok else
                                   "FAILED (%d failed or errored test(s), %d leaked resource(s), %d isolation leak(s))"
                                   % (len(result.failures) + len(result.errors), len(IGNORED), len(leaks))),
          file=sys.stderr)
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
