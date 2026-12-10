#!/usr/bin/env python3
"""The full local checks of one commit, in one command, before a review or a release.

    python3 -B tools/full_checks.py --repo REPO --base BASE --ref REF
        [--work DIR] [--tests MODULE ...] [--env-matrix changed|all] [--only STEP] [--skip STEP]
        [--previous REPORT] [--json]

REF is exported with `git archive` into WORK/src (then `git init -q` there), so the checks see exactly the
commit: no uncommitted or untracked file. Every step runs that copy's own tools in a clean environment: only
HOME (an empty folder in WORK), PATH (--path), LANG=C.UTF-8 and TERM=dumb, so no pai, agent, git or key
variable of the caller reaches it. REPO is only read: its working tree, index and refs are not changed.

Steps, in order (each one's full output goes to WORK/logs/<step>.log):
  publish-check     swarm/publish_check.py on the commits BASE..REF                       needs git
  verify            tools/verify.py (a step it skips itself is counted in its line)
  strict-tests      tools/strict_unittest.py tests
  strict-workbench  tools/strict_unittest.py swarm/tests --jobs 4                        needs git, tmux
  nogit-tests       unittest discover -s tests, with a PATH that holds the programs of
                    --path except git, tmux, gh and uv (like a userspace without them)
  env-matrix        the test modules this range changed, each in three calling environments that are
                    not clean on purpose (see below)
  inventory         tools/command_inventory.py --check-examples
  unittests         python3 -m unittest MODULE ...                                       needs --tests
  smoke             tools/real_agent_smoke.sh --fake (the fake agent; free)              needs bash, git
  rehearsal         tools/worktree_rehearsal.py --publish (local remote, fake gh)        needs git
  doc-check         tools/doc_check.py --schema docs/frontmatter.schema.json
  diff-check        git diff --check BASE REF, in REPO                                   needs git

env-matrix: every other step starts in a clean environment, so a test that only passes there (it needs the
caller's TMPDIR, a terminal, a SIGHUP that acts, or git on PATH) is never caught by them. This step gives the tests
the opposite on purpose, one environment at a time, and runs `tools/strict_unittest.py DIR --pattern MODULE` for
every module of tests/ and swarm/tests/ that BASE..REF added, copied, renamed or changed:
  nohup   SIGHUP and SIGQUIT ignored (what `nohup cmd &` in a script gives; SIGINT too when the step starts, and
          strict_unittest takes it back, as it does for any caller) and the output a file
  tmpdir  TMPDIR is a new folder outside WORK (made for the step, removed when it ends)
  nogit   a PATH without git, tmux, gh and uv, as in nogit-tests
The report has one line per environment (PASS or FAIL, and the modules that failed); a module is run in each
environment as its own process, so its failure is named. --env-matrix all runs every module of both folders
instead (slow); with the default `changed`, a range that changed no test module is SKIPPED with that reason. A test
that needs git or tmux must skip itself when it is missing, as the tests of this repository do; one that does not
fails in `nogit` (that is the point). Not caught: a failure that depends on load or timing, not on the environment;
a change to product code that touches no test module (use --env-matrix all). A module that fails in all three
environments is most likely not an environment problem: run it in a clean one first.

Each step ends as PASS, FAIL or SKIPPED with the reason (a missing program or a tool the commit does not
have, --only, --skip, no --tests). A failed step does not stop the others. A skipped step was not checked.
--only and --skip take step names, may be repeated and may hold a comma-separated list.

WORK must be new or empty and outside the repository (default: a new folder under the temporary folder); it is
kept, with report.json (what --json prints). Paths are printed from ~ or $TMPDIR, never as other absolute
paths, and no environment value is printed; the logs hold the tools' own output as it is.

The report holds an `environment` of the run, read when it starts: the signals the caller ignored (SigIgn of
/proc/self/status, by name, without SIGPIPE and SIGXFSZ, which python ignores itself), whether the run looks
like one under nohup (SIGHUP ignored and output not on a terminal; a guess), umask, `ulimit -n`, the git version, the load average and the CPU count. With --previous
(an earlier report.json) a step that fails while the environment differs from that report gets one more line
below its FAIL line, naming what differs (load average and CPU count are not compared: they always move). A previous
report with no `environment` (any made before the fingerprint existed), one that is not an object or is empty, or a damaged one is not compared: no line; one that holds only some fields is compared on those. The
steps are started with HUP, INT and TERM at their default action, whatever the caller ignored, so an ignored
SIGHUP does not reach the tests; the fingerprint still says it was ignored.

Exit: 0 no step failed and at least one passed; 1 a step failed, or nothing was checked; 2 cannot start;
130 interrupted. Linux and macOS only. A process a step puts in a session of its own (a tmux server) is not
stopped by --timeout or Ctrl-C.
"""
import argparse
import json
import os
import re
import resource
import shutil
import signal
import subprocess
import sys
import tarfile
import tempfile
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from strict_unittest import default_sigint  # noqa: E402

