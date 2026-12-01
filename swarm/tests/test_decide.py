"""pai decide: list a decision sheet, answer one decision only for the exact text that was read."""
import contextlib
import io
import os
import shutil
import sys
import tempfile
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
import decide  # noqa: E402

SHEET = """# 决策单

- [ ] **D1 定位**：PAI 是润滑层。
  - 推荐：同意。
- [x] **D2 状态存储**：vault 是唯一的状态存储。
  - 推荐：同意。
- [ ] **D4 本轮范围**：用精简版替换 60 条的 R6。
  - 选项：A 精简版；B 60 条
  - 推荐：A，因为额度有限。
  - 默认：需要明确勾选
  - 阻塞：R6-RND-001

正文里的 - [ ] 不算，因为没有加粗的编号。
"""


def slurp(path):
    with open(path, encoding="utf-8") as f:
        return f.read()


class Decide(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.path = os.path.join(self.tmp, "DECISIONS.md")
        with open(self.path, "w", encoding="utf-8") as f:
            f.write(SHEET)

    def items(self):
        return {d["id"]: d for d in decide.parse(slurp(self.path))}

    def test_parse(self):
        d = self.items()
        self.assertEqual(list(d), ["D1", "D2", "D4"])
        self.assertTrue(d["D2"]["answered"])
        self.assertEqual(d["D4"]["fields"]["recommendation"], "A，因为额度有限。")
        self.assertEqual(d["D4"]["fields"]["blocks"], "R6-RND-001")
        self.assertEqual(d["D4"]["title"], "本轮范围")
        self.assertEqual([x["id"] for x in decide.open_items(self.path)], ["D1", "D4"])

    def test_answer_with_the_listed_sha(self):
        sha = self.items()["D4"]["sha"][:12]
        decide.answer(self.path, "D4", sha, "A", write=True, at="2026-11-22T00:00:00Z")
        text = slurp(self.path)
        self.assertIn("- [x] **D4 本轮范围**", text)
        self.assertIn("  - 回答：A（by pai decide, 2026-11-22T00:00:00Z, by owner）\n\n正文", text)
        self.assertTrue(self.items()["D4"]["answered"])
        self.assertEqual(self.items()["D4"]["fields"]["answer"], "A（by pai decide, 2026-11-22T00:00:00Z, by owner）")
        self.assertIn("- [ ] **D1", text)  # nothing else changed

    def test_a_changed_decision_is_not_approved(self):
        sha = self.items()["D4"]["sha"][:12]
        with open(self.path, "w", encoding="utf-8") as f:
            f.write(SHEET.replace("推荐：A，因为额度有限。", "推荐：B。"))
        with self.assertRaises(decide.DecideError) as e:
            decide.answer(self.path, "D4", sha, "A", write=True)
        self.assertTrue(str(e.exception).startswith("MISMATCH"))
        self.assertNotIn("回答", slurp(self.path))

    def test_preview_writes_nothing_and_answered_is_refused(self):
        d = self.items()
        decide.answer(self.path, "D1", d["D1"]["sha"][:12], "同意")
        self.assertEqual(slurp(self.path), SHEET)
        with self.assertRaises(decide.DecideError) as e:
            decide.answer(self.path, "D2", d["D2"]["sha"][:12], "同意")
        self.assertTrue(str(e.exception).startswith("REFUSED"))

    def test_bad_input(self):
        sha = self.items()["D1"]["sha"][:12]
        for did, s, choice in (("D9", sha, "x"), ("D1", "zz", "x"), ("D1", sha, ""), ("D1", sha, "a\nb")):
            with self.subTest(did=did, s=s, choice=choice), self.assertRaises(decide.DecideError):
                decide.answer(self.path, did, s, choice)

    def test_cli(self):
        env = mock.patch.dict(os.environ, {}, clear=False)
        env.start()
        self.addCleanup(env.stop)
        for k in decide.AGENT_ENV:
            os.environ.pop(k, None)
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            self.assertEqual(decide.main(["list", self.path, "--open"]), 0)
        self.assertIn("D4", out.getvalue())
        self.assertNotIn("D2", out.getvalue())
        sha = self.items()["D1"]["sha"][:12]
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(decide.main(["answer", self.path, "D1", "--sha", "0" * 12, "--choice", "x", "--write"]), 1)
            self.assertEqual(decide.main(["answer", self.path, "D1", "--sha", sha, "--choice", "同意", "--write"]), 0)
        self.assertTrue(self.items()["D1"]["answered"])


class AnsweredBy(unittest.TestCase):
    """F14: the record says who answered; an agent session may only answer as the mastermind, with the owner's words."""

    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.dir, True)
        self.path = os.path.join(self.dir, "s.md")
        with open(self.path, "w", encoding="utf-8") as f:
            f.write(SHEET)
        self.env = mock.patch.dict(os.environ, {}, clear=False)
        self.env.start()
        self.addCleanup(self.env.stop)
        for k in decide.AGENT_ENV:
            os.environ.pop(k, None)

    def sha(self, did):
        return [d for d in decide.parse(slurp(self.path)) if d["id"] == did][0]["sha"][:12]

    def run_cli(self, *extra, did="D1"):
        err = io.StringIO()
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(err):
            rc = decide.main(["answer", self.path, did, "--sha", self.sha(did), "--choice", "同意", "--write", *extra])
        return rc, err.getvalue()

    def test_plain_terminal_is_owner(self):
        self.assertEqual(self.run_cli()[0], 0)
        self.assertIn("by owner）", slurp(self.path))

    def test_agent_session_without_by_is_refused_and_nothing_written(self):
        for k in ("CLAUDECODE", "CLAUDE_CODE_ENTRYPOINT", "CODEX_SANDBOX"):
            with mock.patch.dict(os.environ, {k: "1"}):
                before = slurp(self.path)
                rc, err = self.run_cli()
                self.assertEqual(rc, 1, k)
                self.assertIn("agent session", err)
                rc, err = self.run_cli("--by", "owner")
                self.assertEqual(rc, 1, k)
                self.assertEqual(slurp(self.path), before)

    def test_agent_session_mastermind_needs_the_quote(self):
        with mock.patch.dict(os.environ, {"CLAUDECODE": "1"}):
            rc, err = self.run_cli("--by", "mastermind")
            self.assertEqual(rc, 2)
            self.assertIn("--quote", err)
            self.assertFalse([d for d in decide.parse(slurp(self.path)) if d["id"] == "D1"][0]["answered"])
            rc, _ = self.run_cli("--by", "mastermind", "--quote", "按推荐做，D1 同意")
        self.assertEqual(rc, 0)
        line = [d for d in decide.parse(slurp(self.path)) if d["id"] == "D1"][0]["fields"]["answer"]
        self.assertIn("by mastermind", line)
        self.assertIn("owner said: “按推荐做，D1 同意”", line)

    def test_quote_with_owner_and_multiline_quote_are_refused(self):
        self.assertEqual(self.run_cli("--by", "owner", "--quote", "x")[0], 2)
        self.assertEqual(self.run_cli("--by", "mastermind", "--quote", "a\nb")[0], 2)

    def test_web_is_recorded_as_via_web_and_note_as_owner(self):
        decide.answer(self.path, "D1", self.sha("D1"), "同意", write=True, via="web")
        self.assertIn("by owner, via web）", slurp(self.path))
        decide._via = "note"
        try:
            decide.answer(self.path, "D4", self.sha("D4"), "A", write=True)
        finally:
            decide._via = None
        self.assertIn("by owner, via note）", slurp(self.path))

    def test_from_note_is_the_owner_even_in_an_agent_session(self):
        import round_vault
        seen = {}

        def fake(path, write=False, log=print):
            seen["via"] = decide._via
            return {}
        with mock.patch.dict(os.environ, {"CLAUDECODE": "1"}), mock.patch.object(round_vault, "answer_from_note", fake):
            self.assertEqual(decide.main(["answer", "--from-note", "x.md"]), 0)
            self.assertEqual(decide.main(["answer", "--from-note", "x.md", "--by", "mastermind"]), 2)
        self.assertEqual(seen["via"], "note")
        self.assertIsNone(decide._via)


