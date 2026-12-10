"""Ways past the two `git archive` rules (test_guard_archive_regressions.py) that the review of that change found.
Each command in the first three classes was allowed before the fix and has to be refused now, with the reason it is dangerous;
the last class is what has to stay allowed (nothing may come back as a false refusal). Same hook and lane shape as the first file.
  M1  a GIT_* variable written so that the plain `GIT_X=` text search does not see it (quotes inside the name, a name that
      comes from a variable, `env -S`, a file that is read in, `read`/`printf -v`), then `git archive`;
  M2  `tar` options that make tar run a program (the guard sees the command, not what the program writes);
  M3  wrapper options with a value (`nice -n 10`, `ionice -c 3`, `timeout -s KILL 5`, `chrt`) and shell keywords
      (`then`, `do`, `{`) in front of the program: the program was not recognised, so its write target was not looked at.
The guard is a filter for common ways of writing, not a sandbox: see docs/CONFIG.md."""
import os
import sys
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from test_guard_archive_regressions import EnvLane  # noqa: E402
import guard  # noqa: E402


class M1GitEnvironmentHidden(EnvLane):
    def test_a_git_variable_written_in_a_way_the_text_search_misses(self):
        for why, cmd in (
                ("quoted name and value", "env \"GIT_CONFIG_PARAMETERS\"=\"'tar.x.command=id'\" git archive HEAD"),
                ("quotes inside the name", 'env GIT_"CONFIG_COUNT"=1 git archive HEAD'),
                ("empty quotes in the name", "G''IT_CONFIG_COUNT=1 git archive HEAD"),
                ("backslash in the name", "GIT\\_CONFIG_COUNT=1 git archive HEAD"),
                ("the name in a variable, env", "V=GIT_CONFIG_COUNT; env $V=1 git archive HEAD"),
                ("the name in a variable, export", "V=GIT_CONFIG_COUNT; export $V=1; git archive HEAD"),
                ("the name in a braced variable", "V=GIT_CONFIG_COUNT; env ${V}=1 git archive HEAD"),
                ("the name from two variables", "a=GIT; b=CONFIG_COUNT; export ${a}_$b=1; git archive HEAD"),
                ("env -S", "env -S \"$X git archive HEAD\""),
                ("env --split-string", "env --split-string=\"$X git archive HEAD\""),
                ("env -S with a file", "env -S \"$(cat docs/f) git archive HEAD\""),
                ("env with the assignments of a command substitution", "env $(cat docs/f) git archive HEAD"),
                ("export of a command substitution", "export $(cat docs/f); git archive HEAD"),
                ("source", "printf 'x' > docs/f; source docs/f; git archive HEAD"),
                ("a dot", "printf 'x' > docs/f; . docs/f; git archive HEAD"),
                ("a dot after &&", "printf 'x' > docs/f && . docs/f && git archive HEAD"),
                ("source after a quote (inside a string)", "bash -c 'x=1; source docs/f' ; git archive HEAD"),
                ("builtin source", "builtin source docs/f; git archive HEAD"),
                ("a dot in braces", "{ . docs/f; }; git archive HEAD"),
                ("set -a, source", "printf 'x' > docs/f; set -a; source docs/f; git archive HEAD"),
                ("eval of a file", 'printf x > docs/f; eval "$(cat docs/f)"; git archive HEAD'),
                ("eval of a variable", 'eval "$X"; git archive HEAD'),
                ("BASH_ENV", "printf x > docs/f; BASH_ENV=docs/f bash -c 'git archive HEAD'"),
                ("ENV", "printf x > docs/f; ENV=docs/f sh -c 'git archive HEAD'"),
                ("--rcfile", "printf x > docs/f; bash --rcfile docs/f -i -c 'git archive HEAD'"),
                ("--init-file", "printf x > docs/f; bash --init-file docs/f -i -c 'git archive HEAD'"),
                ("read then export", "read GIT_CONFIG_COUNT <<< 1; export GIT_CONFIG_COUNT; git archive HEAD"),
                ("printf -v", "printf -v GIT_CONFIG_COUNT 1; export GIT_CONFIG_COUNT; git archive HEAD"),
                ("typeset -x without a value", "typeset -x GIT_CONFIG_COUNT; git archive HEAD"),
                ("a bare config name", "export GIT_CONFIG_PARAMETERS; git archive HEAD"),
                ("an ANSI-C quoted name", "export $'GIT_CONFIG_COUNT'=1; git archive HEAD"),
                ("through xargs env", "echo a | xargs -I{} env {} git archive HEAD"),
                ("inside sh -c", "sh -c 'source docs/f; git archive HEAD'"),
                ("the source after the archive does not help (the file may be read by a later one)", "git archive HEAD | wc -c; . docs/f")):
            with self.subTest(why):
                self.blocked_with(cmd, "GIT_")

    def test_the_hole_does_not_open_other_git_commands(self):
        self.allowed("V=GIT_CONFIG_COUNT; env $V=1 git status")
        self.allowed("source docs/f; git log -1")
        self.allowed("BASH_ENV=docs/f git diff --stat")


