"""The repositories the tests build do not run git's automatic maintenance, and no system or user git
configuration reaches them (GIT_CONFIG_NOSYSTEM, GIT_CONFIG_GLOBAL=/dev/null, maintenance.auto=false, gc.auto=0).

A `git commit` in a fresh repository starts `git maintenance run --auto` (a background process that can outlive
the test and take the repository's folder with it); the E30 flake was inferred to come from that."""
import json
import os
import re
import subprocess
import tempfile
import unittest

import helpers
from helpers import Fixture, git, hermetic_env, needs_git

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(HERE))
# a test that probes git without any configuration on purpose
PROBES = {os.path.join("tests", "test_init_flow.py"), os.path.join("swarm", "tests", "test_hermetic_env.py")}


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
class FixtureIsolation(Fixture):
    def test_the_fixture_clone_and_its_env_have_the_settings(self):
        self.assertEqual(git(self.repo, "config", "--get", "maintenance.auto"), "false")
        self.assertEqual(git(self.upstream, "config", "--get", "gc.auto"), "0")
        self.assertEqual(self.env["GIT_CONFIG_NOSYSTEM"], "1")
        self.assertEqual(self.env["GIT_CONFIG_COUNT"], "2")


class EveryTestEnvironment(unittest.TestCase):
    def test_every_env_that_isolates_git_config_also_turns_maintenance_off(self):
        """Each line of a test file that sets GIT_CONFIG_GLOBAL or _NOSYSTEM by hand is matched by a line that names the
        isolation (GIT_ISOLATION, GIT_CONFIG_COUNT or hermetic_env); an import line does not count."""
        missing = []
        for top in ("tests", os.path.join("swarm", "tests")):
            for dirpath, _, names in os.walk(os.path.join(ROOT, top)):
                for n in names:
                    path = os.path.join(dirpath, n)
                    rel = os.path.relpath(path, ROOT)
                    if not n.endswith(".py") or rel in PROBES or n == "test_git_isolation.py" or n == "helpers.py":
                        continue
                    with open(path, encoding="utf-8") as f:
                        text = f.read()
                    lines = [l for l in text.splitlines() if not l.lstrip().startswith(("#", "from ", "import "))]
                    sites = sum(1 for l in lines if re.search(r"GIT_CONFIG_(GLOBAL|NOSYSTEM|SYSTEM)", l))
                    named = sum(1 for l in lines if re.search(r"GIT_ISOLATION|GIT_CONFIG_COUNT|hermetic_env", l))
                    if named < sites:
                        missing.append("%s: %d place(s) isolate git config, %d name the isolation" % (rel, sites, named))
        self.assertEqual(missing, [])


if __name__ == "__main__":
    unittest.main()
