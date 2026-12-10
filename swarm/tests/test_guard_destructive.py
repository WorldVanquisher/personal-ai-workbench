"""The lane policy for deleting and killing (guard.check_destructive, switched on by `--strict-destructive`; always on in
round_guard.py).

Origin: on 2026-12-07 a worker cleaned up its own test leftovers with `rm -rf /tmp/prlk*` and removed two older folders of
other runs, and `pgrep -f ... ` plus a kill may have stopped another run's tmux server; a reviewer's `find ... -exec rmdir`
over /tmp/pai-pv-* removed 15 folders that were not its own. The brief had told them not to. These tests pin the rule as a hook:
the commands of that night (swarm/tests/fixtures/guard_replay/commands.tsv) are refused, the clean-up of a lane's own literal
paths is not, and the old hook without the switch behaves as before. Every case runs the real hook: JSON on stdin, exit 2 blocks."""
import json
import os
import subprocess
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
SWARM = os.path.dirname(HERE)
GUARD = os.path.join(SWARM, "guard.py")
ROUND_GUARD = os.path.join(SWARM, "round_guard.py")
REPLAY = os.path.join(HERE, "fixtures", "guard_replay", "commands.tsv")
sys.path.insert(0, SWARM)
import guard  # noqa: E402


class Lane(unittest.TestCase):
    def setUp(self):
        self.base = os.path.realpath(tempfile.mkdtemp(prefix="pai-guardx-"))
        self.addCleanup(__import__("shutil").rmtree, self.base, ignore_errors=True)
        self.wt, self.work, self.handoff = (os.path.join(self.base, n) for n in ("wt", "work", "handoff"))
        for d in (self.wt, self.work, self.handoff, os.path.join(self.wt, "src")):
            os.makedirs(d)

    def sub(self, text):
        return text.replace("@WT@", self.wt).replace("@WORK@", self.work).replace("@HANDOFF@", self.handoff)

    def run_hook(self, command, tmpdir=None, strict=True, via_round=False, cwd=None, no_tmpdir=False, proc_cwd=None):
        # The hook process gets a TMPDIR of its own making, never the caller's (verify sets one per test group; a shell
        # may hold anything): by default the folder that holds the three lane folders, which is a scratch folder for the
        # older write check (as /tmp was) and, being no lane folder, must not make anything deletable. A test that
        # wants a different TMPDIR passes it.
        env = dict(os.environ, TMPDIR=tmpdir or self.base)
        if no_tmpdir:  # a hook process that was started without any TMPDIR at all
            env.pop("TMPDIR")
        if via_round:
            argv = [sys.executable, "-B", ROUND_GUARD, "bash", "--root", self.wt, "--extra", self.work, "--extra", self.handoff]
        else:
            argv = [sys.executable, "-B", GUARD, "bash", "--root", self.wt]
            if strict:
                argv += ["--strict-destructive", "--lane-dir", self.work, "--lane-dir", self.handoff]
        data = {"tool_name": "Bash", "tool_input": {"command": self.sub(command)}, "cwd": cwd or self.wt}
        return subprocess.run(argv, input=json.dumps(data), capture_output=True, text=True, timeout=30, env=env,
                              cwd=proc_cwd)

    def blocked(self, command, **kw):
        p = self.run_hook(command, **kw)
        self.assertEqual(p.returncode, 2, "not blocked: %r\n%s" % (command, p.stderr))
        return p.stderr

    def allowed(self, command, **kw):
        p = self.run_hook(command, **kw)
        self.assertEqual(p.returncode, 0, "blocked: %r\n%s" % (command, p.stderr))