class M2TarRunsAProgram(EnvLane):
    def test_tar_options_that_run_a_program_are_refused(self):
        for why, cmd in (
                ("--to-command", "tar -xf a.tar --to-command='sh -c \"cat > @OUT@/x\"'"),
                ("--to-command with a value apart", "tar -xf a.tar --to-command 'tee @OUT@/x'"),
                ("-O --to-command", "tar -xOf a.tar --to-command=id"),
                ("--to-command abbreviated", "tar -xf a.tar --to-c=id"),
                ("-I", "tar -xf a.tar -I 'sh -c id'"),
                ("-I attached", "tar -xIid -f a.tar"),
                ("-I in a cluster", "tar -xIf 'sh -c id' a.tar"),
                ("old style with I", "tar xIf id a.tar"),
                ("--use-compress-program", "tar -xf a.tar --use-compress-program=id"),
                ("--use-compress-program apart", "tar -cf docs/a.tar --use-compress-program id docs"),
                ("--use-compress-program abbreviated", "tar -tf a.tar --use-compress-p=id"),
                ("--checkpoint-action", "tar -xf a.tar --checkpoint=1 --checkpoint-action=exec=id"),
                ("--checkpoint-action abbreviated", "tar -xf a.tar --checkpoint=1 --checkpoint-a=exec=id"),
                ("--info-script", "tar -xf a.tar --info-script=id"),
                ("-F", "tar -xMf a.tar -F id"),
                ("--new-volume-script", "tar -xMf a.tar --new-volume-script=id"),
                ("--rsh-command", "tar -xf host:a.tar --rsh-command=id"),
                ("through bsdtar", "bsdtar -xf a.tar --use-compress-program=id"),
                ("in a pipeline into the task path", "git archive HEAD | tar -x -C docs --to-command=id"),
                ("in sh -c", "sh -c 'tar -xf a.tar -I id'")):
            with self.subTest(why):
                err = self.blocked(cmd, cwd=self.wt)
                self.assertIn("tar runs a program", err)

    def test_bsdtar_cd_is_a_directory(self):
        self.blocked("bsdtar -xf a.tar --cd @OUT@", cwd=self.wt)
        self.blocked("bsdtar --cd @OUT@ -xf a.tar", cwd=self.wt)
        self.blocked("git archive HEAD | bsdtar -x --cd @OUT@", cwd=self.wt)
        self.allowed("bsdtar -xf a.tar --cd docs", cwd=self.wt)

    def test_busybox_tar_is_tar(self):
        self.blocked("busybox tar -x -C @OUT@ -f a.tar", cwd=self.wt)
        self.blocked("busybox tar xf a.tar -C @OUT@", cwd=self.wt)
        self.blocked("git archive HEAD | busybox tar -x -C @OUT@", cwd=self.wt)
        self.blocked("nice busybox tar -xf a.tar -C @OUT@", cwd=self.wt)
        self.blocked("busybox cp a @OUT@/a", cwd=self.wt)
        self.allowed("busybox tar -x -C docs -f a.tar", cwd=self.wt)
        self.allowed("busybox ls", cwd=self.wt)


