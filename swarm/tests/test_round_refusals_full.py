"""PAIR10-20261210 refmulti (R1, R2): <run>.refusals.jsonl keeps the whole refused command (`command_full`, masked, cut at
REFUSE_COMMAND_FULL characters with the number cut off in `command_full_cut`), and `pai round wait --refusals` shows what a
multi-line command really ran: the first line, every line outside a here-document, and `(here-document: N lines not shown)`
for each body; `--full` shows the whole command. Own isolation: the caller's environment is dropped and HOME is a temporary
folder before anything is read (tools/strict_unittest.CALLER_ENV is the list)."""
import argparse
import io
import json
import os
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

GUARD = "pai-swarm guard: cannot parse this command to check where it writes [Bash]"
HEREDOC = "\n".join(["W=/opt/work; cd $W",
                     "cat > $W/probe.py <<'EOF'",
                     "import os",
                     "print(os.getcwd())",
                     "EOF",
                     "python3 $W/probe.py",
                     "rm /opt/work/probe.py"])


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

    def lane(self, recs):
        work = os.path.join(self.tmp.name, "work")
        os.makedirs(os.path.join(work, "headless"), exist_ok=True)
        rel = "headless/r.refusals.jsonl"
        self.assertTrue(rh.write_refusals(os.path.join(work, rel), recs))
        return {"work_dir": work}, {"refused": {"file": rel}, "output": None}


class FullCommand(Isolated):
    """R1: the record keeps the whole command."""

    def test_the_whole_command_is_kept_after_the_old_fields_in_their_order(self):
        cmd = "echo start\n" + "x" * 5000 + "\necho end"
        rec = rh.refusal_records(stream(("Bash", {"command": cmd}, GUARD)))[0]
        self.assertEqual(list(rec)[:4], ["kind", "reason", "command", "tool"])  # the old fields, the old order
        self.assertEqual(list(rec)[-1], "command_full")
        self.assertEqual(len(rec["command"]), rh.REFUSE_COMMAND)  # unchanged: still cut at 4000
        self.assertEqual(rec["command_full"], cmd)
        self.assertNotIn("command_full_cut", rec)

    def test_the_timestamp_stays_where_it_was(self):
        lines = stream(("Bash", {"command": "ls"}, GUARD)).split("\n")
        ev = json.loads(lines[1])
        ev["timestamp"] = "2026-12-10T07:00:00Z"
        rec = rh.refusal_records("\n".join([lines[0], json.dumps(ev)]))[0]
        self.assertEqual(list(rec), ["kind", "reason", "command", "tool", "at", "command_full"])

    def test_the_whole_command_is_masked(self):
        cmd = "cat > /opt/x.sh <<'EOF'\ncurl -H 'Authorization: Bearer abcdefghijklmnop' https://example.invalid\nEOF\n" \
              "export API_KEY=sk-abcdefghijkl0123\nbash /opt/x.sh"
        rec = rh.refusal_records(stream(("Bash", {"command": cmd}, GUARD)))[0]
        for secret in ("abcdefghijklmnop", "sk-abcdefghijkl0123"):
            self.assertNotIn(secret, rec["command_full"])
        self.assertIn("[redacted]", rec["command_full"])
        self.assertIn("/opt/x.sh", rec["command_full"])  # a path is not a secret

    def test_a_very_long_command_is_cut_and_says_how_much(self):
        cmd = "y" * (rh.REFUSE_COMMAND_FULL + 1234)
        cmd = "echo a\n" + "\n".join(cmd[i:i + 80] for i in range(0, len(cmd), 80))
        rec = rh.refusal_records(stream(("Bash", {"command": cmd}, GUARD)))[0]
        self.assertEqual(rh.REFUSE_COMMAND_FULL, 8192)
        self.assertEqual(len(rec["command_full"]), rh.REFUSE_COMMAND_FULL)
        self.assertEqual(rec["command_full_cut"], len(cmd) - rh.REFUSE_COMMAND_FULL)
        self.assertEqual(list(rec)[-2:], ["command_full", "command_full_cut"])

    def test_the_jsonl_round_trips_and_an_old_record_without_the_field_is_read(self):
        recs = rh.refusal_records(stream(("Bash", {"command": HEREDOC}, GUARD)))
        old = {"kind": "guard", "reason": "old record", "command": "ls\npwd", "tool": "Bash"}
        ln, ev = self.lane(recs + [old])
        with open(os.path.join(ln["work_dir"], ev["refused"]["file"])) as f:
            back = [json.loads(x) for x in f]
        self.assertEqual(back[0]["command_full"], HEREDOC)
        lines = round_wait.refusal_lines(ln, ev)
        self.assertEqual(lines[0], "  refusals 2")
        self.assertIn("       Bash: ls  (2 lines)", lines)  # the old record reads as before


