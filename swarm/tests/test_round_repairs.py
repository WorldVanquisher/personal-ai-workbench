"""R7 Block C repairs found by the DF1-20261123 dogfood round (R7-RUL-023..032).
Fixtures: swarm/tests/fixtures/df1/ (a minimal copy of the real run, machine paths replaced)."""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
SWARM = os.path.dirname(HERE)
ROOT = os.path.dirname(SWARM)
sys.path.insert(0, HERE)
sys.path.insert(0, SWARM)
sys.path.insert(0, ROOT)
import round as rnd  # noqa: E402
import round_collect as rc_  # noqa: E402
from pai import workqueue as wq  # noqa: E402
import round_integrate as ri  # noqa: E402
import round_prplan as pp  # noqa: E402
import round_guard as rg  # noqa: E402
import round_launch as rl  # noqa: E402
import round_status as rs  # noqa: E402
import round_stop as rstop  # noqa: E402
import test_round_launch as _tl  # noqa: E402  (module import: its tests are not collected twice)
import test_round_new as _tn  # noqa: E402

DF1 = os.path.join(HERE, "fixtures", "df1")


def copy_cp(lane):
    d = tempfile.mkdtemp(prefix="rep-")
    dst = os.path.join(d, "cp-A")
    shutil.copytree(os.path.join(DF1, lane + "-cp-A"), dst)
    return d, dst


class SealCheck(unittest.TestCase):  # F25
    def test_df1_seal_is_ok(self):
        for lane in ("dispersion", "spread"):
            d, cp = copy_cp(lane)
            self.addCleanup(shutil.rmtree, d)
            self.assertEqual(rc_.check_sums(cp), ("ok", []), lane)

    def test_changed_handoff_and_evidence_are_named(self):
        d, cp = copy_cp("dispersion")
        self.addCleanup(shutil.rmtree, d)
        with open(os.path.join(cp, "HANDOFF.md"), "a") as f:
            f.write("x\n")
        with open(os.path.join(cp, "evidence", "full-test.txt"), "a") as f:
            f.write("x\n")
        os.remove(os.path.join(cp, "NEXT-PR.md"))
        res, bad = rc_.check_sums(cp)
        self.assertEqual(res, "MISMATCH")
        self.assertEqual(sorted(bad), ["HANDOFF.md", "NEXT-PR.md (missing)", "evidence/full-test.txt"])

    def test_approval_rewrites_the_front_matter_but_the_seal_still_holds(self):  # found by INB's test_loop_two_lanes
        d, cp = copy_cp("dispersion")
        self.addCleanup(shutil.rmtree, d)
        with open(os.path.join(cp, "SEAL.json"), encoding="utf-8") as f:
            seal = json.load(f)
        self.assertTrue(seal.get("body_sha256"))
        path = os.path.join(cp, "HANDOFF.md")
        with open(path, encoding="utf-8") as f:
            text = f.read()
        self.assertTrue(text.startswith("---\n"))
        approved = text.replace("approved: false", "approved: true", 1).replace("approval: pending", "approval: approved", 1)
        self.assertNotEqual(approved, text)
        with open(path, "w", encoding="utf-8") as f:
            f.write(approved)
        self.assertEqual(rc_.check_sums(cp), ("ok", []))
        with open(path, "a", encoding="utf-8") as f:
            f.write("a changed body line\n")
        self.assertEqual(rc_.check_sums(cp), ("MISMATCH", ["HANDOFF.md"]))

    def test_old_sha256sums_still_work(self):
        d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, d)
        with open(os.path.join(d, "HANDOFF.md"), "w") as f:
            f.write("h\n")
        with open(os.path.join(d, "SHA256SUMS"), "w") as f:
            f.write("%s  HANDOFF.md\n" % rnd.sha256_file(os.path.join(d, "HANDOFF.md")))
        self.assertEqual(rc_.check_sums(d), ("ok", []))
        os.remove(os.path.join(d, "SHA256SUMS"))
        self.assertEqual(rc_.check_sums(d), ("missing", []))

    def test_unreadable_seal_is_a_mismatch(self):
        d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, d)
        with open(os.path.join(d, "SEAL.json"), "w") as f:
            f.write("{not json")
        self.assertEqual(rc_.check_sums(d)[0], "MISMATCH")

    def test_latest_checkpoint_counts_seal_json(self):
        d, cp = copy_cp("spread")
        self.addCleanup(shutil.rmtree, d)
        self.assertTrue(rs.latest_checkpoint(d)["sums"])
        os.remove(os.path.join(cp, "SEAL.json"))
        self.assertFalse(rs.latest_checkpoint(d)["sums"])


TEMPLATE_SAMPLE = """## Branch

worker/R9-20261201/lane; base abc123, target main.

## Commits

### Commit 1: first

git add list:

    a/one.py
    b.py

Commit message:

    Add one

    Why: because.
    More why.

Publish metadata check: python3 -B swarm/publish_check.py --squash-message-file m.txt -> OK

Items: R9-X-001

### Commit 2: second

git add list:
c.py

Commit message:
Add two

Items: R9-X-002

## PR body

Body line one.

- number (real run)

## Checks before merge

- python3 -B -m unittest -q

## Not included

nothing
"""