DEFAULT_PATH = "/usr/local/bin:/usr/bin:/bin"
NOT_IN_NOGIT = ("git", "tmux", "gh", "uv", "uvx")  # and git-*
MATRIX_DIRS = ("tests", "swarm/tests")
MATRIX_ENVIRONMENTS = ("nohup", "tmpdir", "nogit")
SOCKET_MAX = 107  # sun_path is 108 bytes on Linux, with the closing NUL

RAN = r"^(Ran \d+ tests?) in "
VERDICT = r"^((?:OK|FAILED)(?: \(.*\))?)$"
STRICT = r"^(strict_unittest: (?:OK|FAILED).*)$"
PARALLEL = r"^(strict_unittest: (?:OK \(\d+ modules|FAILED \(modules).*)$"  # not one module's own line

# name, the tool of the commit it runs (None: not a file of the commit), programs it needs, summary lines
STEPS = (
    ("publish-check", "swarm/publish_check.py", ("python3", "git"),
     (r"^(publication check: OK, no AI attribution in \d+ item\(s\))", r"^(publication check: (?!OK).*)")),
    ("verify", "tools/verify.py", ("python3",), (r"^(verify: \d+ passed, \d+ failed, \d+ skipped)",)),
    ("strict-tests", "tools/strict_unittest.py", ("python3",), (RAN, VERDICT, STRICT)),
    ("strict-workbench", "tools/strict_unittest.py", ("python3", "git", "tmux"), (RAN, PARALLEL)),
    ("nogit-tests", "tests", ("python3",), (RAN, VERDICT)),
    ("env-matrix", "tools/strict_unittest.py", ("python3",), ()),
    ("inventory", "tools/command_inventory.py", ("python3",), (r"^(examples: .*)",)),
    ("unittests", None, ("python3",), (RAN, VERDICT)),
    ("smoke", "tools/real_agent_smoke.sh", ("python3", "bash", "git"), (r"^(result: .*)",)),
    ("rehearsal", "tools/worktree_rehearsal.py", ("python3", "git"),
     (r"^(Rehearsal complete: .*|REHEARSAL FAILED.*)",)),
    ("doc-check", "tools/doc_check.py", ("python3",), (r"^(doc_check: .*)",)),
    ("diff-check", None, ("git",), ()),
)
NAMES = tuple(s[0] for s in STEPS)


class CannotStart(Exception):
    pass


def under(path, root):
    return path == root or path.startswith(root.rstrip(os.sep) + os.sep)


def roots(path):
    """The spellings of a folder (as given and with links resolved), longest first."""
    return sorted({os.path.abspath(path), os.path.realpath(path)}, key=len, reverse=True)


def show(path):
    """PATH as it may be printed: from ~, from $TMPDIR, relative to here, or its last name only."""
    real = os.path.realpath(path)
    home = os.path.expanduser("~")
    for base, label in ((home, "~"), (tempfile.gettempdir(), "$TMPDIR")):
        if base and base != os.sep:
            for p in (os.path.abspath(path), real):
                for r in roots(base):
                    if under(p, r):
                        return label + p[len(r):]
    rel = os.path.relpath(real)
    return rel if not rel.startswith("..") else ".../" + os.path.basename(real)


def scrub(text, work):
    """A line of a tool's output as it may be printed: no absolute path other than below ~ or $WORK."""
    for folder, label in ((work, "$WORK"), (os.path.expanduser("~"), "~")):
        for r in roots(folder):
            if r != os.sep:
                text = re.sub(re.escape(r) + r"(?![\w.-])", lambda m: label, text)
    return re.sub(r"""(?<![\w.~$/-])/[^\s'"():,;=\[\]]+""", "<path>", text)


def summary(log, patterns):
    """The last line of LOG matching each of PATTERNS, joined."""
    found = []
    for pat in patterns:
        hits = re.findall(pat, log, re.M)
        if hits:
            found.append(hits[-1].strip())
    return "; ".join(found)


