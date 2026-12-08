"""Shared fixtures: disposable repositories with a local bare `origin`, an isolated tmux
server, an isolated pai-swarm home, fake Claude and fake gh. Nothing here touches your
repositories, your tmux server, your Claude configuration or the network."""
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

HERE = os.path.dirname(os.path.abspath(__file__))
SWARM = os.path.dirname(HERE)
sys.path.insert(0, os.path.join(os.path.dirname(SWARM), "tools"))
from strict_unittest import CALLER_ENV  # noqa: E402  the one list of variables a test must not inherit
CLI = os.path.join(SWARM, "pai_swarm.py")
FAKE_RC = os.path.join(HERE, "fake_claude_rc.py")
FAKE_HEADLESS = os.path.join(HERE, "fake_claude.py")
FAKE_GH = os.path.join(HERE, "fake_gh.py")
HUMAN = {"GIT_AUTHOR_NAME": "Ada Human", "GIT_AUTHOR_EMAIL": "ada@example.org",
         "GIT_COMMITTER_NAME": "Ada Human", "GIT_COMMITTER_EMAIL": "ada@example.org"}
LANES = ("release", "extraction", "demo", "workbooks")
# The dispatch settle window for every test with a fake agent (R6-COR-007): a fake shows its input box
# at once, so waiting for it to "settle" only costs time. Tests of the window itself use the shipped 3 s.
FAKE_SETTLE = "0.2"
needs_git = unittest.skipUnless(shutil.which("git"), "git is not installed")
needs_tmux = unittest.skipUnless(shutil.which("git") and shutil.which("tmux") and os.path.isdir("/proc"),
                                 "needs git, tmux and /proc")


def tmux_reports_bracketed_paste():
    """True when this tmux has #{bracket_paste_flag} (3.8 does; 3.5a does not)."""
    if not shutil.which("tmux"):
        return False
    sock = os.path.join(tempfile.mkdtemp(prefix="pt", dir="/tmp"), "s")
    try:
        subprocess.run(["tmux", "-S", sock, "-f", os.devnull, "new-session", "-d", "sleep 5"], capture_output=True)
        p = subprocess.run(["tmux", "-S", sock, "display-message", "-p", "[#{bracket_paste_flag}]"], capture_output=True, text=True)
        return p.stdout.strip() in ("[0]", "[1]")
    finally:
        subprocess.run(["tmux", "-S", sock, "kill-server"], capture_output=True)
        shutil.rmtree(os.path.dirname(sock), ignore_errors=True)


# Host variables a test must never inherit: the operator's tmux server, a real JEV key, a git
# override, a repository a git hook exported, or the host's own git identity and pager.
HOST_ONLY = ("TMUX", "TMUX_PANE", "TYPESAFE_API_KEY", "PAI_SWARM_GIT", "GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE",
             "GIT_OBJECT_DIRECTORY", "GIT_ALTERNATE_OBJECT_DIRECTORIES", "GIT_COMMON_DIR", "GIT_NAMESPACE",
             "GIT_CEILING_DIRECTORIES", "GIT_EDITOR", "GIT_SEQUENCE_EDITOR", "GIT_PAGER", "BASH_ENV", "ENV",
             "ANTHROPIC_API_KEY", "ANTHROPIC_CUSTOM_HEADERS")


# The one choke point for every module that imports this file: nothing of the caller's pai configuration survives in
# os.environ (PAI_ROUND_HOME, PAI_ROUND_CONFIG, PAI_CONFIG, PAI_HOME, PAI_VAULT_DIR, PAI_SWARM_HOME, VAULT, ... the
# strict_unittest.CALLER_ENV list), whether or not the run went through tools/strict_unittest.py. A test that wants one sets
# it itself. HOME is not changed here (a fixture does it, see isolated_env / isolate_environ below).
for _k in CALLER_ENV + ("VAULT", "PAI_ROUND"):
    os.environ.pop(_k, None)
# In-process JEV calls in tests (mock endpoints) never append to the operator's usage log.
os.environ.setdefault("PAI_JEV_USAGE_LOG", os.devnull)


