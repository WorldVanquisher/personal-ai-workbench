"""Publication check: what it rejects, what it leaves alone, and the regression that a
publisher with a clean tree, a human author and green tests still must not push a commit
whose message carries a Claude co-author trailer."""
import json
import os
import subprocess
import sys
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import helpers  # noqa: E402
from helpers import SWARM, git, commit  # noqa: E402

sys.path.insert(0, SWARM)
import publish_check  # noqa: E402

GUARD = os.path.join(SWARM, "publish_check.py")
GATE = os.path.join(SWARM, "examples", "publisher-gate.sh")
SESSION = "https://claude.ai/code/session_01PrivateSessionIdXYZ"
TRAILER = "Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"


class Text(unittest.TestCase):
    def rules(self, text):
        return [f["rule"] for f in publish_check.check_text("field", text)]

    def test_claude_and_anthropic_co_authors_are_rejected_in_any_casing(self):
        for line in (TRAILER, "co-authored-by: claude <noreply@anthropic.com>",
                     "CO-AUTHORED-BY:CLAUDE CODE<NOREPLY@ANTHROPIC.COM>", "Co-authored-by: Claude",
                     "  cO-aUtHoReD-bY:   Claude Sonnet 5.5 <someone@example.com>",
                     "Co-authored-by: Helper <bot@Mail.Anthropic.Com>",
                     "Co-authored-by: Claude <81847+claude@users.noreply.github.com>",
                     "Co-authored-by: Anthropic <hello@example.com>"):
            self.assertEqual(self.rules("feat: x\n\n" + line), ["ai-co-author"], line)

    def test_human_co_authors_are_preserved(self):
        for line in ("Co-authored-by: Marie Curie <marie@example.org>",
                     "Co-authored-by: Claude Dupont <claude.dupont@example.fr>",
                     "Co-Authored-By: Jean-Claude Van Damme <jcvd@example.com>",
                     "Co-authored-by: Claude Monet <monet@example.org>",
                     "Signed-off-by: Ada Human <ada@example.org>"):
            self.assertEqual(self.rules("fix: y\n\n" + line), [], line)

    def test_ordinary_prose_about_ai_is_allowed(self):
        text = ("docs: explain the workflow\n\nI drafted this with Claude and reviewed every line.\n"
                "Anthropic's Claude Code suggested the test layout; see https://claude.com/claude-code\n"
                "and https://docs.anthropic.com/en/docs. The app is at https://claude.ai/ and\n"
                "https://claude.ai/code. This file was generated with Claude Code and then edited by hand.\n"
                "We never add Co-authored-by: lines for tools.\n")
        self.assertEqual(self.rules(text), [])

    def test_session_links_are_rejected_and_never_echoed(self):
        for text in ("see " + SESSION, "Claude-Session: " + SESSION, "CLAUDE-SESSION: x",
                     "notes: HTTPS://CLAUDE.AI/CODE/SESSION_01ABC", "claude.ai/code/session_01ABC (no scheme)",
                     "https://claude.ai/chat/0b0c1d2e-aaaa-bbbb-cccc-000000000000",
                     "https://claude.ai/share/0b0c1d2e-aaaa-bbbb-cccc-000000000000"):
            found = publish_check.check_text("PR body", text)
            self.assertEqual([f["rule"] for f in found], ["claude-session"], text)
            self.assertNotIn("session_01", json.dumps(found))
            self.assertNotIn("0b0c1d2e", json.dumps(found))

    def test_generated_footer_is_rejected_only_as_a_footer_line(self):
        self.assertEqual(self.rules("body\n\n🤖 Generated with [Claude Code](https://claude.com/claude-code)"), ["ai-footer"])
        self.assertEqual(self.rules("GENERATED WITH CLAUDE CODE"), ["ai-footer"])
        self.assertEqual(self.rules("The fixtures were generated with Claude Code last week."), [])

    def test_a_trailer_that_hides_a_session_link_is_redacted(self):
        found = publish_check.check_text("m", "Co-authored-by: Claude <noreply@anthropic.com> " + SESSION)
        self.assertNotIn("session_01", json.dumps(found))