def git(program, repo, env, *args, **kw):
    return subprocess.run([program, "-C", repo] + list(args), env=env, stdin=subprocess.DEVNULL,
                          stderr=subprocess.PIPE, **dict({"stdout": subprocess.PIPE}, **kw))


def commit_of(program, repo, env, option, name):
    p = git(program, repo, env, "rev-parse", "--verify", "--quiet", "--end-of-options", name + "^{commit}")
    if p.returncode != 0:
        raise CannotStart("%s %s is not a commit of the repository" % (option, name))
    return p.stdout.decode().strip()


def repository_folders(program, repo, env):
    """Every folder the repository owns: its git folder and all its worktrees."""
    found = []
    for flag in ("--absolute-git-dir", "--git-common-dir", "--show-toplevel"):
        p = git(program, repo, env, "rev-parse", flag)
        if p.returncode == 0 and p.stdout.strip():
            found.append(os.path.join(os.path.abspath(repo), os.fsdecode(p.stdout.rstrip(b"\n"))))
    p = git(program, repo, env, "worktree", "list", "--porcelain")
    if p.returncode != 0:
        raise CannotStart("--repo %s is not a git repository" % show(repo))
    found += [os.fsdecode(line[9:]) for line in p.stdout.split(b"\n") if line.startswith(b"worktree ")]
    return [os.path.realpath(f) for f in found]


def export(program, repo, env, sha, work, src):
    """The files of commit SHA in the new folder SRC, which is then an empty git repository."""
    tar = os.path.join(work, "src.tar")
    with open(tar, "wb") as f:
        p = git(program, repo, env, "archive", "--format=tar", sha, stdout=f)
    if p.returncode != 0:
        raise CannotStart("git archive failed (exit %d)" % p.returncode)
    os.makedirs(src)
    with tarfile.open(tar) as t:
        if hasattr(tarfile, "tar_filter"):
            t.extractall(src, filter="tar")
        else:
            t.extractall(src)
    os.remove(tar)
    if git(program, src, env, "init", "-q").returncode != 0:
        raise CannotStart("git init in the exported copy failed")


def nogit_path(path, folder):
    """FOLDER with a link to every program on PATH except git, tmux, gh and uv; the first one of a name wins."""
    os.makedirs(folder)
    for d in path.split(os.pathsep):
        if not os.path.isdir(d):
            continue
        for name in sorted(os.listdir(d)):
            full, link = os.path.join(os.path.abspath(d), name), os.path.join(folder, name)
            if name in NOT_IN_NOGIT or name.startswith("git-") or os.path.lexists(link):
                continue
            if os.path.isfile(full) and os.access(full, os.X_OK):
                os.symlink(full, link)
    return folder


SHORT_FOLDERS = []  # short folders made in /tmp for verify; removed when the run ends


def verify_folder(work):
    """Where verify keeps its files: WORK/pv, or a short folder in /tmp when tmux's socket there would not fit."""
    folder = os.path.join(work, "pv")
    if len(os.fsencode(os.path.join(folder, "tmp", "tmux-%d" % os.getuid(), "default"))) <= SOCKET_MAX:
        return folder
    SHORT_FOLDERS.append(tempfile.mkdtemp(prefix="pai-pv-", dir="/tmp"))
    return os.path.join(SHORT_FOLDERS[-1], "pv")


def command(name, a, work, repo, base, sha):
    py = ["python3", "-B"]
    return {
        "publish-check": lambda: py + ["swarm/publish_check.py", "--repo", repo, "--range", "%s..%s" % (base, sha)],
        "verify": lambda: py + ["tools/verify.py", "--work", verify_folder(work)],
        "strict-tests": lambda: py + ["tools/strict_unittest.py", "tests"],
        "strict-workbench": lambda: py + ["tools/strict_unittest.py", "swarm/tests", "--jobs", "4"],
        "nogit-tests": lambda: py + ["-W", "error::ResourceWarning", "-m", "unittest", "discover", "-s", "tests"],
        "inventory": lambda: py + ["tools/command_inventory.py", "--check-examples"],
        "unittests": lambda: py + ["-m", "unittest"] + a.tests,
        "smoke": lambda: ["bash", "tools/real_agent_smoke.sh", "--fake"],
        "rehearsal": lambda: py + ["tools/worktree_rehearsal.py", "--publish", "--dir", os.path.join(work, "wtr")],
        "doc-check": lambda: py + ["tools/doc_check.py", "--schema", "docs/frontmatter.schema.json"],
        "diff-check": lambda: ["git", "-C", repo, "diff", "--check", base, sha],
    }[name]()


