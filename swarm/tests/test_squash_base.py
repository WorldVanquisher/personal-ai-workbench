"""swarm/squash_base.py: after a squash merge, which `git rebase --onto` moves the rest of a
branch onto main, how many commits it replays and where it will stop. Disposable local
repositories only; the planner must leave every byte of them as it found them.

Git versions: the whole module needs Git 2.38 (`merge-tree --write-tree`) and is skipped below it. The
partial-clone test also needs Git 2.44 (GIT_NO_LAZY_FETCH, which the planner sets so that a trial merge never fetches),
so on Git 2.38 to 2.43 that one test is skipped and "no fetch in a partial clone" is not checked there; the reason
is printed in the skip line of a verbose run (`python3 -m unittest -v`)."""
import hashlib
import json
import os
import shlex
import shutil
import subprocess
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import helpers  # noqa: E402
from helpers import git, commit  # noqa: E402

TOOL = os.path.join(helpers.SWARM, "squash_base.py")
sys.path.insert(0, helpers.SWARM)


def git_at_least(major, minor):
    if not shutil.which("git"):
        return False
    p = subprocess.run(["git", "version"], capture_output=True, text=True)
    try:
        have = tuple(int(x) for x in p.stdout.split()[2].split(".")[:2])
    except (IndexError, ValueError):
        return False
    return have >= (major, minor)


def merge_tree_available():
    """`git merge-tree --write-tree` (Git 2.38), which the conflict prediction uses."""
    return git_at_least(2, 38)


NOTES = "# notes\n\n## next\n\n- one\n"


