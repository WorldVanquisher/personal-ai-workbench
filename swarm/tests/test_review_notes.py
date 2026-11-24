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
from test_rules_web import Base, sealed_handoff, rd, wr  # noqa: E402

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

    def test_the_page_carries_the_boss_table_and_the_note_form(self):
        st, _, html = self.req("GET", "/rules", cookie=self.cookie)
        self.assertIn(b'id="boss"', html)
        st, _, js = self.req("GET", "/static/rules.js")
        self.assertIn(b"/api/round/note", js)
        self.assertIn(b"/api/round/boss", js)


if __name__ == "__main__":
    unittest.main()
