"""`pai guide --round` (R7-INB-015): a two-lane round with a sealed AGENTS proposal, no agent, no tmux, no network."""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.dirname(HERE))
import helpers  # noqa: E402
from test_guide import no_network_prefix  # noqa: E402

ROOT = os.path.dirname(helpers.SWARM)
PAI = os.path.join(ROOT, "bin", "pai.py")


@unittest.skipUnless(sys.version_info >= (3, 11), "pai needs Python 3.11+")
class GuideRound(unittest.TestCase):
    def setUp(self):
        self.tmp = os.path.realpath(tempfile.mkdtemp(prefix="pai-guide-round-"))
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.home = os.path.join(self.tmp, "home")
        os.makedirs(self.home)
        tools = [os.path.dirname(shutil.which(t)) for t in ("git", "ps") if shutil.which(t)]
        self.env = {"HOME": self.home, "PATH": os.pathsep.join(dict.fromkeys(tools + ["/usr/bin", "/bin"])),
                    "LANG": "C.UTF-8", "TERM": "xterm"}  # no tmux on the PATH: the demo must not need it
        self.demo = os.path.join(self.tmp, "demo")

    def guide(self, *flags, prefix=()):
        """`pai guide FLAGS` through guide.main: the `--round` flag is added to workbench.py's parser by
        proposals/workbench-guide-round.patch (not this lane's file), so the tests call the module."""
        code = ("import argparse, sys; sys.path.insert(0, %r); import guide; a = argparse.Namespace(dir=None, cleanup=None, "
                "round=False, recovery=False, handoff=None); [setattr(a, k, v) for k, v in zip(sys.argv[1::2], sys.argv[2::2])]; "
                "sys.exit(guide.main(a))" % helpers.SWARM)
        env = dict(self.env, PYTHONPATH=ROOT)
        return subprocess.run(list(prefix) + [sys.executable, "-B", "-c", code] + list(flags), cwd=self.home, env=env,
                              capture_output=True, text=True, timeout=240, stdin=subprocess.DEVNULL)

    def pai(self, *args, prefix=()):
        return subprocess.run(list(prefix) + [sys.executable, "-B", PAI] + list(args), cwd=self.home, env=self.env,
                              capture_output=True, text=True, timeout=240, stdin=subprocess.DEVNULL)

    def test_round_demo_offline_with_one_sealed_proposal_and_the_page_data(self):
        checkout = os.path.join(os.path.dirname(os.path.dirname(HERE)), "pai.local.toml")  # the default core file here

        def content():
            if not os.path.isfile(checkout):
                return None
            with open(checkout, "rb") as f:
                return f.read()

        before = content()
        p = self.guide("dir", self.demo, "round", "1", prefix=no_network_prefix())
        out = p.stdout + p.stderr
        self.assertEqual(p.returncode, 0, out[-3000:])
        self.assertEqual(content(), before, "the demo wrote the checkout's pai.local.toml")
        with open(os.path.join(self.demo, "state", "config", "pai.toml"), encoding="utf-8") as f:
            self.assertIn("[projects.demo]", f.read())  # it wrote the demo's own core file instead
        rdir = os.path.join(self.demo, "vault", "Agent Inbox", "R-DEMO")
        with open(os.path.join(rdir, "ROUND.json"), encoding="utf-8") as f:
            r = json.load(f)
        self.assertEqual([l["name"] for l in r["lanes"]], ["alpha", "beta"])
        for l in r["lanes"]:
            self.assertTrue(os.path.isfile(os.path.join(l["worktree"], "CLAUDE.local.md")), l["name"])
        # the project's rule file was not touched by the proposal
        with open(os.path.join(self.demo, "project", "AGENTS.md"), encoding="utf-8") as f:
            self.assertIn("Agents run no git commands.", f.read())
        # exactly what the owner will see on the page: one sealed proposal pending
        sys.path.insert(0, os.path.join(os.path.dirname(HERE), "mdserver"))
        import rules_web
        pend = rules_web.round_decisions(dict(r, state_dir=rdir))["pending"]
        self.assertEqual([(x["kind"], x["id"]) for x in pend], [("proposal", "DEM-A-P001")])
        self.assertEqual(pend[0]["lane"], "alpha")
        self.assertIn("alpha", pend[0]["affects_lanes"])
        # and the terminal route works too, with the sha the seal printed
        sha = pend[0]["sealed_sha256"]
        a = self.pai("agents", "approve", os.path.join(rdir, "alpha", "proposals", "AGENTS-readonly-git.md"),
                     "--expect-sha", sha[:16])
        self.assertEqual(a.returncode, 0, a.stdout + a.stderr)
        self.assertNotIn("real-agent", out)
        # cleanup removes the demo and only the demo
        c = self.guide("cleanup", self.demo)
        self.assertEqual(c.returncode, 0, c.stdout + c.stderr)
        self.assertFalse(os.path.exists(self.demo))

    def test_it_needs_git_only_not_tmux(self):
        bin_only_git = os.path.join(self.tmp, "only-git")
        os.makedirs(bin_only_git)
        os.symlink(shutil.which("git"), os.path.join(bin_only_git, "git"))
        for t in ("ps",):
            if shutil.which(t):
                os.symlink(shutil.which(t), os.path.join(bin_only_git, t))
        self.env["PATH"] = bin_only_git
        self.assertIsNone(shutil.which("tmux", path=bin_only_git))
        p = self.guide("dir", self.demo, "round", "1")
        self.assertEqual(p.returncode, 0, (p.stdout + p.stderr)[-2000:])
        self.env["PATH"] = bin_only_git + "-none"  # not even git: refused, nothing created
        gone = os.path.join(self.tmp, "demo2")
        p = self.guide("dir", gone, "round", "1")
        self.assertEqual(p.returncode, 2)
        self.assertIn("needs git", p.stdout)
        self.assertFalse(os.path.exists(gone))

    def test_cleanup_refuses_a_folder_pai_did_not_make(self):
        os.makedirs(os.path.join(self.tmp, "mine"))
        self.assertEqual(self.guide("cleanup", os.path.join(self.tmp, "mine")).returncode, 2)


class DemoIsolation(unittest.TestCase):
    def test_the_demo_keeps_the_core_configuration_inside_the_demo(self):
        import shutil
        import tempfile
        import guide
        demo = tempfile.mkdtemp(prefix="pai-demo-env-")
        self.addCleanup(shutil.rmtree, demo, True)
        env = guide.demo_env(demo, "/nowhere", "")
        self.assertTrue(env["PAI_CONFIG"].startswith(demo + os.sep), env["PAI_CONFIG"])


if __name__ == "__main__":
    unittest.main()
