"""R7-MAN: the mastermind manual v5 (owner A14-A17, F12, F18, F20, F22, F24, F30).

The pai-ask block (question frequency), `pai prompt ask`, the lane-free render of the coordinator
manual, and the lint rules that keep the manual's v5 promises. Synthetic: temp folders only."""
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from pai import promptlib  # noqa: E402

LIB = ROOT / "pai" / "prompts"
PAI = str(ROOT / "bin" / "pai.py")
VARS = ["--var", "PROJECT=demo", "--var", "VAULT=/v"]


def pai(*args, cwd=None):
    e = dict(os.environ, PYTHONDONTWRITEBYTECODE="1")
    e.pop("TYPESAFE_API_KEY", None)
    return subprocess.run([sys.executable, "-B", PAI, *args], capture_output=True, text=True, encoding="utf-8", cwd=cwd, env=e)


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="pai-man-"))
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.dest = self.tmp / "PAI" / "prompts"
        r = pai("prompt", "init", "--dest", str(self.dest), "--write")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.coord = self.dest / "COORDINATOR.md"

    def text(self, p=None):
        # newline="" keeps CRLF as written; Path.read_text(newline=) is 3.13+, open() works on 3.11
        with open(p or self.coord, encoding="utf-8", newline="") as f:
            return f.read()


class Manual(Base):
    def test_packaged_manual_lints_clean_and_defaults_to_human_only(self):
        r = pai("prompt", "lint", "COORDINATOR", "worker-base", "checkpoint")
        self.assertEqual(r.returncode, 0, r.stdout)
        self.assertEqual(promptlib.ask_level((LIB / "COORDINATOR.md").read_text(encoding="utf-8")), "human-only")

    def test_manual_does_not_depend_on_a_lane(self):  # R7-MAN-001 (F12)
        p = promptlib.read(str(LIB / "COORDINATOR.md"))
        self.assertNotIn("LANE", p.declared)
        self.assertEqual(sorted(p.declared), ["PROJECT", "RUN_ID", "VAULT"])

    def test_coordinator_renders_without_lane(self):  # R7-MAN-010 (F12)
        out = self.tmp / "c.md"
        r = pai("prompt", "render", "COORDINATOR", "--round", "R9", *VARS, "--out", str(out))
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        text = out.read_text(encoding="utf-8")
        self.assertIn("R9", text)
        self.assertNotRegex(text, r"\{\{[A-Z_]+\}\}")
        self.assertEqual(promptlib.ask_level(text), "human-only")  # the level travels into the rendered manual

    def test_default_output_name_has_no_lane_part(self):
        r = pai("prompt", "render", "COORDINATOR", "--round", "R9", *VARS, cwd=str(self.tmp))
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertTrue((self.tmp / "COORDINATOR-R9.md").is_file())

    def test_other_kinds_still_need_a_lane(self):
        r = pai("prompt", "render", "worker-base", "--round", "R9")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("--lane", r.stderr)

    def test_manual_states_the_v5_rules(self):
        t = (LIB / "COORDINATOR.md").read_text(encoding="utf-8")
        for needle in ("老板", "无人值守", "pai round status", "draft_chars", "--dry-run", "请 owner /clear",
                       "memory/", "docs/MASTERMIND.md", "不超过 10 行", "整段原文"):
            self.assertIn(needle, t, needle)
        self.assertIn("灰色的输入建议不是草稿", t)
        self.assertNotIn("看一眼输入框", t)  # R6 wording: the screen is read through pai, never by eye

    def test_every_level_names_its_own_text(self):
        self.assertEqual(list(promptlib.ASK_LEVELS), ["human-only", "batch", "every"])
        self.assertEqual(promptlib.ASK_DEFAULT, "human-only")
        for lvl in promptlib.ASK_LEVELS:
            self.assertEqual(promptlib.ask_level(promptlib.ask_block_text(lvl)), lvl)


