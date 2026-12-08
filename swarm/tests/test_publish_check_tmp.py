"""swarm/publish_check.py --tmp-paths: a path built from a temporary folder is not a hard-coded path under the shared
temporary root. A folder variable or command substitution with `tmp/x` after it (in braces, in parentheses, in an
f-string) does not start at the root; reporting it blocks a publication for nothing. A path that does start at the root is
still reported. A closing quote in front of the path cannot be told from an opening one: that is still reported."""
import os
import sys
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import helpers  # noqa: E402
from helpers import SWARM, git, commit  # noqa: E402

sys.path.insert(0, SWARM)
import publish_check  # noqa: E402

BUILT = ("${TMPDIR}/tmp/x", 'cp a "${TMPDIR}/tmp/x"', "$(mktemp -d)/tmp/x",
         'open(f"{d}/tmp/x")', "${work}/tmp/x", "$TMPDIR/tmp/x")
HARD = ('open("/tmp/x")', "cd /tmp/a", "cp a /tmp/x", "=/tmp/x", "(/tmp/x)", "rm -rf '/tmp/x'")  # publish-check: allow


class Pattern(unittest.TestCase):
    def test_a_path_built_from_a_folder_is_not_a_hard_coded_one(self):
        for text in BUILT:
            self.assertIsNone(publish_check.TMP_PATH.search(text), text)

    def test_a_hard_coded_path_is_still_found(self):
        for text in HARD:
            self.assertTrue(publish_check.TMP_PATH.search(text), text)


@helpers.needs_git
class Commit(helpers.Fixture):
    def found(self, name, text):
        base = git(self.repo, "rev-parse", "HEAD")
        git(self.repo, "switch", "-q", "-c", "f-" + name.replace(".", "-"))
        commit(self.repo, name, text, "test: " + name)
        found, _ = publish_check.check(repo=self.repo, ranges=[base + "..HEAD"], tmp_paths=True)
        git(self.repo, "switch", "-q", "-")
        return [f["rule"] for f in found]

    def test_a_commit_with_built_paths_passes_and_one_with_a_hard_coded_path_does_not(self):
        self.assertEqual(self.found("built.sh", "\n".join(BUILT) + "\n"), [])
        self.assertEqual(self.found("hard.py", 'open("/tmp/x")\n'), ["tmp-path"])  # publish-check: allow


if __name__ == "__main__":
    unittest.main()
