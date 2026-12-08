"""R7-RUL-002..008: pai-lanes/1 (load_lanes), choose_target, plan_l2 (Claude and Codex), write_l2.
Temporary git repositories only; no network, no agent."""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
import lane_l2  # noqa: E402
from helpers import GIT_ISOLATION  # noqa: E402

FIXTURE = os.path.join(HERE, "fixtures", "lanes-R7-20261123.toml")
ENV = dict(os.environ, **GIT_ISOLATION, GIT_AUTHOR_NAME="t", GIT_AUTHOR_EMAIL="t@example.invalid", GIT_COMMITTER_NAME="t",
           GIT_COMMITTER_EMAIL="t@example.invalid")


def read_text(path):
    with open(path) as f:
        return f.read()


def write_text(path, text):
    with open(path, "w") as f:
        f.write(text)


def read_json(path):
    with open(path) as f:
        return json.load(f)


def git(cwd, *a, check=True):
    return subprocess.run(["git", "-C", cwd, *a], capture_output=True, text=True, env=ENV, check=check).stdout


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


def rr(wt, tmp, agent="claude", **d):
    lane_def = {"agent": agent, "prefix": "R9-AAA", "goal": "the goal", "items": "R9-AAA-001..R9-AAA-003",
                "scope": {"write": ["src/"], "append_only": ["release/allowlist.txt"]},
                "checks": [["unit", "python3 -B -m unittest"]], "overrides": ["unattended: by recommendation"],
                "decisions_worker": ["implementation", "testing"]}
    lane_def.update(d)
    return {"round": "R9-T", "base_sha": "8a6990a12248a22bda11480f59542d466c88fac9",
            "lanes": [{"name": "a", "worktree": wt, "branch": "lane/a", "work_dir": os.path.join(tmp, "work"),
                       "handoff_dir": os.path.join(tmp, "ho"), "def": lane_def}]}


def write_toml(tmp, text):
    p = os.path.join(tmp, "LANES.toml")
    with open(p, "w") as f:
        f.write(text)
    return p


GOOD = '''format = "pai-lanes/1"
round = "R9-T"
[defaults]
agent = "claude"
add_dirs = ["{handoff_dir}", "{work_dir}"]
scope.read = ["docs/"]
[lanes.a]
prefix = "R9-AAA"
goal = "g"
items = "R9-AAA-001..R9-AAA-003"
scope.write = ["src/"]
[lanes.b]
prefix = "R9-BBB"
agent = "codex"
goal = "h"
items = ["R9-BBB-001", "R9-BBB-002"]
scope.write = ["lib/x.py"]
'''


