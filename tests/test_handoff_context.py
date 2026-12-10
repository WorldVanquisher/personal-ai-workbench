"""PAI-004: all Inbox and project data is temporary and synthetic."""

import os
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest import mock

from test_pai import Fixture, run_cli, symlink_or_skip
from pai import context, handoff


class DiscoveryTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.f = Fixture(self.tmp.name)
        self.p = self.f.project()
        self.inbox = Path(self.p.inbox)
        self.now = datetime(2031, 1, 1, tzinfo=timezone.utc)

    def create(self, task="T-1", **kw):
        return Path(handoff.create(self.p, task, now=self.now, **kw))

    def test_creation_listing_context_end_to_end(self):
        args = ("--config", str(self.f.cfg))
        rc, path, err = run_cli(*args, "handoff", "new", "demo", "--task-id", "NEW-1",
                                "--summary", "SYNTHETIC NEW CLAIM", "--implementation", "done",
                                "--validation", "failed", "--proposal", "Lift the deployment freeze")
        self.assertEqual((rc, err), (0, ""))
        rc, listing, _ = run_cli(*args, "handoff", "list", "demo")
        # The fixture keeps its memory package inside the Inbox: a folder without HANDOFF.md is
        # skipped with one line and a layout warning, not a discovery problem (R6-COR-016).
        self.assertEqual(rc, 0, listing)
        self.assertIn("Skipped 1 folder(s) without HANDOFF.md (not handoffs, e.g. a memory package): 'MEM-1/'", listing)
        self.assertIn("WARNING: the memory package (Inbox/MEM-1) is inside the inbox (Inbox)", listing)
        self.assertIn(Path(path.strip()).parent.name, listing)
        self.assertIn("approved=false", listing)
        rc, out, err = run_cli(*args, "context", "demo", "--task", "release", "--handoffs", "1")
        self.assertEqual((rc, err), (0, ""))
        self.assertIn("SYNTHETIC NEW CLAIM", out)
        self.assertIn("[HUMAN] Public deployment is frozen.", out)
        self.assertIn("| Implementation | done |", out)
        self.assertIn("| Validation | failed |", out)
        for field in ("Commit", "Merge", "Deployment"):
            self.assertIn(f"| {field} | UNKNOWN", out)
        self.assertIn("## Knowledge-update proposals (UNAPPROVED)", out)
        self.assertIn("Newer reports do not supersede human decisions", out)
        self.assertLessEqual(len(out), self.p.budget_chars)

    def test_decisions_and_owner_decisions_are_recorded_and_privacy_filtered(self):
        """R4-PAI-019/020: decisions within the worker's authority (what, why, how to reverse) and decisions left
        for the owner (options, trade-offs, recommendation; not acted on) have their own sections."""
        args = ("--config", str(self.f.cfg))
        rc, path, err = run_cli(*args, "handoff", "new", "demo", "--task-id", "R4-PAI-019",
                                "--evidence", "test_wtpr 15 OK",
                                "--decision", "Quoted every value in the refresh commands: a branch name could run code; "
                                              "reverse: drop the quoting",
                                "--needs-owner", "Make --expect-plan required: safer but breaks scripts; recommend "
                                                 "optional now, required in 1.0",
                                "--needs-owner", "Token ghp_" + "Ab12Cd34" * 5 + " was in the log")
        self.assertEqual(rc, 0, err)
        text = Path(path.strip()).read_text(encoding="utf-8")
        # pai-handoff/2 section names (R6-COR-020), the same as pai/prompts/checkpoint.md
        self.assertIn("## Decisions within authority\n\nWhat was chosen, why, and how to reverse it.\n\n"
                      "- Quoted every value in the refresh commands", text)
        self.assertIn("## Decisions for the owner\n\nAbove the worker's authority", text)
        self.assertIn("- Make --expect-plan required: safer but breaks scripts", text)
        self.assertNotIn("Ab12Cd34Ab12", text, "the privacy filter covers the new fields")
        self.assertIn("removed  needs-owner 2: GitHub token", err)
        rc, out, _ = run_cli(*args, "context", "demo", "--task", "release", "--handoffs", "1")
        self.assertIn("## Decisions for the owner", out)
        plain = self.create("T-2")
        body = plain.read_text(encoding="utf-8")
        self.assertIn("## Decisions within authority", body)
        self.assertEqual(body.count("- None recorded."), 2, "empty sections say so")

    def test_isolation_metadata_and_shallow_reads(self):
        good = self.create(summary="MATCHED")
        other = self.create("OTHER", summary="UNRELATED BODY")
        other.write_text(other.read_text(encoding="utf-8").replace("project: demo", "project: unrelated"), encoding="utf-8")
        # The directory name says nothing about project identity.
        renamed = self.inbox / "unrelated-looking"
        good.parent.rename(renamed)
        nested = self.inbox / "container" / "nested"
        nested.mkdir(parents=True)
        (nested / "HANDOFF.md").write_text((renamed / "HANDOFF.md").read_text(encoding="utf-8").replace("MATCHED", "NESTED BODY"), encoding="utf-8")
        (renamed / "extra.md").write_text("EXTRA PRIVATE BODY", encoding="utf-8")
        reports, _ = handoff.discover(self.p)
        self.assertEqual([r["label"] for r in reports], ["unrelated-looking/HANDOFF.md"])
        out = context.build(self.p, "release", handoffs=20)
        self.assertIn("MATCHED", out)
        for text in ("UNRELATED BODY", "NESTED BODY", "EXTRA PRIVATE BODY"):
            self.assertNotIn(text, out)

    def test_order_timestamp_then_path(self):
        a = self.create("A")
        b = self.create("B")
        c = self.create("C")
        a.write_text(a.read_text(encoding="utf-8").replace("2031-01-01T00:00:00Z", "2032-01-01T00:00:00Z"), encoding="utf-8")
        os.utime(c, (1, 1))
        expected = [p.relative_to(self.inbox).as_posix() for p in (a, b, c)]
        for _ in range(3):
            self.assertEqual([r["label"] for r in handoff.discover(self.p)[0]], expected)
        out = context.build(self.p, "release", handoffs=1)
        self.assertIn("2 by requested count", out)

    def test_crlf_report_is_recognized(self):
        report = self.create(summary="CRLF REPORT")
        report.write_bytes(report.read_bytes().replace(b"\n", b"\r\n"))
        reports, _ = handoff.discover(self.p)
        self.assertEqual([r["meta"]["task"] for r in reports], ["T-1"])
        self.assertNotIn("\r", reports[0]["text"])

    def test_malformed_metadata_missing_and_encoding(self):
        original = self.create().read_text(encoding="utf-8")
        mutations = [original.replace("project: demo\n", ""),
                     original.replace("project: demo", "project: demo\nproject: unrelated"),
                     original.replace("created: 2031", "created: 203X"),
                     original.replace("2031-01-01T", "2031-02-30T"),
                     original.replace("approved: false", "approved: maybe"),
                     original.replace("status: draft", "status: fabricated"),
                     original.replace("task: T-1", "task: ../escape"), "no metadata"]
        for i, text in enumerate(mutations):
            directory = self.inbox / f"bad-{i}"
            directory.mkdir()
            (directory / "HANDOFF.md").write_text(text, encoding="utf-8")
        missing = self.inbox / "missing"
        missing.mkdir()
        invalid = self.inbox / "invalid-encoding"
        invalid.mkdir()
        (invalid / "HANDOFF.md").write_bytes(b"\xff")
        reports, issues = handoff.discover(self.p)
        self.assertEqual(len(reports), 1)
        self.assertEqual(len(issues), len(mutations) + 1)  # + invalid UTF-8; folders without HANDOFF.md are skipped
        self.assertFalse(any("missing/HANDOFF.md" in x for x in issues))
        self.assertEqual(handoff.discover_all(self.p)[2], ["MEM-1", "missing"])
        out, problem = handoff.listing(self.p)
        self.assertTrue(problem)
        self.assertIn("MALFORMED", out)
        ctx = context.build(self.p, "release", handoffs=1)
        self.assertIn("additional discovery problems", ctx)

    def test_symlinks_and_nonregular_files(self):
        original = self.create()
        outside = Path(self.tmp.name) / "outside"
        outside.mkdir()
        (outside / "HANDOFF.md").write_text(original.read_text(encoding="utf-8").replace("UNKNOWN", "OUTSIDE BODY"), encoding="utf-8")
        symlink_or_skip(self, outside, self.inbox / "escape-dir", directory=True)
        directory = self.inbox / "escape-file"
        directory.mkdir()
        symlink_or_skip(self, outside / "HANDOFF.md", directory / "HANDOFF.md")
        labels = ["escape-dir", "escape-file"]
        if hasattr(os, "mkfifo"):  # no FIFOs on Windows
            fifo = self.inbox / "fifo"
            fifo.mkdir()
            os.mkfifo(fifo / "HANDOFF.md")
            labels.append("fifo")
        reports, issues = handoff.discover(self.p)
        self.assertEqual(len(reports), 1)
        for label in labels:
            self.assertTrue(any(label in issue for issue in issues))
        self.assertNotIn("OUTSIDE BODY", context.build(self.p, "release", handoffs=20))
        original_inbox = self.inbox.with_name("saved-inbox")
        self.inbox.rename(original_inbox)
        symlink_or_skip(self, outside, self.inbox, directory=True)
        self.assertEqual(handoff.discover(self.p)[0], [])
        self.assertIn("UNAVAILABLE Inbox", handoff.discover(self.p)[1][0])

    def test_limits_and_unavailable_inbox(self):
        report = self.create()
        report.write_bytes(b"x" * (handoff.MAX_FILE_BYTES + 1))
        self.assertIn("byte limit", " ".join(handoff.discover(self.p)[1]))
        with mock.patch.object(handoff, "MAX_ENTRIES", 1):
            reports, issues = handoff.discover(self.p)
        self.assertEqual(reports, [])
        self.assertIn("no partial ordering", issues[0])
        self.p.inbox = str(self.inbox / "absent")
        self.assertIn("UNAVAILABLE Inbox", handoff.discover(self.p)[1][0])
        for count in (-1, 21, 1000000):
            with self.assertRaises(handoff.HandoffError):
                context.build(self.p, "release", handoffs=count)

    def test_budget_and_conflicting_claims(self):
        self.create("A", summary="Deployment is ready", states={"deployment": "ready"})
        self.create("B", summary="Deployment failed", states={"deployment": "failed"})
        out = context.build(self.p, "deployment", 16000, handoffs=2)
        self.assertIn("Deployment is ready", out)
        self.assertIn("Deployment failed", out)
        self.assertIn("Conflicting claims remain unresolved", out)
        huge = self.create("C", summary="BIG REPORT")
        huge.write_text(huge.read_text(encoding="utf-8") + "\n" + "synthetic body " * 2000, encoding="utf-8")
        for budget in (4000, 8000, 16000):
            out = context.build(self.p, "release", budget, handoffs=3)
            self.assertLessEqual(len(out), budget)
            self.assertNotIn("OUTPUT CUT", out)
            self.assertIn("[HUMAN] Public deployment is frozen.", out)
            self.assertIn("OMITTED", out)
            self.assertNotIn("BIG REPORT", out)
        with self.assertRaisesRegex(handoff.HandoffError, "raise --budget"):
            context.build(self.p, "release", 2000, handoffs=20)

    def test_approval_metadata_and_exclusions(self):
        report = self.create(summary="REPORTED APPROVAL")
        report.write_text(report.read_text(encoding="utf-8").replace("status: draft", "status: approved")
                          .replace("approved: false", "approved: true"), encoding="utf-8")
        excluded = self.create("SKIP", summary="EXCLUDED BODY")
        self.p.exclude = [excluded.parent.name]
        listing, problems = handoff.listing(self.p)
        self.assertTrue(problems)
        self.assertIn("status=approved; approved=true", listing)
        out = context.build(self.p, "release", handoffs=20)
        self.assertIn("status=approved; approved=true", out)
        self.assertIn("approved: true", out)
        self.assertIn("Reports are claims", out)
        self.assertNotIn("EXCLUDED BODY", out)

    def test_required_constraints_precede_discovery_bookkeeping_and_proposals(self):
        issues = [f"UNAVAILABLE/MALFORMED {'x' * 100}-{i}/HANDOFF.md: synthetic problem" for i in range(30)]
        for extra in (0, 1100):
            # Exercise both detailed and compact bookkeeping with a longer header.
            self.p.name = "Demo" + "x" * extra
            with self.subTest(header_chars=extra), mock.patch.object(handoff, "discover", return_value=([], issues)):
                out = context.build(self.p, "deployment freeze", 4000, handoffs=3)
            self.assertIn("[HUMAN] Public deployment is frozen.", out)
            self.assertIn("[HUMAN] Keep DNS at Example Registrar.", out)
            self.assertLessEqual(len(out), 4000)
            self.assertLess(out.index("## Required:"), out.index("## Handoff discovery"))
            self.assertIn("handoff list demo", out)
            self.assertEqual("full diagnostics" in out, bool(extra))

    def test_mandatory_content_cannot_be_replaced_by_optional_content(self):
        (self.f.mem / "mandatory.md").write_text(
            "# Rules\n\n## Human decisions\n\n" + "[HUMAN] Preserve this constraint. " * 200,
            encoding="utf-8")
        for count in (0, 3):
            with self.subTest(handoffs=count), self.assertRaisesRegex(handoff.HandoffError, "required.*raise --budget"):
                context.build(self.f.project(), "deployment freeze", 4000, handoffs=count)
        rc, out, err = run_cli("--config", str(self.f.cfg), "context", "demo", "--task", "release",
                               "--budget", "4000", "--handoffs", "3")
        self.assertEqual((rc, out), (2, ""))
        self.assertIn("raise --budget", err)

    def test_file_replaced_by_symlink_at_open_is_refused(self):
        report = self.create(summary="INSIDE")
        outside = Path(self.tmp.name) / "outside.md"
        outside.write_text(report.read_text(encoding="utf-8").replace("INSIDE", "ESCAPED"), encoding="utf-8")
        real_open = os.open
        replaced = False

        def raced_open(path, flags, *args, **kwargs):
            nonlocal replaced
            if os.path.basename(path) == "HANDOFF.md" and not replaced:  # relative (by fd) or full (by path)
                report.unlink()
                symlink_or_skip(self, outside, report)
                replaced = True
            return real_open(path, flags, *args, **kwargs)

        # The registered memory folder sorts after this task folder.
        with mock.patch("pai.handoff.os.open", side_effect=raced_open):
            reports, issues = handoff.discover(self.p)
        self.assertTrue(replaced)
        self.assertEqual(reports, [])
        self.assertTrue(issues)
        self.assertNotIn("ESCAPED", str((reports, issues)))

    def test_required_constraints_take_budget_before_reports(self):
        (self.f.mem / "more.md").write_text(
            "# More\n\n## Human decisions\n\n" + "[HUMAN] Preserve this constraint. " * 30, encoding="utf-8")
        self.create(summary="HANDOFF SHOULD WAIT")
        out = context.build(self.f.project(), "release", 6000, handoffs=1)
        self.assertIn("Preserve this constraint", out)
        self.assertIn("[HUMAN] Public deployment is frozen.", out)
        self.assertNotIn("HANDOFF SHOULD WAIT", out)
        self.assertIn("OMITTED 1 for context budget", out)

    def test_layout_warnings(self):
        """R6-COR-016: pai init, pai doctor and handoff list warn when the memory package is inside the
        Inbox (this fixture), and say nothing when they sit side by side."""
        self.assertEqual(len(handoff.layout_warnings(self.p)), 1)
        apart = mock.Mock(memory=os.path.join(self.p.vault, "Memory"), inbox=self.p.inbox, memory_rel="Memory",
                          inbox_rel="Inbox")
        self.assertEqual(handoff.layout_warnings(apart), [])
        inbox_in_memory = mock.Mock(memory=os.path.join(self.p.vault, "Mem"), inbox=os.path.join(self.p.vault, "Mem", "In"),
                                    memory_rel="Mem", inbox_rel="Mem/In")
        self.assertIn("inside the memory package", handoff.layout_warnings(inbox_in_memory)[0])
        rc, out, _ = run_cli("--config", str(self.f.cfg), "doctor", "demo")
        self.assertIn("is inside the inbox", out)

    def test_default_does_not_discover(self):
        # The header carries the build time to the second; pin it so the two builds compare equal
        # even when they straddle a second (they did once on a slow macOS runner).
        pinned = mock.patch.object(context, "_now", return_value="2031-01-01T00:00:00Z")
        with pinned, mock.patch.object(handoff, "discover", side_effect=AssertionError("must not scan")):
            first = context.build(self.p, "release")
            second = context.build(self.p, "release", handoffs=0)
        self.assertEqual(first, second)
        self.assertNotIn("Handoff discovery", first)


