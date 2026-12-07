"""R7-AGT-012 / R7-AGT-013: the mastermind manual in the main clone's CLAUDE.local.md, and the proof that
no lane worktree ever gets it. Temporary git repositories only; no network, no agent."""
import os
import shutil
import subprocess
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "swarm"))
from pai import mastermind_local as ml  # noqa: E402

# git's own isolation, as swarm/tests/helpers.py GIT_ISOLATION: no system configuration, no automatic maintenance
GIT_ISOLATION = {"GIT_CONFIG_NOSYSTEM": "1", "GIT_CONFIG_COUNT": "2", "GIT_CONFIG_KEY_0": "maintenance.auto",
                 "GIT_CONFIG_VALUE_0": "false", "GIT_CONFIG_KEY_1": "gc.auto", "GIT_CONFIG_VALUE_1": "0"}
ENV = dict(os.environ, **GIT_ISOLATION, GIT_AUTHOR_NAME="t", GIT_AUTHOR_EMAIL="t@example.invalid", GIT_COMMITTER_NAME="t",
           GIT_COMMITTER_EMAIL="t@example.invalid")
MANUAL = "# COORDINATOR\n\nYou are the mastermind. Code word: MM-7QX.\n"
MARK = "pai-mastermind/1"


def git(cwd, *a, check=True):
    return subprocess.run(["git", "-C", cwd, *a], capture_output=True, text=True, env=ENV, check=check).stdout


def read(p):
    with open(p, encoding="utf-8") as f:
        return f.read()


def write(p, t):
    with open(p, "w", encoding="utf-8", newline="") as f:  # as given: text mode would write CRLF on Windows
        f.write(t)


needs_git = unittest.skipUnless(shutil.which("git"), "git is not installed")  # as swarm/tests/test_round_new.py


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = os.path.realpath(tempfile.mkdtemp(prefix="pai-mml-"))
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.repo = os.path.join(self.tmp, "repo")
        os.makedirs(self.repo)
        subprocess.run(["git", "init", "-q", "-b", "main", self.repo], check=True)
        write(os.path.join(self.repo, "README.md"), "# r\n")

    def commit(self):
        git(self.repo, "add", "-A")
        git(self.repo, "commit", "-qm", "init")

    def lane(self, name):
        wt = os.path.join(self.tmp, name)
        git(self.repo, "worktree", "add", "-q", "-b", "lane/" + name, wt)
        return wt

    @property
    def local(self):
        return os.path.join(self.repo, "CLAUDE.local.md")

    @property
    def exclude(self):
        return os.path.join(self.repo, ".git", "info", "exclude")


