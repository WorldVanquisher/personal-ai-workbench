"""Developer notes and the boss view on the rules page (R7-INB-026/027/028, docs/REVIEW-NOTES.md): login and CSRF on
every route, notes are new Markdown files that never change a sealed handoff, the boss rows come from the same data
as the decision list. In-process server on a random 127.0.0.1 port."""
import hashlib
import json
import os
import sys
import time
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.dirname(HERE))
import review_notes  # noqa: E402
from test_rules_web import Base, sealed_handoff, rd, wr, write_proposal  # noqa: E402

TOTALS_OPEN = "## Summary\nx\n\nTotals: todo 2, doing 0, done 4, prototype 0, blocked 0, owner-only 0 (6 items)\n"
TOTALS_DONE = "## Summary\nx\n\nTotals: todo 0, doing 0, done 6, prototype 0, blocked 0, owner-only 0 (6 items)\n"


def tree_hash(d):
    """sha256 of every file's path and bytes under d: the frozen state of a sealed checkpoint."""
    h = hashlib.sha256()
    for root, _, files in sorted(os.walk(d)):
        for f in sorted(files):
            p = os.path.join(root, f)
            h.update(os.path.relpath(p, d).encode())
            with open(p, "rb") as fh:
                h.update(fh.read())
    return h.hexdigest()


class Unquote(unittest.TestCase):
    """review_notes._unquote: the `quote` line of a note is a JSON string; a hand-written plain one is kept."""

    def test_json_is_decoded_plain_or_broken_text_kept_and_empty_is_none(self):
        u = review_notes._unquote
        self.assertEqual(u('"says \\"no\\"\\nthen stops"'), 'says "no"\nthen stops')
        self.assertEqual(u('"\\u00e9t\\u00e9"'), "\u00e9t\u00e9")
        self.assertEqual(u("a plain quote, written by hand"), "a plain quote, written by hand")
        self.assertEqual(u('"never closed'), '"never closed')  # not JSON: taken as it is, no error
        self.assertEqual(u('plain "with" quotes inside'), 'plain "with" quotes inside')
        self.assertIsNone(u(None))
        self.assertIsNone(u(""))


