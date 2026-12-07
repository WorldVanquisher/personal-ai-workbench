"""R7-RUL-003 (and Block B later): `pai round new --lanes LANES.toml` copies each lane's definition into ROUND.json
(`def`, `def_sha256`, `l2`) and the preview shows each lane's L2 target. Disposable repositories only (the
test_round_new fixture: the GitHub URL is rewritten to a local bare repository)."""
import contextlib
import io
import json
import os
import shutil
import subprocess
import sys
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from test_round_new import RoundFixture, git, needs_git, rnd  # noqa: E402
import lane_l2  # noqa: E402
import round_status  # noqa: E402

LANES = '''format = "pai-lanes/1"
round = "%s"
[defaults]
agent = "claude"
add_dirs = ["{handoff_dir}", "{work_dir}"]
overrides = ["Unattended: by recommendation."]
[lanes.alpha]
prefix = "R9-ALP"
goal = "alpha's goal"
items = "R9-ALP-001..R9-ALP-005"
scope.write = ["src/alpha/"]
checks = [["unit", "python3 -B -m unittest"]]
[lanes.beta]
prefix = "R9-BET"
agent = "codex"
goal = "beta's goal"
items = "R9-BET-001..R9-BET-005"
scope.write = ["src/beta/"]
'''


class L2Fixture(RoundFixture):
    def setUp(self):
        super().setUp()
        seed = os.path.join(self.tmp, "seed")
        with open(os.path.join(seed, "AGENTS.md"), "w") as f:
            f.write("# Rules\n- Never push.\n")
        git(seed, "add", "AGENTS.md")
        git(seed, "commit", "-q", "-m", "rules")
        git(seed, "push", "-q", self.bare, "main")
        self.base = git(seed, "rev-parse", "HEAD")
        git(self.repo, "fetch", "-q", "origin")

    def lanes_file(self, round_id="R9-TEST", where=None):
        path = where or os.path.join(self.tmp, "LANES.toml")
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w") as f:
            f.write(LANES % round_id)
        return path

    def round_json(self):
        return rnd.load_round(os.path.join(self.vault, "Agent Inbox", "R9-TEST", "ROUND.json"))


@needs_git
class NewWithLanes(L2Fixture):
    def test_round_new_records_each_lanes_def(self):
        path = self.lanes_file()
        code, out, err = self.new("--lanes", path, "--no-l2")
        self.assertEqual(code, 0, err + out)
        r = self.round_json()
        self.assertEqual([l["name"] for l in r["lanes"]], ["alpha", "beta"])  # the lanes come from LANES.toml
        a, b = r["lanes"]
        self.assertEqual(a["def"]["prefix"], "R9-ALP")
        self.assertEqual(a["def"]["agent"], "claude")
        self.assertEqual(a["def"]["overrides"], ["Unattended: by recommendation."])  # [defaults] merged
        self.assertEqual(b["def"]["agent"], "codex")
        self.assertEqual(a["def_sha256"], lane_l2.def_sha256(a["def"]))
        self.assertIsNone(a["l2"])  # --no-l2
        self.assertEqual(r["lanes_file"]["path"], path)
        self.assertEqual(len(r["lanes_file"]["sha256"]), 64)

    def test_preview_prints_each_lanes_target(self):
        code, out, err = self.new("--lanes", self.lanes_file(), write=False)
        self.assertEqual(code, 0, err + out)
        self.assertRegex(out, r"lane alpha .*\n\s+l2 claude -> CLAUDE\.local\.md \+ @AGENTS\.md  def [0-9a-f]{12}")
        self.assertRegex(out, r"lane beta .*\n\s+l2 codex  -> AGENTS\.override\.md \+ AGENTS\.md copy .*not verified by a "
                              r"real run")
        self.assertIn("lanes       %s" % self.lanes_file(), out)
        self.assertFalse(os.path.exists(os.path.join(self.vault, "Agent Inbox", "R9-TEST")))

    def test_the_round_folder_copy_is_found(self):
        self.lanes_file(where=os.path.join(self.vault, "Agent Inbox", "R9-TEST", "LANES.toml"))
        code, out, err = self.new(write=False)
        self.assertEqual(code, 0, err + out)
        self.assertIn("(found in the round folder)", out)
        self.assertIn("l2 codex ", out)

    def test_another_rounds_file_is_refused(self):
        code, out, err = self.new("--lanes", self.lanes_file("R9-OTHER"), write=False)
        self.assertEqual(code, 2)
        self.assertIn("is for round R9-OTHER, not R9-TEST", err)

    def test_a_lane_not_in_the_file_is_refused(self):
        code, out, err = self.new("--lanes", self.lanes_file(), "--lane", "gamma", write=False)
        self.assertEqual(code, 2)
        self.assertIn("defines no lane gamma", err)

    def test_a_bad_file_is_refused_with_every_problem(self):
        path = self.lanes_file()
        with open(path, "a") as f:
            f.write('[lanes.gamma]\nprefix = "R9-ALP"\ngoal = "g"\nitems = "x"\nscope.write = ["/abs"]\n')
        code, out, err = self.new("--lanes", path, write=False)
        self.assertEqual(code, 2)
        self.assertIn("prefix R9-ALP is also lanes.alpha's", err)
        self.assertIn("'/abs' is absolute", err)