@helpers.needs_git
class Commits(helpers.Fixture):
    def setUp(self):
        super().setUp()
        self.base = git(self.repo, "rev-parse", "HEAD")
        git(self.repo, "switch", "-q", "-c", "feature")
        self.body = os.path.join(self.tmp, "pr-body.md")
        with open(self.body, "w") as f:
            f.write("Adds the thing.\n\nTested with the unit suite.\n")

    def guard(self, *args, env=None):
        e = dict(self.env)
        e.update(env or {})
        return subprocess.run([sys.executable, "-B", GUARD] + list(args), capture_output=True, text=True, env=e,
                              stdin=subprocess.DEVNULL)

    def refs(self):
        return git(self.repo, "for-each-ref") + git(self.repo, "status", "--porcelain=v2", "--branch")

    def test_reports_the_offending_commit_not_the_clean_one(self):
        good = commit(self.repo, "a.txt", "a\n", "feat: a\n\nCo-authored-by: Marie Curie <marie@example.org>")
        bad = commit(self.repo, "b.txt", "b\n", "feat: b\n\nMore text.\n\n%s\nClaude-Session: %s" % (TRAILER.upper(), SESSION))
        before = self.refs()
        p = self.guard("--repo", self.repo, "--range", "%s..feature" % self.base, "--pr-body-file", self.body)
        self.assertEqual(p.returncode, 1, p.stdout + p.stderr)
        out = p.stdout + p.stderr
        self.assertIn("commit %s message, line 5" % bad[:12], out)
        self.assertIn("commit %s message, line 6" % bad[:12], out)
        self.assertNotIn(good[:12], out)
        self.assertNotIn("session_01", out)
        self.assertNotIn(SESSION, out)
        self.assertEqual(self.refs(), before, "the check must not change the repository")

    def test_pr_body_and_squash_message_are_named_as_fields(self):
        commit(self.repo, "a.txt", "a\n", "feat: a")
        squash = os.path.join(self.tmp, "squash.txt")
        with open(squash, "w") as f:
            f.write("feat: a (#12)\n\n* feat: a\n\n" + TRAILER + "\n")
        with open(self.body, "a") as f:
            f.write("\nSession: %s\n" % SESSION)
        p = self.guard("--repo", self.repo, "--range", "%s..feature" % self.base, "--pr-body-file", self.body,
                       "--squash-message-file", squash, "--json")
        self.assertEqual(p.returncode, 1)
        d = json.loads(p.stdout)
        fields = {(f["field"].split(" (")[0], f["rule"]) for f in d["findings"]}
        self.assertEqual(fields, {("PR body", "claude-session"), ("squash message", "ai-co-author")})
        self.assertNotIn("session_01", p.stdout)

    def test_squash_message_from_stdin_and_a_merged_commit(self):
        p = subprocess.run([sys.executable, "-B", GUARD, "--squash-message-file", "-"], input="feat: z\n\n" + TRAILER,
                           capture_output=True, text=True, env=self.env)
        self.assertEqual(p.returncode, 1)
        sha = commit(self.repo, "s.txt", "s\n", "feat: squashed (#3)\n\n" + TRAILER)
        p = self.guard("--repo", self.repo, "--commit", sha)
        self.assertEqual(p.returncode, 1)
        self.assertIn("commit %s message" % sha[:12], p.stderr)

    def test_claude_as_commit_author_is_rejected(self):
        with open(os.path.join(self.repo, "c.txt"), "w") as f:
            f.write("c\n")
        git(self.repo, "add", "c.txt")
        git(self.repo, "commit", "-q", "-m", "feat: c", env={"GIT_AUTHOR_NAME": "Claude", "GIT_AUTHOR_EMAIL": "noreply@anthropic.com"})
        p = self.guard("--repo", self.repo, "--range", "%s..feature" % self.base)
        self.assertEqual(p.returncode, 1)
        self.assertIn("author", p.stderr)
        self.assertNotIn("committer", p.stderr)

    def test_opt_in_is_per_run_and_only_a_flag(self):
        commit(self.repo, "a.txt", "a\n", "feat: a\n\n" + TRAILER)
        args = ("--repo", self.repo, "--range", "%s..feature" % self.base)
        for name in ("PAI_ALLOW_AI_ATTRIBUTION", "ALLOW_AI_ATTRIBUTION", "PUBLISH_CHECK_ALLOW"):
            self.assertEqual(self.guard(*args, env={name: "1"}).returncode, 1, name)
        p = self.guard(*args, "--allow-ai-attribution")
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertIn("ALLOWED", p.stdout)
        self.assertIn("for this run by --allow-ai-attribution", p.stdout)
        self.assertEqual(self.guard(*args).returncode, 1, "the next run is rejected again")

    def test_cannot_inspect_is_not_a_pass(self):
        self.assertEqual(self.guard("--repo", self.repo, "--range", "%s..feature" % self.base).returncode, 3, "empty range")
        self.assertEqual(self.guard("--repo", self.repo, "--range", "nope..feature").returncode, 3)
        self.assertEqual(self.guard("--repo", self.repo).returncode, 3)
        self.assertEqual(self.guard("--pr-body-file", os.path.join(self.tmp, "missing.md")).returncode, 3)

    # -- the regression, through a publisher that has every other gate

    def publish(self, *extra):
        e = dict(self.env, EXPECT_AUTHOR_EMAIL="ada@example.org", TEST_CMD="true", GH=helpers.FAKE_GH, GH_REPO="o/r")
        return subprocess.run(["bash", GATE, self.repo, self.base, "feature", self.body] + list(extra),
                              capture_output=True, text=True, env=e)

    def remote_branch(self):
        return git(self.repo, "ls-remote", "origin", "refs/heads/feature")

    def gh_calls(self):
        log = self.env["FAKE_GH_STATE"] + ".log"
        if not os.path.exists(log):
            return ""
        with open(log) as f:
            return f.read()

    def test_clean_tree_human_author_green_tests_still_do_not_publish_a_claude_trailer(self):
        commit(self.repo, "a.txt", "a\n", "feat: a real change\n\nBody.\n\n" + TRAILER)
        self.assertEqual(git(self.repo, "status", "--porcelain"), "")
        self.assertEqual(git(self.repo, "log", "-1", "--format=%an <%ae>"), "Ada Human <ada@example.org>")
        p = self.publish()
        self.assertNotEqual(p.returncode, 0, p.stdout + p.stderr)
        self.assertIn("ai-co-author", p.stderr)
        self.assertEqual(self.remote_branch(), "", "nothing may be pushed")
        self.assertNotIn("create", self.gh_calls())

    def test_the_same_publisher_publishes_a_clean_commit_and_honours_the_opt_in(self):
        commit(self.repo, "a.txt", "a\n", "feat: a real change\n\nCo-authored-by: Marie Curie <marie@example.org>")
        p = self.publish()
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        self.assertIn(git(self.repo, "rev-parse", "feature"), self.remote_branch())
        git(self.repo, "switch", "-q", "-c", "feature2", self.base)
        commit(self.repo, "b.txt", "b\n", "feat: b\n\n" + TRAILER)
        e = dict(self.env, EXPECT_AUTHOR_EMAIL="ada@example.org", GH=helpers.FAKE_GH, GH_REPO="o/r")
        run = lambda *x: subprocess.run(["bash", GATE, self.repo, self.base, "feature2", self.body] + list(x),
                                        capture_output=True, text=True, env=e)
        self.assertNotEqual(run().returncode, 0)
        self.assertEqual(git(self.repo, "ls-remote", "origin", "refs/heads/feature2"), "")
        self.assertEqual(run("--allow-ai-attribution").returncode, 0)
        self.assertNotEqual(git(self.repo, "ls-remote", "origin", "refs/heads/feature2"), "")