class Notes(Base):
    def setUp(self):
        super().setUp()
        self.cp, self.sha = sealed_handoff(self.rd, "rules", "cp-A", body=TOTALS_OPEN)
        self.dir = "rules/cp-A"

    def note(self, text="check the CSRF test name", **kw):
        return self.post("/api/round/note", dict({"dir": self.dir, "expect_sha": self.sha, "text": text}, **kw))

    # -- login and CSRF ---------------------------------------------------------------------
    def test_routes_need_login_and_post_needs_csrf(self):
        for path in ("/api/round/boss", "/api/round/notes"):
            self.assertEqual(self.req("GET", path)[0], 401, path)
            self.assertEqual(self.req("GET", path, cookie="pai_md=forged")[0], 401, path)
            self.assertEqual(self.req("GET", path, cookie=self.cookie, host="evil.example:80")[0], 403, path)
            self.assertEqual(self.get(path)[0], 200, path)
        body = {"dir": self.dir, "expect_sha": self.sha, "text": "x"}
        self.assertEqual(self.req("POST", "/api/round/note", body)[0], 401)
        self.assertEqual(self.post("/api/round/note", body, csrf=False)[0], 403)
        self.assertEqual(self.req("POST", "/api/round/note", body, cookie=self.cookie, csrf=self.csrf,
                                  host="evil.example:80")[0], 403)
        self.assertFalse(os.path.exists(os.path.join(self.rd, "_notes")), "a refused request wrote nothing")

    # -- a note is a new file and the handoff is untouched ---------------------------------------
    def test_note_is_written_read_back_and_leaves_the_sealed_bytes_alone(self):
        before = tree_hash(self.cp)
        st, d = self.note()
        self.assertEqual((st, d["state"]), (200, "written"), d)
        self.assertEqual(tree_hash(self.cp), before, "the sealed checkpoint folder is byte-for-byte the same")
        self.assertTrue(d["path"].startswith(os.path.join(self.rd, "_notes", "rules", "cp-A") + os.sep))
        text = rd(d["path"])
        self.assertTrue(text.startswith("---\nformat: pai-review-note/1\n"))
        self.assertIn("target_sha256: %s\n" % self.sha, text)
        self.assertIn("author: owner\n", text)
        self.assertTrue(text.rstrip().endswith("check the CSRF test name"))
        st, got = self.get("/api/round/notes")
        self.assertEqual([(n["id"], n["author"], n["current"], n["text"]) for n in got["notes"]],
                         [(d["id"], "owner", True, "check the CSRF test name")])
        self.assertEqual(self.get("/api/round/notes?dir=inbox/cp-A")[1]["notes"], [])

    def test_the_handoff_can_still_be_approved_with_its_sealed_sha_after_notes(self):
        self.note()
        self.note("second remark")
        st, d = self.post("/api/round/handoff", {"dir": self.dir, "action": "approve", "expect_sha": self.sha})
        self.assertEqual((st, d.get("state")), (200, "approved"), d)
        self.assertEqual(len(self.get("/api/round/notes")[1]["notes"]), 2, "approving closes no note")

    def test_a_note_does_not_show_up_as_a_lane_or_a_pending_decision(self):
        before = self.get("/api/round/decisions")[1]["counts"]
        self.note()
        self.assertEqual(self.get("/api/round/decisions")[1]["counts"], before)
        self.assertEqual([l["lane"] for l in self.get("/api/round/boss")[1]["lanes"]], ["rules", "inbox"])

    def test_refusals_write_nothing(self):
        cases = [({"expect_sha": "0" * 16}, 409), ({"expect_sha": self.sha[:8]}, 400), ({"text": "  \n "}, 400),
                 ({"text": "x" * 4001}, 400), ({"text": "a\0b"}, 400), ({"dir": "rules/cp-Z"}, 404),
                 ({"dir": "../rules/cp-A"}, 400), ({"dir": "rules/../rules/cp-A"}, 400), ({"dir": "rules"}, 400),
                 ({"target_ref": "x y"}, 400)]
        for over, want in cases:
            st, d = self.note(**over)
            self.assertEqual(st, want, (over.keys(), d))
        self.assertFalse(os.path.exists(os.path.join(self.rd, "_notes")))

    def test_the_page_cannot_claim_to_be_the_mastermind(self):
        st, d = self.note(author="mastermind", via="file")
        self.assertEqual(st, 200)
        text = rd(d["path"])
        self.assertIn("author: owner\n", text)
        self.assertIn("via: web\n", text)

    def test_a_note_on_an_older_seal_is_marked_old_and_a_new_seal_refuses_the_old_sha(self):
        self.note()
        new = hashlib.sha256(b"re-sealed").hexdigest()
        seal = os.path.join(self.cp, "SEAL.json")
        doc = json.loads(rd(seal))
        doc.update(body_sha256=new, handoff_sha256=new)
        wr(seal, json.dumps(doc))
        st, d = self.note()
        self.assertEqual(st, 409)
        self.assertIn("sealed again", d["error"])
        self.assertFalse(self.get("/api/round/notes")[1]["notes"][0]["current"])

    def test_a_linked_lane_or_checkpoint_notes_folder_is_refused_and_junk_in_used_is_skipped(self):
        os.makedirs(os.path.join(self.rd, "_notes", "rules"))
        os.symlink(self.t, os.path.join(self.rd, "_notes", "rules", "cp-A"))
        with self.assertRaises(review_notes.NoteError) as e:
            review_notes.write_note(self.rd, self.dir, self.sha, "x")
        self.assertEqual(e.exception.status, 400)
        os.remove(os.path.join(self.rd, "_notes", "rules", "cp-A"))
        a = review_notes.write_note(self.rd, self.dir, self.sha, "one")
        with open(os.path.join(self.rd, "_notes", "rules", "USED.jsonl"), "w") as f:
            f.write("{torn\n[1]\n" + json.dumps({"note": a["id"].split("/")[2], "in": "cp-B"}) + "\n" + json.dumps({"note": a["id"].split("/")[2], "in": "cp-Z"}) + "\n")
        self.assertEqual(review_notes.notes(self.rd)[0]["used_in"], "cp-B", "junk lines are skipped, the first real line stands")

    def test_two_notes_in_the_same_second_are_two_files(self):
        now = time.gmtime(1_795_000_000)
        a = review_notes.write_note(self.rd, self.dir, self.sha, "one", now=now)
        b = review_notes.write_note(self.rd, self.dir, self.sha, "two", now=now)
        self.assertNotEqual(a["path"], b["path"])
        self.assertEqual([n["text"] for n in review_notes.notes(self.rd)], ["one", "two"])
        self.assertTrue(rd(a["path"]).endswith("one\n"), "the first file was not overwritten")

    def test_a_linked_notes_folder_is_refused(self):
        os.symlink(self.t, os.path.join(self.rd, "_notes"))
        with self.assertRaises(review_notes.NoteError):
            review_notes.write_note(self.rd, self.dir, self.sha, "x")