class Ask(Base):
    def ask(self, *args):
        return pai("prompt", "ask", "--dest", str(self.dest), *args)

    def test_shows_the_current_level(self):
        r = self.ask()
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("level=human-only", r.stdout)

    def test_preview_changes_nothing(self):
        before = self.text()
        r = self.ask("--level", "batch")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("level human-only -> batch", r.stdout)
        self.assertIn("preview", r.stdout)
        self.assertEqual(self.text(), before)

    def test_write_replaces_only_the_block_and_the_sha(self):  # R7-MAN-003: nothing else moves
        before = self.text()
        r = self.ask("--level", "every", "--write")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        after = self.text()
        self.assertEqual(promptlib.ask_level(after), "every")
        a, b = before.split("\n"), after.split("\n")
        old_blk = promptlib.ask_block_text("human-only").split("\n")
        new_blk = promptlib.ask_block_text("every").split("\n")
        i = a.index(old_blk[0])
        self.assertEqual([x for k, x in enumerate(a[:i]) if k != 0], [x for k, x in enumerate(b[:i]) if k != 0])
        self.assertEqual(b[i:i + len(new_blk)], new_blk)
        self.assertEqual(a[i + len(old_blk):], b[i + len(new_blk):])
        p = promptlib.read(str(self.coord))
        self.assertEqual(p.attrs["sha256"], promptlib.sha256(p.body))
        self.assertFalse(p.drifted())
        self.assertIn("sha256 " + p.attrs["sha256"], r.stdout)
        self.assertEqual(a[0].replace(re.search(r"sha256=\w+", a[0]).group(0), ""), b[0].replace(re.search(r"sha256=\w+", b[0]).group(0), ""))

    def test_every_level_passes_lint_and_a_second_run_is_a_noop(self):
        for lvl in promptlib.ASK_LEVELS:
            self.assertEqual(self.ask("--level", lvl, "--write").returncode, 0)
            r = pai("prompt", "lint", str(self.coord))
            self.assertEqual(r.returncode, 0, r.stdout)
        self.ask("--level", "batch", "--write")
        before = self.text()
        r = self.ask("--level", "batch", "--write")
        self.assertIn("nothing to change", r.stdout)
        self.assertEqual(self.text(), before)

    def test_message_for_the_running_mastermind(self):
        msg = self.tmp / "msg.txt"
        r = self.ask("--level", "batch", "--write", "--message-out", str(msg))
        self.assertEqual(r.returncode, 0, r.stderr)
        t = msg.read_text(encoding="utf-8")
        self.assertIn("batch", t)
        self.assertIn(promptlib.read(str(self.coord)).attrs["sha256"][:12], t)
        self.assertLessEqual(len(t.strip().splitlines()), 4)

    def test_refuses_a_hand_edited_manual(self):
        self.coord.write_text(self.text().replace("## 2. 收尾", "## 2. 收尾 (edited)"), encoding="utf-8")
        before = self.text()
        r = self.ask("--level", "batch", "--write")
        self.assertEqual(r.returncode, 2)
        self.assertIn("edited by hand", r.stderr)
        self.assertEqual(self.text(), before)

    def test_unknown_level_and_missing_block(self):
        self.assertEqual(self.ask("--level", "always").returncode, 2)
        other = self.tmp / "other.md"
        other.write_text("no block here\n", encoding="utf-8")
        r = pai("prompt", "ask", "--file", str(other))
        self.assertEqual(r.returncode, 2)
        self.assertIn("pai-ask", r.stderr)

    def test_a_rendered_manual_can_be_switched_too(self):
        out = self.tmp / "CLAUDE-source.md"
        pai("prompt", "render", "COORDINATOR", "--round", "R9", *VARS, "--out", str(out))
        before = out.read_text(encoding="utf-8")
        r = pai("prompt", "ask", "--file", str(out), "--level", "batch", "--write")
        self.assertEqual(r.returncode, 0, r.stderr)
        after = out.read_text(encoding="utf-8")
        self.assertEqual(promptlib.ask_level(after), "batch")
        self.assertEqual(after, promptlib.set_ask_level(before, "batch"))

    def test_crlf_files_keep_their_line_ends(self):
        self.coord.write_bytes(self.text().replace("\n", "\r\n").encode("utf-8"))
        self.assertEqual(self.ask("--level", "batch", "--write").returncode, 0)
        raw = self.coord.read_bytes()
        self.assertNotIn(b"\r\r", raw)
        self.assertEqual(raw.count(b"\n"), raw.count(b"\r\n"))
        self.assertEqual(promptlib.ask_level(raw.decode("utf-8")), "batch")


class Upgrade(Base):
    def lib_copy(self):
        lib = self.tmp / "lib"
        shutil.copytree(LIB, lib)
        return lib

    def test_an_upgrade_keeps_the_chosen_level(self):
        self.assertEqual(pai("prompt", "ask", "--dest", str(self.dest), "--level", "batch", "--write").returncode, 0)
        # the packaged library as it is: the project is "same" even though its level differs from the default
        r = pai("prompt", "init", "--dest", str(self.dest))
        self.assertIn("0 file(s) would change", r.stdout)
        lib = self.lib_copy()
        f = lib / "COORDINATOR.md"
        f.write_text(f.read_text(encoding="utf-8").replace("## 5. 预算规则", "## 5. 预算规则（改）"), encoding="utf-8")
        r = pai("prompt", "init", "--dest", str(self.dest), "--library", str(lib), "--write")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("预算规则（改）", self.text())
        self.assertEqual(promptlib.ask_level(self.text()), "batch")
        p = promptlib.read(str(self.coord))
        self.assertEqual(p.attrs["sha256"], promptlib.sha256(p.body))
        self.assertFalse(p.drifted())

    def test_diff_does_not_report_the_chosen_level_as_a_change(self):
        pai("prompt", "ask", "--dest", str(self.dest), "--level", "every", "--write")
        r = pai("prompt", "diff", "COORDINATOR", "--dest", str(self.dest))
        self.assertIn("COORDINATOR: project v12, library v12, same", r.stdout)


