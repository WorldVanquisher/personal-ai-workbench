"""R7 fix lane: `pai status` and `pai logs` tell the truth (F2, F6, F7), the local completion
path of task notes (F8, F3), and the pure helpers behind them.

Pure parts: swarm/panes.py (strip_dim, squeeze, last_reply) and workbench.flag_dialogs with a
scripted tmux. End to end: the fake Claude of the launcher tests on the test's own tmux server;
a dialog is painted onto its pane by writing to the pane's tty, as the real UI would."""
import json
import os
import subprocess
import sys
import tempfile
import time
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import helpers  # noqa: E402
from helpers import git, commit  # noqa: E402
from test_workbench import WB, needs_311  # noqa: E402

sys.path.insert(0, helpers.SWARM)
import panes  # noqa: E402
import workbench  # noqa: E402

FIXTURES = os.path.join(helpers.HERE, "fixtures", "round_screens")
PERMISSION = ("\x1b[H\x1b[2J" + "Edit file\n  swarm/x.py\n\nDo you want to make this edit to x.py?\n"
              "❯ 1. Yes\n  2. Yes, allow all edits during this session\n  3. No\n\nEsc to cancel\n")
DIM_SUGGESTION = "\x1b[H\x1b[2J" + "❯ \x1b[2mgit log --stat -1\x1b[0m\n"


class Strip(unittest.TestCase):
    def test_dim_text_is_removed_and_plain_text_kept(self):  # F7
        screen = "answer line\n\x1b[39m❯ \x1b[2mgit log --stat -1\x1b[0m\ntyped \x1b[2mgrey\x1b[22m plain\n"
        out = panes.strip_dim(screen).split("\n")
        self.assertEqual(out[0], "answer line")
        self.assertNotIn("git log", out[1])
        self.assertEqual(out[2], "typed  plain")
        self.assertNotIn("\x1b", panes.strip_dim(screen))

    def test_dim_state_ends_at_reset_and_survives_other_colours(self):
        out = panes.strip_dim("a\x1b[2mb\x1b[38;5;2mc\x1b[0md")
        self.assertEqual(out, "ad", "a colour change does not end dim; 0 does")
        self.assertEqual(panes.strip_dim("\x1b[2;38;5;246mx\x1b[22my"), "y", "38;5;N takes its own argument")

    def test_mark_keeps_the_grey_text_but_labels_it(self):
        out = panes.strip_dim("ok\n❯ \x1b[2msuggested\x1b[0m", mark="[grey] ").split("\n")
        self.assertEqual(out, ["ok", "[grey] ❯ suggested"])

    def test_the_real_capture_loses_its_suggestion(self):  # real capture 2.1.330 (fixtures/round_screens)
        with open(os.path.join(FIXTURES, "real-ansi-dim-suggestion-2.1.330.txt"), encoding="utf-8") as f:
            raw = f.read()
        self.assertIn("D-DOC-5", raw)
        out = panes.strip_dim(raw)
        self.assertNotIn("D-DOC-5", out, "the dim suggestion is not shown as if it were typed")
        self.assertIn("auto mode on", out)

    def test_squeeze_drops_blank_lines_and_takes_the_tail(self):
        self.assertEqual(panes.squeeze("a\n\n \nb\n\nc\n", 2), ["b", "c"])
        self.assertEqual(panes.squeeze("a\n\nb", 0), ["a", "b"])


