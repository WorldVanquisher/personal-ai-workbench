"""R7 day-0 contract tests (R7P-DES-009). Written before the code: against the day-0 stubs most of them fail,
and each R7 lane makes its own pass. Standalone: temporary git repositories, no network, no agent."""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
import agents_inbox  # noqa: E402
from helpers import GIT_ISOLATION  # noqa: E402
import agents_plan  # noqa: E402
import lane_l2  # noqa: E402
import rules_view  # noqa: E402


def read_text(path):
    with open(path) as f:
        return f.read()


def write_text(path, text):
    with open(path, "w") as f:
        f.write(text)


def read_json(path):
    with open(path) as f:
        return json.load(f)


def git(cwd, *a):
    env = dict(os.environ, **GIT_ISOLATION, GIT_AUTHOR_NAME="t", GIT_AUTHOR_EMAIL="t@example.invalid", GIT_COMMITTER_NAME="t",
               GIT_COMMITTER_EMAIL="t@example.invalid")
    return subprocess.run(["git", "-C", cwd, *a], capture_output=True, text=True, env=env, check=True).stdout


def repo_with(files, tmp):
    r = os.path.join(tmp, "repo")
    os.makedirs(r)
    subprocess.run(["git", "init", "-q", "-b", "main", r], check=True)
    for n, t in files.items():
        p = os.path.join(r, n)
        os.makedirs(os.path.dirname(p), exist_ok=True)
        if t.startswith("->"):
            os.symlink(t[2:], p)
        else:
            with open(p, "w") as f:
                f.write(t)
    git(r, "add", "-A")
    git(r, "commit", "-qm", "init")
    wt = os.path.join(tmp, "wt")
    git(r, "worktree", "add", "-q", "-b", "lane/a", wt)
    return r, wt


def round_rec(wt, agent="claude", tmp=None):
    return {"round": "R7-T", "lanes": [{"name": "a", "worktree": wt, "branch": "lane/a",
                                        "work_dir": os.path.join(tmp or wt, "work"), "handoff_dir": os.path.join(tmp or wt, "ho"),
                                        "def": {"agent": agent, "goal": "g", "scope": {"write": ["src/"]}}}]}


needs_git = unittest.skipUnless(shutil.which("git"), "git is not installed")


@needs_git
class SplitPlan(unittest.TestCase):           # lane: agents (R7-AGT)
    def test_detect_reports_symlink_claude_md(self):
        with tempfile.TemporaryDirectory() as t:
            _, wt = repo_with({"AGENTS.md": "# r\n- a\n", "CLAUDE.md": "->AGENTS.md"}, t)
            files = {f["path"]: f for f in agents_plan.detect(wt)["files"]}
            self.assertEqual(files["CLAUDE.md"]["form"], "symlink")
            self.assertEqual(files["CLAUDE.md"]["git_mode"], "120000")

    def test_skeleton_plan_passes_check(self):
        with tempfile.TemporaryDirectory() as t:
            _, wt = repo_with({"AGENTS.md": "# r\n- a\n"}, t)
            plan = agents_plan.skeleton_plan(wt)
            self.assertEqual([p for p in agents_plan.check(plan, read_text(os.path.join(wt, "AGENTS.md")))
                              if p[0] == "ERROR"], [])

    def test_check_refuses_gap_and_local_path_in_constitution(self):
        src = "# r\n- see /home/x/notes\n- b\n"
        plan = {"format": "pai-agents-split", "version": 1, "source": {"sha256": agents_plan.sha(src), "lines": 3},
                "segments": [{"id": "S001", "lines": [1, 2], "layer": "constitution", "dest": {"file": "AGENTS.md"}}],
                "dests": [{"file": "AGENTS.md", "layer": "constitution"}]}
        msgs = " ".join(m for lv, m in agents_plan.check(plan, src) if lv == "ERROR")
        self.assertIn("local machine path", msgs)
        self.assertIn("the source has 3 lines", msgs)

    def test_plan_classifies_headings_into_segments(self):
        """R7: `pai agents plan` splits by heading, not one segment for the whole file."""
        with tempfile.TemporaryDirectory() as t:
            _, wt = repo_with({"AGENTS.md": "# r\n\n## Safety\n- a\n\n## Extraction\n- b\n"}, t)
            self.assertGreaterEqual(len(agents_plan.skeleton_plan(wt)["segments"]), 3)