class Edges(Base):
    def test_missing_manual_is_a_usage_error_not_a_traceback(self):
        r = pai("prompt", "ask", "--dest", str(self.tmp / "nowhere"))
        self.assertEqual(r.returncode, 2)
        self.assertIn("cannot read", r.stderr)
        self.assertNotIn("Traceback", r.stderr)

    def test_a_damaged_block_is_reported_and_not_rewritten(self):
        self.coord.write_text(self.text().replace("<!-- pai-ask end -->", ""), encoding="utf-8")
        before = self.text()
        r = pai("prompt", "ask", "--dest", str(self.dest), "--level", "batch", "--write")
        self.assertEqual(r.returncode, 2)
        self.assertIn("damaged", r.stderr)
        self.assertEqual(self.text(), before)

    def test_upgrade_over_a_damaged_block_does_not_crash(self):
        # the project copy's block is damaged: carried_body falls back to the library level, the file is not "same"
        p = promptlib.read(str(LIB / "COORDINATOR.md"))
        cur = promptlib.Prompt("x", self.text().replace("<!-- pai-ask end -->", ""))
        self.assertEqual(promptlib.carried_body(p, cur), p.body)

    def test_preview_writes_no_message_unless_asked(self):
        r = pai("prompt", "ask", "--dest", str(self.dest), "--level", "batch")
        self.assertEqual(r.returncode, 0)
        self.assertEqual(sorted(os.listdir(self.tmp)), ["PAI"])

    def test_set_ask_level_rejects_text_without_a_block(self):
        with self.assertRaises(promptlib.PromptError):
            promptlib.set_ask_level("nothing\n", "batch")
        with self.assertRaises(promptlib.PromptError):
            promptlib.set_ask_level(promptlib.ask_block_text("batch"), "nope")

    def test_prose_mentioning_the_marker_name_is_not_a_second_block(self):
        text = "see pai-ask docs\n" + promptlib.ask_block_text("every") + "\n"
        self.assertEqual(promptlib.ask_level(text), "every")


class LintRules(unittest.TestCase):
    def findings(self, text, name="COORDINATOR"):
        p = promptlib.Prompt(name + ".md", text)
        return promptlib.lint(p)

    def packaged(self, name):
        return (LIB / (name + ".md")).read_text(encoding="utf-8")

    def codes(self, found, code):
        return [m for lvl, c, m in found if lvl == "error" and c == code]

    def test_coordinator_needs_the_ask_block(self):
        text = promptlib.ASK_BLOCK_RE.sub("", self.packaged("COORDINATOR"))
        self.assertTrue(self.codes(self.findings(text), "ask"))

    def test_coordinator_ask_block_must_be_canonical(self):
        text = self.packaged("COORDINATOR").replace("只在手册 §6 列出的事上问 owner", "什么都问 owner")
        found = self.findings(text)
        self.assertTrue(any("edited by hand" in m for m in self.codes(found, "ask")))

    def test_coordinator_with_two_blocks_or_an_unknown_level_is_an_error(self):
        text = self.packaged("COORDINATOR")
        twice = text.replace("<!-- pai-prompts/2 end -->", promptlib.ask_block_text("batch") + "\n<!-- pai-prompts/2 end -->")
        self.assertTrue(self.codes(self.findings(twice), "ask"))
        odd = text.replace("level=human-only", "level=chatty")
        self.assertTrue(self.codes(self.findings(odd), "ask"))

    def test_coordinator_must_keep_its_v5_sentences(self):
        for needle in ("老板", "pai prompt ask", "无人值守", "pai round status", "memory/", "请 owner /clear", "docs/MASTERMIND.md"):
            text = self.packaged("COORDINATOR").replace(needle, "XX")
            self.assertTrue(self.codes(self.findings(text), "rule"), needle)

    def test_worker_must_not_ask_the_owner(self):
        base = self.packaged("worker-base")
        self.assertFalse(self.codes(self.findings(base, "worker-base"), "rule"))
        for bad in ("遇到不确定的事，去问 owner。", "向 owner 提问再继续。", "等 owner 回答后再做。", "Then ask the owner."):
            found = self.findings(base.replace("==== 2.", bad + "\n==== 2.", 1), "worker-base")
            self.assertTrue(self.codes(found, "rule"), bad)

    def test_worker_may_say_it_does_not_ask(self):
        base = self.packaged("worker-base")
        self.assertIn("不向 owner 提问", base)
        self.assertFalse(self.codes(self.findings(base, "worker-base"), "rule"))

    def test_worker_keeps_the_draft_rule(self):
        base = self.packaged("worker-base").replace("草稿只写在 {{WORK_DIR}}", "草稿写在任何地方 {{WORK_DIR}}")
        self.assertTrue(self.codes(self.findings(base, "worker-base"), "rule"))

    def test_worker_hands_decisions_to_the_mastermind(self):
        t = self.packaged("worker-base")
        self.assertIn("Decisions for the owner 一节（节名不变，这一节先交给 mastermind）", t)
        self.assertIn("按推荐，待确认", t)
        self.assertIn("handoff seal", t)


