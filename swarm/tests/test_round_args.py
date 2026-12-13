"""O5: every `pai round` subcommand that reads a round takes its ROUND.json both ways, positionally and as --round-file.

The subcommands are read from the parser itself (round.parser()), not from a list kept here: a subcommand added later
that takes the round file only one way, or not at all without being named in NO_ROUND_FILE, makes these tests fail.
"""
import argparse
import contextlib
import io
import os
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.dirname(HERE))
import round as rnd  # noqa: E402

# The subcommands that do not read a round at all, each with its reason. Nothing else may be missing the round file.
NO_ROUND_FILE = {
    "new": "opens a round: there is no ROUND.json yet",
    "night": "reads many rounds: its own list of round names or ROUND.json files, or the rounds of --since in the vault",
    "receipt": "records a test run in a checkpoint folder (--dir), not in a round",
    "route": "reads round.toml's [routing] only",
}
F = "/nonexistent/pai-round-args/R1/ROUND.json"
G = "/nonexistent/pai-round-args/R2/ROUND.json"


def leaves(p, path=()):
    """(path, parser) of every subcommand that has no subcommands of its own."""
    subs = [a for a in p._actions if isinstance(a, argparse._SubParsersAction)]
    if not subs:
        return [(list(path), p)]
    out = []
    for name, child in subs[0].choices.items():
        out += leaves(child, path + (name,))
    return out


def has_round_file_option(p):
    return any("--round-file" in a.option_strings for a in p._actions)


def required_argv(p):
    """(positionals, options): placeholder values for what the subcommand requires, the round file left out."""
    pos, opts = [], []
    for a in p._actions:
        if a.dest == rnd.ROUND_FILE_POS or isinstance(a, argparse._HelpAction):
            continue
        if not a.option_strings and a.nargs not in ("?", "*"):
            pos.append("alpha")
        elif a.option_strings and a.required:
            opts += [a.option_strings[0], a.choices[0] if a.choices else "x"]
    return pos, opts


def parse(argv):
    err = io.StringIO()
    with contextlib.redirect_stderr(err):
        try:
            return rnd.parser().parse_args(argv), None
        except SystemExit as e:
            return e.code, err.getvalue()


class BothForms(unittest.TestCase):
    def readers(self):
        found = [(path, p) for path, p in leaves(rnd.parser()) if path[0] not in NO_ROUND_FILE]
        self.assertGreater(len(found), 15)  # the walk itself works
        return found

    def test_exempt_list_is_exact(self):
        # a subcommand without --round-file must be named in NO_ROUND_FILE, and every name there must still exist
        missing = sorted(" ".join(path) for path, p in leaves(rnd.parser()) if not has_round_file_option(p))
        self.assertEqual(missing, sorted(NO_ROUND_FILE))

    def test_positional_and_option_give_the_same_path(self):
        for path, p in self.readers():
            with self.subTest(cmd=" ".join(path)):
                self.assertTrue(has_round_file_option(p))
                pos, opts = required_argv(p)
                a1, e1 = parse(path + pos + [F] + opts)
                a2, e2 = parse(path + pos + opts + ["--round-file", F])
                self.assertIsNone(e1, "positional form refused: %s" % e1)
                self.assertIsNone(e2, "--round-file form refused: %s" % e2)
                self.assertEqual(a1.round_file, F)
                self.assertEqual(a2.round_file, F)
                # the private dests do not leak into the namespace the commands see
                for a in (a1, a2):
                    self.assertFalse(hasattr(a, rnd.ROUND_FILE_POS) or hasattr(a, rnd.ROUND_FILE_OPT))
                # the lanes and other positionals are what they were
                self.assertEqual({k: v for k, v in vars(a1).items() if k != "round_file"},
                                 {k: v for k, v in vars(a2).items() if k != "round_file"})

    def test_neither_form_leaves_the_default(self):
        for path, p in self.readers():
            with self.subTest(cmd=" ".join(path)):
                pos, opts = required_argv(p)
                a, e = parse(path + pos + opts)
                self.assertIsNone(e)
                self.assertIsNone(a.round_file)

    def test_both_forms_different_is_a_usage_error(self):
        for path, p in self.readers():
            with self.subTest(cmd=" ".join(path)):
                pos, opts = required_argv(p)
                code, err = parse(path + pos + [F] + opts + ["--round-file", G])
                self.assertEqual(code, 2)
                self.assertIn("usage: pai round %s" % " ".join(path), err)
                self.assertIn(F, err)
                self.assertIn(G, err)

    def test_both_forms_naming_the_same_round_are_accepted(self):
        folder = os.path.dirname(F)
        for path, p in self.readers():
            with self.subTest(cmd=" ".join(path)):
                pos, opts = required_argv(p)
                a, e = parse(path + pos + [F] + opts + ["--round-file", F])
                self.assertIsNone(e)
                self.assertEqual(a.round_file, F)
                a, e = parse(path + pos + [F] + opts + ["--round-file", folder + "/"])
                self.assertIsNone(e, "a state folder and its ROUND.json are the same round")

    def test_help_lists_both_forms(self):
        for path, p in self.readers():
            with self.subTest(cmd=" ".join(path)):
                text = p.format_help()
                self.assertIn("--round-file ROUND.json", text)
                usage = p.format_usage()
                self.assertTrue("[ROUND.json]" in usage or "LANE|ROUND.json" in usage, usage)


