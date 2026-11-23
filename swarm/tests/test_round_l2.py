"""R7-RUL-003 (and Block B later): `pai round new --lanes LANES.toml` copies each lane's definition into ROUND.json
(`def`, `def_sha256`, `l2`) and the preview shows each lane's L2 target. Disposable repositories only (the
test_round_new fixture: the GitHub URL is rewritten to a local bare repository)."""
import os
import subprocess
import sys
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from test_round_new import RoundFixture, git, needs_git, rnd  # noqa: E402
import lane_l2  # noqa: E402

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
        code, out, err = self.new("--lanes", path)
        self.assertEqual(code, 0, err + out)
        r = self.round_json()
        self.assertEqual([l["name"] for l in r["lanes"]], ["alpha", "beta"])  # the lanes come from LANES.toml
        a, b = r["lanes"]
        self.assertEqual(a["def"]["prefix"], "R9-ALP")
        self.assertEqual(a["def"]["agent"], "claude")
        self.assertEqual(a["def"]["overrides"], ["Unattended: by recommendation."])  # [defaults] merged
        self.assertEqual(b["def"]["agent"], "codex")
        self.assertEqual(a["def_sha256"], lane_l2.def_sha256(a["def"]))
        self.assertIsNone(a["l2"])  # written by R7-RUL-010 (Block B), not yet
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


if __name__ == "__main__":
    unittest.main()
