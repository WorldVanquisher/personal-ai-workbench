"""pai round review-input: the read-only input of a review lane, built from a finished lane's patches on a
temporary copy of the base. Refusals (no DONE, a gap in the numbers, a patch that does not apply, a path outside the
copy, a symlink, a worktree that differs, an existing target, a bad lane pair) write nothing; the Git repository is
never changed; what is left out on purpose is listed."""
import os
import shutil
import stat
import subprocess
import sys
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from test_round_new import RoundFixture, git, needs_git  # noqa: E402
import round as rnd  # noqa: E402
import round_review as rv  # noqa: E402

NOTE = """# {{RUN_ID}} worker prompt

## 通用规则
shared rule

```text
# PAI 线 alpha（the lane under review）

alpha spec for {{RUN_ID}}, base {{BASE_SHA}}.
```

```text
# 复核 betarev（独立复核 alpha 线）

review spec, not alpha's
```
"""

UNFENCED = """# prompt

# PAI 线 alpha（the lane under review）

alpha plain for {{RUN_ID}}.

# 复核 betarev（独立复核 alpha 线）

review spec, not alpha's
"""


@needs_git
class ReviewInput(RoundFixture):
    def setUp(self):
        super().setUp()
        self.assertEqual(self.new("--lane", "alpha", "--lane", "betarev")[0], 0)
        self.path = os.path.join(self.vault, "Agent Inbox", "R9-TEST", "ROUND.json")
        self.r = rnd.load_round(self.path)
        note = os.path.join(self.tmp, "note.md")
        with open(note, "w", encoding="utf-8") as f:
            f.write(NOTE)
        self.r["prompt"] = {"file": note}
        rnd.write_atomic(self.path, rnd.dump_round(self.r))  # the CLI reads the note's place from ROUND.json
        lanes = {l["name"]: l for l in self.r["lanes"]}
        self.a, self.rev = lanes["alpha"], lanes["betarev"]
        self.h = self.a["handoff_dir"]
        self.scratch = os.path.join(self.tmp, "scratch")  # a clone where the patches are made, one commit each
        subprocess.run(["git", "clone", "-q", self.repo, self.scratch], check=True, capture_output=True)
        self.n = 0
        self.patch({"README.md": "hello\nalpha\n"})
        self.patch({"swarm/alpha.py": "x = 1\n", "docs/a.md": "doc\n"})
        self.finish()
        self.head = git(self.repo, "rev-parse", "HEAD")
        self.target = os.path.join(self.rev["work_dir"], "input")

    def patch(self, files, name=None, message=None):
        for rel, text in files.items():
            os.makedirs(os.path.dirname(os.path.join(self.scratch, rel)), exist_ok=True)
            with open(os.path.join(self.scratch, rel), "w") as f:
                f.write(text)
        git(self.scratch, "add", "-A")
        p = subprocess.run(["git", "-C", self.scratch, "diff", "--cached", "--binary"], capture_output=True, check=True).stdout
        git(self.scratch, "commit", "-q", "-m", "x")
        self.n += 1
        return self.save(self.n, p, name, message)

    def save(self, n, data, name=None, message=None):
        os.makedirs(os.path.join(self.h, "patches"), exist_ok=True)
        os.makedirs(os.path.join(self.h, "commit-messages"), exist_ok=True)
        path = os.path.join(self.h, "patches", name or "%d.patch" % n)
        with open(path, "wb") as f:
            f.write(data)
        with open(os.path.join(self.h, "commit-messages", "%d.txt" % n), "w") as f:
            f.write(message or "feat: change %d\n\nbody %d\n" % (n, n))
        return path

    def finish(self):  # the lane's worktree holds exactly the patches' result; DONE and the lane's own account exist
        for d, _, files in os.walk(self.scratch):
            if ".git" in d.split(os.sep):
                continue
            for x in files:
                rel = os.path.relpath(os.path.join(d, x), self.scratch)
                dst = os.path.join(self.a["worktree"], rel)
                os.makedirs(os.path.dirname(dst), exist_ok=True)
                shutil.copyfile(os.path.join(d, x), dst)
        for n in ("RESULTS.md", "DECISIONS.md", "NEXT-PR.md"):
            with open(os.path.join(self.h, n), "w") as f:
                f.write("the lane's own claims\n")
        os.makedirs(os.path.join(self.h, "evidence"), exist_ok=True)
        with open(os.path.join(self.h, "evidence", "1.txt"), "w") as f:
            f.write("PASSED\n")
        with open(os.path.join(self.h, "DONE"), "w") as f:
            f.write("2026-12-13T00:00:00\n")

    def go(self, write=True, **kw):
        return rv.review_input(self.r, "alpha", "betarev", write=write, log=lambda s: None, **kw)

    def refused(self, *needles, **kw):
        with self.assertRaises(rnd.RoundError) as c:
            self.go(**kw)
        msg = str(c.exception)
        self.assertTrue(msg.startswith("REFUSED"), msg)
        for n in needles:
            self.assertIn(n, msg)
        self.assertFalse(os.path.lexists(self.target))
        self.assertEqual([x for x in os.listdir(self.rev["work_dir"]) if x.startswith(".review-input")] if os.path.isdir(
            self.rev["work_dir"]) else [], [])  # no half folder
        self.assertEqual(git(self.repo, "rev-parse", "HEAD"), self.head)

    def test_writes_the_input_read_only(self):
        rep = self.go()
        self.assertTrue(rep["written"])
        t = self.target
        with open(os.path.join(t, "tree", "README.md")) as f:
            self.assertEqual(f.read(), "hello\nalpha\n")
        self.assertTrue(os.path.isfile(os.path.join(t, "tree", "swarm", "alpha.py")))
        with open(os.path.join(t, "lane.diff")) as f:
            d = f.read()
        for s in ("+alpha", "b/swarm/alpha.py", "b/docs/a.md"):
            self.assertIn(s, d)
        with open(os.path.join(t, "lane-commits.txt")) as f:
            c = f.read()
        self.assertLess(c.index("feat: change 1"), c.index("feat: change 2"))
        self.assertEqual(sorted(os.listdir(os.path.join(t, "patches"))), ["1.patch", "2.patch"])
        with open(os.path.join(t, "spec.md")) as f:
            s = f.read()
        self.assertIn("alpha spec for R9-TEST, base %s" % self.base, s)
        self.assertNotIn("review spec", s)
        self.assertNotIn("```", s)
        self.assertFalse(os.path.exists(os.path.join(t, "proposals")))
        self.assertEqual(sorted(os.listdir(t)), ["INPUT.md", "lane-commits.txt", "lane.diff", "patches", "spec.md", "tree"])
        for n in ("RESULTS.md", "DECISIONS.md", "NEXT-PR.md", "evidence"):
            for d, dirs, files in os.walk(t):
                self.assertNotIn(n, dirs + files)
        with open(os.path.join(t, "INPUT.md")) as f:
            self.assertIn("RESULTS.md", f.read())  # named as left out
        for d, dirs, files in os.walk(t):
            for x in dirs + files:
                self.assertFalse(os.lstat(os.path.join(d, x)).st_mode & stat.S_IWUSR, os.path.join(d, x))
        self.assertFalse(os.access(os.path.join(t, "spec.md"), os.W_OK))
        self.assertEqual(git(self.repo, "rev-parse", "HEAD"), self.head)
        self.assertEqual(git(self.repo, "branch", "--list"), git(self.repo, "branch", "--list"))
        self.assertEqual(git(self.a["worktree"], "rev-parse", "HEAD"), self.base)
        os.chmod(t, 0o755)  # let the fixture clean up
        for d, dirs, files in os.walk(t):
            for x in dirs:
                os.chmod(os.path.join(d, x), 0o755)

    def test_preview_writes_nothing(self):
        rep = self.go(write=False)
        self.assertFalse(rep["written"])
        self.assertFalse(os.path.lexists(self.target))
        self.assertEqual([x for x in os.listdir(self.rev["work_dir"]) if x.startswith(".review-input")], [])
        self.assertIn("RESULTS.md", " ".join(rep["left_out_present"] + [x for x, _ in rv.LEFT_OUT]))
        self.assertTrue(any("RESULTS.md" in x for x in rep["left_out_present"]))

    def test_proposals_are_copied_when_present(self):
        os.makedirs(os.path.join(self.h, "proposals"))
        with open(os.path.join(self.h, "proposals", "AGENTS-x.md"), "w") as f:
            f.write("p\n")
        self.go()
        self.assertTrue(os.path.isfile(os.path.join(self.target, "proposals", "AGENTS-x.md")))
        os.chmod(self.target, 0o755)
        for d, dirs, files in os.walk(self.target):
            for x in dirs:
                os.chmod(os.path.join(d, x), 0o755)

    def test_a_symlink_in_proposals_is_refused(self):
        os.makedirs(os.path.join(self.h, "proposals"))
        os.symlink("/nonexistent/x", os.path.join(self.h, "proposals", "link"))
        self.refused("symlink")

    def test_spec_file_overrides(self):
        s = os.path.join(self.tmp, "spec.txt")
        with open(s, "w") as f:
            f.write("my task\n")
        self.r["prompt"] = {}
        self.go(spec_file=s)
        with open(os.path.join(self.target, "spec.md")) as f:
            self.assertEqual(f.read(), "my task\n")
        os.chmod(self.target, 0o755)
        for d, dirs, files in os.walk(self.target):
            for x in dirs:
                os.chmod(os.path.join(d, x), 0o755)

    def test_a_note_without_fences(self):
        note = os.path.join(self.tmp, "plain.md")
        with open(note, "w", encoding="utf-8") as f:
            f.write(UNFENCED)
        self.r["prompt"] = {"file": note}
        self.go()
        with open(os.path.join(self.target, "spec.md")) as f:
            self.assertEqual(f.read(), "# PAI 线 alpha（the lane under review）\n\nalpha plain for R9-TEST.\n")
        os.chmod(self.target, 0o755)
        for d, dirs, files in os.walk(self.target):
            for x in dirs:
                os.chmod(os.path.join(d, x), 0o755)

    def test_no_prompt_note_asks_for_spec(self):
        self.r["prompt"] = {}
        self.refused("--spec")

    def test_no_prompt_note_names_the_lanes_own_prompt_file(self):
        # P33B: a round made from LANES.toml has no prompt note; the lane's rendered prompt is the file to give as --spec
        self.r["prompt"] = {}
        pf = os.path.join(self.tmp, "alpha-prompt.txt")
        with open(pf, "w") as f:
            f.write("alpha prompt\n")
        rnd.lane(self.r, "alpha")["prompt_file"] = pf
        self.refused("--spec", pf)

    def test_no_done(self):
        os.remove(os.path.join(self.h, "DONE"))
        self.refused("no DONE")

    def test_gap_in_numbers(self):
        os.rename(os.path.join(self.h, "patches", "2.patch"), os.path.join(self.h, "patches", "3.patch"))
        self.refused("gap", "2")

    def test_missing_commit_message(self):
        os.remove(os.path.join(self.h, "commit-messages", "2.txt"))
        self.refused("commit-messages/2.txt")

    def test_no_patches(self):
        shutil.rmtree(os.path.join(self.h, "patches"))
        self.refused("no patches")

    def test_patch_that_does_not_apply(self):
        with open(os.path.join(self.h, "patches", "2.patch"), "w") as f:
            f.write("diff --git a/README.md b/README.md\n--- a/README.md\n+++ b/README.md\n@@ -1 +1,2 @@\n nothere\n+x\n")
        self.refused("patch 2", "does not apply")

    def test_worktree_with_extra_change(self):
        with open(os.path.join(self.a["worktree"], "extra.txt"), "w") as f:
            f.write("not in a patch\n")
        with open(os.path.join(self.a["worktree"], "README.md"), "a") as f:
            f.write("more\n")
        self.refused("not the lane's worktree", "extra.txt", "README.md")

    def test_worktree_missing_a_patched_file(self):
        os.remove(os.path.join(self.a["worktree"], "docs", "a.md"))
        self.refused("docs/a.md", "only after the patches")

    def paths(self, header):
        self.n += 1
        return self.save(self.n, header.encode())

    def test_absolute_dotdot_and_symlink_paths_are_refused(self):
        for hdr, needle in (
                ("diff --git a/../../evil b/../../evil\nnew file mode 100644\n--- /dev/null\n+++ b/../../evil\n@@ -0,0 +1 @@\n+x\n", ".."),
                ("diff --git a//opt/x b//opt/x\nnew file mode 100644\n--- /dev/null\n+++ b//opt/x\n@@ -0,0 +1 @@\n+x\n", "empty"),
                ("diff --git a/l b/l\nnew file mode 120000\n--- /dev/null\n+++ b/l\n@@ -0,0 +1 @@\n+/nonexistent\n\\ No newline at end of file\n", "symlink"),
                ("--- /opt/a\n+++ /opt/a\n@@ -1 +1 @@\n-a\n+b\n", "absolute")):
            self.paths(hdr)
            self.refused("patch 3", needle)
            os.remove(os.path.join(self.h, "patches", "3.patch"))
            self.n = 2

    def test_a_non_ascii_file_name_and_a_hunk_line_like_a_header_are_not_refused(self):
        self.patch({"docs/caf\u00e9.md": "x\n", "docs/q.sql": "-- see ../x\nselect 1;\n"})
        self.patch({"docs/q.sql": "select 1;\n"})  # the removed line reads `--- see ../x` in the patch
        self.finish()
        with open(os.path.join(self.h, "patches", "3.patch"), encoding="utf-8") as f:
            self.assertIn('"b/docs/caf\\303\\251.md"', f.read())  # git quotes the name: the check must read it
        with open(os.path.join(self.h, "patches", "4.patch"), encoding="utf-8") as f:
            self.assertIn("--- see ../x", f.read())
        self.go()
        os.chmod(self.target, 0o755)
        for d, dirs, files in os.walk(self.target):
            for x in dirs:
                os.chmod(os.path.join(d, x), 0o755)

    def test_a_header_after_a_hunk_is_still_checked(self):
        self.paths("diff --git a/README.md b/README.md\n--- a/README.md\n+++ b/README.md\n@@ -1 +1 @@\n-hello\n+bye\n"
                   "diff --git a/../x b/../x\nnew file mode 100644\n--- /dev/null\n+++ b/../x\n@@ -0,0 +1 @@\n+x\n")
        self.refused("patch 3", "..")

    def spec_of(self, text, lane="alpha"):
        note = os.path.join(self.tmp, "n.md")
        with open(note, "w", encoding="utf-8") as f:
            f.write(text)
        self.r["prompt"] = {"file": note}
        return rv.spec_block(self.r, rnd.lane(self.r, lane))

    def test_a_comment_line_in_a_code_block_does_not_end_the_spec(self):
        plain = "# PAI 线 alpha（x）\n\nrun:\n```bash\n# a comment\nls\n```\nafter the code\n\n# 复核 betarev（review alpha）\nrev\n"
        self.assertEqual(self.spec_of(plain), plain.split("\n\n# 复核")[0] + "\n")
        fenced = "```text\n# PAI 线 alpha（x）\nnext:\n# not a heading either\n```\n```text\n# 复核 betarev（review alpha）\nrev\n```\n"
        self.assertEqual(self.spec_of(fenced), "# PAI 线 alpha（x）\nnext:\n# not a heading either\n")

    def test_the_lane_own_heading_wins_over_a_review_heading_that_names_it_earlier(self):
        text = "# 复核 betarev（review alpha）\nrev body\n\n# PAI 线 the lane called alpha, written later in the line\nalpha body\n"
        self.assertEqual(self.spec_of(text), "# PAI 线 the lane called alpha, written later in the line\nalpha body\n")

    def test_target_exists(self):
        os.makedirs(self.target)
        with self.assertRaises(rnd.RoundError) as c:
            self.go()
        self.assertIn("exists already", str(c.exception))
        self.assertEqual(os.listdir(self.target), [])

    def test_bad_lane_pair(self):
        for lane, rev, needle in (("alpha", "alpha", "does not review itself"), ("alpha", "nobody", "not in round"),
                                  ("nobody", "betarev", "not in round")):
            with self.assertRaises(rnd.RoundError) as c:
                rv.review_input(self.r, lane, rev, write=True)
            self.assertIn(needle, str(c.exception))
            self.assertTrue(str(c.exception).startswith("REFUSED"))
        self.assertFalse(os.path.lexists(self.target))

    def test_cli(self):
        code, out, err = self.run_round("review-input", "alpha", "betarev", "--round-file", self.path)
        self.assertEqual(code, 0, err + out)
        self.assertIn("preview", out)
        self.assertIn("RESULTS.md", out)
        self.assertFalse(os.path.lexists(self.target))
        code, out, err = self.run_round("review-input", "alpha", "betarev", "--round-file", self.path, "--write")
        self.assertEqual(code, 0, err + out)
        self.assertTrue(os.path.isdir(self.target))
        code, out, err = self.run_round("review-input", "alpha", "betarev", "--round-file", self.path, "--write")
        self.assertEqual(code, 1)
        self.assertIn("REFUSED", err)
        os.chmod(self.target, 0o755)
        for d, dirs, files in os.walk(self.target):
            for x in dirs:
                os.chmod(os.path.join(d, x), 0o755)


if __name__ == "__main__":
    unittest.main()
