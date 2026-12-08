"""PAIR5-20261208 hlbatch: O11 `pai round launch L1 L2 ... --headless --detach --write` starts several lanes at once (all or
none to begin with), and O12 a headless run counts the tool calls claude was refused (guard, permission layer, classifier)
in its end summary, ROUND.json, partial report and `pai round wait`. Runs are made by the stand-in claude of
test_round_headless (no model, no network); every background run is ended by pid."""
import json
import os
import re
import signal
import stat
import subprocess
import sys
import time
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from test_round_headless import FAKE  # noqa: E402
from test_round_l2 import LANES, L2Fixture, read_text  # noqa: E402
from test_round_new import needs_git, rnd  # noqa: E402
import round_headless  # noqa: E402
import round_wait  # noqa: E402

GUARD = "PreToolUse:Bash hook blocking error: pai-swarm guard: `git push` is disabled for pai-swarm workers [Bash]"
PERM = "Permission to use Bash with command git apply --check /srv/x/SECRET-PATH.patch has been denied."
CLASSIFIER = "Action blocked by the auto mode classifier: it looks like a write outside the project"


@needs_git
@unittest.skipIf(os.name == "nt", "headless runs use POSIX process groups and file locks")
class Batch(L2Fixture):
    def setUp(self):
        super().setUp()
        path = os.path.join(self.tmp, "LANES.toml")
        with open(path, "w") as f:
            f.write((LANES % "R9-TEST").replace('agent = "codex"', 'agent = "claude"'))  # two claude lanes
        code, o, e = self.new("--lanes", path)
        self.assertEqual(code, 0, o + e)
        self.file = os.path.join(self.vault, "Agent Inbox", "R9-TEST", "ROUND.json")
        self.fake = os.path.join(self.tmp, "fake")
        os.makedirs(self.fake)
        prog = os.path.join(self.fake, "claude")
        with open(prog, "w") as f:
            f.write(FAKE % sys.executable)
        os.chmod(prog, os.stat(prog).st_mode | stat.S_IXUSR)
        env = mock.patch.dict(os.environ, {"PAI_ROUND_CLAUDE": prog, "FAKE_HEADLESS": self.fake,
                                           "PAI_ROUND_TMUX_SOCKET": os.path.join(self.tmp, "no-tmux.sock")})
        env.start()
        self.addCleanup(env.stop)
        mock.patch.object(round_wait, "POLL", 0.05).start()
        self.addCleanup(mock.patch.stopall)
        self.pids = []
        self.addCleanup(self.end_background)

    # ---- helpers ---------------------------------------------------------------------------------------------------------
    def lane(self, name="alpha"):
        return rnd.lane(rnd.load_round(self.file), name)

    def behave(self, **b):
        with open(os.path.join(self.fake, "behavior.json"), "w") as f:
            json.dump(b, f)

    def calls(self):
        p = os.path.join(self.fake, "calls.jsonl")
        return len(read_text(p).splitlines()) if os.path.exists(p) else 0

    def batch(self, *lanes, extra=("--detach",)):
        code, out, err = self.run_round("launch", *lanes, "--round-file", self.file, "--headless", "--max-budget-usd", "1",
                                        "--write", *extra)
        for m in re.finditer(r"detached pid (\d+)", out):
            self.pids.append(int(m.group(1)))
        return code, out, err

    def wait(self, *extra):
        return self.run_round("wait", "--round-file", self.file, *extra)

    def end_background(self):
        for pid in self.pids:
            try:
                os.kill(pid, signal.SIGTERM)
            except OSError:
                pass
        deadline = time.time() + 60
        for pid in self.pids:
            while time.time() < deadline and os.path.exists("/proc/%d" % pid):
                try:
                    os.waitpid(pid, os.WNOHANG)
                except ChildProcessError:
                    pass
                time.sleep(0.05)

    def nothing_started(self):
        self.assertEqual(self.calls(), 0)
        for n in ("alpha", "beta"):
            ln = self.lane(n)
            self.assertFalse(round_headless.running(ln))
            self.assertFalse(os.path.exists(round_headless.beat_path(ln)))
            self.assertEqual(ln.get("events") or [], [])
            folder = os.path.join(ln["work_dir"], "headless")
            self.assertEqual(os.listdir(folder) if os.path.isdir(folder) else [], [])  # no .detach.log, no output

    # ---- O12 ---------------------------------------------------------------------------------------------------------------
    def test_the_three_kinds_of_refusal_are_counted_and_reported_everywhere(self):
        self.behave(refusals=[GUARD, PERM, CLASSIFIER, GUARD], not_refused="a doc says pai-swarm guard: and has been denied")
        code, out, err = self.run_round("launch", "alpha", "--round-file", self.file, "--headless", "--max-budget-usd", "1", "--write")
        self.assertEqual((code, err), (0, ""), out)
        self.assertIn("  refused  guard 2, permission 1, classifier 1", out)
        listed = [x for x in out.splitlines() if re.match(r"^           \d\. ", x)]
        self.assertEqual(len(listed), 3)  # the first 3 of 4
        self.assertTrue(listed[0].split(". ", 1)[1].startswith("guard: "))
        self.assertIn("permission: Permission to use Bash has been denied", listed[1])
        self.assertTrue(listed[2].split(". ", 1)[1].startswith("classifier: "))
        for secret in ("SECRET-COMMAND", "SECRET-PATH", "git apply"):
            self.assertNotIn(secret, out)  # the refusal text only, not the command
        ev = self.lane()["events"][-1]
        self.assertEqual({k: ev["refused"][k] for k in ("guard", "permission", "classifier")},
                         {"guard": 2, "permission": 1, "classifier": 1})
        self.assertEqual(ev["refused"]["first"], [x.split(". ", 1)[1].strip() for x in listed])
        code, wout, err = self.wait("alpha")
        self.assertEqual(code, 0, wout + err)
        self.assertIn("  refused  guard 2, permission 1, classifier 1", wout)
        self.assertEqual([x for x in wout.splitlines() if x.startswith("  refused") or re.match(r"^           \d\. ", x)],
                         [x for x in out.splitlines() if x.startswith("  refused") or re.match(r"^           \d\. ", x)])

    def test_no_refusal_is_written_as_zero_and_an_old_record_has_no_line(self):
        code, out, err = self.run_round("launch", "alpha", "--round-file", self.file, "--headless", "--max-budget-usd", "1", "--write")
        self.assertEqual(code, 0, out + err)
        self.assertIn("  refused  guard 0, permission 0, classifier 0\n", out)
        self.assertEqual(self.lane()["events"][-1]["refused"], {"guard": 0, "permission": 0, "classifier": 0, "first": []})
        self.assertIn("  refused  guard 0, permission 0, classifier 0", self.wait("alpha")[1])
        self.assertEqual(round_headless.refused_lines(None), [])  # a record made before the count: nothing is invented

    def test_a_reason_is_cut_at_120_characters_and_a_key_like_text_is_not_kept(self):
        long = "pai-swarm guard: " + "word " * 60
        keyed = "pai-swarm guard: bad value sk-abcdef1234567890ABCDEF and API_KEY=hunter2hunter2 and " + "A1b2C3d4" * 6
        self.behave(refusals=[long, keyed])
        code, out, err = self.run_round("launch", "alpha", "--round-file", self.file, "--headless", "--max-budget-usd", "1", "--write")
        self.assertEqual(code, 0, out + err)
        first = self.lane()["events"][-1]["refused"]["first"]
        self.assertEqual(first[0], ("guard: " + "word " * 60)[:len("guard: ") + 120])
        for bad in ("sk-abcdef", "hunter2", "A1b2C3d4A1b2"):
            self.assertNotIn(bad, first[1])
            self.assertNotIn(bad, out)
        self.assertIn("[redacted]", first[1])
        self.assertTrue(all(len(x) <= len("classifier: ") + 120 for x in first))

    def test_a_timeout_names_the_refusals_in_the_partial_report(self):
        self.behave(refusals=[GUARD, PERM], sleep=30)
        code, out, err = self.run_round("launch", "alpha", "--round-file", self.file, "--headless", "--max-budget-usd", "1", "--write",
                                        "--timeout", "2", "--grace", "1")
        self.assertEqual(code, 1, out + err)
        ev = self.lane()["events"][-1]
        text = read_text(ev["partial"])
        self.assertIn("## Refused tool calls", text)
        self.assertIn("refused  guard 1, permission 1, classifier 0", text)
        self.assertNotIn("SECRET-COMMAND", text)
        self.assertEqual(ev["refused"]["guard"], 1)
        self.assertIn("refused  guard 1, permission 1, classifier 0", out)

    def test_refusal_counting_reads_only_error_results_and_survives_bad_lines(self):
        lines = ["", "not json", "[1]", '{"type": "user", "message": 5}', '{"type":"user","message":{"content":[7, {"type":"tool_result"}]}}',
                 json.dumps({"type": "user", "message": {"content": [{"type": "tool_result", "is_error": True,
                                                                        "content": [{"type": "text", "text": CLASSIFIER}]}]}})]
        got = round_headless.refusals_in(lines)
        self.assertEqual((got["guard"], got["permission"], got["classifier"]), (0, 0, 1))
        self.assertEqual(round_headless.refusals_in("")["first"], [])


if __name__ == "__main__":
    unittest.main()