class PrplanTemplate(unittest.TestCase):  # F26
    def test_template_shaped_sample(self):
        d = pp.parse(TEMPLATE_SAMPLE)
        self.assertEqual(d["branch"], "worker/R9-20261201/lane")
        self.assertEqual([c["n"] for c in d["commits"]], [1, 2])
        self.assertEqual(d["commits"][0]["paths"], ["a/one.py", "b.py"])
        self.assertEqual(d["commits"][0]["message"], "Add one")
        self.assertEqual(d["commits"][0]["full_message"], "Add one\n\nWhy: because.\nMore why.")
        self.assertEqual(d["commits"][1]["paths"], ["c.py"])
        self.assertEqual(d["commits"][1]["message"], "Add two")
        self.assertTrue(d["body"].startswith("Body line one."))
        self.assertNotIn("Checks before merge", d["body"])

    def test_template_headings_are_what_the_parser_reads(self):
        with open(os.path.join(ROOT, "pai", "prompts", "next-pr.md"), encoding="utf-8") as f:
            t = f.read()
        for h in ("## Branch", "## Commits", "git add 列表", "## PR body"):
            self.assertIn(h, t)

    def test_df1_next_prs(self):
        for lane, paths, subj in (("dispersion", ["dispersion.py", "test_dispersion.py"], "Add sample variance and stdev in dispersion.py"),
                                  ("spread", ["spread.py", "test_spread.py"], "Add spread() helper with tests")):
            with open(os.path.join(DF1, lane + "-cp-A", "NEXT-PR.md"), encoding="utf-8") as f:
                d = pp.parse(f.read())
            self.assertEqual(d["branch"], "worker/DF1-20261123/" + lane)
            self.assertEqual(len(d["commits"]), 1)
            self.assertEqual(d["commits"][0]["paths"], paths)
            self.assertEqual(d["commits"][0]["message"], subj)
            self.assertTrue(d["body"])

    def test_old_one_line_form(self):
        d = pp.parse("Branch: `worker/x`\n\n1. `Fix it`\n   git add a.py b.py\n\n## PR 正文\nhello\n")
        self.assertEqual(d["branch"], "worker/x")
        self.assertEqual(d["commits"][0]["paths"], ["a.py", "b.py"])
        self.assertEqual(d["commits"][0]["message"], "Fix it")
        self.assertEqual(d["body"], "hello")


class IntegrateTestCheck(unittest.TestCase):  # F27
    def setUp(self):
        self.d = tempfile.mkdtemp(prefix="rep-")
        self.addCleanup(shutil.rmtree, self.d)
        self.home = os.path.join(self.d, "wb")
        os.makedirs(os.path.join(self.home, "projects"))
        self.old = os.environ.get("PAI_WORKBENCH_HOME")
        os.environ["PAI_WORKBENCH_HOME"] = self.home
        self.addCleanup(lambda: os.environ.pop("PAI_WORKBENCH_HOME") if self.old is None else os.environ.update(PAI_WORKBENCH_HOME=self.old))
        self.tree = os.path.join(self.d, "tree")
        os.makedirs(self.tree)
        self.r = {"project": "practice"}

    def config(self, body):
        with open(os.path.join(self.home, "projects", "practice.toml"), "w") as f:
            f.write(body)

    def test_approved_test_check_is_used(self):
        self.config('[project]\nname = "practice"\n[review.checks]\ntest = ["python3", "-c", "print(1)"]\n')
        label, argv = ri.test_command(self.r, self.tree)
        self.assertEqual(argv, ["python3", "-c", "print(1)"])
        res = ri.run_check(self.tree, self.d, label, argv)
        self.assertEqual((res["exit"], res["command"]), (0, label))
        self.assertEqual(res["steps"][label]["status"], "PASS")
        with open(os.path.join(self.d, "test.out")) as f:
            self.assertEqual(f.read().strip(), "1")

    def test_failing_check_is_reported(self):
        res = ri.run_check(self.tree, self.d, "x", ["python3", "-c", "import sys; sys.exit(3)"])
        self.assertEqual((res["exit"], res["steps"]["x"]["status"]), (3, "FAIL"))

    def test_no_check_is_an_error_with_the_command(self):
        with self.assertRaises(rnd.RoundError) as cm:
            ri.test_command(self.r, self.tree)
        self.assertIn("pai init --check", str(cm.exception))
        self.assertIn("practice", str(cm.exception))

    def test_pai_own_repo_runs_verify(self):
        os.makedirs(os.path.join(self.tree, "tools"))
        open(os.path.join(self.tree, "tools", "verify.py"), "w").close()
        self.assertEqual(ri.test_command(self.r, self.tree)[0], "tools/verify.py")
        self.config('[review.checks]\ntest = ["make", "test"]\n')  # an approved check wins
        self.assertEqual(ri.test_command(self.r, self.tree)[1], ["make", "test"])


