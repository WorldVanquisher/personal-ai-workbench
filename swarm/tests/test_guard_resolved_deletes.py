"""PAIR40: deletes through a variable the guard can be certain of, and the variables it cannot be certain of.

The recount of the sprint's refusals (PAIR32-37, FLHR22-31) found that the largest group after "cannot tell where this
command writes" was `W=/abs/lane/work; rm -rf $W/orig`: refused as "a pattern, brace, variable or command substitution",
though the write check has read such a variable since 1.1.0 (guard.resolve_variables: assigned once, a literal value,
not in a branch, no IFS). The lane policy for deletes now reads the command with those variables replaced when the
command as written is refused only for a variable or for an unknown working directory; the delete still has to be a
literal path inside the lane.

The resolver also had a hole that 1.1.0 has too: a file read in with `.` or `source`, or text run by `eval`, can set the
variable again (`W=$L; . ./env.sh; echo x > $W/hosts` with env.sh holding `W=/etc` writes /etc/hosts). Such a command
now has no certain variables."""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, ".."))
import guard  # noqa: E402


class ResolvedDeletes(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        t = os.path.realpath(tmp.name)
        self.t = t
        self.repo, self.work = os.path.join(t, "wt"), os.path.join(t, "work")
        os.makedirs(os.path.join(self.repo, "src"))
        os.makedirs(os.path.join(self.work, "orig"))
        with open(os.path.join(self.work, "env.sh"), "w") as f:
            f.write("W=/etc\n")

    def hook(self, cmd):
        cmd = cmd.replace("$L", self.work).replace("$R", self.repo)
        argv = [sys.executable, "-B", guard.__file__, "bash", "--root", self.repo, "--allow", "src", "--lane-dir", self.work,
                "--strict-destructive"]
        p = subprocess.run(argv, input=json.dumps({"tool_name": "Bash", "tool_input": {"command": cmd}, "cwd": self.repo}),
                           capture_output=True, text=True)
        self.assertIn(p.returncode, (0, 2), p.stderr)
        return p.returncode, p.stderr

    def test_a_delete_through_a_certain_variable_inside_the_lane_is_allowed(self):
        for cmd in ("W=$L; rm -rf $W/orig; mkdir $W/orig", "W=$L; rm -rf \"$W/orig\"", "cd $R; W=$L; rm -rf $W/orig",
                    "W=$L && rm -rf $W/orig", "W=$L; cd $W; rm -rf orig", "W=$L; cd $W && rm -rf orig", "export W=$L; rm -f $W/x",
                    "W=$L; S=$W/orig; rm -rf $S"):
            with self.subTest(cmd):
                self.assertEqual(self.hook(cmd)[0], 0, self.hook(cmd)[1])

    def test_what_is_not_certain_or_not_inside_the_lane_is_still_refused(self):
        for cmd in ("W=$L; rm -rf $W", "W=/opt/elsewhere; rm -rf $W/x", "W=$L; rm -rf $W/*", "W=$L; W=/opt; rm -rf $W/x",
                    "W=\"$L/a b\"; rm -rf $W/x", "false && W=$L; rm -rf $W/x", "if true; then W=$L; fi; rm -rf $W/x",
                    "W=$L; f() { W=/opt; }; f; rm -rf $W/x", "W=$L; read W; rm -rf $W/x", "W=$L; eval \"$(cat $L/env.sh)\"; rm -rf $W/x",
                    "W=$L; . $L/env.sh; rm -rf $W/x", "W=$L; source $L/env.sh; rm -rf $W/x", "rm -rf $W/x",
                    "W=$L; cat <<E | bash\nrm -rf /opt/x\nE", "W=$L; IFS=/; rm -rf $W/x", "W=$(pwd); rm -rf $W/x",
                    "W=$L; rm -rf $W/x /opt/y", "W=$L; cd $W/..; rm -rf orig", "W=$L; pkill -f $W/x",
                    # a data here-document before the delete (its body is dropped by the resolver, its `<<E` is not)
                    "python3 - <<'E'\nprint(1)\nE\nW=$L; rm -rf $W/p/*", "cat <<E\nx\nE\nW=$L; rm -rf $W/x; rm -rf /opt/y",
                    "W=$L; cat > $W/a <<'E'\nx\nE\nrm -rf $W/*"):
            with self.subTest(cmd):
                self.assertEqual(self.hook(cmd)[0], 2)

    def test_a_variable_set_again_by_a_sourced_file_is_not_certain(self):
        # H5 (1.1.0 and 1.1.1 allow it): env.sh sets W=/etc, so bash writes /etc/hosts
        for cmd in ("W=$R/src; . $L/env.sh; echo x > $W/hosts", "W=$R/src; source $L/env.sh; echo x > $W/hosts",
                    "W=$R/src; eval \"$(cat $L/env.sh)\"; echo x > $W/hosts", "W=$R/src; builtin source $L/env.sh; echo x > $W/hosts",
                    "W=$R/src\n. $L/env.sh\necho x > $W/hosts"):
            with self.subTest(cmd):
                self.assertEqual(self.hook(cmd)[0], 2)
        self.assertEqual(self.hook("W=$R/src; echo x > $W/hosts")[0], 0)  # no file read in: still certain
        self.assertEqual(self.hook("W=/etc; . $L/env.sh; echo x > $W/hosts")[0], 2)  # refused as before

    def test_without_task_paths_a_sourced_file_refuses_no_less(self):
        argv = [sys.executable, "-B", guard.__file__, "bash", "--root", self.repo]
        for cmd in ("W=/etc; . %s/env.sh; echo x > $W/hosts" % self.work, "W=/etc; eval x; echo x > $W/hosts"):
            with self.subTest(cmd):
                p = subprocess.run(argv, input=json.dumps({"tool_name": "Bash", "tool_input": {"command": cmd}, "cwd": self.repo}),
                                   capture_output=True, text=True)
                self.assertEqual(p.returncode, 2, p.stderr)

    def test_a_relative_literal_value_is_read_where_it_is_used(self):
        """`F=internal/x.go; sed -i ... $F` (13 of the 60 refusals "cannot tell where this command writes"): a value that
        is a relative path (it has a `/` or a `.`, starts with a letter, a digit, `_` or `.`, nothing the shell would
        expand) is read like the literal path, from the folder the shell is in where it is used."""
        for cmd in ("cd $R; F=src/a.txt; echo x > $F", "cd $R && F=src/a.txt && sed -i s/a/b/ $F", "cd $R; F=src/a.txt; cp /dev/null $F",
                    "cd $L; D=orig; rm -rf $D", "cd $L; D=orig/x; rm -rf \"$D\"", "cd $R/src; B=../src/b; cp a $B",
                    "cd $R; D=src; F=$D/x.txt; echo > $F"):
            with self.subTest(cmd):
                self.assertEqual(self.hook(cmd)[0], 0, self.hook(cmd)[1])
        for cmd in ("cd $R; F=other/a.txt; echo x > $F", "cd $R; F=../wt/out.txt; echo x > $F", "F=src/a.txt; cd /opt; echo x > $F",
                    "F=src/a.txt; cd $X; echo x > $F", "cd $L; D=..; rm -rf $D/x", "cd $L; D=orig; rm -rf $D/*", "cd $L; D=.; rm -rf $D",
                    "cd $R; F=-rf; rm $F src", "cd $R; F=src/a; F=/etc/x; echo > $F", "cd $R; F=src/*.txt; echo > $F",
                    "cd $R; F=a=b/c; echo > $F", "cd $R; F=other; echo > $F", "cd $R; F=src/a.txt; echo x > $F/../../x"):
            with self.subTest(cmd):
                self.assertEqual(self.hook(cmd)[0], 2)

    @unittest.skipUnless(shutil.which("bash"), "bash is not installed")
    def test_bash_does_set_it_again(self):
        sb = os.path.join(self.t, "sb")
        os.makedirs(sb)
        with open(os.path.join(sb, "env.sh"), "w") as f:
            f.write("W=%s/elsewhere\n" % sb)
        os.makedirs(os.path.join(sb, "elsewhere"))
        os.makedirs(os.path.join(sb, "lane"))
        subprocess.run(["bash", "-c", "W=%s/lane; . %s/env.sh; echo x > $W/hosts" % (sb, sb)], check=True, capture_output=True)
        self.assertTrue(os.path.exists(os.path.join(sb, "elsewhere", "hosts")))
        self.assertFalse(os.path.exists(os.path.join(sb, "lane", "hosts")))


if __name__ == "__main__":
    unittest.main()
