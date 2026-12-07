"""pai-lanes/1 write scopes that overlap between lanes: load_lanes reports them as warnings and refuses nothing;
`pai round new` shows them in the preview and in --json. Temporary folders and repositories only."""
import json
import os
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
sys.path.insert(0, HERE)
import lane_l2  # noqa: E402
import test_round_l2  # noqa: E402  (the module, so its test classes are not collected here a second time)
from helpers import needs_git  # noqa: E402


def lanes_toml(a, b, defaults="", round_id="R9-TEST"):
    """A two-lane pai-lanes/1 text; A and B are the lanes' scope lines."""
    return '''format = "pai-lanes/1"
round = "%s"
[defaults]
agent = "claude"
%s
[lanes.alpha]
prefix = "R9-ALP"
goal = "g"
items = "R9-ALP-001..R9-ALP-002"
%s
[lanes.beta]
prefix = "R9-BET"
goal = "h"
items = "R9-BET-001..R9-BET-002"
%s
''' % (round_id, defaults, a, b)


def load(a, b, defaults=""):
    with tempfile.TemporaryDirectory() as t:
        path = os.path.join(t, "LANES.toml")
        with open(path, "w", encoding="utf-8") as f:
            f.write(lanes_toml(a, b, defaults))
        return lane_l2.load_lanes(path)


class Overlaps(unittest.TestCase):
    def one(self, a, b, *want, **kw):
        got = load(a, b, **kw)["warnings"]
        self.assertEqual(len(got), 1, got)
        for w in want:
            self.assertIn(w, got[0])
        return got[0]

    def none(self, a, b, **kw):
        self.assertEqual(load(a, b, **kw)["warnings"], [])

    def test_write_in_both_lanes(self):
        self.one('scope.write = ["src/x.py", "src/a.py"]', 'scope.write = ["src/x.py", "src/b.py"]',
                 "lanes.alpha scope.write 'src/x.py'", "lanes.beta scope.write 'src/x.py'", "the same path")

    def test_an_overlap_that_only_a_wildcard_makes_is_not_reported(self):
        """docs/LANES.md says * ? [ are not expanded: no warning here does not mean the lanes cannot collide."""
        self.none('scope.write = ["swarm/*.py"]', 'scope.write = ["swarm/round.py"]')
        self.none('scope.write = ["swarm/round?.py"]', 'scope.append_only = ["swarm/round1.py"]')
        self.none('scope.write = ["swarm/[rs]*.py"]', 'scope.write = ["swarm/round.py"]')
        self.one('scope.write = ["swarm/*.py"]', 'scope.write = ["swarm/*.py"]', "the same path")

    def test_write_in_one_lane_append_only_in_the_other(self):
        self.one('scope.write = ["reg.txt"]', 'scope.write = ["b/"]\nscope.append_only = ["reg.txt"]',
                 "lanes.alpha scope.write 'reg.txt'", "lanes.beta scope.append_only 'reg.txt'")
        self.one('scope.write = ["a/"]\nscope.append_only = ["reg.txt"]', 'scope.write = ["reg.txt"]',
                 "lanes.alpha scope.append_only 'reg.txt'", "lanes.beta scope.write 'reg.txt'")

    def test_dot_slash_and_repeated_slashes_are_the_same_path(self):
        for spelled in ("./src/x.py", "src//x.py", "src/./x.py", "./src///x.py"):
            self.one('scope.write = ["src/x.py"]', 'scope.write = ["%s"]' % spelled,
                     "'src/x.py'", repr(spelled), "spelled differently")
        self.one('scope.write = ["src/"]', 'scope.write = ["src"]', "spelled differently")

    def test_paths_that_differ_only_in_case(self):
        self.one('scope.write = ["docs/Guide.md"]', 'scope.write = ["docs/guide.md"]',
                 "'docs/Guide.md'", "'docs/guide.md'", "only in case", "Windows and macOS")
        self.one('scope.write = ["Docs/a.md"]', 'scope.write = ["b/"]\nscope.append_only = ["./docs/A.md"]',
                 "only in case")

    def test_a_folder_holding_the_other_lanes_file(self):
        self.one('scope.write = ["src/"]', 'scope.write = ["src/deep/x.py"]', "'src/' holds 'src/deep/x.py'")
        self.one('scope.write = ["src/deep/x.py"]', 'scope.write = ["b/"]\nscope.append_only = ["src"]',
                 "'src' holds 'src/deep/x.py'")
        self.one('scope.write = ["."]', 'scope.write = ["b.py"]', "'.' holds 'b.py'")
        self.one('scope.write = ["Src/"]', 'scope.write = ["src/x.py"]', "'Src/' holds 'src/x.py'", "only in case")

    def test_a_shared_append_only_file_is_not_reported(self):
        self.none('scope.write = ["a.py"]\nscope.append_only = ["release/allowlist.txt"]',
                  'scope.write = ["b.py"]\nscope.append_only = ["./release/Allowlist.txt"]')
        self.none('scope.write = ["a.py"]', 'scope.write = ["b.py"]',
                  defaults='scope.append_only = ["release/allowlist.txt"]')

    def test_read_scopes_and_neighbouring_names_are_not_reported(self):
        self.none('scope.write = ["src/ab/", "x.py"]\nscope.read = ["docs/"]',
                  'scope.write = ["src/a/", "x.py.bak", "docs/d.md"]\nscope.read = ["x.py"]')

    def test_one_lane_may_name_a_path_twice(self):
        self.none('scope.write = ["a.py", "./a.py", "d/", "d/x.py"]\nscope.append_only = ["a.py"]',
                  'scope.write = ["b.py"]')
        self.one('scope.write = ["a.py", "./a.py"]\nscope.append_only = ["a.py"]', 'scope.append_only = ["a.py"]',
                 "lanes.alpha scope.write 'a.py'")

    def test_every_overlap_is_reported_at_once_and_the_file_still_loads(self):
        d = load('scope.write = ["a.py", "b.py", "c.py"]', 'scope.write = ["c.py", "b.py", "a.py"]')
        self.assertEqual(len(d["warnings"]), 3, d["warnings"])
        self.assertEqual(sorted(d["lanes"]), ["alpha", "beta"])

    def test_each_pair_of_three_lanes_is_compared(self):
        lanes = {n: {"scope": {"write": ["x.py"]}} for n in ("a", "b", "c")}
        got = lane_l2.scope_overlaps(lanes)
        self.assertEqual(len(got), 3, got)

    def test_a_file_split_like_round_r7_has_no_warnings(self):
        d = load('scope.write = ["swarm/lane_l2.py", "swarm/round.py", "docs/LANES.md", "swarm/tests/test_lane_l2.py"]\n'
                 'scope.append_only = ["release/allowlist.txt", "swarm/tests/test_r7_day0.py"]',
                 'scope.write = ["swarm/rules_web.py", "swarm/mdserver/static/rules.js", "docs/RULES-PAGE.md"]\n'
                 'scope.append_only = ["pai/handoff.py", "release/allowlist.txt", "swarm/tests/test_r7_day0.py"]')
        self.assertEqual(d["warnings"], [])

    def test_the_two_lane_r7_fixture_has_its_one_shared_file(self):
        got = lane_l2.load_lanes(os.path.join(HERE, "fixtures", "lanes-R7-20261123.toml"))["warnings"]
        self.assertEqual(len(got), 1, got)
        self.assertIn("lanes.rules scope.write 'swarm/subcommands.py'", got[0])
        self.assertIn("lanes.inbox scope.append_only 'swarm/subcommands.py'", got[0])