@needs_git
class Install(Base):
    def test_preview_writes_nothing(self):
        self.commit()
        r = ml.install(self.repo, MANUAL)
        self.assertTrue(r["ok"])
        self.assertEqual((r["action"], r["written"], r["exclude"]), ("create", False, "will-add"))
        self.assertIn("MM-7QX", r["new"])
        self.assertFalse(os.path.exists(self.local))
        self.assertNotIn("CLAUDE.local.md", read(self.exclude) if os.path.exists(self.exclude) else "")

    def test_write_excludes_first_and_stays_untracked(self):
        self.commit()
        r = ml.install(self.repo, MANUAL, write=True)
        self.assertEqual((r["written"], r["exclude"]), (True, "added"))
        self.assertIn("/CLAUDE.local.md", read(self.exclude))
        self.assertEqual(git(self.repo, "status", "--porcelain").strip(), "")
        self.assertEqual(git(self.repo, "ls-files", "CLAUDE.local.md").strip(), "")
        self.assertIn(MARK + " begin", read(self.local))

    def test_no_claude_md_first_line_imports_agents(self):
        self.commit()
        ml.install(self.repo, MANUAL, write=True)
        self.assertEqual(read(self.local).splitlines()[0], "@AGENTS.md")
        self.assertTrue(ml.install(self.repo, MANUAL)["import_line"])

    def test_with_claude_md_no_import_line(self):
        write(os.path.join(self.repo, "CLAUDE.md"), "@AGENTS.md\n")
        self.commit()
        r = ml.install(self.repo, MANUAL, write=True)
        self.assertFalse(r["import_line"])
        self.assertTrue(read(self.local).startswith("<!-- " + MARK + " begin"))

    def test_owner_text_outside_block_survives_update(self):
        self.commit()
        write(self.local, "my own notes\n")
        ml.install(self.repo, MANUAL, write=True)
        first = read(self.local)
        self.assertIn("my own notes", first)
        write(self.local, first + "\ntrailing owner text\n")
        r = ml.install(self.repo, MANUAL + "\nNew rule.\n", write=True)
        self.assertEqual(r["action"], "update")
        t = read(self.local)
        self.assertIn("my own notes", t)
        self.assertIn("trailing owner text", t)
        self.assertIn("New rule.", t)
        self.assertEqual(t.count(MARK + " begin"), 1)
        self.assertEqual(t.count("@AGENTS.md"), 1)

    def test_idempotent(self):
        self.commit()
        ml.install(self.repo, MANUAL, write=True)
        before = read(self.local)
        r = ml.install(self.repo, MANUAL, write=True)
        self.assertEqual((r["action"], r["written"], r["exclude"]), ("unchanged", False, "already"))
        self.assertEqual(read(self.local), before)
        self.assertEqual(read(self.exclude).count("/CLAUDE.local.md"), 1)

    def test_linked_worktree_is_refused(self):
        self.commit()
        wt = self.lane("a")
        with self.assertRaises(ml.MastermindError) as c:
            ml.install(wt, MANUAL, write=True)
        self.assertIn("linked worktree", str(c.exception))
        self.assertFalse(os.path.exists(os.path.join(wt, "CLAUDE.local.md")))
        with self.assertRaises(ml.MastermindError):
            ml.status(wt)

    def test_refuses_tracked_symlink_damaged_and_nested(self):
        write(self.local, "tracked by mistake\n")
        self.commit()
        with self.assertRaises(ml.MastermindError) as c:
            ml.install(self.repo, MANUAL, write=True)
        self.assertIn("tracked", str(c.exception))
        git(self.repo, "rm", "-q", "--cached", "CLAUDE.local.md")
        write(self.local, "<!-- %s begin sha256=%s bytes=1 -->\nx\n" % (MARK, "0" * 64))
        with self.assertRaises(ml.MastermindError) as c:
            ml.install(self.repo, MANUAL, write=True)
        self.assertIn("damaged", str(c.exception))
        os.remove(self.local)
        with self.assertRaises(ml.MastermindError):
            ml.install(self.repo, "text <!-- pai-mastermind/1 begin -->")
        with self.assertRaises(ml.MastermindError):
            ml.install(self.repo, "  \n")
        os.symlink("elsewhere", self.local)
        with self.assertRaises(ml.MastermindError):
            ml.install(self.repo, MANUAL, write=True)

    def test_not_a_repo_and_subdirectory(self):
        d = os.path.join(self.tmp, "plain")
        os.makedirs(d)
        with self.assertRaises(ml.MastermindError):
            ml.install(d, MANUAL)
        sub = os.path.join(self.repo, "sub")
        os.makedirs(sub)
        with self.assertRaises(ml.MastermindError):
            ml.install(sub, MANUAL)

    def test_tracked_check_reads_the_index_by_exact_root_path(self):
        os.makedirs(os.path.join(self.repo, "sub"))
        write(os.path.join(self.repo, "sub", "CLAUDE.local.md"), "nested, tracked, not the root file\n")
        for i in range(7):   # entries of different length: the 8-byte padding is walked correctly
            write(os.path.join(self.repo, "f%s.txt" % ("x" * i)), "x\n")
        self.commit()
        self.assertFalse(ml._tracked(os.path.join(self.repo, ".git")))
        self.assertTrue(ml.install(self.repo, MANUAL)["ok"])
        write(self.local, "x\n")
        git(self.repo, "add", "-f", "CLAUDE.local.md")
        self.assertTrue(ml._tracked(os.path.join(self.repo, ".git")))

    def test_no_process_is_started(self):
        import ast
        tree = ast.parse(read(os.path.join(ROOT, "pai", "mastermind_local.py")))
        names = {a.name.split(".")[0] for n in ast.walk(tree) if isinstance(n, ast.Import) for a in n.names}
        self.assertFalse({"subprocess", "socket", "urllib"} & names)

    def test_crlf_file_is_updated_in_place(self):
        self.commit()
        ml.install(self.repo, MANUAL, write=True)
        with open(self.local, "rb") as f:
            raw = f.read()
        with open(self.local, "wb") as f:
            f.write(raw.replace(b"\n", b"\r\n"))
        r = ml.install(self.repo, MANUAL + "more\n", write=True)      # not "a marker that is not a valid block"
        self.assertEqual(r["action"], "update")
        t = read(self.local)
        self.assertEqual(t.count(MARK + " begin"), 1)
        self.assertIn("more", t)
        st = ml.status(self.repo, MANUAL + "more\n")
        self.assertEqual((st["import_line"], st["damaged"], st["ok"]), (True, None, True))
        with open(self.local, "wb") as f:       # a whole CRLF file (an owner on Windows): still a valid block
            f.write(read(self.local).replace("\n", "\r\n").encode())
        self.assertIsNone(ml.status(self.repo, MANUAL + "more\n")["damaged"])

    def test_gitignore_that_unignores_the_file_is_refused_before_anything_is_written(self):
        write(os.path.join(self.repo, ".gitignore"), "*.local.md\n!CLAUDE.local.md\n")
        self.commit()
        with self.assertRaises(ml.MastermindError) as c:
            ml.install(self.repo, MANUAL, write=True)
        self.assertIn("un-ignores", str(c.exception))
        self.assertFalse(os.path.exists(self.local))
        self.assertNotIn("CLAUDE.local.md", read(self.exclude) if os.path.exists(self.exclude) else "")

    def test_dot_claude_claude_md_counts_as_a_claude_md(self):
        os.makedirs(os.path.join(self.repo, ".claude"))
        write(os.path.join(self.repo, ".claude", "CLAUDE.md"), "@../AGENTS.md\n")
        self.commit()
        r = ml.install(self.repo, MANUAL, write=True)
        self.assertFalse(r["import_line"])
        self.assertNotIn("@AGENTS.md", read(self.local))

    def test_existing_gitignore_rule_means_no_exclude_line(self):
        write(os.path.join(self.repo, ".gitignore"), "CLAUDE.local.md\n")
        self.commit()
        r = ml.install(self.repo, MANUAL, write=True)
        self.assertEqual(r["exclude"], "already")
        self.assertNotIn("CLAUDE.local.md", read(self.exclude) if os.path.exists(self.exclude) else "")