def read_text(path):
    with open(path, encoding="utf-8") as f:
        return f.read()


@needs_git
class NewWritesL2(L2Fixture):
    def setUp(self):
        super().setUp()
        self.path = self.lanes_file()
        code, out, err = self.new("--lanes", self.path)
        self.out = out
        self.assertEqual(code, 0, err + out)
        self.r = self.round_json()
        self.a, self.b = self.r["lanes"]

    def test_round_new_writes_l2_for_each_lane(self):
        a, b = self.a, self.b
        self.assertTrue(read_text(os.path.join(a["worktree"], "CLAUDE.local.md")).startswith("@AGENTS.md\n"))
        override = read_text(os.path.join(b["worktree"], "AGENTS.override.md"))
        self.assertIn("- Never push.", override)  # the AGENTS.md copy
        for ln in (a, b):
            self.assertEqual(git(ln["worktree"], "status", "--porcelain"), "")
            self.assertEqual(ln["l2"]["def_sha256"], ln["def_sha256"])
            rec = json.loads(read_text(os.path.join(ln["work_dir"], "L2.json")))
            self.assertEqual((rec["format"], rec["lane"], rec["sha256"]), ("pai-lane-l2", ln["name"], ln["l2"]["sha256"]))
        self.assertEqual(a["l2"]["target"], "CLAUDE.local.md")
        self.assertEqual(b["l2"]["target"], "AGENTS.override.md")
        self.assertIn("  l2          alpha  wrote", self.out)
        self.assertEqual(lane_l2.check_l2(self.r, "alpha"), [])

    def test_rerun_changes_nothing(self):
        code, out, err = self.new("--lanes", self.path)
        self.assertEqual(code, 0, err + out)
        self.assertIn("  l2          alpha  unchanged", out)

    def test_status_shows_the_l2_column(self):
        rows = round_status.status(self.r, tmux=FakeTmux())
        self.assertEqual([x["l2"] for x in rows], ["ok", "ok"])
        with open(os.path.join(self.a["worktree"], "AGENTS.md"), "a") as f:
            f.write("- Also: no deploys.\n")
        rows = round_status.status(self.r, tmux=FakeTmux())
        self.assertEqual(rows[0]["l2"], "stale")
        text = round_status.render(self.r, rows)
        self.assertRegex(text, r"alpha .* l2 stale ")
        self.assertIn("L2 stale-l0: AGENTS.md changed", text)
        os.remove(os.path.join(self.b["worktree"], "AGENTS.override.md"))
        self.assertEqual(round_status.status(self.r, tmux=FakeTmux())[1]["l2"], "missing")

    def test_vault_lane_note_shows_l2(self):
        import round_vault
        with open(os.path.join(self.a["worktree"], "AGENTS.md"), "a") as f:
            f.write("- changed\n")
        rows = round_status.status(self.r, tmux=FakeTmux())
        fm, body = round_vault.lane_note(self.r, self.a, rows[0], None)
        self.assertIn("| L2 | stale（stale-l0） |", body)
        self.assertIn("L2 stale: pai round l2 alpha --write", fm["needs_owner_why"])

    def test_round_l2_check_and_write(self):
        rf = os.path.join(self.r["state_dir"], "ROUND.json")
        code, out, _ = self.run_round("l2", "alpha", "--check", "--round-file", rf)
        self.assertEqual((code, out.strip().split()[0]), (0, "ok"))
        with open(os.path.join(self.a["worktree"], "AGENTS.md"), "a") as f:
            f.write("- changed\n")
        code, out, _ = self.run_round("l2", "alpha", "--check", "--round-file", rf)
        self.assertEqual(code, 1)
        self.assertIn("stale-l0", out)
        code, out, _ = self.run_round("l2", "alpha", "--round-file", rf)  # preview
        self.assertEqual(code, 0, out)
        self.assertIn("(preview: add --write)", out)
        code, out, err = self.run_round("l2", "alpha", "--write", "--round-file", rf)
        self.assertEqual(code, 0, err + out)
        self.assertEqual(self.run_round("l2", "alpha", "--check", "--round-file", rf)[0], 0)
        self.assertNotEqual(self.round_json()["lanes"][0]["l2"]["l0_sha256"], self.a["l2"]["l0_sha256"])

    def test_lanes_toml_change_is_stale_def_then_rewritten(self):
        rf = os.path.join(self.r["state_dir"], "ROUND.json")
        with open(self.path, "a") as f:
            f.write('overrides = ["A new owner rule."]\n')  # lands in [lanes.beta]
        code, out, _ = self.run_round("l2", "beta", "--check", "--round-file", rf)
        self.assertEqual(code, 1)
        self.assertIn("stale-def", out)
        self.assertEqual(self.run_round("l2", "beta", "--write", "--round-file", rf)[0], 0)
        self.assertIn("A new owner rule.", read_text(os.path.join(self.b["worktree"], "AGENTS.override.md")))
        self.assertEqual(self.round_json()["lanes"][1]["def"]["overrides"], ["A new owner rule."])

    def test_removed_worktree_is_restored_by_new_and_l2(self):
        git(self.repo, "worktree", "remove", "--force", self.a["worktree"])
        self.assertEqual(lane_l2.check_l2(self.round_json(), "alpha")[0]["code"], "missing")
        code, out, err = self.new("--lanes", self.path)
        self.assertEqual(code, 0, err + out)
        self.assertTrue(os.path.isfile(os.path.join(self.a["worktree"], "CLAUDE.local.md")))
        self.assertEqual(lane_l2.check_l2(self.round_json(), "alpha"), [])

    def test_a_refused_lane_does_not_stop_the_others(self):
        shutil.rmtree(os.path.join(self.vault, "Agent Inbox", "R9-TEST"))
        git(self.repo, "worktree", "remove", "--force", self.a["worktree"])
        git(self.repo, "worktree", "remove", "--force", self.b["worktree"])
        git(self.repo, "worktree", "prune")
        os.makedirs(self.a["worktree"])
        git(self.repo, "worktree", "add", "-q", "--force", self.a["worktree"], self.a["branch"])
        with open(os.path.join(self.a["worktree"], "CLAUDE.local.md"), "w") as f:
            f.write("mine\n")
        code, out, err = self.new("--lanes", self.path)
        self.assertEqual(code, 1, err + out)
        self.assertIn("REFUSED     l2 alpha: lane alpha: not written: unmanaged", out)
        self.assertIn("  l2          beta  wrote", out)
        self.assertEqual(read_text(os.path.join(self.a["worktree"], "CLAUDE.local.md")), "mine\n")