class Process(Base):
    """R7-INB-031: open notes -> a resume draft and next-Block item drafts -> marked as used. Nothing is sent."""

    def setUp(self):
        super().setUp()
        self.cp, self.sha = sealed_handoff(self.rd, "rules", "cp-A", body=TOTALS_OPEN)
        self.r = dict(self.round, state_dir=self.rd)
        self.r["lanes"][0]["def"].update(prefix="R7-RUL", items="R7-RUL-001..R7-RUL-020")
        self.a = review_notes.write_note(self.rd, "rules/cp-A", self.sha, "Show me the test name for the CSRF check.\nAnd the file.",
                                         now=time.gmtime(1_795_000_000))
        self.b = review_notes.write_note(self.rd, "rules/cp-A", self.sha, "# Split the page\nIt is too long.", author="mastermind",
                                         now=time.gmtime(1_795_000_100))

    def run_cli(self, *args):
        import contextlib
        import io
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            rc = review_notes.main(list(args))
        return rc, out.getvalue()

    def test_open_notes_by_round_and_lane(self):
        self.assertEqual([n["id"] for n in review_notes.open_notes(self.rd)], [self.a["id"], self.b["id"]])
        self.assertEqual(review_notes.open_notes(self.rd, "inbox"), [])
        rc, out = self.run_cli("list", self.rd)
        self.assertEqual(rc, 0)
        self.assertIn(self.a["id"], out)
        self.assertIn("2 note(s) open", out)
        rc, out = self.run_cli("list", self.rd, "--lane", "inbox")
        self.assertIn("0 note(s) open", out)

    def test_drafts_are_text_for_the_mastermind_and_queue_lines_and_are_not_sent(self):
        d = review_notes.drafts(self.r, "rules")
        self.assertIn("2 open", d["resume"])
        self.assertIn(self.a["id"], d["resume"])
        self.assertIn("Show me the test name for the CSRF check.", d["resume"])
        self.assertIn("mastermind on cp-A", d["resume"])
        self.assertEqual(d["items"].splitlines(), [
            "R7-RUL-021. Show me the test name for the CSRF check. (Source: note %s)" % self.a["id"],
            "R7-RUL-022. Split the page (Source: note %s)" % self.b["id"]])
        self.assertEqual(review_notes.write_drafts(self.r, "rules", d)[0], os.path.join(self.rd, "_notes", "rules", "DRAFT-resume.txt"))
        self.assertEqual(rd(os.path.join(self.rd, "_notes", "rules", "DRAFT-items.txt")), d["items"])
        # the queue accepts the lines as they are
        q = os.path.join(self.t, "items.txt")
        wr(q, d["items"])
        import subprocess
        p = subprocess.run([sys.executable, "-B", os.path.join(os.path.dirname(HERE), "..", "bin", "pai.py"), "queue", "init", os.path.join(self.t, "q.json"),
                            "--from", q], capture_output=True, text=True)
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        self.assertEqual(self.get("/api/round/decisions")[1]["counts"]["handoff"], 1, "drafting changes nothing on the page")

    def test_preview_writes_nothing_and_write_writes_two_files(self):
        rc, out = self.run_cli("draft", self.rd, "rules")
        self.assertIn("preview", out)
        self.assertFalse(os.path.exists(os.path.join(self.rd, "_notes", "rules", "DRAFT-resume.txt")))
        rc, out = self.run_cli("draft", self.rd, "rules", "--write")
        self.assertEqual(len([l for l in out.splitlines() if l.startswith("wrote ")]), 2)
        self.assertEqual(self.run_cli("draft", self.rd, "inbox")[1].strip(), "no open note for lane inbox")

    def test_marking_a_note_used_is_append_only_once_and_changes_the_lists(self):
        res = review_notes.mark_used(self.rd, self.a["id"], "cp-C")
        self.assertEqual((res["state"], res["in"]), ("used", "cp-C"))
        used = os.path.join(self.rd, "_notes", "rules", "USED.jsonl")
        first = rd(used)
        self.assertEqual(json.loads(first)["in"], "cp-C")
        self.assertEqual([n["id"] for n in review_notes.open_notes(self.rd)], [self.b["id"]])
        notes = {n["id"]: n for n in review_notes.notes(self.rd)}
        self.assertEqual((notes[self.a["id"]]["used_in"], notes[self.b["id"]]["used_in"]), ("cp-C", None))
        with self.assertRaises(review_notes.NoteError) as e:
            review_notes.mark_used(self.rd, self.a["id"], "cp-D")
        self.assertEqual(e.exception.status, 409)
        self.assertEqual(rd(used), first, "the log was not touched by the refused second mark")
        self.assertIn("used in cp-C", self.run_cli("list", self.rd, "--all")[1])
        self.assertNotIn("1 draft", self.run_cli("draft", self.rd, "rules")[1])
        self.assertEqual(review_notes.drafts(self.r, "rules")["notes"], [self.b["id"]])
        b = self.get("/api/round/boss")[1]["lanes"][0]
        self.assertEqual((b["notes"], b["notes_open"]), (2, 1))
        self.assertEqual(self.get("/api/round/notes")[1]["notes"][0]["used_in"], "cp-C")

    # -- PWR-S1: a note from the command line (docs/REVIEW-NOTES.md 1.1, question R7-INB-D2 = A) -------------------
    def pai(self, *args, agent=False):
        import subprocess
        env = {k: v for k, v in os.environ.items() if k not in ("CLAUDECODE", "CLAUDE_CODE_ENTRYPOINT", "CODEX_SANDBOX")}
        if agent:
            env["CLAUDECODE"] = "1"
        return subprocess.run([sys.executable, "-B", os.path.join(os.path.dirname(HERE), "..", "bin", "pai.py"), "agents",
                               "notes"] + list(args), capture_output=True, text=True, stdin=subprocess.DEVNULL, env=env)

    def test_add_previews_without_writing_and_names_the_sha(self):
        before = len(review_notes.notes(self.rd))
        p = self.pai("add", self.rd, "rules/cp-A", "--text", "check the Host test")
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        self.assertIn("--expect-sha %s" % self.sha[:16], p.stdout)
        self.assertEqual(len(review_notes.notes(self.rd)), before)
        p = self.pai("add", self.rd, "rules/cp-A", "--text", "check the Host test", "--write")  # no sha: nothing written
        self.assertEqual(p.returncode, 2, p.stdout + p.stderr)
        self.assertEqual(len(review_notes.notes(self.rd)), before)

    def test_add_writes_the_owners_note_with_the_sha_that_was_shown(self):
        p = self.pai("add", self.rd, "rules/cp-A", "--text", "check the Host test", "--expect-sha", self.sha[:16],
                     "--target-ref", "R7-RUL-002", "--write")
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        n = review_notes.open_notes(self.rd, "rules")[-1]
        self.assertEqual((n["author"], n["via"], n["target_ref"], n["text"], n["current"], n["quote"]),
                         ("owner", "file", "R7-RUL-002", "check the Host test", True, None))
        p = self.pai("add", self.rd, "rules/cp-A", "--text", "x", "--expect-sha", "0" * 16, "--write")
        self.assertEqual(p.returncode, 2)
        self.assertIn("MISMATCH", p.stdout + p.stderr)

    def test_an_agent_session_writes_only_a_mastermind_note_with_the_owners_words(self):
        base = ["add", self.rd, "rules/cp-A", "--text", "the owner wants the file named", "--expect-sha", self.sha[:16], "--write"]
        before = len(review_notes.notes(self.rd))
        for extra in ((), ("--by", "mastermind"), ("--by", "owner")):
            p = self.pai(*(base + list(extra)), agent=True)
            self.assertEqual(p.returncode, 2, (extra, p.stdout, p.stderr))
        self.assertEqual(len(review_notes.notes(self.rd)), before)
        p = self.pai(*(base + ["--by", "mastermind", "--quote", 'name the "file", please: now']), agent=True)
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        n = review_notes.open_notes(self.rd, "rules")[-1]
        self.assertEqual((n["author"], n["quote"]), ("mastermind", 'name the "file", please: now'))
        self.assertIn('owner\'s words: name the "file", please: now', review_notes.drafts(self.r, "rules")["resume"])

    def test_add_reads_a_file(self):
        f = os.path.join(self.t, "note.txt")
        wr(f, "first line\nsecond line\n")
        p = self.pai("add", self.rd, "rules/cp-A", "--file", f, "--expect-sha", self.sha[:16], "--write")
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        self.assertEqual(review_notes.open_notes(self.rd, "rules")[-1]["text"], "first line\nsecond line")
        p = self.pai("add", self.rd, "rules/cp-A", "--file", f + ".missing", "--expect-sha", self.sha[:16], "--write")
        self.assertEqual(p.returncode, 2)

    def test_refusals(self):
        for nid, label, st in (("rules/cp-A/none", "cp-C", 404), ("rules/cp-A", "cp-C", 400), ("../x/cp-A/y", "cp-C", 400),
                               (self.a["id"], "", 400), (self.a["id"], "a b", 400)):
            with self.assertRaises(review_notes.NoteError) as e:
                review_notes.mark_used(self.rd, nid, label)
            self.assertEqual(e.exception.status, st, (nid, label))
        self.assertEqual(self.run_cli("done", self.rd, "rules/cp-A/none", "--in", "cp-C")[0], 2)
        self.assertFalse(os.path.exists(os.path.join(self.rd, "_notes", "rules", "USED.jsonl")))

    def test_the_command_is_routed_through_pai_agents(self):
        import subprocess
        p = subprocess.run([sys.executable, "-B", os.path.join(os.path.dirname(HERE), "..", "bin", "pai.py"), "agents", "notes", "list", self.rd],
                           capture_output=True, text=True, stdin=subprocess.DEVNULL)
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        self.assertIn("2 note(s) open", p.stdout)