class Replay(Lane):
    def rows(self):
        with open(REPLAY) as f:
            return [line.rstrip("\n").split("\t") for line in f if line.strip() and not line.startswith("#")]

    def test_every_recorded_command_gets_its_verdict(self):
        rows = self.rows()
        self.assertGreaterEqual(len(rows), 20)
        for cid, verdict, provenance, command in rows:
            with self.subTest(case=cid):
                self.assertIn(verdict, ("block", "allow"))
                (self.blocked if verdict == "block" else self.allowed)(command)

    def test_the_fixture_has_both_kinds_and_says_where_each_line_came_from(self):
        rows = self.rows()
        self.assertEqual({r[1] for r in rows}, {"block", "allow"})
        self.assertTrue(all(r[2].strip() for r in rows), "a row without a provenance")  # every row says where it came from
        self.assertGreaterEqual(sum(r[2].startswith("verbatim") for r in rows), 6)


class Deleting(Lane):
    def test_the_reason_says_what_to_do_instead(self):
        err = self.blocked("rm -rf /tmp/prlk*")
        self.assertIn("exact paths you created", err)
        self.assertIn("pattern", err)
        err = self.blocked("rm /tmp/somebody-elses")
        self.assertIn("shared /tmp", err)
        self.assertIn("nothing in it may be deleted", err)

    def test_each_deleter_needs_literal_paths_inside_the_lane(self):
        for cmd in ("rm /tmp/x", "rm -rf /tmp/a /tmp/b", "rmdir /tmp/x", "unlink /tmp/x", "shred -n 3 /tmp/x",
                    "rm @WT@/*.pyc", "rm @WT@/a?.txt", "rm -r @WT@/{a,b}", "rm @WT@/[ab].txt", "rm $HOME/x", "rm -rf \"$T\"",
                    "rm $(ls @WT@)", "rm `ls`", "rm -- /etc/passwd", "rm -rf ~/x", "rm -rf /", "rm -rf @WT@/..",
                    "rm -rf @WT@", "rm -rf @WORK@", "rm -rf @HANDOFF@/", "rm -rf .", "rm -rf ..", "rm ../x",
                    "sudo rm -rf /tmp/x", "env A=1 rm /tmp/x", "nohup rm /tmp/x", "nice -n 5 rm /tmp/x", "timeout 5 rm /tmp/x",
                    "true && rm /tmp/x", "true; rm /tmp/x", "false || rm /tmp/x", "{ rm /tmp/x; }", "( rm /tmp/x )",
                    "if true; then rm /tmp/x; fi", "for f in a b; do rm -rf $f; done", "echo hi | rm /tmp/x", "true&&(rm /tmp/x)", "(true);rm /tmp/x", "echo $(true);rm /tmp/x", "(cd /tmp;true);(cd /tmp&&rm x)",
                    "true&&{ rm /tmp/x;}", "x=$((1+2)); rm /tmp/x", "true;;rm /tmp/x",
                    "bash -c 'rm -rf /tmp/x'", "sh -lc \"rm /tmp/x\"", "eval 'rm /tmp/x'", "echo $(rm /tmp/x)", "echo `rm /tmp/x`",
                    "echo \"$(rm /tmp/x)\"", "FOO=$(rm /tmp/x) true", "cd /tmp && rm x", "cd /tmp; rm -rf y", "cd $D && rm x",
                    "cd - && rm x", "pushd /tmp && rm x"):
            with self.subTest(cmd=cmd):
                self.blocked(cmd)

    def test_find_and_xargs_deletes(self):
        for cmd in ("find /tmp -name 'x*' -delete", "find /tmp/pai-pv-* -exec rmdir {} +", "find /tmp -exec rm -rf {} \\;",
                    "find /tmp -mmin -2 -exec rmdir {} \\;", "find /tmp -execdir rm {} +", "find /tmp -ok rm {} \\;",
                    "find @WT@ /tmp -name x -delete", "find $D -delete", "find @WT@ -exec sh -c 'rm -rf /tmp/o' \\;",
                    "find -L /tmp -delete", "find /tmp \\( -name a -o -name b \\) -delete",
                    "ls | xargs rm", "ls | xargs -0 rm -rf", "ls | xargs -I{} rm {}", "cat list | xargs -n1 sh -c 'rm $0'",
                    "find @WT@ | xargs rm", "echo a | xargs -r rmdir", "rsync -a --delete src/ /tmp/dst/",
                    "rsync -a --remove-source-files @WT@/a /tmp/b"):
            with self.subTest(cmd=cmd):
                self.blocked(cmd)

    def test_a_lane_cleaning_up_its_own_literal_paths_is_allowed(self):
        for cmd in ("rm @WT@/src/a.py", "rm -rf @WT@/build", "rm -f @WORK@/x @WORK@/y", "rmdir @HANDOFF@/tmp", "unlink @WORK@/a",
                    "rm src/a.py", "rm -rf -- src/old", "rm ./src/a.py", "cd src && rm a.py", "(cd src; rm a.py)",
                    "rm @WORK@/m/1/data.bin 2>&1", "rm -f @WT@/a 2>/dev/null || true", "shred -n 3 @WORK@/x",
                    "find @WT@ -name '*.pyc' -delete", "find @WORK@/m -name x -exec rm {} +", "find . -name '*.orig' -delete",
                    "find @WT@ \\( -name a -o -name b \\) -delete", "find @WT@ -type f -name x", "find /tmp -name 'x*'",
                    "find @WT@ -exec grep -l a {} +", "ls /tmp | xargs wc -l", "echo hi | xargs echo",
                    "rsync -a src/ @WORK@/copy/", "rsync -a --delete @WT@/src/ @WORK@/copy/", "bash -c 'rm @WORK@/a'",
                    "echo 'rm /tmp/x is only text'", "grep -n 'rm -rf /tmp' README.md", "ls /tmp; cat /etc/hostname"):
            with self.subTest(cmd=cmd):
                self.allowed(cmd)

    def test_the_shared_tmp_can_still_be_written_to(self):
        for cmd in ("echo x > /tmp/scratch.txt", "mkdir -p /tmp/mine && touch /tmp/mine/a", "cp @WT@/src/a /tmp/a",
                    "npm test > /tmp/t.log", "mv /tmp/a /tmp/b"):
            with self.subTest(cmd=cmd):
                self.allowed(cmd)

    def test_a_private_tmpdir_is_a_lane_folder_but_the_shared_one_is_not(self):
        priv = os.path.join(self.work, "priv-tmp")  # inside the lane's work folder
        os.makedirs(priv)
        self.allowed("rm -rf %s/prl1 %s/prl2/s" % (priv, priv), tmpdir=priv)
        self.allowed("tmux -S %s/prl1/s kill-server" % priv, tmpdir=priv)
        self.blocked("rm -rf %s/prl*" % priv, tmpdir=priv)
        self.blocked("rm -rf %s" % priv, tmpdir=priv)  # the folder itself, as for any lane folder
        for shared in ("/tmp", "/tmp/", "/var/tmp", "/dev/shm", "/"):
            with self.subTest(tmpdir=shared):
                self.blocked("rm -rf /tmp/mine", tmpdir=shared)
        lane = [self.wt, self.work, self.handoff]
        self.assertIsNone(guard.private_tmp({"TMPDIR": "/tmp"}, lane))
        self.assertIsNone(guard.private_tmp({"TMPDIR": "/tmp/../tmp/"}, lane))
        self.assertIsNone(guard.private_tmp({"TMPDIR": "relative/dir"}, lane))
        self.assertIsNone(guard.private_tmp({}, lane))
        self.assertEqual(guard.private_tmp({"TMPDIR": priv}, lane), priv)

    def test_a_tmpdir_outside_the_lane_makes_nothing_deletable(self):
        # F2 / guard review R9: verify gives every test group a TMPDIR of its own, a parent can leak another lane's
        # folder or $HOME into it; none of those is this lane's private folder.
        other = os.path.join(self.base, "other-lane-tmp")
        os.makedirs(os.path.join(other, "x"))
        for tmp in (other, self.base, os.path.dirname(self.base), os.path.expanduser("~")):
            with self.subTest(tmpdir=tmp):
                self.blocked("rm -rf %s/x" % other, tmpdir=tmp)
                self.blocked("rm %s/sibling.txt" % self.base, tmpdir=tmp)
                self.assertIsNone(guard.private_tmp({"TMPDIR": tmp}, [self.wt, self.work, self.handoff]))
        self.allowed("rm -rf @WORK@/x")  # the lane's own folders stay deletable, TMPDIR or none

    def test_a_tmpdir_that_only_starts_like_a_lane_folder_is_not_inside_it(self):
        sneaky = self.work + "-evil"
        os.makedirs(sneaky)
        self.blocked("rm -rf %s/x" % sneaky, tmpdir=sneaky)

    def test_the_private_tmpdir_of_a_headless_run_counts(self):
        # pai-hx-run: <work_dir>/headless/<run>.tmp, with --extra <work_dir> given to the guard
        run_tmp = os.path.join(self.work, "headless", "run-1.tmp")
        os.makedirs(os.path.join(run_tmp, "pai-tmux-1"))
        lane = [self.wt, self.work, self.handoff]
        self.assertEqual(guard.private_tmp({"TMPDIR": run_tmp}, lane), run_tmp)
        self.allowed("rm -rf %s/pai-tmux-1" % run_tmp, tmpdir=run_tmp, via_round=True)
        self.allowed("tmux -S %s/pai-tmux-1/s kill-server" % run_tmp, tmpdir=run_tmp, via_round=True)
        self.blocked("rm -rf %s" % run_tmp, tmpdir=run_tmp, via_round=True)  # the folder is the launcher's to remove

    def test_a_relative_tmpdir_is_not_private_even_when_the_hook_runs_inside_the_lane(self):
        # guard review R5: a relative TMPDIR must not be resolved against the hook's own working directory. Were it,
        # TMPDIR=priv with the hook started in the work folder would make <work>/priv a "private tmp", and a private
        # tmp (like any lane folder) cannot itself be deleted: the lane's own folder would be wrongly refused.
        os.makedirs(os.path.join(self.work, "priv", "x"))
        for rel in ("priv", "./priv", "../work/priv"):
            with self.subTest(tmpdir=rel):
                self.allowed("rm -rf @WORK@/priv", tmpdir=rel, proc_cwd=self.work, cwd=self.work)
                self.allowed("rm -rf @WORK@/priv/x", tmpdir=rel, proc_cwd=self.work, cwd=self.work)
        old = os.getcwd()
        os.chdir(self.work)
        self.addCleanup(os.chdir, old)
        self.assertIsNone(guard.private_tmp({"TMPDIR": "priv"}, [self.wt, self.work, self.handoff]))
        self.assertIsNone(guard.private_tmp({"TMPDIR": "."}, [self.wt, self.work, self.handoff]))

    def test_a_hook_without_any_tmpdir_still_decides_by_the_lane_folders(self):
        # guard review R6: no TMPDIR in the hook's environment (a bare cron/nohup shell): nothing is private, the lane
        # folders keep their rules, the shared /tmp still cannot be deleted from, and it does not crash into a block.
        # Without TMPDIR the older write check falls back to the system's /tmp as its scratch folder, so the lane is made
        # there (whatever TMPDIR the test run itself has); this test removes exactly the folder it made.
        self.base = os.path.realpath(tempfile.mkdtemp(prefix="pai-guardx-", dir="/tmp"))
        self.addCleanup(__import__("shutil").rmtree, self.base, ignore_errors=True)
        self.wt, self.work, self.handoff = (os.path.join(self.base, n) for n in ("wt", "work", "handoff"))
        for d in (self.wt, self.work, self.handoff, os.path.join(self.wt, "src")):
            os.makedirs(d)
        self.allowed("rm -rf @WORK@/x", no_tmpdir=True)
        self.allowed("rm @WT@/src/a.py", no_tmpdir=True)
        self.allowed("tmux -S @WORK@/s kill-server", no_tmpdir=True)
        self.allowed("mkdir -p /tmp/pai-guardx-nothing", no_tmpdir=True)  # writes to /tmp stay free; publish-check: allow
        self.blocked("rm -rf /tmp/mine", no_tmpdir=True)  # publish-check: allow
        self.blocked("rm -rf %s/x" % self.base, no_tmpdir=True)
        self.blocked("pkill -f sleep", no_tmpdir=True)
        self.assertIsNone(guard.private_tmp({}, [self.wt, self.work, self.handoff]))
        self.assertIsNone(guard.private_tmp({"TMPDIR": ""}, [self.wt, self.work, self.handoff]))

    def test_a_symlink_out_of_the_lane_does_not_launder_a_path(self):
        os.symlink("/tmp", os.path.join(self.wt, "to-tmp"))
        self.blocked("rm -rf @WT@/to-tmp/x")
        self.blocked("rm -rf @WT@/to-tmp/")
        self.allowed("rm @WT@/to-tmp")  # removes the link itself

    def test_a_working_directory_the_hook_cannot_know_blocks_relative_targets(self):
        self.blocked("cd \"$D\"; rm a.py")
        self.allowed("cd \"$D\"; rm @WT@/a.py")
        self.allowed("(cd /tmp; true); rm a.py")  # the subshell's cd does not leak
        self.blocked("cd src && rm ../../x")

    def test_unparsable_commands_with_a_dangerous_word_are_blocked(self):
        self.blocked("rm 'x")
        self.allowed("echo 'x")  # nothing dangerous in it; the older checks do not care either