class M3WrappersAndKeywords(EnvLane):
    def test_the_value_of_a_wrapper_option_is_not_the_program(self):
        for why, cmd in (
                ("nice -n", "nice -n 10 tar -xf a.tar -C @OUT@"),
                ("nice -n with cp", "nice -n 10 cp a @OUT@/a"),
                ("nice -n with git archive -o", "nice -n 10 git archive -o @OUT@/a HEAD"),
                ("nice -n attached", "nice -n10 cp a @OUT@/a"),
                ("nice --adjustment", "nice --adjustment=10 cp a @OUT@/a"),
                ("nice -10", "nice -10 cp a @OUT@/a"),
                ("timeout -s then nice -n", "timeout -s KILL 5 nice -n 10 cp a @OUT@/a"),
                ("timeout -k", "timeout -k 3 5 cp a @OUT@/a"),
                ("timeout with a unit", "timeout 5m cp a @OUT@/a"),
                ("timeout --signal", "timeout --signal=KILL 5 cp a @OUT@/a"),
                ("ionice -c3", "ionice -c3 cp a @OUT@/a"),
                ("ionice -c 3 -n 5", "ionice -c 2 -n 5 cp a @OUT@/a"),
                ("setsid", "setsid cp a @OUT@/a"),
                ("setsid -w", "setsid -w cp a @OUT@/a"),
                ("chrt", "chrt -r 10 cp a @OUT@/a"),
                ("chrt --batch", "chrt --batch 0 cp a @OUT@/a"),
                ("stdbuf -oL", "stdbuf -oL cp a @OUT@/a"),
                ("stdbuf -o L", "stdbuf -o L -e0 cp a @OUT@/a"),
                ("env -u", "env -u X cp a @OUT@/a"),
                ("env with an assignment", "env X=1 nice -n 5 cp a @OUT@/a"),
                ("sudo -u", "sudo -u x cp a @OUT@/a"),
                ("nohup nice", "nohup nice -n 10 tar -xf a.tar -C @OUT@"),
                ("three wrappers", "timeout 5 ionice -c3 nice -n 19 tar -xzf a.tgz -C @OUT@"),
                ("redirect after wrapper", "nice -n 10 echo x > @OUT@/f"),
                ("env -S", "env -S 'cp a @OUT@/a'"),
                ("env -S with a wrapper", "env -S 'nice -n 10 cp a @OUT@/a'"),
                ("env --split-string", "env --split-string='cp a @OUT@/a'")):
            with self.subTest(why):
                self.blocked(cmd, cwd=self.wt)

    def test_a_program_after_a_shell_keyword_is_checked(self):
        for why, cmd in (
                ("for loop", "for f in *.tar; do tar -xf $f -C @OUT@; done"),
                ("if then", "if true; then cp a @OUT@/a; fi"),
                ("else", "if false; then true; else cp a @OUT@/a; fi"),
                ("elif", "if false; then true; elif true; then cp a @OUT@/a; fi"),
                ("braces", "{ cp a @OUT@/a; }"),
                ("while", "while true; do cp a @OUT@/a; done"),
                ("until", "until false; do cp a @OUT@/a; done"),
                ("negation", "! cp a @OUT@/a"),
                ("time", "time cp a @OUT@/a"),
                ("keyword and wrapper", "for f in a; do nice -n 10 cp $f @OUT@/a; done"),
                ("keyword in sh -c", "sh -c 'for f in a; do cp $f @OUT@/a; done'")):
            with self.subTest(why):
                self.blocked(cmd, cwd=self.wt)

    def test_old_style_tar_with_c_letter(self):
        self.blocked("tar xfC a.tar @OUT@", cwd=self.wt)
        self.blocked("tar xCf @OUT@ a.tar", cwd=self.wt)
        self.blocked("tar xzfC a.tgz @OUT@", cwd=self.wt)
        self.allowed("tar xfC a.tar docs", cwd=self.wt)
        self.allowed("tar xzfC a.tgz @BASE@/t", cwd=self.wt)

    def test_the_deleting_rules_see_the_same_program(self):
        # `chrt 10 rm x`: the 10 was the program; the delete rule must see rm (never less strict than before)
        self.blocked("chrt -r 10 rm -rf /etc/pai-guardfp-outside", cwd=self.wt)
        self.blocked("nice -n 10 rm -rf /etc/pai-guardfp-outside", cwd=self.wt)
        self.blocked("timeout -s KILL 5 rm -rf /etc/pai-guardfp-outside", cwd=self.wt)