PYTHON_IGNORES = ("SIGPIPE", "SIGXFSZ")  # python ignores these two itself at start: a caller's choice is not visible


def ignored_signals():
    """The names of the signals this process ignores, from SigIgn in /proc/self/status ([] where there is none),
    without the two python ignores itself."""
    try:
        with open("/proc/self/status") as f:
            mask = next(int(l.split()[1], 16) for l in f if l.startswith("SigIgn:"))
    except (OSError, StopIteration, ValueError, IndexError):
        return []
    names = [signal.Signals(n).name for n in range(1, 65) if mask >> (n - 1) & 1 and n in signal.Signals._value2member_map_]
    return [n for n in names if n not in PYTHON_IGNORES]


def fingerprint(program, env):
    """What of the machine and the caller can change how the checks end; read once, before the steps."""
    ignored = ignored_signals()
    umask = os.umask(0)
    os.umask(umask)
    try:
        v = subprocess.run([program, "--version"], env=env, stdin=subprocess.DEVNULL, capture_output=True, timeout=20)
        version = v.stdout.decode(errors="replace").strip() if v.returncode == 0 else "unknown"
    except (OSError, subprocess.SubprocessError):
        version = "unknown"
    try:
        load = [round(x, 2) for x in os.getloadavg()]
    except OSError:
        load = None
    try:
        files = resource.getrlimit(resource.RLIMIT_NOFILE)[0]
    except (OSError, ValueError):
        files = None
    return {"ignored_signals": ignored, "nohup": "SIGHUP" in ignored and not sys.stdout.isatty(),
            "umask": "%04o" % umask, "ulimit_n": files, "git": version, "load_average": load,
            "cpus": os.cpu_count()}


COMPARED = ("ignored_signals", "nohup", "umask", "ulimit_n", "git")  # load average and CPU count always move


def differs(now, before):
    """The compared fields of two fingerprints that are not equal, as 'name: before -> now'; [] when the same,
    and [] when BEFORE is not a fingerprint (no `environment` in an older report, or a damaged one). Only the fields
    BEFORE holds are compared: `{}` and an object without any compared field give [], a partial one is compared on
    what it has (a field it lacks is not "None -> something")."""
    if not isinstance(before, dict):
        return []
    return ["%s: %s -> %s" % (k, before[k], now.get(k)) for k in COMPARED if k in before and now.get(k) != before[k]]


def default_signals():
    """In a step's process before it runs: the signals a caller may have ignored act as usual again (SIGHUP and
    SIGQUIT are what `nohup cmd &` in a script leaves ignored; SIGINT and SIGTERM what other callers do)."""
    for sig in (signal.SIGHUP, signal.SIGINT, signal.SIGQUIT, signal.SIGTERM):
        signal.signal(sig, signal.SIG_DFL)


def stop_group(proc, first):
    """Stop the step and everything it started in its process group: FIRST, then SIGKILL."""
    for sig, wait in ((first, 5), (signal.SIGKILL, 5)):
        try:
            os.killpg(proc.pid, sig)
        except (ProcessLookupError, PermissionError):
            break
        try:
            proc.wait(timeout=wait)
        except subprocess.TimeoutExpired:
            continue
    proc.wait()


def run(argv, cwd, env, log, timeout, preexec=None):
    """The exit status of ARGV with its output in the file LOG, or a text saying why there is none."""
    with open(log, "wb") as f:
        try:
            proc = subprocess.Popen(argv, cwd=cwd, env=env, stdin=subprocess.DEVNULL, stdout=f,
                                    stderr=subprocess.STDOUT, start_new_session=True,
                                    preexec_fn=preexec or default_signals)
        except OSError as e:
            f.write(("cannot start: %s\n" % e).encode())
            return "cannot start (%s)" % e.strerror
        try:
            try:
                ARMED[0] = True  # a signal that came since the step started is taken now, inside this try
                if PENDING:
                    raise KeyboardInterrupt
                rc = proc.wait(timeout=timeout)
            finally:
                ARMED[0] = False
        except subprocess.TimeoutExpired:
            stop_group(proc, signal.SIGTERM)
            return "timeout after %ds" % timeout
        except KeyboardInterrupt:
            stop_group(proc, signal.SIGINT)
            raise
        stop_group(proc, signal.SIGKILL)  # whatever the step left running in its group
        return rc


