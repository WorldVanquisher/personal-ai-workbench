"""R7 overnight round items (R7-RUL-035..038): pai round answer / needs-owner status, status --write-vault --watch,
round metrics, round budget from Claude's own jsonl. Fake tmux server + fake claude; temporary folders only."""
import argparse
import calendar
import contextlib
import glob
import hashlib
import io
import json
import os
import shutil
import sys
import tempfile
import time
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.dirname(HERE))
sys.path.insert(0, os.path.dirname(os.path.dirname(HERE)))
import round as rnd  # noqa: E402
import round_answer as ra  # noqa: E402
import round_budget as rb  # noqa: E402
import round_launch as rl  # noqa: E402
import round_collect as rcl  # noqa: E402
import round_metrics as rm  # noqa: E402
import round_status as rs  # noqa: E402
import round_vault as rv  # noqa: E402
import test_round_launch as _tl  # noqa: E402  (module import: its tests are not collected twice)
import test_round_new as _tn  # noqa: E402

DF1 = os.path.join(HERE, "fixtures", "df1")


@_tl.needs_tmux
class Answer(unittest.TestCase):  # R7-RUL-035
    OLD = False
    setUp = _tl.Launch.setUp
    kill_fakes, behave, jsonl = _tl.Launch.kill_fakes, _tl.Launch.behave, _tl.Launch.jsonl
    launch, wait_until = _tl.Launch.launch, _tl.Launch.wait_until

    def start(self, **behavior):
        self.behave(**behavior)
        self.r.update(format="pai-round", version=1)
        path = os.path.join(self.tmp, "ROUND.json")
        with open(path, "w") as f:
            json.dump(self.r, f)
        self.r["_path"] = path
        self.launch()
        self.assertTrue(self.wait_until(lambda: self.row()["state"] != "no-window"))
        time.sleep(0.4)
        self.lines.clear()

    def row(self):
        return rs.lane_status(self.ln, self.tmux, rs.processes())

    def answer(self, trust="yes", **kw):
        kw.setdefault("wait", 3.0)
        return ra.answer(self.r, self.ln, trust, log=self.lines.append, tmux=self.tmux, **kw)

    def said(self):
        return "\n".join(self.lines)

    def test_status_names_the_command_for_a_trust_dialog(self):
        self.start(trust=True)
        row = self.row()
        self.assertEqual((row["state"], row["dialog"]), ("blocked-on-dialog", "trust"))
        self.assertEqual(row["needs_owner"]["kind"], "trust")
        self.assertEqual(row["needs_owner"]["commands"][0], "pai round answer alpha --trust yes --write")
        text = rs.render({"round": "R9", "project": "w", "base_sha": "0" * 40, "lanes": [self.ln]}, [dict(self.row(), l2="-")])
        self.assertIn("NEEDS THE OWNER: the folder-trust dialog", text)
        self.assertIn("run: pai round answer alpha --trust yes --write", text)

    def test_other_dialogs_are_listed_without_an_answer_command(self):
        self.start(dialog=True)
        n = self.row()["needs_owner"]
        self.assertEqual((n["kind"], n["commands"]), ("teach-auto-mode", []))
        self.assertIn("tmux attach -t r9", n["attach"])

    def test_preview_presses_nothing(self):
        self.start(trust=True)
        self.assertEqual(self.answer(), 0, self.said())
        self.assertIn("preview", self.said())
        self.assertIn("Yes, I trust this folder", self.said())
        time.sleep(0.4)
        self.assertEqual(self.row()["dialog"], "trust")
        self.assertEqual(self.jsonl("starts.jsonl")[0]["argv"][0], "--remote-control")

    def test_yes_trusts_and_is_logged(self):
        self.start(trust=True)
        self.assertEqual(self.answer("yes", write=True), 0, self.said())
        self.assertIn("answered yes", self.said())
        self.assertEqual(self.row()["state"], "idle")
        ev = rnd.load_round(self.r["_path"])["lanes"][0]["events"][-1]
        self.assertEqual((ev["kind"], ev["trust"], ev["state"]), ("answer", "yes", "accepted"))

    def test_a_dialog_that_stays_is_reported_unknown_not_accepted(self):  # PN-004
        self.start(trust="stuck")
        self.assertEqual(self.answer("yes", write=True, wait=1.5), 1, self.said())
        self.assertIn("UNKNOWN: the keys went in, but the dialog is still on the screen", self.said())
        ev = rnd.load_round(self.r["_path"])["lanes"][0]["events"][-1]
        self.assertEqual((ev["kind"], ev["state"]), ("answer", "unknown"))
        self.assertEqual(self.row()["dialog"], "trust")

    def test_no_makes_claude_exit(self):
        self.start(trust=True)
        self.assertEqual(self.answer("no", write=True), 0, self.said())
        self.assertIn("Claude exited", self.said())
        self.assertIsNone(self.row()["agent_pid"])

    def test_nothing_is_sent_to_any_other_screen(self):
        self.start()  # an idle lane
        self.assertEqual(self.answer("yes", write=True), 1)
        self.assertIn("NOT SENT: the screen", self.said())
        time.sleep(0.3)
        self.assertEqual(self.jsonl("received.jsonl"), [])

    def test_a_permission_style_dialog_is_not_answered(self):
        self.start(dialog=True)
        self.assertEqual(self.answer("yes", write=True), 1)
        self.assertIn("NOT SENT", self.said())
        self.assertEqual(self.row()["dialog"], "teach-auto-mode")

    def test_no_window(self):
        self.r.update(format="pai-round", version=1)
        self.assertEqual(self.answer("yes", write=True), 1)
        self.assertIn("no tmux window", self.said())

    def test_bad_value(self):
        with self.assertRaises(rnd.RoundError):
            self.answer("maybe")


