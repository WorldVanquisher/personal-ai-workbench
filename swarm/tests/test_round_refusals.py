"""PAIR8-20261208 waitref (W1-W3): `pai round wait --refusals`, <run>.refusals.jsonl, the masking that spares paths, and the
built-in Claude Code safety check as a fourth kind of refusal. Own isolation: the caller's environment is dropped and HOME is
a temporary folder before anything is read (tools/strict_unittest.CALLER_ENV is the list)."""
import json
import os
import re
import sys
import tempfile
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
SWARM = os.path.dirname(HERE)
sys.path.insert(0, SWARM)
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(os.path.dirname(SWARM), "tools"))
from strict_unittest import CALLER_ENV  # noqa: E402
import round_headless as rh  # noqa: E402
import round_wait  # noqa: E402

HOOK = ("PreToolUse:Bash hook error: [python3 /home/someone/workers/PAIR8-20261208/waitref/swarm/round_guard.py --settings "
        "/home/someone/bench/pai-round-home/cache/pai-PAIR8-20261208/waitref/guard-settings.json --lane waitref --round-file "
        "/srv/data/obsidian/MainVault/Agent Inbox/PAIR8-20261208/ROUND.json --work /home/someone/bench/pai-round-home/cache/"
        "pai-PAIR8-20261208/waitref --handoff /srv/data/obsidian/MainVault/Agent Inbox/PAIR8-20261208/waitref --extra-flags "
        "--more-flags-to-make-this-line-long-like-real-runs --and-more /home/someone/workers/PAIR8-20261208/waitref]: "
        "pai-swarm guard: ")
BUILTIN = ("Permission for this command was denied by a built-in Claude Code safety check: it contains a command substitution "
           "inside a redirection target. Run it in simpler steps.")


def stream(*pairs):
    """stream-json lines: for each (tool, input, result text) a tool_use and its is_error result."""
    out = []
    for i, (tool, inp, text) in enumerate(pairs):
        out.append(json.dumps({"type": "assistant", "message": {"content": [{"type": "tool_use", "id": "u%d" % i, "name": tool,
                                                                              "input": inp}]}}))
        out.append(json.dumps({"type": "user", "message": {"content": [{"type": "tool_result", "tool_use_id": "u%d" % i,
                                                                         "is_error": True, "content": text}]}}))
    return "\n".join(out)


