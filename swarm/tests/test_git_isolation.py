"""The repositories the tests build do not run git's automatic maintenance, and no system or user git
configuration reaches them (GIT_CONFIG_NOSYSTEM, GIT_CONFIG_GLOBAL=/dev/null, maintenance.auto=false, gc.auto=0).

A `git commit` in a fresh repository starts `git maintenance run --auto` (a background process that can outlive
the test and take the repository's folder with it); the E30 flake was inferred to come from that.

The environment (GIT_CONFIG_COUNT, `git -c`) does not reach the `receive-pack` that a push to a LOCAL bare repository
runs inside that repository, so each push started one more `git maintenance run --auto --quiet --detach` (test_transfer:
77 in the run that had no isolation at all, 15 with it, 0 with the bare repositories configured themselves).
The bare repository therefore carries `receive.autogc false` (helpers.QUIET_BARE) in its own configuration; the tests
below push into one and count, and scan every file that makes a bare repository."""
import ast
import json
import os
import re
import shutil
import subprocess
import tempfile
import unittest
from unittest import mock

import helpers
from helpers import Fixture, commit, git, hermetic_env, needs_git

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(HERE))
# What may set git's configuration variables without naming the isolation, and why:
#  - test_hermetic_env.py reads and checks hermetic_env() itself and builds no repository;
#  - one probe on purpose: test_init_flow's `test_no_identity_no_commit` runs `pai init`'s first commit in a git that has
#    no identity at all, and expects it to stop BEFORE any commit (so no maintenance can start). Given by file and test.
# Files whose GIT_CONFIG_* names are only text handed to the guard as a command to judge; they never start git with them.
PROBE_FILES = {os.path.join("swarm", "tests", "test_hermetic_env.py"),
               os.path.join("swarm", "tests", "test_guard_archive_regressions.py"),
               os.path.join("swarm", "tests", "test_guard_archive_bypasses.py"),
               os.path.join("swarm", "tests", "test_guard_archive_review.py")}
PROBE_TESTS = {(os.path.join("tests", "test_init_flow.py"), "test_no_identity_no_commit")}
SITE = re.compile(r"GIT_CONFIG_(GLOBAL|NOSYSTEM|SYSTEM)")
ISOLATION = re.compile(r"GIT_ISOLATION|GIT_CONFIG_COUNT|hermetic_env")


def unpaired(source, rel="x.py", probes=frozenset()):
    """The places in SOURCE (a test file) where the environment of a git process is isolated by hand
    (GIT_CONFIG_GLOBAL, _NOSYSTEM, _SYSTEM named in code) without turning git's maintenance off, one entry per place.

    A place is one simple statement. It is paired when the statement itself names the isolation (GIT_ISOLATION,
    GIT_CONFIG_COUNT, hermetic_env). A statement that only adds one variable (`env["GIT_CONFIG_GLOBAL"] = ...`) is paired
    by a statement of the same function that names the isolation, one for one: what another function, or another place
    in the same file, does cannot cover it (a count of lines over a whole file let one missing place hide behind an extra
    mention elsewhere). A function that writes both maintenance.auto and gc.auto into the repository's configuration
    (`git config maintenance.auto false`) has isolated one place that way. A hand-written GIT_CONFIG_COUNT must carry
    both settings. Comments and imports do not count."""
    tree = ast.parse(source)
    found = []

    local = {}  # scope -> the settings it writes into the repository itself (`git config maintenance.auto false`)

    def walk(node, scopes):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            scopes = scopes + [node]
        for child in ast.iter_child_nodes(node):
            if isinstance(child, ast.Constant) and child.value in ("maintenance.auto", "gc.auto"):
                local.setdefault(id(scopes[-1]) if scopes else None, set()).add(child.value)
            if isinstance(child, ast.stmt) and not hasattr(child, "body") and not isinstance(child, (ast.Import, ast.ImportFrom)):
                found.append((child, scopes[-1] if scopes else None))
            walk(child, scopes)
    walk(tree, [])
    problems, per_scope = [], {}
    for stmt, scope in found:
        text = ast.get_source_segment(source, stmt) or ""
        name = scope.name if scope else "<module>"
        if (rel, name) in probes:
            continue
        sites = SITE.search(text)
        named = ISOLATION.search(text)
        slot = per_scope.setdefault(id(scope), {"name": name, "loose": [], "spare": 0})
        if sites and named:
            if "GIT_CONFIG_COUNT" in text and not ("maintenance.auto" in text and "gc.auto" in text) and "GIT_ISOLATION" not in text:
                problems.append("%s line %d: GIT_CONFIG_COUNT without both maintenance.auto and gc.auto" % (rel, stmt.lineno))
        elif sites:
            slot["loose"].append(stmt.lineno)
        elif named:
            slot["spare"] += 1
    for key, slot in per_scope.items():
        if local.get(key) == {"maintenance.auto", "gc.auto"}:
            slot["spare"] += 1  # turned off in the repository's own configuration, for the git calls of this function
        for lineno in slot["loose"][slot["spare"]:]:
            problems.append("%s line %d (%s): git config isolated here, the isolation is not named" % (rel, lineno, slot["name"]))
    return problems


