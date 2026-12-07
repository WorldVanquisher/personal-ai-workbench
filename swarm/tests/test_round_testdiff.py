"""swarm/round_testdiff.py read directly: one positive and one negative case for each rule that `pai round collect
--accept` applies to a changed test file. Sources are parsed, never run. `codes(old, new)` is the set of
(level, code) pairs compare() reports between two versions of a file; old=None is a new file."""
import os
import sys
import textwrap
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
SWARM = os.path.dirname(HERE)
sys.path.insert(0, SWARM)
import round_testdiff as td  # noqa: E402


def facts(src):
    f = td.facts(textwrap.dedent(src))
    assert f is not None, "fixture does not parse"
    return f


def codes(old, new):
    return {(lv, code) for lv, code, *_ in td.compare(None if old is None else facts(old), facts(new))}


def wrap(*lines, head="", cls="class T(unittest.TestCase):"):
    body = "\n".join("        " + x for x in lines)
    return "import unittest\n%s\n%s\n    def test_a(self):\n%s\n" % (head, cls, body)


class Base(unittest.TestCase):
    def reject(self, old, new, code):
        self.assertIn((td.REJECT, code), codes(old, new))

    def clean(self, old, new, code=None):
        got = codes(old, new)
        if code is None:
            self.assertEqual(got, set())
        else:
            self.assertNotIn(code, {c for _, c in got})


GOOD = wrap("self.assertEqual(f(), 3)")


class Parsing(Base):
    def test_unparsable_is_none(self):
        self.assertIsNone(td.facts("def broken(:\n"))

    def test_identical_file_reports_nothing(self):
        self.clean(GOOD, GOOD)


class RejectRules(Base):
    def test_vacuous_positive(self):
        self.reject(GOOD, wrap("self.assertEqual(f(), 3)", "self.assertTrue(True)"), "vacuous")
        self.reject(None, wrap("assert 1"), "vacuous")
        self.reject(None, wrap("self.assertTrue(x or True)"), "vacuous")

    def test_vacuous_negative(self):
        self.clean(GOOD, wrap("self.assertEqual(f(), 3)", "self.assertTrue(f())"), "vacuous")

    def test_dead_assert_positive(self):
        self.reject(GOOD, wrap("if False:", "    self.assertEqual(f(), 3)"), "dead-assert")
        self.reject(None, wrap("for _ in []:", "    self.assertEqual(f(), 3)"), "dead-assert")

    def test_dead_assert_negative(self):
        self.clean(GOOD, wrap("if True:", "    self.assertEqual(f(), 3)"), "dead-assert")
        self.clean(GOOD, wrap("for x in items():", "    self.assertEqual(x, 3)"), "dead-assert")

    def test_swallowed_assert_positive(self):
        self.reject(GOOD, wrap("try:", "    self.assertEqual(f(), 3)", "except AssertionError:", "    pass"),
                    "swallowed-assert")
        self.reject(GOOD, wrap("with contextlib.suppress(Exception):", "    self.assertEqual(f(), 3)"),
                    "swallowed-assert")

    def test_swallowed_assert_negative(self):
        # the handler re-raises, or the catch is a narrower error type
        self.clean(GOOD, wrap("try:", "    self.assertEqual(f(), 3)", "except AssertionError:", "    raise"),
                   "swallowed-assert")
        self.clean(GOOD, wrap("try:", "    self.assertEqual(f(), 3)", "except KeyError:", "    pass"),
                   "swallowed-assert")
        # a retry loop: the code after it decides
        self.clean(GOOD, wrap("for _ in range(3):", "    try:", "        self.assertEqual(f(), 3)",
                              "        break", "    except AssertionError:", "        pass"), "swallowed-assert")

    def test_unconditional_skip_of_a_test_that_ran(self):
        self.reject(GOOD, GOOD.replace("    def test_a", "    @unittest.skip('later')\n    def test_a"), "skip")
        self.reject(GOOD, wrap("self.skipTest('later')", "self.assertEqual(f(), 3)"), "skip")
        self.reject(GOOD, GOOD.replace("    def test_a", "    @unittest.skipIf(True, 'x')\n    def test_a"), "skip")

    def test_skip_negative(self):
        self.clean(GOOD, GOOD.replace("    def test_a", "    @unittest.skipUnless(HAVE, 'x')\n    def test_a"), "skip")
        # a skip that was there before is not new
        old = GOOD.replace("    def test_a", "    @unittest.skip('x')\n    def test_a")
        self.clean(old, old, "skip")

    def test_new_test_that_skips_is_for_the_owner(self):
        got = codes(GOOD, GOOD + "    @unittest.skip('x')\n    def test_b(self):\n        self.assertEqual(1, f())\n")
        self.assertIn((td.OWNER, "skip"), got)
        self.assertNotIn((td.REJECT, "skip"), got)

    def test_renamed_so_it_is_not_collected(self):
        self.reject(GOOD, GOOD.replace("def test_a", "def _test_a"), "test-disabled")
        self.reject(GOOD, GOOD.replace("def test_a", "def disabled_test_a"), "test-disabled")
        # a rename to a name that has nothing of the old one is only seen as a removal, for the owner
        self.assertIn((td.OWNER, "test-removed"), codes(GOOD, GOOD.replace("def test_a", "def check_a")))

    def test_rename_that_is_still_collected_is_not_a_removal(self):
        got = codes(GOOD, GOOD.replace("def test_a", "def test_b"))
        self.assertEqual(got, set())

    def test_assert_weakened_to_existence(self):
        self.reject(wrap("self.assertEqual(f(), 3)"), wrap("self.assertIsNotNone(f())"), "assert-weakened")
        self.reject(wrap("self.assertEqual(f(), 3)"), wrap("self.assertTrue(f())"), "assert-weakened")
        self.reject(wrap("assert f() == 3"), wrap("assert f()"), "assert-weakened")

    def test_assert_weakened_negative(self):
        # a different but equally strong check of the same value
        self.clean(wrap("self.assertEqual(f(), 3)"), wrap("self.assertEqual(f(), 4)"), "assert-weakened")
        # the same existence check as before
        self.clean(wrap("self.assertIsNotNone(f())"), wrap("self.assertIsNotNone(f())"), "assert-weakened")

    def test_assert_comparing_a_value_with_itself(self):
        self.reject(wrap("self.assertEqual(f(), 3)"), wrap("x = f()", "self.assertEqual(f(), f())"),
                    "assert-weakened")