OWNER_SHEET = """# 决策单

- [ ] **D2 本轮额度**
  - 问题：是否批准 1 条 lane、1 个 Sonnet medium worker 会话，不做额外付费调用（claude -p 为 0 美元）？
  - 选项：A 批准；B 改额度；C 不开工
  - 推荐：A
  - 默认做法：不做，保持 blocked

- [ ] **D3 浏览器登录表单按代码会被 415 拒绝**
  - 问题：是否派一条代码任务复现并修复？
  - 选项：A 派任务复现并修复；B 只改文档里的登录步骤；C 维持现状
  - 推荐：A

- [ ] **D7 上线方式**
  - 问题：下一步怎么走？
  - 类别：owner
  - 推荐：A
"""
COLD_QUOTE = "这台机器今晚开不了交互窗口（信任框没人答），所以我用无头模式（claude -p，同一个 worktree、同一份 lane prompt）跑的"


class OwnerOnly(unittest.TestCase):
    """NIGHT-20261130 PFX-008 (P8): budget, paid and manual §6 decisions are ticked by the owner, never on a quote;
    a quote that does not fit the question is reported."""

    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.dir, True)
        self.path = os.path.join(self.dir, "s.md")
        with open(self.path, "w", encoding="utf-8") as f:
            f.write(OWNER_SHEET)
        self.env = mock.patch.dict(os.environ, {}, clear=False)
        self.env.start()
        self.addCleanup(self.env.stop)
        for k in decide.AGENT_ENV:
            os.environ.pop(k, None)

    def item(self, did):
        return [d for d in decide.parse(slurp(self.path)) if d["id"] == did][0]

    def cli(self, did, *extra, tty=None, typed="", choice="A"):
        out, err = io.StringIO(), io.StringIO()
        stdin = io.StringIO(typed + "\n")
        stdin.isatty = lambda: bool(tty)
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err), mock.patch.object(sys, "stdin", stdin):
            rc = decide.main(["answer", self.path, did, "--sha", self.item(did)["sha"][:12], "--choice", choice,
                              "--write", *extra])
        return rc, out.getvalue() + err.getvalue()

    def test_what_is_owner_only(self):
        self.assertEqual(decide.owner_only(self.item("D2")), "budget or paid use")
        self.assertIsNone(decide.owner_only(self.item("D3")))  # a login bug is not "log in for me"
        self.assertTrue(decide.owner_only(self.item("D7")))    # 类别：owner
        for title, want in (("是否 push 到 main", True), ("要不要现在合并发布", True), ("删除旧分支", True),
                            ("往 settings 加放行规则", True), ("API budget for the eval", True),
                            ("目录结构用哪种", False), ("RELEASE.md 的步骤顺序", False)):
            d = {"title": title, "text": "", "fields": {}}
            self.assertEqual(bool(decide.owner_only(d)), want, title)

    def test_a_mastermind_cannot_tick_it_even_with_a_quote(self):
        before = slurp(self.path)
        for env in ({}, {"CLAUDECODE": "1"}):
            with mock.patch.dict(os.environ, env):
                rc, out = self.cli("D2", "--by", "mastermind", "--quote", "额度批准，选 A")
                self.assertEqual(rc, 1, out)
                self.assertIn("only the owner", out)
        with self.assertRaisesRegex(decide.DecideError, "REFUSED"):
            decide.answer(self.path, "D2", self.item("D2")["sha"][:12], "A", write=True, by="mastermind", quote="批准额度 A")
        self.assertEqual(slurp(self.path), before)

    def test_no_owner_answer_from_an_agent_session_by_any_route(self):
        with mock.patch.dict(os.environ, {"CLAUDECODE": "1"}):
            for via in (None, "note", "web"):
                with self.assertRaisesRegex(decide.DecideError, "REFUSED"):
                    decide.answer(self.path, "D2", self.item("D2")["sha"][:12], "A", write=True, via=via)

    def test_the_owner_confirms_by_typing_the_id_in_a_terminal(self):
        rc, out = self.cli("D2")  # no terminal
        self.assertEqual(rc, 1, out)
        self.assertIn("terminal", out)
        rc, out = self.cli("D2", tty=True, typed="yes")
        self.assertEqual(rc, 1, out)
        self.assertFalse(self.item("D2")["answered"])
        rc, out = self.cli("D2", tty=True, typed="D2")
        self.assertEqual(rc, 0, out)
        self.assertIn("by owner", self.item("D2")["fields"]["answer"])

    def test_the_list_marks_owner_only_decisions(self):
        text = decide.render_list(decide.parse(slurp(self.path)))
        self.assertIn("owner only: budget or paid use", text)

    def test_an_unrelated_quote_is_reported_and_marked_in_the_record(self):
        rc, out = self.cli("D3", "--by", "mastermind", "--quote", COLD_QUOTE)
        self.assertEqual(rc, 0, out)
        self.assertIn("WARNING", out)
        self.assertIn("引文可能和这条决策对不上", self.item("D3")["fields"]["answer"])

    def test_words_every_round_uses_do_not_make_a_quote_fit(self):
        self.assertFalse(decide.quote_fits(COLD_QUOTE, self.item("D2"), "A"))  # the cold run's real quote for its budget

    def test_a_fitting_quote_is_not_marked(self):
        for quote in ("D3 选 A", "需要我定的按推荐做法先定，记进决策单", "派任务复现登录表单的问题", "选 A"):
            with open(self.path, "w", encoding="utf-8") as f:
                f.write(OWNER_SHEET)
            rc, out = self.cli("D3", "--by", "mastermind", "--quote", quote)
            self.assertEqual(rc, 0, out)
            self.assertNotIn("WARNING", out, quote)

    def test_follow_the_recommendation_does_not_cover_another_choice(self):
        rc, out = self.cli("D3", "--by", "mastermind", "--quote", "按推荐做", choice="C")
        self.assertIn("WARNING", out)


if __name__ == "__main__":
    unittest.main()