class Correct(Base):
    """A7: a note is never edited or deleted on disk; it is withdrawn (one appended line), and an edit is a new note
    that names the one it replaces. And a note on the round as a whole."""
    pai = Process.pai

    def setUp(self):
        super().setUp()
        self.cp, self.sha = sealed_handoff(self.rd, "rules", "cp-A", body=TOTALS_OPEN)
        self.r = dict(self.round, state_dir=self.rd)
        self.a = review_notes.write_note(self.rd, "rules/cp-A", self.sha, "wrong remark", now=time.gmtime(1_795_000_000))

    def ok(self, *args, **kw):
        p = self.pai(*args, **kw)
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        return p.stdout

    def refused(self, *args, **kw):
        p = self.pai(*args, **kw)
        self.assertEqual(p.returncode, 2, p.stdout + p.stderr)
        return p.stdout + p.stderr

    def test_withdraw_previews_then_appends_and_the_note_file_stays(self):
        before = rd(self.a["path"])
        used = os.path.join(self.rd, "_notes", "rules", "USED.jsonl")
        self.assertIn("preview", self.ok("withdraw", self.rd, self.a["id"]))
        self.assertFalse(os.path.exists(used))
        self.assertIn("withdrawn", self.ok("withdraw", self.rd, self.a["id"], "--reason", "I misread", "--write"))
        self.assertEqual(rd(self.a["path"]), before)
        line = json.loads(rd(used))
        self.assertEqual((line["in"], line["withdrawn"], line["by"], line["reason"]), ("withdrawn", True, "owner", "I misread"))
        n = review_notes.notes(self.rd)[0]
        self.assertEqual((n["withdrawn"], n["used_in"]), (True, "withdrawn"))
        self.assertEqual(review_notes.open_notes(self.rd), [])
        self.assertEqual(review_notes.drafts(self.r, "rules")["notes"], [])
        self.assertIn("withdrawn", self.ok("list", self.rd, "--all"))
        b = self.get("/api/round/boss")[1]["lanes"][0]
        self.assertEqual((b["notes"], b["notes_open"]), (0, 0))
        self.assertIn("withdrawn", self.refused("withdraw", self.rd, self.a["id"], "--write"))
        self.assertIn("withdrawn", self.refused("done", self.rd, self.a["id"], "--in", "cp-C"))

    def test_a_used_note_cannot_be_withdrawn_or_replaced(self):
        review_notes.mark_used(self.rd, self.a["id"], "cp-C")
        self.assertIn("cp-C", self.refused("withdraw", self.rd, self.a["id"], "--write"))
        before = len(review_notes.notes(self.rd))
        self.assertIn("cp-C", self.refused("add", self.rd, "rules/cp-A", "--text", "new", "--replaces", self.a["id"],
                                           "--expect-sha", self.sha[:16], "--write"))
        self.assertEqual(len(review_notes.notes(self.rd)), before, "nothing was written")

    def test_replace_writes_a_new_note_and_withdraws_the_old_one(self):
        self.ok("add", self.rd, "rules/cp-A", "--text", "right remark", "--replaces", self.a["id"], "--expect-sha",
                self.sha[:16], "--write")
        old, new = sorted(review_notes.notes(self.rd), key=lambda n: not n["withdrawn"])
        self.assertEqual((old["id"], old["replaced_by"], new["replaces"]), (self.a["id"], new["id"], self.a["id"]))
        self.assertEqual([n["text"] for n in review_notes.open_notes(self.rd)], ["right remark"])
        self.assertIn("no note", self.refused("add", self.rd, "rules/cp-A", "--text", "x", "--replaces", "rules/cp-A/none",
                                              "--expect-sha", self.sha[:16], "--write"))

    def test_an_agent_session_withdraws_only_as_mastermind_with_the_owners_words(self):
        for extra in ((), ("--by", "mastermind"), ("--by", "owner")):
            self.refused("withdraw", self.rd, self.a["id"], "--write", *extra, agent=True)
        self.assertEqual(len(review_notes.open_notes(self.rd)), 1)
        self.ok("withdraw", self.rd, self.a["id"], "--by", "mastermind", "--quote", "drop that one", "--write", agent=True)
        line = json.loads(rd(os.path.join(self.rd, "_notes", "rules", "USED.jsonl")))
        self.assertEqual((line["by"], line["quote"]), ("mastermind", "drop that one"))

    def test_a_mark_on_one_checkpoint_does_not_mark_a_note_of_the_same_name_on_another(self):
        cp, sha = sealed_handoff(self.rd, "rules", "cp-B", body=TOTALS_OPEN)
        b = review_notes.write_note(self.rd, "rules/cp-B", sha, "other checkpoint", now=time.gmtime(1_795_000_000))
        self.assertEqual(b["id"].split("/")[2], self.a["id"].split("/")[2])
        review_notes.mark_used(self.rd, self.a["id"], "cp-C")
        self.assertEqual([n["id"] for n in review_notes.open_notes(self.rd)], [b["id"]])
        review_notes.mark_used(self.rd, b["id"], "cp-D")
        self.assertEqual(review_notes.open_notes(self.rd), [])

    def test_an_old_used_line_without_a_checkpoint_still_counts(self):
        wr(os.path.join(self.rd, "_notes", "rules", "USED.jsonl"),
           json.dumps({"note": self.a["id"].split("/")[2], "in": "cp-C", "at": "2026-11-23T00:00:00Z"}) + "\n")
        self.assertEqual(review_notes.open_notes(self.rd), [])

    # -- the round as a whole ----------------------------------------------------------------
    def test_a_note_on_the_whole_round(self):
        self.assertIn("preview", self.ok("add", self.rd, "_round", "--text", "stop adding features"))
        self.assertFalse(os.path.exists(os.path.join(self.rd, "_notes", "_round")))
        self.ok("add", self.rd, "_round", "--text", "stop adding features", "--write")
        n = [x for x in review_notes.notes(self.rd) if x["lane"] == "_round"]
        self.assertEqual([(x["target"], x["checkpoint"], x["current"], x["author"]) for x in n],
                         [("round", "round", True, "owner")])
        self.assertTrue(n[0]["id"].startswith("_round/round/"))
        self.assertIn("2 note(s) open", self.ok("list", self.rd))
        import round_status
        r = {"round": "R", "project": "p", "base_sha": "0" * 40, "_path": os.path.join(self.rd, "ROUND.json"),
             "state_dir": self.rd, "lanes": []}
        self.assertEqual(round_status.as_json(r, [])["round_notes_open"], 1)
        self.assertIn("open note(s) on the whole round", round_status.render(r, []))
        lane = self.ok("draft", self.rd, "rules")
        self.assertIn("1 open note(s) on the whole round", lane)
        self.assertNotIn("stop adding features", lane)
        mine = self.ok("draft", self.rd, "_round", "--write")
        self.assertIn("stop adding features", mine)
        self.assertIn("PREFIX-NNN", mine)
        boss = self.get("/api/round/boss")[1]
        self.assertEqual((boss["round_notes_open"], [x["lane"] for x in boss["lanes"]].count("_round")), (1, 0))
        self.ok("done", self.rd, n[0]["id"], "--in", "cp-C")
        self.assertEqual(self.get("/api/round/boss")[1]["round_notes_open"], 0)

    def test_a_round_note_takes_no_sha_and_an_agent_needs_the_owners_words(self):
        self.assertIn("--expect-sha", self.refused("add", self.rd, "_round", "--text", "x", "--expect-sha", self.sha[:16],
                                                   "--write"))
        self.refused("add", self.rd, "_round", "--text", "x", "--write", agent=True)
        self.refused("add", self.rd, "_round", "--text", " ", "--write")
        self.assertFalse(os.path.exists(os.path.join(self.rd, "_notes", "_round")))
        self.assertEqual(self.post("/api/round/note", {"dir": "_round", "expect_sha": self.sha, "text": "x"})[0], 400,
                         "the page does not write round notes")