def maintenance_children(env, folder):
    """The `git maintenance` processes started by one `git commit` in a new repository in FOLDER."""
    trace = os.path.join(folder, "trace2.json")
    repo = os.path.join(folder, "r")
    subprocess.run(["git", "init", "-q", "-b", "main", repo], check=True, env=env)
    with open(os.path.join(repo, "a.txt"), "w") as f:
        f.write("a\n")
    subprocess.run(["git", "-C", repo, "add", "a.txt"], check=True, env=env)
    subprocess.run(["git", "-C", repo, "commit", "-q", "-m", "x"], check=True, env=dict(env, GIT_TRACE2_EVENT=trace))
    started = []
    with open(trace) as f:
        for line in f:
            ev = json.loads(line)
            if ev.get("event") == "child_start" and "maintenance" in ev.get("argv", []):
                started.append(ev["argv"])
    return started


def bare_without_quiet(source, rel="x.py"):
    """The places in SOURCE (python) that make a bare repository (`init --bare`, `clone --bare`) in a function that never
    turns the automatic maintenance off in it: no `receive.autogc` named, no `quiet_bare` / `QUIET_BARE` used."""
    tree = ast.parse(source)
    problems = []

    def has_quiet(node):
        for n in ast.walk(node):
            if isinstance(n, ast.Constant) and n.value == "receive.autogc":
                return True
            if isinstance(n, ast.Name) and n.id in ("quiet_bare", "QUIET_BARE"):
                return True
            if isinstance(n, ast.Attribute) and n.attr in ("quiet_bare", "QUIET_BARE"):
                return True
        return False

    def scopes(node, scope):
        for child in ast.iter_child_nodes(node):
            if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef)):
                scopes(child, child)
            else:
                scopes(child, scope)
        if isinstance(node, ast.Constant) and node.value == "--bare" and not has_quiet(scope):
            problems.append("%s line %d (%s): a bare repository without `receive.autogc false`" %
                            (rel, node.lineno, getattr(scope, "name", "<module>")))
    scopes(tree, tree)
    return problems


def push_maintenance_children(env, folder, quiet):
    """The `git maintenance` processes started by one push of a commit into a new LOCAL bare repository in FOLDER
    (`quiet`: the bare repository is made the way the helpers make it)."""
    trace = os.path.join(folder, "trace2.json")
    repo, origin = os.path.join(folder, "r"), os.path.join(folder, "o.git")
    subprocess.run(["git", "init", "-q", "--bare", "-b", "main", origin], check=True, env=env)
    if quiet:
        helpers.quiet_bare(origin)
    subprocess.run(["git", "init", "-q", "-b", "main", repo], check=True, env=env)
    with open(os.path.join(repo, "a.txt"), "w") as f:
        f.write("a\n")
    subprocess.run(["git", "-C", repo, "add", "a.txt"], check=True, env=env)
    subprocess.run(["git", "-C", repo, "commit", "-q", "-m", "x"], check=True, env=env)
    subprocess.run(["git", "-C", repo, "push", "-q", origin, "main"], check=True, env=dict(env, GIT_TRACE2_EVENT=trace))
    started = []
    with open(trace) as f:
        for line in f:
            ev = json.loads(line)
            if ev.get("event") == "child_start" and "maintenance" in ev.get("argv", []):
                started.append(ev["argv"])
    return started


