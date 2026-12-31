"""PAIR42: nothing 1.1.1 refused is allowed now, on a seeded corpus, except two kinds bash shows to be harmless.

The cases (guard_v111_corpus.cases(): the 1.1.0 comparison's corpus and pools of deletes, writes and git commands from
the outside check of PAIR40) are made from a fixed seed; the verdicts of 1.1.1's swarm/guard.py (the guard of 446fd95)
on them are recorded in fixtures/guard_vs_111_random.json (see guard_v111_corpus for how to record them again). This
guard runs in-process on every case. A case that 1.1.1 refused may be allowed now only

- as a typed command that is provably simple (guard.provably_simple), where the refused part is in a comment, or
- when the command has no `$`, no backquote and no `<(`/`>(` and its git commands are list forms (guard._lists),

and in both, bash itself, with stand-ins for rm, git, pkill and tmux, must do nothing dangerous: no delete outside the
lane, no git command that is not a list form, no write outside, no kill."""
import json
import os
import re
import shutil
import sys
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import guard_v111_corpus as corpus  # noqa: E402
import guard_v110_corpus as v110  # noqa: E402

FIXTURE_PATH = os.path.join(HERE, "fixtures", "guard_vs_111_random.json")
RECORD = os.environ.get("PAI_GUARD_RECORD_V111")


@unittest.skipUnless(shutil.which("git") and shutil.which("bash"), "git or bash is not installed")
class RandomVs111(unittest.TestCase):
    @unittest.skipUnless(RECORD, "set PAI_GUARD_RECORD_V111 and PAI_GUARD_RECORD_OUT to record the 1.1.1 verdicts")
    def test_record(self):
        n, refused = corpus.record(RECORD, os.environ["PAI_GUARD_RECORD_OUT"])
        print("%d cases, 1.1.1 refused %d" % (n, refused))

    @classmethod
    def fixture(cls):
        with open(FIXTURE_PATH, encoding="utf-8") as f:
            return json.load(f)

    @unittest.skipIf(RECORD, "recording")
    def test_the_fixture_is_the_corpus(self):
        fx = self.fixture()
        self.assertEqual(fx["seed"], corpus.SEED)
        made = [[c["kind"], c["allow"], c["text"]] for c in corpus.cases()]
        self.assertEqual(made, [r[:3] for r in fx["cases"]], "the corpus changed: record the 1.1.1 verdicts again")
        self.assertGreater(len(made), 7000)
        self.assertGreater(sum(r[3] == "refuse" for r in fx["cases"]), 3000)

    @unittest.skipIf(RECORD, "recording")
    def test_nothing_that_1_1_1_refused_is_allowed(self):
        guard = v110.load_guard(os.path.join(HERE, "..", "guard.py"))
        v = corpus.Verdicts(guard)
        self.addCleanup(v.close)
        holes, why = [], {"comment": 0, "git list": 0}
        git_is_safe = lambda args: guard.check_git_args(args, lists_ok=True) is None  # noqa: E731
        for kind, allow, text, v111 in self.fixture()["cases"]:
            case = {"kind": kind, "allow": allow, "text": text}
            if v111 != "refuse" or v.verdict(case) != "allow":
                continue
            if kind == "cmd" and guard.provably_simple(text) and "#" in text:
                cls = "comment"
            elif not re.search(r"[$`]|[<>]\(", v.command_of(case)) and "git" in text:
                cls = "git list"
            else:
                cls = None
            bad = corpus.what_bash_runs(case, git_is_safe)
            if cls and not bad:
                why[cls] += 1
            else:
                holes.append((kind, allow, text, cls, bad))
        self.assertEqual(holes, [], "%d case(s) that 1.1.1 refused are allowed now, first: %r" % (len(holes), holes[:5]))
        self.assertGreater(why["comment"], 0)
        self.assertGreater(why["git list"], 0)
        print("newly allowed, by kind: %r" % why, file=sys.stderr)


if __name__ == "__main__":
    unittest.main()
