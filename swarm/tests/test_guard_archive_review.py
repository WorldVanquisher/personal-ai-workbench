"""What the independent review of test_guard_archive_bypasses.py found (guardarch2rev). Each command in the first classes was
allowed with the guard of that change and has to be refused now; the last classes are what has to stay allowed.
  R1  `time -p cp a /out/a`: the write-target code of that change dropped the options of `time` (a keyword in SHELL_KEYWORDS), so
      `time -p rm -rf /out/x` went from refused to allowed. Same for `command time -v`, `env time -v`.
  R2  words that open a hole for a GIT_ variable, hidden the way the names were hidden: quotes inside `sou''rce`, `B"ASH_ENV=f"`,
      a backtick in place of `$(...)`, `declare -n` with a name built from variables, `env -u X -S`.
  R3  tar options that write a file or delete: `-g`/`--listed-incremental`, `--index-file`, `--remove-files`.
  R4  wrappers that are not read (`taskset`, `flock`, `strace` ...) in front of a writer; the dashed git commands
      (`git-archive -o /out/a`, `/usr/lib/git-core/git-commit`).
  R5  false refusals the hole rules made: a `$` followed by the closing quote of a regex (`grep '\\.py$'`) read as ANSI-C quoting."""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from test_guard_archive_regressions import EnvLane  # noqa: E402


class R1TimeOptions(EnvLane):
    def test_time_with_options_is_looked_through(self):
        for why, cmd in (
                ("time -p cp", "time -p cp a @OUT@/a"),
                ("time -p rm", "time -p rm -rf @OUT@/x"),
                ("time -p tar", "time -p tar -xf a.tar -C @OUT@"),
                ("time -p git archive -o", "time -p git archive -o @OUT@/a HEAD"),
                ("time -- cp", "time -- cp a @OUT@/a"),
                ("command time -v", "command time -v cp a @OUT@/a"),
                ("env time -v", "env time -v cp a @OUT@/a"),
                ("nice time -p", "nice time -p cp a @OUT@/a"),
                ("time -f FMT", "time -f %e cp a @OUT@/a"),
                ("time in a loop", "for f in a; do time -p cp $f @OUT@/a; done")):
            with self.subTest(why):
                self.blocked(cmd)

    def test_time_with_options_inside_the_task_path_stays_allowed(self):
        self.allowed("time -p cp a docs/b")
        self.allowed("time -p python3 -m unittest")
        self.allowed("command time -v python3 x.py")
        self.allowed("time -f %e cp a docs/b")


class R2HolesHiddenBehindQuotes(EnvLane):
    def test_keywords_and_names_split_by_quotes_or_built_another_way(self):
        for why, cmd in (
                ("sou''rce", "printf x > docs/f; sou''rce docs/f; git archive HEAD"),
                ("s\"o\"urce", "printf x > docs/f; s\"o\"urce docs/f; git archive HEAD"),
                ("ev\\al", "printf x > docs/f; ev\\al \"$(cat docs/f)\"; git archive HEAD"),
                ("a quoted dot", "printf x > docs/f; '.' docs/f; git archive HEAD"),
                ("B\"ASH_ENV=f\"", "printf x > docs/f; env B\"ASH_ENV=docs/f\" bash -c 'git archive HEAD'"),
                ("BASH_E\"\"NV", "printf x > docs/f; env BASH_E\"\"NV=docs/f bash -c 'git archive HEAD'"),
                ("--rc''file", "printf x > docs/f; bash --rc''file docs/f -i -c 'git archive HEAD'"),
                ("env with a backtick", "printf x > docs/f; env `cat docs/f` git archive HEAD"),
                ("export with a backtick", "printf x > docs/f; export `cat docs/f`; git archive HEAD"),
                ("declare -n", "a=GIT_CON; b=FIG_COUNT; declare -n r=$a$b; r=1; export r; git archive HEAD"),
                ("local -n", "f() { local -n r=$a; r=1; git archive HEAD; }; f"),
                ("env -u X -S", "env -u X -S \"$V git archive HEAD\""),
                ("env -C d -S", "env -C docs -S \"$V git archive HEAD\""),
                ("env -i FOO=1 -S", "env -i FOO=1 -S \"$V git archive HEAD\"")):
            with self.subTest(why):
                self.blocked_with(cmd, "GIT_")

    def test_env_with_an_option_before_dash_s_writes_where_the_string_says(self):
        for cmd in ("env -u X -S 'cp a @OUT@/a'", "env -C docs -S 'cp a @OUT@/a'", "env --unset=X -S 'cp a @OUT@/a'",
                    "env -u X -i -S 'tar -xf a.tar -C @OUT@'"):
            with self.subTest(cmd):
                self.blocked(cmd)