class Boss(Base):
    def test_one_row_per_lane_derived_from_the_same_data_as_the_decision_list(self):
        sealed_handoff(self.rd, "rules", "cp-A", body=TOTALS_OPEN)
        d_inbox, sha_inbox = sealed_handoff(self.rd, "inbox", "cp-A", body=TOTALS_DONE)
        self.assertEqual(self.get("/api/round/boss")[1]["lanes"][1]["accept"]["state"], "yes")
        st, d = self.post("/api/round/handoff", {"dir": "inbox/cp-A", "action": "approve", "expect_sha": sha_inbox})
        self.assertEqual(st, 200, d)
        st, b = self.get("/api/round/boss")
        self.assertEqual((st, b["format"], b["round"]), (200, "pai-round-boss", "R7-T"))
        rules, inbox = b["lanes"]
        self.assertEqual((rules["state"], rules["checkpoint"], rules["items"], rules["accept"]["state"]),
                         ("waiting for you", "cp-A", {"done": 4, "total": 6, "open": 2}, "yes"))
        self.assertEqual([(t["kind"], t["dir"]) for t in rules["todo"]], [("handoff", "rules/cp-A")])
        self.assertEqual((inbox["state"], inbox["items"]["open"], inbox["accept"]["state"], inbox["todo"]),
                         ("done", 0, "already accepted", []))
        pending = self.get("/api/round/decisions")[1]["pending"]
        self.assertEqual(b["pending"], len(pending))
        self.assertEqual(sum(len(l["todo"]) for l in b["lanes"]), len([p for p in pending if p["kind"] == "handoff"]))

    def test_a_lane_without_a_handoff_and_a_rejected_one_do_not_look_green(self):
        b = self.get("/api/round/boss")[1]["lanes"][0]
        self.assertEqual((b["state"], b["checkpoint"], b["accept"]["state"]), ("no handoff yet", None, "not yet"))
        _, sha = sealed_handoff(self.rd, "rules", "cp-A", body=TOTALS_OPEN)
        self.post("/api/round/handoff", {"dir": "rules/cp-A", "action": "reject", "expect_sha": sha, "reason": "no"})
        b = self.get("/api/round/boss")[1]["lanes"][0]
        self.assertEqual((b["accept"]["state"], b["todo"]), ("not yet", []))
        self.assertIn("rejected", b["accept"]["reason"])

    def dialog_row(self, lane, screen):
        """A `pai round status` row built by round_status's own classifier from a screen."""
        import round_status as rs
        state, why = rs.classify(screen, False, True)
        return {"lane": lane, "state": state, "why": why, "dialog": rs.dialog(screen)}

    TRUST = ("\x1b[2J\x1b[H Quick safety check: Is this a project you created or one you trust?\r\n\r\n"
             " Claude Code'll be able to read, edit, and execute files here.\r\n\r\n"
             " ❯ 1. Yes, I trust this folder\r\n   2. No, exit\r\n\r\n Enter to confirm · Esc to cancel\r\n")
    PERMISSION = ("\x1b[2J\x1b[H Bash command\r\n\r\n   rm -rf build\r\n\r\n Do you want to proceed?\r\n ❯ 1. Yes\r\n   2. No\r\n\r\n"
                  " Esc to cancel\r\n")

    def test_a_lane_stopped_at_a_dialog_is_the_owners_first_task_with_the_command_and_no_button(self):
        from unittest import mock
        import rules_web
        sealed_handoff(self.rd, "rules", "cp-A", body=TOTALS_OPEN)
        rows = [self.dialog_row("rules", self.TRUST), self.dialog_row("inbox", self.PERMISSION)]
        self.assertEqual([r["dialog"] for r in rows], ["trust", "permission"])
        with mock.patch.object(rules_web.RulesWeb, "lane_rows", lambda self_, r: rows):
            b = {l["lane"]: l for l in self.get("/api/round/boss")[1]["lanes"]}
        rules, inbox = b["rules"], b["inbox"]
        self.assertEqual(rules["state"], "waiting for you")
        first = rules["todo"][0]
        self.assertEqual((first["kind"], first["dialog"], first["command"]), ("dialog", "trust", "pai round answer rules --trust yes|no --write"))
        self.assertIn("folder-trust", first["text"])
        self.assertEqual(rules["todo"][1]["kind"], "handoff", "the sealed handoff is still theirs, after the dialog")
        self.assertEqual((inbox["todo"][0]["dialog"], inbox["state"]), ("permission", "waiting for you"))
        self.assertIn("permission", inbox["todo"][0]["text"])
        # P33B: pai answers only the folder-trust dialog, and `--choice` is not an option of `pai round answer`: the page must not offer it
        self.assertNotIn("--choice", inbox["todo"][0]["command"])
        self.assertNotIn("round answer", inbox["todo"][0]["command"])
        js = self.req("GET", "/static/rules.js")[2].decode()
        self.assertIn('t.kind === "dialog"', js)
        self.assertNotIn("answer-dialog", js)
        self.assertNotIn("sendKeys", js)
        self.assertEqual(self.post("/api/round/answer-dialog", {"lane": "rules"})[0], 404)

    def test_no_dialog_no_dialog_task(self):
        from unittest import mock
        import rules_web
        rows = [{"lane": "rules", "state": "idle", "why": "", "dialog": None}]
        with mock.patch.object(rules_web.RulesWeb, "lane_rows", lambda self_, r: rows):
            b = self.get("/api/round/boss")[1]["lanes"]
        self.assertTrue(all(t["kind"] != "dialog" for l in b for t in l["todo"]))

    def test_the_page_carries_the_boss_table_and_the_note_form(self):
        st, _, html = self.req("GET", "/rules", cookie=self.cookie)
        self.assertIn(b'id="boss"', html)
        st, _, js = self.req("GET", "/static/rules.js")
        self.assertIn(b"/api/round/note", js)
        self.assertIn(b"/api/round/boss", js)


