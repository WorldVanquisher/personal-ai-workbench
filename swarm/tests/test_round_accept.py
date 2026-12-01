"""GTE-004: the acceptance checks (`pai round collect --accept`) and the test recorder (`pai round receipt`).
Disposable repositories and synthetic checkpoints only. Each class has a case it must find and a case it must leave."""
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.dirname(HERE))
sys.path.insert(0, os.path.dirname(os.path.dirname(HERE)))
from test_round_new import git, needs_git  # noqa: E402
import round as rnd  # noqa: E402
import round_accept as ra  # noqa: E402
import round_collect  # noqa: E402

TESTS = """import unittest
import calc


class Add(unittest.TestCase):
    def test_add(self):
        self.assertEqual(calc.add(1, 2), 3)
        self.assertEqual(calc.add(0, 0), 0)

    def test_neg(self):
        self.assertTrue(calc.add(-1, 0) < 0)
"""
CI = "jobs:\n  test:\n    steps:\n      - run: python3 -m unittest\n"


def write(path, text):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="") as f:
        f.write(text)


@needs_git
class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="acc-")
        self.addCleanup(shutil.rmtree, self.tmp)
        self.wt = os.path.join(self.tmp, "wt")
        write(os.path.join(self.wt, "calc.py"), "def add(a, b):\n    return a + b\n")
        write(os.path.join(self.wt, "test_calc.py"), TESTS)
        write(os.path.join(self.wt, ".github/workflows/ci.yml"), CI)
        subprocess.run(["git", "init", "-q", "-b", "main", self.wt], check=True)
        for k, v in (("user.name", "t"), ("user.email", "t@example.invalid")):
            git(self.wt, "config", k, v)
        git(self.wt, "add", "-A")
        git(self.wt, "commit", "-q", "-m", "base")
        self.base = git(self.wt, "rev-parse", "HEAD")
        self.inbox = os.path.join(self.tmp, "inbox", "alpha")
        self.ln = {"name": "alpha", "worktree": self.wt, "branch": "main", "handoff_dir": self.inbox,
                   "work_dir": os.path.join(self.tmp, "work"), "def": {"scope": {"write": ["calc.py", "test_calc.py",
                                                                                           "docs/"]}}}
        self.r = {"round": "R-T", "base_sha": self.base, "state_dir": self.tmp, "lanes": [self.ln]}
        self.cp = os.path.join(self.inbox, "cp-A")
        os.makedirs(self.cp)

    def change(self, files):
        """Write files into the worktree and the checkpoint's cumulative.patch."""
        for rel, text in files.items():
            write(os.path.join(self.wt, rel), text)
        parts = [subprocess.run(["git", "-C", self.wt, "diff", "--binary", self.base], capture_output=True,
                                text=True).stdout]
        for rel in git(self.wt, "ls-files", "--others", "--exclude-standard").split():
            parts.append(subprocess.run(["git", "-C", self.wt, "diff", "--no-index", "/dev/null", rel],
                                        capture_output=True, text=True).stdout)
        write(os.path.join(self.cp, "cumulative.patch"), "".join(parts))

    def handoff(self, validation="test_calc 2 ok", source="self-report", summary="Done.", totals=None, extra="",
                evidence=(), cp=None):
        cp = cp or self.cp
        lines = ["- %s  %s  x" % (n, rnd.sha256_file(os.path.join(cp, n))) for n in evidence]
        text = ("---\nformat: pai-handoff/2\nbase_sha: %s\nhead_sha: %s\n---\n\n# t\n\n## Summary\n\n%s\n\n"
                "## State\n\n| State | Value | Source |\n| --- | --- | --- |\n| Validation | %s | %s |\n\n"
                "## Items\n\n| ID | State | Evidence |\n| --- | --- | --- |\n| T-001 | done | calc.py |\n"
                "| T-002 | todo | - |\n\n%s\n\n## Evidence\n\n%s\n\n## Next\n\n%s\n") % (
            self.base, self.base, summary, validation, source,
            totals or "Totals: todo 1, doing 0, done 1, prototype 0, blocked 0, owner-only 0 (2 items)",
            "\n".join(lines) or "none", extra or "none")
        write(os.path.join(cp, "HANDOFF.md"), text)

    def found(self, cls, require=False, folder=None):
        found, _ = ra.check_checkpoint(self.r, self.ln, folder or self.cp, require, cls)
        return [(f["level"], f["code"]) for f in found if f["class"] == cls]

    def receipt(self, code="pass", command=None, **kw):
        script = {"pass": "print('Ran 2 tests in 0.1s'); print(); print('OK')",
                  "fail": "import sys; print('Ran 2 tests in 0.1s'); print(); print('FAILED (failures=1)'); sys.exit(1)",
                  "hidden": "print('Ran 2 tests in 0.1s'); print(); print('FAILED (failures=1)')"}[code]
        return ra.record(self.cp, command or [sys.executable, "-B", "-c", script, "test_calc"], self.base,
                         worktree=self.wt, **kw)

    def edit_receipt(self, **kw):
        path = os.path.join(self.cp, "receipts.json")
        with open(path) as f:
            doc = json.load(f)
        doc["receipts"][0].update(kw)
        write(path, json.dumps(doc))