@_tl.needs_tmux
class RoundStop(unittest.TestCase):  # F29, with the fake tmux server and fake claude
    OLD = False
    setUp = _tl.Launch.setUp
    kill_fakes, behave, jsonl = _tl.Launch.kill_fakes, _tl.Launch.behave, _tl.Launch.jsonl
    launch, wait_until = _tl.Launch.launch, _tl.Launch.wait_until

    def start(self, seal=True, **behavior):
        if behavior:
            self.behave(**behavior)
        if seal:
            shutil.copytree(os.path.join(DF1, "dispersion-cp-A"), os.path.join(self.ln["handoff_dir"], "cp-A"))
        self.r.update(format="pai-round", version=1)
        path = os.path.join(self.tmp, "ROUND.json")
        with open(path, "w") as f:
            json.dump(self.r, f)
        self.r["_path"] = path
        self.launch()
        time.sleep(0.4)
        self.lines.clear()

    def stop(self, **kw):
        kw.setdefault("wait", 1.0)
        kw.setdefault("exit_wait", 5.0)
        return rstop.stop(self.r, self.ln, log=self.lines.append, tmux=self.tmux, **kw)

    def said(self):
        return "\n".join(self.lines)

    def window_gone(self):
        return rs.window(self.tmux, self.ln["tmux_target"]) is None

    def test_preview_changes_nothing(self):
        self.start()
        self.assertEqual(self.stop(), 0, self.said())
        self.assertIn("preview", self.said())
        self.assertIn("sealed   yes", self.said())
        time.sleep(0.3)
        self.assertEqual(self.jsonl("received.jsonl"), [])
        self.assertFalse(self.window_gone())

    def test_write_exits_and_closes_the_window(self):
        self.start()
        self.assertEqual(self.stop(write=True), 0, self.said())
        self.assertTrue(self.window_gone(), self.said())
        got = self.jsonl("received.jsonl")
        self.assertEqual([g["text"] for g in got], ["/exit"])
        self.assertIn("closed   window", self.said())
        kinds = [(e["kind"], e["state"]) for e in rnd.load_round(self.r["_path"])["lanes"][0]["events"]]
        self.assertEqual(kinds[-1], ("stop", "closed"))

    def test_unsealed_lane_is_not_stopped(self):
        self.start(seal=False)
        self.assertEqual(self.stop(write=True), 1)
        self.assertIn("has not sealed", self.said())
        time.sleep(0.3)
        self.assertEqual(self.jsonl("received.jsonl"), [])
        self.assertFalse(self.window_gone())

    def test_tampered_seal_is_not_stopped(self):
        self.start()
        with open(os.path.join(self.ln["handoff_dir"], "cp-A", "HANDOFF.md"), "a") as f:
            f.write("changed\n")
        self.assertEqual(self.stop(write=True), 1)
        self.assertIn("MISMATCH", self.said())

    def test_owner_draft_refuses(self):
        self.start(draft="未写完")
        self.assertEqual(self.stop(write=True), 1)
        self.assertIn("unsent text", self.said())
        self.assertEqual(self.jsonl("received.jsonl"), [])

    def test_busy_refuses(self):
        self.start(busy=True)
        self.assertEqual(self.stop(write=True), 1)
        self.assertEqual(self.jsonl("received.jsonl"), [])
        self.assertFalse(self.window_gone())

    def test_trust_dialog_refuses(self):
        self.start(trust=True)
        self.assertEqual(self.stop(write=True), 1)
        self.assertEqual(self.jsonl("received.jsonl"), [])

    def test_claude_that_ignores_exit_keeps_its_window(self):
        self.start(ignore_exit=True)
        self.assertEqual(self.stop(write=True, exit_wait=1.0), 1)
        self.assertIn("NOT CLOSED", self.said())
        self.assertFalse(self.window_gone())

    def test_no_window(self):
        self.r.update(format="pai-round", version=1)
        self.assertEqual(self.stop(write=True), 0)
        self.assertIn("nothing to stop", self.said())


class LaneNameDefaults(unittest.TestCase):  # agents' request: a lane called `defaults` would collide with @L2:defaults
    def test_refused(self):
        import lane_l2
        d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, d)
        p = os.path.join(d, "LANES.toml")
        with open(p, "w") as f:
            f.write('format = "pai-lanes/1"\nround = "R9"\n[lanes.defaults]\nprefix = "R9-DEF"\ngoal = "x"\nitems = "R9-DEF-001..R9-DEF-002"\n')
        with self.assertRaises(lane_l2.L2Error) as cm:
            lane_l2.load_lanes(p)
        self.assertIn("lanes.defaults", str(cm.exception))


class ItemIdPrefix(unittest.TestCase):  # F16: option B, the intake prefix is the round's first segment
    def test_prefix_of_a_round_id(self):
        for rid, want in (("R6-20261122", "R6"), ("DF1-20261123", "DF1"), ("R7-20261123", "R7"), ("R9-TEST", "R9"), ("R10", "R10")):
            self.assertEqual(wq.round_id_prefix(rid), want)
        for bad in ("", "20261123-X", "-R1", None):
            self.assertIsNone(wq.round_id_prefix(bad))

    def test_queue_takes_the_prefixed_id_and_refuses_the_dated_one(self):
        for rid in ("R6-20261122", "DF1-20261123"):
            ok = "%s-RUL-001" % wq.round_id_prefix(rid)
            self.assertTrue(wq.ITEM_ID.fullmatch(ok), ok)
            self.assertFalse(wq.ITEM_ID.fullmatch("%s-RUL-001" % rid), rid)

    def test_intake_template_says_so_and_the_df1_intake_uses_it(self):
        with open(os.path.join(ROOT, "pai", "prompts", "intake.md"), encoding="utf-8") as f:
            self.assertIn("第一段", f.read())
        with open(os.path.join(DF1, "INTAKE.md"), encoding="utf-8") as f:
            text = f.read()
        self.assertIn("round: DF1-20261123", text)
        ids = [m for m in __import__("re").findall(r"DF1-[A-Z]{3}-\d{3}", text)]
        self.assertTrue(ids)
        self.assertTrue(all(wq.ITEM_ID.fullmatch(i) for i in ids))