@_tn.needs_git
class WatchVault(_tn.RoundFixture):  # R7-RUL-036
    def setUp(self):
        super().setUp()
        self.assertEqual(self.new("--lane", "alpha", "--no-core-config")[0], 0)
        self.path = os.path.join(self.vault, "Agent Inbox", "R9-TEST", "ROUND.json")
        self.r = rnd.load_round(self.path)

    def notes(self):
        return sorted(glob.glob(os.path.join(self.vault, "PAI", "**", "*.md"), recursive=True))

    def updated(self, p):
        with open(p, encoding="utf-8") as f:
            for line in f:
                if line.startswith("updated:"):
                    return line.split(":", 1)[1].strip().strip('"')

    def age(self, p):
        return time.time() - calendar.timegm(time.strptime(self.updated(p), "%Y-%m-%dT%H:%M:%SZ"))

    def backdate(self, p, minutes):
        old = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(time.time() - minutes * 60))
        with open(p, encoding="utf-8") as f:
            text = f.read()
        text = text.replace("updated: " + self.updated(p), "updated: " + old, 1) if "updated: " + self.updated(p) in text else \
            text.replace(self.updated(p), old, 1)
        with open(p, "w", encoding="utf-8") as f:
            f.write(text)

    def write(self, **kw):
        rows = rs.status(self.r)
        return rv.write_vault(self.r, rows, None, lambda s: None, **kw)

    def test_unchanged_notes_keep_their_stamp_without_touch_and_are_refreshed_with_it(self):
        self.write()
        notes = self.notes()
        self.assertTrue(any(p.endswith("Home.md") for p in notes) and len(notes) >= 3, notes)
        for p in notes:
            self.backdate(p, 40)
        self.assertEqual(set(v.split()[0] for v in self.write().values()), {"unchanged"})
        self.assertTrue(all(self.age(p) > 30 * 60 for p in notes))
        res = self.write(touch_after=300)
        self.assertTrue(all(self.age(p) < 120 for p in notes), [(p, self.age(p)) for p in notes])
        self.assertIn("updated", set(v.split()[0] for v in res.values()))
        self.assertEqual(set(v.split()[0] for v in self.write(touch_after=300).values()), {"unchanged"})  # fresh now

    def test_watch_loops_and_ends_on_ctrl_c(self):
        sleeps = []
        out = io.StringIO()
        a = argparse.Namespace(watch=60.0, round_file=self.path)
        self.assertEqual(rnd.status_watch(a, out, sleep=sleeps.append, count=2), 0)
        self.assertEqual(sleeps, [60.0])
        self.assertEqual(out.getvalue().count("refreshed"), 2)
        self.assertIn("alpha no-window", out.getvalue())
        self.assertTrue(self.notes())

        def stop(_):
            raise KeyboardInterrupt
        out = io.StringIO()
        self.assertEqual(rnd.status_watch(a, out, sleep=stop), 0)
        self.assertIn("stopped (Ctrl-C) after 1 refresh", out.getvalue())

    def test_watch_must_be_positive(self):
        with self.assertRaises(rnd.RoundError):
            rnd.status_watch(argparse.Namespace(watch=0, round_file=self.path), io.StringIO())

    def test_the_cli_takes_watch(self):
        self.assertEqual(rnd.parser().parse_args(["status", "--watch", "30"]).watch, 30.0)