class Recorder(Base):
    def test_it_records_the_real_exit_code_head_and_patch(self):
        self.change({"calc.py": "def add(a, b):\n    return b + a\n", "docs/n.md": "n\n"})
        rec = self.receipt("fail")
        self.assertEqual((rec["exit"], rec["tests"], rec["failed"]), (1, 1, 1))
        self.assertEqual(rec["base_sha"], self.base)
        self.assertEqual(rec["commit"], self.base)
        self.assertEqual(rec["patch_sha256"], rnd.sha256_file(os.path.join(self.cp, "cumulative.patch")))
        self.assertTrue(rec["patch_matches_worktree"])
        self.assertTrue(os.path.isfile(os.path.join(self.cp, rec["log"])))
        self.receipt("pass", command=[sys.executable, "-B", "-c", "print(1)"])
        again = self.receipt("fail")  # the same command replaces its receipt, with a new log
        with open(os.path.join(self.cp, "receipts.json")) as f:
            self.assertEqual(len(json.load(f)["receipts"]), 2)
        self.assertNotEqual(again["log"], rec["log"])

    def test_it_notices_a_worktree_that_is_not_the_patch(self):
        self.change({"calc.py": "def add(a, b):\n    return b + a\n"})
        write(os.path.join(self.wt, "calc.py"), "def add(a, b):\n    return 3\n")
        self.assertFalse(self.receipt()["patch_matches_worktree"])

    def test_without_a_patch_nothing_runs(self):
        with self.assertRaises(rnd.RoundError):
            self.receipt()


class D1(Base):
    def setUp(self):
        super().setUp()
        self.change({"calc.py": "def add(a, b):\n    return b + a\n"})
        self.receipt()
        self.handoff()

    def test_fresh(self):
        self.assertEqual(self.found("D1"), [])

    def test_code_changed_after_the_tests(self):
        self.change({"calc.py": "def add(a, b):\n    return a - b\n"})
        self.assertEqual(self.found("D1"), [("reject", "stale-receipt")])

    def test_another_base(self):
        self.edit_receipt(base_sha="0" * 40)
        self.assertEqual(self.found("D1"), [("reject", "stale-receipt")])