# Git's own isolation for every repository a test builds: no system configuration, no user configuration (the
# per-variable GIT_CONFIG_GLOBAL below), and no automatic maintenance. A `git commit` otherwise starts
# `git maintenance run --auto --quiet --detach`, a detached process that can outlive the test and its folder.
# GIT_CONFIG_COUNT is git's own way to set configuration from the environment (git 2.31 or newer).
#
# The environment is NOT enough for a push to a local bare repository: git runs `receive-pack` there as a child
# in the bare repository, and a local transport does not pass on the repository-scoped variables (GIT_CONFIG_COUNT
# and its KEY/VALUE pairs, GIT_CONFIG_PARAMETERS, which is `git -c`) to it; measured with trace2 on git 2.56, a push
# started one `git maintenance run --auto --quiet --detach` each time, and none once the bare repository itself said
# `receive.autogc false`. So every bare repository a test makes also carries QUIET_BARE in its own configuration
# (`quiet_bare`, below), which receive-pack does read. swarm/tests/test_git_isolation.py counts the maintenance
# processes of a push and scans every file that makes a bare repository.
GIT_ISOLATION = {"GIT_CONFIG_NOSYSTEM": "1", "GIT_CONFIG_COUNT": "2", "GIT_CONFIG_KEY_0": "maintenance.auto",
                 "GIT_CONFIG_VALUE_0": "false", "GIT_CONFIG_KEY_1": "gc.auto", "GIT_CONFIG_VALUE_1": "0"}


# Written into the configuration of every bare repository a test makes (see the note above GIT_ISOLATION):
# `receive.autogc` is what `receive-pack` asks about after a push; the other two are the same two as GIT_ISOLATION.
QUIET_BARE = (("receive.autogc", "false"), ("maintenance.auto", "false"), ("gc.auto", "0"))


def quiet_bare(path):
    """Turn the automatic maintenance off in the bare repository at PATH itself: a push into it starts none."""
    for key, value in QUIET_BARE:
        subprocess.run(["git", "-C", path, "config", key, value], check=True, env=hermetic_env(), capture_output=True)


def default_signals():
    """For `preexec_fn`: HUP, INT and TERM act as usual in the child, whatever the test run itself ignores. A run
    under `nohup` or `trap '' HUP` has SIGHUP ignored, and an ignored signal stays ignored across exec, so every
    process a test starts would inherit it (the 1203 and 1207 checks misread that as an unstable machine)."""
    for sig in (signal.SIGHUP, signal.SIGINT, signal.SIGTERM):
        signal.signal(sig, signal.SIG_DFL)


def hermetic_env(base=None, **extra):
    """A copy of the environment for a test's subprocess that does not depend on the host:
    no global or system git configuration, a fixed test identity (HUMAN), no terminal prompts,
    and none of HOST_ONLY. `extra` is applied last; a value of None removes that variable."""
    e = dict(os.environ if base is None else base)
    for k in HOST_ONLY:
        e.pop(k, None)
    e.update(GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_SYSTEM=os.devnull, GIT_TERMINAL_PROMPT="0", **HUMAN, **GIT_ISOLATION)
    for k, v in extra.items():
        if v is None:
            e.pop(k, None)
        else:
            e[k] = v
    return e


# Also read to find a vault or a round, but not in strict_unittest.CALLER_ENV (which is the list of the runner, kept in one
# place and not copied here): the vault variable and the current round. Nothing else is added to it.
ALSO_ISOLATED = ("VAULT", "PAI_ROUND")


def isolated_env(tmp, base=None, **extra):
    """A copy of the environment for a test that resolves pai configuration, a vault or a round: every variable of
    strict_unittest.CALLER_ENV (PAI_ROUND_HOME, PAI_ROUND_CONFIG, PAI_CONFIG, PAI_HOME, PAI_VAULT_DIR, PAI_SWARM_HOME, ...)
    and VAULT and PAI_ROUND are removed, and HOME is TMP. A test that wants one of them passes it in `extra` (None removes).
    A bare `python3 -m unittest` run, without tools/strict_unittest.py, must not reach the operator's vault (P8-ISO-002)."""
    e = hermetic_env(base)
    for k in CALLER_ENV + ALSO_ISOLATED:
        e.pop(k, None)
    e["HOME"] = tmp
    return hermetic_env(e, **extra)


def isolate_environ(case, tmp, **extra):
    """isolated_env() applied to os.environ itself for the length of CASE (restored by a cleanup): for a fixture whose
    code under test runs in the test process and reads os.environ. Call it first in setUp."""
    patcher = mock.patch.dict(os.environ, {})
    patcher.start()
    case.addCleanup(patcher.stop)
    for k in CALLER_ENV + ALSO_ISOLATED:
        os.environ.pop(k, None)
    os.environ["HOME"] = tmp
    for k, v in extra.items():
        if v is None:
            os.environ.pop(k, None)
        else:
            os.environ[k] = v