@helpers.needs_git
@unittest.skipUnless(merge_tree_available(), "needs git merge-tree --write-tree (Git 2.38)")
class SquashBase(unittest.TestCase):
    def setUp(self):
        self.tmp = os.path.realpath(tempfile.mkdtemp(prefix="pai-squash-test-"))
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.repo = os.path.join(self.tmp, "re po")  # a space on purpose
        subprocess.run(["git", "init", "-q", "-b", "main", self.repo], check=True, env=helpers.hermetic_env())
        self.c0 = commit(self.repo, "NOTES.md", NOTES, "init")
        self.env = helpers.hermetic_env()

    # -- building histories
    def git(self, *args, **kw):
        return git(self.repo, *args, **kw)

    def sha(self, name):
        return self.git("rev-parse", name + "^{commit}")

    def switch(self, branch, start=None):
        if start:
            self.git("switch", "-q", "-c", branch, start)
        else:
            self.git("switch", "-q", branch)

    def commit(self, name, text, message):
        return commit(self.repo, name, text, message)

    def squash(self, upto, message="squash (#1)"):
        """What a squash merge leaves on main: one new commit, not the branch's commits."""
        self.switch("main")
        self.git("merge", "-q", "--squash", upto)
        self.git("commit", "-q", "-m", message)
        return self.sha("HEAD")

    def stacked(self):
        """feat: a, b (squashed into main as one commit), then c on top of b."""
        self.switch("feat", "main")
        self.commit("a.txt", "a\n", "feat: a")
        self.b = self.commit("b.txt", "b\n", "feat: b")
        self.c = self.commit("c.txt", "c\n", "feat: c")
        self.s = self.squash(self.b)

    # -- running the planner
    def run_tool(self, *args, branch="feat", onto="main", repo=None):
        return subprocess.run([sys.executable, "-B", TOOL, "--repo", repo or self.repo, "--branch", branch,
                               "--onto", onto] + list(args), capture_output=True, text=True, env=self.env,
                              cwd=self.tmp, stdin=subprocess.DEVNULL, timeout=120)

    def plan(self, *args, code=0, **kw):
        p = self.run_tool("--json", *args, **kw)
        self.assertEqual(p.returncode, code, p.stdout + p.stderr)
        return json.loads(p.stdout)

    def paste(self, command):
        """Exactly what the owner pastes into a shell."""
        return subprocess.run(["bash", "-c", command], capture_output=True, text=True, env=self.env, cwd=self.tmp)

    def conflicted(self, where=None):
        return git(where or self.repo, "diff", "--name-only", "--diff-filter=U").splitlines()

    def snapshot(self):
        """Every file under the temporary folder: contents, size and modification time."""
        res = {}
        for dirpath, dirs, files in os.walk(self.tmp):
            for d in dirs:
                res[os.path.join(dirpath, d)] = "dir"
            for f in files:
                path = os.path.join(dirpath, f)
                with open(path, "rb") as fh:
                    res[path] = (hashlib.sha256(fh.read()).hexdigest(), os.stat(path).st_mtime_ns)
        return res

    # -- the cases
    def test_squash_with_main_unmoved_gives_the_command_that_replays_only_the_rest(self):
        self.stacked()
        info = self.plan()
        self.assertEqual(info["status"], "rebase")
        best = info["candidates"][0]
        self.assertEqual((best["upstream"], best["main_commit"]), (self.b, self.s))
        self.assertEqual(len(info["candidates"]), 1)
        self.assertEqual(best["replay_count"], 1)
        self.assertEqual(best["main_after_count"], 0)
        self.assertIsNone(best["prediction"]["stop"])
        self.assertEqual(best["prediction"]["conflict_files"], [])
        self.assertIn("rebase --onto %s %s" % (self.s, self.b), best["command"])
        r = self.paste(best["command"])
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(self.git("rev-parse", "feat^"), self.s)
        self.assertEqual(self.git("rev-parse", "feat^{tree}"), best["prediction"]["result_tree"])
        self.assertEqual(self.git("ls-tree", "--name-only", "feat").split(), ["NOTES.md", "a.txt", "b.txt", "c.txt"])
        again = self.plan()
        self.assertEqual(again["status"], "not-needed", "after the rebase there is nothing left to do")
        self.assertEqual(again["candidates"], [])
        text = self.run_tool().stdout
        self.assertIn("no rebase needed", text)
        self.assertNotIn("rebase --onto", text)

    def test_main_edits_the_release_notes_after_the_squash_and_the_conflict_is_predicted(self):
        self.switch("feat", "main")
        b = self.commit("NOTES.md", NOTES + "- two\n", "feat: two")
        clean = self.commit("c.txt", "c\n", "feat: c")
        clash = self.commit("NOTES.md", NOTES + "- two\n- three (branch)\n", "docs: three")
        self.commit("d.txt", "d\n", "feat: d")
        s = self.squash(b)
        extra = self.commit("NOTES.md", NOTES + "- two\n- released\n", "release: 1.0")
        info = self.plan()
        best = info["candidates"][0]
        self.assertEqual((best["upstream"], best["main_commit"]), (b, s))
        self.assertEqual(best["replay_count"], 3)
        self.assertEqual([c["sha"] for c in best["main_after"]], [extra])
        stop = best["prediction"]["stop"]
        self.assertEqual((stop["sha"], stop["position"], stop["files"]), (clash, 2, ["NOTES.md"]))
        self.assertEqual(best["prediction"]["conflict_files"], ["NOTES.md"])
        self.assertIsNone(best["prediction"]["result_tree"], "nothing past a conflict is claimed")
        text = self.run_tool().stdout
        self.assertIn("NOTES.md", text)
        self.assertIn("release: 1.0", text)
        r = self.paste(best["command"])
        self.assertNotEqual(r.returncode, 0, "git stops where the planner said it would")
        self.assertEqual(self.conflicted(), ["NOTES.md"])
        self.assertEqual(self.git("rev-parse", "REBASE_HEAD"), clash)
        self.assertEqual(self.git("rev-parse", "HEAD~1"), extra, "the commit before it was replayed onto main")
        self.assertEqual(self.git("log", "-1", "--format=%s", "HEAD"), self.git("log", "-1", "--format=%s", clean))

    def clash_after_the_squash(self, attributes_on_the_branch=False):
        """feat: two (squashed into main), then optionally a .gitattributes commit, then a NOTES.md edit that clashes
        with the release commit main gets after the squash. The checkout is main."""
        self.switch("feat", "main")
        b = self.commit("NOTES.md", NOTES + "- two\n", "feat: two")
        if attributes_on_the_branch:
            self.commit(".gitattributes", "NOTES.md merge=union\n", "feat: merge attribute")
        clash = self.commit("NOTES.md", NOTES + "- two\n- three (branch)\n", "docs: three")
        self.squash(b)
        self.commit("NOTES.md", NOTES + "- two\n- released\n", "release: 1.0")
        return clash

    def test_merge_attributes_are_read_from_the_checkout_and_change_the_prediction(self):
        """The module docstring says so, and says the prediction can then be wrong in either direction."""
        clash = self.clash_after_the_squash()
        stop = self.plan()["candidates"][0]["prediction"]["stop"]
        self.assertEqual((stop["sha"], stop["files"]), (clash, ["NOTES.md"]), "without the attribute: a conflict")
        with open(os.path.join(self.repo, ".gitattributes"), "w") as f:  # in the checkout only: not committed anywhere
            f.write("NOTES.md merge=union\n")
        best = self.plan()["candidates"][0]["prediction"]
        self.assertTrue(best["available"], best)
        self.assertEqual((best["stop"], best["conflict_files"]), (None, []), "the checkout's union attribute is used")

    def test_merge_attributes_in_the_replayed_commits_are_not_used(self):
        clash = self.clash_after_the_squash(attributes_on_the_branch=True)
        best = self.plan()["candidates"][0]
        self.assertEqual(best["replay_count"], 2)
        stop = best["prediction"]["stop"]
        self.assertEqual((stop["sha"], stop["files"]), (clash, ["NOTES.md"]),
                         "the branch's own .gitattributes does not reach the trial merge")

    def test_two_squashes_list_both_candidates_and_choose_the_newest(self):
        self.switch("feat", "main")
        one = self.commit("a.txt", "a\n", "feat: a")
        two = self.commit("b.txt", "b\n", "feat: b")
        self.commit("c.txt", "c\n", "feat: c")
        s1 = self.squash(one, "squash a (#1)")
        self.git("merge", "-q", "--squash", "-X", "theirs", two)
        self.git("commit", "-q", "-m", "squash b (#2)")
        s2 = self.sha("HEAD")
        info = self.plan()
        self.assertEqual([(c["upstream"], c["main_commit"], c["replay_count"]) for c in info["candidates"]],
                         [(two, s2, 1), (one, s1, 2)])
        text = self.run_tool().stdout
        self.assertIn("2 candidates", text)
        self.assertIn(one, text)
        self.assertIn(two, text)

    def test_one_tree_twice_on_the_branch_lists_both_commits_newest_first(self):
        self.switch("feat", "main")
        a = self.commit("a.txt", "a\n", "feat: a")
        self.commit("b.txt", "b\n", "feat: b")
        self.git("revert", "--no-edit", "HEAD")
        back = self.sha("HEAD")
        self.commit("c.txt", "c\n", "feat: c")
        self.squash(a)
        info = self.plan()
        self.assertEqual([(c["upstream"], c["replay_count"]) for c in info["candidates"]], [(back, 1), (a, 3)])

    def test_the_whole_branch_squashed_replays_nothing(self):
        self.switch("feat", "main")
        self.commit("a.txt", "a\n", "feat: a")
        tip = self.commit("b.txt", "b\n", "feat: b")
        s = self.squash(tip)
        best = self.plan()["candidates"][0]
        self.assertEqual((best["upstream"], best["replay_count"]), (tip, 0))
        self.assertIn("nothing is left to replay", self.run_tool().stdout)
        r = self.paste(best["command"])
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.sha("feat"), s)

    def test_a_branch_with_a_merge_commit_is_warned_about_and_replayed_flat(self):
        self.switch("feat", "main")
        b = self.commit("a.txt", "a\n", "feat: a")
        self.switch("side", "feat")
        self.commit("side.txt", "side\n", "feat: side")
        self.switch("feat")
        self.commit("c.txt", "c\n", "feat: c")
        self.git("merge", "-q", "--no-ff", "-m", "merge side", "side")
        s = self.squash(b)
        info = self.plan()
        best = info["candidates"][0]
        self.assertEqual((best["upstream"], best["replay_count"], best["merge_count"]), (b, 2, 1))
        self.assertTrue(any("merge commit" in w for w in best["warnings"]), best["warnings"])
        self.git("config", "rebase.rebaseMerges", "true")
        best = self.plan()["candidates"][0]
        self.assertIn("--no-rebase-merges", best["command"], "the prediction is for the flat replay")
        r = self.paste(best["command"])
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(self.git("rev-parse", "feat^{tree}"), best["prediction"]["result_tree"])
        self.assertEqual(self.git("rev-list", "--count", "--merges", "%s..feat" % s), "0")

    def test_a_branch_that_merged_main_after_the_squash_still_finds_the_pair(self):
        self.stacked()
        self.switch("feat")
        self.git("merge", "-q", "--no-ff", "-m", "merge main", "main")
        self.switch("main")
        top = self.commit("m.txt", "m\n", "main moves on")
        best = self.plan()["candidates"][0]
        self.assertEqual((best["upstream"], best["main_commit"]), (self.b, self.s))
        self.assertEqual(best["merge_count"], 1)
        self.assertEqual(best["prediction"]["dropped_empty"], 1, "the squash commit itself is already on main")
        r = self.paste(best["command"])
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(self.git("rev-parse", "feat^"), top)
        self.assertEqual(self.git("rev-parse", "feat^{tree}"), best["prediction"]["result_tree"])

    def test_main_commits_brought_in_by_a_merge_are_warned_about(self):
        self.stacked()
        self.switch("main")
        self.commit("m.txt", "x\n", "main: x")
        self.commit("m.txt", "y\n", "main: y")
        self.switch("feat")
        self.git("merge", "-q", "--no-ff", "-m", "merge main", "main")
        self.switch("main")
        self.commit("z.txt", "z\n", "main moves on")
        best = self.plan()["candidates"][0]
        self.assertTrue(any("already contained" in w for w in best["warnings"]), best["warnings"])

    def test_a_branch_mid_rebase_in_another_worktree_is_found_there(self):
        self.switch("feat", "main")
        b = self.commit("a.txt", "a\n", "feat: a")
        self.commit("NOTES.md", NOTES + "- branch\n", "feat: notes")
        self.squash(b)
        self.commit("NOTES.md", NOTES + "- main\n", "main: notes")
        wt = os.path.join(self.tmp, "wt")
        self.git("worktree", "add", "-q", wt, "feat")
        subprocess.run(["git", "-C", wt, "rebase", "--onto", "main", b], capture_output=True, env=self.env)
        best = self.plan()["candidates"][0]
        self.assertEqual(best["argv"][2], wt)
        self.assertTrue(any("in progress" in w for w in best["warnings"]), best["warnings"])

    def test_a_cherry_picked_commit_is_not_counted_as_replayed(self):
        self.switch("feat", "main")
        a = self.commit("a.txt", "a\n", "feat: a")
        self.commit("b.txt", "b\n", "feat: b")
        self.switch("main")
        self.commit("m.txt", "m\n", "main moves")
        self.git("cherry-pick", a)
        info = self.plan("--upstream", "main", code=1)
        self.assertEqual((info["plain_rebase_count"], info["upstream_check"]["replay_count"]), (1, 1))

    def test_no_identical_tree_is_reported_and_no_command_is_offered(self):
        self.switch("feat", "main")
        self.commit("a.txt", "a\n", "feat: a")
        self.switch("main")
        self.commit("m.txt", "m\n", "main moves first")
        self.squash("feat")  # main had moved: the squash commit's tree is not any branch commit's tree
        info = self.plan(code=1)
        self.assertEqual((info["status"], info["candidates"]), ("not-found", []))
        p = self.run_tool()
        self.assertEqual(p.returncode, 1)
        self.assertIn("no commit", p.stdout)
        self.assertNotIn("rebase --onto", p.stdout)

    def test_commits_both_sides_share_are_not_a_squash(self):
        self.switch("feat", "main")
        self.commit("a.txt", "a\n", "feat: a")
        self.git("revert", "--no-edit", "HEAD")  # the tree of the commit the branch started from
        self.commit("c.txt", "c\n", "feat: c")
        self.switch("main")
        self.commit("m.txt", "m\n", "main moves on")
        self.assertEqual(self.plan(code=1)["status"], "not-found")

    def test_a_branch_already_contained_in_main_has_nothing_to_rebase(self):
        self.switch("feat", "main")
        self.commit("a.txt", "a\n", "feat: a")
        self.switch("main")
        self.git("merge", "-q", "--no-ff", "-m", "merge feat", "feat")
        info = self.plan()
        self.assertEqual((info["status"], info["candidates"]), ("contained", []))
        self.assertNotIn("rebase --onto", self.run_tool().stdout)

    def test_an_upstream_outside_the_branch_says_how_much_it_would_replay(self):
        self.stacked()
        info = self.plan("--upstream", self.s, code=1)  # the squash commit: the mistake this guards against
        up = info["upstream_check"]
        self.assertEqual((up["sha"], up["in_branch"], up["replay_count"]), (self.s, False, 3))
        text = self.run_tool("--upstream", self.s).stdout
        self.assertIn("not in the history of", text)
        self.assertIn("3 commits", text)
        good = self.plan("--upstream", self.b)["upstream_check"]
        self.assertEqual((good["in_branch"], good["replay_count"], good["matches_candidate"]), (True, 1, True))
        other = self.plan("--upstream", self.b + "~1")["upstream_check"]
        self.assertEqual((other["in_branch"], other["replay_count"], other["matches_candidate"]), (True, 2, False))

    def test_nothing_in_the_repository_changes(self):
        self.switch("feat", "main")
        b = self.commit("NOTES.md", NOTES + "- two\n", "feat: two")
        self.commit("NOTES.md", NOTES + "- two\n- three\n", "docs: three")
        self.squash(b)
        self.commit("NOTES.md", NOTES + "- two\n- released\n", "release")
        wt = os.path.join(self.tmp, "wt")
        self.git("worktree", "add", "-q", wt, "feat")
        with open(os.path.join(wt, "NOTES.md"), "a") as f:
            f.write("uncommitted\n")
        with open(os.path.join(self.repo, "staged.txt"), "w") as f:
            f.write("staged\n")
        self.git("add", "staged.txt")
        os.utime(os.path.join(self.repo, "NOTES.md"), (1, 1))  # a stale index entry git would like to refresh
        scratch = os.path.join(self.tmp, "tmpdir")  # the trial objects' folder must be gone afterwards
        os.makedirs(scratch)
        self.env["TMPDIR"] = scratch
        before = self.snapshot()
        for args in ((), ("--json",), ("--upstream", "main")):
            p = self.run_tool(*args)
            self.assertIn(p.returncode, (0, 1), p.stderr)
        self.assertEqual(self.snapshot(), before)

    def test_a_branch_checked_out_elsewhere_is_rebased_there(self):
        self.stacked()
        self.switch("main")
        wt = os.path.join(self.tmp, "wt $x")
        self.git("worktree", "add", "-q", wt, "feat")
        with open(os.path.join(wt, "c.txt"), "a") as f:
            f.write("uncommitted\n")
        best = self.plan()["candidates"][0]
        self.assertIn(shlex.quote(wt), best["command"])
        self.assertEqual(best["argv"][-3:], [self.s, self.b, "feat"], "the branch is named even where it is checked out")
        self.assertTrue(any("uncommitted" in w for w in best["warnings"]), best["warnings"])
        git(wt, "checkout", "-q", "--", "c.txt")
        best = self.plan()["candidates"][0]
        self.assertEqual(best["warnings"], [])
        r = self.paste(best["command"])
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(git(wt, "rev-parse", "HEAD^"), self.s)
        self.assertEqual(self.git("symbolic-ref", "--short", "HEAD"), "main", "the other worktree stays where it was")

    def test_a_branch_name_with_shell_characters_is_quoted(self):
        self.stacked()
        self.git("branch", "-q", "-m", "feat", "x/$HOME;true")
        self.switch("main")
        best = self.plan(branch="x/$HOME;true")["candidates"][0]
        r = self.paste(best["command"])
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(self.git("rev-parse", "x/$HOME;true^"), self.s)

    def test_a_bare_repository_is_planned_but_said_to_need_a_worktree(self):
        self.stacked()
        bare = os.path.join(self.tmp, "bare.git")
        subprocess.run(["git", "clone", "-q", "--bare", self.repo, bare], check=True, env=self.env)
        helpers.quiet_bare(bare)
        best = self.plan(repo=bare)["candidates"][0]
        self.assertEqual((best["upstream"], best["prediction"]["available"]), (self.b, True))
        self.assertTrue(any("not a worktree" in w for w in best["warnings"]), best["warnings"])

    def test_a_trial_merge_that_cannot_run_is_not_reported_as_clean(self):
        self.stacked()
        self.switch("main")
        self.commit("m.txt", "m\n", "main moves on")
        old = os.path.join(self.tmp, "oldgit")  # a git without merge-tree --write-tree
        with open(old, "w") as f:
            f.write("#!/bin/sh\ncase \"$*\" in *merge-tree*) echo 'usage: git merge-tree' >&2; exit 129;; esac\n"
                    "exec %s \"$@\"\n" % shlex.quote(shutil.which("git")))
        os.chmod(old, 0o755)
        self.env["PAI_SWARM_GIT"] = old
        best = self.plan()["candidates"][0]
        self.assertFalse(best["prediction"]["available"])
        self.assertIsNone(best["prediction"]["result_tree"])
        text = self.run_tool().stdout
        self.assertIn("NOT PREDICTED", text)
        self.assertNotIn("conflicts      none", text)

    def test_a_commit_that_is_not_a_local_branch_is_said_to_detach(self):
        self.stacked()
        best = self.plan(branch=self.c)["candidates"][0]
        self.assertTrue(any("detached" in w for w in best["warnings"]), best["warnings"])

    def test_control_characters_in_a_subject_do_not_reach_the_terminal(self):
        self.stacked()
        self.switch("main")
        self.commit("m.txt", "m\n", "evil \x1b[2J subject")
        p = self.run_tool()
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertIn("evil", p.stdout)
        self.assertNotIn("\x1b", p.stdout)

    def test_bad_arguments_are_usage_errors(self):
        self.stacked()
        for kw in ({"branch": "nope"}, {"onto": "nope"}, {"repo": self.tmp}, {"branch": "--output=x"}):
            args = [sys.executable, "-B", TOOL, "--repo=%s" % kw.get("repo", self.repo),
                    "--branch=%s" % kw.get("branch", "feat"), "--onto=%s" % kw.get("onto", "main")]
            p = subprocess.run(args, capture_output=True, text=True, env=self.env, cwd=self.tmp)
            self.assertEqual(p.returncode, 2, "%r: %s%s" % (kw, p.stdout, p.stderr))
            self.assertNotIn("Traceback", p.stderr)
        self.assertFalse(os.path.exists(os.path.join(self.tmp, "x")))

    def test_inherited_git_variables_do_not_redirect_the_planner(self):
        self.stacked()
        other = os.path.join(self.tmp, "other")
        subprocess.run(["git", "init", "-q", other], check=True, env=self.env)
        self.env = dict(self.env, GIT_DIR=os.path.join(other, ".git"), GIT_OBJECT_DIRECTORY=os.path.join(other, "o"))
        self.assertEqual(self.plan()["candidates"][0]["upstream"], self.b)


    # -- guards that no other test noticed when they were taken out
    def test_a_pair_the_target_already_contains_is_not_a_candidate(self):
        """main took the branch's first commit by a merge: that is not a squash, so no command is offered."""
        self.switch("feat", "main")
        a = self.commit("a.txt", "a\n", "feat: a")
        self.switch("main")
        self.git("merge", "-q", "--no-ff", "-m", "merge feat", "feat")
        self.assertEqual(self.git("rev-parse", "main^{tree}"), self.git("rev-parse", a + "^{tree}"))
        self.switch("feat")
        self.commit("c.txt", "c\n", "feat: c")
        info = self.plan(code=1)
        self.assertEqual((info["status"], info["candidates"]), ("not-found", []))

    def test_rebase_update_refs_is_warned_about_only_when_it_is_set(self):
        self.stacked()
        self.assertFalse(any("updateRefs" in w for w in self.plan()["candidates"][0]["warnings"]))
        self.git("config", "rebase.updateRefs", "true")
        best = self.plan()["candidates"][0]
        self.assertTrue(any("rebase.updateRefs" in w for w in best["warnings"]), best["warnings"])
        self.assertIn("rebase.updateRefs", self.run_tool().stdout)

    def test_a_shallow_clone_is_warned_about(self):
        self.stacked()
        self.assertEqual(self.plan()["warnings"], [])
        with open(os.path.join(self.repo, ".git", "shallow"), "w") as f:
            f.write(self.c0 + "\n")
        self.assertEqual(self.git("rev-parse", "--is-shallow-repository"), "true")
        info = self.plan()
        self.assertTrue(any("shallow clone" in w for w in info["warnings"]), info["warnings"])
        self.assertIn("WARNING          this is a shallow clone", self.run_tool().stdout)

    def test_an_operation_in_progress_in_the_checkout_is_warned_about(self):
        self.stacked()
        self.switch("side", self.c0)
        self.commit("NOTES.md", NOTES + "- side\n", "side: notes")
        self.switch("main")
        self.commit("NOTES.md", NOTES + "- main\n", "main: notes")
        merge = subprocess.run(["git", "-C", self.repo, "merge", "side"], capture_output=True, env=self.env)
        self.assertEqual(merge.returncode, 1, merge.stdout)
        best = self.plan()["candidates"][0]
        self.assertTrue(any("operation is in progress" in w and "merge" in w for w in best["warnings"]),
                        best["warnings"])

    def test_a_replay_too_long_to_simulate_says_so_and_claims_nothing(self):
        import squash_base
        self.stacked()
        self.addCleanup(setattr, squash_base, "PREDICT_COMMITS", squash_base.PREDICT_COMMITS)
        squash_base.PREDICT_COMMITS = 0
        best = squash_base.plan(self.repo, "feat", "main")["candidates"][0]
        self.assertEqual((best["replay_count"], best["prediction"]["available"]), (1, False))
        self.assertIn("more than the 0", best["prediction"]["reason"])
        text = squash_base.render(squash_base.plan(self.repo, "feat", "main"))
        self.assertIn("NOT PREDICTED", text)
        self.assertNotIn("predicted for exactly", text)
        squash_base.PREDICT_COMMITS = 500
        text = squash_base.render(squash_base.plan(self.repo, "feat", "main"))
        self.assertIn("predicted for exactly", text)

    def test_only_the_newest_pairs_are_simulated(self):
        import squash_base
        self.switch("feat", "main")
        one = self.commit("a.txt", "a\n", "feat: a")
        two = self.commit("b.txt", "b\n", "feat: b")
        self.commit("c.txt", "c\n", "feat: c")
        self.squash(one, "squash a (#1)")
        self.git("merge", "-q", "--squash", "-X", "theirs", two)
        self.git("commit", "-q", "-m", "squash b (#2)")
        self.addCleanup(setattr, squash_base, "PREDICT_CANDIDATES", squash_base.PREDICT_CANDIDATES)
        squash_base.PREDICT_CANDIDATES = 1
        newest, older = squash_base.plan(self.repo, "feat", "main")["candidates"]
        self.assertTrue(newest["prediction"]["available"])
        self.assertFalse(older["prediction"]["available"])
        self.assertIn("only the 1 newest pairs", older["prediction"]["reason"])

    def partial_clone(self):
        """A clone of the stacked repository that has no blobs but main's: the promisor is the original."""
        origin = os.path.join(self.tmp, "origin.git")
        subprocess.run(["git", "clone", "-q", "--bare", self.repo, origin], check=True, env=self.env)
        helpers.quiet_bare(origin)
        self.git_in(origin, "config", "uploadpack.allowFilter", "true")
        self.git_in(origin, "config", "uploadpack.allowAnySHA1InWant", "true")
        clone = os.path.join(self.tmp, "clone")
        subprocess.run(["git", "clone", "-q", "--no-local", "--filter=blob:none", "--no-single-branch",
                        "file://" + origin, clone], check=True, env=self.env)
        return origin, clone

    def git_in(self, where, *args):
        return git(where, *args)

    @unittest.skipUnless(git_at_least(2, 44), "GIT_NO_LAZY_FETCH needs Git 2.44: on 2.38-2.43 a partial clone's "
                                                "no-fetch behaviour is not checked")
    def test_a_partial_clone_is_not_fetched_into(self):
        """Nothing is fetched: a blob the trial merge needs that is not there means NOT PREDICTED."""
        self.switch("feat", "main")
        b = self.commit("NOTES.md", NOTES + "- two\n", "feat: two")
        self.commit("NOTES.md", NOTES + "- two\n- three\n", "docs: three")
        self.squash(b)
        self.commit("NOTES.md", NOTES + "- two\n- released\n", "release")
        origin, clone = self.partial_clone()
        self.assertEqual(self.git_in(clone, "config", "remote.origin.promisor"), "true")
        trace = os.path.join(self.tmp, "trace.txt")
        self.env["GIT_TRACE"] = trace
        before = self.snapshot_of(clone)
        info = self.plan(repo=clone, onto="origin/main", branch="origin/feat")
        best = info["candidates"][0]
        self.assertFalse(best["prediction"]["available"], best["prediction"])
        with open(trace) as f:
            self.assertNotIn(" fetch", f.read(), "git was asked to fetch a missing object")
        self.assertEqual(self.snapshot_of(clone), before, "the clone gained or changed a file")

    def snapshot_of(self, root):
        res = {}
        for dirpath, _, files in os.walk(root):
            for f in files:
                path = os.path.join(dirpath, f)
                res[path] = os.stat(path).st_size
        return res


if __name__ == "__main__":
    unittest.main()