def ignore_hangup_and_friends():
    """In a step's process before it runs (the `nohup` environment): what `nohup cmd &` in a script leaves ignored."""
    for sig in (signal.SIGHUP, signal.SIGINT, signal.SIGQUIT):
        signal.signal(sig, signal.SIG_IGN)


def matrix_modules(program, repo, env, base, sha, src, which):
    """The test modules (paths from the root) of the folders in MATRIX_DIRS: all of them, or those BASE..SHA changed
    (None when git cannot say)."""
    if which == "all":
        return [d + "/" + n for d in MATRIX_DIRS if os.path.isdir(os.path.join(src, d))
                for n in sorted(os.listdir(os.path.join(src, d))) if re.fullmatch(r"test_\w+\.py", n)]
    p = git(program, repo, env, "diff", "--name-only", "-z", "--diff-filter=ACMR", base, sha)
    if p.returncode != 0:
        return None
    found = [os.fsdecode(n) for n in p.stdout.split(b"\0") if n]
    return sorted(n for n in found if re.fullmatch(r"(?:%s)/test_\w+\.py" % "|".join(MATRIX_DIRS), n)
                  and os.path.isfile(os.path.join(src, n)))


def env_matrix(modules, env, work, src, timeout):
    """Run each of MODULES in the three environments. Returns (result, detail, rows): a row per environment."""
    tmp = tempfile.mkdtemp(prefix="pai-em-")
    try:
        setups = {
            "nohup": (env, ignore_hangup_and_friends),
            "tmpdir": (dict(env, TMPDIR=tmp), None),
            "nogit": (dict(env, PATH=nogit_path(env["PATH"], os.path.join(work, "nogit-bin-matrix"))), None),
        }
        rows = []
        for label in MATRIX_ENVIRONMENTS:
            step_env, preexec = setups[label]
            failed = []
            for module in modules:
                folder, name = module.rsplit("/", 1)
                log = os.path.join(work, "logs", "env-matrix", label, module.replace("/", "-") + ".log")
                os.makedirs(os.path.dirname(log), exist_ok=True)
                argv = ["python3", "-B", "tools/strict_unittest.py", folder, "--pattern", name]
                if run(argv, src, step_env, log, timeout, preexec) != 0:
                    failed.append(module)
            rows.append({"environment": label, "result": "FAIL" if failed else "PASS", "modules": len(modules),
                         "failed": failed})
        bad = ["%s: %s" % (r["environment"], ", ".join(r["failed"])) for r in rows if r["failed"]]
        if bad:
            return "FAIL", "; ".join(bad) + "; see logs/env-matrix", rows
        return "PASS", "%d module(s) in %d environments" % (len(modules), len(rows)), rows
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def names(parser, option, values):
    out = [n for v in values or () for n in v.split(",") if n]
    unknown = [n for n in out if n not in NAMES]
    if unknown:
        parser.error("%s: no step called %s (steps: %s)" % (option, ", ".join(unknown), ", ".join(NAMES)))
    return out


def parse(argv):
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0],
                                 formatter_class=argparse.RawDescriptionHelpFormatter, epilog=__doc__.split("\n\n", 1)[1])
    ap.add_argument("--repo", required=True, help="the repository or worktree that holds the commits (only read)")
    ap.add_argument("--base", required=True, help="the commit REF is compared with (publish-check, diff-check)")
    ap.add_argument("--ref", required=True, help="the commit to check")
    ap.add_argument("--work", help="a new or empty folder outside the repository, kept (default: a new temporary one)")
    ap.add_argument("--tests", nargs="+", action="extend", default=[], metavar="MODULE",
                    help="unittests step: extra test modules to run by name")
    ap.add_argument("--env-matrix", choices=("changed", "all"), default="changed",
                    help="env-matrix step: the test modules BASE..REF changed (default) or every module")
    ap.add_argument("--only", action="append", metavar="STEP", help="run only these steps")
    ap.add_argument("--skip", action="append", metavar="STEP", help="do not run these steps")
    ap.add_argument("--previous", metavar="REPORT",
                    help="an earlier report.json: a failing step says what differs in the environment from it")
    ap.add_argument("--path", default=DEFAULT_PATH, help="PATH of the steps (default: %(default)s)")
    ap.add_argument("--timeout", type=int, default=3600, help="seconds each step may take (default: %(default)s)")
    ap.add_argument("--json", action="store_true", help="print the report as JSON; progress goes to stderr")
    a = ap.parse_args(argv)
    a.only, a.skip = names(ap, "--only", a.only), names(ap, "--skip", a.skip)
    if a.timeout <= 0:
        ap.error("--timeout takes a number of seconds above 0")
    return a


