"""Review of the six false-refusal fixes (R1-R6, test_guard_false_refusals2.py): ways to make the relaxed `git apply` rule run in a
git repository although the guard believed it ran in a scratch copy outside any repository, and two `cd` forms the guard
could not follow. Each of them was allowed by the lane before this change and wrote into the folder named below.

  - `alias git='git -C REPO'` (or `alias cd=...`) on an earlier line: the alias changes what the words mean after the guard read them;
  - `builtin cd REPO` / `command cd REPO`: a cd the guard did not recognise as a cd;
  - `CDPATH=REPO; cd sub`: the relative name is looked up in REPO first, the guard looked in the cwd;
  - `cd ~-` (and `~+`): the shell goes to OLDPWD, the guard saw a folder named `~-` below the cwd;
  - `ln -s REPO scratch/lnk; cd scratch/lnk && git apply ...` in ONE command: the link did not exist when the guard looked.

The R6 commands of the task (plain `cd`, `git apply`, `mkdir`, `echo`, `rm`) are still allowed, in the same command too."""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from test_guard_false_refusals2 import Lane2  # noqa: E402


class Review(Lane2):
    def test_apply_cannot_be_redirected_by_what_runs_before_it(self):
        rep = os.path.join(self.work, "replay")
        for why, cmd, cwd in (
                ("alias on an earlier line", "shopt -s expand_aliases\nalias git='git -C @WT@'\ncd replay\ngit apply ../p1.patch", self.work),
                ("alias for cd", "shopt -s expand_aliases\nalias cd='cd @WT@;:'\ncd replay\ngit apply ../p1.patch", self.work),
                ("builtin cd", "cd replay; builtin cd @WT@; git apply p1.patch", self.work),
                ("command cd", "cd replay; command cd @WT@; git apply p1.patch", self.work),
                ("CDPATH set in the command", "CDPATH=@WT@; cd replay && git apply ../p1.patch", self.work),
                ("CDPATH exported", "export CDPATH=@WT@\ncd replay\ngit apply ../p1.patch", self.work),
                ("cd ~- is OLDPWD", "cd @WT@; cd replay; cd ~- && git apply p1.patch", self.work),
                ("cd ~+ is PWD", "cd @WT@; cd ~+ && git apply p1.patch", self.work),
                ("a link made in the same command", "ln -s @WT@ @C@/lnk; cd @C@/lnk && git apply ../p1.patch", self.work),
                ("a link made by cp -s", "cp -rs @WT@ @C@/lnk; cd @C@/lnk && git apply ../p1.patch", self.work),
                ("a program makes a repository", "python3 mk.py; cd replay && git apply ../p1.patch", self.work),
                ("PATH changed", "PATH=@C@/bin:$PATH git apply p1.patch", rep),
                ("env wrapper", "env PATH=@C@/bin git apply p1.patch", rep)):
            with self.subTest(why):
                self.blocked(cmd, cwd=cwd)

    def test_the_task_commands_are_still_allowed_in_one_command(self):
        self.allowed("mkdir -p replay && cd replay && git apply --check ../p1.patch && git apply ../p1.patch && echo OK", cwd=self.work)
        self.allowed("W=@C@; rm -rf @C@/replay/swarm; cd $W/replay && git apply ../p1.patch; ls", cwd=self.work)

    def test_cd_forms_the_write_check_cannot_follow_lose_the_cwd(self):
        # plain writes (no git apply): the same two forms made the guard believe the cwd was inside the task paths
        self.blocked("cd @OUT@; cd @C@; cd ~-; echo x > f.txt", cwd=self.work)
        self.blocked("CDPATH=@OUT@; cd sub; echo x > f.txt", cwd=self.work)
        self.allowed("cd @C@/replay; echo x > f.txt", cwd=self.work)


if __name__ == "__main__":
    unittest.main()
