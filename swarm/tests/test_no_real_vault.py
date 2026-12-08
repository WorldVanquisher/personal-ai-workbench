"""No test module can reach a configured vault (P8-ISO-003).

A test that ran bare (`python3 -m unittest ...`, no tools/strict_unittest.py) inside a shell that had PAI_ROUND_HOME set once
wrote a fake round into the operator's real vault: the fixture replaced PAI_ROUND_CONFIG, VAULT and PAI_CONFIG but not
PAI_ROUND_HOME, so `round.toml` was read from the real configuration. strict_unittest drops those variables for you; this
test does not rely on that.

It builds a sentinel area (a vault, a round home with a round.toml and a core config that name that vault, a pai home, a
swarm home, a HOME), points every configuration variable at it, then runs EVERY test module of swarm/tests and tests/ in a
subprocess with bare `python3 -m unittest`, and asserts that nothing under the sentinel area was added, removed or
changed (file list, size and mtime). Modules are found by glob (`test_*.py`), so a file added later is covered with no list
to maintain. Whether a module passes does not matter here (a test may fail on the sentinel configuration); only writes do.
"""
import concurrent.futures
import glob
import os
import shutil
import subprocess
import sys
import tempfile
import textwrap
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(HERE))
sys.path.insert(0, os.path.join(ROOT, "tools"))
from strict_unittest import CALLER_ENV  # noqa: E402

FOLDERS = (HERE, os.path.join(ROOT, "tests"))
MODULE_TIMEOUT = 900
SELF = os.path.basename(__file__)


def sentinel_area(root):
    """Create the sentinel area under ROOT; return (environment for a subprocess, {name: folder to watch})."""
    area = {name: os.path.join(root, name) for name in ("vault", "round-home", "pai-home", "swarm-home", "home", "workbench", "xdg")}
    for d in area.values():
        os.makedirs(d)
    os.makedirs(os.path.join(area["vault"], "Agent Inbox"))
    os.makedirs(os.path.join(area["vault"], "99 Templates"))
    toml = os.path.join(area["round-home"], "round.toml")
    with open(toml, "w") as f:
        f.write('vault = "%s"\nsearch = ["%s"]\n' % (area["vault"], area["home"]))
    core = os.path.join(area["pai-home"], "config.toml")
    with open(core, "w") as f:
        f.write('[paths]\nvault = "%s"\n' % area["vault"])
    env = {"PAI_ROUND_HOME": area["round-home"], "PAI_ROUND_CONFIG": toml, "PAI_CONFIG": core, "VAULT": area["vault"],
           "PAI_VAULT_DIR": area["vault"], "PAI_HOME": area["pai-home"], "PAI_SWARM_HOME": area["swarm-home"],
           "PAI_WORKBENCH_HOME": area["workbench"], "PAI_WORKBENCH_DATA": area["workbench"], "HOME": area["home"],
           "PAI_JEV_USAGE_LOG": os.path.join(area["swarm-home"], "jev-usage.jsonl"),
           "PAI_ROUND_JEV_USAGE": os.path.join(area["swarm-home"], "round-jev-usage.jsonl"),
           "XDG_CONFIG_HOME": area["xdg"]}  # pai.config reads <XDG_CONFIG_HOME>/pai/config.toml when HOME is not the answer
    os.makedirs(os.path.join(area["xdg"], "pai"))
    with open(os.path.join(area["xdg"], "pai", "config.toml"), "w") as f:
        f.write('[paths]\nvault = "%s"\n' % area["vault"])
    # Every pai variable of the runner's list gets a value too, so one added to strict_unittest.CALLER_ENV later is
    # exercised without anyone remembering to add it here (the ones above are the ones that name a vault or a config).
    for var in CALLER_ENV:
        if var.startswith("PAI_") and var not in env:
            env[var] = os.path.join(area["swarm-home"], var.lower())
    return env, area


def snapshot(folder):
    """{relative path: (kind, size, mtime_ns)} of everything under FOLDER, the folders themselves included."""
    seen = {}
    for base, dirs, files in os.walk(folder):
        for name in dirs + files:
            p = os.path.join(base, name)
            st = os.lstat(p)
            seen[os.path.relpath(p, folder)] = ("d" if os.path.isdir(p) and not os.path.islink(p) else "f",
                                                0 if os.path.isdir(p) else st.st_size, st.st_mtime_ns)
    return seen


