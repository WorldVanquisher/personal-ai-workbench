"""`review = true` in LANES.toml: `pai round new` adds a review lane `<lane>rev` (docs/LANES.md). Temporary folders and
disposable repositories only; no real round is read."""
import json
import os
import shlex
import subprocess
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
sys.path.insert(0, HERE)
import lane_l2  # noqa: E402
import test_round_l2  # noqa: E402  (the module, so its test classes are not collected here a second time)
from test_round_new import needs_git  # noqa: E402

HEAD = '''format = "pai-lanes/1"
round = "R9-TEST"
[defaults]
agent = "claude"
'''
ALPHA = '''
[lanes.alpha]
prefix = "R9-ALP"
goal = "alpha's goal"
items = "R9-ALP-001..R9-ALP-005"
scope.write = ["src/alpha/"]
%s
'''
BETA = '''
[lanes.beta]
prefix = "R9-BET"
goal = "beta's goal"
items = "R9-BET-001..R9-BET-002"
scope.write = ["src/beta/"]
'''


def load(text, files=None):
    """load_lanes() of `text` in a temporary folder that also holds `files` {name: text}."""
    with tempfile.TemporaryDirectory() as t:
        for k, v in (files or {}).items():
            with open(os.path.join(t, k), "w", encoding="utf-8") as f:
                f.write(v)
        path = os.path.join(t, "LANES.toml")
        with open(path, "w", encoding="utf-8") as f:
            f.write(text)
        return lane_l2.load_lanes(path)


def refused(text, files=None):
    try:
        load(text, files)
    except lane_l2.L2Error as e:
        return str(e)
    raise AssertionError("not refused")


class Expansion(unittest.TestCase):
    def test_without_review_nothing_changes(self):
        doc = load(HEAD + ALPHA % "" + BETA)
        self.assertEqual(list(doc["lanes"]), ["alpha", "beta"])
        self.assertFalse(any("review" in d for d in doc["lanes"].values()))
        doc = load(HEAD + ALPHA % "review = false" + BETA)
        self.assertEqual(list(doc["lanes"]), ["alpha", "beta"])

    def test_review_true_adds_the_review_lane_after_its_lane(self):
        doc = load(HEAD + ALPHA % "review = true\nmodel = \"m1\"" + BETA)
        self.assertEqual(list(doc["lanes"]), ["alpha", "alpharev", "beta"])
        r = doc["lanes"]["alpharev"]
        self.assertEqual(r["name"], "alpharev")
        self.assertEqual(r["prefix"], "R9-ALP-REV")
        self.assertEqual(r["items"], ["R9-ALP-REV-001"])
        self.assertEqual(r["agent"], "claude")
        self.assertEqual(r["model"], "m1")
        self.assertEqual(r["review_of"], {"lane": "alpha", "items": "R9-ALP-001..R9-ALP-005"})
        self.assertEqual(r["scope"].get("write"), [lane_l2.REVIEW_SCRATCH + "/alpharev"])  # a path that names nothing in the repository
        self.assertFalse(r["scope"].get("append_only"))
        self.assertNotIn("review", r)
        self.assertEqual(doc["warnings"], [])

    def test_defaults_review_true_reviews_every_lane(self):
        doc = load(HEAD + "review = true\n" + ALPHA % "" + BETA)
        self.assertEqual(list(doc["lanes"]), ["alpha", "alpharev", "beta", "betarev"])
        self.assertEqual(doc["warnings"], [])  # the review lanes' placeholder paths differ: no "same path" warning

    def test_refusals_say_why(self):
        self.assertIn("already defines lanes.alpharev", refused(HEAD + ALPHA % "review = true" + ALPHA.replace(
            "alpha", "alpharev").replace("R9-ALP", "R9-ARV") % ""))
        # a review lane that asks for a review of its own
        two = ALPHA % "" + ALPHA.replace("alpha", "alpharev").replace("R9-ALP", "R9-ARV") % "review = true"
        self.assertIn("review lane", refused(HEAD + two))
        self.assertIn("true or false", refused(HEAD + ALPHA % 'review = "yes"'))
        self.assertIn("does-not-exist.md", refused(HEAD + ALPHA % 'review = true\nreview_template = "does-not-exist.md"'))
        self.assertIn("only applies to the review lane", refused(HEAD + ALPHA % 'review_template = "t.md"', {"t.md": "x"}))
        self.assertIn("is empty", refused(HEAD + ALPHA % 'review = true\nreview_template = "t.md"', {"t.md": " \n"}))
        long = "x" * 38
        self.assertIn("not valid", refused(HEAD + (ALPHA % "review = true").replace("alpha", long)))
        clash = ALPHA % "review = true" + BETA.replace("R9-BET", "R9-ALP-REV")
        self.assertIn("prefix R9-ALP-REV", refused(HEAD + clash))

    def test_template_path_is_taken_from_the_lanes_file_folder(self):
        doc = load(HEAD + ALPHA % 'review = true\nreview_template = "t.md"', {"t.md": "Review {{REVIEWED_LANE}}\n"})
        t = doc["lanes"]["alpharev"]["review_template"]
        self.assertTrue(os.path.isabs(t) and t.endswith("t.md"))

    def test_the_builtin_template_is_packaged_and_lists_its_placeholders(self):
        from pai import promptlib
        p = promptlib.read(os.path.join(promptlib.PACKAGED, "review-lane.md"))
        self.assertEqual(p.problems, [])
        self.assertEqual(sorted(set(p.used()) - set(p.declared)), [])
        self.assertEqual(lane_l2.REVIEW_TEMPLATE, "review-lane.md")
        text = p.full()
        for need in ("REVIEW.md", "DONE", "blocker", "major", "patch"):
            self.assertIn(need, text)