class LoadLanes(unittest.TestCase):
    def test_the_real_round_file_loads(self):
        d = lane_l2.load_lanes(FIXTURE)
        self.assertEqual(d["round"], "R7-20261123")
        self.assertEqual(sorted(d["lanes"]), ["inbox", "rules"])
        rules = d["lanes"]["rules"]
        self.assertEqual(rules["prefix"], "R7-RUL")
        self.assertEqual(rules["agent"], "claude")  # from [defaults]
        self.assertEqual(len(rules["overrides"]), 4)  # from [defaults]
        self.assertIn("swarm/lane_l2.py", rules["scope"]["write"])
        self.assertEqual(len(lane_l2.item_ids(rules)), 20)
        self.assertEqual(len(d["sha256"]), 64)

    def test_defaults_merge_and_lane_wins(self):
        with tempfile.TemporaryDirectory() as t:
            d = lane_l2.load_lanes(write_toml(t, GOOD))
        self.assertEqual(d["lanes"]["b"]["agent"], "codex")
        self.assertEqual(d["lanes"]["a"]["agent"], "claude")
        self.assertEqual(d["lanes"]["a"]["scope"], {"read": ["docs/"], "write": ["src/"]})  # one level deep
        self.assertEqual(lane_l2.item_ids(d["lanes"]["b"]), ["R9-BBB-001", "R9-BBB-002"])
        self.assertNotEqual(lane_l2.def_sha256(d["lanes"]["a"]), lane_l2.def_sha256(d["lanes"]["b"]))

    def test_every_problem_is_reported_at_once(self):
        bad = GOOD.replace('scope.write = ["src/"]', 'scope.write = ["/abs/x", "../up", "C:\\\\win", "a\\\\b"]') \
                  .replace('prefix = "R9-BBB"', 'prefix = "R9-AAA"') \
                  .replace('items = "R9-AAA-001..R9-AAA-003"', 'items = "001..003"') \
                  .replace('goal = "h"', 'goal = "h"\nscope.wirte = ["x"]\ncolour = 1')
        with tempfile.TemporaryDirectory() as t:
            with self.assertRaises(lane_l2.L2Error) as cm:
                lane_l2.load_lanes(write_toml(t, bad))
        msg = str(cm.exception)
        for want in ("'/abs/x' is absolute", "'../up' climbs out", "backslashes", "prefix R9-AAA is also lanes.a's",
                     "items '001..003'", "scope.wirte: unknown", "unknown key(s) colour"):
            self.assertIn(want, msg)

    def test_items_must_be_full_ids_of_the_prefix(self):
        with tempfile.TemporaryDirectory() as t:
            with self.assertRaisesRegex(lane_l2.L2Error, "not full IDs of prefix R9-BBB"):
                lane_l2.load_lanes(write_toml(t, GOOD.replace('"R9-BBB-002"', '"002"')))

    def test_not_a_lanes_file(self):
        with tempfile.TemporaryDirectory() as t:
            with self.assertRaisesRegex(lane_l2.L2Error, "not a pai-lanes/1 file"):
                lane_l2.load_lanes(write_toml(t, 'format = "pai-lanes/2"\n'))
            with self.assertRaisesRegex(lane_l2.L2Error, "not valid UTF-8 TOML"):
                lane_l2.load_lanes(write_toml(t, 'format = \n'))


def entry(*files):
    return {"files": [dict(f) for f in files]}


class ChooseTarget(unittest.TestCase):
    A = {"path": "AGENTS.md", "form": "file"}

    def codes(self, t):
        return [w["code"] for w in t["warnings"]]

    def test_only_agents_md(self):
        t = lane_l2.choose_target("claude", entry(self.A))
        self.assertEqual((t["file"], t["import_agents"], t["embed_l0"]), ("CLAUDE.local.md", True, False))
        self.assertEqual(t["warnings"], [])

    def test_claude_md_imports_agents(self):
        t = lane_l2.choose_target("claude", entry(self.A, {"path": "CLAUDE.md", "form": "import", "imports": ["AGENTS.md"]}))
        self.assertFalse(t["import_agents"])
        self.assertEqual(t["warnings"], [])

    def test_plain_claude_md_differs_from_codex(self):
        t = lane_l2.choose_target("claude", entry(self.A, {"path": "CLAUDE.md", "form": "file", "imports": []}))
        self.assertFalse(t["import_agents"])
        self.assertIn("claude-codex-differ", self.codes(t))

    def test_dot_claude_md_turns_the_fallback_off(self):
        t = lane_l2.choose_target("claude", entry(self.A, {"path": ".claude/CLAUDE.md", "form": "file", "imports": []}))
        self.assertFalse(t["import_agents"])
        self.assertIn("claude-codex-differ", self.codes(t))

    def test_symlink_claude_md(self):
        t = lane_l2.choose_target("claude", entry(self.A, {"path": "CLAUDE.md", "form": "symlink", "target": "AGENTS.md"}))
        self.assertFalse(t["import_agents"])
        self.assertEqual(self.codes(t), ["symlink-entry"])

    def test_symlink_as_text_claude_md_imports_agents(self):
        t = lane_l2.choose_target("claude", entry(self.A, {"path": "CLAUDE.md", "form": "symlink-as-text"}))
        self.assertTrue(t["import_agents"])
        self.assertEqual([(w["level"], w["code"]) for w in t["warnings"]], [("red", "symlink-as-text")])

    def test_nothing(self):
        t = lane_l2.choose_target("claude", entry())
        self.assertFalse(t["import_agents"])
        self.assertEqual(self.codes(t), ["no-l0"])
        c = lane_l2.choose_target("codex", entry())
        self.assertFalse(c["embed_l0"])
        self.assertEqual(self.codes(c), ["no-l0", "codex-unverified"])

    def test_codex_embeds_and_is_marked_unverified(self):
        c = lane_l2.choose_target("codex", entry(self.A, {"path": "CLAUDE.md", "form": "file"}))
        self.assertEqual((c["file"], c["embed_l0"], c["import_agents"]), ("AGENTS.override.md", True, False))
        self.assertIn("not a real run", c["why"])
        self.assertIn("codex-unverified", self.codes(c))

    def test_unknown_agent(self):
        with self.assertRaises(lane_l2.L2Error):
            lane_l2.choose_target("gemini", entry())


