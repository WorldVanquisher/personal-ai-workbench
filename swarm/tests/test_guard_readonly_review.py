"""Review of the round-10 relaxations (G4): after `git archive ... |`, `tar -x` must unpack the stream of git archive, not a tar
file named with -f. A tar file can hold a `.git` (a gitdir file, or a folder with core.worktree) that makes the scratch copy a
repository whose `git apply` writes somewhere else; that is why `git archive --add-file` is refused, and `tar -f FILE` is the
same hole without git archive."""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from test_guard_false_refusals2 import Lane2  # noqa: E402

AR = "mkdir -p @C@/s && git -C @WT@ archive HEAD | "


class TarFileAfterArchive(Lane2):
    def test_the_stream_is_still_allowed(self):
        for t in ("tar -x -C @C@/s", "tar -xf - -C @C@/s", "tar -x -f - -C @C@/s", "tar -xvf - -C @C@/s"):
            c = AR + t + " && cd @C@/s && git apply ../p.patch"
            with self.subTest(c):
                self.allowed(c)

    def test_a_tar_file_is_refused(self):
        for t in ("tar -x -f @C@/evil.tar -C @C@/s", "tar -xf @C@/evil.tar -C @C@/s", "tar -x -C @C@/s -f evil.tar",
                  "tar -xvf @C@/evil.tar -C @C@/s", "tar -xCf @C@/s @C@/evil.tar", "tar -x -f- -C @C@/s"):
            c = AR + t + " && cd @C@/s && git apply ../p.patch"
            with self.subTest(c):
                self.blocked(c, cwd=self.work)


if __name__ == "__main__":
    unittest.main()