class PathDiscoveryTests(DiscoveryTests):
    """The same PAI-004 behaviour through the path-based backend that Windows uses."""

    def setUp(self):
        super().setUp()
        patcher = mock.patch.object(handoff, "DIR_FD", False)
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_backend_selected(self):
        with mock.patch.object(handoff, "_discover_by_fd", side_effect=AssertionError("descriptor backend used")):
            self.create(summary="PATH BACKEND")
            reports, _ = handoff.discover(self.p)
        self.assertEqual(len(reports), 1)

    def test_missing_file_identity_is_refused(self):
        self.create(summary="NO IDENTITY")
        real_fstat = os.fstat

        def no_ino(fd):
            st = real_fstat(fd)
            return os.stat_result((st.st_mode, 0) + tuple(st)[2:])

        with mock.patch("pai.handoff.os.fstat", side_effect=no_ino):
            reports, issues = handoff.discover(self.p)
        self.assertEqual(reports, [])
        self.assertTrue(any("file identity unavailable" in x for x in issues), issues)


class PrivacyFindings(unittest.TestCase):
    """pai.privacy.findings (used by swarm/wtpr.py to refuse a PR body) reports every match of every rule by line,
    rule order within a line (a session id inside a session link is reported by both rules, while scrub()
    removes it once), leaves ordinary prose and public URLs alone, and scrub() leaves nothing it would find.
    All values are synthetic."""

    def test_findings_match_scrub_line_by_line(self):
        from pai import privacy
        session = "session_01" + "Ab" * 10
        token = "ghp_" + "x1" * 18
        text = "\n".join([
            "Plain prose about git, Alice and https://example.com/docs.",
            "see https://claude.ai/code/" + session + " then " + session,
            "",
            "export password=hunter22 and " + token,
        ])
        got = privacy.findings(text)
        self.assertEqual([(n, kind) for n, kind, _ in got], [
            (2, "Claude session link"), (2, "Claude session id"), (2, "Claude session id"),
            (4, "GitHub token"), (4, "secret assignment")])
        self.assertEqual(got[0][2], "https://claude.ai/code/" + session)
        self.assertEqual(got[3][2], token)
        clean, removals = privacy.scrub(text)
        self.assertEqual(sorted({r["line"] for r in removals}), [2, 4])
        self.assertEqual(privacy.findings(clean), [], "nothing findable is left after scrub")
        self.assertNotIn(token, repr(removals), "a removal shows a masked sample, never the secret")
        self.assertEqual(privacy.findings(None), [])
        self.assertEqual(privacy.findings(text, rules=privacy.CREDENTIALS)[0][:2], (4, "GitHub token"),
                         "a caller can narrow the rules")


if __name__ == "__main__":
    unittest.main()