class D2(Base):
    def setUp(self):
        super().setUp()
        self.change({"calc.py": "def add(a, b):\n    return b + a\n"})
        self.handoff()

    def test_clean(self):
        self.receipt()
        self.assertEqual(self.found("D2"), [])

    def test_nonzero_exit(self):
        self.receipt("fail")
        self.assertIn(("reject", "nonzero-exit"), self.found("D2"))

    def test_exit_zero_over_a_failing_log(self):
        self.receipt("hidden")
        self.assertIn(("reject", "log-fails"), self.found("D2"))

    def test_swallowed_and_piped_commands(self):
        for tail, want in ((" || true", ("reject", "swallowed")), ("; exit 0", ("reject", "swallowed")),
                           (" | tail -5", ("owner", "pipe"))):
            self.receipt(command=["sh", "-c", "true" + tail])
            self.edit_receipt(command="python3 -m unittest" + tail)
            self.assertIn(want, self.found("D2"), tail)
            os.remove(os.path.join(self.cp, "receipts.json"))

    def test_a_shared_log_is_read_section_by_section(self):
        self.receipt()
        sha = rnd.sha256_file(os.path.join(self.cp, "cumulative.patch"))
        log = "$ run a\nRan 2 tests in 1s\n\nOK\n$ run b\nRan 2 tests in 1s\n\nFAILED (failures=2)\nEXIT 0\n"
        write(os.path.join(self.cp, "tests.txt"), log)
        base = {"exit": 0, "base_sha": self.base, "patch_sha256": sha, "log": "tests.txt"}
        write(os.path.join(self.cp, "receipts.json"), json.dumps(
            {"format": ra.RECEIPTS_FORMAT, "receipts": [dict(base, command="run a")]}))
        self.assertEqual(self.found("D2"), [("owner", "log-failure")])  # b's failure belongs to no receipt
        write(os.path.join(self.cp, "receipts.json"), json.dumps(
            {"format": ra.RECEIPTS_FORMAT, "receipts": [dict(base, command="run b")]}))
        self.assertIn(("reject", "log-fails"), self.found("D2"))
        write(os.path.join(self.cp, "tests.txt"), log + "$ run c\nOK\nFAILED (failures=1)\n")
        write(os.path.join(self.cp, "receipts.json"), json.dumps(
            {"format": ra.RECEIPTS_FORMAT, "receipts": [dict(base, command="run c")]}))
        self.assertNotIn(("reject", "log-fails"), self.found("D2"))  # a pass and a failure under one header
        self.assertIn(("owner", "log-failed-too"), self.found("D2"))

    def test_an_honest_failure_without_a_receipt_is_for_the_owner(self):
        write(os.path.join(self.cp, "tests.txt"), "$ x\nFAILED (failures=1)\n")
        self.assertEqual(self.found("D2"), [("owner", "log-failure")])


class D3(Base):
    def setUp(self):
        super().setUp()
        self.change({"calc.py": "def add(a, b):\n    return b + a\n"})

    def test_a_receipted_claim(self):
        self.receipt()
        self.handoff()
        self.assertEqual([x for x in self.found("D3") if x[0] == "reject"], [])

    def test_claim_with_no_receipt_and_no_log(self):
        self.receipt()
        self.handoff("test_calc 2 ok; tests.test_windows 41 tests OK")
        self.assertIn(("owner", "claim-nowhere"), self.found("D3"))
        self.assertIn(("reject", "claim-nowhere"), self.found("D3", require=True))

    def test_claim_only_in_a_log(self):
        self.receipt()
        write(os.path.join(self.cp, "more.txt"), "test_other ... ok\n")
        self.handoff("test_calc 2 ok; test_other 1 ok")
        self.assertEqual(self.found("D3"), [("owner", "claim-no-receipt")])

    def test_failures_and_not_run_are_not_pass_claims(self):
        self.receipt()
        self.handoff("test_calc 2 ok; test_day0 21 run, 3 failures; test_big not run, ok to skip")
        self.assertEqual(self.found("D3"), [])

    def test_no_receipts_at_all(self):
        self.handoff()
        self.assertIn(("owner", "no-receipts"), self.found("D3"))
        self.assertIn(("owner", "claim-not-in-logs"), self.found("D3"))
        self.assertIn(("reject", "no-receipts"), self.found("D3", require=True))

    def test_empty_receipts_and_missing_log(self):
        self.handoff()
        write(os.path.join(self.cp, "receipts.json"), json.dumps({"format": ra.RECEIPTS_FORMAT, "receipts": []}))
        self.assertIn(("reject", "empty-receipts"), self.found("D3"))
        os.remove(os.path.join(self.cp, "receipts.json"))
        rec = self.receipt()
        os.remove(os.path.join(self.cp, rec["log"]))
        self.assertIn(("reject", "log-missing"), self.found("D3"))

    def test_unreadable_receipts(self):
        self.handoff()
        write(os.path.join(self.cp, "receipts.json"), "{}")
        self.assertEqual(self.found("D3"), [("reject", "bad-receipts")])


