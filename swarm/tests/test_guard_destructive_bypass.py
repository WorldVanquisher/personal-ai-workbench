"""Bypasses of the lane policy (guard.check_destructive) found in review, and one false positive. Each command here was
let through (or wrongly refused, for FALSE_POSITIVES) by the first version of the policy; the real hook is run for every one."""
import os
import sys
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from test_guard_destructive import Lane  # noqa: E402


class Bypasses(Lane):
    def test_dotdot_after_a_symlink_is_resolved_by_the_filesystem_not_collapsed(self):
        out = os.path.join(self.base, "outside")
        os.makedirs(os.path.join(out, "sub"))
        os.symlink(os.path.join(out, "sub"), os.path.join(self.wt, "lnk"))
        self.blocked("rm @WT@/lnk/../victim")  # really removes <outside>/victim
        self.blocked("rm lnk/../victim")
        self.blocked("rm -rf @WT@/lnk/../sub")
        self.blocked("find @WT@/lnk/.. -delete")
        self.allowed("rm @WT@/src/../a.py")  # a real directory: `..` is the worktree itself

    def test_a_wrapper_that_changes_directory_makes_relative_targets_unknown(self):
        for cmd in ("env -C /tmp rm x", "env --chdir=/tmp rm x", "env --chdir /tmp rm x", "sudo -D /tmp rm x"):
            with self.subTest(cmd=cmd):
                self.blocked(cmd)
        self.allowed("env -C /tmp rm @WT@/src/a.py")  # absolute and inside the lane: fine
        self.allowed("env A=1 rm src/a.py")

    def test_process_substitution_is_a_command(self):
        for cmd in ("cat <(rm /tmp/x)", "tee >(rm /tmp/x)", "diff <(true) <(pkill x)"):
            with self.subTest(cmd=cmd):
                self.blocked(cmd)
        self.allowed("diff <(echo a) <(echo b)")

    def test_a_shell_reading_its_program_from_stdin_is_refused(self):
        for cmd in ("echo 'rm /tmp/x' | sh", "echo 'rm /tmp/x' | bash -s", "bash <<< 'rm /tmp/x'", "bash <<EOF\nrm /tmp/x\nEOF",
                    "bash -c -- 'rm /tmp/x'", "bash -c -x 'rm /tmp/x'"):
            with self.subTest(cmd=cmd):
                self.blocked(cmd)
        self.allowed("bash script.sh -s")
        self.allowed("sh -c 'echo hi'")

    def test_function_bodies_and_trap_bodies_are_commands(self):
        for cmd in ("function f { rm -rf /tmp/x; }; f", "function f { rm -rf /tmp/x; }", "trap 'rm -rf /tmp/x' EXIT",
                    "trap \"kill -1\" INT"):
            with self.subTest(cmd=cmd):
                self.blocked(cmd)
        self.allowed("trap 'rm -f @WORK@/lock' EXIT")

    def test_find_that_follows_symlinks_cannot_delete(self):
        os.symlink("/tmp", os.path.join(self.wt, "to-tmp"))
        self.blocked("find -H @WT@/to-tmp -delete")
        self.blocked("find -L @WT@ -delete")
        self.blocked("find @WT@ -follow -exec rm {} +")
        self.allowed("find @WT@/to-tmp -delete")  # -P: removes the link itself

    def test_ansi_c_quoting_is_refused_when_a_dangerous_word_is_present(self):
        self.blocked("bash -c $'rm /tmp/x'")
        self.allowed("echo $'a\\tb'")

    def test_kill_with_leading_zeros_is_still_pid_0_or_1(self):
        for cmd in ("kill 00", "kill 01", "kill -9 -01", "kill -001"):
            with self.subTest(cmd=cmd):
                self.blocked(cmd)


class FalsePositives(Lane):
    def test_a_find_that_only_reads_may_start_anywhere(self):
        for cmd in ("find /tmp -maxdepth 1 -name 'x*' -exec ls -ld {} \\;", "find /var/log -name '*.log' -exec wc -l {} +",
                    "find / -newer a -exec grep -l foo {} +"):
            with self.subTest(cmd=cmd):
                self.allowed(cmd)
        self.blocked("find /tmp -name 'x*' -exec ls {} \\; -exec rm {} \\;")


if __name__ == "__main__":
    unittest.main()