class Ledger(Base):
    """R7-INB-030: every decision with its evidence, the approved sha, who decided and the default."""

    def setUp(self):
        super().setUp()
        import agents_inbox as ai
        self.md = write_proposal(self.rd, base=self.base)
        self.psha = ai.seal_proposal(self.md, self.repo)["sealed_sha256"]
        _, self.hsha = sealed_handoff(self.rd, "rules", "cp-A", body=TOTALS_OPEN)
        self.sheet = os.path.join(self.rd, "DECISIONS.md")
        wr(self.sheet, "- [ ] **R7-D7 Scope**：x\n  - 选项：A；B\n  - 默认：A（需要明确勾选前按推荐执行）\n\n"
                       "- [ ] **R7-D8 Naming**：y\n  - 选项：A；B\n  - 默认：B\n")

    def entries(self):
        st, d = self.get("/api/round/ledger")
        self.assertEqual(st, 200, d)
        self.assertEqual(d["format"], "pai-decision-ledger")
        return {e["id"]: e for e in d["entries"]}

    def sha_of(self, did):
        import decide
        return [x for x in decide.parse(rd(self.sheet)) if x["id"] == did][0]["sha"][:12]

    def test_needs_login_and_unanswered_items_show_the_default_and_that_it_was_not_applied(self):
        self.assertEqual(self.req("GET", "/api/round/ledger")[0], 401)
        e = self.entries()
        d7 = e["R7-D7"]
        self.assertEqual((d7["state"], d7["decided_by"], d7["default"]["applied"]), ("open", None, False))
        self.assertIn("A（需要明确勾选前按推荐执行）", d7["default"]["text"])
        self.assertEqual(e["R7-D8"]["default"]["text"], "B")
        self.assertEqual(len(d7["evidence"]["sha256"]), 64)
        self.assertTrue(d7["evidence"]["path"].endswith("DECISIONS.md"))
        for k in ("evidence", "version", "decided_by", "default"):
            self.assertIn(k, d7)
        self.assertIn("none", e["R7-RUL-P001"]["default"]["text"])

    def test_the_four_things_for_every_kind_of_decision(self):
        # a decision answered by the owner on the page, one answered by the mastermind with the owner's words,
        # one that took the default; a handoff approved on the page; a proposal approved on the page
        st, d = self.post("/api/round/answer", {"sheet": "DECISIONS.md", "id": "R7-D7", "sha": self.sha_of("R7-D7"), "choice": "A"})
        self.assertEqual(st, 200, d)
        import decide
        decide.answer(self.sheet, "R7-D8", self.sha_of("R7-D8"), "按默认 B", write=True, by="mastermind", quote="就按默认吧")
        self.assertEqual(self.post("/api/round/handoff", {"dir": "rules/cp-A", "action": "approve", "expect_sha": self.hsha})[0], 200)
        st, d = self.post("/api/rules/decide", {"id": "R7-RUL-P001", "file": os.path.relpath(self.md, self.rd), "action": "approve",
                                                "expect_sha": self.psha})
        self.assertEqual(st, 200, d)
        e = self.entries()
        self.assertEqual({k: v["state"] for k, v in e.items() if k in ("R7-D7", "R7-D8", "R7-T/rules/cp-A", "R7-RUL-P001")},
                         {"R7-D7": "decided", "R7-D8": "decided", "R7-T/rules/cp-A": "decided", "R7-RUL-P001": "decided"})
        a = e["R7-D7"]["decided_by"]
        self.assertEqual((a["by"], a["via"]), ("owner", "web"))
        m = e["R7-D8"]["decided_by"]
        self.assertEqual((m["by"], m["quote"]), ("mastermind", "就按默认吧"))
        self.assertTrue(e["R7-D8"]["default"]["applied"])
        self.assertFalse(e["R7-D7"]["default"]["applied"])
        h = e["R7-T/rules/cp-A"]
        self.assertEqual((h["decision"], h["decided_by"]["by"], h["decided_by"]["via"]), ("approved", "owner", "web"))
        self.assertEqual((h["evidence"]["path"], h["evidence"]["sha256"], h["version"]["sha256"]), ("rules/cp-A/HANDOFF.md", self.hsha, self.hsha))
        p = e["R7-RUL-P001"]
        self.assertEqual((p["decision"], p["decided_by"]["by"], p["decided_by"]["via"]), ("approved", "owner", "web"))
        self.assertEqual((p["evidence"]["sha256"], p["version"]["sha256"]), (self.psha, self.psha))
        self.assertTrue(p["evidence"]["path"].endswith("AGENTS-readonly-git.md"))

    def test_the_page_cannot_claim_another_decider(self):
        """The signed-in session is the owner: a `by` in the request body is ignored (F14's record stays honest)."""
        self.assertEqual(self.post("/api/round/handoff", {"dir": "rules/cp-A", "action": "approve", "expect_sha": self.hsha,
                                                          "by": "mastermind"})[0], 200)
        self.assertEqual(self.post("/api/rules/decide", {"id": "R7-RUL-P001", "file": os.path.relpath(self.md, self.rd),
                                                         "action": "approve", "expect_sha": self.psha, "by": "mastermind"})[0], 200)
        e = self.entries()
        self.assertEqual((e["R7-T/rules/cp-A"]["decided_by"]["by"], e["R7-RUL-P001"]["decided_by"]["by"]), ("owner", "owner"))

    def test_a_decision_with_no_decision_yet_lists_first_and_nothing_new_is_stored(self):
        files = lambda: sorted(os.path.join(r, f) for r, _, fs in os.walk(self.rd) for f in fs)
        before = files()
        d = self.get("/api/round/ledger")[1]
        self.assertEqual(files(), before, "reading the ledger writes nothing")
        self.assertEqual([x["state"] for x in d["entries"]], ["open"] * d["counts"]["open"] + ["decided"] * d["counts"]["decided"])

    def test_a_handoff_edited_after_its_approval_is_flagged_stale_in_the_ledger(self):
        self.assertEqual(self.post("/api/round/handoff", {"dir": "rules/cp-A", "action": "approve", "expect_sha": self.hsha})[0], 200)
        e = self.entries()["R7-T/rules/cp-A"]
        self.assertFalse(e["stale"])
        hp = os.path.join(self.rd, "rules", "cp-A", "HANDOFF.md")
        wr(hp, rd(hp) + "\nsneaked in after approval\n")
        e = self.entries()["R7-T/rules/cp-A"]
        self.assertTrue(e["stale"], e)
        self.assertEqual(e["state"], "decided")

    def test_an_unreadable_lane_is_unknown_not_green(self):
        from unittest import mock
        with mock.patch.object(review_notes, "_checkpoints", side_effect=OSError("disk gone")):
            rows = {l["lane"]: l for l in self.get("/api/round/boss")[1]["lanes"]}
        self.assertEqual((rows["rules"]["state"], rows["rules"]["accept"]["state"]), ("unknown", "unknown"))
        self.assertIn("disk gone", rows["rules"]["accept"]["reason"])

    def test_the_page_has_the_ledger_table(self):
        html = self.req("GET", "/rules", cookie=self.cookie)[2]
        self.assertIn(b'id="ledger"', html)
        self.assertIn(b"/api/round/ledger", self.req("GET", "/static/rules.js")[2])


if __name__ == "__main__":
    unittest.main()