class LaunchSettings(unittest.TestCase):  # F17 (unit)
    LN = {"name": "alpha"}

    def test_order_lane_def_then_round_toml_lane_then_default(self):
        cfg = {"routing": {"default_model": "haiku", "default_effort": "low",
                           "lanes": {"alpha": {"model": "opus", "effort": "high"}}}}
        got = rl.launch_settings({}, dict(self.LN, **{"def": {"model": "sonnet"}}), cfg)
        self.assertEqual((got["model"], got["model_source"]), ("sonnet", "LANES.toml"))
        self.assertEqual((got["effort"], got["effort_source"]), ("high", "round.toml [routing.lanes.alpha]"))
        got = rl.launch_settings({}, {"name": "beta"}, cfg)
        self.assertEqual((got["model"], got["effort"], got["model_source"]), ("haiku", "low", "round.toml [routing]"))
        self.assertEqual(rl.launch_settings({}, self.LN, {}), {"model": None, "effort": None, "model_source": None, "effort_source": None})

    def test_bad_values_are_refused(self):
        for cfg in ({"routing": {"default_effort": "turbo"}}, {"routing": {"default_model": "a b; rm"}}):
            with self.assertRaises(rnd.RoundError):
                rl.launch_settings({}, self.LN, cfg)

    def test_window_command_flags(self):
        cmd = rl.window_command({"session_name": "S"}, ["/h"], "sonnet", "medium")
        self.assertIn("--add-dir /h --model sonnet --effort medium", cmd)
        self.assertNotIn("--model", rl.window_command({"session_name": "S"}))


@_tl.needs_tmux
class LaunchRepairs(unittest.TestCase):  # F17, F10 with the fake claude
    OLD = False
    setUp = _tl.Launch.setUp
    kill_fakes, behave, jsonl = _tl.Launch.kill_fakes, _tl.Launch.behave, _tl.Launch.jsonl
    wait_until = _tl.Launch.wait_until

    def go(self, cfg=None, write=True):
        for d in (self.ln["handoff_dir"],):
            os.makedirs(d, exist_ok=True)
        path = os.path.join(self.tmp, "ROUND.json")
        self.r.update(format="pai-round", version=1)
        with open(path, "w") as f:
            json.dump(self.r, f)
        self.r["_path"] = path
        return rl.launch(self.r, self.ln, write, False, 5.0, self.lines.append, tmux=self.tmux, cfg=cfg)

    def test_model_effort_and_add_dirs_reach_claude_and_the_record(self):
        cfg = {"routing": {"lanes": {"alpha": {"model": "sonnet", "effort": "medium"}}}}
        self.assertEqual(self.go(cfg), 0, "\n".join(self.lines))
        self.assertTrue(self.wait_until(lambda: self.jsonl("starts.jsonl")))
        argv = self.jsonl("starts.jsonl")[0]["argv"]
        self.assertEqual(argv[argv.index("--model") + 1], "sonnet")
        self.assertEqual(argv[argv.index("--effort") + 1], "medium")
        dirs = [argv[i + 1] for i, a in enumerate(argv) if a == "--add-dir"]  # no LANES.toml: both folders, F10
        self.assertEqual(dirs, [self.ln["handoff_dir"], self.ln["work_dir"]])
        ev = rnd.load_round(self.r["_path"])["lanes"][0]["events"][-1]
        self.assertEqual((ev["kind"], ev["model"], ev["effort"], ev["model_source"]),
                         ("launch", "sonnet", "medium", "round.toml [routing.lanes.alpha]"))
        self.assertEqual(ev["add_dirs"], dirs)

    def test_nothing_set_passes_no_model(self):
        self.assertEqual(self.go(), 0)
        self.assertTrue(self.wait_until(lambda: self.jsonl("starts.jsonl")))
        argv = self.jsonl("starts.jsonl")[0]["argv"]
        self.assertNotIn("--model", argv)
        self.assertNotIn("--effort", argv)
        self.assertIn("--add-dir", argv)