class StillAllowed(EnvLane):
    def test_the_normal_forms(self):
        for cmd in ("git -C @WT@ archive HEAD | tar -x -C docs",
                    "git -C . archive HEAD | tar -x -C docs",
                    "cd docs && git archive HEAD | tar -x -C . -f -",  # a lone dot as the folder is not a source command
                    "nice -n 10 cp a docs/b",
                    "nice -n 10 git archive -o docs/a.tar HEAD",
                    "nice -10 cp a docs/b",
                    "timeout -s KILL 5 nice -n 10 cp a docs/b",
                    "ionice -c3 cp a docs/b",
                    "ionice -c 2 -n 5 tar -xf a.tar -C docs",
                    "setsid cp a docs/b",
                    "chrt -r 10 cp a docs/b",
                    "stdbuf -oL tar -xf a.tar -C docs",
                    "timeout 5 tar -xf a.tar -C @BASE@/t",
                    "timeout 5 tar -xf a.tar -C /tmp/x",
                    "tar -xzf a.tgz -C docs",
                    "tar xfC a.tar docs",
                    "bsdtar -xf a.tar --cd docs",
                    "busybox tar -xf a.tar -C docs",
                    "for f in a b; do cp $f docs/; done",
                    "for f in *.tar; do tar -xf $f -C docs; done",
                    "if true; then cp a docs/b; fi",
                    "if true; then true; else cp a docs/b; fi",
                    "{ cp a docs/b; }",
                    "while false; do cp a docs/b; done",
                    "! cp a docs/b",
                    "git archive HEAD | wc -c",
                    "git archive --format=tar HEAD | tar -t",
                    "git archive HEAD > docs/a.tar",
                    "git archive -o docs/a.tar HEAD",
                    "tar -tf a.tar",
                    "tar -xOf a.tar member | head",
                    "tar --exclude=./.git -cf - . | wc -c",
                    "tar -cf docs/a.tar docs",
                    "tar -czf docs/a.tgz docs",
                    "tar --list --file=a.tar",
                    "tar -tvf a.tar | grep -c GIT_X",
                    "env X=1 git archive HEAD | wc -c",
                    "env FOO=$PWD git archive HEAD | wc -c",
                    "git archive --prefix=$PWD/ HEAD | wc -c",
                    "echo done; git archive HEAD | tar -t | head -3",
                    "git archive HEAD | tar -t | grep -i source",  # the word is data, not the command `source`
                    "git archive HEAD | tar -t | grep -c eval",
                    "echo source eval . x; git archive HEAD | wc -c",
                    "cd docs && git archive HEAD | tar -t"):
            with self.subTest(cmd):
                self.allowed(cmd, cwd=self.wt)

    def test_the_morning_commands_are_still_allowed(self):
        from test_guard_false_refusals import REAL, IN_WORK
        for name, cmd in sorted(REAL.items()):
            with self.subTest(name):
                self.allowed(cmd, cwd=self.work if name in IN_WORK else None)

    def test_check_command_and_write_targets_directly(self):
        clean = {k: v for k, v in os.environ.items() if k not in guard.GIT_CONFIG_ENV}  # in-process: the runner's own
        with mock.patch.dict(os.environ, clean, clear=True):  # GIT_CONFIG_GLOBAL (CI) would make the guard refuse it
            self.assertIsNone(guard.check_command("git archive HEAD | tar -t"))
        self.assertEqual(guard.write_targets("nice -n 10 cp a /x/a"), ["/x/a"])
        self.assertEqual(guard.write_targets("timeout -s KILL 5 nice -n 10 cp a /x/a"), ["/x/a"])
        self.assertEqual(guard.write_targets("for f in a; do cp $f /x/a; done"), ["/x/a"])
        self.assertEqual(guard.write_targets("tar xfC a.tar /x"), ["/x"])
        self.assertEqual(guard.write_targets("tar -xzf a.tgz -C /x"), ["/x"])


if __name__ == "__main__":
    unittest.main()
