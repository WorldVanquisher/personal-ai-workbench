"""NIGHT-20261130 PFX-012 (cold start P12): `pai round report --short` is at most 10 lines and says what stands where.
Disposable repositories and synthetic round files only."""
import json
import os
import sys
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import helpers  # noqa: E402
from test_round_l2 import L2Fixture  # noqa: E402
from test_round_new import needs_git, rnd  # noqa: E402
from pai import workqueue  # noqa: E402


@needs_git
class Report(L2Fixture):
    def setUp(self):
        helpers.short_tmpdir(self)  # the report clips a line at 200 characters, and these lines name files by full path
        super().setUp()
        self.path = self.lanes_file()
        self.assertEqual(self.new("--lanes", self.path)[0], 0)
        self.state = os.path.join(self.vault, "Agent Inbox", "R9-TEST")
        self.file = os.path.join(self.state, "ROUND.json")
        with open(os.path.join(self.state, "DECISIONS.md"), "w", encoding="utf-8") as f:
            f.write("- [ ] **D1 本轮额度**\n  - 推荐：A\n- [ ] **D2 目录结构**\n  - 推荐：A\n- [x] **D3 done**\n")

    def report(self):
        code, out, err = self.run_round("report", "--short", self.file)
        self.assertEqual(code, 0, out + err)
        self.assertLessEqual(len(out.splitlines()), 10, out)
        return out

    def test_before_the_launch_it_names_the_prompts_and_the_decisions(self):
        out = self.report()
        r = rnd.load_round(self.file)
        self.assertIn("prepared, nothing started", out)
        for ln in r["lanes"]:
            self.assertIn(ln["prompt_sha256"][:16], out)
        self.assertIn("open decisions: D1, D2; only you can tick D1", out)
        self.assertIn("pai round prompt render LANE --print", out)

    def test_after_the_work_it_says_what_is_missing(self):
        r = rnd.load_round(self.file)
        for ln in r["lanes"]:
            for i in workqueue.load(ln["queue"])["items"]:
                workqueue.append(ln["queue"], {"event": "state", "id": i["id"], "state": "done", "evidence": "x",
                                               "at": workqueue.now()})
        cp = os.path.join(r["lanes"][0]["handoff_dir"], "cp-final")
        os.makedirs(cp)
        for n in ("HANDOFF.md", "NEXT-PR.md"):
            with open(os.path.join(cp, n), "w") as f:
                f.write("x\n")
        out = self.report()
        self.assertIn("not finished", out)
        self.assertIn("alpha: 5/5 done; cp-final", out)
        self.assertIn("sums missing", out)  # an unsealed folder is not reported as sealed
        self.assertIn("beta: 5/5 done; no checkpoint", out)
        self.assertIn("integration: not run", out)
        self.assertIn("nothing to accept yet", out)
        with open(os.path.join(self.state, "INTEGRATION.json"), "w") as f:
            json.dump({"patches": [{}], "conflicts": [], "test": {"exit": 1, "command": "make test"},
                       "proposals_not_applied": ["alpha/proposals/x.patch"], "stale": []}, f)
        self.assertIn("1 patch(es), 0 conflict(s), tests exit 1 (make test), 1 proposal(s) not applied", self.report())

    def test_collect_reports_an_unsealed_draft_and_strict_refuses(self):  # PFX-015 (F22)
        ln = rnd.load_round(self.file)["lanes"][0]
        draft = os.path.join(ln["work_dir"], "cp-A", "HANDOFF.md")
        os.makedirs(os.path.dirname(draft))
        with open(draft, "w") as f:
            f.write("draft\n")
        code, out, err = self.run_round("collect", self.file, "--write")
        self.assertEqual(code, 0, out + err)
        self.assertIn("WARNING 1 unsealed draft(s) in the work folder: %s" % draft, out)
        os.remove(os.path.join(self.state, "COLLECT.json"))
        code, out, err = self.run_round("collect", self.file, "--write", "--strict")
        self.assertEqual(code, 1, out + err)
        self.assertIn("REFUSED", err)
        self.assertFalse(os.path.exists(os.path.join(self.state, "COLLECT.json")))

    def test_many_lanes_still_fit(self):
        r = rnd.load_round(self.file)
        for n in range(12):
            r["lanes"].append(dict(r["lanes"][0], name="extra%02d" % n))
        rnd.write_atomic(self.file, rnd.dump_round(r))
        out = self.report()
        self.assertIn("14 lane(s)", out)
        self.assertTrue(out.splitlines()[-1].startswith("you: "), out)


if __name__ == "__main__":
    unittest.main()
