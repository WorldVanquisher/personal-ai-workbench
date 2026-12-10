"""PAIR8-20261208 waitref (W4 and the end-to-end of W1/W2): `pai round wait` checks a lane's handoff folder when DONE is there
(patches/N.patch <-> commit-messages/N.txt, files NEXT-PR.md / RESULTS.md name), --strict-handoff makes that the exit code, and
a real (stand-in claude) run writes <run>.refusals.jsonl that `wait --refusals` lists. Own isolation: the caller's environment
(tools/strict_unittest.CALLER_ENV) is dropped and HOME is a temporary folder."""
import json
import os
import sys
import tempfile
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
SWARM = os.path.dirname(HERE)
sys.path.insert(0, SWARM)
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(os.path.dirname(SWARM), "tools"))
from strict_unittest import CALLER_ENV  # noqa: E402
import round_wait  # noqa: E402
import test_round_wait as trw  # noqa: E402


def put(root, rel, text="x\n"):
    p = os.path.join(root, rel)
    os.makedirs(os.path.dirname(p), exist_ok=True)
    with open(p, "w") as f:
        f.write(text)


class Gaps(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.h = os.path.join(self.tmp.name, "lane")
        os.makedirs(self.h)

    def test_a_whole_handoff_has_no_gap(self):
        put(self.h, "patches/1.patch")
        put(self.h, "commit-messages/1.txt")
        put(self.h, "proposals/AGENTS-x.md")
        put(self.h, "NEXT-PR.md", "`git apply patches/1.patch`, message `commit-messages/1.txt`; see $HANDOFF/proposals/AGENTS-x.md.\n"
                                  "Placeholders patches/N.patch, commit-messages/<N>.txt, patches/*.patch and proposals/ are not files.\n")
        self.assertEqual(round_wait.handoff_gaps(self.h), [])

    def test_no_code_and_an_empty_folder_are_whole(self):
        self.assertEqual(round_wait.handoff_gaps(self.h), [])
        put(self.h, "NEXT-PR.md", "无代码提交\n")
        self.assertEqual(round_wait.handoff_gaps(self.h), [])
        self.assertEqual(round_wait.handoff_gaps(os.path.join(self.h, "nope")), [])

    def test_a_patch_without_its_message_and_the_reverse(self):
        put(self.h, "patches/1.patch")
        put(self.h, "patches/2.patch")
        put(self.h, "commit-messages/2.txt")
        put(self.h, "commit-messages/3.txt")
        self.assertEqual(round_wait.handoff_gaps(self.h), ["commit-messages/1.txt missing (patches/1.patch is there)",
                                                          "patches/3.patch missing (commit-messages/3.txt is there)"])

    def test_a_file_named_in_next_pr_or_results_that_is_not_there(self):
        put(self.h, "NEXT-PR.md", "1. `commit-messages/1.txt`\n| patches/1.patch. | proposals/a.patch, |\n**proposals/b.md**\n")
        put(self.h, "RESULTS.md", "see ${HANDOFF}/proposals/c.md and %s/proposals/d.md and ./patches/e.patch\n" % self.h)
        self.assertEqual(round_wait.handoff_gaps(self.h), [
            "commit-messages/1.txt missing (named in NEXT-PR.md)", "patches/1.patch missing (named in NEXT-PR.md)",
            "proposals/a.patch missing (named in NEXT-PR.md)", "proposals/b.md missing (named in NEXT-PR.md)",
            "proposals/c.md missing (named in RESULTS.md)", "proposals/d.md missing (named in RESULTS.md)",
            "patches/e.patch missing (named in RESULTS.md)"])

    def test_a_path_in_another_folder_is_not_this_handoffs_gap(self):
        put(self.h, "NEXT-PR.md", "other lane: /srv/x/other/proposals/AGENTS-y.patch and ../other/patches/1.patch\n")
        self.assertEqual(round_wait.handoff_gaps(self.h), [])


class FullWidth(unittest.TestCase):
    """PAIR13-20261210 handoffcjk: the five false INCOMPLETEs of 12-10 (full-width punctuation read as part of a path; a
    review lane's patch in proposals/) are not gaps, and a file that is really missing still is."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.h = os.path.join(self.tmp.name, "lane")
        os.makedirs(self.h)

    def files(self, *rels):
        for rel in rels:
            put(self.h, rel)

    def test_hxminor_a_full_width_bracket_and_list_comma_end_the_path(self):
        self.files("patches/1.patch", "patches/2.patch", "commit-messages/1.txt", "commit-messages/2.txt")
        put(self.h, "NEXT-PR.md", "## Commit 1 — patches/1.patch\n"
                                  "Message: commit-messages/1.txt（标题 `claim_check: word a missing module`）\n"
                                  "## Commit 2 — patches/2.patch\n"
                                  "Message: commit-messages/2.txt（标题 `full_checks: a step also starts`）\n")
        put(self.h, "RESULTS.md", "- worker 没有 commit；改动在 worktree 里，也在 patches/1.patch、patches/2.patch。\n")
        self.assertEqual(round_wait.handoff_check(self.h), ([], []))
        self.assertEqual(round_wait.handoff_gaps(self.h), [])

    def test_refmulti_a_closing_full_width_bracket_ends_the_path(self):
        self.files("patches/1.patch", "patches/2.patch", "commit-messages/1.txt", "commit-messages/2.txt")
        put(self.h, "RESULTS.md", "| P10-RFM-002 | done（`--full` 命令行开关待 owner 合 patches/2.patch） | evidence/x.txt |\n")
        self.assertEqual(round_wait.handoff_check(self.h), ([], []))

    def test_every_full_width_mark_and_curly_quote_ends_a_path(self):
        self.files("patches/1.patch", "commit-messages/1.txt", "proposals/说明.md")
        marks = "（）、。，；：「」『』《》！？【】〈〉“”‘’　"
        put(self.h, "RESULTS.md", "".join("见 patches/1.patch%s和 proposals/说明.md%s\n" % (m, m) for m in marks))
        self.assertEqual(round_wait.handoff_check(self.h), ([], []))
        for m in marks:
            put(self.h, "RESULTS.md", "见 patches/9.patch%s其余\n" % m)
            self.assertEqual(round_wait.handoff_gaps(self.h), ["patches/9.patch missing (named in RESULTS.md)"], repr(m))
        os.remove(os.path.join(self.h, "RESULTS.md"))
        put(self.h, "NEXT-PR.md", "“patches/7.patch”、「proposals/缺的.md」\n")
        self.assertEqual(round_wait.handoff_gaps(self.h), ["patches/7.patch missing (named in NEXT-PR.md)",
                                                          "proposals/缺的.md missing (named in NEXT-PR.md)"])

    def test_han_glued_after_the_extension_is_prose_and_a_pattern_is_not_a_name(self):
        self.files("patches/1.patch", "commit-messages/1.txt", "proposals/说明.md", "proposals/a.b说明.md")
        put(self.h, "RESULTS.md", "也在 patches/1.patch里，见 proposals/说明.md 和 proposals/a.b说明.md；"
                                  "命名 proposals/N-*.patch、proposals/4-…patch。\n")
        self.assertEqual(round_wait.handoff_check(self.h), ([], []))
        put(self.h, "RESULTS.md", "也在 patches/2.patch里说明\n")
        self.assertEqual(round_wait.handoff_gaps(self.h), ["patches/2.patch missing (named in RESULTS.md)"])

    def test_flh_web4rev_a_review_lanes_patch_in_proposals(self):
        self.files("REVIEW.md", "RESULTS.md", "commit-messages/1.txt", "proposals/4-unitcorrections-settled.patch",
                   "proposals/4-unitcorrections-settled.md")
        put(self.h, "NEXT-PR.md", "可选：打 `proposals/4-unitcorrections-settled.patch`，并入 commit 1：\n"
                                  "commit message（见 `commit-messages/1.txt`）。\n")
        self.assertEqual(round_wait.handoff_gaps(self.h), [])

    def test_hxminorrev_a_review_lanes_numbered_patch_in_proposals(self):
        self.files("REVIEW.md", "commit-messages/3.txt", "proposals/3-claim-check-new-submodule.patch",
                   "proposals/3-claim-check-new-submodule.md")
        put(self.h, "NEXT-PR.md", "    patch -p1 < proposals/3-claim-check-new-submodule.patch\nMessage：`commit-messages/3.txt`。\n")
        put(self.h, "RESULTS.md", "补丁 `proposals/3-claim-check-new-submodule.patch` 带测试，建议一起收（待你定）。\n")
        self.assertEqual(round_wait.handoff_check(self.h), ([], []))

    def test_a_work_lanes_message_pairs_with_a_proposal_of_the_same_prefix(self):
        self.files("commit-messages/3.txt", "proposals/3-xxx.patch", "commit-messages/review-1.txt", "proposals/review-1.patch")
        self.assertEqual(round_wait.handoff_check(self.h), ([], []))

    def test_a_prefix_is_the_whole_number(self):
        self.files("commit-messages/3.txt", "proposals/31-xxx.patch", "proposals/3x.patch")
        self.assertEqual(round_wait.handoff_gaps(self.h), ["patches/3.patch missing (commit-messages/3.txt is there)"])

    def test_a_work_lane_still_reports_what_is_really_missing(self):
        self.files("patches/1.patch", "commit-messages/1.txt", "commit-messages/2.txt")
        put(self.h, "RESULTS.md", "改动在 patches/1.patch、patches/3.patch。说明见 proposals/gone.md（待定）\n")
        put(self.h, "NEXT-PR.md", "Message: commit-messages/4.txt（标题 `x`）\n")
        self.assertEqual(round_wait.handoff_gaps(self.h), [
            "patches/2.patch missing (commit-messages/2.txt is there)",
            "commit-messages/4.txt missing (named in NEXT-PR.md)",
            "patches/3.patch missing (named in RESULTS.md)", "proposals/gone.md missing (named in RESULTS.md)"])

    def test_a_review_lane_still_reports_a_named_file_that_is_missing(self):
        self.files("REVIEW.md", "proposals/2-fix.patch")
        put(self.h, "NEXT-PR.md", "打 `proposals/2-fix.patch` 和 proposals/3-gone.patch（可选）\n")
        gaps, hints = round_wait.handoff_check(self.h)
        self.assertEqual(gaps, ["proposals/3-gone.patch missing (named in NEXT-PR.md)"])
        self.assertEqual(hints, ["proposals/2-fix.patch has no proposals/2-fix.md and no commit-messages/2-fix.txt or 2.txt"])

    def test_a_review_lanes_unpaired_files_are_hints_not_gaps(self):
        self.files("REVIEW.md", "commit-messages/5.txt", "patches/6.patch")
        gaps, hints = round_wait.handoff_check(self.h)
        self.assertEqual(gaps, [])
        self.assertEqual(hints, ["commit-messages/6.txt missing (patches/6.patch is there)",
                                 "commit-messages/5.txt has no patch (no patches/5.patch, no proposals/5.patch or 5-*.patch)"])

    def test_a_review_lane_without_review_md_is_checked_as_a_work_lane(self):
        self.files("commit-messages/1.txt", "proposals/4-x.patch")
        self.assertEqual(round_wait.handoff_gaps(self.h), ["patches/1.patch missing (commit-messages/1.txt is there)"])

    def test_hints_are_note_lines_that_leave_the_flag_alone(self):
        self.files("DONE", "REVIEW.md", "commit-messages/5.txt")
        lines, ok, incomplete = round_wait.full_summary({}, {"name": "rev", "handoff_dir": self.h})
        self.assertFalse(incomplete)
        self.assertIn("  handoff  note: commit-messages/5.txt has no patch (no patches/5.patch, no proposals/5.patch or 5-*.patch)", lines)
        self.assertFalse(any("INCOMPLETE" in x for x in lines), lines)


class DashesAndEmphasis(unittest.TestCase):
    """handoffcjkrev: a dash (——, –) or a middle dot after a name ends it like full-width punctuation; a name in markdown
    emphasis followed by a full stop (`*patches/7.patch*.`) is still a name, while `proposals/N-*.patch` stays a pattern."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.h = os.path.join(self.tmp.name, "lane")
        for rel in ("patches/1.patch", "commit-messages/1.txt"):
            put(self.h, rel)

    def test_a_dash_or_a_middle_dot_ends_a_name(self):
        put(self.h, "RESULTS.md", "patches/1.patch——这是补丁；commit-messages/1.txt–标题；patches/1.patch·说明\n")
        self.assertEqual(round_wait.handoff_check(self.h), ([], []))
        put(self.h, "RESULTS.md", "patches/2.patch——缺的\n")
        self.assertEqual(round_wait.handoff_gaps(self.h), ["patches/2.patch missing (named in RESULTS.md)"])

    def test_an_emphasised_name_before_a_full_stop_is_still_checked(self):
        put(self.h, "RESULTS.md", "see *patches/7.patch*. 也见 *proposals/8.md*和\n")
        self.assertEqual(round_wait.handoff_gaps(self.h), ["patches/7.patch missing (named in RESULTS.md)",
                                                          "proposals/8.md missing (named in RESULTS.md)"])
        put(self.h, "RESULTS.md", "命名 proposals/N-*.patch、proposals/fix*.patch、**patches/1.patch**。\n")
        self.assertEqual(round_wait.handoff_check(self.h), ([], []))


class EndToEnd(trw.Wait):
    """The stand-in claude of test_round_wait; only the tests below run (the inherited ones are switched off)."""

    def setUp(self):
        env = mock.patch.dict(os.environ)
        env.start()
        self.addCleanup(env.stop)
        for k in CALLER_ENV:
            os.environ.pop(k, None)
        home = tempfile.TemporaryDirectory()  # removed again: a bare mkdtemp() left one empty folder per test in TMPDIR
        self.addCleanup(home.cleanup)
        os.environ["HOME"] = home.name
        super().setUp()

    def done(self, lane="alpha"):
        put(self.lane(lane)["handoff_dir"], "DONE", "now\n")

    def test_a_run_writes_its_refusals_file_and_the_record_points_at_it(self):
        guard = "PreToolUse:Bash hook error: [python3 /x/round_guard.py --a --b]: pai-swarm guard: `git add` is disabled [Bash]"
        self.behave(refusals=[guard, "Permission for this command was denied by a built-in Claude Code safety check: nope",
                              "Permission to use Bash with command x has been denied."])
        code, out, err = self.go("alpha")
        self.assertEqual(code, 0, out + err)
        self.assertIn("  refused  guard 1, permission 1, classifier 0, builtin 1", out)
        ref = self.lane()["events"][-1]["refused"]
        self.assertEqual((ref["guard"], ref["permission"], ref["classifier"], ref["builtin"]), (1, 1, 0, 1))
        self.assertRegex(ref["file"], r"^headless/[^/]+\.refusals\.jsonl$")
        with open(os.path.join(self.lane()["work_dir"], ref["file"])) as f:
            recs = [json.loads(x) for x in f]
        self.assertEqual([r["kind"] for r in recs], ["guard", "builtin", "permission"])
        self.assertEqual(recs[0]["command"], "SECRET-COMMAND")  # the stand-in's command
        self.assertEqual(recs[0]["tool"], "Bash")

    def test_wait_lists_every_refusal_only_with_the_flag(self):
        self.behave(refusals=["pai-swarm guard: a%d [Bash]" % i for i in range(5)] + ["Permission for this command was denied by a built-in Claude Code safety check"])
        code, launch_out, err = self.go("alpha")
        self.assertEqual(code, 0, launch_out + err)
        code, plain, err = self.wait("alpha")
        self.assertEqual((code, err), (0, ""))
        self.assertNotIn("refusals", plain)
        self.assertEqual(len([x for x in plain.splitlines() if x.startswith("           ")]), 3)  # the first three, as before
        code, out, err = self.wait("alpha", "--refusals")
        self.assertEqual((code, err), (0, ""))
        self.assertTrue(out.startswith(plain.rstrip("\n").rsplit("\n", 1)[0]) or plain.splitlines()[0] in out)
        self.assertIn("  refusals 6", out)
        self.assertIn("    5. [guard] a4 [Bash]", out)
        self.assertIn("    6. [builtin] Permission for this command was denied", out)
        self.assertIn("       Bash: SECRET-COMMAND", out)

    def test_an_incomplete_handoff_is_a_line_and_only_strict_changes_the_exit(self):
        code, out, err = self.go("alpha")
        self.assertEqual(code, 0, out + err)
        h = self.lane()["handoff_dir"]
        put(h, "NEXT-PR.md", "message: commit-messages/1.txt\n")
        code, early, err = self.wait("alpha", "--strict-handoff")
        self.assertEqual(code, 0, early)  # no DONE yet: nothing is checked
        self.assertNotIn("INCOMPLETE", early)
        self.done()
        code, out, err = self.wait("alpha")
        self.assertEqual(code, 0, out)
        lines = out.splitlines()
        i = lines.index(next(x for x in lines if x.startswith("  handoff  DONE present")))
        self.assertEqual(lines[i + 1], "  handoff  INCOMPLETE: commit-messages/1.txt missing (named in NEXT-PR.md)")
        code, out, err = self.wait("alpha", "--strict-handoff")
        self.assertEqual(code, 1, out)
        put(h, "commit-messages/1.txt")
        put(h, "patches/1.patch")
        code, out, err = self.wait("alpha", "--strict-handoff")
        self.assertEqual(code, 0, out)
        self.assertNotIn("INCOMPLETE", out)


for _name in [n for n in dir(trw.Wait) if n.startswith("test")]:  # the inherited tests belong to test_round_wait
    setattr(EndToEnd, _name, None)

if __name__ == "__main__":
    unittest.main()