@needs_git
class NewShowsOverlaps(test_round_l2.L2Fixture):
    def path_with(self, beta):
        path = os.path.join(self.tmp, "LANES.toml")
        with open(path, "w", encoding="utf-8") as f:
            f.write(lanes_toml('scope.write = ["src/x.py"]', beta))
        return path

    def test_preview_prints_a_warning_and_exits_0(self):
        code, out, err = self.new("--lanes", self.path_with('scope.write = ["./src/x.py"]'), write=False)
        self.assertEqual(code, 0, err + out)
        self.assertRegex(out, r"(?m)^  warning     lanes: lanes\.alpha scope\.write 'src/x\.py' and lanes\.beta "
                              r"scope\.write '\./src/x\.py': .*not refused")
        self.assertNotIn("REFUSED", out)

    def test_json_carries_the_warnings(self):
        code, out, err = self.new("--lanes", self.path_with('scope.write = ["src/x.py"]'), "--json", write=False)
        self.assertEqual(code, 0, err + out)
        got = json.loads(out)["lane_warnings"]
        self.assertEqual(len(got), 1, got)
        self.assertIn("'src/x.py'", got[0])

    def test_without_an_overlap_there_is_no_warning(self):
        path = self.path_with('scope.write = ["src/y.py"]')
        code, out, err = self.new("--lanes", path, write=False)
        self.assertEqual(code, 0, err + out)
        self.assertNotIn("warning     lanes:", out)
        code, out, err = self.new("--lanes", path, "--json", write=False)
        self.assertEqual(json.loads(out)["lane_warnings"], [])

    def test_without_a_lanes_file_the_json_list_is_empty(self):
        code, out, err = self.new("--lane", "alpha", "--json", write=False)
        self.assertEqual(code, 0, err + out)
        self.assertEqual(json.loads(out)["lane_warnings"], [])

    def test_lanes_left_out_by_lane_are_still_compared(self):
        path = self.path_with('scope.write = ["src/x.py"]')
        code, out, err = self.new("--lanes", path, "--lane", "alpha", "--json", write=False)
        self.assertEqual(code, 0, err + out)
        self.assertEqual(len(json.loads(out)["lane_warnings"]), 1, out)

    def test_write_still_creates_the_round(self):
        code, out, err = self.new("--lanes", self.path_with('scope.write = ["src/x.py"]'), "--no-l2")
        self.assertEqual(code, 0, err + out)
        self.assertIn("warning     lanes:", out)
        self.assertEqual([ln["name"] for ln in self.round_json()["lanes"]], ["alpha", "beta"])


if __name__ == "__main__":
    unittest.main()