def git(cwd, *args, check=True, env=None):
    e = hermetic_env(**(env or {}))
    p = subprocess.run(["git", "-C", cwd] + list(args), capture_output=True, text=True, env=e,
                       preexec_fn=default_signals)
    if check and p.returncode != 0:
        raise AssertionError("git %s failed: %s" % (" ".join(args), p.stderr))
    return p.stdout.strip()


def commit(cwd, name, text, message):
    with open(os.path.join(cwd, name), "w") as f:
        f.write(text)
    git(cwd, "add", name)
    git(cwd, "commit", "-q", "-m", message)
    return git(cwd, "rev-parse", "HEAD")


def short_tmpdir(case, longest=60):
    """For a test whose assertions need short paths (pai clips a long line of evidence with "…"):
    when the temporary folder's own path is longer than `longest`, the test's temporary folders
    are made under /tmp instead. Call it first in setUp; it is undone after the test."""
    if os.name == "posix" and len(tempfile.gettempdir()) > longest:
        case.addCleanup(setattr, tempfile, "tempdir", tempfile.tempdir)
        tempfile.tempdir = "/tmp"


def reap_when_killed(case, folder):
    """Whatever ends this test run, even SIGKILL or a runner's timeout (which skip every addCleanup), the tmux
    servers with a socket under FOLDER are stopped and FOLDER removed (also a tree sealed read-only). A detached process holds the read end of a
    pipe the test process keeps the write end of: when the test process is gone the pipe reaches end of file."""
    p = subprocess.Popen(["sh", "-c", 'cat >/dev/null; find "$1" -type s -exec tmux -S {} kill-server \\; '
                         '2>/dev/null; chmod -R u+w "$1" 2>/dev/null; rm -rf "$1"', "reaper", folder], stdin=subprocess.PIPE,
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)

    def release():  # the normal end: the test has cleaned up itself, the reaper has nothing left to do
        p.stdin.close()
        p.wait(timeout=30)
    case.addCleanup(release)  # registered first of the cleanups that matter, so it runs after them


