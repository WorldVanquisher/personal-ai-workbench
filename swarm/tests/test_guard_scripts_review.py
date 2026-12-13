"""Review of PAIR24 guardscript: what the first version got wrong.

 - a comment line of a script (`# git add is refused here`) is not a command: not refused (G1 and G2);
 - a script that runs itself, or a ring of scripts, is read once per file and does not hang (G2);
 - `git apply` in a scratch copy is allowed in a script as it is when typed (G1 and G2);
 - the real refusals stay."""
import os
import shutil
import sys
import tempfile
import time
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
import guard  # noqa: E402


needs_git = unittest.skipUnless(shutil.which("git"), "git is not installed")  # without git the guard cannot tell a tracked script, so it reads none


class Comments(unittest.TestCase):
    def test_written_script_with_a_comment_that_names_git(self):
        body = "#!/bin/sh\n# git add -N is refused here, git commit too\n  # git push\necho hi"
        self.assertIsNone(guard.check_command("cat > x.sh <<'E'\n%s\nE\nbash x.sh" % body))

    def test_a_real_command_after_the_comment_is_still_refused(self):
        r = guard.check_command("cat > x.sh <<'E'\n# note\ngit add -N a.ts\nE\nbash x.sh")
        self.assertIsNotNone(r)
        self.assertIn("git add -N a.ts", r)

    @needs_git
    def test_existing_script_with_a_comment(self):
        with tempfile.TemporaryDirectory() as d:
            d = os.path.realpath(d)
            with open(os.path.join(d, "c.sh"), "w") as f:
                f.write("# do not run git commit here\necho hi\n")
            with open(os.path.join(d, "r.sh"), "w") as f:
                f.write("# note\ngit commit -m x\n")
            self.assertIsNone(guard.check_existing_scripts("bash c.sh", d, [d]))
            self.assertIn("git commit -m x", guard.check_existing_scripts("bash r.sh", d, [d]))


class Append(unittest.TestCase):
    def test_the_first_part_of_an_appended_script_is_kept(self):
        cmd = "cat > x.sh <<'E'\ngit push\nE\ncat >> x.sh <<'E'\necho ok\nE\nbash x.sh"
        self.assertIsNotNone(guard.check_command(cmd))
        cmd = "cat > x.sh <<'E'\ngit push\nE\ntee -a x.sh <<'E'\necho ok\nE\nbash x.sh"
        self.assertIsNotNone(guard.check_command(cmd))


class Loops(unittest.TestCase):
    def test_a_script_that_runs_itself_many_times(self):
        with tempfile.TemporaryDirectory() as d:
            d = os.path.realpath(d)
            with open(os.path.join(d, "self.sh"), "w") as f:
                f.write("bash self.sh\n" * 300)
            t = time.time()
            self.assertIsNone(guard.check_existing_scripts("bash self.sh", d, [d]))
            self.assertLess(time.time() - t, 5)

    def test_a_ring_and_a_fan_of_scripts(self):
        with tempfile.TemporaryDirectory() as d:
            d = os.path.realpath(d)
            for n, other in (("a.sh", "b.sh"), ("b.sh", "a.sh")):
                with open(os.path.join(d, n), "w") as f:
                    f.write("bash %s\n" % other * 100)
            with open(os.path.join(d, "fan.sh"), "w") as f:
                f.write("".join("bash f%d.sh\n" % k for k in range(200)))
            t = time.time()
            self.assertIsNone(guard.check_existing_scripts("bash a.sh && bash fan.sh", d, [d]))
            self.assertLess(time.time() - t, 5)

    @needs_git
    def test_the_refusal_inside_a_script_that_runs_itself_is_found(self):
        with tempfile.TemporaryDirectory() as d:
            d = os.path.realpath(d)
            with open(os.path.join(d, "s.sh"), "w") as f:
                f.write("bash s.sh\ngit push\n")
            self.assertIsNotNone(guard.check_existing_scripts("bash s.sh", d, [d]))


class Size(unittest.TestCase):
    """check_command takes time quadratic in the lines of a text: a long script is not read (and the hook does not stall)."""

    @needs_git
    def test_a_long_script_is_skipped_and_a_short_one_is_read(self):
        with tempfile.TemporaryDirectory() as d:
            d = os.path.realpath(d)
            with open(os.path.join(d, "long.sh"), "w") as f:
                f.write("echo x\n" * 300 + "git push\n")
            with open(os.path.join(d, "short.sh"), "w") as f:
                f.write("echo x\n" * 100 + "git push\n")
            t = time.time()
            self.assertIsNone(guard.check_existing_scripts("bash long.sh", d, [d]))
            self.assertLess(time.time() - t, 5)
            self.assertIsNotNone(guard.check_existing_scripts("bash short.sh", d, [d]))

    def test_a_long_written_script_is_skipped_and_a_short_one_is_read(self):
        long_cmd = "cat > x.sh <<'E'\n%sgit push\nE\nbash x.sh" % ("echo x\n" * 300)
        short_cmd = "cat > x.sh <<'E'\n%sgit push\nE\nbash x.sh" % ("echo x\n" * 100)
        self.assertNotIn("the script", guard.check_command(long_cmd) or "")  # not read as a script (typed text: as before)
        self.assertIn("x.sh", guard.check_command(short_cmd))


class ScratchApply(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.scratch = os.path.realpath(self.tmp.name)
        self.root = os.path.join(self.scratch, "root")
        os.makedirs(self.root)
        self.hook = lambda body: (lambda: guard.scratch_applies(body, self.root, [], self.scratch))

    def test_typed_apply_in_a_scratch_copy_is_allowed(self):  # the premise
        cmd = "cd %s && git apply --whitespace=nowarn /opt/p.patch" % self.scratch
        self.assertIsNone(guard.check_command(cmd, apply_ok=self.hook(cmd), scratch=self.hook))

    def test_written_script_with_apply_in_a_scratch_copy(self):
        body = "cd %s && git apply --whitespace=nowarn /opt/p.patch" % self.scratch
        cmd = "cat > x.sh <<'E'\n%s\nE\nbash x.sh" % body
        self.assertIsNotNone(guard.check_command(cmd))  # without the hook's knowledge of scratch: as before
        self.assertIsNone(guard.check_command(cmd, apply_ok=self.hook(cmd), scratch=self.hook))

    def test_apply_outside_a_scratch_copy_is_refused_in_a_script(self):
        body = "cd /opt/elsewhere && git apply /opt/p.patch"
        cmd = "cat > x.sh <<'E'\n%s\nE\nbash x.sh" % body
        self.assertIsNotNone(guard.check_command(cmd, apply_ok=self.hook(cmd), scratch=self.hook))

    @needs_git
    def test_existing_script_with_apply_in_a_scratch_copy(self):
        with open(os.path.join(self.scratch, "v.sh"), "w") as f:
            f.write("cd %s && git apply /opt/p.patch\n" % self.scratch)
        self.assertIsNotNone(guard.check_existing_scripts("bash v.sh", self.scratch, [self.scratch]))
        self.assertIsNone(guard.check_existing_scripts("bash v.sh", self.scratch, [self.scratch], scratch=self.hook))


if __name__ == "__main__":
    unittest.main()