needs_git = unittest.skipUnless(shutil.which("git"), "git is not installed")


@needs_git
class PlanAndWrite(unittest.TestCase):
    def setUp(self):
        self._t = tempfile.TemporaryDirectory()
        self.t = self._t.name

    def tearDown(self):
        self._t.cleanup()

    def test_claude_text_shape(self):
        _, wt = repo_with({"AGENTS.md": "# r\n- one\n"}, self.t)
        p = lane_l2.plan_l2(rr(wt, self.t), "a")
        lines = p["text"].split("\n")
        self.assertEqual(lines[0], "@AGENTS.md")
        self.assertRegex(p["text"], r"<!-- pai:managed:begin pai-lane-l2/1 round=R9-T lane=a l0=[0-9a-f]{12} def=[0-9a-f]{12} ")
        for want in ("## This worktree (pai): lane a, round R9-T", "this is lane `a`", "- Goal: the goal", "R9-AAA-001..R9-AAA-003",
                     "Change only files under: `src/`. ", "Append your own lines only", "`python3 -B -m unittest` (unit)",
                     "proposals/AGENTS-<topic>.patch", "You decide implementation", "Design is reserved for the owner",
                     "- unattended: by recommendation", "<!-- pai:managed:end -->", "Branch `lane/a`, base `8a6990a12248`"):
            self.assertIn(want, p["text"])
        self.assertNotIn("- one", p["text"])  # L0 is imported, never copied rule by rule (B2 §4)
        self.assertNotIn("{{", p["text"])
        self.assertEqual(p["l0"]["path"], "AGENTS.md")
        self.assertFalse(p["tracked"])
        self.assertTrue(p["exclude_needed"])
        self.assertTrue(p["diff"][0].startswith("--- a/CLAUDE.local.md"))
        self.assertEqual(p["problems"], [])

    def test_text_passes_its_contract(self):
        sys.path.insert(0, os.path.dirname(os.path.dirname(HERE)))
        from pai import prompteval
        _, wt = repo_with({"AGENTS.md": "# r\n"}, self.t)
        text = lane_l2.plan_l2(rr(wt, self.t), "a")["text"]
        res = prompteval.run_checks(text, prompteval.load_contract("lane-l2"))
        self.assertEqual([c["id"] for c in res if not c["ok"]], [])

    def test_same_inputs_same_bytes(self):
        _, wt = repo_with({"AGENTS.md": "# r\n"}, self.t)
        self.assertEqual(lane_l2.plan_l2(rr(wt, self.t), "a")["sha256"], lane_l2.plan_l2(rr(wt, self.t), "a")["sha256"])

    def test_no_import_when_claude_md_imports(self):
        _, wt = repo_with({"AGENTS.md": "# r\n", "CLAUDE.md": "@AGENTS.md\n"}, self.t)
        p = lane_l2.plan_l2(rr(wt, self.t), "a")
        self.assertFalse(p["text"].startswith("@AGENTS.md"))
        self.assertEqual(p["problems"], [])

    def test_codex_embeds_l0_verbatim_and_counts_bytes(self):
        l0 = "# rules\n- keep\n- also ünïcode\n"
        _, wt = repo_with({"AGENTS.md": l0}, self.t)
        p = lane_l2.plan_l2(rr(wt, self.t, "codex"), "a")
        self.assertEqual(p["target"]["file"], "AGENTS.override.md")
        self.assertIn("\n" + l0 + "<!-- pai:l0-copy:end -->", p["text"])
        self.assertLess(p["text"].index("pai:l0-copy:end"), p["text"].index("pai:managed:begin"))
        self.assertEqual(p["budget"]["codex_bytes"], len(p["text"].encode("utf-8")))
        self.assertFalse(p["budget"]["over"])
        self.assertEqual([x["code"] for x in p["problems"]], ["codex-unverified"])

    def test_codex_over_budget_is_refused(self):
        _, wt = repo_with({"AGENTS.md": "# r\n" + ("- rule %s\n" % ("x" * 70)) * 450}, self.t)
        p = lane_l2.plan_l2(rr(wt, self.t, "codex"), "a")
        self.assertTrue(p["budget"]["over"])
        self.assertIn("budget", [x["code"] for x in p["problems"] if x["level"] == "error"])
        with self.assertRaisesRegex(lane_l2.L2Error, "budget"):
            lane_l2.write_l2(p)
        self.assertFalse(os.path.exists(os.path.join(wt, "AGENTS.override.md")))

    def test_contracts_from_the_split_plan(self):
        _, wt = repo_with({"AGENTS.md": "# r\n"}, self.t)
        split = {"dests": [{"file": "docs/contracts/src.md", "layer": "contract", "paths": ["src/core/"]},
                           {"file": "docs/contracts/other.md", "layer": "contract", "paths": ["web/"]},
                           {"file": "AGENTS.md", "layer": "constitution"}]}
        p = lane_l2.plan_l2(rr(wt, self.t), "a", repo_split=split)
        self.assertEqual(p["contracts"], ["docs/contracts/src.md"])
        self.assertIn("`docs/contracts/src.md`", p["text"])
        p2 = lane_l2.plan_l2(rr(wt, self.t, contracts=["docs/contracts/x.md"]), "a", repo_split=split)
        self.assertEqual(p2["contracts"], ["docs/contracts/x.md"])

    def test_write_keeps_worktree_clean_and_records_the_source(self):
        repo, wt = repo_with({"AGENTS.md": "# r\n"}, self.t)
        res = lane_l2.write_l2(lane_l2.plan_l2(rr(wt, self.t), "a"))
        self.assertTrue(res["written"] and res["exclude_added"])
        self.assertEqual(git(wt, "status", "--porcelain"), "")
        self.assertEqual(git(repo, "status", "--porcelain"), "")
        work = os.path.join(self.t, "work")
        with open(os.path.join(wt, "CLAUDE.local.md"), "rb") as a, open(os.path.join(work, "L2.md"), "rb") as b:
            self.assertEqual(a.read(), b.read())
        rec = read_json(os.path.join(work, "L2.json"))
        self.assertEqual((rec["format"], rec["version"], rec["lane"], rec["target"]), ("pai-lane-l2", 1, "a", "CLAUDE.local.md"))
        self.assertEqual(rec["exclude_line"], "/CLAUDE.local.md")
        self.assertEqual(rec["template"]["name"], "lane-l2")
        self.assertEqual(rec["sha256"], res["record"]["sha256"])
        self.assertEqual(set(res["record"]), {"target", "sha256", "l0_sha256", "def_sha256", "generated"})
        git(wt, "add", "-A")  # an excluded file is never staged
        self.assertEqual(git(wt, "diff", "--cached", "--name-only"), "")

    def test_exclude_added_once_and_rerun_changes_nothing(self):
        repo, wt = repo_with({"AGENTS.md": "# r\n"}, self.t)
        lane_l2.write_l2(lane_l2.plan_l2(rr(wt, self.t), "a"))
        rec1 = read_text(os.path.join(self.t, "work", "L2.json"))
        res = lane_l2.write_l2(lane_l2.plan_l2(rr(wt, self.t), "a"))
        self.assertEqual((res["written"], res["exclude_added"]), (False, False))
        self.assertEqual(read_text(os.path.join(self.t, "work", "L2.json")), rec1)
        exclude = read_text(os.path.join(repo, ".git", "info", "exclude"))
        self.assertEqual(exclude.count("/CLAUDE.local.md"), 1)

    def test_codex_write_keeps_clean(self):
        _, wt = repo_with({"AGENTS.md": "# r\n- keep\n"}, self.t)
        res = lane_l2.write_l2(lane_l2.plan_l2(rr(wt, self.t, "codex"), "a"))
        self.assertTrue(res["written"])
        self.assertEqual(git(wt, "status", "--porcelain"), "")
        self.assertIn("Codex", read_json(os.path.join(self.t, "work", "L2.json"))["evidence"])

    def test_tracked_target_is_refused(self):
        _, wt = repo_with({"AGENTS.md": "# r\n", "CLAUDE.local.md": "<!-- pai:managed:begin pai-agents/1 x -->\n"}, self.t)
        p = lane_l2.plan_l2(rr(wt, self.t), "a")
        self.assertTrue(p["tracked"])
        with self.assertRaisesRegex(lane_l2.L2Error, "tracked"):
            lane_l2.write_l2(p)
        self.assertEqual(git(wt, "status", "--porcelain"), "")

    def test_someone_elses_local_file_is_not_replaced(self):
        _, wt = repo_with({"AGENTS.md": "# r\n"}, self.t)
        with open(os.path.join(wt, "CLAUDE.local.md"), "w") as f:
            f.write("my own notes\n")
        p = lane_l2.plan_l2(rr(wt, self.t), "a")
        self.assertIn("unmanaged", [x["code"] for x in p["problems"]])
        with self.assertRaises(lane_l2.L2Error):
            lane_l2.write_l2(p)
        self.assertEqual(read_text(os.path.join(wt, "CLAUDE.local.md")), "my own notes\n")

    def test_an_old_pai_section_is_replaced_and_kept_in_work(self):
        _, wt = repo_with({"AGENTS.md": "# r\n"}, self.t)
        old = "<!-- pai:managed:begin pai-agents/1 (generated by `pai worktree init`) -->\n## This worktree (pai)\n" \
              "<!-- pai:managed:end -->\n"
        with open(os.path.join(wt, "CLAUDE.local.md"), "w") as f:
            f.write(old)
        res = lane_l2.write_l2(lane_l2.plan_l2(rr(wt, self.t), "a"))
        self.assertTrue(res["written"])
        self.assertEqual(read_text(res["backup"]), old)

    def test_hand_edit_is_reported_then_replaced_with_a_copy(self):
        _, wt = repo_with({"AGENTS.md": "# r\n"}, self.t)
        lane_l2.write_l2(lane_l2.plan_l2(rr(wt, self.t), "a"))
        with open(os.path.join(wt, "CLAUDE.local.md"), "a") as f:
            f.write("- my extra rule\n")
        p = lane_l2.plan_l2(rr(wt, self.t), "a")
        self.assertEqual([x["code"] for x in p["problems"]], ["edited-by-hand"])
        res = lane_l2.write_l2(p)
        self.assertIn("- my extra rule", read_text(res["backup"]))
        self.assertNotIn("- my extra rule", read_text(os.path.join(wt, "CLAUDE.local.md")))

    def test_changed_since_plan_is_refused(self):
        _, wt = repo_with({"AGENTS.md": "# r\n"}, self.t)
        p = lane_l2.plan_l2(rr(wt, self.t), "a")
        with open(os.path.join(wt, "CLAUDE.local.md"), "w") as f:
            f.write("raced\n")
        with self.assertRaisesRegex(lane_l2.L2Error, "changed since the plan"):
            lane_l2.write_l2(p)
        self.assertEqual(read_text(os.path.join(wt, "CLAUDE.local.md")), "raced\n")

    def test_symlinked_target_is_refused(self):
        _, wt = repo_with({"AGENTS.md": "# r\n"}, self.t)
        os.symlink("AGENTS.md", os.path.join(wt, "CLAUDE.local.md"))
        p = lane_l2.plan_l2(rr(wt, self.t), "a")
        self.assertIn("symlink-target", [x["code"] for x in p["problems"]])
        with self.assertRaises(lane_l2.L2Error):
            lane_l2.write_l2(p)

    def test_unignored_by_gitignore_rolls_back(self):
        repo, wt = repo_with({"AGENTS.md": "# r\n", ".gitignore": "!/CLAUDE.local.md\n"}, self.t)
        exclude = os.path.join(repo, ".git", "info", "exclude")
        before = read_text(exclude) if os.path.exists(exclude) else None
        p = lane_l2.plan_l2(rr(wt, self.t), "a")
        with self.assertRaisesRegex(lane_l2.L2Error, "Rolled back"):
            lane_l2.write_l2(p)
        self.assertFalse(os.path.exists(os.path.join(wt, "CLAUDE.local.md")))
        self.assertEqual(read_text(exclude) if os.path.exists(exclude) else None, before)
        self.assertFalse(os.path.exists(os.path.join(self.t, "work", "L2.json")))
        self.assertEqual(git(wt, "status", "--porcelain"), "")

    def test_restore_after_worktree_removal(self):
        repo, wt = repo_with({"AGENTS.md": "# r\n"}, self.t)
        lane_l2.write_l2(lane_l2.plan_l2(rr(wt, self.t), "a"))
        git(repo, "worktree", "remove", wt)  # A2 G9: the L2 file goes with it
        git(repo, "worktree", "add", "-q", wt, "lane/a")
        res = lane_l2.write_l2(lane_l2.plan_l2(rr(wt, self.t), "a"))
        self.assertTrue(res["written"])
        self.assertFalse(res["exclude_added"])  # the shared exclude survived
        with open(os.path.join(wt, "CLAUDE.local.md"), "rb") as a, open(os.path.join(self.t, "work", "L2.md"), "rb") as b:
            self.assertEqual(a.read(), b.read())

    def test_symlinked_claude_md_in_a_real_repo(self):
        _, wt = repo_with({"AGENTS.md": "# r\n", "CLAUDE.md": "->AGENTS.md"}, self.t)
        p = lane_l2.plan_l2(rr(wt, self.t), "a")
        self.assertFalse(p["text"].startswith("@AGENTS.md"))
        self.assertEqual([(x["level"], x["code"]) for x in p["problems"]], [("warn", "symlink-entry")])

    def test_dangling_claude_md_link_imports_agents(self):
        _, wt = repo_with({"AGENTS.md": "# r\n", "CLAUDE.md": "->gone.md"}, self.t)
        p = lane_l2.plan_l2(rr(wt, self.t), "a")
        self.assertTrue(p["text"].startswith("@AGENTS.md\n"))

    def test_symlink_checked_out_as_text_imports_agents(self):
        repo, _ = repo_with({"AGENTS.md": "# r\n", "CLAUDE.md": "->AGENTS.md"}, self.t)
        wt2 = os.path.join(self.t, "wt-text")
        git(repo, "-c", "core.symlinks=false", "worktree", "add", "-q", "-b", "lane/b", wt2)
        self.assertFalse(os.path.islink(os.path.join(wt2, "CLAUDE.md")))
        r = rr(wt2, self.t)
        p = lane_l2.plan_l2(r, "a")
        self.assertTrue(p["text"].startswith("@AGENTS.md\n"))
        self.assertIn(("warn", "symlink-as-text", "red"), [(x["level"], x["code"], x["color"]) for x in p["problems"]])
        self.assertEqual(p["l0"]["path"], "AGENTS.md")
        self.assertTrue(lane_l2.write_l2(p)["written"])  # red, but not refused (B2 §6)
        self.assertEqual(git(wt2, "status", "--porcelain", "--", "CLAUDE.local.md"), "")  # (CLAUDE.md shows as T here)

    def test_unknown_lane_and_missing_worktree(self):
        _, wt = repo_with({"AGENTS.md": "# r\n"}, self.t)
        with self.assertRaisesRegex(lane_l2.L2Error, "no lane 'zz'"):
            lane_l2.plan_l2(rr(wt, self.t), "zz")
        shutil.rmtree(wt)
        with self.assertRaisesRegex(lane_l2.L2Error, "does not exist"):
            lane_l2.plan_l2(rr(wt, self.t), "a")


if __name__ == "__main__":
    unittest.main()
