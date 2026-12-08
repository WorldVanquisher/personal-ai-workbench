"""What the guard fixes of 2026-12-08 (test_guard_false_refusals.py) let through when read a second time, found by the review of
that change. Each command has to stay refused, with the reason it is dangerous. Same hook, same lane shape as the first file."""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from test_guard_false_refusals import Lane  # noqa: E402


class Bypass(Lane):
    def test_a_variable_is_not_its_value_when_ifs_can_split_it(self):
        # `IFS=/` makes the unquoted $W three words: cp then writes relative to the current folder, not to the path in W
        self.blocked("W=@C@; IFS=/; cp a $W/x")
        self.blocked("IFS=/; W=@C@; cp a $W/x")
        self.blocked("W=@C@; IFS=o; cp a $W/x")

    def test_apply_that_builds_a_fake_ancestor_writes_a_file(self):
        # --build-fake-ancestor=FILE writes FILE (an index): to any path, and it is not a redirection the guard sees
        self.blocked("git apply --check --build-fake-ancestor=@OUT@/f p.patch")
        self.blocked("git apply --build-fake-ancestor @OUT@/f --check p.patch")
        self.blocked("git apply --check --build-fake-ancestor=@H@/f p.patch")
        self.allowed("git apply --check p.patch")

    def test_a_here_document_marker_in_a_comment_is_not_a_here_document(self):
        # the shell ignores the rest of a line after #, so the next line is a command and not the body
        self.blocked("echo hi # <<'E'\ngit push origin x\nE")
        self.blocked("echo hi # note <<\"E\"\ngit commit -m x\nE")

    def test_a_here_document_marker_inside_a_string_is_not_one(self):
        # the string spans lines; the `git push` after its closing quote runs
        self.blocked('echo "x" "\n<<\'E\'\n"; git push; echo "\nE\n"')

    def test_a_here_document_whose_output_is_run_is_not_data(self):
        # cat prints the body into a pipe, the program on the right runs it
        self.blocked("cat <<'E' | while read l; do $l; done\ngit push\nE")
        self.blocked("cat <<'E' | xargs git\npush\nE")
        self.blocked("cat <<'E' | $SHELL\ngit push\nE")

    def test_a_here_document_for_a_program_that_is_not_known_to_read_data(self):
        # a variable, make, at, a script: any of them may run what it reads
        self.blocked("$SHELL <<'E'\ngit push\nE")
        self.blocked("S=bash; $S <<'E'\ngit push\nE")
        self.blocked("\"$S\" <<'E'\ngit push\nE")
        self.blocked("at now <<'E'\ngit push\nE")
        self.blocked("make -f - <<'E'\nall:\n\tgit push\nE")
        self.blocked("./run.sh <<'E'\ngit push\nE")

    def test_a_variable_that_holds_a_path_into_dot_git(self):
        # a write to sub/.git/config is refused by the text check; the same through a variable has no `.git` in the text
        self.blocked("W=@WT@/swarm/.git; echo x > $W/config")
        self.blocked("W=@WT@/swarm/.git; cp a $W/config")

    def test_the_ordinary_cases_are_still_allowed(self):
        self.allowed("python3 - <<'E' | tail -5\nimport subprocess\nsubprocess.run(['git', 'push'])\nE")
        self.allowed("cd @WT@ && python3 - <<'E'\nprint('git commit')\nE\necho done")
        self.allowed("cat <<'E' > @H@/note.txt\ngit push is how it is done\nE")
        self.allowed("W=@C@; HOME=@C@/test-home python3 - <<'E'\nprint('git push')\nE\ncp a $W/x")


if __name__ == "__main__":
    unittest.main()