class FakeTmux:
    bin = "tmux"

    def run(self, *a):
        return subprocess.CompletedProcess(a, 1, "", "no server")

    def has_session(self, name):
        return False


@needs_git
class WorktreeWebRound(L2Fixture):
    def test_round_flag_sets_the_round_for_the_rules_page(self):
        import refresh
        import wtweb
        self.assertEqual(self.new("--lanes", self.lanes_file())[0], 0)
        seen = {}
        real, old = wtweb.main, os.environ.get("PAI_ROUND")
        wtweb.main = lambda *a, **k: seen.setdefault("round", os.environ.get("PAI_ROUND")) and 0
        try:
            folder = os.path.join(self.vault, "Agent Inbox", "R9-TEST")
            self.assertEqual(refresh.main(["web", "--repo", self.repo, "--round", folder, "--no-browser"]), 0)
            self.assertEqual(seen["round"], os.path.join(folder, "ROUND.json"))
            err = io.StringIO()
            with contextlib.redirect_stderr(err):
                self.assertEqual(refresh.main(["web", "--round", os.path.join(self.tmp, "none.json")]), 2)
            self.assertIn("--round:", err.getvalue())
        finally:
            wtweb.main = real
            if old is None:
                os.environ.pop("PAI_ROUND", None)
            else:
                os.environ["PAI_ROUND"] = old