@needs_git
class PushToABareRepository(unittest.TestCase):
    """The environment's settings do not reach the receive-pack of a local push; the bare repository's own do."""

    def test_a_push_into_a_bare_repository_made_by_the_helpers_starts_no_maintenance(self):
        with tempfile.TemporaryDirectory(prefix="pai-gi-") as d:
            self.assertEqual(push_maintenance_children(hermetic_env(), d, quiet=True), [])

    def test_the_fixtures_origin_takes_a_push_without_maintenance(self):
        case = Fixture("setUp")
        trace = tempfile.mkdtemp(prefix="pai-gi-trace-")
        self.addCleanup(shutil.rmtree, trace, True)
        try:
            case.setUp()
            git(case.upstream, "config", "--get", "maintenance.auto")  # the helpers' own isolation, as before
            sha = commit(case.upstream, "more.txt", "x\n", "upstream change")
            git(case.upstream, "push", "-q", "origin", "main", env={"GIT_TRACE2_EVENT": trace})
            self.assertEqual(git(case.origin, "rev-parse", "main"), sha)
            self.assertEqual(git(case.origin, "config", "--get", "receive.autogc"), "false")
        finally:
            case.doCleanups()
        started = []
        for n in os.listdir(trace):
            with open(os.path.join(trace, n)) as f:
                started += [e for e in map(json.loads, f) if e.get("event") == "child_start" and "maintenance" in e.get("argv", [])]
        self.assertEqual(started, [])

    def test_the_control_the_environment_alone_does_not_stop_a_local_push(self):
        """Without the bare repository's own setting git does start it, even with the whole environment in place: the
        reason for QUIET_BARE, and proof that the two tests above can fail."""
        with tempfile.TemporaryDirectory(prefix="pai-gi-") as d:
            started = push_maintenance_children(hermetic_env(), d, quiet=False)
        self.assertTrue(started, "this git starts no `maintenance run --auto` after a local push: the tests above prove nothing here")
        self.assertIn("--auto", started[0])


class EveryBareRepository(unittest.TestCase):
    """Every file that makes a bare repository also turns the maintenance off in it."""
    SHELL = ("swarm/tests/run_tests.sh", "tools/real_agent_smoke.sh")

    def files(self):
        for top in ("tests", os.path.join("swarm", "tests"), "tools"):
            for dirpath, _, names in os.walk(os.path.join(ROOT, top)):
                for n in names:
                    if n.endswith(".py") and n != "test_git_isolation.py":
                        yield os.path.join(dirpath, n)

    def test_no_python_file_makes_a_bare_repository_and_leaves_its_maintenance_on(self):
        problems, made = [], 0
        for path in self.files():
            with open(path, encoding="utf-8") as f:
                text = f.read()
            if "--bare" in text:
                made += 1
                problems += bare_without_quiet(text, os.path.relpath(path, ROOT))
        self.assertEqual(problems, [])
        self.assertGreaterEqual(made, 10)  # it did find them

    def test_no_shell_script_does_either(self):
        for rel in self.SHELL:
            with self.subTest(script=rel):
                with open(os.path.join(ROOT, rel), encoding="utf-8") as f:
                    text = f.read()
                self.assertIn("--bare", text)
                self.assertIn("receive.autogc", text.split("--bare", 1)[1])

    def test_the_scanner_sees_a_bare_repository_that_is_left_alone(self):
        loud = "def f():\n    run(['git', 'init', '-q', '--bare', p])\n"
        self.assertEqual(len(bare_without_quiet(loud, "a.py")), 1)
        self.assertIn("a.py line 2 (f)", bare_without_quiet(loud, "a.py")[0])
        self.assertEqual(bare_without_quiet(loud + "    quiet_bare(p)\n"), [])
        self.assertEqual(bare_without_quiet(loud + "    helpers.quiet_bare(p)\n"), [])
        self.assertEqual(bare_without_quiet(loud + "    git(p, 'config', 'receive.autogc', 'false')\n"), [])
        self.assertEqual(bare_without_quiet(loud + "    for k, v in QUIET_BARE:\n        pass\n"), [])
        other = loud + "def g():\n    quiet_bare(p)\n"  # another function's call does not cover f
        self.assertEqual(len(bare_without_quiet(other)), 1)

    def test_the_tools_write_the_same_settings_as_the_helpers(self):
        for n in ToolsThatBuildRepositories.TOOLS:
            with self.subTest(tool=n):
                with open(os.path.join(ROOT, "tools", n), encoding="utf-8") as f:
                    tree = ast.parse(f.read())
                consts = [x.value for x in tree.body if isinstance(x, ast.Assign)
                          and any(isinstance(t, ast.Name) and t.id == "QUIET_BARE" for t in x.targets)]
                self.assertEqual(len(consts), 1, "one QUIET_BARE at module level")
                self.assertEqual(ast.literal_eval(consts[0]), helpers.QUIET_BARE)

    def test_the_shell_smoke_writes_the_same_settings(self):
        with open(os.path.join(ROOT, "tools", "real_agent_smoke.sh"), encoding="utf-8") as f:
            text = f.read().split("--bare", 1)[1]
        for key, value in helpers.QUIET_BARE:
            self.assertIn("%s=%s" % (key, value), text.split("\n\n", 1)[0])