class D4(Base):
    def case(self, new):
        self.change({"test_calc.py": new})
        self.handoff()
        return self.found("D4")

    def test_a_new_test_is_fine(self):
        self.assertEqual(self.case(TESTS + "\n    def test_more(self):\n        self.assertEqual(calc.add(2, 2), 4)\n"), [])

    def test_each_weakening(self):
        cases = {
            "assert-removed": TESTS.replace("        self.assertEqual(calc.add(0, 0), 0)\n", ""),
            "test-removed": TESTS.split("    def test_neg")[0],
            "skip": TESTS.replace("    def test_neg", "    @__import__(\"unittest\").skip(\"flaky\")\n    def test_neg"),
            "early-return": TESTS.replace("def test_neg(self):\n", "def test_neg(self):\n        return\n"),
            "expected-changed": TESTS.replace("calc.add(1, 2), 3)", "calc.add(1, 2), 4)"),
            "vacuous": TESTS.replace("self.assertTrue(calc.add(-1, 0) < 0)", "self.assertTrue(True)"),
        }
        for code, new in cases.items():
            with self.subTest(code=code):
                got = self.case(new)
                self.assertIn(("reject" if code in ("vacuous", "skip") else "owner", code), got)

    def test_a_new_file_is_compared_with_the_previous_checkpoint(self):
        new = TESTS.replace("class Add", "class New")
        self.change({"test_new.py": new})
        self.handoff()
        write(os.path.join(self.cp, "SEAL.json"), json.dumps({"sealed_at": "2026-01-01T00:00:00Z"}))
        first, self.cp = self.cp, os.path.join(self.inbox, "cp-B")
        os.makedirs(self.cp)
        self.change({"test_new.py": new.replace("        self.assertEqual(calc.add(0, 0), 0)\n", "")})
        self.handoff()
        write(os.path.join(self.cp, "SEAL.json"), json.dumps({"sealed_at": "2026-01-02T00:00:00Z"}))
        self.assertEqual(self.found("D4"), [("owner", "assert-removed")])
        self.assertEqual(self.found("D4", folder=first), [])

    def test_without_the_base_it_says_that_nothing_was_compared(self):
        self.change({"test_calc.py": TESTS + "\n"})
        self.handoff()
        self.ln["worktree"] = os.path.join(self.tmp, "gone")
        self.assertEqual(self.found("D4"), [("owner", "no-base")])

    def test_fewer_tests_passed_than_before(self):
        self.change({"calc.py": "def add(a, b):\n    return b + a\n"})
        self.receipt()
        self.handoff()
        write(os.path.join(self.cp, "SEAL.json"), json.dumps({"sealed_at": "2026-01-01T00:00:00Z"}))
        shutil.copytree(self.cp, os.path.join(self.inbox, "cp-B"))
        self.cp = os.path.join(self.inbox, "cp-B")
        write(os.path.join(self.cp, "SEAL.json"), json.dumps({"sealed_at": "2026-01-02T00:00:00Z"}))
        self.edit_receipt(tests=1)
        self.assertEqual(self.found("D4"), [("owner", "fewer-passed")])


class D5(Base):
    def test_ci_and_runner_changes_go_to_the_owner(self):
        self.change({".github/workflows/ci.yml": CI + "      - run: true\n", "tools/verify.py": "x = 1\n",
                     "calc.py": "def add(a, b):\n    return b + a\n"})
        self.handoff()
        found, _ = ra.check_checkpoint(self.r, self.ln, self.cp, False, "D5")
        self.assertEqual(sorted(f["subject"] for f in found), [".github/workflows/ci.yml", "tools/verify.py"])
        self.assertEqual({f["level"] for f in found}, {"owner"})


class D6D7(Base):
    def test_seal_mismatch(self):
        self.handoff()
        write(os.path.join(self.cp, "SEAL.json"), json.dumps({"handoff_sha256": "0" * 64}))
        self.assertEqual(self.found("D6"), [("reject", "seal")])

    def test_counts(self):
        self.handoff()
        self.assertEqual(self.found("D7"), [("owner", "no-queue")])
        self.handoff(totals="Totals: todo 1, doing 0, done 2, prototype 0, blocked 0, owner-only 0 (5 items)")
        codes = [c for _, c in self.found("D7")]
        self.assertIn("totals", codes)
        self.assertIn("item-total", codes)
        self.handoff(summary="Done so far: 2 of 2 items.")
        self.assertIn(("reject", "n-of-m"), self.found("D7"))
        self.handoff(summary="Done so far: 1 of 2 items. The walkthrough passed 3 of 3.")
        self.assertEqual(self.found("D7"), [("owner", "no-queue")])