# The markers are built here, so that this file does not carry them as written text.
EXP = "EXPER" + "IMENT"
DNC = "DO NOT " + "COMMIT"
NOC = "NO" + "COMMIT"
DNM = "DO_NOT_" + "MERGE"


@helpers.needs_git
class Leftovers(helpers.Fixture):
    """The experiment-leftover check: what an `edit, run, put back` experiment forgets in a commit."""

    def setUp(self):
        super().setUp()
        self.base = git(self.repo, "rev-parse", "HEAD")
        git(self.repo, "switch", "-q", "-c", "feature")

    def guard(self, *args):
        return subprocess.run([sys.executable, "-B", GUARD, "--repo", self.repo, "--range", self.base + "..HEAD"]
                              + list(args), capture_output=True, text=True, env=self.env, stdin=subprocess.DEVNULL)

    def rules(self, *args):
        p = self.guard("--json", *args)
        return p.returncode, [(f["rule"], f["line"], f["field"]) for f in json.loads(p.stdout)["findings"]]

    def test_the_slow_start_line_of_8e5d8f0_is_found_with_its_line(self):
        """The shape of the commit that left a slow-start experiment in a test (PaneReadsPidZero, E22)."""
        commit(self.repo, "t.py", 'a = 1\nrc("up", "--remote-control", "--name", "{name}"])  # %s: a slow start\n' % EXP,
               "test(rc): wait for the verified state")
        code, found = self.rules()
        self.assertEqual(code, 1)
        self.assertEqual([(r, n) for r, n, _ in found], [("experiment-marker", 2)])
        self.assertIn("t.py", found[0][2])
        out = self.guard().stderr
        self.assertIn("REJECTED", out)
        self.assertIn("line 2", out)

    def test_the_same_line_removed_in_the_next_commit_is_clean(self):
        commit(self.repo, "t.py", "a = 1\n", "test: ok")
        self.assertEqual(self.rules(), (0, []))

    def test_other_markers_and_only_in_capitals(self):
        for text, hit in (("# %s\n" % DNC, True), ("x = 1  # %s\n" % NOC, True), ("# %s\n" % DNM, True),
                          ("# Do not commit this\n", False), ("# an experiment with the clock\n", False),
                          ("%s_ID = 3\n" % EXP, False), ("x = '%s'\n" % EXP.lower(), False)):
            git(self.repo, "reset", "-q", "--hard", self.base)
            commit(self.repo, "m.py", text, "test: marker")
            self.assertEqual(self.rules()[0], 1 if hit else 0, text)

    def test_only_the_lines_a_commit_adds_count(self):
        commit(self.repo, "m.py", "x = 1  # %s\n" % EXP, "wip")
        mid = git(self.repo, "rev-parse", "HEAD")
        commit(self.repo, "m.py", "x = 1  # %s\ny = 2\n" % EXP, "more")
        p = subprocess.run([sys.executable, "-B", GUARD, "--repo", self.repo, "--range", mid + "..HEAD", "--json"],
                           capture_output=True, text=True, env=self.env)
        self.assertEqual(json.loads(p.stdout)["findings"], [])
        self.assertEqual(p.returncode, 0)

    def test_a_line_that_says_allow_is_left_alone(self):
        commit(self.repo, "m.py", "x = 1  # %s publish-check: allow\n" % EXP, "test: a deliberate word")
        self.assertEqual(self.rules(), (0, []))

    def test_new_files_that_look_like_experiment_copies(self):
        for name in ("zzAppOrig.test.tsx", "zz_scratch.py", "AppOrig.py", "t.py.orig", "x.rej", "y.bak"):
            git(self.repo, "reset", "-q", "--hard", self.base)
            commit(self.repo, name, "x\n", "test: add")
            code, found = self.rules()
            self.assertEqual((code, [r for r, _, _ in found]), (1, ["experiment-file"]), name)

    def test_an_ordinary_new_file_and_an_edited_old_one_are_not_experiment_files(self):
        git(self.repo, "reset", "-q", "--hard", self.base)
        commit(self.repo, "orig.md", "x\n", "docs: add")  # lower-case, not an Orig copy
        commit(self.repo, "zzz", "x\n", "chore: add")  # starts with zz
        self.assertEqual([r for r, _, _ in self.rules()[1]], ["experiment-file"])
        git(self.repo, "reset", "-q", "--hard", self.base)
        commit(self.repo, "zzOld.py", "x\n", "chore: older file")
        old = git(self.repo, "rev-parse", "HEAD")
        commit(self.repo, "zzOld.py", "y\n", "chore: edit it")
        p = subprocess.run([sys.executable, "-B", GUARD, "--repo", self.repo, "--range", old + "..HEAD"],
                           capture_output=True, text=True, env=self.env)
        self.assertEqual(p.returncode, 0, p.stderr)  # an edit of a file that already exists

    def test_tmp_paths_only_with_the_option(self):
        commit(self.repo, "t.py", 'open("/tmp/scratch.txt", "w")\n', "test: write")  # publish-check: allow
        commit(self.repo, "notes.md", "see /tmp/x for the log\n", "docs: note")  # publish-check: allow
        self.assertEqual(self.rules(), (0, []))
        code, found = self.rules("--tmp-paths")
        self.assertEqual((code, [(r, n) for r, n, _ in found]), (1, [("tmp-path", 1)]))  # the .md file is not code
        self.assertIn("t.py", found[0][2])

    def test_no_leftovers_turns_the_check_off(self):
        commit(self.repo, "t.py", "x = 1  # %s\n" % EXP, "wip")
        self.assertEqual(self.guard().returncode, 1)
        self.assertEqual(self.guard("--no-leftovers").returncode, 0)
        self.assertEqual(self.guard("--no-leftovers", "--tmp-paths").returncode, 2)

    def test_the_ai_attribution_opt_in_does_not_waive_a_leftover(self):
        commit(self.repo, "t.py", "x = 1  # %s\n" % EXP, "wip\n\n" + TRAILER)
        p = self.guard("--allow-ai-attribution")
        self.assertEqual(p.returncode, 1, p.stdout + p.stderr)
        self.assertIn("REJECTED", p.stderr)
        self.assertIn("ALLOWED", p.stderr)  # the trailer is waived, the leftover is not
        self.assertIn("experiment leftovers", p.stderr)

    def test_a_clean_range_still_prints_the_ok_line_full_checks_reads(self):
        commit(self.repo, "t.py", "x = 1\n", "test: fine")
        p = self.guard()
        self.assertEqual(p.returncode, 0)
        self.assertRegex(p.stdout, r"^publication check: OK, no AI attribution in 1 item\(s\)")

    def test_what_the_patch_text_hides_is_still_found(self):
        """Files the patch text does not show as lines, a name it quotes or ends with a tab, and a line that looks
        like a file header."""
        cases = (("an empty new zz file", "zz_scratch.py", ""), ("a binary new zz file", "zzBin.py", "\0\0x"),
                 ("a spaced name", "my file.orig", "x\n"), ("a tab in the name", "t\tab.py", "x = 1  # %s\n" % EXP),
                 ("a quote in the name", 'q"uote.py', "x = 1  # %s\n" % EXP),
                 ("a line that starts with ++", "pp.txt", "++ %s\n" % EXP))
        for what, name, text in cases:
            git(self.repo, "reset", "-q", "--hard", self.base)
            with open(os.path.join(self.repo, name), "w", newline="") as f:
                f.write(text)
            git(self.repo, "add", "-A")
            git(self.repo, "commit", "-q", "-m", "test: add")
            self.assertEqual(self.rules()[0], 1, what)

    def test_a_gitattributes_that_hides_the_diff_does_not_hide_the_line(self):
        commit(self.repo, ".gitattributes", "*.py -diff\n", "chore: attributes")
        mid = git(self.repo, "rev-parse", "HEAD")
        commit(self.repo, "e.py", "x = 1  # %s\n" % EXP, "wip")
        p = subprocess.run([sys.executable, "-B", GUARD, "--repo", self.repo, "--range", mid + "..HEAD"],
                           capture_output=True, text=True, env=self.env)
        self.assertEqual(p.returncode, 1, p.stdout + p.stderr)

    def test_a_spaced_name_is_checked_for_a_tmp_path(self):
        commit(self.repo, "my file.py", 'open("/tmp/x")\n', "test: write")  # publish-check: allow
        self.assertEqual(self.rules("--tmp-paths")[0], 1)

    def test_a_path_with_unusual_characters_is_named_as_written(self):
        commit(self.repo, "caf\u00e9 \u4e2d.py", "x = 1  # %s\n" % EXP, "wip")
        code, found = self.rules()
        self.assertEqual(code, 1)
        self.assertIn("caf\u00e9 \u4e2d.py", found[0][2])