class R3TarWritesAndDeletes(EnvLane):
    def test_tar_options_that_write_another_file_or_delete(self):
        for why, cmd in (
                ("-g", "tar -cf docs/a.tar -g @OUT@/snap src"),
                ("-g attached", "tar -cf docs/a.tar -g@OUT@/snap src"),
                ("--listed-incremental=", "tar -cf docs/a.tar --listed-incremental=@OUT@/snap src"),
                ("--listed-incremental apart", "tar -cf docs/a.tar --listed-incremental @OUT@/snap src"),
                ("--index-file", "tar -cvf docs/a.tar --index-file=@OUT@/idx src"),
                ("-xg", "tar -xg @OUT@/snap -f a.tar -C docs"),
                ("old style cfg", "tar cfg docs/a.tar @OUT@/snap src")):
            with self.subTest(why):
                err = self.blocked(cmd)
                self.assertIn("outside", err, cmd)
        for why, cmd in (("--remove-files", "tar -cf docs/a.tar --remove-files @OUT@/x"),
                         ("--remove-files in the task path too", "tar -cf docs/a.tar --remove-files src"),
                         ("--remove-files abbreviated", "tar -cf docs/a.tar --remove-f src")):
            with self.subTest(why):
                self.assertIn("deletes", self.blocked(cmd), cmd)

    def test_the_same_options_inside_the_task_path_stay_allowed(self):
        self.allowed("tar -cf docs/a.tar -g docs/snap src")
        self.allowed("tar -cvf docs/a.tar --index-file=docs/idx src")
        self.allowed("tar -cf docs/a.tar src")


class R4UnreadWrappersAndDashedGit(EnvLane):
    def test_a_writer_behind_a_wrapper_that_is_not_read_is_refused(self):
        for cmd in ("taskset 0x1 cp a @OUT@/a", "taskset -c 0 tar -xf a.tar -C @OUT@", "flock /tmp/l cp a @OUT@/a",
                    "flock -n /tmp/l tar -xf a.tar -C @OUT@", "strace -o /dev/null cp a @OUT@/a", "numactl -C 0 cp a @OUT@/a",
                    "unshare -r cp a @OUT@/a", "chroot / cp a @OUT@/a", "doas cp a @OUT@/a", "watch cp a @OUT@/a",
                    "systemd-run --user cp a @OUT@/a", "taskset -c 0 git archive -o @OUT@/a HEAD"):
            with self.subTest(cmd):
                self.blocked(cmd)

    def test_a_wrapper_that_is_not_read_in_front_of_a_reader_stays_allowed(self):
        self.allowed("taskset -c 0 python3 x.py")
        self.allowed("flock /tmp/l python3 x.py")
        self.allowed("strace -c ls docs")
        self.allowed("watch -n 1 ls docs")
        self.allowed("taskset -c 0 git status")

    def test_dashed_git_commands_are_git(self):
        for cmd in ("/usr/lib/git-core/git-commit -m x", "/usr/lib/git-core/git-push origin HEAD", "git-add -A", "git-reset --hard"):
            with self.subTest(cmd):
                self.assertIn("changes the repository", self.blocked(cmd), cmd)
        for cmd in ("git-archive -o @OUT@/a.tar HEAD", "/usr/lib/git-core/git-archive -o @OUT@/a.tar HEAD"):
            with self.subTest(cmd):
                self.blocked(cmd)
        self.blocked_with("GIT_CONFIG_COUNT=1 git-archive HEAD", "GIT_")
        self.blocked_with("env GIT_CONFIG_COUNT=1 /usr/lib/git-core/git-archive HEAD", "GIT_")

    def test_dashed_git_that_only_reads_and_other_git_tools_stay_allowed(self):
        self.allowed("git-archive HEAD | wc -c")
        self.allowed("git-lfs ls-files")
        self.allowed("git-filter-repo --help")


class R5NoFalseRefusalFromTheHoleRules(EnvLane):
    def test_a_regex_that_ends_in_a_dollar_inside_quotes_is_not_ansi_c_quoting(self):
        for cmd in ("git archive HEAD | tar -t | grep '\\.py$'",
                    "git archive HEAD | tar -t | grep -c 'py$'",
                    "git archive HEAD | tar -t | grep -v '^$'",
                    "git archive HEAD | tar -t | sed 's/$/ x/'",
                    "git archive HEAD | tar -t | awk '{print $NF}'",
                    "git archive HEAD | tar -t | grep -E 'a$|b$'"):
            with self.subTest(cmd):
                self.allowed(cmd)

    def test_ansi_c_quoting_of_a_name_is_still_refused(self):
        self.blocked_with("export $'GIT_CONF\\x49G_COUNT'=1; git archive HEAD", "GIT_")
        self.blocked_with("env $'GIT_CONFIG_COUNT=1' git archive HEAD", "GIT_")

    def test_everyday_commands_with_the_new_rules_in_reach(self):
        for cmd in ("git archive HEAD | tar -x -C docs",
                    "nice -n 10 cp a docs/b",
                    "tar -xzf a.tgz -C docs",
                    "timeout 5 tar -xf a.tar -C @C@/tmp",
                    "for f in a b; do cp $f docs/; done",
                    "git archive --format=tar.gz -o docs/x.tgz HEAD",
                    "export LC_ALL=C; git archive HEAD | tar -t",
                    "export PATH=\"$PATH:docs\"; git archive HEAD | tar -t",
                    "env LC_ALL=C git archive HEAD | tar -t",
                    "cd docs && git archive HEAD | tar -t",
                    "git archive HEAD | tar -x -C docs --strip-components=1",
                    "nice -n 10 python3 -m unittest discover -s swarm/tests -p 'test_guard*.py'",
                    "timeout --signal=KILL 5 python3 x.py",
                    "time python3 x.py"):
            with self.subTest(cmd):
                self.allowed(cmd)


if __name__ == "__main__":
    unittest.main()