def prepare(a):
    """(git, repo, base, ref, work, env): everything checked before a folder is made."""
    if os.name != "posix":
        raise CannotStart("this tool needs Linux or macOS")
    path = os.pathsep.join(os.path.abspath(d) for d in a.path.split(os.pathsep) if d)
    program = shutil.which("git", path=path) if path else None
    if not program:
        raise CannotStart("git is not on the steps' PATH (--path); the commit cannot be exported")
    repo = os.path.abspath(a.repo)
    if not os.path.isdir(repo):
        raise CannotStart("--repo %s is not a folder" % show(repo))
    env = {"HOME": os.devnull, "PATH": path, "LANG": "C.UTF-8", "TERM": "dumb"}
    folders = repository_folders(program, repo, env)
    base = commit_of(program, repo, env, "--base", a.base)
    sha = commit_of(program, repo, env, "--ref", a.ref)
    if a.work:
        work = os.path.abspath(a.work)
        if any(under(os.path.realpath(work), f) for f in folders):
            raise CannotStart("--work %s is inside the repository; give a folder outside it" % show(work))
        if os.path.lexists(work) and (not os.path.isdir(work) or os.listdir(work)):
            raise CannotStart("--work %s exists and is not an empty folder" % show(work))
        os.makedirs(work, exist_ok=True)
    else:
        work = tempfile.mkdtemp(prefix="pai-full-")
    env["HOME"] = os.path.join(work, "home")
    return program, repo, base, sha, work, env


ARMED = [False]  # True where an interrupt may end the code at once: starting up, and waiting for a step
PENDING = []  # signals that came anywhere else; the run takes them at the next step and ends as interrupted


def interrupt(signum, frame):
    """The handler of SIGINT, SIGTERM and SIGHUP. Raising KeyboardInterrupt anywhere would end the run in the
    bookkeeping between two steps (or right after a step started) with a traceback and no report, or leave the
    step running; so it is raised only where it is handled, and is otherwise remembered."""
    if ARMED[0]:
        ARMED[0] = False
        raise KeyboardInterrupt
    PENDING.append(signum)