@needs_git
class LaneL2(unittest.TestCase):              # lane: rules (R7-RUL)
    def test_claude_target_imports_agents_when_no_claude_md(self):
        t = lane_l2.choose_target("claude", {"files": [{"path": "AGENTS.md", "form": "file"}]})
        self.assertEqual((t["file"], t["import_agents"]), ("CLAUDE.local.md", True))

    def test_claude_target_no_import_when_claude_md_imports(self):
        t = lane_l2.choose_target("claude", {"files": [{"path": "AGENTS.md"}, {"path": "CLAUDE.md", "form": "import"}]})
        self.assertFalse(t["import_agents"])

    def test_codex_target_embeds_l0(self):
        t = lane_l2.choose_target("codex", {"files": [{"path": "AGENTS.md"}]})
        self.assertEqual((t["file"], t["embed_l0"]), ("AGENTS.override.md", True))

    def test_l2_keeps_worktree_clean_claude(self):
        with tempfile.TemporaryDirectory() as t:
            _, wt = repo_with({"AGENTS.md": "# r\n"}, t)
            res = lane_l2.write_l2(lane_l2.plan_l2(round_rec(wt, tmp=t), "a"))
            self.assertTrue(res["written"])
            self.assertEqual(git(wt, "status", "--porcelain"), "")
            self.assertTrue(read_text(os.path.join(wt, "CLAUDE.local.md")).startswith("@AGENTS.md\n"))

    def test_l2_keeps_worktree_clean_codex(self):
        with tempfile.TemporaryDirectory() as t:
            _, wt = repo_with({"AGENTS.md": "# r\n- keep\n"}, t)
            res = lane_l2.write_l2(lane_l2.plan_l2(round_rec(wt, "codex", t), "a"))
            self.assertTrue(res["written"])
            self.assertEqual(git(wt, "status", "--porcelain"), "")
            self.assertIn("- keep", read_text(os.path.join(wt, "AGENTS.override.md")))

    def test_l2_source_copy_in_work_dir(self):
        with tempfile.TemporaryDirectory() as t:
            _, wt = repo_with({"AGENTS.md": "# r\n"}, t)
            lane_l2.write_l2(lane_l2.plan_l2(round_rec(wt, tmp=t), "a"))
            rec = read_json(os.path.join(t, "work", "L2.json"))
            self.assertEqual(rec["format"], "pai-lane-l2")

    def test_tracked_target_is_refused(self):
        with tempfile.TemporaryDirectory() as t:
            _, wt = repo_with({"AGENTS.md": "# r\n", "CLAUDE.local.md": "committed by mistake\n"}, t)
            self.assertTrue(lane_l2.plan_l2(round_rec(wt, tmp=t), "a")["tracked"])

    def test_check_l2_reports_stale_l0(self):
        with tempfile.TemporaryDirectory() as t:
            _, wt = repo_with({"AGENTS.md": "# r\n"}, t)
            rr = round_rec(wt, tmp=t)
            lane_l2.write_l2(lane_l2.plan_l2(rr, "a"))
            with open(os.path.join(wt, "AGENTS.md"), "a") as f:
                f.write("- new rule\n")
            self.assertIn("stale-l0", [p["code"] for p in lane_l2.check_l2(rr, "a")])


@needs_git
class RulesView(unittest.TestCase):           # lane: rules (R7-RUL)
    def test_warns_when_local_file_blocks_agents_fallback(self):
        with tempfile.TemporaryDirectory() as t:
            _, wt = repo_with({"AGENTS.md": "# r\n"}, t)
            write_text(os.path.join(wt, "CLAUDE.local.md"), "lane\n")
            codes = [w["code"] for w in rules_view.effective_rules(wt)["loader"]["warnings"]]
            self.assertIn("l0-not-loaded", codes)

    def test_every_rule_has_source_and_layer(self):
        with tempfile.TemporaryDirectory() as t:
            _, wt = repo_with({"AGENTS.md": "# r\n- one\n- two\n"}, t)
            rules = rules_view.effective_rules(wt)["rules"]
            self.assertEqual(len(rules), 2)
            for r in rules:
                self.assertEqual(r["layer"], "L0")
                self.assertRegex(r["source"]["file"] + ":%d" % r["source"]["line"], r"^AGENTS\.md:[23]$")

    def test_rule_id_survives_line_move(self):
        a = rules_view.extract_rules("AGENTS.md", "- one\n", "L0")
        b = rules_view.extract_rules("AGENTS.md", "\n\n- one\n", "L0")
        self.assertTrue(a and b and a[0]["id"] == b[0]["id"])

    def test_import_is_followed(self):
        with tempfile.TemporaryDirectory() as t:
            _, wt = repo_with({"AGENTS.md": "# r\n- one\n", "CLAUDE.md": "@AGENTS.md\n"}, t)
            files = {f["path"]: f for f in rules_view.effective_rules(wt)["loader"]["files"]}
            self.assertEqual((files["AGENTS.md"]["loaded"], files["AGENTS.md"]["how"]), (True, "import"))


