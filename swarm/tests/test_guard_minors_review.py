"""Review of the guardmin lane (PAIR7 guardminrev): two ways round pins the lane made, found by running the real hook.

  V1  `IFS` set with a name the shell reads after quote removal (`declare "I""FS=/"`, `export I""FS=/`, `eval "I""FS=/"`) or with
      a name that comes from a variable (`declare ${X}FS=/`, `export $N`, `printf -v $N`): `$W` was still replaced by its value
      although the shell splits it into words; the replacement now stops, so the write is "cannot tell" (fail closed).
  V2  `! source f` and `time -p source f` in front of `git archive`: the keyword hole did not see them.

The second half of each class is the plain command that has to stay allowed."""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from test_guard_false_refusals2 import Lane2  # noqa: E402


class V1Ifs(Lane2):
    def test_a_name_hidden_from_a_plain_search_stops_the_replacement(self):
        for cmd in ('W=@C@; declare "I""FS=/"; cp a $W/x', 'W=@C@; export I""FS=/; cp a $W/x', 'W=@C@; eval "I""FS=/"; cp a $W/x',
                    'W=@C@; printf -v "I""FS" /; cp a $W/x', "W=@C@; declare IF\\S=/; cp a $W/x",
                    "W=@C@; X=I; declare ${X}FS=/; cp a $W/x", "W=@C@; N=IFS; export $N; cp a $W/x",
                    "W=@C@; N=IFS; printf -v $N / ; cp a $W/x", "W=@C@; N=IFS; declare -x $N=/; cp a $W/x"):
            with self.subTest(cmd):
                self.assertIn("cannot tell", self.blocked(cmd))

    def test_the_same_commands_without_that_are_allowed(self):
        for cmd in ("W=@C@; export LC_ALL=C; cp a $W/x", "W=@C@; declare -a A=(1 2); cp a $W/x", "W=@C@; printf -v D '%s' x; cp a $W/x",
                    "W=@C@; export PATH=\"$PATH:@C@\"; cp a $W/x", "W=@C@; local_var=1; readonly R=2; cp a $W/x"):
            with self.subTest(cmd):
                self.allowed(cmd)


class V2KeywordPrefix(Lane2):
    A = "; git archive --format=tar HEAD"

    def test_a_negation_or_a_time_option_before_source_is_a_hole(self):
        for cmd in ("! source f", "! . f", "time -p source f", "! time source f", "command -p source f"):
            with self.subTest(cmd):
                self.assertIn("git archive", self.blocked(cmd + self.A))

    def test_plain_negation_and_time_stay_allowed(self):
        for cmd in ("! grep -q x README.md", "time -p python3 -c 'print(1)'", "! test -f f", "grep -n 'source' README.md"):
            with self.subTest(cmd):
                self.allowed(cmd + self.A)


if __name__ == "__main__":
    unittest.main()
