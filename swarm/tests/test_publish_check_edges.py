"""swarm/publish_check.py, the experiment-leftover rules at their edges (env review R7): the three places where
a regex boundary or a library default could be loosened without any test turning red.

The marker word is built from two halves so that this file does not carry it as one word itself."""
import os
import sys
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import helpers  # noqa: E402
from helpers import SWARM, git, commit  # noqa: E402

sys.path.insert(0, SWARM)
import publish_check  # noqa: E402

EXP = "EXPER" + "IMENT"


class Marker(unittest.TestCase):
    def test_the_word_must_stand_alone_on_both_sides(self):
        for text in ("# %s" % EXP, "x = 1  # %s: slow" % EXP, "(%s)" % EXP, "'%s'" % EXP, "a-%s" % EXP, "%s-b" % EXP):
            self.assertTrue(publish_check.MARKER.search(text), text)
        for text in ("NO%s_X" % EXP, "PRE%s" % EXP, "3%s" % EXP, "_%s" % EXP,  # in front: a longer name
                     "%s_ID" % EXP, "%sS" % EXP, "%s2" % EXP,  # behind: a longer name
                     "# an experiment", "%s" % EXP.lower()):
            self.assertIsNone(publish_check.MARKER.search(text), text)


class TmpPath(unittest.TestCase):
    def test_only_a_path_that_starts_at_slash_tmp_counts(self):
        for text in ('open("/tmp/x")', "path = '/tmp/scratch.txt'", "cd /tmp/a", "=/tmp/x", "(/tmp/x)"):  # publish-check: allow
            self.assertTrue(publish_check.TMP_PATH.search(text), text)
        for text in ("$TMPDIR/tmp/x", "~/tmp/x", "a/tmp/x", "./tmp/x", "../tmp/x", "work.tmp/tmp/x",
                     "x-/tmp/y", "/tmp/", "/tmp"):
            self.assertIsNone(publish_check.TMP_PATH.search(text), text)


@helpers.needs_git
class LibraryDefault(helpers.Fixture):
    """review.py and draft.py call check() without tmp_paths: the library default decides what they see."""

    def test_a_hard_coded_tmp_path_is_not_reported_unless_asked_for(self):
        base = git(self.repo, "rev-parse", "HEAD")
        git(self.repo, "switch", "-q", "-c", "feature")
        commit(self.repo, "t.py", 'open("/tmp/scratch.txt", "w")\n', "test: write")  # publish-check: allow
        found, inspected = publish_check.check(repo=self.repo, ranges=[base + "..HEAD"])
        self.assertEqual(found, [])
        self.assertEqual(len(inspected), 1)
        found, _ = publish_check.check(repo=self.repo, ranges=[base + "..HEAD"], tmp_paths=True)
        self.assertEqual([f["rule"] for f in found], ["tmp-path"])
        found, _ = publish_check.check(repo=self.repo, ranges=[base + "..HEAD"], leftovers=False, tmp_paths=True)
        self.assertEqual(found, [])


if __name__ == "__main__":
    unittest.main()
