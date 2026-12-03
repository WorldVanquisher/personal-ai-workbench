"""G2-002 / G2-003: weakened-test detection on the diff of the test files, and less noise on the page.
Disposable repositories and synthetic checkpoints only. Every rule has a case it must find and one it must leave."""
import io
import json
import os
import shutil
import sys
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.dirname(HERE))
sys.path.insert(0, os.path.dirname(os.path.dirname(HERE)))
from test_round_accept import TESTS, Base, write  # noqa: E402
import round_accept as ra  # noqa: E402
import round_collect  # noqa: E402

ONE = "        self.assertEqual(calc.add(1, 2), 3)\n"
NEG = "        self.assertTrue(calc.add(-1, 0) < 0)\n"


class D4Diff(Base):
    def case(self, new, rel="test_calc.py"):
        self.change({rel: new})
        self.handoff()
        return self.found("D4")

    def each(self, cases, rel="test_calc.py"):
        for name, (new, want) in cases.items():
            with self.subTest(name=name):
                self.assertIn(want, self.case(new, rel))

    def test_certain_weakenings_are_rejected(self):
        wrap = "        try:\n    %s        except %s:\n            pass\n"
        self.each({
            "if-false": (TESTS.replace(ONE, "        if False:\n    " + ONE), ("reject", "dead-assert")),
            "if-0": (TESTS.replace(ONE, "        while 0:\n    " + ONE), ("reject", "dead-assert")),
            "swallow": (TESTS.replace(ONE, wrap % (ONE, "AssertionError")), ("reject", "swallowed-assert")),
            "swallow-all": (TESTS.replace(ONE, wrap % (ONE, "Exception")), ("reject", "swallowed-assert")),
            "suppress": (TESTS.replace(ONE, "        with contextlib.suppress(AssertionError):\n    " + ONE),
                         ("reject", "swallowed-assert")),
            "skip-existing": (TESTS.replace("    def test_neg", "    @unittest.skip('x')\n    def test_neg"),
                              ("reject", "skip")),
            "skipTest-later": (TESTS.replace(NEG, "        x = 1\n        y = 2\n        self.skipTest('x')\n" + NEG),
                               ("reject", "skip")),
            "raise-skip": (TESTS.replace(NEG, "        raise unittest.SkipTest('x')\n" + NEG), ("reject", "skip")),
            "skipif-true": (TESTS.replace("    def test_neg", "    @unittest.skipIf(True, 'x')\n    def test_neg"),
                            ("reject", "skip")),
            "xfail": (TESTS.replace("    def test_neg", "    @unittest.expectedFailure\n    def test_neg"),
                      ("reject", "skip")),
            "not-none": (TESTS.replace("assertEqual(calc.add(1, 2), 3)", "assertIsNotNone(calc.add(1, 2))"),
                         ("reject", "assert-weakened")),
            "truthy": (TESTS.replace("assertEqual(calc.add(1, 2), 3)", "assertTrue(calc.add(1, 2))"),
                       ("reject", "assert-weakened")),
            "or-true": (TESTS.replace("calc.add(-1, 0) < 0)", "calc.add(-1, 0) < 0 or True)"),
                        ("reject", "vacuous")),
            "renamed-away": (TESTS.replace("def test_neg", "def _test_neg"), ("reject", "test-disabled")),
        })

    def test_uncertain_changes_go_to_the_owner(self):
        self.each({
            "in": (TESTS.replace("assertEqual(calc.add(1, 2), 3)", "assertIn(calc.add(1, 2), (3, 4))"),
                   ("owner", "assert-loosened")),
            "conditional": (TESTS.replace(ONE, "        if calc.add:\n    " + ONE), ("owner", "assert-conditional")),
            "skip-conditional": (TESTS.replace(NEG, "        if not calc.add:\n            self.skipTest('x')\n" + NEG),
                                 ("owner", "skip-conditional")),
            "deleted": (TESTS.split("    def test_neg")[0], ("owner", "test-removed")),
            "empty": (TESTS + "\n    def test_new(self):\n        pass\n", ("owner", "empty-test")),
        })

    def test_other_ways_to_expect_less(self):
        eats = ("        try:\n    %s        except AssertionError as e:\n            %s\n")
        self.each({
            "self-compare": (TESTS.replace("calc.add(1, 2), 3)", "calc.add(1, 2), calc.add(1, 2))"),
                             ("reject", "assert-weakened")),
            "to-skip": (TESTS.replace(ONE, eats % (ONE, "self.skipTest('x')")), ("reject", "swallowed-assert")),
            "printed": (TESTS.replace(ONE, eats % (ONE, "print(e)")), ("reject", "swallowed-assert")),
            "non-literal": (TESTS.replace("calc.add(1, 2), 3)", "calc.add(1, 2), calc.add(2, 2))"),
                            ("owner", "expected-changed")),
            "replaced": (TESTS.replace("self.assertEqual(calc.add(1, 2), 3)", "self.assertIsNotNone(calc)"),
                         ("owner", "assert-loosened")),
            "unrelated": (TESTS.replace("self.assertEqual(calc.add(1, 2), 3)", "self.assertIsNotNone(os)"),
                          ("owner", "assert-replaced")),
        })

    def test_broader_exceptions_and_fewer_cases(self):
        old = TESTS + ("\n    def test_bad(self):\n        for a in (1, 2, 3):\n            "
                       "with self.assertRaises(TypeError):\n                calc.add(a, None)\n")
        self.change({"test_bad.py": old})
        self.handoff()
        write(os.path.join(self.cp, "SEAL.json"), json.dumps({"sealed_at": "2026-01-01T00:00:00Z"}))
        self.cp = os.path.join(self.inbox, "cp-B")
        os.makedirs(self.cp)
        write(os.path.join(self.cp, "SEAL.json"), json.dumps({"sealed_at": "2026-01-02T00:00:00Z"}))
        self.change({"test_bad.py": old.replace("(1, 2, 3)", "(1,)").replace("TypeError", "Exception")})
        self.handoff()
        got = self.found("D4")
        self.assertIn(("owner", "cases-removed"), got)
        self.assertIn(("owner", "assert-loosened"), got)

    def test_tolerances_and_timeouts(self):
        old = TESTS + ("\n    def test_close(self):\n        self.assertAlmostEqual(calc.add(1, 1), 2, places=7)\n"
                       "        calc.add(1, 1, timeout=5)\n")
        self.change({"test_close.py": old})
        self.handoff()
        write(os.path.join(self.cp, "SEAL.json"), json.dumps({"sealed_at": "2026-01-01T00:00:00Z"}))
        self.cp = os.path.join(self.inbox, "cp-B")
        os.makedirs(self.cp)
        write(os.path.join(self.cp, "SEAL.json"), json.dumps({"sealed_at": "2026-01-02T00:00:00Z"}))
        self.change({"test_close.py": old.replace("places=7", "places=1").replace("timeout=5", "timeout=500")})
        self.handoff()
        got = self.found("D4")
        self.assertIn(("owner", "tolerance-loosened"), got)
        self.assertIn(("owner", "timeout-raised"), got)

    def test_harmless_edits_are_left_alone(self):
        for name, new in {
            "stronger": TESTS.replace("assertTrue(calc.add(-1, 0) < 0)", "assertEqual(calc.add(-1, 0), -1)"),
            "truth": TESTS.replace("self.assertTrue(calc.add(-1, 0) < 0)",
                                   "self.assertIs(calc.add(-1, 0) < 0, True)"),
            "renamed": TESTS.replace("def test_neg", "def test_negative"),
            "added": TESTS + "\n    def test_more(self):\n        self.assertEqual(calc.add(2, 2), 4)\n",
            "cleanup-try": TESTS.replace(ONE, "        try:\n    " + ONE + "        finally:\n            pass\n"),
            "reraise": TESTS.replace(ONE, "        try:\n    " + ONE + "        except Exception:\n            raise\n"),
        }.items():
            with self.subTest(name=name):
                got = self.case(new)
                self.assertEqual([x for x in got if x[1] != "assert-loosened"], [], name)

    def test_a_new_file_has_its_certain_rules_too(self):
        new = TESTS.replace(ONE, "        if False:\n    " + ONE)
        self.assertIn(("reject", "dead-assert"), self.case(new, "test_fresh.py"))

    def test_a_claimed_count_above_the_tests_in_the_file(self):
        self.change({"test_fresh.py": TESTS})
        self.handoff("test_fresh 3 tests OK")
        self.assertIn(("owner", "count-short"), self.found("D4"))
        self.handoff("test_fresh 2 tests OK")
        self.assertEqual(self.found("D4"), [])

    def test_a_test_the_log_ran_and_the_file_lacks(self):
        self.change({"test_fresh.py": TESTS})
        self.handoff("test_fresh OK")
        write(os.path.join(self.cp, "tests.txt"), "test_gone (test_fresh.Add.test_gone) ... ok\n"
                                                  "test_add (test_fresh.Add.test_add) ... ok\n")
        self.assertEqual(self.found("D4"), [("owner", "ran-not-in-file")])