@needs_git
class Status(Base):
    def test_not_installed(self):
        self.commit()
        s = ml.status(self.repo)
        self.assertFalse(s["installed"])
        self.assertTrue(s["ok"])
        self.assertEqual(s["leaked"], [])

    def test_installed_stale_and_current(self):
        self.commit()
        ml.install(self.repo, MANUAL, write=True)
        s = ml.status(self.repo, MANUAL)
        self.assertEqual((s["installed"], s["stale"], s["ok"], s["excluded"], s["tracked"]), (True, False, True, True, False))
        s = ml.status(self.repo, MANUAL + "newer\n")
        self.assertTrue(s["stale"])
        s = ml.status(self.repo)  # the packaged COORDINATOR.md differs from the test text
        self.assertTrue(s["stale"])
        self.assertEqual(s["expected_sha256"], ml._sha(ml._read(os.path.join(ROOT, "pai", "prompts", "COORDINATOR.md")).strip("\n") + "\n"))

    def test_hand_edited_block_is_reported(self):
        self.commit()
        ml.install(self.repo, MANUAL, write=True)
        write(self.local, read(self.local).replace("MM-7QX", "EDITED"))
        s = ml.status(self.repo, MANUAL)
        self.assertFalse(s["ok"])
        self.assertIn("edited by hand", s["damaged"])

    def test_leak_into_a_lane_is_reported(self):
        self.commit()
        wt = self.lane("a")
        ml.install(self.repo, MANUAL, write=True)
        self.assertEqual(ml.status(self.repo, MANUAL)["leaked"], [])
        shutil.copy(self.local, os.path.join(wt, "CLAUDE.local.md"))
        s = ml.status(self.repo, MANUAL)
        self.assertEqual(s["leaked"], [os.path.join(wt, "CLAUDE.local.md")])
        self.assertFalse(s["ok"])

    def test_missing_import_line_is_a_problem(self):
        self.commit()
        ml.install(self.repo, MANUAL, write=True)
        write(self.local, "\n".join(l for l in read(self.local).splitlines() if l != "@AGENTS.md") + "\n")
        self.assertTrue(any("@AGENTS.md" in p for p in ml.status(self.repo, MANUAL)["problems"]))