@needs_git
class GitIsolation(unittest.TestCase):
    def test_hermetic_env_carries_the_isolation(self):
        e = hermetic_env()
        self.assertEqual(e["GIT_CONFIG_NOSYSTEM"], "1")
        self.assertEqual(e["GIT_CONFIG_GLOBAL"], os.devnull)
        self.assertEqual(e["GIT_CONFIG_COUNT"], "2")
        pairs = {e["GIT_CONFIG_KEY_%d" % i]: e["GIT_CONFIG_VALUE_%d" % i] for i in range(2)}
        self.assertEqual(pairs, {"maintenance.auto": "false", "gc.auto": "0"})

    def test_a_repository_made_with_the_helpers_has_the_settings(self):
        with tempfile.TemporaryDirectory(prefix="pai-gi-") as d:
            subprocess.run(["git", "init", "-q", d], check=True, env=hermetic_env())
            self.assertEqual(git(d, "config", "--get", "maintenance.auto"), "false")
            self.assertEqual(git(d, "config", "--get", "gc.auto"), "0")

    def test_a_commit_starts_no_git_maintenance(self):
        with tempfile.TemporaryDirectory(prefix="pai-gi-") as d:
            self.assertEqual(maintenance_children(hermetic_env(), d), [])

    def test_the_trace_does_see_the_maintenance_when_the_settings_are_missing(self):
        """The control: without the settings git does start it, so the test above can fail."""
        bare = {k: v for k, v in hermetic_env().items() if not k.startswith("GIT_CONFIG_COUNT")
                and not k.startswith(("GIT_CONFIG_KEY_", "GIT_CONFIG_VALUE_"))}
        with tempfile.TemporaryDirectory(prefix="pai-gi-") as d:
            started = maintenance_children(bare, d)
        self.assertTrue(started, "this git does not start `maintenance run --auto` after a commit: "
                                 "the check above proves nothing here")
        self.assertIn("--auto", started[0])


@needs_git
class FixtureEnvironments(unittest.TestCase):
    def test_every_git_process_the_fixture_starts_carries_the_isolation(self):
        """The isolation is in the environment of each git process, not in the repositories (nothing is written to their
        config), so `git config --local` of a clone cannot show it: what is checked is the environment of each call that
        `Fixture.setUp` and the helpers make (init, clone, remote, commit, push)."""
        calls, real = [], subprocess.run

        def recording(argv, *a, **kw):
            if argv and os.path.basename(str(argv[0])) == "git":
                calls.append((list(argv), kw.get("env")))
            return real(argv, *a, **kw)
        case = Fixture("setUp")
        with mock.patch.object(subprocess, "run", recording):
            try:
                case.setUp()
                case.advance_main()
            finally:
                case.doCleanups()
        kinds = {next((x for x in argv[1:] if x in ("init", "clone", "commit", "push", "remote")), "?") for argv, _ in calls}
        self.assertTrue({"init", "clone", "commit", "push"} <= kinds, kinds)
        for argv, env in calls:
            with self.subTest(call=" ".join(argv[:5])):
                self.assertIsNotNone(env, "git started with the caller's environment")
                self.assertEqual((env.get("GIT_CONFIG_NOSYSTEM"), env.get("GIT_CONFIG_COUNT")), ("1", "2"))
                pairs = {env.get("GIT_CONFIG_KEY_%d" % i): env.get("GIT_CONFIG_VALUE_%d" % i) for i in range(2)}
                self.assertEqual(pairs, {"maintenance.auto": "false", "gc.auto": "0"})