class Transcript(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="pai-fix-")
        self.addCleanup(subprocess.run, ["rm", "-rf", self.tmp])
        self.wt = os.path.join(self.tmp, "wt")
        os.makedirs(self.wt)
        slug = "".join(c if c.isascii() and c.isalnum() else "-" for c in os.path.realpath(self.wt))
        self.dir = os.path.join(self.tmp, "claude", "projects", slug)
        os.makedirs(self.dir)
        self.cfg = os.path.join(self.tmp, "claude")

    def write(self, name, rows, mtime=None):
        path = os.path.join(self.dir, name)
        with open(path, "w") as f:
            for r in rows:
                f.write((r if isinstance(r, str) else json.dumps(r)) + "\n")
        if mtime:
            os.utime(path, (mtime, mtime))
        return path

    @staticmethod
    def assistant(*blocks, ts="2026-11-23T10:00:00.000Z"):
        return {"type": "assistant", "timestamp": ts, "message": {"role": "assistant", "content": list(blocks)}}

    def test_the_last_assistant_text_wins_over_later_tool_and_user_lines(self):  # F6
        self.write("s.jsonl", [
            self.assistant({"type": "text", "text": "first"}),
            self.assistant({"type": "text", "text": "the answer\nline two"}, {"type": "tool_use", "name": "Bash"},
                           ts="2026-11-23T10:05:00.000Z"),
            self.assistant({"type": "thinking", "thinking": "hmm"}, {"type": "tool_use", "name": "Read"}),
            {"type": "user", "message": {"role": "user", "content": "go on"}},
            "not json at all"])
        r = panes.last_reply(self.cfg, self.wt)
        self.assertEqual(r["text"], "the answer\nline two")
        self.assertEqual(r["at"], "2026-11-23T10:05:00.000Z")

    def test_a_named_session_beats_a_newer_file_of_the_same_folder(self):
        self.write("old.jsonl", [self.assistant({"type": "text", "text": "mine"})], mtime=time.time() - 100)
        self.write("new.jsonl", [self.assistant({"type": "text", "text": "someone else's"})])
        self.assertEqual(panes.last_reply(self.cfg, self.wt, "old")["text"], "mine")
        self.assertEqual(panes.last_reply(self.cfg, self.wt)["text"], "someone else's", "no id: the newest file")

    def test_nothing_found_is_none(self):
        self.assertIsNone(panes.last_reply(self.cfg, self.wt))
        self.write("s.jsonl", [{"type": "user", "message": {"role": "user", "content": "hi"}}])
        self.assertIsNone(panes.last_reply(self.cfg, self.wt))
        self.assertIsNone(panes.last_reply(None, self.wt))
        self.assertIsNone(panes.last_reply(os.path.join(self.tmp, "absent"), self.wt))


class FakeTmux:
    bin = "tmux"

    def __init__(self, screen):
        self.screen = screen

    def run(self, *args):
        return subprocess.CompletedProcess(args, 0, self.screen, "")


class FakeWorker:
    def __init__(self, agent="claude"):
        self.agent = agent


class FakeRun:
    def worker(self, lane):
        return FakeWorker()


def row(**kw):
    r = {"lane": "a", "phase": "running", "process": {"state": "running"}, "tmux": {"pane_id": "%1"},
         "input": {"ready": False, "evidence": "Claude's session record for this process says busy"},
         "dispatch": {"state": "delivered"}}
    r.update(kw)
    return r


class Dialogs(unittest.TestCase):
    def test_a_permission_dialog_on_screen_blocks_the_lane(self):  # F2
        rows = workbench.flag_dialogs(FakeRun(), [row()], FakeTmux(PERMISSION))
        self.assertEqual((rows[0]["phase"], rows[0]["dialog"]), ("blocked-on-dialog", "permission"))
        self.assertFalse(rows[0]["input"]["ready"])
        lc = workbench._dialog_lifecycle(lambda r, m=None: self.fail("not asked"))(rows[0], None)
        self.assertEqual((lc["state"], lc["attention"], lc["delivered"]), ("not-accepting-input", True, True))
        self.assertIn("permission", lc["why"])

    def test_claudes_own_record_waiting_for_something_counts_too(self):
        r = row(input={"ready": False, "evidence": "Claude's session record for this process says waiting "
                                                   "(waiting for permission prompt)"})
        rows = workbench.flag_dialogs(FakeRun(), [r], FakeTmux("plain screen\n"))
        self.assertEqual((rows[0]["phase"], rows[0]["dialog"]), ("blocked-on-dialog", "permission prompt"))

    def test_a_quoted_dialog_above_an_input_box_is_not_one(self):  # same rule as pai round status
        with open(os.path.join(FIXTURES, "synthetic-quoted-in-transcript.txt"), encoding="utf-8") as f:
            screen = f.read()
        rows = workbench.flag_dialogs(FakeRun(), [row()], FakeTmux(screen))
        self.assertEqual(rows[0]["phase"], "running")
        self.assertNotIn("dialog", rows[0])

    def test_other_phases_and_agents_are_left_alone(self):
        rows = workbench.flag_dialogs(FakeRun(), [row(phase="waiting-for-trust")], FakeTmux(PERMISSION))
        self.assertEqual(rows[0]["phase"], "waiting-for-trust")
        rows = workbench.flag_dialogs(FakeRun(), [row(process={"state": "exited"})], FakeTmux(PERMISSION))
        self.assertNotIn("dialog", rows[0])


