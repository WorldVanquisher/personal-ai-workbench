"""NIGHT-20261207 W1: a headless run asks claude for stream-json (the NAS runner's arguments) and the partial report of a
run that was ended says what claude had done. Stand-in claude from test_round_headless; no model, no network."""
import json
import os
import stat
import subprocess
import sys
import tempfile
import time
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from test_round_headless import FAKE  # noqa: E402
from test_round_l2 import L2Fixture, read_text  # noqa: E402
from test_round_new import needs_git, rnd  # noqa: E402
import round_headless  # noqa: E402


def assistant(*blocks):
    return json.dumps({"type": "assistant", "message": {"role": "assistant", "content": list(blocks)}})


def tool(name):
    return {"type": "tool_use", "id": "t1", "name": name, "input": {"command": "SECRET-ARGUMENT"}}


def text(t):
    return {"type": "text", "text": t}


class Progress(unittest.TestCase):
    def test_turns_tool_calls_the_last_ten_names_and_the_last_text(self):
        lines = [json.dumps({"type": "system", "subtype": "init"})]
        for i in range(12):  # 12 turns, one tool call each; text only in some
            lines.append(assistant(*([text("said %d" % i)] if i % 2 == 0 else []), tool("Tool%02d" % i)))
            lines.append(json.dumps({"type": "user", "message": {"content": [{"type": "tool_result", "content": "SECRET-RESULT"}]}}))
        lines.append(assistant(text("é" * 600)))
        pr = round_headless.progress_in("\n".join(lines) + "\n")
        self.assertEqual((pr["assistant_events"], pr["tool_calls"]), (13, 12))
        self.assertEqual(pr["last_tools"], ["Tool%02d" % i for i in range(2, 12)])  # ten, oldest first
        self.assertEqual(pr["last_text"], "é" * 500)
        self.assertNotIn("SECRET", json.dumps(pr))
        with tempfile.TemporaryDirectory() as d:  # the same from a file read line by line
            path = os.path.join(d, "run.jsonl")
            with open(path, "w", encoding="utf-8") as f:
                f.write("\n".join(lines) + "\n")
            with open(path, encoding="utf-8") as f:
                self.assertEqual(round_headless.progress_in(f), pr)

    def test_a_cut_off_line_and_noise_are_skipped_not_fatal(self):
        out = "\n".join(["not json", "[1, 2]", assistant(text("one"), tool("Bash")), '{"type": "assistant", "message": {"con'])
        pr = round_headless.progress_in(out)
        self.assertEqual((pr["assistant_events"], pr["tool_calls"], pr["last_text"], pr["skipped"]), (1, 1, "one", 3))

    def test_odd_shapes_do_not_raise(self):
        for ev in ({"type": "assistant"}, {"type": "assistant", "message": "x"}, {"type": "assistant", "message": {"content": "x"}},
                   {"type": "assistant", "message": {"content": [1, None, {"type": "tool_use"}, {"type": "text", "text": 5}]}}):
            pr = round_headless.progress_in(json.dumps(ev))
            self.assertEqual(pr["tool_calls"], 1 if ev.get("message", {}) and isinstance(ev["message"], dict)
                             and isinstance(ev["message"].get("content"), list) else 0)
        self.assertEqual(round_headless.progress_in("")["events"], 0)

    def test_old_json_records_and_stream_output_are_both_read(self):
        res = {"type": "result", "subtype": "success", "is_error": False, "session_id": "s", "total_cost_usd": 0.5, "num_turns": 2}
        old = json.dumps(res)  # a run before stream-json: one object
        self.assertEqual(round_headless.result_in(old)["total_cost_usd"], 0.5)
        self.assertEqual(round_headless.result_in(json.dumps(res, indent=2) + "\n")["total_cost_usd"], 0.5)
        stream = "\n".join([json.dumps({"type": "system", "subtype": "init"}), assistant(text("a")),
                            json.dumps(dict(res, total_cost_usd=0.1)), json.dumps(dict(res, total_cost_usd=0.7))])
        self.assertEqual(round_headless.result_in(stream)["total_cost_usd"], 0.7)  # several results: the last
        self.assertIsNone(round_headless.result_in(stream.rsplit("\n", 2)[0]))  # no result line: none, never guessed

    def test_the_command_asks_for_the_runners_arguments(self):
        argv = round_headless.command({"def": {}}, [], {"model": None, "effort": None}, 1.0, "s.json")
        self.assertEqual(argv[1:4], ["-p", "--output-format", "stream-json"])
        self.assertEqual(argv[4], "--verbose")