class Positions(unittest.TestCase):
    def test_lane_first_or_round_file_first(self):
        for argv in (["next", "alpha", F], ["next", F, "alpha"], ["next", "alpha", "--round-file", F]):
            with self.subTest(argv=argv):
                a, e = parse(argv)
                self.assertIsNone(e)
                self.assertEqual((a.lane, a.round_file), ("alpha", F))

    def test_round_file_without_lane_is_refused(self):
        code, err = parse(["next", F])
        self.assertEqual(code, 2)
        self.assertIn("the lane is missing", err)

    def test_metrics_lane_is_optional(self):
        a, _ = parse(["metrics", F])
        self.assertEqual((a.lane, a.round_file), (None, F))
        a, _ = parse(["metrics", "alpha", F])
        self.assertEqual((a.lane, a.round_file), ("alpha", F))

    def test_launch_lists_hold_the_round_file_anywhere(self):
        for argv in (["launch", "a", "b", F], ["launch", F, "a", "b"], ["launch", "a", F, "b"]):
            with self.subTest(argv=argv):
                a, e = parse(argv)
                self.assertIsNone(e)
                self.assertEqual((a.lane, a.more_lanes, a.round_file), ("a", ["b"], F))
        a, _ = parse(["launch", "a"])
        self.assertEqual((a.lane, a.more_lanes, a.round_file), ("a", [], None))

    def test_wait_targets_and_option(self):
        a, _ = parse(["wait", "a", F, "b"])
        self.assertEqual((a.targets, a.round_file), (["a", "b"], F))
        a, _ = parse(["wait", "a", "--round-file", F])
        self.assertEqual((a.targets, a.round_file), (["a"], F))
        self.assertEqual(parse(["wait", F, G])[0], 2)

    def test_round_folder_positional_is_kept_as_written(self):
        with tempfile.TemporaryDirectory() as d:
            a, _ = parse(["status", d])
            self.assertEqual(a.round_file, d)  # find_round() turns a folder into its ROUND.json, as before
            with open(os.path.join(d, "ROUND.json"), "w") as f:
                f.write("{}")
            a, _ = parse(["launch", "alpha", d])  # a folder with a ROUND.json is the round file, not a lane
            self.assertEqual((a.more_lanes, a.round_file), ([], d))


class Dispatch(unittest.TestCase):
    """main() reads the same file whichever way it was given: same exit code, same message."""

    def test_every_reader_reaches_the_same_file(self):
        with tempfile.TemporaryDirectory() as d:
            cfg = os.path.join(d, "round.toml")
            with open(cfg, "w") as f:
                f.write("")
            missing = os.path.join(d, "gone", "ROUND.json")
            for path, p in BothForms.readers(self):
                with self.subTest(cmd=" ".join(path)):
                    pos, opts = required_argv(p)
                    runs = []
                    for argv in (path + pos + [missing] + opts, path + pos + opts + ["--round-file", missing]):
                        err, out = io.StringIO(), io.StringIO()
                        with contextlib.redirect_stderr(err), contextlib.redirect_stdout(out):
                            rc = rnd.main(["--config", cfg] + argv)
                        runs.append((rc, err.getvalue(), out.getvalue()))
                    self.assertEqual(runs[0], runs[1])
                    self.assertNotEqual(runs[0][0], 0)
                    self.assertIn(missing, runs[0][1] + runs[0][2])



class DocsUsage(unittest.TestCase):
    """docs/ROUND*.md: a usage line that shows the round file shows both forms, with the metavar ROUND.json."""

    def test_usage_lines_show_both_forms(self):
        docs = os.path.join(os.path.dirname(os.path.dirname(HERE)), "docs")
        for name in ("ROUND.md", "ROUND.zh-CN.md"):
            with open(os.path.join(docs, name), encoding="utf-8") as f:
                lines = f.read().splitlines()
            for n, line in enumerate(lines, 1):
                if not line.startswith("pai round ") or "[" not in line:
                    continue  # only synopsis lines; the plain examples show one form each on purpose
                with self.subTest(doc=name, line=n):
                    if "--round-file" in line:
                        self.assertIn("--round-file ROUND.json", line)
                    if "[ROUND.json" in line:
                        self.assertIn("--round-file ROUND.json", line)

if __name__ == "__main__":
    unittest.main()