@helpers.needs_tmux
@needs_311
class EndToEnd(WB):
    def setUp(self):
        super().setUp()
        self.note("task-a", priority=9)
        self.env["PAI_DISPATCH_SETTLE"] = helpers.FAKE_SETTLE
        self.init()
        p = self.pai("run", "--workers", "1", "--agent", "claude", "--yes", "--wait", "8")
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)

    def paint(self, text):
        tty = self.tmux("display-message", "-p", "-t", self.pane("a"), "#{pane_tty}").stdout.strip()
        with open(tty, "w") as f:
            f.write(text)
        time.sleep(0.4)

    def test_status_reports_a_delivered_lane_in_a_permission_dialog_as_needing_a_person(self):  # F2
        d, code = self.json_status()
        self.assertEqual(code, 0, "a healthy delivered lane is still fine")
        self.paint(PERMISSION)
        p = self.pai("status")
        self.assertEqual(p.returncode, 1, p.stdout + p.stderr)
        self.assertIn("blocked on a dialog", p.stdout)
        self.assertIn("not-accepting-input", p.stdout)
        d, code = self.json_status()
        a = d["lanes"][0]
        self.assertEqual((code, d["ok"], a["phase"], a["dialog"]), (1, False, "blocked-on-dialog", "permission"))
        self.assertEqual((a["lifecycle"]["state"], a["lifecycle"]["attention"]), ("not-accepting-input", True))
        self.assertEqual(d["summary"]["attention"], ["a"])

    def json_status(self):
        p = self.pai("status", "--json")
        return json.loads(p.stdout), p.returncode

    def transcript_dir(self):
        root = os.path.join(self.cfg, "projects")
        return os.path.join(root, os.listdir(root)[0])

    def test_logs_prints_the_last_reply_from_claudes_transcript(self):  # F6
        path = os.path.join(self.transcript_dir(), next(f for f in os.listdir(self.transcript_dir()) if f.endswith(".jsonl")))
        with open(path, "a") as f:
            f.write(json.dumps(Transcript.assistant({"type": "text", "text": "Done.\nHandoff: cp-A sealed."})) + "\n")
        p = self.pai("logs", "a", "--tail", "40")
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertIn("Handoff: cp-A sealed.", p.stdout)
        self.assertIn("last reply in Claude's own transcript", p.stdout)
        self.assertNotIn("fake claude ready", p.stdout, "the answer, not the screen")
        p = self.pai("logs", "a", "--screen")
        self.assertIn("fake claude ready", p.stdout)
        self.assertNotIn("Handoff: cp-A", p.stdout)

    def test_logs_tail_cuts_the_reply_and_says_so(self):  # self-review: the --tail branch of the transcript path
        path = os.path.join(self.transcript_dir(), next(f for f in os.listdir(self.transcript_dir()) if f.endswith(".jsonl")))
        with open(path, "a") as f:
            f.write(json.dumps(Transcript.assistant({"type": "text", "text": "\n".join("line %d" % i for i in range(10))})) + "\n")
        p = self.pai("logs", "a", "--tail", "3")
        self.assertIn("last 3 of 10 lines", p.stdout)
        self.assertEqual([l for l in p.stdout.splitlines() if l.startswith("line ")], ["line 7", "line 8", "line 9"])

    def test_logs_falls_back_to_the_screen_without_blank_lines_or_grey_suggestions(self):  # F6, F7
        self.paint(DIM_SUGGESTION)
        p = self.pai("logs", "a")
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertNotIn("git log --stat", p.stdout, "a grey suggestion is not printed as if typed")
        self.assertNotIn("\x1b", p.stdout)
        self.assertTrue(all(l.strip() for l in p.stdout.splitlines()), "no blank lines")
        self.assertIn("fake claude ready", p.stdout)