@_tl.needs_tmux
class ClearDraft(unittest.TestCase):  # man's request: the mastermind clears leftover input through pai (A16)
    OLD = False
    setUp = _tl.Launch.setUp
    kill_fakes, behave, jsonl = _tl.Launch.kill_fakes, _tl.Launch.behave, _tl.Launch.jsonl
    launch, wait_until = _tl.Launch.launch, _tl.Launch.wait_until
    start = Answer.start
    row = Answer.row
    said = Answer.said

    def clear(self, **kw):
        return rl.clear_draft(self.r, self.ln, log=self.lines.append, tmux=self.tmux, wait=2.0, **kw)

    def test_preview_then_clear(self):
        self.start(draft="还没发的话")
        self.assertEqual(self.clear(), 0, self.said())
        self.assertIn("5 character(s)", self.said())
        self.assertEqual(self.row()["state"], "owner-draft")
        self.assertEqual(self.clear(write=True), 0, self.said())
        self.assertEqual(self.row()["draft_chars"], 0)
        self.assertEqual(rnd.load_round(self.r["_path"])["lanes"][0]["events"][-1]["state"], "cleared")

    def test_a_draft_that_survives_ctrl_u_is_reported_and_recorded_not_looped(self):  # PN-004
        self.start(draft="还没发的话", keep_draft=True)
        self.assertEqual(self.clear(write=True), 1, self.said())
        self.assertIn("NOT CLEARED: 5 character(s) are still in the box after Ctrl-U", self.said())
        self.assertEqual(self.row()["state"], "owner-draft")
        self.assertEqual(rnd.load_round(self.r["_path"])["lanes"][0]["events"][-1]["state"], "unconfirmed")
        self.assertEqual(self.jsonl("received.jsonl"), [])  # nothing was submitted on the way

    def test_only_a_draft_is_cleared(self):
        self.start()
        self.assertEqual(self.clear(write=True), 1)
        self.assertIn("not holding unsent text", self.said())

    def test_a_dialog_is_never_touched(self):
        self.start(trust=True)
        self.assertEqual(self.clear(write=True), 1)
        self.assertEqual(self.row()["dialog"], "trust")