@needs_git
class FixtureIsolation(Fixture):
    def test_the_fixture_clone_and_its_env_have_the_settings(self):
        self.assertEqual(git(self.repo, "config", "--get", "maintenance.auto"), "false")
        self.assertEqual(git(self.upstream, "config", "--get", "gc.auto"), "0")
        self.assertEqual(self.env["GIT_CONFIG_NOSYSTEM"], "1")
        self.assertEqual(self.env["GIT_CONFIG_COUNT"], "2")


class EveryTestEnvironment(unittest.TestCase):
    def test_every_env_that_isolates_git_config_also_turns_maintenance_off(self):
        """Place by place (see `unpaired`), in every test file of tests/ and swarm/tests/."""
        missing, seen = [], set()
        for top in ("tests", os.path.join("swarm", "tests")):
            for dirpath, _, names in os.walk(os.path.join(ROOT, top)):
                for n in names:
                    path = os.path.join(dirpath, n)
                    rel = os.path.relpath(path, ROOT)
                    if not n.endswith(".py") or rel in PROBE_FILES or n == "test_git_isolation.py":
                        continue
                    with open(path, encoding="utf-8") as f:
                        text = f.read()
                    missing += unpaired(text, rel, PROBE_TESTS)
                    seen.add(rel)
        self.assertEqual(missing, [])
        self.assertGreater(len(seen), 40)  # it did walk the test folders

    def test_the_exempt_probe_still_exists(self):
        """A probe that is renamed or deleted must not leave a standing exemption behind."""
        for rel, name in PROBE_TESTS:
            with open(os.path.join(ROOT, rel), encoding="utf-8") as f:
                self.assertIn("def %s(" % name, f.read())
        for rel in PROBE_FILES:
            self.assertTrue(os.path.exists(os.path.join(ROOT, rel)), rel)


class ToolsThatBuildRepositories(unittest.TestCase):
    """env review R3 (end): the walkthrough, rehearsal and acceptance scripts under tools/ build repositories too, and
    commit in them; they carry the same isolation as the fixtures."""
    TOOLS = ("console_walkthrough.py", "quickstart_walkthrough.py", "worktree_rehearsal.py", "onboarding_acceptance.py",
             "package_check.py")
    # a tool that makes a repository and never commits in it: nothing for git's maintenance to start from, and the
    # repository is the user's own environment's to configure
    NO_COMMIT = {"cold_start_kit.py", "full_checks.py"}
    BUILDS = re.compile(r"""\bgit\b[^\n]*['"](?:init|clone)['"]|\[['"]init['"], ['"]-q""")

    def source(self, name):
        with open(os.path.join(ROOT, "tools", name), encoding="utf-8") as f:
            return f.read()

    def test_every_tool_that_makes_a_repository_is_on_the_list_or_says_why_not(self):
        found = set()
        for n in os.listdir(os.path.join(ROOT, "tools")):
            if n.endswith(".py") and self.BUILDS.search(self.source(n)):
                found.add(n)
        self.assertEqual(found - self.NO_COMMIT, set(self.TOOLS), "a tool that builds a repository needs GIT_ISOLATION "
                                                                  "(and a place in TOOLS), or a reason in NO_COMMIT")
        for n in self.NO_COMMIT:
            self.assertNotRegex(self.source(n), r"""['"]commit['"]""", n)

    def test_each_names_the_same_isolation_as_the_fixtures_and_uses_it_in_every_place(self):
        for n in self.TOOLS:
            with self.subTest(tool=n):
                text = self.source(n)
                tree = ast.parse(text)
                consts = [node.value for node in tree.body if isinstance(node, ast.Assign)
                          and any(isinstance(t, ast.Name) and t.id == "GIT_ISOLATION" for t in node.targets)]
                self.assertEqual(len(consts), 1, "one GIT_ISOLATION at module level")
                self.assertEqual(ast.literal_eval(consts[0]), helpers.GIT_ISOLATION)
                self.assertEqual(unpaired(text, os.path.join("tools", n)), [])
                self.assertGreaterEqual(len(re.findall(r"\bGIT_ISOLATION\b", text)), 2, "defined and used")

    def test_the_shell_smoke_exports_the_same_settings(self):
        with open(os.path.join(ROOT, "tools", "real_agent_smoke.sh"), encoding="utf-8") as f:
            text = f.read()
        head = text.split("git init", 1)[0]  # before the first repository is made
        want = {"GIT_CONFIG_NOSYSTEM=1", "GIT_CONFIG_COUNT=2", "GIT_CONFIG_KEY_0=maintenance.auto", "GIT_CONFIG_VALUE_0=false",
                "GIT_CONFIG_KEY_1=gc.auto", "GIT_CONFIG_VALUE_1=0"}
        self.assertEqual({w for w in want if w in head}, want)