class GuardHook(unittest.TestCase):  # F5: the hook itself, as Claude Code runs it (JSON on stdin, exit 2 = blocked)
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="rg")
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.wt = os.path.join(self.tmp, "wt")
        self.ho = os.path.join(self.tmp, "handoff")
        self.wd = os.path.join(self.tmp, "work")
        for d in (self.wt, self.ho, self.wd, os.path.join(self.wt, ".git")):
            os.makedirs(d)
        self.ln = {"name": "a", "worktree": self.wt, "handoff_dir": self.ho, "work_dir": self.wd,
                   "def": {"scope": {"write": ["swarm/mine.py", "docs/"], "append_only": ["release/allowlist.txt"]}}}
        self.settings = rg.build_settings({}, self.ln)
        # the guard lets a lane write to scratch space (/tmp and the hook's TMPDIR): pin TMPDIR, so what counts as
        # scratch does not depend on where this test run keeps its temporary files
        self.scratch = os.path.join(self.tmp, "scratch")
        os.makedirs(self.scratch)

    # neither in /tmp nor in any TMPDIR; the hook only judges the path, nothing is created
    OUTSIDE = "/pai-guard-test-outside"

    def run_hook(self, kind, tool_input, tool="Bash"):
        hooks = self.settings["hooks"]["PreToolUse"][0 if kind == "bash" else 1]["hooks"][0]["command"]
        p = subprocess.run(hooks, shell=True, input=json.dumps({"tool_name": tool, "tool_input": tool_input, "cwd": self.wt}),
                           capture_output=True, text=True, timeout=30, env=dict(os.environ, TMPDIR=self.scratch))
        return p.returncode, p.stderr

    def test_settings_shape(self):
        self.assertEqual([h["matcher"] for h in self.settings["hooks"]["PreToolUse"]], ["Bash", "Edit|Write|MultiEdit|NotebookEdit"])
        self.assertIn("Bash(git commit *)", self.settings["permissions"]["deny"])
        self.assertIn("Bash(gh *)", self.settings["permissions"]["deny"])
        cmd = self.settings["hooks"]["PreToolUse"][1]["hooks"][0]["command"]
        for part in ("--root " + self.wt, "--extra " + self.ho, "--extra " + self.wd, "--allow swarm/mine.py", "--allow release/allowlist.txt"):
            self.assertIn(part, cmd)

    def test_git_and_gh_writes_are_blocked_reads_are_not(self):
        for c in ("git commit -m x", "git push", "gh pr create", "git -C . add -A", "echo hi > .git/HEAD"):
            self.assertEqual(self.run_hook("bash", {"command": c})[0], 2, c)
        for c in ("git status", "git diff --stat", "python3 -B -m unittest", "pai queue next q"):
            self.assertEqual(self.run_hook("bash", {"command": c})[0], 0, c)

    def test_edits_in_scope_ok_out_of_scope_and_outside_blocked(self):
        ok = lambda path: self.run_hook("edit", {"file_path": path}, "Edit")[0]  # noqa: E731
        self.assertEqual(ok(os.path.join(self.wt, "swarm", "mine.py")), 0)
        self.assertEqual(ok(os.path.join(self.wt, "docs", "x.md")), 0)
        self.assertEqual(ok(os.path.join(self.wt, "swarm", "other.py")), 2)  # a file of another lane
        self.assertEqual(ok(os.path.join(self.wt, ".git", "config")), 2)
        self.assertEqual(ok(os.path.join(self.ho, "cp-A", "HANDOFF.md")), 0)  # the lane's own handoff and work folders
        self.assertEqual(ok(os.path.join(self.wd, "queue.json")), 0)
        self.assertEqual(ok(os.path.join(self.OUTSIDE, "x")), 2)
        self.assertEqual(ok("/etc/passwd"), 2)
        self.assertEqual(ok(os.path.join(self.scratch, "x")), 0)  # the hook's own TMPDIR
        self.assertEqual(ok("/tmp/pai-guard-test-scratch/x"), 0)

    def test_handoff_and_work_folders_are_allowed_wherever_they_are(self):
        self.ln.update(handoff_dir=self.OUTSIDE + "/handoff", work_dir=self.OUTSIDE + "/work")
        self.settings = rg.build_settings({}, self.ln)
        ok = lambda path: self.run_hook("edit", {"file_path": path}, "Edit")[0]  # noqa: E731
        self.assertEqual(ok(self.OUTSIDE + "/handoff/cp-A/HANDOFF.md"), 0)
        self.assertEqual(ok(self.OUTSIDE + "/work/queue.json"), 0)
        self.assertEqual(ok(self.OUTSIDE + "/other-lane/x"), 2)

    def test_shell_writes_follow_the_same_paths(self):
        self.assertEqual(self.run_hook("bash", {"command": "echo x > %s/cp-A/NOTE.md" % self.ho})[0], 0)
        self.assertEqual(self.run_hook("bash", {"command": "echo x > swarm/other.py"})[0], 2)
        self.assertEqual(self.run_hook("bash", {"command": "echo x > /etc/x"})[0], 2)

    def test_a_lane_without_scope_is_only_kept_inside_the_worktree(self):
        self.ln["def"] = {}
        self.settings = rg.build_settings({}, self.ln)
        self.assertEqual(self.run_hook("edit", {"file_path": os.path.join(self.wt, "anything.py")}, "Edit")[0], 0)
        self.assertEqual(self.run_hook("bash", {"command": "git reset --hard"})[0], 2)

    def test_a_broken_input_fails_closed(self):
        cmd = self.settings["hooks"]["PreToolUse"][0]["hooks"][0]["command"]
        p = subprocess.run(cmd, shell=True, input="not json", capture_output=True, text=True, timeout=30)
        self.assertEqual(p.returncode, 2)

    def test_guard_state(self):
        path = rg.settings_path(self.ln)
        self.assertEqual(rg.guard_state(self.ln, None), "-")
        self.assertEqual(rg.guard_state(self.ln, ["claude", "--settings", path]), "on")
        self.assertEqual(rg.guard_state(self.ln, ["claude", "--settings", "/other.json"]), "off")
        self.assertEqual(rg.guard_state(self.ln, ["claude"]), "off")

    def test_guard_state_of_hooks_written_by_1_1_2(self):  # PAIR48 P48A-004: no onFailure in the file: "old", not "on"
        path = rg.settings_path(self.ln)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        s = rg.build_settings({}, self.ln)
        with open(path, "w") as f:
            json.dump(s, f)
        self.assertEqual(rg.guard_state(self.ln, ["claude", "--settings", path]), "on")
        for g in s["hooks"]["PreToolUse"]:
            for h in g["hooks"]:
                h.pop("onFailure", None)
                h.pop("timeout", None)
        with open(path, "w") as f:
            json.dump(s, f)
        self.assertEqual(rg.guard_state(self.ln, ["claude", "--settings", path]), "old")
        import round_vault
        row = {"lane": "alpha", "state": "running", "guard": "old"}
        why = round_vault.lane_facts(row, None)["needs_owner_why"]
        self.assertTrue(any("1.1.2 or older" in x and "pai round launch alpha --write" in x for x in why), why)