class Killing(Lane):
    def test_kill_by_name_or_lookup_is_refused(self):
        for cmd in ("pkill -f prlk", "pkill tmux", "killall python3", "killall -9 tmux", "killall5", "sudo pkill -f x",
                    "kill $(pgrep -f x)", "kill -9 $(pgrep -f 'tmux -S /tmp/prlk')", "kill `pgrep x`", "kill \"$(cat pidfile)\"",
                    "pgrep -f x | xargs kill", "pgrep -f x | xargs -r kill -9", "pidof tmux | xargs kill", "kill $PID", "kill -9 \"$PID\"",
                    "kill -1", "kill -9 -1", "kill -TERM -1", "kill -- -1", "kill 0", "kill 1", "kill -9 0", "kill %?", "kill 12 $x",
                    "kill $$", "kill *", "kill 1*", "xargs kill < pids", "timeout 3 pkill x", "bash -c 'pkill x'",
                    "bash -c 'kill $(pgrep x)'"):
            with self.subTest(cmd=cmd):
                self.blocked(cmd)

    def test_kill_of_a_recorded_literal_pid_is_allowed(self):
        for cmd in ("kill 4242", "kill -9 4242", "kill -TERM 4242 4243", "kill -s TERM 4242", "kill -0 4242", "kill -- -4242",
                    "kill -9 4242 2>/dev/null", "kill 4242 || true", "kill %1", "kill $!", "kill -l", "kill -SIGKILL 4242",
                    "sleep 100 & kill $!"):
            with self.subTest(cmd=cmd):
                self.allowed(cmd)

    def test_tmux_kill_needs_a_socket_inside_the_lane(self):
        for cmd in ("tmux kill-server", "tmux kill-session", "tmux kill-session -t prl", "tmux kill-window -t x", "tmux kill-pane",
                    "tmux -L prl kill-server", "tmux -Lprl kill-server", "tmux -S /tmp/prlk/s kill-server",
                    "tmux -S /tmp/prlk/s kill-session -t x", "tmux -S $S kill-server", "tmux -S @WORK@/*.sock kill-server",
                    "tmux -S @WORK@/s/../../elsewhere/s kill-server", "tmux kill-serv", "tmux -S @WORK@/s new -d \\; kill-server",
                    "tmux -S /tmp/x/s new -d \\; kill-server", "tmux -f /dev/null kill-server", "kill-server", "tmux -S @WT@ kill-server",
                    "env tmux kill-server", "ls | xargs tmux kill-session -t",
                    "find @WORK@ -type s -exec tmux kill-server \\;"):
            with self.subTest(cmd=cmd):
                self.blocked(cmd)

    def test_tmux_with_a_lane_socket_is_allowed(self):
        for cmd in ("tmux -S @WORK@/sb/s kill-server", "tmux -S @WORK@/sb/s kill-session -t x", "tmux -S@WORK@/s kill-server",
                    "tmux -S @HANDOFF@/s kill-server", "tmux -S @WT@/.tmux/s kill-pane -t 1", "tmux -S @WORK@/s new -d -s a",
                    "tmux -S @WORK@/s send-keys -t a 'echo kill-server' Enter", "tmux ls", "tmux list-sessions",
                    "find @WORK@ -type s -exec tmux -S {} kill-server \\;", "tmux -S @WORK@/s -f /dev/null kill-server"):
            with self.subTest(cmd=cmd):
                self.allowed(cmd)