@needs_git
class Inbox(unittest.TestCase):               # lane: rules (R7-RUL) or inbox
    def _proposal(self, t):
        d = os.path.join(t, "R7-T", "a", "proposals")
        os.makedirs(d)
        with open(os.path.join(d, "AGENTS-x.md"), "w") as f:
            f.write("---\nformat: pai-agents-proposal/1\nid: R7-T-P001\nstatus: draft\nlayer: L0\ntargets: AGENTS.md\n"
                    "patch: AGENTS-x.patch\n---\n\n## Why\nw\n")
        with open(os.path.join(d, "AGENTS-x.patch"), "w") as f:
            f.write("--- a/AGENTS.md\n+++ b/AGENTS.md\n@@ -1 +1,2 @@\n # r\n+- new\n")
        return os.path.join(d, "AGENTS-x.md")

    def test_unsealed_proposal_is_listed(self):
        with tempfile.TemporaryDirectory() as t:
            self._proposal(t)
            self.assertEqual(len(agents_inbox.inbox(os.path.join(t, "R7-T"))["unsealed"]), 1)

    def test_seal_records_sealed_sha(self):
        with tempfile.TemporaryDirectory() as t:
            rec = agents_inbox.seal_proposal(self._proposal(t))
            self.assertRegex(rec["sealed_sha256"], r"^[0-9a-f]{64}$")

    def test_approve_refuses_wrong_sha(self):
        with tempfile.TemporaryDirectory() as t:
            md = self._proposal(t)
            agents_inbox.seal_proposal(md)
            with self.assertRaisesRegex(agents_inbox.ProposalError, "did not review"):
                agents_inbox.decide_proposal(md, "approved", "0" * 12)

    def test_patch_outside_l0_l1_is_refused(self):
        with tempfile.TemporaryDirectory() as t:
            md = self._proposal(t)
            p = md.replace(".md", ".patch")
            with open(p, "w") as f:
                f.write("--- a/src/x.py\n+++ b/src/x.py\n@@ -1 +1 @@\n-a\n+b\n")
            with self.assertRaisesRegex(agents_inbox.ProposalError, "L0/L1"):
                agents_inbox.seal_proposal(md)

    def test_prplan_one_commit_per_approved_proposal(self):
        """B4 §5: two approved proposals -> two commits in a temporary copy, one each, the repository untouched."""
        with tempfile.TemporaryDirectory() as t:
            r, _ = repo_with({"AGENTS.md": "# r\n- a\n- b\n- c\n- d\n"}, t)
            md1 = self._proposal(t)
            d = os.path.dirname(md1)
            with open(os.path.join(d, "AGENTS-x.patch"), "w") as f:
                f.write("--- a/AGENTS.md\n+++ b/AGENTS.md\n@@ -1,2 +1,3 @@\n # r\n+- new\n - a\n")
            with open(os.path.join(d, "AGENTS-y.md"), "w") as f:
                f.write("---\nformat: pai-agents-proposal/1\nid: R7-T-P002\nstatus: draft\nlayer: L0\n"
                        "targets: AGENTS.md\npatch: AGENTS-y.patch\n---\n\n## Why\ny\n")
            with open(os.path.join(d, "AGENTS-y.patch"), "w") as f:
                f.write("--- a/AGENTS.md\n+++ b/AGENTS.md\n@@ -4,2 +4,2 @@\n - c\n-- d\n+- e\n")
            for md in (md1, os.path.join(d, "AGENTS-y.md")):
                agents_inbox.decide_proposal(md, "approved", agents_inbox.seal_proposal(md, r)["sealed_sha256"])
            refs = git(r, "for-each-ref")
            plan = agents_inbox.prplan(os.path.join(t, "R7-T"), r)
            self.assertEqual(sorted(c["id"] for c in plan["commits"]), ["R7-T-P001", "R7-T-P002"])
            self.assertEqual(len({c["copy_commit"] for c in plan["commits"]}), 2)
            self.assertEqual([c["git_add"] for c in plan["commits"]], [["AGENTS.md"], ["AGENTS.md"]])
            self.assertEqual((plan["conflicts"], plan["refused"]), ([], []))
            self.assertEqual((git(r, "for-each-ref"), git(r, "status", "--porcelain")), (refs, ""))


if __name__ == "__main__":
    unittest.main()