@_tl.needs_tmux
class GuardLaunch(unittest.TestCase):  # F5 with the fake claude
    OLD = False
    setUp = _tl.Launch.setUp
    kill_fakes, behave, jsonl = _tl.Launch.kill_fakes, _tl.Launch.behave, _tl.Launch.jsonl
    wait_until = _tl.Launch.wait_until

    def go(self, guard=True, write=True):
        os.makedirs(self.ln["handoff_dir"], exist_ok=True)
        subprocess.run(["git", "init", "-q", self.wt], check=True)
        self.r.update(format="pai-round", version=1)
        return rl.launch(self.r, self.ln, write, False, 5.0, self.lines.append, tmux=self.tmux, guard=guard)

    def status_row(self):
        return rs.lane_status(self.ln, self.tmux, rs.processes())

    def test_launch_writes_the_lane_file_and_passes_it(self):
        self.assertEqual(self.go(), 0, "\n".join(self.lines))
        path = os.path.join(self.ln["work_dir"], "guard-settings.json")
        self.assertEqual(os.stat(path).st_mode & 0o777, 0o600)
        with open(path) as f:
            self.assertEqual(json.load(f)["hooks"]["PreToolUse"][0]["matcher"], "Bash")
        self.assertTrue(self.wait_until(lambda: self.jsonl("starts.jsonl")))
        argv = self.jsonl("starts.jsonl")[0]["argv"]
        self.assertEqual(argv[argv.index("--settings") + 1], path)
        self.assertEqual(os.listdir(self.wt).count("guard-settings.json"), 0)  # nothing in the worktree
        self.assertFalse(os.path.exists(os.path.join(self.wt, ".claude")))
        self.assertEqual(subprocess.run(["git", "-C", self.wt, "status", "--porcelain"], capture_output=True, text=True).stdout, "")
        self.assertTrue(self.wait_until(lambda: self.status_row()["guard"] == "on"), self.status_row())
        self.assertEqual(self.status_row()["guard"], "on")

    def test_preview_writes_no_file_and_no_guard_says_off(self):
        self.assertEqual(self.go(write=False), 0)
        self.assertFalse(os.path.exists(os.path.join(self.ln["work_dir"], "guard-settings.json")))
        self.assertIn("guard    ", "\n".join(self.lines))
        self.lines.clear()
        self.assertEqual(self.go(guard=False), 0)
        self.assertTrue(self.wait_until(lambda: self.jsonl("starts.jsonl")))
        self.assertNotIn("--settings", self.jsonl("starts.jsonl")[0]["argv"])
        self.assertIn("OFF (--no-guard)", "\n".join(self.lines))
        self.assertTrue(self.wait_until(lambda: self.status_row()["guard"] == "off"))


WORKER_PROMPT = """# Round prompt

```text
你是 {{PROJECT}}（{{REPO_URL}}）{{RUN_ID}} 轮的 worker，线名 {{LANE}}。
worktree：{{WORKTREE}}，分支 {{BRANCH}}。工作目录：{{WORK_DIR}}。vault：{{VAULT}}。基线：{{BASE_SHA}}。
```

```text
线名：alpha。
alpha 的条目。
```

```text
线名：beta。
beta 的条目。
```
"""