def main(argv=None):
    default_sigint()
    for sig in (signal.SIGINT, signal.SIGTERM, signal.SIGHUP):
        if signal.getsignal(sig) != signal.SIG_IGN:
            signal.signal(sig, interrupt)
    ARMED[0], PENDING[:] = True, []
    a = parse(argv)
    try:
        program, repo, base, sha, work, env = prepare(a)
        os.makedirs(env["HOME"])
        logs, src = os.path.join(work, "logs"), os.path.join(work, "src")
        os.makedirs(logs)
        export(program, repo, env, sha, work, src)
        ARMED[0] = False
    except KeyboardInterrupt:
        print("full_checks: interrupted before the first step", file=sys.stderr)
        return 130
    except CannotStart as e:
        print("full_checks: cannot start: %s" % e, file=sys.stderr)
        return 2
    except (OSError, tarfile.TarError) as e:
        print("full_checks: cannot start: %s" % (getattr(e, "strerror", None) or type(e).__name__), file=sys.stderr)
        return 2
    ARMED[0] = False

    out = sys.stderr if a.json else sys.stdout
    environment = fingerprint(program, env)
    before = None
    if a.previous:
        try:
            with open(a.previous, encoding="utf-8") as f:
                before = json.load(f).get("environment")
        except (OSError, ValueError, AttributeError):
            print("full_checks: --previous %s is not a readable report; no environment comparison" % show(a.previous),
                  file=sys.stderr)

    def say(text):
        print(text, file=out, flush=True)

    say("full checks of %s (base %s) in %s" % (sha[:12], base[:12], show(work)))
    rows, interrupted, matrix = [], False, []
    for name, tool, needs, patterns in STEPS:
        result, detail, seconds, log = "SKIPPED", "", None, None
        lacking = [n for n in needs if not shutil.which(n, path=env["PATH"])]
        interrupted = interrupted or bool(PENDING)
        if interrupted:
            detail = "interrupted"
        elif a.only and name not in a.only:
            detail = "not in --only"
        elif name in a.skip:
            detail = "--skip"
        elif name == "unittests" and not a.tests:
            detail = "no modules named (--tests MODULE ...)"
        elif tool and not os.path.exists(os.path.join(src, tool)):
            detail = "not in this commit: %s" % tool
        elif lacking:
            detail = "not on PATH: %s" % ", ".join(lacking)
        elif name == "env-matrix" and (modules := matrix_modules(program, repo, env, base, sha, src, a.env_matrix)) is None:
            result, detail = "FAIL", "git could not list the files BASE..REF changed"
        elif name == "env-matrix" and not modules:
            detail = "no test module of tests/ or swarm/tests changed in BASE..REF (--env-matrix all runs every module)"
        elif name == "env-matrix":
            say("... %s" % name)
            log = "logs/env-matrix"
            t0 = time.time()
            try:
                result, detail, matrix = env_matrix(modules, env, work, src, a.timeout)
            except KeyboardInterrupt:
                result, detail, interrupted = "FAIL", "interrupted", True
            except OSError as e:
                result, detail = "FAIL", "cannot prepare the step (%s)" % e.strerror
            seconds = round(time.time() - t0, 1)
        else:
            say("... %s" % name)
            log = "logs/%s.log" % name
            t0 = time.time()
            try:
                step_env = env
                if name == "nogit-tests":
                    step_env = dict(env, PATH=nogit_path(env["PATH"], os.path.join(work, "nogit-bin")))
                rc = run(command(name, a, work, repo, base, sha), src, step_env, os.path.join(work, log), a.timeout)
            except KeyboardInterrupt:
                rc, interrupted = "interrupted", True
            except OSError as e:
                rc = "cannot prepare the step (%s)" % e.strerror
            seconds = round(time.time() - t0, 1)
            result = "PASS" if rc == 0 else "FAIL"
            try:
                with open(os.path.join(work, log), errors="replace") as f:
                    text = f.read()
            except OSError:
                text, log = "", None
            told = scrub(summary(text, patterns), work)[:240]
            if result == "PASS":
                detail = told
            else:
                why = "exit %s" % rc if isinstance(rc, int) else rc
                detail = "; ".join(x for x in (why, told, "see %s" % log if log else "") if x)
        rows.append({"step": name, "result": result, "detail": detail, "seconds": seconds, "log": log})
        took = "" if seconds is None else "%.0fs  " % seconds
        say("%-7s %-16s %s%s" % (result, name, took, detail))
        if name == "env-matrix" and matrix:
            rows[-1]["environments"] = matrix
            for r in matrix:
                say("        %-7s %s" % (r["environment"], "FAIL  " + ", ".join(r["failed"]) if r["failed"]
                                          else "PASS  %d module(s)" % r["modules"]))
        if result == "FAIL" and before:
            moved = differs(environment, before)
            if moved:
                rows[-1]["environment_differs"] = moved
                say("        note: the environment differs from the previous report (%s)" % "; ".join(moved))

    interrupted = interrupted or bool(PENDING)
    count = {r: sum(x["result"] == r for x in rows) for r in ("PASS", "FAIL", "SKIPPED")}
    ok = not interrupted and not count["FAIL"] and count["PASS"] > 0
    report = {"ok": ok, "interrupted": interrupted, "ref": sha, "base": base, "work": show(work),
              "environment": environment,
              "passed": count["PASS"], "failed": count["FAIL"], "skipped": count["SKIPPED"], "steps": rows}
    text = json.dumps(report, indent=1) + "\n"
    with open(os.path.join(work, "report.json"), "w", encoding="utf-8") as f:
        f.write(text)
    say("\nfull checks of %s: %d passed, %d failed, %d skipped   (logs: %s)" % (
        sha[:12], count["PASS"], count["FAIL"], count["SKIPPED"], show(os.path.join(work, "logs"))))
    for r in rows:
        if r["result"] != "PASS":
            say("  %-7s %-16s %s" % (r["result"], r["step"], r["detail"]))
    if not count["FAIL"] and not count["PASS"]:
        say("  nothing was checked")
    if a.json:
        sys.stdout.write(text)
    for folder in SHORT_FOLDERS:
        shutil.rmtree(folder, ignore_errors=True)
    return 130 if interrupted else 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
