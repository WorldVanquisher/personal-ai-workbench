"""NIGHT-20261130, cold start A12: `pai round new` renders each defined lane's worker prompt and creates its queue
(PFX-001 P1, PFX-003 P3), `pai round prompt render` does it in one step and refuses unfilled placeholders and one rule
stated two ways (PFX-002 P2). Disposable repositories only; no agent, no network, no JEV."""
import json
import os
import sys
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from test_round_l2 import L2Fixture, LANES, read_text  # noqa: E402
from test_round_new import needs_git, rnd  # noqa: E402
import lane_l2  # noqa: E402
import round_collect  # noqa: E402
import round_status  # noqa: E402
from pai import promptlib, workqueue  # noqa: E402

try:
    import round_prompt  # noqa: E402
except ImportError:  # pragma: no cover  (the tree before PFX-002)
    round_prompt = None


@needs_git
class Prompt(L2Fixture):
    def setUp(self):
        super().setUp()
        self.state = os.path.join(self.vault, "Agent Inbox", "R9-TEST")
        os.makedirs(self.state)
        self.put("INTAKE.md", "# intake\n- R9-ALP-001  write the generator\n| R9-ALP-002 | check the numbers |\n")
        self.path = self.lanes_file(where=os.path.join(self.state, "LANES.toml"))

    def put(self, rel, text):
        p = os.path.join(self.state, rel)
        os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p, "w", encoding="utf-8") as f:
            f.write(text)
        return p

    def lanes(self, old, new):
        text = LANES % "R9-TEST"
        self.assertIn(old, text)
        self.put("LANES.toml", text.replace(old, new, 1))

    def render(self, *argv):
        return self.run_round("prompt", "render", *argv, "--round-file", os.path.join(self.state, "ROUND.json"))

    # -- PFX-001
    def test_round_new_renders_each_lanes_prompt_without_a_note(self):
        code, out, err = self.new()
        self.assertEqual(code, 0, out + err)
        r = self.round_json()
        self.assertIsNone(r["prompt"])
        for ln in r["lanes"]:
            self.assertTrue(ln["prompt_file"], ln["name"])
            self.assertEqual(rnd.sha256_file(ln["prompt_file"]), ln["prompt_sha256"])
            self.assertEqual(os.stat(ln["prompt_file"]).st_mode & 0o777, 0o600)
        a = read_text(r["lanes"][0]["prompt_file"])
        for want in ("线名 alpha", "基线：%s" % self.base, r["lanes"][0]["worktree"], r["lanes"][0]["work_dir"],
                     "alpha's goal", "R9-ALP-005", "R9-ALP-001  write the generator", "R9-ALP-002  check the numbers",
                     "src/alpha/", "python3 -B -m unittest", "Unattended: by recommendation.", "cp-final",
                     "pai handoff seal widget", "\\" if False else "{{NAME}}"):
            self.assertIn(want, a)
        self.assertNotIn("beta's goal", a)
        self.assertNotRegex(a.replace("{{NAME}}", ""), r"\{\{[A-Z_]+\}\}")
        self.assertNotIn("pai-prompts/", a)
        self.assertIn("alpha: %s" % r["lanes"][0]["prompt_file"], out)

    # -- PWR-006 (B3, B4): one lane with few items gets a note that the round could be skipped
    NOTE = "you can skip the round"

    def test_one_small_lane_gets_the_note_in_preview_and_write_and_is_not_blocked(self):
        for write in (False, True):
            code, out, err = self.new("--lane", "alpha", write=write)
            self.assertEqual(code, 0, out + err)
            self.assertIn(self.NOTE, out)
            self.assertIn("1 lane, 5 item(s)", out)
        self.assertTrue(os.path.isfile(os.path.join(self.state, "ROUND.json")))

    def test_two_lanes_get_no_note(self):
        code, out, err = self.new(write=False)
        self.assertEqual(code, 0, out + err)
        self.assertNotIn(self.NOTE, out)

    def test_one_lane_with_more_items_gets_no_note(self):
        self.lanes('items = "R9-ALP-001..R9-ALP-005"', 'items = "R9-ALP-001..R9-ALP-006"')
        code, out, err = self.new("--lane", "alpha", write=False)
        self.assertEqual(code, 0, out + err)
        self.assertNotIn(self.NOTE, out)

    def test_one_lane_without_a_definition_gets_no_note(self):  # how big it is is unknown
        code, out, err = self.new("--lane", "solo", write=False)
        self.assertNotIn(self.NOTE, out)

    def test_the_preview_writes_nothing(self):
        code, out, err = self.new(write=False)
        self.assertEqual(code, 0, out + err)
        self.assertIn("sha256", out)
        self.assertFalse(os.path.exists(os.path.join(self.state, "ROUND.json")))
        self.assertFalse(os.path.exists(os.path.join(self.tmp, "work")))

    def test_the_projects_installed_worker_base_wins(self):
        dest = os.path.join(self.vault, "PAI", "prompts")
        promptlib.install(promptlib.PACKAGED, dest, write=True, out=lambda s: None)
        with open(os.path.join(dest, "worker-base.md"), "a", encoding="utf-8") as f:
            f.write("\nthe project's own rule for workers of {{PROJECT}}\n")
        self.assertEqual(self.new()[0], 0)
        self.assertIn("own rule for workers of widget", read_text(self.round_json()["lanes"][0]["prompt_file"]))

    # -- PFX-002
    def test_render_one_step_picks_up_the_lane_text_and_records_the_new_sha(self):
        self.assertEqual(self.new()[0], 0)
        before = self.round_json()["lanes"][0]
        self.put("_prompt/alpha.md", "Start with {{WORK_DIR}}; keep `${{ matrix.os }}`, {{ spaced }}, {{lower}} and "
                                     "\\{{LANE}} as written.\n")
        code, out, err = self.render("alpha")  # preview
        self.assertEqual(code, 0, out + err)
        self.assertIn("CHANGED", out)
        self.assertEqual(self.round_json()["lanes"][0]["prompt_sha256"], before["prompt_sha256"])
        self.assertNotIn("matrix.os", read_text(before["prompt_file"]))
        code, out, err = self.render("alpha", "--write")
        self.assertEqual(code, 0, out + err)
        ln = self.round_json()["lanes"][0]
        text = read_text(ln["prompt_file"])
        self.assertIn("Start with %s; keep `${{ matrix.os }}`, {{ spaced }}, {{lower}} and {{LANE}} as written."
                      % ln["work_dir"], text)
        self.assertEqual(ln["prompt_sha256"], rnd.sha256_file(ln["prompt_file"]))
        code, out, err = self.render("alpha", "--print")
        self.assertEqual((code, out), (0, text))

    def test_render_refuses_an_unfilled_placeholder(self):
        self.assertEqual(self.new()[0], 0)
        before = read_text(self.round_json()["lanes"][0]["prompt_file"])
        self.put("_prompt/alpha.md", "use {{API_URL}}\n")
        code, out, err = self.render("alpha", "--write")
        self.assertEqual(code, 1, out + err)
        self.assertIn("unfilled placeholder {{API_URL}}", out)
        self.assertEqual(read_text(self.round_json()["lanes"][0]["prompt_file"]), before)

    def test_one_rule_with_two_values_is_refused_in_new_and_in_render(self):
        self.lanes('overrides = ["Unattended: by recommendation."]', 'overrides = ["Never run git or gh."]')
        code, out, err = self.new()
        self.assertEqual(code, 1, out + err)
        self.assertIn("git commands has 2 values", out)
        self.assertFalse(os.path.exists(os.path.join(self.state, "ROUND.json")))
        code, out, err = self.new("--allow-conflicts")
        self.assertEqual(code, 0, out + err)
        code, out, err = self.render("alpha", "--write")
        self.assertEqual(code, 1, out + err)
        self.assertIn("git commands has 2 values", out)

    def test_git_none_states_the_stricter_rule_once(self):
        self.lanes('overrides = ["Unattended: by recommendation."]',
                   'overrides = ["Never run git or gh."]\ngit = "none"')
        code, out, err = self.new()
        self.assertEqual(code, 0, out + err)
        text = read_text(self.round_json()["lanes"][0]["prompt_file"])
        self.assertIn("任何 git、gh 命令都不运行", text)
        self.assertNotIn(round_prompt.GIT_BASE_RULE, text)

    def test_a_second_base_or_a_second_worktree_is_a_conflict(self):
        self.assertEqual(self.new()[0], 0)
        self.put("_prompt/alpha.md", "基线：1234567abcdef\nworktree：/somewhere/else\n- rule paid-calls: none\n"
                                     "- rule paid-calls: up to 1 USD\n")
        code, out, err = self.render("alpha")
        self.assertEqual(code, 1, out + err)
        for key in ("base commit has 2 values", "worktree has 2 values", "rule paid-calls has 2 values"):
            self.assertIn(key, out)

    def test_the_generated_prompt_and_l2_agree(self):
        self.assertEqual(self.new()[0], 0)
        r = self.round_json()
        for ln in r["lanes"]:
            self.assertEqual(round_prompt.render_lane(r, ln)["conflicts"], [], ln["name"])
        l2 = read_text(os.path.join(r["lanes"][0]["worktree"], "CLAUDE.local.md"))
        self.assertNotIn("ask the owner", l2)

    def test_render_works_for_a_round_opened_with_a_note(self):
        self.assertEqual(self.new("--prompt", self.prompt, "--no-l2")[0], 0)
        before = self.round_json()["lanes"][0]
        code, out, err = self.render("alpha", "--write")
        self.assertEqual(code, 0, out + err)
        self.assertEqual(self.round_json()["lanes"][0]["prompt_sha256"], before["prompt_sha256"])

    def test_a_lane_without_a_definition_says_how(self):
        os.remove(self.path)
        code, out, err = self.new("--lane", "solo")
        self.assertEqual(code, 0, out + err)
        self.assertIn("prompt      solo: none", out)
        code, out, err = self.render("solo")
        self.assertEqual(code, 2)
        self.assertIn("LANES.toml", err)

    # -- PFX-003
    def test_the_queue_is_created_registered_and_read_by_status_and_collect(self):
        self.lanes('items = "R9-ALP-001..R9-ALP-005"', 'items = "R9-ALP-001..R9-ALP-023"')
        code, out, err = self.new()
        self.assertEqual(code, 0, out + err)
        r = self.round_json()
        ln = r["lanes"][0]
        self.assertEqual(ln["queue"], os.path.join(ln["work_dir"], "queue"))
        doc = workqueue.load(ln["queue"])
        self.assertEqual(len(doc["items"]), 23)
        self.assertEqual(doc["checkpoints"], ["R9-ALP-010", "R9-ALP-020", "R9-ALP-023"])
        self.assertEqual(doc["items"][0]["title"], "write the generator")
        self.assertEqual(round_status.queue_totals(ln["work_dir"], ln["queue"])["todo"], 23)
        label, _ = round_collect.check_items("| ID | state |\n|---|---|\n", ln["work_dir"], ln["queue"])
        self.assertNotEqual(label, "no queue")
        l2 = read_text(os.path.join(ln["worktree"], "CLAUDE.local.md"))
        self.assertIn("`%s`" % ln["queue"], l2)
        self.assertNotIn("queue.json", l2)

    def test_a_rerun_keeps_the_queue_and_its_log(self):
        self.assertEqual(self.new()[0], 0)
        ln = self.round_json()["lanes"][0]
        workqueue.append(ln["queue"], {"event": "state", "id": "R9-ALP-001", "state": "doing", "at": workqueue.now()})
        before = read_text(ln["queue"]), read_text(ln["queue"] + ".log")
        code, out, err = self.new()
        self.assertEqual(code, 0, out + err)
        self.assertEqual((read_text(ln["queue"]), read_text(ln["queue"] + ".log")), before)
        self.assertIn("left alone", out)