@needs_git
class RoundNewWithReview(test_round_l2.L2Fixture):
    def lanes_text(self, extra=""):
        return HEAD + ALPHA % ("review = true\n" + extra) + BETA

    def put(self, text, name="LANES.toml"):
        path = os.path.join(self.tmp, name)
        with open(path, "w", encoding="utf-8") as f:
            f.write(text)
        return path

    def test_preview_shows_the_review_lane_and_creates_nothing(self):
        code, out, err = self.new("--lanes", self.put(self.lanes_text()), write=False)
        self.assertEqual(code, 0, err + out)
        self.assertRegex(out, r"lane alpharev .*\n")
        self.assertIn("review lane of alpha (R9-ALP-001..R9-ALP-005); writes only its handoff and work folders", out)
        self.assertFalse(os.path.exists(os.path.join(self.vault, "Agent Inbox", "R9-TEST")))

    def test_write_creates_a_plain_lane_with_its_own_worktree_queue_and_prompt(self):
        code, out, err = self.new("--lanes", self.put(self.lanes_text()))
        self.assertEqual(code, 0, err + out)
        r = self.round_json()
        self.assertEqual([x["name"] for x in r["lanes"]], ["alpha", "alpharev", "beta"])
        rev = r["lanes"][1]
        self.assertEqual(rev["branch"], "worker/R9-TEST/alpharev")
        self.assertTrue(os.path.isdir(rev["worktree"]))
        self.assertTrue(os.path.isfile(os.path.join(rev["work_dir"], "queue")))
        with open(rev["prompt_file"], encoding="utf-8") as f:
            prompt = f.read()
        self.assertIn("Independent review of lane alpha (round R9-TEST)", prompt)
        # the reviewed lane's handoff folder, whole (the review lane's own folder starts with the same text)
        self.assertIn("`%s`" % r["lanes"][0]["handoff_dir"], prompt)
        self.assertEqual(rev["def"]["git"], "read-only")
        self.assertIn(os.path.join(rev["handoff_dir"], "REVIEW.md"), prompt)
        self.assertNotRegex(prompt, r"\{\{(REVIEW|HANDOFF_DIR|WORK_DIR|LANE|RUN_ID)")
        with open(os.path.join(rev["worktree"], "CLAUDE.local.md"), encoding="utf-8") as f:
            l2 = f.read()
        self.assertIn("write only into your handoff folder", l2)
        self.assertNotIn("Scope: the whole repository", l2)
        # the guard of the review lane: without an allowed path it lets the whole worktree be written, so the lane has one
        # that names nothing; a write in the worktree is refused, in its handoff and work folders it is allowed
        import round_guard
        self.assertEqual(round_guard.scope_allow(rev), [lane_l2.REVIEW_SCRATCH + "/alpharev"])
        hook = [h["hooks"][0]["command"] for h in round_guard.build_settings(r, rev)["hooks"]["PreToolUse"]
                if h["matcher"].startswith("Edit")][0]
        for where, want in ((rev["worktree"], 2), (rev["handoff_dir"], 0), (rev["work_dir"], 0)):
            res = subprocess.run(shlex.split(hook), input=json.dumps({"tool_name": "Write", "tool_input": {
                "file_path": os.path.join(where, "src", "x.py") if where == rev["worktree"] else os.path.join(where, "REVIEW.md")}}),
                capture_output=True, text=True)
            self.assertEqual(res.returncode, want, where + res.stderr)
        self.assertEqual(lane_l2.check_l2(r, "alpharev"), [])
        self.assertEqual(lane_l2.check_l2(r, "alpha"), [])

    def test_a_custom_template_is_the_task_book(self):
        self.put("Custom book for {{REVIEWED_LANE}} in {{REVIEWED_HANDOFF}}\n", "mine.md")
        code, out, err = self.new("--lanes", self.put(self.lanes_text('review_template = "mine.md"')))
        self.assertEqual(code, 0, err + out)
        rev = self.round_json()["lanes"][1]
        with open(rev["prompt_file"], encoding="utf-8") as f:
            prompt = f.read()
        self.assertIn("Custom book for alpha in ", prompt)
        self.assertNotIn("Independent review of lane alpha (round", prompt)

    def test_an_unknown_placeholder_in_a_custom_template_refuses(self):
        self.put("Book {{NO_SUCH_THING}}\n", "mine.md")
        code, out, err = self.new("--lanes", self.put(self.lanes_text('review_template = "mine.md"')))
        self.assertNotEqual(code, 0)
        self.assertIn("NO_SUCH_THING", err + out)
        self.assertFalse(os.path.exists(os.path.join(self.vault, "Agent Inbox", "R9-TEST", "ROUND.json")))

    def test_refused_file_writes_nothing(self):
        code, out, err = self.new("--lanes", self.put(self.lanes_text('review_template = "gone.md"')))
        self.assertNotEqual(code, 0)
        self.assertIn("gone.md", err + out)
        self.assertFalse(os.path.exists(os.path.join(self.vault, "Agent Inbox", "R9-TEST", "ROUND.json")))

    def test_status_lists_it_as_an_ordinary_lane(self):
        self.new("--lanes", self.put(self.lanes_text()))
        path = os.path.join(self.vault, "Agent Inbox", "R9-TEST", "ROUND.json")
        code, out, err = self.run_round("status", path, "--json")
        self.assertIn(code, (0, 1), err + out)
        rows = json.loads(out)
        rows = rows["lanes"] if isinstance(rows, dict) else rows
        self.assertEqual([x["lane"] if "lane" in x else x["name"] for x in rows], ["alpha", "alpharev", "beta"])


if __name__ == "__main__":
    unittest.main()