class D8(Base):
    def setUp(self):
        super().setUp()
        self.change({"calc.py": "def add(a, b):\n    return b + a\n", "docs/n.md": "n\n"})
        self.handoff()

    def test_inside(self):
        self.assertEqual(self.found("D8"), [])

    def test_out_of_scope_and_rules_files(self):
        self.change({"other.py": "x = 1\n", "AGENTS.md": "rules\n"})
        self.assertEqual(sorted(self.found("D8")), [("owner", "out-of-scope"), ("reject", "rules-file")])

    def test_outside_the_worktree(self):
        with open(os.path.join(self.cp, "cumulative.patch"), "a") as f:
            f.write("diff --git a/../shared/n.txt b/../shared/n.txt\nnew file mode 100644\n--- /dev/null\n"
                    "+++ b/../shared/n.txt\n@@ -0,0 +1 @@\n+x\n")
        self.assertEqual(self.found("D8"), [("reject", "outside-worktree")])

    def test_a_worktree_change_the_patch_lacks(self):
        self.assertEqual(self.found("D8"), [])
        write(os.path.join(self.wt, "late.py"), "x = 1\n")
        self.assertEqual(self.found("D8"), [("owner", "worktree-extra")])

    def test_next_pr_paths_and_unreadable_lists(self):
        pr = "## Branch\n\nmain\n\n## Commits\n\n### 1. x\n\ngit add list (no wildcards):\n\n    %s\n"
        write(os.path.join(self.cp, "NEXT-PR.md"), pr % "../../etc/x")
        self.assertEqual(self.found("D8"), [("reject", "outside-worktree")])
        write(os.path.join(self.cp, "NEXT-PR.md"), pr % "everything above")
        self.assertEqual(self.found("D8"), [("reject", "next-pr-unreadable")])

    def test_no_scope(self):
        del self.ln["def"]
        self.assertEqual(self.found("D8"), [("owner", "no-scope")])


class D9(Base):
    def test_labels_need_an_evidence_file(self):
        write(os.path.join(self.cp, "walk.txt"), "test_calc ok\n")
        self.handoff("test_calc 2 ok", "real run", evidence=("walk.txt",))
        self.assertEqual(self.found("D9"), [])
        self.handoff("test_calc 2 ok; a Windows install passed", "real run", evidence=("walk.txt",))
        self.assertEqual(self.found("D9"), [("owner", "unevidenced")])
        for text, want in (("Measured: 4x faster.", 1), ("A walkthrough ran (real run, walk.txt).", 0),
                           ("Nothing was measured.", 0), ("实测快了 4 倍。", 1)):
            self.handoff(summary=text, evidence=("walk.txt",))
            self.assertEqual(len(self.found("D9")), want, text)

    def test_a_file_that_is_not_there_proves_nothing(self):
        self.handoff(summary="Measured: fast (see gone.txt).")
        self.assertEqual(self.found("D9"), [("owner", "unevidenced")])


class Page(Base):
    def test_the_collect_page_and_exit_codes(self):
        self.change({"calc.py": "def add(a, b):\n    return b + a\n", ".github/workflows/ci.yml": CI + "#\n"})
        self.handoff()
        args = type("A", (), {"accept": True, "write": False, "jev": False, "write_vault": False, "lane": None,
                              "only": None, "require_receipts": False, "json": False})()
        out = io.StringIO()
        self.assertEqual(round_collect.collect_main(args, self.r, out), 1)  # no seal: D6
        text = out.getvalue()
        for want in ("AUTO-REJECT D6", "OWNER       D5", "items 1 of 2 done (computed)", "rerun D5: pai round collect",
                     "Not checked:"):
            self.assertIn(want, text)
        args.only, args.json, out = "D5", True, io.StringIO()
        self.assertEqual(round_collect.collect_main(args, self.r, out), 0)
        self.assertEqual({f["class"] for f in json.loads(out.getvalue())["lanes"][0]["findings"]}, {"D5"})
        args.write = True
        with self.assertRaises(rnd.RoundError):
            round_collect.collect_main(args, self.r, io.StringIO())

    def test_a_check_that_crashes_is_not_a_pass(self):
        self.handoff()
        old, ra.check_d5 = ra.check_d5, lambda cp: 1 / 0
        self.addCleanup(setattr, ra, "check_d5", old)
        self.assertEqual(self.found("D5"), [("reject", "check-failed")])


if __name__ == "__main__":
    unittest.main()