def front(path):
    import notes
    with open(path, encoding="utf-8") as f:
        return notes.parse(f.read())[0]


@helpers.needs_tmux
@needs_311
class LocalCompletion(WB):
    """F8 and F3: a task can be finished and the lane can move on with no GitHub pull request."""

    def setUp(self):
        super().setUp()
        self.note("first", priority=9)
        self.note("second", priority=1)
        self.env["PAI_DISPATCH_SETTLE"] = helpers.FAKE_SETTLE
        self.init()
        self.assert_ok(self.pai("run", "--workers", "1", "--agent", "codex", "--yes", "--wait", "4"))
        self.run_id = json.loads(self.pai("status", "--json").stdout)["run_id"]
        self.wt = os.path.join(self.root, "a")
        self.branch = "pai/%s/a" % self.run_id

    def path(self, name):
        return os.path.join(self.tasks, name + ".md")

    def test_cleanup_apply_marks_the_note_of_a_stopped_worker_stopped(self):  # F8
        self.assertEqual(front(self.path("first"))["status"], "running")
        p = self.pai("cleanup", "--lane", "a")
        self.assertEqual(front(self.path("first"))["status"], "running", "a preview changes nothing")
        p = self.pai("cleanup", "--lane", "a", "--apply", "--stop-running")
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        meta = front(self.path("first"))
        self.assertEqual((meta["status"], meta["stopped_by"]), ("stopped", "pai cleanup"), p.stdout)
        self.assertIn("running -> stopped", p.stdout)
        self.assertEqual(front(self.path("second"))["status"], "todo", "other notes are not touched")
        again = self.pai("cleanup", "--lane", "a", "--apply")
        self.assertEqual(front(self.path("first"))["status"], "stopped")
        self.assertNotIn("running -> stopped", again.stdout)

    def test_cleanup_leaves_a_note_that_is_another_runs_or_lanes(self):  # self-review: the guard of mark_stopped_notes
        import notes
        notes.Task(self.path("first")).update(meta={"rc_run": "some-other-run"})
        self.assertEqual(self.pai("cleanup", "--lane", "a", "--apply", "--stop-running").returncode, 0)
        self.assertEqual(front(self.path("first"))["status"], "running", "not this run's note: not touched")

    def test_task_done_is_the_owners_word(self):  # F8
        p = self.pai("task", "done", "second")
        self.assertEqual(p.returncode, 1, "a todo note has no worker; there is nothing to confirm")
        self.assertEqual(front(self.path("second"))["status"], "todo")
        p = self.pai("task", "done", "nope")
        self.assertEqual(p.returncode, 2, p.stdout + p.stderr)
        p = self.pai("task", "done", "first")
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        meta = front(self.path("first"))
        self.assertEqual((meta["status"], meta["done_by"], meta["done_from"]), ("done", "owner", "running"))
        self.assertTrue(meta["done_at"].endswith("Z"))
        self.assertIn("pai cleanup --apply --stop-running", p.stdout, "it was still running: say so")
        again = self.pai("task", "done", "first.md")
        self.assertEqual(again.returncode, 0)
        self.assertIn("already done", again.stdout)

    def test_task_done_takes_a_note_whose_name_is_not_lower_case(self):  # self-review: imported notes keep their names
        self.note("Imported_Note.v2", status="running")
        self.assertEqual(self.pai("task", "done", "Imported_Note.v2").returncode, 0)
        self.assertEqual(front(self.path("Imported_Note.v2"))["status"], "done")
        for bad in ("../first", ".hidden", "sub/first"):
            p = self.pai("task", "done", bad)
            self.assertEqual(p.returncode, 2, bad)
        self.assertEqual(front(self.path("first"))["status"], "running")

    def test_next_needs_github_unless_the_owner_confirms_a_merge_git_can_see(self):  # F3
        tip = commit(self.wt, "x.txt", "x\n", "feat: x")
        for extra in ((), ("--confirm-merged",)):
            p = self.pai("next", "a", "--wait", "2", *extra)
            self.assertEqual(p.returncode, 1, p.stdout)
            self.assertEqual(git(self.wt, "symbolic-ref", "--short", "HEAD"), self.branch)
        self.assertIn("is not in main", p.stdout, "the owner's word alone is not enough: git must agree")
        git(self.repo, "merge", "-q", "--no-ff", "-m", "merge a", self.branch)
        p = self.pai("next", "a", "--wait", "2")
        self.assertEqual(p.returncode, 1, "without the flag the answer is still GitHub's")
        p = self.pai("next", "a", "--confirm-merged", "--dry-run")
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        self.assertIn("local merge into main (confirmed by you)", p.stdout)
        self.assertEqual(git(self.wt, "symbolic-ref", "--short", "HEAD"), self.branch, "--dry-run changes nothing")
        p = self.pai("next", "a", "--confirm-merged", "--wait", "4")
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        self.assertEqual(git(self.wt, "symbolic-ref", "--short", "HEAD"), self.branch + "-2", p.stdout)
        meta = front(self.path("first"))
        self.assertEqual(meta["status"], "done")
        self.assertIn("local merge into main", meta["pr"])
        self.assertEqual(front(self.path("second"))["status"], "running")
        self.assertEqual(git(self.wt, "merge-base", "--is-ancestor", tip, "HEAD", check=False) is not None, True)

    def test_a_squash_merge_is_confirmed_with_task_done(self):  # F3
        commit(self.wt, "x.txt", "x\n", "feat: x")
        commit(self.repo, "squash.txt", "x\n", "feat: x (squashed by hand)")  # main gets a different commit
        p = self.pai("next", "a", "--confirm-merged", "--wait", "2")
        self.assertEqual(p.returncode, 1, p.stdout)
        self.assertIn("pai task done", p.stdout)
        self.assert_ok(self.pai("task", "done", "first"))
        p = self.pai("next", "a", "--confirm-merged", "--wait", "4")
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        self.assertIn("confirmed by you: `pai task done first`", p.stdout)
        self.assertEqual(git(self.wt, "symbolic-ref", "--short", "HEAD"), self.branch + "-2")