class Wording(unittest.TestCase):
    """The conflict check must not read a narrower rule as its opposite."""

    BASE = "- 不 commit、不 push。只读的 git 命令和测试里用到的 git 可以用。\n总决策权在 owner 手里：不向 owner 提问。\n"

    def test_rules_that_agree_with_the_base_are_not_conflicts(self):
        for extra in ("不要运行 git push。", "不运行 git commit。", "Never run git push or git reset.", "Do not use git stash.",
                      "遇到问题不得问 owner。", "不能向 owner 提问。", "Don't ask the owner.", "Never ask the owner."):
            self.assertEqual(round_prompt.conflicts([("prompt", self.BASE + extra)]), [], extra)

    def test_a_blanket_ban_and_a_question_to_the_owner_are(self):
        for extra, key in (("Never run git or gh.", "git commands"), ("任何 git、gh 命令都不运行。", "git commands"),
                           ("Run no git commands.", "git commands"), ("先向 owner 提问。", "asking the owner"),
                           ("可以 commit 你的改动。", "commit")):
            found = round_prompt.conflicts([("prompt", self.BASE + extra)])
            self.assertTrue(found and found[0].startswith(key), (extra, found))


class Manual(unittest.TestCase):
    """PFX-004 (P4): the installed manual does not wait for a round to be named."""

    def test_the_manual_init_installs_has_no_placeholder_for_a_round(self):
        from pai import initcfg
        text = initcfg.coordinator_text("demo", "/abs/vault")
        self.assertNotIn("no round yet", text)
        self.assertNotIn("{{", text.split("<!-- Maintainers")[0].replace("\\{{", ""))
        self.assertIn("/abs/vault/Agent Inbox/<ROUND>/", text)
        self.assertIn("`<ROUND>` 是当前轮次的 ID", text)


if __name__ == "__main__":
    unittest.main()