class Fixture(unittest.TestCase):
    """tmp/origin.git (bare, the remote), tmp/upstream (the remote owner's clone, used to
    move main), tmp/repo (the operator's clone), tmp/workers (worktree root), tmp/home."""

    def setUp(self):
        self.tmp = os.path.realpath(tempfile.mkdtemp(prefix="pai-swarm-test-"))
        reap_when_killed(self, self.tmp)
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.origin, self.upstream = os.path.join(self.tmp, "origin.git"), os.path.join(self.tmp, "upstream")
        self.repo, self.root = os.path.join(self.tmp, "repo"), os.path.join(self.tmp, "workers")
        self.home, self.ctl = os.path.join(self.tmp, "home"), os.path.join(self.tmp, "ctl")
        self.cfg, self.vault = os.path.join(self.tmp, "claude-config"), os.path.join(self.tmp, "vault")
        for d in (self.root, self.ctl, self.cfg, self.vault):
            os.makedirs(d)
        subprocess.run(["git", "init", "-q", "--bare", "-b", "main", self.origin], check=True, env=hermetic_env())
        quiet_bare(self.origin)
        subprocess.run(["git", "init", "-q", "-b", "main", self.upstream], check=True, env=hermetic_env())
        git(self.upstream, "remote", "add", "origin", self.origin)
        self.c0 = commit(self.upstream, "README.md", "hello\n", "init")
        git(self.upstream, "push", "-q", "origin", "main")
        subprocess.run(["git", "clone", "-q", self.origin, self.repo], check=True, env=hermetic_env())
        self.env = hermetic_env(PAI_SWARM_HOME=self.home, FAKE_GH_STATE=os.path.join(self.tmp, "gh.json"),
                                FAKE_GH_REMOTE=self.origin, PAI_SWARM_GH=FAKE_GH, PAI_JEV_CREDENTIAL_STORE="none",
                                CODEX_HOME=os.path.join(self.tmp, "codex-home"))
        self.socket = None

    # -- remote owner moves main
    def advance_main(self, name="more.txt", message="upstream change"):
        sha = commit(self.upstream, name, "x %s\n" % time.time(), message)
        git(self.upstream, "push", "-q", "origin", "main")
        return sha

    def rewrite_main(self):
        """The remote's owner replaces main with different history (a force-push)."""
        git(self.upstream, "reset", "-q", "--hard", self.c0)
        sha = commit(self.upstream, "rewritten.txt", "rewritten\n", "rewritten history")
        git(self.upstream, "push", "-q", "--force", "origin", "main")
        return sha

    # -- command line
    def cli(self, *args, env=None, input=None, timeout=120):
        e = dict(self.env)
        e.update(env or {})
        return subprocess.run([sys.executable, "-B", CLI] + [str(a) for a in args], capture_output=True, text=True,
                              env=e, input=input, timeout=timeout, stdin=None if input is not None else subprocess.DEVNULL,
                              preexec_fn=default_signals)

    def assert_ok(self, p):
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        return p.stdout

    def assert_refused(self, p, *needles):
        self.assertNotEqual(p.returncode, 0, p.stdout + p.stderr)
        for n in needles:
            self.assertIn(n, p.stdout + p.stderr)
        return p.stdout + p.stderr

    # -- RC manifest, tmux, fake Claude
    def tmux_socket(self):
        if not self.socket:
            d = self.tmp if len(self.tmp) < 80 else tempfile.mkdtemp(prefix="prc", dir="/tmp")
            if d != self.tmp:
                reap_when_killed(self, d)
            self.addCleanup(shutil.rmtree, d, ignore_errors=True)
            self.socket = os.path.join(d, "t.sock")
            self.addCleanup(self.tmux, "kill-server")
        return self.socket

    def tmux(self, *args):
        env = {k: v for k, v in self.env.items() if k not in ("TMUX", "TMUX_PANE")}
        return subprocess.run(["tmux", "-S", self.tmux_socket(), "-f", os.devnull] + list(args),
                              capture_output=True, text=True, env=env, preexec_fn=default_signals)

    def manifest(self, run_id="run1", lanes=LANES, github=None, **extra):
        # `url` pins the local bare remote as the repository's identity; `github` then only
        # names the repository for the fake gh.
        d = {"schema": "pai_rc_manifest_v1", "run_id": run_id,
             "repository": dict({"path": self.repo, "remote": "origin", "base_branch": "main"},
                                **({"url": self.origin, "github": github} if github else {})),
             "worktree_root": self.root, "tmux": {"session": "t-{run_id}", "socket": self.tmux_socket()},
             "command": [sys.executable, FAKE_RC, "--remote-control", "--name", "{name}"],
             "env": {"FAKE_RC_DIR": self.ctl, "CLAUDE_CONFIG_DIR": self.cfg},
             "workers": [{"lane": l, "branch": "night/{run_id}/%s" % l, "name": "T {run_id} %s" % l} for l in lanes]}
        d.update(extra)
        path = os.path.join(self.tmp, "%s.json" % run_id)
        with open(path, "w") as f:
            json.dump(d, f)
        return path

    def rc(self, cmd, manifest, *args, **kw):
        return self.cli("rc", cmd, manifest, *args, **kw)

    def starts(self, wait_for=None, timeout=15):
        """Start records written by the fake Claude; optionally wait until there are N."""
        path, end = os.path.join(self.ctl, "starts.jsonl"), time.time() + timeout
        while True:
            rows = []
            if os.path.exists(path):
                with open(path) as f:
                    rows = [json.loads(l) for l in f]
            if wait_for is None or len(rows) >= wait_for or time.time() > end:
                return rows
            time.sleep(0.1)

    def behavior(self, **kw):
        with open(os.path.join(self.ctl, "behavior.json"), "w") as f:
            json.dump(kw, f)

    def windows(self, session):
        p = self.tmux("list-windows", "-t", "=" + session, "-F", "#{window_name}\t#{pane_dead}\t#{pane_pid}")
        return {l.split("\t")[0]: l.split("\t")[1:] for l in p.stdout.splitlines()}

    def status(self, manifest):
        p = self.rc("status", manifest, "--json")
        return {l["lane"]: l for l in json.loads(p.stdout)["lanes"]}, p.returncode

    def note(self, name, status="todo", priority=1, extra="", body="Do the thing."):
        tasks = os.path.join(self.vault, "Tasks")
        os.makedirs(tasks, exist_ok=True)
        path = os.path.join(tasks, name + ".md")
        with open(path, "w") as f:
            f.write("---\nstatus: %s\npriority: %d\n%s---\n# Task %s\n\n%s\n" % (status, priority, extra, name, body))
        return path