class TheScanner(unittest.TestCase):
    """`unpaired` itself, on small sources: the ways a place can be missed, one by one."""
    ONE = "def f():\n    env = dict(os.environ, GIT_CONFIG_GLOBAL=os.devnull, **GIT_ISOLATION)\n"
    BARE = "def g():\n    env = dict(os.environ, GIT_CONFIG_GLOBAL=os.devnull)\n"

    def test_a_place_that_names_the_isolation_is_fine(self):
        self.assertEqual(unpaired(self.ONE), [])

    def test_a_place_without_it_is_reported_with_its_line(self):
        self.assertEqual(len(unpaired(self.BARE, "a.py")), 1)
        self.assertIn("a.py line 2", unpaired(self.BARE, "a.py")[0])

    def test_one_place_missing_is_not_hidden_by_an_extra_mention_elsewhere_in_the_file(self):
        extra = "def h():\n    a = hermetic_env()\n    b = hermetic_env()\n    c = hermetic_env()\n"
        self.assertEqual(len(unpaired(self.ONE + extra + self.BARE)), 1)

    def test_a_variable_added_afterwards_is_paired_by_its_own_function_only(self):
        add = "def k():\n    env = hermetic_env()\n    env['GIT_CONFIG_GLOBAL'] = 'x'\n"
        self.assertEqual(unpaired(add), [])
        loose = "def k2():\n    env = {}\n    env['GIT_CONFIG_GLOBAL'] = 'x'\n"
        self.assertEqual(len(unpaired(add + loose)), 1)  # k's hermetic_env does not cover k2
        twice = add + "    env['GIT_CONFIG_NOSYSTEM'] = '1'\n"
        self.assertEqual(len(unpaired(twice)), 1)  # one isolation, two places

    def test_settings_written_into_the_repository_pair_one_place_of_that_function(self):
        src = ("def setUp(self):\n    env = dict(os.environ, GIT_CONFIG_GLOBAL='x')\n"
               "    for a in (['config', 'maintenance.auto', 'false'], ['config', 'gc.auto', '0']):\n        run(a)\n")
        self.assertEqual(unpaired(src), [])
        half = src.replace("['config', 'gc.auto', '0']", "['config', 'x', '0']")
        self.assertEqual(len(unpaired(half)), 1)
        two = src.replace("    for a", "    other = dict(GIT_CONFIG_NOSYSTEM='1')\n    for a")
        self.assertEqual(len(unpaired(two)), 1)

    def test_a_comment_or_an_import_is_not_a_place(self):
        self.assertEqual(unpaired("# GIT_CONFIG_GLOBAL\nfrom helpers import GIT_ISOLATION\n"), [])
        self.assertEqual(unpaired("def f():\n    # GIT_CONFIG_GLOBAL is set below\n    x = 1\n"), [])

    def test_a_hand_written_count_needs_both_settings(self):
        one = "E = {'GIT_CONFIG_NOSYSTEM': '1', 'GIT_CONFIG_COUNT': '1', 'GIT_CONFIG_KEY_0': 'maintenance.auto'}\n"
        self.assertEqual(len(unpaired(one)), 1)
        both = one.replace("}", ", 'GIT_CONFIG_KEY_1': 'gc.auto'}")
        self.assertEqual(unpaired(both), [])

    def test_a_probe_is_exempt_by_file_and_name_only(self):
        src = "def test_p():\n    env = dict(GIT_CONFIG_GLOBAL='x')\n"
        self.assertEqual(unpaired(src, "t.py", {("t.py", "test_p")}), [])
        self.assertEqual(len(unpaired(src, "t.py", {("other.py", "test_p")})), 1)
        self.assertEqual(len(unpaired(src, "t.py", {("t.py", "test_q")})), 1)


if __name__ == "__main__":
    unittest.main()