@needs_git
@unittest.skipIf(os.name == "nt", "headless launch uses POSIX process groups and file locks")
class Run(L2Fixture):
    def setUp(self):
        super().setUp()
        self.assertEqual(self.new("--lanes", self.lanes_file())[0], 0)
        self.file = os.path.join(self.vault, "Agent Inbox", "R9-TEST", "ROUND.json")
        self.fake = os.path.join(self.tmp, "fake")
        os.makedirs(self.fake)
        prog = os.path.join(self.fake, "claude")
        with open(prog, "w") as f:
            f.write(FAKE % sys.executable)
        os.chmod(prog, os.stat(prog).st_mode | stat.S_IXUSR)
        self.config = os.path.join(self.tmp, "round.toml")
        with open(self.config, "w") as f:
            f.write("[headless]\nquiet_after_s = 2\n")
        env = mock.patch.dict(os.environ, {"PAI_ROUND_CLAUDE": prog, "FAKE_HEADLESS": self.fake, "CLAUDECODE": "1",
                                           "PAI_ROUND_CONFIG": self.config,
                                           "PAI_ROUND_TMUX_SOCKET": os.path.join(self.tmp, "no-tmux.sock")})
        env.start()
        self.addCleanup(env.stop)

    def lane(self):
        return rnd.load_round(self.file)["lanes"][0]

    def behave(self, **b):
        with open(os.path.join(self.fake, "behavior.json"), "w") as f:
            json.dump(b, f)

    def go(self, *extra):
        return self.run_round("launch", "alpha", "--round-file", self.file, "--headless", "--max-budget-usd", "1", *extra, "--write")

    def test_a_finished_run_leaves_a_jsonl_with_the_events_and_its_cost_is_the_result_lines(self):
        self.behave(cost=0.4, turns=[{"text": "reading", "tools": ["Read"]}])
        code, out, err = self.go()
        self.assertEqual(code, 0, out + err)
        ev = self.lane()["events"][-1]
        self.assertTrue(ev["output"].endswith(".jsonl"), ev["output"])
        lines = [json.loads(x) for x in read_text(ev["output"]).splitlines()]
        self.assertEqual([x["type"] for x in lines], ["system", "assistant", "user", "result"])
        self.assertEqual((ev["failed"], ev["turns"], ev["partial"] if "partial" in ev else None), (False, 3, None))
        self.assertAlmostEqual(self.lane()["headless"]["usd"], 0.4)
        self.assertFalse(os.path.exists(ev["output"][:-len(".jsonl")] + ".partial.md"))
        self.assertTrue(os.path.isfile(ev["output"][:-len(".jsonl")] + ".err"))

    def test_a_timeout_leaves_what_claude_had_done_in_the_partial_report(self):
        turns = [{"text": "first", "tools": ["Read", "Grep"]}] + [{"tools": ["Tool%02d" % i]} for i in range(10)] + \
                [{"text": "I was about to run the tests " + "x" * 600, "tools": ["Bash"]}]
        self.behave(turns=turns, cut=True, sleep=30)
        code, out, err = self.go("--timeout", "1", "--grace", "5")
        self.assertEqual(code, 1, out + err)
        ev = self.lane()["events"][-1]
        body = read_text(ev["partial"])
        self.assertIn("## What claude had done", body)
        self.assertIn("- assistant events (not claude's turn count): 12", body)
        self.assertIn("- tool calls: 13", body)
        self.assertIn("Tool01, Tool02, Tool03, Tool04, Tool05, Tool06, Tool07, Tool08, Tool09, Bash", body)
        self.assertNotIn("Grep", body)  # older than the last ten
        self.assertIn("  > I was about to run the tests " + "x" * 471, body)
        self.assertNotIn("x" * 472, body)
        self.assertNotIn("SECRET", body)  # no arguments, no results
        self.assertLess(body.index("## What claude had done"), body.index("## git status"))

    def test_a_timeout_with_no_events_says_so(self):
        self.behave(no_stream=True, sleep=30)
        code, out, err = self.go("--timeout", "1", "--grace", "5")
        self.assertEqual(code, 1, out + err)
        self.assertIn("(no stream events in the output)", read_text(self.lane()["events"][-1]["partial"]))

    def test_status_is_not_quiet_while_the_output_grows_and_is_quiet_after_it_stops(self):
        self.behave(tick=0.5, ticks=8, sleep=6)  # events for 4 s, then nothing for 6 s; quiet_after_s is 2; no .err writes
        p = subprocess.Popen([sys.executable, "-B", rnd.__file__, "launch", "alpha", "--round-file", self.file, "--headless",
                              "--max-budget-usd", "1", "--write", "--timeout", "100"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        self.addCleanup(p.kill)
        deadline = time.time() + 20
        while time.time() < deadline and not os.path.exists(os.path.join(self.fake, "calls.jsonl")):
            time.sleep(0.05)
        t0 = time.time()
        seen = []
        while time.time() - t0 < 3.6:  # inside the ticking: every look says "not quiet", and what moved is the output
            time.sleep(0.6)
            code, out, err = self.run_round("status", self.file, "--json")
            b = json.loads(out)["lanes"][0]["headless"]["beat"]
            seen.append((b["quiet"], b["last_activity_in"]))
        self.assertTrue(all(not q for q, _ in seen), seen)
        self.assertTrue(any((n or "").endswith(".jsonl") for _, n in seen), seen)
        time.sleep(max(0, 4.2 + 2.8 - (time.time() - t0)))  # the ticks are over, and quiet_after_s has gone by
        code, out, err = self.run_round("status", self.file, "--json")
        self.assertTrue(json.loads(out)["lanes"][0]["headless"]["beat"]["quiet"], out)
        p.wait(timeout=30)

    def test_an_old_json_record_is_read_by_status_between_runs_and_while_one_holds_the_lane(self):
        # a run from before stream-json left <run>.json (one result object) and its records point at it; status must
        # still read the lane, and a heartbeat whose output is such a file is a heartbeat like any other
        self.behave(cost=0.4)
        code, out, err = self.go()
        self.assertEqual(code, 0, out + err)
        ln = self.lane()
        new = ln["events"][-1]["output"]
        old = new[:-len(".jsonl")] + ".json"
        with open(old, "w", encoding="utf-8") as f:
            json.dump({"type": "result", "subtype": "success", "is_error": False, "session_id": "s-old",
                       "total_cost_usd": 0.4, "num_turns": 2}, f)
        os.remove(new)
        r = rnd.load_round(self.file)
        r["lanes"][0]["events"][-1]["output"] = old
        rnd.write_round(self.file, r)
        beat = round_headless.beat_path(ln)
        with open(beat, encoding="utf-8") as f:
            rec = json.load(f)
        self.assertIsNotNone(rec["ended_at"])
        rec["output"] = old
        with open(beat, "w", encoding="utf-8") as f:
            json.dump(rec, f)
        for extra in ((), ("--json",)):
            code, out, err = self.run_round("status", self.file, *extra)
            self.assertEqual(code, 0, out + err)
            self.assertNotIn("Traceback", out + err)
        h = json.loads(out)["lanes"][0]["headless"]
        self.assertEqual((h["running"], h["runs"], h["beat"]), (False, 1, None))
        self.assertAlmostEqual(h["usd"], 0.4)
        # the lane held (as a run holds it) with a heartbeat whose output is the old .json, written after the start
        held = round_headless.lock(self.lane())
        self.assertIsNotNone(held)
        self.addCleanup(held.close)
        started = time.time() - 30
        with open(beat, "w", encoding="utf-8") as f:
            json.dump(dict(rec, run_id="old-run", launcher_pid=os.getpid(), started_at=started, timeout_s=600,
                           ended_at=None, output=old), f)
        later = time.time() + 1  # newer than the .err and the handoff folder: what moved last is the old .json
        os.utime(old, (later, later))
        for extra in ((), ("--json",)):
            code, out, err = self.run_round("status", self.file, *extra)
            self.assertEqual(code, 0, out + err)
            self.assertNotIn("heartbeat unknown", out)
        b = json.loads(out)["lanes"][0]["headless"]
        self.assertTrue(b["running"], out)
        self.assertEqual((b["beat"]["ok"], b["beat"]["run_id"]), (True, "old-run"))
        self.assertEqual(b["beat"]["last_activity_in"], os.path.basename(old))


if __name__ == "__main__":
    unittest.main()