class Metrics(unittest.TestCase):  # R7-RUL-037
    def round_with(self, **cps):
        """A round whose lane `alpha` has the given checkpoint folders (name -> source folder, or dict of files)."""
        d = tempfile.mkdtemp(prefix="rm")
        self.addCleanup(shutil.rmtree, d, True)
        ho = os.path.join(d, "ho", "alpha")
        for name, src in cps.items():
            dst = os.path.join(ho, name.replace("_", "-"))
            if isinstance(src, str):
                shutil.copytree(src, dst)
            else:
                os.makedirs(dst)
                for fn, text in src.items():
                    with open(os.path.join(dst, fn), "w", encoding="utf-8") as f:
                        f.write(text)
        os.makedirs(os.path.join(d, "work", "alpha"))
        return {"round": "R9", "project": "w", "lanes": [{"name": "alpha", "handoff_dir": ho, "work_dir": os.path.join(d, "work", "alpha")}]}

    def test_df1_checkpoints(self):
        r = self.round_with(cp_A=os.path.join(DF1, "dispersion-cp-A"))
        (x,) = rm.metrics(r)
        self.assertEqual((x["lane"], x["checkpoint"]), ("alpha", "cp-A"))
        self.assertEqual((x["stop_ok"], x["placeholders"], x["handoff_complete"]), (1.0, 0, 1.0))
        self.assertEqual((x["next_pr_readable"], x["sealed"], x["totals_vs_queue"]), (True, "ok", "no queue"))
        self.assertIn("labelled_share 0.500 < 0.800", x["warnings"])  # a warning, not a failure
        self.assertEqual(rm.metrics(r, "nobody"), [])

    def test_a_broken_checkpoint_is_measured_not_refused(self):
        bad = {"HANDOFF.md": "# h\n\n## Summary\n\n12 tests passed\n\n## Items\n\n| ID | State | Evidence or reason |\n| --- | --- | --- |\n"
                             "| R9-A-001 | done | x |\n\nTotals: todo 3, doing 0, done 1 (4 items)\n\n## Next\n\nsoon. {{LANE}} left.\n",
               "NEXT-PR.md": "# NEXT-PR\n\n## Commits\n\nnothing here\n"}
        r = self.round_with(cp_A=bad)
        (x,) = rm.metrics(r)
        self.assertEqual(x["stop_ok"], 0.0)
        self.assertEqual(x["placeholders"], 1)
        self.assertLess(x["handoff_complete"], 1.0)
        self.assertFalse(x["next_pr_readable"])
        self.assertEqual(x["sealed"], "missing")
        self.assertTrue(any(w.startswith("sealed: missing") for w in x["warnings"]))
        self.assertTrue(any(w.startswith("next_pr_readable") for w in x["warnings"]))
        self.assertTrue(any(w.startswith("placeholders 1") for w in x["warnings"]))

    def test_totals_against_the_queue(self):
        r = self.round_with(cp_A=os.path.join(DF1, "dispersion-cp-A"))
        wd = r["lanes"][0]["work_dir"]
        with open(os.path.join(wd, "queue"), "w") as f:  # a queue that does not exist for the handoff: check_items reads it
            f.write("not a queue")
        (x,) = rm.metrics(r)
        self.assertNotEqual(x["totals_vs_queue"], "ok")

    def test_command_text_and_json(self):
        r = self.round_with(cp_A=os.path.join(DF1, "spread-cp-A"), final=os.path.join(DF1, "dispersion-cp-A"))
        out = io.StringIO()
        self.assertEqual(rm.main(argparse.Namespace(lane=None, json=False), r, {}, out), 0)
        self.assertIn("2 checkpoint(s)", out.getvalue())
        self.assertIn("cp-A", out.getvalue())
        out = io.StringIO()
        rm.main(argparse.Namespace(lane="alpha", json=True), r, {}, out)
        doc = json.loads(out.getvalue())
        self.assertEqual((doc["format"], len(doc["checkpoints"])), ("pai-round-metrics", 2))
        with self.assertRaises(rnd.RoundError):
            rm.main(argparse.Namespace(lane="zzz", json=False), r, {}, io.StringIO())

    def test_my_own_sealed_checkpoint_when_the_vault_has_it(self):
        cp = "/srv/data/obsidian/MainVault/Agent Inbox/R7-20261123/rules/cp-D"
        if not os.path.isfile(os.path.join(cp, "HANDOFF.md")):
            self.skipTest("the R7 rules handoff folder is not on this machine")
        r = self.round_with(cp_D=cp)
        (x,) = rm.metrics(r)
        # cp-D's NEXT-PR.md points at its commit message file instead of holding the text: this metric is what finds that
        self.assertEqual((x["sealed"], x["placeholders"], x["stop_ok"]), ("ok", 0, 1.0))

    def test_the_cli_takes_metrics(self):
        a = rnd.parser().parse_args(["metrics", "alpha", "--json"])
        self.assertEqual((a.cmd, a.lane, a.json), ("metrics", "alpha", True))


def usage_line(mid, i, o, cw=0, cr=0, model="claude-sonnet-5-5", sid="s1"):
    return json.dumps({"type": "assistant", "sessionId": sid, "message": {"id": mid, "model": model, "role": "assistant", "usage": {
        "input_tokens": i, "output_tokens": o, "cache_creation_input_tokens": cw, "cache_read_input_tokens": cr}}})