@_tn.needs_git
class NewRepairs(_tn.RoundFixture):
    def prompt_text(self, lane, **kw):
        code, out, err = self.new("--prompt", self.prompt, **kw)
        self.assertEqual(code, 0, err + out)
        r = rnd.load_round(os.path.join(self.vault, "Agent Inbox", "R9-TEST", "ROUND.json"))
        ln = [l for l in r["lanes"] if l["name"] == lane][0]
        with open(ln["prompt_file"], encoding="utf-8") as f:
            return r, ln, f.read()

    def test_worker_base_placeholders_are_filled_per_lane(self):  # F9
        with open(self.prompt, "w", encoding="utf-8") as f:
            f.write(WORKER_PROMPT)
        for lane in ("alpha", "beta"):
            r, ln, text = self.prompt_text(lane)
            self.assertIn("线名 %s。" % lane, text)
            self.assertIn("worktree：%s，分支 worker/R9-TEST/%s。" % (ln["worktree"], lane), text)
            self.assertIn("工作目录：%s。" % ln["work_dir"], text)
            self.assertIn("（https://github.com/acme/widget）", text)
            self.assertNotIn("{{", text)
            shutil.rmtree(os.path.join(self.vault, "Agent Inbox"), True)
            os.makedirs(os.path.join(self.vault, "Agent Inbox"))
            subprocess.run(["git", "-C", self.repo, "worktree", "prune"], capture_output=True)
            for l in r["lanes"]:
                subprocess.run(["git", "-C", self.repo, "worktree", "remove", "--force", l["worktree"]], capture_output=True)
                subprocess.run(["git", "-C", self.repo, "branch", "-D", l["branch"]], capture_output=True)

    def local_clone(self):
        path = os.path.join(self.tmp, "code2", "practice")
        subprocess.run(["git", "clone", "-q", self.bare, path], check=True, capture_output=True)
        return path

    def test_a_local_origin_is_named_not_printed_as_a_path(self):  # a12 F11
        local = self.local_clone()
        with open(self.prompt, "w", encoding="utf-8") as f:
            f.write(WORKER_PROMPT)
        code, out, err = self.run_round(
            "new", "practice", "R9-TEST", "--origin-url", self.bare, "--search", os.path.join(self.tmp, "code2"),
            "--trusted-root", os.path.join(self.tmp, "workers", "{round}"), "--prompt", self.prompt,
            "--work-root", os.path.join(self.tmp, "work", "{round}"), "--tmux-session", "r9", "--write")
        self.assertEqual(code, 0, out + err)
        r = rnd.load_round(os.path.join(self.vault, "Agent Inbox", "R9-TEST", "ROUND.json"))
        self.assertEqual(r["repo"], os.path.realpath(local))
        with open(r["lanes"][0]["prompt_file"], encoding="utf-8") as f:
            head = f.read().splitlines()[0]
        self.assertIn("你是 practice（本地仓库 origin.git，完整地址：git remote get-url origin）", head)
        self.assertNotIn(self.tmp, head)
        import round_prompt
        self.assertEqual(round_prompt.lane_values(r, r["lanes"][0])["REPO_URL"],
                         "本地仓库 origin.git，完整地址：git remote get-url origin")

    def test_repo_label(self):  # a12 F11: a remote origin is shown, without any user name or password in it
        for url, want in (("https://git.example.invalid/acme/widget.git", "https://git.example.invalid/acme/widget.git"),
                          ("https://u:secret@git.example.invalid/w.git", "https://git.example.invalid/w.git"),
                          ("ssh://git@git.example.invalid/w.git", "ssh://git.example.invalid/w.git"),
                          ("git@git.example.invalid:acme/widget.git", "git.example.invalid:acme/widget.git"),
                          ("nas:repos/widget.git", "nas:repos/widget.git"),
                          ("https://u:pa@ss@git.example.invalid/w.git", "https://git.example.invalid/w.git"),
                          ("me@corp.invalid@git.example.invalid:w.git", "git.example.invalid:w.git")):
            self.assertEqual(rnd.repo_label(url, None), want, url)
        for url in ("/home/someone/repos/widget.git", "/home/someone/repos/widget.git/", "~/repos/widget.git",
                    "../repos/widget.git", "file:///home/someone/repos/widget.git", "./a:b/widget.git"):
            self.assertEqual(rnd.repo_label(url, None), "本地仓库 widget.git，完整地址：git remote get-url origin", url)
        self.assertEqual(rnd.repo_label(None, "acme/widget"), "https://github.com/acme/widget")

    def test_origin_url_runs_a_round_on_a_local_remote(self):  # F4
        local = self.local_clone()
        args = ["new", "practice", "R9-TEST", "--origin-url", self.bare, "--search", os.path.join(self.tmp, "code2"),
                "--trusted-root", os.path.join(self.tmp, "workers", "{round}"),
                "--work-root", os.path.join(self.tmp, "work", "{round}"), "--tmux-session", "r9", "--lane", "alpha", "--write"]
        code, out, err = self.run_round(*args)
        self.assertEqual(code, 0, out + err)
        r = rnd.load_round(os.path.join(self.vault, "Agent Inbox", "R9-TEST", "ROUND.json"))
        self.assertEqual((r["repo"], r["origin_url"], r["github"]), (os.path.realpath(local), self.bare, ""))
        self.assertEqual(r["base_sha"], self.base)

    def test_origin_url_from_round_toml_and_a_mismatch_is_refused(self):
        local = self.local_clone()
        cfg = os.path.join(self.tmp, "round.toml")
        with open(cfg, "w") as f:
            f.write('[project.practice]\norigin_url = "%s"\n' % self.bare)
        base = ["--config", cfg, "new", "practice", "R9-TEST", "--search", os.path.join(self.tmp, "code2"), "--lane", "alpha",
                "--trusted-root", os.path.join(self.tmp, "workers", "{round}"), "--work-root", os.path.join(self.tmp, "work", "{round}")]
        code, out, err = self.run_round(*base)
        self.assertEqual(code, 0, out + err)
        self.assertIn(local, out)
        with open(cfg, "w") as f:
            f.write('[project.practice]\norigin_url = "/elsewhere/other.git"\n')
        code, out, err = self.run_round(*base)
        self.assertNotEqual(code, 0)
        self.assertIn("no main clone of /elsewhere/other.git", out + err)
        code, out, err = self.run_round(*base + ["--repo", local])
        self.assertNotEqual(code, 0)
        self.assertIn("not /elsewhere/other.git", out + err)

    def test_neither_github_nor_origin_url_names_both(self):
        cfg = os.path.join(self.tmp, "empty.toml")
        open(cfg, "w").close()
        code, out, err = self.run_round("--config", cfg, "new", "practice", "R9-TEST")
        self.assertNotEqual(code, 0)
        self.assertIn("origin_url", out + err)

    def test_round_home_moves_the_default_paths(self):  # F13
        home = os.path.join(self.tmp, "rh")
        os.environ["PAI_ROUND_HOME"] = home
        self.addCleanup(os.environ.pop, "PAI_ROUND_HOME", None)
        code, out, err = self.run_round("new", "widget", "R9-TEST", "--github", "acme/widget", "--search", self.search,
                                        "--lane", "alpha", "--tmux-session", "r9")
        self.assertEqual(code, 0, out + err)
        self.assertIn("worktrees   %s" % os.path.join(home, "workers", "R9-TEST"), out)
        self.assertIn("work        %s" % os.path.join(home, "cache", "widget-R9-TEST"), out)
        self.assertEqual(rnd.config_path(), os.path.join(home, "round.toml"))
        self.assertEqual(rnd.config_path("/x/y.toml"), "/x/y.toml")  # an explicit file still wins

    def test_unset_round_home_keeps_the_old_defaults(self):
        os.environ.pop("PAI_ROUND_HOME", None)
        self.assertEqual(rnd.default_roots(), ("~/workspace/{project}-workers/{round}", "~/.cache/{project}-{round}"))

    def test_a_missing_round_config_names_pai_init(self):
        missing = os.path.join(self.tmp, "nope.toml")
        os.environ["PAI_ROUND_CONFIG"] = missing
        with self.assertRaises(rnd.RoundError) as cm:
            rnd.load_config()
        self.assertIn("pai init", str(cm.exception))
        self.assertIn(missing, str(cm.exception))

    # -- R7-RUL-033 (F21): the core configuration -------------------------------------------------
    def core_path(self):
        return os.environ["PAI_CONFIG"]

    def core_new(self, *extra, write=True):
        return self.new("--prompt", self.prompt, *extra, write=write)

    def test_preview_lists_the_core_table_and_writes_nothing(self):
        code, out, err = self.core_new(write=False)
        self.assertIn("core config %s  [projects.widget]: NO FILE" % self.core_path(), out)
        self.assertIn("[projects.widget]", out)
        self.assertIn('memory = "Agent Inbox/R9-TEST"', out)
        self.assertFalse(os.path.exists(self.core_path()))

    def test_write_creates_the_file_and_seal_can_load_the_project(self):
        code, out, err = self.core_new()
        self.assertEqual(code, 0, out + err)
        self.assertEqual(os.stat(self.core_path()).st_mode & 0o777, 0o600)
        from pai import config as core
        proj = core.load("widget", self.core_path())
        self.assertEqual((proj.repo, proj.vault), (os.path.realpath(self.repo), os.path.realpath(self.vault)))
        r = rnd.load_round(os.path.join(self.vault, "Agent Inbox", "R9-TEST", "ROUND.json"))
        self.assertEqual(r["core_config"], {"path": self.core_path(), "project": "widget"})
        self.assertIn("created", out)

    def test_an_existing_file_gets_the_table_appended_and_a_present_project_is_left_alone(self):
        with open(os.path.join(HERE, "fixtures", "df1", "pai.toml"), encoding="utf-8") as f:
            text = f.read()
        with open(self.core_path(), "w") as f:
            f.write(text)
        before = os.stat(self.core_path()).st_size
        code, out, err = self.core_new()
        self.assertEqual(code, 0, out + err)
        with open(self.core_path(), encoding="utf-8") as f:
            now = f.read()
        self.assertTrue(now.startswith(text))  # the drill's own [projects.practice] is untouched
        self.assertIn("[projects.widget]", now)
        self.assertGreater(len(now), before)
        size = len(now)
        shutil.rmtree(os.path.join(self.vault, "Agent Inbox", "R9-TEST"))  # a second run: the project is there now
        for l in ("alpha", "beta"):
            subprocess.run(["git", "-C", self.repo, "worktree", "remove", "--force", os.path.join(self.tmp, "workers", "R9-TEST", l)],
                           capture_output=True)
            subprocess.run(["git", "-C", self.repo, "branch", "-D", "worker/R9-TEST/" + l], capture_output=True)
        code, out, err = self.core_new()
        self.assertEqual(code, 0, out + err)
        with open(self.core_path(), encoding="utf-8") as f:
            self.assertEqual(len(f.read()), size)
        self.assertNotIn("created", out.split("core config")[-1][:80])

    def test_no_core_config_skips_it(self):
        code, out, err = self.core_new("--no-core-config")
        self.assertEqual(code, 0, out + err)
        self.assertFalse(os.path.exists(self.core_path()))
        r = rnd.load_round(os.path.join(self.vault, "Agent Inbox", "R9-TEST", "ROUND.json"))
        self.assertNotIn("core_config", r)  # nothing was checked, so nothing is claimed

    def test_a_project_the_core_config_cannot_take_refuses_with_the_command(self):
        unfit = os.path.join(self.tmp, "cfg-bad.toml")
        with open(unfit, "w") as f:
            f.write("[projects\n")
        os.environ["PAI_CONFIG"] = unfit
        code, out, err = self.core_new()
        self.assertNotEqual(code, 0)
        self.assertIn(" init widget ", out + err)
        self.assertFalse(os.path.isdir(os.path.join(self.tmp, "workers", "R9-TEST", "alpha")))  # refused before any worktree

    def test_the_command_it_names_is_one_pai_accepts_and_a_shell_reads_whole(self):
        # P33B: it printed `pai init KEY ... --memory Agent Inbox/R --config PATH --write`: --config is an option of `pai` itself (before
        # `init`; `pai init --config` is a usage error) and a path with a space was not quoted, so the shell broke it in two
        import shlex
        unfit = os.path.join(self.tmp, "cfg-bad.toml")
        with open(unfit, "w") as f:
            f.write("[projects\n")
        os.environ["PAI_CONFIG"] = unfit
        code, out, err = self.core_new()
        line = [l for l in (out + err).splitlines() if "pai " in l and " init " in l and "--write" in l][0]
        argv = shlex.split(line[line.index("pai "):])
        self.assertEqual(argv[:4], ["pai", "--config", unfit, "init"], line)
        self.assertEqual(argv[argv.index("--memory") + 1], "Agent Inbox/R9-TEST", line)
        self.assertEqual(argv[argv.index("--inbox") + 1], "Agent Inbox", line)
        self.assertEqual(argv[-1], "--write")

    def test_an_unknown_placeholder_still_refuses(self):
        with open(self.prompt, "w", encoding="utf-8") as f:
            f.write(WORKER_PROMPT.replace("{{BRANCH}}", "{{NOPE}}"))
        code, out, err = self.new("--prompt", self.prompt)
        self.assertNotEqual(code, 0)
        self.assertIn("{{NOPE}}", out + err)


if __name__ == "__main__":
    unittest.main()