class Switch(Lane):
    def test_without_the_switch_the_old_rules_are_unchanged(self):
        for cmd in ("rm -rf /tmp/prlk*", "kill $(pgrep x)", "pkill -f x", "tmux kill-server", "rm @WT@/*.pyc"):
            with self.subTest(cmd=cmd):
                self.allowed(cmd, strict=False)

    def test_round_guard_turns_it_on_for_a_lane(self):
        self.blocked("rm -rf /tmp/prlk*", via_round=True)
        self.blocked("pkill -f x", via_round=True)
        self.allowed("rm -f @WORK@/m/1/data.bin", via_round=True)
        self.allowed("tmux -S @WORK@/s kill-server", via_round=True)
        self.allowed("rm -rf @HANDOFF@/tmp", via_round=True)
        self.allowed("echo x > /tmp/scratch", via_round=True)
        self.blocked("git commit -m x", via_round=True)  # the older checks still run

    def test_round_guard_lane_folders_come_from_extra(self):
        argv = [sys.executable, "-B", ROUND_GUARD, "bash", "--root", self.wt]  # no --extra: only the worktree
        data = {"tool_name": "Bash", "tool_input": {"command": "rm %s/a" % self.work}, "cwd": self.wt}
        p = subprocess.run(argv, input=json.dumps(data), capture_output=True, text=True, timeout=30)
        self.assertEqual(p.returncode, 2, p.stderr)

    def test_tmux_kill_with_a_find_placeholder_socket_only_counts_inside_the_find(self):
        # review R8 / M22: `{}` is a socket only as the argument of find -exec; a `{}` anywhere else is a brace
        self.allowed("find @WORK@ -type s -exec tmux -S {} kill-server \\;")
        self.blocked("tmux -S {} kill-server")
        self.blocked("find @WORK@ -type s -print; tmux -S {} kill-server")

    def test_a_heredoc_body_is_text_not_a_command(self):
        # review R8 / M24: what a heredoc holds is not run by the shell that reads it
        self.allowed("cat > @WT@/notes.md <<'EOF'\nrm -rf /tmp/prlk*\nkill $(pgrep -f x)\nEOF")
        self.blocked("cat > @WT@/notes.md <<'EOF'\nrm -rf /tmp/prlk*\nEOF\nrm -rf /tmp/prlk*")

    def test_a_bug_in_the_policy_fails_closed(self):
        orig = guard.check_destructive_lane
        try:
            def boom(*a, **k):
                raise RuntimeError("boom")
            guard.check_destructive_lane = boom
            with self.assertRaises(RuntimeError):
                guard.check_destructive("rm x", self.wt, [], self.wt)
        finally:
            guard.check_destructive_lane = orig
        # the hook entry point turns any exception into exit 2 (guard.main), as for the other checks
        with open(GUARD) as f:
            self.assertIn("fail closed", f.read())


if __name__ == "__main__":
    unittest.main()