class Budget(unittest.TestCase):  # R7-RUL-038, synthetic conversation files
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="rb")
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.home = os.path.join(self.tmp, "claude")
        self.wt = os.path.join(self.tmp, "wt.dir", "alpha")
        os.makedirs(self.wt)
        self.work = os.path.join(self.tmp, "work")
        os.makedirs(self.work)
        self.old = os.environ.get("CLAUDE_CONFIG_DIR")
        os.environ["CLAUDE_CONFIG_DIR"] = self.home
        self.addCleanup(lambda: os.environ.pop("CLAUDE_CONFIG_DIR") if self.old is None else os.environ.update(CLAUDE_CONFIG_DIR=self.old))
        self.folder = rb.project_dir(self.wt)

    def put(self, name, *lines):
        p = os.path.join(self.folder, name)
        os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p, "w") as f:
            f.write("\n".join(lines) + "\n")

    def test_folder_name_follows_claude(self):
        self.assertEqual(os.path.basename(self.folder), __import__("re").sub(r"[^A-Za-z0-9]", "-", os.path.realpath(self.wt)))

    def test_sums_dedupe_streamed_messages_and_read_subagent_files(self):
        self.put("s1.jsonl", usage_line("m1", 2, 10, 100, 50), usage_line("m1", 2, 389, 100, 50),  # the same message, growing
                 usage_line("m2", 5, 20, 0, 150), json.dumps({"type": "user"}), "not json", json.dumps({"type": "assistant", "message": {"id": "x"}}))
        self.put("s1/subagents/a.jsonl", usage_line("m3", 1, 1, 1, 1, "claude-haiku-5-5", "s2"))
        t = rb.lane_tokens(self.wt)
        self.assertEqual((t["input"], t["output"], t["cache_creation"], t["cache_read"]), (8, 410, 101, 201))
        self.assertEqual((t["messages"], t["sessions"], t["found"]), (3, 2, True))
        self.assertEqual(t["models"], {"claude-sonnet-5-5": 416, "claude-haiku-5-5": 2})

    def test_no_folder_is_zero_not_an_error(self):
        t = rb.lane_tokens(os.path.join(self.tmp, "other"))
        self.assertEqual((t["input"], t["messages"], t["found"]), (0, 0, False))

    def test_budget_prints_tokens_unknown_usd_and_writes_round_json(self):
        self.put("s1.jsonl", usage_line("m1", 3, 7, 11, 13))
        path = os.path.join(self.tmp, "ROUND.json")
        lane = {"name": "alpha", "worktree": self.wt, "work_dir": self.work, "handoff_dir": self.tmp}
        r = {"format": "pai-round", "version": 1, "round": "R9", "project": "w", "work_root": self.tmp, "lanes": [lane]}
        with open(path, "w") as f:
            json.dump(r, f)
        r = rnd.load_round(path)
        out = io.StringIO()
        a = argparse.Namespace(add=None, note=None, remaining=None, per_item=None, json=False, no_write=False)
        self.assertEqual(rcl.budget_main(a, r, out, {}), 0)
        self.assertIn("Claude tokens: in 3, out 7, cache write 11, cache read 13", out.getvalue())
        self.assertIn("USD UNKNOWN", out.getvalue())
        u = rnd.load_round(path)["lanes"][0]["usage"]
        self.assertEqual((u["usd"], u["tokens"]["output"], u["tokens"]["sessions"]), ("UNKNOWN", 7, 1))
        self.assertIn("claude conversation files", u["source"])
        with open(os.path.join(self.work, "usage.jsonl"), "w") as f:
            f.write(json.dumps({"cost_usd": 1.5}) + "\n")
        out = io.StringIO()
        a.json = True
        rcl.budget_main(a, r, out, {})
        d = json.loads(out.getvalue())
        self.assertEqual((d["lanes"][0]["usd_status"], d["lanes"][0]["tokens"]["input"]), ("partial", 3))
        self.assertEqual(rnd.load_round(path)["lanes"][0]["usage"]["usd"], 1.5)

    def test_no_write_leaves_round_json_alone(self):
        self.put("s1.jsonl", usage_line("m1", 1, 1))
        path = os.path.join(self.tmp, "ROUND.json")
        with open(path, "w") as f:
            json.dump({"format": "pai-round", "version": 1, "round": "R9", "project": "w", "work_root": self.tmp,
                       "lanes": [{"name": "alpha", "worktree": self.wt, "work_dir": self.work, "handoff_dir": self.tmp}]}, f)
        r = rnd.load_round(path)
        a = argparse.Namespace(add=None, note=None, remaining=None, per_item=None, json=False, no_write=True)
        rcl.budget_main(a, r, io.StringIO(), {})
        self.assertNotIn("usage", rnd.load_round(path)["lanes"][0])


if __name__ == "__main__":
    unittest.main()