@helpers.needs_tmux
@needs_311
class RunFlow(WB):
    """F1/A6 add-dir, F5 guard, A5 trust: the `pai run` flow with the fake Claude."""

    def start(self, *extra, env=None, behavior=None):
        self.note("task-a", priority=9)
        self.env["PAI_DISPATCH_SETTLE"] = helpers.FAKE_SETTLE
        if behavior:
            self.behavior(**behavior)
        self.init()
        return self.pai("run", "--workers", "1", "--agent", "claude", "--yes", "--wait", "6", *extra, env=env)

    def argv(self):
        return self.starts(wait_for=1)[0]["argv"]

    @staticmethod
    def values(argv, flag):
        return [argv[i + 1] for i, x in enumerate(argv) if x == flag]

    def test_a_lane_gets_the_task_notes_folder_and_the_configured_folders(self):  # F1, A6
        extra = os.path.join(self.tmp, "frontend-open")
        os.makedirs(extra)
        p = self.start("--add-dir", extra, "--add-dir", os.path.join(self.tmp, "absent"),
                       env={"PAI_RUN_ADD_DIRS": os.path.join(self.tmp, "second") + os.pathsep + extra})
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        dirs = self.values(self.argv(), "--add-dir")
        self.assertEqual(dirs, [os.path.realpath(self.tasks), os.path.realpath(extra)],
                         "the notes folder first, then the others that exist, each once")

    def test_without_extra_folders_only_the_notes_folder_is_added(self):
        self.assertEqual(self.start().returncode, 0)
        self.assertEqual(self.values(self.argv(), "--add-dir"), [os.path.realpath(self.tasks)])

    def test_a_remote_control_lane_runs_under_the_guard_and_status_says_so(self):  # F5
        p = self.start()
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        argv = self.argv()
        (settings,) = self.values(argv, "--settings")
        with open(settings) as f:
            cfg = json.load(f)
        hooks = [h["hooks"][0]["command"] for h in cfg["hooks"]["PreToolUse"]]
        self.assertTrue(all("guard.py" in h for h in hooks), hooks)
        self.assertIn("--root %s" % os.path.join(self.root, "a"), hooks[0].replace("'", ""))
        shim = os.path.join(os.path.dirname(settings), "bin", "git")
        self.assertTrue(os.access(shim, os.X_OK), "git and gh shims are written beside the settings")
        d, _ = self.status_json()
        self.assertEqual(d["lanes"][0]["guard"]["state"], "on")
        self.assertIn("guard     on:", self.pai("status").stdout)

    def test_an_old_claude_is_not_started_under_the_guard(self):  # PAIR47 P46CA-002
        p = self.start(env={"FAKE_CLAUDE_VERSION": "2.1.294 (Claude Code)"})
        self.assertNotEqual(p.returncode, 0, p.stdout + p.stderr)
        self.assertIn("Claude Code 2.1.294 is too old", p.stdout + p.stderr)
        self.assertIn("2.1.295 or newer", p.stdout + p.stderr)
        self.assertEqual(self.starts(), [])

    def test_an_old_claude_is_not_started_by_a_rollover(self):  # PAIR47 review of P46CA-002: `pai next` starts lanes too
        self.note("task-b", priority=1)
        self.start(behavior={"exit_once": {"a": 0}})  # the first claude ends at once: the rollover has to start one
        self.assertEqual(len(self.starts(wait_for=1)), 1)
        run_id = json.loads(self.pai("status", "--json").stdout)["run_id"]
        branch = "pai/%s/a" % run_id
        commit(os.path.join(self.root, "a"), "x.txt", "x\n", "feat: x")
        git(self.repo, "merge", "-q", "--no-ff", "-m", "merge a", branch)
        p = self.pai("next", "a", "--confirm-merged", "--wait", "4", env={"FAKE_CLAUDE_VERSION": "2.1.294 (Claude Code)"})
        self.assertNotEqual(p.returncode, 0, p.stdout + p.stderr)
        self.assertIn("Claude Code 2.1.294 is too old", p.stdout + p.stderr)
        self.assertIn("2.1.295 or newer", p.stdout + p.stderr)
        time.sleep(1.0)
        self.assertEqual(len(self.starts()), 1, "the old claude must not be started for the next task")

    def test_a_rollover_refused_for_an_old_claude_changes_nothing(self):  # PAIR48 P48A-002: ask first, then switch and mark
        self.note("task-b", priority=1)
        self.start(behavior={"exit_once": {"a": 0}})
        self.assertEqual(len(self.starts(wait_for=1)), 1)
        run_id = json.loads(self.pai("status", "--json").stdout)["run_id"]
        commit(os.path.join(self.root, "a"), "x.txt", "x\n", "feat: x")
        git(self.repo, "merge", "-q", "--no-ff", "-m", "merge a", "pai/%s/a" % run_id)

        def state():
            notes = {}
            for name in sorted(os.listdir(self.tasks)):
                with open(os.path.join(self.tasks, name), encoding="utf-8") as f:
                    notes[name] = f.read()
            return (git(os.path.join(self.root, "a"), "symbolic-ref", "--short", "HEAD"),
                    git(self.repo, "for-each-ref", "--format=%(refname)", "refs/heads"), notes)
        before = state()
        old = {"FAKE_CLAUDE_VERSION": "2.1.294 (Claude Code)"}
        for extra in (("--dry-run",), ("--wait", "3")):
            p = self.pai("next", "a", "--confirm-merged", *extra, env=old)
            self.assertNotEqual(p.returncode, 0, p.stdout + p.stderr)
            self.assertIn("Claude Code 2.1.294 is too old", p.stdout + p.stderr)
            self.assertIn("NOT ROLLED OVER", p.stdout + p.stderr)
            self.assertEqual(state(), before, "a refused rollover must leave the branch, the branches and the notes as they were")
        self.assertEqual(len(self.starts()), 1)
        p = self.pai("next", "a", "--confirm-merged", "--wait", "3")  # after the update it rolls over as usual
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        self.assertNotEqual(state(), before)

    def test_the_hook_a_remote_control_lane_was_started_with_blocks_a_git_commit(self):  # PN-004 (F5)
        self.assertEqual(self.start().returncode, 0)
        (settings,) = self.values(self.argv(), "--settings")
        with open(settings) as f:
            hooks = [h["hooks"][0]["command"] for h in json.load(f)["hooks"]["PreToolUse"]]
        wt = os.path.join(self.root, "a")

        def run(cmd, tool_input):
            return subprocess.run(cmd, shell=True, input=json.dumps({"tool_name": "x", "tool_input": tool_input, "cwd": wt}),
                                  capture_output=True, text=True, timeout=30).returncode
        self.assertEqual(run(hooks[0], {"command": "git commit -m x"}), 2)
        self.assertEqual(run(hooks[0], {"command": "git status"}), 0)
        self.assertEqual(run(hooks[1], {"file_path": os.path.join(wt, "src", "x.py")}), 0)
        self.assertEqual(run(hooks[1], {"file_path": os.path.join(wt, ".git", "config")}), 2)

    def test_no_guard_is_visible_in_status(self):
        p = self.start("--no-guard")
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        self.assertEqual(self.values(self.argv(), "--settings"), [])
        d, _ = self.status_json()
        self.assertEqual(d["lanes"][0]["guard"]["state"], "off")
        self.assertIn("--no-guard", d["lanes"][0]["guard"]["evidence"])

    def test_a_run_made_before_the_guard_says_so(self):  # self-review: the manifest has no `guard` key
        self.assertEqual(self.start().returncode, 0)
        mf = os.path.join(self.home, "workbench", "runs", "repo", self.status_json()[0]["run_id"], "manifest.json")
        with open(mf) as f:
            d = json.load(f)
        d.pop("guard")
        with open(mf, "w") as f:
            json.dump(d, f)
        guard = self.status_json()[0]["lanes"][0]["guard"]
        self.assertEqual(guard["state"], "on", "what the running process was started with is the evidence, not the manifest")
        self.tmux("kill-window", "-t", self.pane("a"))
        self.assertEqual(self.pai("resume", "--wait", "3").returncode, 0)
        guard = self.status_json()[0]["lanes"][0]["guard"]
        self.assertEqual(guard["state"], "off")
        self.assertIn("before the guard", guard["evidence"])

    def test_the_notes_paths_scope_the_guard(self):
        self.note("task-a", priority=9, extra="paths: [src/api]\n")
        self.env["PAI_DISPATCH_SETTLE"] = helpers.FAKE_SETTLE
        self.init()
        self.assertEqual(self.pai("run", "--workers", "1", "--agent", "claude", "--yes", "--wait", "6").returncode, 0)
        with open(self.values(self.argv(), "--settings")[0]) as f:
            cmd = json.load(f)["hooks"]["PreToolUse"][0]["hooks"][0]["command"]
        self.assertIn("--allow src/api", cmd)

    def status_json(self):
        p = self.pai("status", "--json")
        return json.loads(p.stdout), p.returncode

    def test_status_tells_the_owner_the_exact_command_for_a_trust_box(self):  # A5
        p = self.start(behavior={"trust": ["a"]})
        d, code = self.status_json()
        a = d["lanes"][0]
        self.assertEqual((code, a["phase"], a["lifecycle"]["state"], a["lifecycle"]["attention"]),
                         (1, "waiting-for-trust", "waiting-for-trust", True))
        text = self.pai("status")
        self.assertEqual(text.returncode, 1)
        self.assertIn("pai attach a --run %s" % d["run_id"], text.stdout)
        self.assertIn("pai trust --run %s" % d["run_id"], text.stdout, "the command that walks every prompt, with its run")
        self.assertIn("never answers", text.stdout)
        self.assertEqual(self.received(), [], "nothing was typed into the box")

    def test_trust_without_a_terminal_names_the_command_to_run_instead_of_opening_tmux(self):  # A5
        self.start(behavior={"trust": ["a"]})
        p = self.pai("trust")
        self.assertEqual(p.returncode, 1, p.stdout + p.stderr)
        self.assertIn("Not a terminal", p.stdout)
        self.assertIn("pai attach a", p.stdout)
        self.assertEqual(self.received(), [])


if __name__ == "__main__":
    unittest.main()