import test_round_launch as trl  # noqa: E402
from test_lane_l2 import repo_with, rr  # noqa: E402


@trl.needs_tmux
@needs_git
class LaunchL2(unittest.TestCase):
    """`pai round launch` for a lane with a definition: --add-dir from its add_dirs, refused while its L2 is stale."""
    setUp = trl.Launch.setUp
    kill_fakes = trl.Launch.kill_fakes
    jsonl = trl.Launch.jsonl
    wait_until = trl.Launch.wait_until

    def started(self, n=1, timeout=30.0):
        """The fake claude's starts. `launch` returns once the process shows under the pane, which can be before the
        fake has run far enough to write its record (a slow Python start on a busy machine): wait for it."""
        got = self.wait_until(lambda: len(self.jsonl("starts.jsonl")) >= n, timeout)
        rows = self.jsonl("starts.jsonl")
        self.assertTrue(got, "the fake claude wrote %d start record(s) in %gs, %d expected: %r" % (len(rows), timeout, n, rows))
        return rows

    def lane(self):
        t = os.path.join(self.tmp, "l2")
        os.makedirs(t)
        _, wt = repo_with({"AGENTS.md": "# r\n"}, t)
        r = rr(wt, t)
        ln = r["lanes"][0]
        ln.update(name="alpha", tmux_target="r9:alpha", session_name="W R9 alpha", prompt_file=None)
        ln["def"]["add_dirs"] = ["{handoff_dir}", "{work_dir}", "{state_dir}/x"]
        os.makedirs(ln["handoff_dir"])
        r.update(project="w", state_dir=os.path.join(t, "state"))
        lane_l2.write_l2(lane_l2.plan_l2(r, "alpha"))
        return r, ln

    def docs_lane(self):
        r, ln = self.lane()
        r["vault"] = os.path.join(self.tmp, "vault")
        library = os.path.join(r["vault"], "PAI", "prompts")
        os.makedirs(library)
        with open(os.path.join(library, "worker-base.md"), "w") as f:
            f.write("x\n")
        os.makedirs(r["state_dir"])
        return r, ln, library

    def test_round_docs_are_added_only_when_round_toml_says_so(self):  # a12 F2
        r, ln, library = self.docs_lane()
        for cfg in (None, {}, {"run": {"add_round_docs": False}}):
            lines = []
            self.assertEqual(trl.rl.launch(r, ln, False, False, 1.0, lines.append, tmux=self.tmux, cfg=cfg), 0, lines)
            command = [l for l in lines if l.startswith("  command")][0]
            self.assertNotIn(library, command)
            self.assertNotIn("--add-dir %s " % r["state_dir"], command + " ")
        lines = []
        cfg = {"run": {"add_round_docs": True}}
        self.assertEqual(trl.rl.launch(r, ln, True, False, 10.0, lines.append, tmux=self.tmux, cfg=cfg), 0, lines)
        argv = self.started()[0]["argv"]
        dirs = [argv[i + 1] for i, x in enumerate(argv) if x == "--add-dir"]
        self.assertEqual(dirs, [ln["handoff_dir"], ln["work_dir"], r["state_dir"], library])
        self.assertIn("add_round_docs", "\n".join(lines))
        settings = argv[argv.index("--settings") + 1]
        with open(settings) as f:  # the guard's writable folders do not grow
            self.assertNotIn("--extra %s " % r["state_dir"], f.read().replace('"', " "))

    def test_round_docs_without_the_guard_are_warned_and_a_bad_value_is_refused(self):  # a12 F2
        r, ln, library = self.docs_lane()
        lines = []
        cfg = {"run": {"add_round_docs": True}}
        self.assertEqual(trl.rl.launch(r, ln, False, False, 1.0, lines.append, tmux=self.tmux, cfg=cfg, guard=False), 0, lines)
        self.assertIn("WARNING", "\n".join(lines))
        for bad in ("yes", 1):
            with self.assertRaises(trl.rl.rnd.RoundError) as cm:
                trl.rl.launch(r, ln, False, False, 1.0, lines.append, tmux=self.tmux, cfg={"run": {"add_round_docs": bad}})
            self.assertIn("add_round_docs", str(cm.exception))

    def test_round_launch_passes_add_dir(self):
        r, ln = self.lane()
        self.assertEqual(lane_l2.l2_add_dirs(r, "alpha"), [ln["handoff_dir"], ln["work_dir"],
                                                           os.path.join(r["state_dir"], "x")])
        lines = []
        self.assertEqual(trl.rl.launch(r, ln, True, False, 10.0, lines.append, tmux=self.tmux), 0, lines)
        starts = self.started()
        self.assertEqual(starts[0]["argv"], ["--remote-control", "--name", "W R9 alpha", "--add-dir", ln["handoff_dir"],
                                             "--add-dir", ln["work_dir"],
                                             "--settings", os.path.join(ln["work_dir"], "guard-settings.json")])
        self.assertIn("does not exist; left out", "\n".join(lines))  # {state_dir}/x

    def test_round_launch_refuses_stale_l2(self):
        r, ln = self.lane()
        with open(os.path.join(ln["worktree"], "AGENTS.md"), "a") as f:
            f.write("- new\n")
        lines = []
        self.assertEqual(trl.rl.launch(r, ln, True, False, 10.0, lines.append, tmux=self.tmux), 1)
        self.assertIn("REFUSED: L2 stale-l0", "\n".join(lines))
        self.assertEqual(self.jsonl("starts.jsonl"), [])
        self.assertFalse(self.tmux.has_session("r9"))
        lines = []
        self.assertEqual(trl.rl.launch(r, ln, True, False, 10.0, lines.append, tmux=self.tmux, allow_stale_l2=True), 0)
        self.assertIn("ALLOWED  L2 stale-l0", "\n".join(lines))
        self.assertEqual(len(self.started()), 1)

    def test_a_pre_r7_lane_is_launched_without_l2_checks_but_with_its_two_folders(self):  # R7-RUL-029 (F10)
        lines = []
        self.assertEqual(trl.rl.launch(self.r, self.ln, False, False, 1.0, lines.append, tmux=self.tmux), 0)
        text = "\n".join(lines)
        self.assertNotIn("L2", text)
        self.assertIn("--add-dir %s" % self.ln["work_dir"], text)