@needs_git
class LaneSafety(Base):
    """R7-AGT-013: install the manual, give two lanes their L2 the way `pai round new --write` does (lane_l2),
    and prove the manual is in neither lane and git never sees the main clone's file."""

    def round_rec(self, wts):
        lanes = []
        for i, (name, wt) in enumerate(wts.items()):
            lanes.append({"name": name, "worktree": wt, "branch": "lane/" + name,
                          "work_dir": os.path.join(self.tmp, "work-" + name), "handoff_dir": os.path.join(self.tmp, "ho"),
                          "def": {"agent": "claude", "prefix": "R9-%s" % name.upper(), "goal": "goal %s" % name,
                                  "items": "R9-%s-001..R9-%s-002" % (name.upper(), name.upper()),
                                  "scope": {"write": ["src/%s/" % name]}, "checks": [["unit", "python3 -B -m unittest"]],
                                  "overrides": ["unattended"], "decisions_worker": ["implementation"]}})
        for ln in lanes:
            os.makedirs(ln["work_dir"])
        return {"round": "R9-T", "base_sha": "0" * 40, "lanes": lanes}

    def test_manual_never_reaches_a_lane(self):
        import lane_l2
        write(os.path.join(self.repo, "AGENTS.md"), "# rules\n")
        write(os.path.join(self.repo, "CLAUDE.md"), "@AGENTS.md\n")
        self.commit()
        wts = {"a": self.lane("a"), "b": self.lane("b")}
        ml.install(self.repo, MANUAL, write=True)
        rec = self.round_rec(wts)
        for name in wts:
            plan = lane_l2.plan_l2(rec, name)
            self.assertEqual([p for p in plan["problems"] if p["level"] == "error"], [])
            lane_l2.write_l2(plan)
        for name, wt in wts.items():
            lp = os.path.join(wt, "CLAUDE.local.md")
            self.assertTrue(os.path.exists(lp), "the lane gets its own L2 in CLAUDE.local.md")
            self.assertNotIn(MARK, read(lp))
            self.assertNotIn("MM-7QX", read(lp))
            self.assertIn("goal %s" % name, read(lp))
            self.assertEqual(git(wt, "status", "--porcelain").strip(), "")
        self.assertIn(MARK + " begin", read(self.local))
        self.assertNotIn("goal a", read(self.local))  # and the lane's L2 did not land in the main clone
        for d in (self.repo, *wts.values()):
            self.assertNotIn("CLAUDE.local.md", git(d, "ls-files"))
            self.assertEqual(git(d, "status", "--porcelain").strip(), "")
        s = ml.status(self.repo, MANUAL)
        self.assertEqual((s["leaked"], s["ok"]), ([], True))

    def test_lane_created_after_install_has_no_manual(self):
        self.commit()
        ml.install(self.repo, MANUAL, write=True)
        wt = self.lane("late")
        self.assertFalse(os.path.exists(os.path.join(wt, "CLAUDE.local.md")))
        self.assertEqual(ml.status(self.repo, MANUAL)["leaked"], [])


@needs_git
class CommandLine(Base):
    """R7-AGT-016: python3 -B -m pai.mastermind_local --status REPO"""

    def run_cli(self, *args):
        p = subprocess.run([sys.executable, "-B", "-m", "pai.mastermind_local", *args], cwd=ROOT, capture_output=True, text=True)
        return p.returncode, p.stdout, p.stderr

    def test_not_installed_is_reported_not_an_error(self):
        self.commit()
        rc, out, _ = self.run_cli("--status", self.repo)
        self.assertEqual(rc, 0, out)
        self.assertIn("not installed", out)
        self.assertIn("no lane has it", out)

    def test_installed_current_stale_and_leaked(self):
        self.commit()
        wt = self.lane("a")
        ml.install(self.repo, MANUAL, write=True)
        txt = os.path.join(self.tmp, "manual.md")
        write(txt, MANUAL)
        rc, out, _ = self.run_cli("--status", self.repo, "--text", txt)
        self.assertEqual(rc, 0, out)
        self.assertIn("installed (sha256", out)
        self.assertIn("yes", out)
        write(txt, MANUAL + "newer\n")
        rc, out, _ = self.run_cli("--status", self.repo, "--text", txt)
        self.assertEqual(rc, 1)
        self.assertIn("PROBLEM", out)
        self.assertIn("not the current one", out)
        write(txt, MANUAL)
        shutil.copy(self.local, os.path.join(wt, "CLAUDE.local.md"))
        rc, out, _ = self.run_cli("--status", self.repo, "--text", txt)
        self.assertEqual(rc, 1)
        self.assertIn("the manual is in:", out)

    def test_json_and_errors(self):
        import json
        self.commit()
        ml.install(self.repo, MANUAL, write=True)
        txt = os.path.join(self.tmp, "m.md")
        write(txt, MANUAL)
        rc, out, _ = self.run_cli("--status", self.repo, "--text", txt, "--json")
        d = json.loads(out)
        self.assertEqual((rc, d["ok"], d["installed"], d["stale"], d["leaked"]), (0, True, True, False, []))
        wt = self.lane("b")
        rc, _, err = self.run_cli("--status", wt)
        self.assertEqual(rc, 2)
        self.assertIn("linked worktree", err)
        self.assertEqual(self.run_cli("--status", os.path.join(self.tmp, "nope"))[0], 2)
        self.assertEqual(self.run_cli()[0], 2)


if __name__ == "__main__":
    unittest.main()
