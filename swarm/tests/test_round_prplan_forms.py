"""GTE-001/GTE-002: NEXT-PR.md shapes from real R7 checkpoints that prplan could not read.

fixtures/r7-next-pr/ holds the `## Branch` and `## Commits` sections, verbatim, of the 13 sealed R7-20261123
checkpoints that `pai round prplan` refused (or misread) at 7332a19."""
import glob
import os
import sys
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.dirname(HERE))
import round_prplan as pp  # noqa: E402

FIX = os.path.join(HERE, "fixtures", "r7-next-pr")
FILES = sorted(glob.glob(os.path.join(FIX, "*", "cp-*", "NEXT-PR.md")))


def read(path):
    with open(path, encoding="utf-8") as f:
        return f.read()


def resolved(path):
    d = pp.parse(read(path))
    pp.resolve_refs(d, os.path.dirname(path))
    return d


class RealR7(unittest.TestCase):
    def test_there_are_thirteen(self):
        self.assertEqual(len(FILES), 13)

    def test_branch_written_as_a_list_is_read(self):  # GTE-001 (b2 F1)
        for path in FILES:
            lane = path.split(os.sep)[-3]
            with self.subTest(path=path):
                self.assertEqual(pp.parse(read(path))["branch"], "worker/R7-20261123/" + lane)

    def test_every_commit_has_real_paths_and_no_error(self):  # GTE-002 (b2 F2)
        for path in FILES:
            with self.subTest(path=path):
                d = resolved(path)
                self.assertEqual(d["errors"], [])
                for c in d["commits"]:
                    self.assertTrue(c["paths"], "commit %s" % c["n"])
                    for p in c["paths"]:
                        self.assertRegex(p, r"^[A-Za-z0-9_.][A-Za-z0-9_./-]*$")
                        self.assertNotIn(p, ("list", "wildcards", "the", "whole"))

    def test_the_header_with_a_note_gives_the_listed_files(self):
        d = pp.parse(read(os.path.join(FIX, "agents", "cp-C", "NEXT-PR.md")))
        self.assertEqual(d["commits"][0]["paths"][:2], ["tools/cold_start_kit.py", "tests/test_cold_start_kit.py"])
        self.assertEqual(len(d["commits"][0]["paths"]), 8)

    def test_a_reference_to_another_commit_or_checkpoint_is_followed(self):
        d = resolved(os.path.join(FIX, "init", "cp-C", "NEXT-PR.md"))
        a = resolved(os.path.join(FIX, "init", "cp-A", "NEXT-PR.md"))
        self.assertEqual(d["commits"][0]["paths"], a["commits"][0]["paths"])
        self.assertEqual(d["commits"][2]["paths"], d["commits"][1]["paths"])

    def test_a_list_given_as_another_commit_plus_files(self):
        d = resolved(os.path.join(FIX, "init", "cp-D", "NEXT-PR.md"))
        two, four = d["commits"][1]["paths"], d["commits"][3]["paths"]
        self.assertEqual(four, two + ["docs/INIT.zh-CN.md", "docs/CONFIG.zh-CN.md"])

    def test_a_reference_that_cannot_be_followed_is_an_error(self):
        d = pp.parse(read(os.path.join(FIX, "init", "cp-C", "NEXT-PR.md")))
        pp.resolve_refs(d, os.path.join(FIX, "man", "cp-A", "nowhere"))
        self.assertTrue(any("cp-A/NEXT-PR.md" in e for e in d["errors"]), d["errors"])


def doc(commit_body, branch="- Worker branch: `worker/R/x`\n- Base: `abc`\n- Target: `integ/R`"):
    return "## Branch\n\n%s\n\n## Commits\n\n### 1. thing\n\n%s\n\n## PR body\n\nb\n" % (branch, commit_body)


class Forms(unittest.TestCase):
    def errors(self, body, **kw):
        return pp.parse(doc(body, **kw))["errors"]

    def test_header_variants(self):
        for head in ("git add list:", "git add list (no wildcards):", "git add list (no wildcards; the whole patch):",
                     "git add 列表：", "git add 列表（不用通配符）：", "**git add list**:", "- git add list:",
                     "git add list", "Git add list:", "git add paths:"):
            with self.subTest(head=head):
                d = pp.parse(doc(head + "\n\n    a.py\n    docs/b.md\n\nCommit message: `Do it`"))
                self.assertEqual((d["errors"], d["commits"][0]["paths"]), ([], ["a.py", "docs/b.md"]))
                self.assertEqual(d["commits"][0]["message"], "Do it")

    def test_inline_list_and_command_forms(self):
        for body in ("git add list: a.py docs/b.md", "```\ngit add a.py docs/b.md\n```", "git add -- a.py docs/b.md",
                     "git add a.py \\\n    docs/b.md", "git add list:\n\n```\na.py\ndocs/b.md\n```",
                     "git add list:\n- `a.py`\n- `docs/b.md`"):
            with self.subTest(body=body):
                d = pp.parse(doc(body))
                self.assertEqual((d["errors"], d["commits"][0]["paths"]), ([], ["a.py", "docs/b.md"]))

    def test_unreadable_lists_are_errors_not_paths(self):
        for body in ("git add list:\n\nthe files listed in the handoff", "git add list:\n\n    a.py (new)",
                     "git add list:\n\n    swarm/*.py", "git add -A", "git add .", "git add list:\n\n",
                     "git add these: a.py", "Files: see above", "git add list:\n    a.py\n    and the docs"):
            with self.subTest(body=body):
                self.assertTrue(self.errors(body), body)

    def test_a_branch_section_that_names_no_branch_is_an_error(self):
        self.assertTrue(self.errors("git add a.py", branch="- Base: `abc`\n- Target: `integ/R`"))
        self.assertEqual(self.errors("git add a.py", branch="worker/R/x; base abc; target main"), [])

    def test_plain_branch_forms_still_read(self):
        for b in ("`worker/R/x` from `abc` into `integ/R`.", "worker/R/x; base abc; target main",
                  "- Branch: worker/R/x", "- worker 分支名：`worker/R/x`\n- base 提交：abc", "**Worker branch**: `worker/R/x`",
                  "- `worker/R/x`"):
            with self.subTest(b=b):
                self.assertEqual(pp.parse(doc("git add a.py", branch=b))["branch"], "worker/R/x")


if __name__ == "__main__":
    unittest.main()