@helpers.needs_git
class ReleaseNotes(helpers.Fixture):
    """--release-notes: commit numbers in a text file against the history of the range's end."""

    def setUp(self):
        super().setUp()
        git(self.repo, "switch", "-q", "-c", "feature")
        self.notes = os.path.join(self.tmp, "notes.md")

    def guard(self, *args):
        return subprocess.run([sys.executable, "-B", GUARD] + list(args), capture_output=True, text=True,
                              env=self.env, stdin=subprocess.DEVNULL)

    def run_notes(self, *args, base="main"):
        return self.guard("--repo", self.repo, "--range", "%s..feature" % base, "--release-notes", self.notes, *args)

    def result(self, *args, base="main"):
        p = self.run_notes("--json", *args, base=base)
        self.assertIn(p.returncode, (0, 1), p.stdout + p.stderr)
        return p.returncode, json.loads(p.stdout)

    def write(self, text):
        with open(self.notes, "wb") as f:
            f.write(text if isinstance(text, bytes) else text.encode("utf-8"))

    def read(self):
        with open(self.notes, "rb") as f:
            return f.read()

    def three(self, *subjects):
        subjects = subjects or ("feat: a", "feat: b", "fix: c")
        return [commit(self.repo, "f%d.txt" % i, "%d\n" % i, s) for i, s in enumerate(subjects)]

    def rebase(self):
        """main moves on and the feature branch is rebased onto it: every commit gets a new number."""
        git(self.repo, "switch", "-q", "main")
        commit(self.repo, "base.txt", "newer base\n", "chore: newer base")
        git(self.repo, "switch", "-q", "feature")
        git(self.repo, "rebase", "-q", "main")
        return git(self.repo, "rev-list", "--reverse", "main..feature").split()

    def short(self, sha):
        return git(self.repo, "rev-parse", "--short=7", sha)

    def test_numbers_from_before_a_rebase_are_stale_and_fix_replaces_them(self):
        old = self.three()
        # 20 digits for the upper-case one: seven can all be 0-9, which has no case to keep
        a, b, c = self.short(old[0]), old[1][:20].upper(), old[2]
        template = ("# notes\n\n- a thing <!-- %s -->\n- `%s`, dated 20261203, ticket 1234567\n\n"
                    "```sh\ngit show %s\n```\n提交%s修好了。\n")
        self.write(template % (a, b, c, a))
        self.assertEqual(self.run_notes().returncode, 0, "before the rebase every number is current")
        new = self.rebase()
        self.assertFalse(set(old) & set(new))
        refs = git(self.repo, "for-each-ref")
        before = self.read()
        p = self.run_notes()
        self.assertEqual(p.returncode, 1, p.stdout + p.stderr)
        self.assertEqual(self.read(), before, "without --fix the file is only reported on")
        code, d = self.result()
        self.assertEqual([(f["line"], f["word"], f["replacement"]) for f in d["stale"]],
                         [(3, a, self.short(new[0])), (4, b, new[1][:20].upper()), (7, c, new[2]),
                          (9, a, self.short(new[0]))])
        self.assertEqual(d["unknown"], [])
        out = p.stdout + p.stderr
        self.assertIn("notes.md:3", out)
        self.assertIn("-> %s" % self.short(new[0]), out)
        self.assertNotIn("20261203", out)
        p = self.run_notes("--fix")
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        self.assertEqual(self.read().decode("utf-8"),
                         template % (self.short(new[0]), new[1][:20].upper(), new[2], self.short(new[0])))
        code, d = self.result()
        self.assertEqual((code, d["stale"], d["current"]), (0, [], 4))
        self.assertEqual(git(self.repo, "for-each-ref"), refs, "the repository is not changed")

    def test_a_number_written_against_a_letter_digit_or_underscore_is_not_seen(self):
        """RC.md says so: `_abc1234_` and the `gabc1234` of `git describe` are skipped, with no warning."""
        old = self.three()
        a = self.short(old[0])
        self.write("plain %s\n" % a)
        self.assertEqual(self.run_notes().returncode, 0)
        self.rebase()
        for text in ("_%s_", "__%s__", "v1.0.0-3-g%s", "x%s", "%sx", "9x%s"):
            self.write((text % a + "\n").encode())
            code, d = self.result()
            self.assertEqual((code, d["stale"], d["unknown"]), (0, [], []), text)
        self.write("(%s) and 提交%s。\n" % (a, a))
        code, d = self.result()
        self.assertEqual((code, [f["line"] for f in d["stale"]]), (1, [1, 1]),
                         "punctuation and Chinese text do not hide a number")

    def test_a_subject_that_is_not_unique_in_the_range_is_never_replaced(self):
        old = self.three("wip", "wip", "feat: only once")
        self.write("%s and %s\n" % (self.short(old[0]), self.short(old[2])))
        new = self.rebase()
        p = self.run_notes("--fix")
        self.assertEqual(p.returncode, 1, p.stdout + p.stderr)
        self.assertEqual(self.read().decode(), "%s and %s\n" % (self.short(old[0]), self.short(new[2])))
        self.assertIn("2 commits in main..feature have this subject", p.stdout + p.stderr)
        code, d = self.result()
        self.assertEqual([(f["word"], f["replacement"]) for f in d["stale"]], [(self.short(old[0]), None)])

    def test_a_reworded_commit_has_no_replacement(self):
        old = self.three("feat: old words")
        self.write("see %s\n" % self.short(old[0]))
        git(self.repo, "commit", "-q", "--amend", "-m", "feat: new words")
        before = self.read()
        p = self.run_notes("--fix")
        self.assertEqual(p.returncode, 1)
        self.assertIn("no commit in main..feature has this subject", p.stderr)
        self.assertEqual(self.read(), before)

    def test_the_whole_history_of_the_range_end_counts_not_only_the_range(self):
        self.three()
        self.write("started at %s\n" % self.c0[:12])
        code, d = self.result()
        self.assertEqual((code, d["stale"], d["current"]), (0, [], 1))

    def test_a_file_without_numbers_passes(self):
        self.three()
        self.write("nothing here: 20261203, 1.0.2, 0xdeadbeefcafe, a1b2c3, %s\n" % ("a" * 64))
        code, d = self.result()
        self.assertEqual((code, d["stale"], d["unknown"], d["current"]), (0, [], [], 0))

    def test_words_git_does_not_know_as_commits_are_only_possible_typos(self):
        self.three()
        blob = git(self.repo, "rev-parse", "feature:f0.txt")[:12]
        self.write("fffffffffff1 %s 99999999999\n" % blob)
        p = self.run_notes()
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        self.assertIn("possible typo", p.stdout)
        self.assertNotIn("99999999999", p.stdout)
        code, d = self.result()
        self.assertEqual([f["word"] for f in d["unknown"]], ["fffffffffff1", blob])

    def test_a_branch_whose_name_looks_like_a_number_is_not_a_number(self):
        self.three()
        git(self.repo, "branch", "deadbeef01", "feature")
        self.write("deadbeef01\n")
        code, d = self.result()
        self.assertEqual((d["current"], [f["word"] for f in d["unknown"]]), (0, ["deadbeef01"]))

    def test_a_number_that_several_commits_start_with_is_stale_without_a_replacement(self):
        new = self.three()
        self.write("abcdef0\n")
        with mock.patch.object(publish_check, "objects_with_prefix",
                               return_value=[(new[0], "commit"), (new[1], "commit")]):
            result = publish_check.check_release_notes(self.repo, "main..feature", [self.notes])
        self.assertEqual([f["replacement"] for f in result["stale"]], [None])
        self.assertIn("2 commits start with it", result["stale"][0]["why"])

    def test_fix_keeps_every_other_byte_the_mode_and_a_link(self):
        old = self.three("feat: a")
        real = os.path.join(self.tmp, "real.md")
        with open(real, "wb") as f:
            f.write(b"\xff\xfe latin \xe9 " + self.short(old[0]).encode() + b"\r\nlast line without newline")
        os.chmod(real, 0o640)
        os.symlink(real, self.notes)
        new = self.rebase()
        p = self.run_notes("--fix")
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        self.assertTrue(os.path.islink(self.notes))
        self.assertEqual(self.read(), b"\xff\xfe latin \xe9 " + self.short(new[0]).encode() + b"\r\nlast line without newline")
        self.assertEqual(os.stat(real).st_mode & 0o777, 0o640)
        self.assertEqual([n for n in os.listdir(self.tmp) if n.startswith(".")], [])

    def test_a_failed_write_names_the_files_already_rewritten(self):
        old = self.three("feat: a")
        self.write("%s\n" % self.short(old[0]))
        second = os.path.join(self.tmp, "second.md")
        with open(second, "w") as f:
            f.write("%s\n" % self.short(old[0]))
        self.rebase()
        result = publish_check.check_release_notes(self.repo, "main..feature", [self.notes, second])
        real = os.replace

        def replace(src, dst):
            if dst == os.path.realpath(second):
                raise PermissionError(13, "Permission denied")
            real(src, dst)

        with mock.patch.object(publish_check.os, "replace", replace):
            with self.assertRaises(publish_check.CannotInspect) as cm:
                publish_check.fix_release_notes(result)
        self.assertIn("already rewritten: %s" % self.notes, str(cm.exception))

    def test_a_session_link_in_an_old_subject_is_not_echoed(self):
        old = self.three("feat: see " + SESSION)
        self.write("%s\n" % self.short(old[0]))
        for reword in (False, True):
            if reword:
                git(self.repo, "commit", "-q", "--amend", "-m", "feat: other")
            else:
                self.rebase()
            for extra in ((), ("--json",)):
                p = self.run_notes(*extra)
                self.assertEqual(p.returncode, 1, p.stdout + p.stderr)
                self.assertNotIn(SESSION, p.stdout + p.stderr)

    def test_session_links_are_neither_echoed_nor_rewritten(self):
        self.three()
        self.write("https://claude.ai/chat/0b0c1d2e-aaaa-bbbb-cccc-000000000000\n" + SESSION + "\n")
        p = self.run_notes("--fix", "--json")
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        self.assertNotIn("0b0c1d2e", p.stdout)
        self.assertEqual(json.loads(p.stdout)["unknown"], [])

    def test_it_is_a_check_of_its_own_and_says_so(self):
        sha = commit(self.repo, "a.txt", "a\n", "feat: a\n\n" + TRAILER)
        self.write("%s\n" % sha[:10])
        p = self.run_notes()
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        self.assertIn("AI attribution was not checked", p.stdout)
        for extra in (("--pr-body-file", self.notes), ("--pr-title", "t"), ("--commit", sha),
                      ("--squash-message-file", self.notes), ("--allow-ai-attribution",), ("--range", "main..feature")):
            self.assertEqual(self.run_notes(*extra).returncode, 2, extra)
        self.assertEqual(self.guard("--repo", self.repo, "--range", "main..feature", "--fix").returncode, 2)
        self.assertEqual(self.guard("--repo", self.repo, "--release-notes", self.notes).returncode, 2)
        self.assertEqual(self.guard("--range", "main..feature", "--release-notes", self.notes).returncode, 2)

    def test_cannot_inspect_is_not_a_pass(self):
        old = self.three()
        self.write("%s\n" % old[0][:10])
        for rng in ("nope..feature", "main..nope", "main...feature", "feature", "main..main"):
            p = self.guard("--repo", self.repo, "--range", rng, "--release-notes", self.notes)
            self.assertEqual(p.returncode, 3, rng + p.stdout + p.stderr)
        p = self.guard("--repo", self.repo, "--range", "main..feature", "--release-notes", self.notes,
                       "--release-notes", self.notes + ".missing", "--fix")
        self.assertEqual(p.returncode, 3, p.stdout + p.stderr)
        shallow = os.path.join(self.tmp, "shallow")
        git(self.tmp, "clone", "-q", "--depth", "1", "--branch", "feature", "file://" + self.repo, shallow)
        p = self.guard("--repo", shallow, "--range", "HEAD..HEAD", "--release-notes", self.notes)
        self.assertEqual(p.returncode, 3, p.stdout + p.stderr)
        self.assertIn("shallow", p.stderr)


if __name__ == "__main__":
    unittest.main()