def changes(before, after):
    out = ["added %s" % p for p in sorted(set(after) - set(before))]
    out += ["removed %s" % p for p in sorted(set(before) - set(after))]
    out += ["changed %s" % p for p in sorted(p for p in set(before) & set(after) if before[p] != after[p])]
    return out


def modules():
    """Every test module of FOLDERS by glob, except this file, as (folder, file name)."""
    return [(d, os.path.basename(p)) for d in FOLDERS for p in sorted(glob.glob(os.path.join(d, "test_*.py")))
            if os.path.basename(p) != SELF]


def run_module(folder, name, timeout=MODULE_TIMEOUT):
    """Run one module with bare `python3 -m unittest` under a fresh sentinel area; return the list of changes there."""
    root = tempfile.mkdtemp(prefix="pai-sentinel-")
    try:
        sentinel, area = sentinel_area(root)
        env = {k: v for k, v in os.environ.items() if k not in CALLER_ENV and k != "VAULT"}
        env.update(sentinel)
        env["PYTHONDONTWRITEBYTECODE"] = "1"
        before = {k: snapshot(d) for k, d in area.items()}
        cmd = [sys.executable, "-B", "-m", "unittest", "discover", "-s", folder, "-t", folder, "-p", name]
        try:
            subprocess.run(cmd, cwd=ROOT, env=env, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                           stderr=subprocess.DEVNULL, timeout=timeout, start_new_session=True)
        except subprocess.TimeoutExpired:
            pass
        after = {k: snapshot(d) for k, d in area.items()}
        found = []
        for key in area:
            found += ["%s/%s" % (key, c) for c in changes(before[key], after[key])]
        return found
    finally:
        subprocess.run(["chmod", "-R", "u+w", root], capture_output=True)
        shutil.rmtree(root, ignore_errors=True)


class NoRealVault(unittest.TestCase):
    def test_the_detector_sees_a_write_into_the_vault(self):
        d = tempfile.mkdtemp(prefix="pai-probe-")
        self.addCleanup(shutil.rmtree, d, True)
        with open(os.path.join(d, "test_probe.py"), "w") as f:
            f.write(textwrap.dedent('''
                import os, unittest
                class P(unittest.TestCase):
                    def test_writes(self):
                        for var in ("VAULT", "PAI_ROUND_HOME"):
                            open(os.path.join(os.environ[var], "leak-" + var), "w").close()
            '''))
        found = sorted(c.split("/", 1)[1] for c in run_module(d, "test_probe.py", timeout=120))
        self.assertEqual(found, ["added leak-PAI_ROUND_HOME", "added leak-VAULT"])

    def test_every_variable_of_the_caller_list_is_covered(self):
        env, _ = sentinel_area(tempfile.mkdtemp(prefix="pai-sentinel-"))
        self.addCleanup(shutil.rmtree, os.path.dirname(env["HOME"]), True)
        for var in [v for v in CALLER_ENV if v.startswith("PAI_")] + ["VAULT", "HOME", "XDG_CONFIG_HOME"]:
            self.assertIn(var, env)
        self.assertTrue(modules(), "no test modules found")

    def test_no_test_module_writes_into_a_configured_vault(self):
        mods = modules()
        self.assertGreater(len(mods), 20, "the module glob found too few modules: %d" % len(mods))
        jobs = max(2, min(8, os.cpu_count() or 2))
        leaks = {}
        with concurrent.futures.ThreadPoolExecutor(max_workers=jobs) as pool:
            futures = {pool.submit(run_module, d, n): "%s/%s" % (os.path.relpath(d, ROOT), n) for d, n in mods}
            for fut in concurrent.futures.as_completed(futures):
                found = fut.result()
                if found:
                    leaks[futures[fut]] = found
        self.assertEqual(leaks, {}, "test modules that wrote into the sentinel vault, round home, pai home, swarm home or "
                         "HOME (use helpers.isolated_env / isolate_environ in their fixture):\n" + "\n".join(
                             "  %s: %s" % (m, "; ".join(v[:6])) for m, v in sorted(leaks.items())))


if __name__ == "__main__":
    unittest.main()