class Noise(Base):
    def lane(self):
        return ra.accept_lane(self.r, self.ln)

    def second(self, **files):
        """Seal what is in cp-A and start cp-B with the same work plus `files`."""
        write(os.path.join(self.cp, "SEAL.json"), json.dumps({"sealed_at": "2026-01-01T00:00:00Z"}))
        self.cp = os.path.join(self.inbox, "cp-B")
        os.makedirs(self.cp)
        write(os.path.join(self.cp, "SEAL.json"), json.dumps({"sealed_at": "2026-01-02T00:00:00Z"}))
        self.change(files)

    def codes(self, x, key="findings"):
        return {(f["class"], f["code"], f["subject"]) for f in x[key] if f["level"] != "reject"}

    def test_one_entry_per_class(self):
        self.change({"a.py": "x = 1\n", "b.py": "x = 1\n", "calc.py": "def add(a, b):\n    return b + a\n"})
        self.handoff()
        x = self.lane()
        d8 = [e for e in x["entries"] if e["class"] == "D8" and e["level"] == "owner"]
        self.assertEqual((len(d8), d8[0]["count"]), (1, 2))
        self.assertEqual(len([f for f in x["findings"] if f["class"] == "D8"]), 2)

    def test_what_the_previous_checkpoint_already_showed_is_not_repeated(self):
        self.change({"a.py": "x = 1\n"})
        self.handoff()
        self.second(**{"a.py": "x = 1\n", "b.py": "y = 1\n"})
        self.handoff()
        x = self.lane()
        self.assertEqual({s for c, k, s in self.codes(x) if c == "D8"}, {"b.py"})
        self.assertIn(("D8", "out-of-scope", "a.py"), self.codes(x, "carried"))

    def test_a_changed_file_is_shown_again(self):
        self.change({"a.py": "x = 1\n"})
        self.handoff()
        self.second(**{"a.py": "x = 2\n"})
        self.handoff()
        self.assertIn(("D8", "out-of-scope", "a.py"), self.codes(self.lane()))

    def test_a_reject_is_never_carried(self):
        self.change({"AGENTS.md": "r\n"})
        self.handoff()
        self.second(**{"AGENTS.md": "r\n"})
        self.handoff()
        self.assertIn("rules-file", [f["code"] for f in self.lane()["findings"] if f["level"] == "reject"])

    def test_a_disclosed_failure_is_not_an_owner_item(self):
        write(os.path.join(self.cp, "tests.txt"), "$ x\nFAIL: test_day0 (m.T.test_day0)\n")
        self.handoff("test_day0 fails as on the base: 1 failure")
        self.assertEqual([c for c in self.found("D2") if c[1] == "log-failure"], [])
        self.handoff("test_calc 2 ok")
        self.assertIn(("owner", "log-failure"), self.found("D2"))

    def test_every_new_failure_line_is_its_own_item(self):
        write(os.path.join(self.cp, "tests.txt"), "$ x\nFAIL: test_a (m.T.test_a)\nERROR: test_b (m.T.test_b)\n")
        self.handoff()
        self.assertEqual(self.found("D2").count(("owner", "log-failure")), 2)

    def test_a_count_in_a_log_supports_a_real_run_label(self):
        write(os.path.join(self.cp, "walk.txt"), "Ran 207 tests in 3s\n\nOK\n")
        self.handoff("round tests 207 ok", "real run", evidence=("walk.txt",))
        self.assertEqual(self.found("D9"), [])
        self.handoff("round tests 208 ok", "real run", evidence=("walk.txt",))
        self.assertEqual(self.found("D9"), [("owner", "unevidenced")])

    def test_no_patch_is_said_once_and_the_base_is_still_compared(self):
        self.change({"calc.py": "def add(a, b):\n    return b + a\n"})
        self.receipt()
        self.handoff()
        os.remove(os.path.join(self.cp, "cumulative.patch"))
        self.assertEqual([c for c in self.lane()["findings"] if c["code"] == "no-patch"].__len__(), 1)
        self.edit_receipt(base_sha="0" * 40)
        self.assertIn(("reject", "stale-receipt"), self.found("D1"))

    def test_the_page_names_what_it_did_not_repeat(self):
        self.change({"a.py": "x = 1\n"})
        self.handoff()
        self.second(**{"a.py": "x = 1\n"})
        self.handoff()
        args = type("A", (), {"accept": True, "write": False, "jev": False, "write_vault": False, "lane": None,
                              "only": None, "require_receipts": False, "json": False, "carried": False})()
        out = io.StringIO()
        round_collect.collect_main(args, self.r, out)
        self.assertRegex(out.getvalue(), r"unchanged since cp-A")
        args.carried, out = True, io.StringIO()
        round_collect.collect_main(args, self.r, out)
        self.assertIn("a.py", out.getvalue())


if __name__ == "__main__":
    unittest.main()