@needs_git
class WorktreeInit(unittest.TestCase):
    def test_worktree_init_uses_plan_l2(self):
        import tempfile
        import refresh
        with tempfile.TemporaryDirectory() as t:
            repo, wt = repo_with({"AGENTS.md": "# r\n- Never push.\n", "src/x.py": "x = 1\n"}, t)
            git(repo, "remote", "add", "origin", repo)  # splitplan.ownership describes the repository against origin
            git(repo, "fetch", "-q", "origin")
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                code = refresh.main(["init", wt, "--goal", "the API", "--scope", "src", "--lane", "a",
                                     "--check", "unit=python3 -B -m unittest", "--target", "claude-local", "--write"])
            self.assertEqual(code, 0, out.getvalue())
            text = read_text(os.path.join(wt, "CLAUDE.local.md"))
            self.assertTrue(text.startswith("@AGENTS.md\n"))  # A2 R-1: no CLAUDE.md in this repository
            self.assertIn("<!-- pai:managed:begin pai-lane-l2/1 ", text)
            self.assertIn("Change only files under: `src/`. ", text)
            self.assertIn("`python3 -B -m unittest` (unit)", text)
            self.assertNotIn("Never push.", text)  # L0 is imported, not copied rule by rule (B2 §4)
            self.assertNotIn("Repository rules (inherited", text)
            self.assertEqual(git(wt, "status", "--porcelain"), "")
            import splitplan
            owned, _ = splitplan.ownership(repo)
            self.assertEqual((owned["src"]["lane"], owned["src"]["file"]), ("a", "CLAUDE.local.md"))
            with contextlib.redirect_stdout(io.StringIO()):  # the same inputs again: nothing changes
                self.assertEqual(refresh.main(["init", wt, "--goal", "the API", "--scope", "src", "--lane", "a",
                                               "--check", "unit=python3 -B -m unittest", "--target", "claude-local",
                                               "--write"]), 0)
            self.assertEqual(read_text(os.path.join(wt, "CLAUDE.local.md")), text)


if __name__ == "__main__":
    unittest.main()