class BlockB(unittest.TestCase):
    def packaged(self, name):
        return (LIB / (name + ".md")).read_text(encoding="utf-8")

    def test_render_coordinator_needs_no_lane_and_takes_a_level(self):
        v = {"PROJECT": "demo", "RUN_ID": "R0-1", "VAULT": "/v", "LANE": "ignored", "REPO": "/r"}
        t = promptlib.render_coordinator(v)
        self.assertNotRegex(t, r"\{\{[A-Z_]+\}\}")
        self.assertEqual(promptlib.ask_level(t), "human-only")
        self.assertEqual(promptlib.ask_level(promptlib.render_coordinator(v, level="every")), "every")
        self.assertNotIn("Maintainers", t)
        with self.assertRaises(promptlib.PromptError):
            promptlib.render_coordinator({"PROJECT": "demo"})
        with self.assertRaises(promptlib.PromptError):
            promptlib.render_coordinator(v, level="chatty")

    def test_rendered_sample_in_the_docs_is_the_real_rendering(self):
        doc = (ROOT / "docs" / "MASTERMIND.md").read_text(encoding="utf-8")
        m = re.search(r"<!-- sample:begin -->\n````text\n(.*)\n````\n<!-- sample:end -->", doc, re.S)
        self.assertTrue(m, "the sample block is missing")
        real = promptlib.render_coordinator({"PROJECT": "demo", "RUN_ID": "R0-20260101", "VAULT": "~/Vault"})
        self.assertEqual(m.group(1), real.rstrip("\n"))

    def test_cold_start_and_command_updates_are_in_the_manual(self):
        t = self.packaged("COORDINATOR")
        for needle in ("冷启动", "INTAKE.md", "LANES.toml", "pai round new", "pai round stop", "SEAL.json",
                       "--by mastermind --quote", "[review.checks]", "--add-dir", "pai round answer",
                       "pai round prompt render", "pai round report --short", "--headless --max-budget-usd", "--proposals all",
                       "类别：owner"):
            self.assertIn(needle, t, needle)
        self.assertLess(t.index("INTAKE.md"), t.index("pai round new --write") if "pai round new --write" in t else len(t))

    def test_cold_start_names_no_lane_placeholder(self):
        self.assertNotIn("{{LANE}}", self.packaged("COORDINATOR"))

    def test_checkpoint_and_restart_follow_the_seal(self):
        cp, rs = self.packaged("checkpoint"), self.packaged("restart")
        self.assertIn("SEAL.json", cp)
        self.assertNotIn("SHA256SUMS：", cp)
        self.assertIn("草稿夹", cp)
        self.assertIn("--dry-run", cp)
        self.assertIn("pai round prplan", cp)
        self.assertIn("草稿只写在 {{WORK_DIR}}", rs)
        self.assertIn("交给 mastermind", rs)

    def test_worker_base_final_rules(self):
        t = self.packaged("worker-base")
        for needle in ("memory/", "JEV 只记账", "守卫", "草稿只写在 {{WORK_DIR}}", "不向 owner 提问"):
            self.assertIn(needle, t, needle)
        p = promptlib.read(str(LIB / "worker-base.md"))
        self.assertEqual(sorted(p.declared), sorted(["PROJECT", "REPO_URL", "RUN_ID", "BASE_SHA", "LANE", "WORKTREE",
                                                      "BRANCH", "WORK_DIR", "VAULT"]))

    def test_each_new_requirement_is_enforced(self):
        def errs(name, text):
            return [m for lvl, c, m in promptlib.lint(promptlib.Prompt(name + ".md", text)) if lvl == "error" and c == "rule"]
        for name, needle in (("worker-base", "JEV 只记账"), ("worker-base", "守卫"), ("checkpoint", "SEAL.json"),
                             ("COORDINATOR", "--by mastermind --quote")):
            self.assertTrue(errs(name, self.packaged(name).replace(needle, "XX")), (name, needle))


if __name__ == "__main__":
    unittest.main()