class Listing(Isolated):
    """R2: what `wait --refusals` shows of a command."""

    def test_a_heredoc_shows_the_lines_that_run_and_counts_the_body(self):
        ln, ev = self.lane(rh.refusal_records(stream(("Bash", {"command": HEREDOC}, GUARD))))
        lines = round_wait.refusal_lines(ln, ev)
        pad = " " * len("       Bash: ")
        self.assertEqual(lines[2:], ["       Bash: W=/opt/work; cd $W  (7 lines)",
                                     pad + "cat > $W/probe.py <<'EOF'",
                                     pad + "(here-document: 2 lines not shown; --full shows them)",
                                     pad + "python3 $W/probe.py",
                                     pad + "rm /opt/work/probe.py"])

    def test_full_shows_every_line(self):
        ln, ev = self.lane(rh.refusal_records(stream(("Bash", {"command": HEREDOC}, GUARD))))
        lines = round_wait.refusal_lines(ln, ev, full=True)
        pad = " " * len("       Bash: ")
        self.assertEqual(lines[2:], ["       Bash: W=/opt/work; cd $W"] + [pad + x for x in HEREDOC.split("\n")[1:]])

    def test_a_single_line_command_reads_as_before_with_or_without_full(self):
        ln, ev = self.lane(rh.refusal_records(stream(("Bash", {"command": "ls -la /opt"}, GUARD),
                                                     ("Bash", {"command": "z" * 400}, GUARD))))
        self.assertEqual(round_wait.refusal_lines(ln, ev)[2], "       Bash: ls -la /opt")
        self.assertEqual(round_wait.refusal_lines(ln, ev)[4], "       Bash: " + "z" * 299 + "…")
        self.assertEqual(round_wait.refusal_lines(ln, ev, full=True)[4], "       Bash: " + "z" * 400)

    def test_a_multi_line_command_without_a_heredoc_reads_as_before(self):
        ln, ev = self.lane(rh.refusal_records(stream(("Bash", {"command": "git add -A\ngit commit -m x"}, GUARD))))
        self.assertEqual(round_wait.refusal_lines(ln, ev)[2:], ["       Bash: git add -A  (2 lines)"])

    def test_heredoc_forms(self):
        parts = round_wait.command_parts
        # <<- strips leading tabs from the end line; "EOF" in double quotes; two bodies on one line, in order
        self.assertEqual(parts("cat <<-END\n\tbody\n\tEND\nnext"), [("line", "cat <<-END"), ("body", 1), ("line", "next")])
        self.assertEqual(parts('cat <<"EOF" > f\na\nb\nEOF'), [("line", 'cat <<"EOF" > f'), ("body", 2)])
        self.assertEqual(parts("paste <<A /dev/stdin <<B\n1\nA\n2\n3\nB\nwc"),
                         [("line", "paste <<A /dev/stdin <<B"), ("body", 1), ("body", 2), ("line", "wc")])
        # a here-string and a shift are not heredocs
        self.assertEqual(parts("cat <<< hi\necho $((1<<2))"), [("line", "cat <<< hi"), ("line", "echo $((1<<2))")])
        # no end line: nothing is hidden (bash would read to the end, but a misread must never hide what runs)
        self.assertEqual(parts("echo '<<EOF'\nrm -rf /opt/x"), [("line", "echo '<<EOF'"), ("line", "rm -rf /opt/x")])

    def test_a_cut_command_says_so(self):
        cmd = "cat > /opt/f <<'EOF'\n" + "\n".join("line %d" % i for i in range(3000)) + "\nEOF\nrun /opt/f"
        rec = rh.refusal_records(stream(("Bash", {"command": cmd}, GUARD)))[0]
        self.assertGreater(rec["command_full_cut"], 0)
        ln, ev = self.lane([rec])
        for full in (False, True):
            text = "\n".join(round_wait.refusal_lines(ln, ev, full=full))
            self.assertIn("(%d more characters were cut when the refusal was recorded)" % rec["command_full_cut"], text)

    def test_wait_main_passes_full_and_full_alone_lists_the_refusals(self):
        seen = []

        def fake(r, ln, output=None, refusals=False, full=False):
            seen.append((refusals, full))
            return ["lane x"], True, False
        args = dict(targets=["x"], round_file=None, timeout=None, strict_handoff=False)
        with mock.patch.object(round_wait, "split_targets", return_value=("/nonexistent/ROUND.json", ["x"])), \
                mock.patch.object(round_wait.rnd, "load_round", return_value={"lanes": [{"name": "x"}]}), \
                mock.patch.object(round_wait.rnd, "lane", side_effect=lambda r, n: r["lanes"][0]), \
                mock.patch.object(round_wait, "going", return_value=False), \
                mock.patch.object(round_wait, "live_output", return_value=None), \
                mock.patch.object(round_wait, "full_summary", side_effect=fake):
            for flags in ({"refusals": True}, {"refusals": True, "full": True}, {"full": True}, {}):
                round_wait.main(argparse.Namespace(**args, **flags), {}, io.StringIO())
        self.assertEqual(seen, [(True, False), (True, True), (True, True), (False, False)])



class ReviewFollowUp(Isolated):
    """refmultirev: a single-line command reads as before even when it was cut; `cat<<EOF` is a here-document; the
    command line has --full."""

    def test_a_cut_single_line_command_reads_as_before_without_full(self):
        rec = rh.refusal_records(stream(("Bash", {"command": "echo " + "a" * 9000}, GUARD)))[0]
        self.assertGreater(rec["command_full_cut"], 0)
        ln, ev = self.lane([rec])
        self.assertEqual(round_wait.refusal_lines(ln, ev)[2:], ["       Bash: echo " + "a" * 294 + "\u2026"])
        self.assertIn("(%d more characters were cut when the refusal was recorded)" % rec["command_full_cut"],
                      "\n".join(round_wait.refusal_lines(ln, ev, full=True)))

    def test_a_heredoc_with_no_space_before_it(self):
        self.assertEqual(round_wait.command_parts("cat<<EOF >f\nbody\nEOF\nrun"),
                         [("line", "cat<<EOF >f"), ("body", 1), ("line", "run")])
        self.assertEqual(round_wait.command_parts("echo $((1<<2))\n2"), [("line", "echo $((1<<2))"), ("line", "2")])

    def test_the_wait_command_line_has_full(self):
        import round as rnd
        a = rnd.parser().parse_args(["wait", "x", "--refusals", "--full"])
        self.assertTrue(a.full and a.refusals)
        self.assertFalse(rnd.parser().parse_args(["wait", "x"]).full)


if __name__ == "__main__":
    unittest.main()