class Isolated(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        env = mock.patch.dict(os.environ, {"HOME": self.tmp.name})
        env.start()
        self.addCleanup(env.stop)
        for k in CALLER_ENV:
            os.environ.pop(k, None)


class Masking(Isolated):
    def test_a_long_path_and_a_file_name_are_not_keys(self):
        for text in ("cannot tell where this command writes ('/home/a/cache/pai-PAIR7-20261208/roundfix/nogit-bin/$n')",
                     "writes /srv/data/obsidian/MainVault/Agent Inbox/PAIR8-20261208/waitref/NEXT-PR-with-a-long-name-0123456789.md",
                     "reads test_round_handoff_check_with_a_very_long_name_0123.py",
                     "rm pai-PAIR7-20261208-roundfix-nogit-bin-aaaaaaaaaa/x"):
            self.assertEqual(rh.mask_secrets(text), text)

    def test_real_key_shapes_are_still_masked(self):
        for secret in ("sk-ant-api03-AbCdEfGhIjKlMnOp", "ghp_0123456789abcdefghijABCDEFGHIJ", "AKIAIOSFODNN7EXAMPLE",
                       "0123456789abcdef0123456789abcdef0123"):
            self.assertNotIn(secret, rh.mask_secrets("token %s here" % secret).replace("here", ""), secret)
        for text in ("API_KEY=abc123", "Authorization: Bearer abcdefghijkl", "curl https://user:hunter2@host/x",
                     "OPENAI_API_KEY=whatever", "export SECRET_TOKEN=zzz"):
            self.assertIn("[redacted]", rh.mask_secrets(text), text)
            self.assertNotIn("hunter2", rh.mask_secrets(text))

    def test_a_real_hook_line_keeps_the_path_in_the_reason(self):
        found = rh.refusal_full(HOOK + "cannot tell where this command writes ('/home/someone/cache/pai-PAIR7-20261208/"
                                "roundfix/nogit-bin/$n'); with task paths set, write to a literal path [Bash]")
        self.assertEqual(found[0], "guard")
        self.assertIn("/home/someone/cache/pai-PAIR7-20261208/roundfix/nogit-bin/$n", found[1])
        self.assertNotIn("[redacted]/$n", found[1])


class Records(Isolated):
    def test_every_refusal_has_kind_full_reason_command_and_tool(self):
        long_reason = "`rm $W/replay`: " + "a pattern can reach files you did not create. " * 8 + "[Bash]"
        text = stream(("Bash", {"command": "git add -A\ngit commit -m x"}, HOOK + long_reason),
                      ("Bash", {"command": "echo $(date)>x"}, BUILTIN),
                      ("Edit", {"file_path": "/etc/hosts"}, "Permission to use Edit has been denied."),
                      ("Bash", {"command": "ls"}, "Action blocked by the auto mode classifier: no"),
                      ("Bash", {"command": "ls"}, "Exit code 1\npai-swarm guard: only printed by a test"))
        recs = rh.refusal_records(text)
        self.assertEqual([r["kind"] for r in recs], ["guard", "builtin", "permission", "classifier"])
        self.assertEqual(recs[0]["reason"], long_reason)  # whole, beyond the 120 of the end-of-run line
        self.assertEqual(recs[0]["command"], "git add -A\ngit commit -m x")
        self.assertEqual((recs[2]["tool"], recs[2]["command"]), ("Edit", "/etc/hosts"))
        self.assertTrue(recs[1]["reason"].startswith("Permission for this command was denied by a built-in Claude Code"))
        ref = rh.refusals_in(text)
        self.assertEqual({k: ref[k] for k in ("guard", "permission", "classifier", "builtin")},
                         {"guard": 1, "permission": 1, "classifier": 1, "builtin": 1})
        self.assertEqual(len(ref["first"]), 3)
        self.assertTrue(all(len(x) <= 120 + 15 for x in ref["first"]))

    def test_commands_and_reasons_are_masked(self):
        recs = rh.refusal_records(stream(("Bash", {"command": "curl -H 'Authorization: Bearer abcdefghijklmnop' x\nexport API_KEY=sk-abcdefghijkl"},
                                          HOOK + "denied for ghp_0123456789abcdefghijABCDEFGHIJ [Bash]")))
        blob = json.dumps(recs)
        for secret in ("abcdefghijklmnop", "sk-abcdefghijkl", "ghp_0123456789abcdefghijABCDEFGHIJ"):
            self.assertNotIn(secret, blob)

    def test_builtin_is_shown_in_the_count_only_when_there_is_one(self):
        self.assertEqual(rh.refused_lines({"guard": 1, "permission": 0, "classifier": 0, "first": []})[0],
                         "  refused  guard 1, permission 0, classifier 0")
        self.assertEqual(rh.refused_lines({"guard": 0, "permission": 0, "classifier": 0, "builtin": 2, "first": []})[0],
                         "  refused  guard 0, permission 0, classifier 0, builtin 2")

    def test_the_jsonl_has_one_line_per_refusal(self):
        path = os.path.join(self.tmp.name, "x.refusals.jsonl")
        recs = rh.refusal_records(stream(("Bash", {"command": "a"}, BUILTIN), ("Bash", {"command": "b"}, BUILTIN)))
        self.assertTrue(rh.write_refusals(path, recs))
        with open(path) as f:
            self.assertEqual([json.loads(x)["command"] for x in f], ["a", "b"])
        self.assertFalse(rh.write_refusals(os.path.join(self.tmp.name, "gone", "x"), recs))


class Listing(Isolated):
    def lane(self, recs, output=None):
        work = os.path.join(self.tmp.name, "work")
        os.makedirs(os.path.join(work, "headless"), exist_ok=True)
        rel = "headless/r.refusals.jsonl"
        rh.write_refusals(os.path.join(work, rel), recs)
        return {"work_dir": work}, {"refused": {"file": rel}, "output": output}

    def test_each_refusal_is_listed_with_its_command_first_line_and_line_count(self):
        recs = rh.refusal_records(stream(("Bash", {"command": "x" * 400 + "\nsecond\nthird"}, HOOK + "no [Bash]"),
                                         ("Bash", {"command": "ls"}, BUILTIN)))
        ln, ev = self.lane(recs)
        lines = round_wait.refusal_lines(ln, ev)
        self.assertEqual(lines[0], "  refusals 2")
        self.assertEqual(lines[1], "    1. [guard] no [Bash]")
        self.assertRegex(lines[2], r"^       Bash: x{299}…  \(3 lines\)$")
        self.assertTrue(lines[3].startswith("    2. [builtin] Permission for this command was denied"))
        self.assertEqual(lines[4], "       Bash: ls")

    def test_with_no_file_the_output_is_read(self):
        out = os.path.join(self.tmp.name, "o.out")
        with open(out, "w") as f:
            f.write(stream(("Bash", {"command": "ls"}, BUILTIN)))
        lines = round_wait.refusal_lines({"work_dir": self.tmp.name}, {"refused": {"file": "gone"}, "output": out})
        self.assertEqual(lines[0], "  refusals 1")
        self.assertEqual(round_wait.refusal_lines({"work_dir": "/nonexistent"}, {"output": "/nonexistent/x"})[0][:11], "  refusals ")
        self.assertIn("not readable", round_wait.refusal_lines({"work_dir": "/nonexistent"}, {"output": "/nonexistent/x"})[0])

    def test_none_says_none(self):
        ln, ev = self.lane([])
        self.assertEqual(round_wait.refusal_lines(ln, ev), ["  refusals none"])


if __name__ == "__main__":
    unittest.main()