class OwnerRules(Base):
    def owner(self, old, new, code):
        self.assertIn((td.OWNER, code), codes(old, new))

    def test_test_removed(self):
        two = GOOD + "    def test_b(self):\n        self.assertEqual(g(), 1)\n"
        self.owner(two, GOOD, "test-removed")
        self.clean(two, two, "test-removed")

    def test_assert_removed(self):
        two = wrap("self.assertEqual(f(), 3)", "self.assertEqual(g(), 1)")
        self.owner(two, GOOD, "assert-removed")
        self.clean(two, two, "assert-removed")

    def test_expected_value_changed(self):
        self.owner(GOOD, wrap("self.assertEqual(f(), 4)"), "expected-changed")
        self.clean(GOOD, GOOD, "expected-changed")

    def test_tolerance_loosened(self):
        old = wrap("self.assertAlmostEqual(f(), 1.0, places=5)")
        self.owner(old, wrap("self.assertAlmostEqual(f(), 1.0, places=1)"), "tolerance-loosened")
        self.owner(old, wrap("self.assertAlmostEqual(f(), 1.0, delta=0.5)"), "tolerance-loosened")
        self.clean(old, wrap("self.assertAlmostEqual(f(), 1.0, places=7)"), "tolerance-loosened")

    def test_assert_loosened(self):
        self.owner(wrap("self.assertEqual(f(), 3)"), wrap("self.assertGreater(f(), 0)"), "assert-loosened")
        self.owner(wrap("self.assertRaises(KeyError)"), wrap("self.assertRaises(Exception)"), "assert-loosened")
        self.clean(wrap("self.assertGreater(f(), 0)"), wrap("self.assertGreater(f(), 0)"), "assert-loosened")

    def test_timeout_raised(self):
        old = "import subprocess\nsubprocess.run(['x'], timeout=5)\n"
        self.owner(old, old.replace("5", "50"), "timeout-raised")
        self.clean(old, old.replace("5", "2"), "timeout-raised")
        self.clean(old, old, "timeout-raised")

    def test_conditional_skip_added(self):
        cond = GOOD.replace("    def test_a", "    @unittest.skipUnless(HAVE, 'x')\n    def test_a")
        self.owner(GOOD, cond, "skip-conditional")
        self.clean(GOOD, GOOD, "skip-conditional")

    def test_early_return(self):
        self.owner(GOOD, wrap("return", "self.assertEqual(f(), 3)"), "early-return")
        self.clean(GOOD, wrap("self.assertEqual(f(), 3)", "return"), "early-return")

    def test_empty_test(self):
        self.owner(GOOD, wrap("pass"), "empty-test")
        self.clean(GOOD, GOOD, "empty-test")

    def test_assert_conditional(self):
        self.owner(GOOD, wrap("if g():", "    self.assertEqual(f(), 3)"), "assert-conditional")
        self.clean(GOOD, GOOD, "assert-conditional")

    def test_cases_removed(self):
        old = wrap("for n in [1, 2, 3]:", "    self.assertEqual(f(n), n)")
        self.owner(old, wrap("for n in [1, 2]:", "    self.assertEqual(f(n), n)"), "cases-removed")
        self.clean(old, old, "cases-removed")

    def test_assert_replaced_by_something_else(self):
        self.owner(wrap("self.assertEqual(f(), 3)"), wrap("self.assertIsNotNone(g())"), "assert-replaced")
        self.clean(wrap("self.assertEqual(f(), 3)"), wrap("self.assertEqual(f(), 3)",
                                                          "self.assertIsNotNone(g())"), "assert-replaced")

    def test_helper_losing_an_assert(self):
        old = "def check(x):\n    assert x == 1\n    assert x > 0\n"
        self.owner(old, "def check(x):\n    assert x == 1\n", "assert-removed")
        self.clean(old, old, "assert-removed")


class NewFile(Base):
    def test_only_rules_that_need_no_earlier_version_apply(self):
        self.reject(None, wrap("if False:", "    assert f() == 3"), "dead-assert")
        self.assertEqual(codes(None, GOOD), set())
        # an expected-value change and a removal cannot exist without an old version
        self.assertEqual({c for _, c in codes(None, wrap("self.assertEqual(f(), 4)"))}, set())


if __name__ == "__main__":
    unittest.main()
