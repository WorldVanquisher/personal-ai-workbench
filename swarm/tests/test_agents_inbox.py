"""AGENTS proposal inbox (R7-INB-002..006, B4-PROPOSAL-INBOX.md): seal, applies, affected lanes, JEV (mock
endpoint only), approve / reject / modify / --from-vault. Temporary git repositories; no network, no agent."""
import http.server
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
import agents_inbox as ai  # noqa: E402
from helpers import GIT_ISOLATION  # noqa: E402
sys.path.insert(0, os.path.dirname(HERE))

ENV = dict(os.environ, **GIT_ISOLATION, GIT_AUTHOR_NAME="t", GIT_AUTHOR_EMAIL="t@example.invalid", GIT_COMMITTER_NAME="t",
           GIT_COMMITTER_EMAIL="t@example.invalid")
AGENTS = "# Rules\n\n## Safety\n- Agents never push.\n- Agents run no git commands.\n\n## Style\n- Short lines.\n"
PATCH = ("--- a/AGENTS.md\n+++ b/AGENTS.md\n@@ -3,4 +3,4 @@\n ## Safety\n - Agents never push.\n"
         "-- Agents run no git commands.\n+- Agents may run read-only git (status, diff, log, show).\n \n")


def rd(path):
    with open(path, encoding="utf-8") as f:
        return f.read()


def wr(path, text):
    with open(path, "w", encoding="utf-8") as f:
        f.write(text)


def git(cwd, *a):
    return subprocess.run(["git", "-C", cwd, *a], capture_output=True, text=True, env=ENV, check=True).stdout.strip()


def make_repo(tmp, files=None):
    r = os.path.join(tmp, "repo")
    os.makedirs(r)
    git(r, "init", "-q", "-b", "main")
    for n, t in (files or {"AGENTS.md": AGENTS, "src/x.py": "a\n"}).items():
        p = os.path.join(r, n)
        os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p, "w") as f:
            f.write(t)
    git(r, "add", "-A")
    git(r, "commit", "-qm", "init")
    return r, git(r, "rev-parse", "HEAD")


def write_proposal(round_dir, lane="rules", topic="readonly-git", pid="R7-RUL-P001", patch=PATCH, base=None, extra=""):
    d = os.path.join(round_dir, lane, "proposals")
    os.makedirs(d, exist_ok=True)
    md = os.path.join(d, "AGENTS-%s.md" % topic)
    with open(md, "w") as f:
        f.write("---\nformat: pai-agents-proposal/1\nid: %s\nstatus: draft\napproved: false\nround: R7-T\nlane: %s\n"
                "checkpoint: cp-A\nauthor: worker:%s\nlayer: L0\ntargets: AGENTS.md\n%spatch: AGENTS-%s.patch\n%s---\n\n"
                "## Why\nThe rule forbids read-only git.\n\n## Change\nAllow status/diff/log/show.\n\n"
                "## Affected lanes\nall\n\n## Conflicts\nreplaces the no-git rule\n\n## If rejected\nkeep BASE.manifest\n"
                % (pid, lane, lane, "base_sha: %s\n" % base if base else "", topic, extra))
    with open(os.path.join(d, "AGENTS-%s.patch" % topic), "w") as f:
        f.write(patch)
    return md


needs_git = unittest.skipUnless(shutil.which("git"), "git is not installed")


@needs_git
class Seal(unittest.TestCase):
    def setUp(self):
        self.t = tempfile.mkdtemp()
        self.addCleanup(subprocess.run, ["rm", "-rf", self.t])
        self.repo, self.base = make_repo(self.t)
        self.rd = os.path.join(self.t, "vault", "Agent Inbox", "R7-T")

    def test_seal_records_three_sha256_and_applies_at_base_and_head(self):
        md = write_proposal(self.rd, base=self.base)
        rec = ai.seal_proposal(md, self.repo)
        self.assertEqual(rec["state"], "sealed")
        p = ai.read_proposal(md)
        self.assertEqual(rec["body_sha256"], p["body_sha256"])
        self.assertEqual(rec["sealed_sha256"], ai.sealed_of(rec["body_sha256"], rec["patch_sha256"]))
        self.assertEqual((rec["applies"]["at_base"], rec["applies"]["at_head"]), (True, True))
        self.assertEqual(rec["applies"]["base_sha"], self.base)
        self.assertEqual(rec["targets"][0]["file"], "AGENTS.md")
        self.assertIsNotNone(rec["targets"][0]["sha256_at_base"])
        on_disk = json.loads(rd(md[:-3] + ".SEAL.json"))
        self.assertEqual(on_disk["sealed_sha256"], rec["sealed_sha256"])
        self.assertNotIn("state", on_disk)
        meta = ai._handoff()._front_matter(rd(md))
        self.assertEqual((meta["status"], meta["approval"], meta["sealed_sha256"]), ("sealed", "pending", rec["sealed_sha256"]))
        # the repository was not touched: no worktree, no index change, no new ref
        self.assertEqual(git(self.repo, "status", "--porcelain"), "")
        self.assertEqual(git(self.repo, "worktree", "list").count("\n"), 0)

    def test_seal_again_same_bytes_is_unchanged_other_bytes_refused(self):
        md = write_proposal(self.rd, base=self.base)
        first = ai.seal_proposal(md, self.repo)
        self.assertEqual(ai.seal_proposal(md, self.repo)["state"], "unchanged")
        with open(md, "a") as f:
            f.write("one more line\n")
        with self.assertRaisesRegex(ai.ProposalError, "new id"):
            ai.seal_proposal(md, self.repo)
        self.assertEqual(json.loads(rd(md[:-3] + ".SEAL.json"))["sealed_sha256"], first["sealed_sha256"])

    def test_head_is_the_lanes_own_head_not_the_main_clones(self):  # PFX-007 (P7)
        md = write_proposal(self.rd, base=self.base)
        git(self.repo, "branch", "worker/R7-T/rules", self.base)
        git(self.repo, "commit", "-qm", "pai init", "--allow-empty")  # the owner's local commit in the main clone
        wr(os.path.join(self.rd, "ROUND.json"), json.dumps({"format": "pai-round", "version": 1, "round": "R7-T",
                                                             "base_sha": self.base,
                                                             "lanes": [{"name": "rules", "branch": "worker/R7-T/rules"}]}))
        rec = ai.seal_proposal(md, self.repo)
        self.assertEqual(rec["applies"]["head_sha"], self.base)
        self.assertNotEqual(rec["applies"]["head_sha"], git(self.repo, "rev-parse", "HEAD"))

    def test_the_handoffs_head_is_used_when_no_round_names_the_branch(self):
        md = write_proposal(self.rd, base=self.base)
        git(self.repo, "commit", "-qm", "pai init", "--allow-empty")
        rec = ai.seal_lane(os.path.join(self.rd, "rules"), self.repo, "cp-A", head=self.base)
        self.assertEqual(rec[0]["state"], "sealed")
        self.assertEqual(json.loads(rd(md[:-3] + ".SEAL.json"))["applies"]["head_sha"], self.base)

    def test_applies_false_at_head_when_main_moved(self):
        md = write_proposal(self.rd, base=self.base)
        with open(os.path.join(self.repo, "AGENTS.md"), "w") as f:
            f.write(AGENTS.replace("- Agents run no git commands.\n", "- Agents run git only when asked.\n"))
        git(self.repo, "commit", "-qam", "moved")
        rec = ai.seal_proposal(md, self.repo)
        self.assertEqual((rec["applies"]["at_base"], rec["applies"]["at_head"]), (True, False))

    def test_patch_outside_l0_l1_refused_and_nothing_written(self):
        md = write_proposal(self.rd, patch="--- a/src/x.py\n+++ b/src/x.py\n@@ -1 +1 @@\n-a\n+b\n")
        with self.assertRaisesRegex(ai.ProposalError, "L0/L1 files only"):
            ai.seal_proposal(md, self.repo)
        self.assertFalse(os.path.exists(md[:-3] + ".SEAL.json"))
        self.assertIn("status: draft", rd(md))

    def test_contract_file_is_l1_and_split_dest_counts(self):
        p = "--- /dev/null\n+++ b/docs/contracts/extraction.md\n@@ -0,0 +1 @@\n+# Extraction\n"
        md = write_proposal(self.rd, patch=p)
        self.assertEqual(ai.seal_proposal(md, self.repo)["layer"], "L1")
        self.assertEqual(ai.layer_of("internal/RULES.md", {"dests": [{"file": "internal/RULES.md", "layer": "contract"}]}), "L1")
        self.assertIsNone(ai.layer_of("README.md"))
        self.assertIsNone(ai.layer_of("CLAUDE.local.md"))

    def test_duplicate_id_refused(self):
        write_proposal(self.rd, topic="one")
        md2 = write_proposal(self.rd, lane="inbox", topic="two")
        with self.assertRaisesRegex(ai.ProposalError, "own id"):
            ai.seal_proposal(md2)

    def test_binary_and_empty_patch_refused(self):
        md = write_proposal(self.rd, patch="nothing here\n")
        with self.assertRaisesRegex(ai.ProposalError, "changes no file"):
            ai.seal_proposal(md)
        md = write_proposal(self.rd, topic="bin", pid="R7-RUL-P002",
                            patch="diff --git a/AGENTS.md b/AGENTS.md\nGIT binary patch\nliteral 0\n")
        with self.assertRaisesRegex(ai.ProposalError, "binary"):
            ai.seal_proposal(md)

    def test_lint_warns_on_round_id_and_wrong_targets(self):
        p = PATCH.replace("read-only git (status, diff, log, show).", "read-only git (R7-20261123).")
        md = write_proposal(self.rd, patch=p, extra="")
        txt = rd(md).replace("targets: AGENTS.md", "targets: CLAUDE.md")
        wr(md, txt)
        msgs = " | ".join(w["message"] for w in ai.seal_proposal(md)["lint"])
        self.assertIn("round or item id", msgs)
        self.assertIn("targets says CLAUDE.md", msgs)


class AffectsLanes(unittest.TestCase):
    # The ROUND.json lane shape of R7-RUL-003 (rules/NOTES-FOR-inbox.md, final for Block A): def without name,
    # scope merged one level deep (write / append_only / read), def_sha256, l2 null until R7-RUL-010.
    ROUND = {"format": "pai-round", "version": 1, "round": "R7-T", "base_sha": None, "lanes": [
        {"name": "rules", "def": {"prefix": "R7-RUL", "items": "R7-RUL-001..R7-RUL-020", "agent": "claude", "contracts": [],
                                  "scope": {"write": ["swarm/lane_l2.py"], "append_only": ["release/allowlist.txt"],
                                            "read": ["internal/"]}},
         "def_sha256": "0" * 64, "l2": None},
        {"name": "inbox", "def": {"prefix": "R7-INB", "agent": "claude", "contracts": [],
                                  "scope": {"write": ["swarm/agents_inbox.py", "internal/extractor/"]}},
         "def_sha256": "1" * 64, "l2": None},
        {"name": "docs", "def": {"prefix": "R7-DOC", "agent": "codex", "contracts": ["docs/contracts/style.md"],
                                 "scope": {"write": ["docs/"]}}, "def_sha256": "2" * 64, "l2": None}]}
    SPLIT = {"format": "pai-agents-split", "dests": [
        {"file": "AGENTS.md", "layer": "constitution"},
        {"file": "docs/contracts/extraction.md", "layer": "contract",
         "paths": ["internal/extractor/**", "/speaking/*", "`SPEAKING_*`", "web extractor"],
         "triggers": "routes /speaking/*, env SPEAKING_*"},
        {"file": "docs/contracts/style.md", "layer": "contract", "paths": ["web/"]}],
        "segments": [{"id": "S1", "lines": [1, 4], "layer": "constitution", "dest": {"file": "AGENTS.md"}},
                     {"id": "S2", "lines": [5, 9], "layer": "contract", "dest": {"file": "docs/contracts/extraction.md"}}]}

    def files(self, patch):
        return ai.parse_patch(patch.encode())

    def test_l0_affects_every_lane(self):
        got = ai.affects_lanes(self.files(PATCH), self.ROUND, None)
        self.assertEqual([a["lane"] for a in got], ["rules", "inbox", "docs"])

    def test_contract_affects_lanes_by_scope_and_by_listing(self):
        p = "--- a/docs/contracts/extraction.md\n+++ b/docs/contracts/extraction.md\n@@ -1 +1 @@\n-v1\n+v2\n"
        self.assertEqual([a["lane"] for a in ai.affects_lanes(self.files(p), self.ROUND, self.SPLIT)], ["inbox"])
        p = "--- a/docs/contracts/style.md\n+++ b/docs/contracts/style.md\n@@ -1 +1 @@\n-a\n+b\n"
        got = ai.affects_lanes(self.files(p), self.ROUND, self.SPLIT)
        self.assertEqual([(a["lane"], a["why"].split()[0]) for a in got], [("docs", "lists")])

    def test_triggers_and_non_path_entries_are_never_matched(self):
        rnd = {"lanes": [{"name": "api", "def": {"scope": {"write": ["/speaking/handler.go", "speaking/"]}}}]}
        p = "--- a/docs/contracts/extraction.md\n+++ b/docs/contracts/extraction.md\n@@ -1 +1 @@\n-v1\n+v2\n"
        self.assertEqual(ai.affects_lanes(self.files(p), rnd, self.SPLIT), [])
        self.assertFalse(ai.is_path_glob("`SPEAKING_*`") or ai.is_path_glob("/speaking/*") or ai.is_path_glob("a b"))

    def test_lane_without_def_is_unknown_for_a_contract(self):
        rnd = {"lanes": [{"name": "old", "worktree": "/x"}]}
        p = "--- a/docs/contracts/style.md\n+++ b/docs/contracts/style.md\n@@ -1 +1 @@\n-a\n+b\n"
        got = ai.affects_lanes(self.files(p), rnd, self.SPLIT)
        self.assertEqual(got[0]["lane"], "old")
        self.assertTrue(got[0]["why"].startswith("unknown"))

    def test_no_round_no_lanes(self):
        self.assertEqual(ai.affects_lanes(self.files(PATCH), None, None), [])

    def test_seal_reads_round_json_of_the_round_folder(self):
        with tempfile.TemporaryDirectory() as t:
            rd = os.path.join(t, "R7-T")
            md = write_proposal(rd)
            with open(os.path.join(rd, "ROUND.json"), "w") as f:
                json.dump(self.ROUND, f)
            self.assertEqual(ai.seal_proposal(md)["affects_lanes"], ["rules", "inbox", "docs"])

    def test_paths_overlap(self):
        for a, b in (("internal/extractor/", "internal/extractor/**"), ("internal/extractor/a.go", "internal/"),
                     ("swarm/*.py", "swarm/x.py"), ("docs/", "docs/contracts/x.md")):
            self.assertTrue(ai.paths_overlap(a, b), (a, b))
        for a, b in (("swarm/x.py", "swarm/y.py"), ("web/", "webapp/x"), ("", "x")):
            self.assertFalse(ai.paths_overlap(a, b), (a, b))


class MockJev(http.server.BaseHTTPRequestHandler):
    """The mock endpoint (C3 A-15: unit tests never call the real JEV)."""
    seen = []

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        MockJev.seen.append(body)
        q = body["questions"]
        assert set(q) == {"clear", "conflict"} and all(v["type"] == "noul" for v in q.values())
        out = json.dumps({"model": "jev-latest", "usage": {"input_tokens": 321, "output_tokens": 2},
                          "answers": {"clear": {"type": "noul", "noul": 0.8},
                                      "conflict": {"type": "noul", "noul": 0.64}}}).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(out)))
        self.end_headers()
        self.wfile.write(out)

    def log_message(self, *a):
        pass


@needs_git
class Jev(unittest.TestCase):
    def test_scores_rank_only_and_usage_is_logged(self):
        srv = http.server.HTTPServer(("127.0.0.1", 0), MockJev)
        th = threading.Thread(target=srv.serve_forever, daemon=True)
        th.start()
        self.addCleanup(lambda: (srv.shutdown(), srv.server_close()))
        with tempfile.TemporaryDirectory() as t:
            repo, base = make_repo(t)
            md = write_proposal(os.path.join(t, "R7-T"), base=base)
            usage = os.path.join(t, "usage.jsonl")
            old = {k: os.environ.get(k) for k in ("TYPESAFE_API_KEY", "TYPESAFE_BASE_URL", "PAI_JEV_USAGE_LOG")}
            os.environ.update(TYPESAFE_API_KEY="test", TYPESAFE_BASE_URL="http://127.0.0.1:%d" % srv.server_address[1],
                              PAI_JEV_USAGE_LOG=usage)
            try:
                rec = ai.seal_proposal(md, repo, use_jev=True)
            finally:
                for k, v in old.items():
                    os.environ.pop(k, None) if v is None else os.environ.__setitem__(k, v)
            self.assertEqual(rec["jev"]["state"], "ok")
            self.assertEqual((rec["jev"]["ambiguity"], rec["jev"]["conflict"], rec["jev"]["lang"]), (0.2, 0.64, "en"))
            state = MockJev.seen[-1]["state"]
            # R7-INB-029: the whole rule text as it reads AFTER the change; the replaced rule is not in it
            rules, change = state.split("THE CHANGE.", 1)
            self.assertTrue(rules.startswith("RULES AFTER THE CHANGE"))
            self.assertIn("- Agents never push.", rules)
            self.assertIn("- Agents may run read-only git (status, diff, log, show).", rules)
            self.assertNotIn("Agents run no git commands", rules)
            # R7-INB-022: the deleted rule itself is still shown to JEV, marked as deleted
            self.assertIn('"- " were DELETED', change)
            self.assertIn("\n- - Agents run no git commands.\n", change)
            q = MockJev.seen[-1]["questions"]["conflict"]["instructions"]
            self.assertIn("contradict each other", q)
            self.assertNotIn("PROPOSED RULE CHANGE", q)
            line = json.loads(rd(usage).splitlines()[-1])
            self.assertEqual((line["kind"], line["input_tokens"]), ("agents-proposal", 321))

    def test_failure_does_not_block_the_seal(self):
        with tempfile.TemporaryDirectory() as t:
            md = write_proposal(os.path.join(t, "R7-T"))

            def boom(state, q):
                raise TimeoutError("slow")
            rec = ai.seal_proposal(md, use_jev=True, jev_ask=boom)
            self.assertEqual((rec["state"], rec["jev"]["state"]), ("sealed", "error"))

    def test_lang_is_separate(self):
        self.assertEqual(ai.lang_of("Agents 可以运行只读的 git 命令，例如状态和差异"), "zh")
        self.assertEqual(ai.lang_of("Agents may run read-only git"), "en")
        files = ai.parse_patch("--- a/AGENTS.md\n+++ b/AGENTS.md\n@@ -1 +1 @@\n-a\n+工作者可以运行只读命令\n".encode())
        got = ai.jev_scores("", files, ask=lambda s, q: {"clear": {"noul": 0.5}, "conflict": {"noul": 0.1}})
        self.assertEqual(got["lang"], "zh")


class JevAfterText(unittest.TestCase):
    def test_without_a_repository_the_old_text_minus_deleted_plus_added_stands_in(self):
        files = ai.parse_patch(b"--- a/AGENTS.md\n+++ b/AGENTS.md\n@@ -1,2 +1,2 @@\n- keep\n-- drop\n+- add\n".replace(b"- keep", b" - keep"))
        text = ai.jev_state_text("- keep\n- drop", files)
        rules = text.split("THE CHANGE.", 1)[0]
        self.assertIn("- keep", rules)
        self.assertIn("- add", rules)
        self.assertNotIn("- drop", rules)

    def test_two_contradicting_rules_are_what_is_asked(self):
        q = ai.JEV_QUESTIONS["conflict"]
        self.assertIn("RULES AFTER THE CHANGE", q)
        self.assertIn("contradict each other", q)


@needs_git
class Decide(unittest.TestCase):
    def setUp(self):
        self.t = tempfile.mkdtemp()
        self.addCleanup(subprocess.run, ["rm", "-rf", self.t])
        self.repo, self.base = make_repo(self.t)
        self.md = write_proposal(os.path.join(self.t, "R7-T"), base=self.base)
        self.sha = ai.seal_proposal(self.md, self.repo)["sealed_sha256"]

    def meta(self):
        return ai._handoff()._front_matter(rd(self.md))

    def test_approve_writes_decision_once_and_front_matter(self):
        r = ai.decide_proposal(self.md, "approve", self.sha[:16], by="owner")
        self.assertEqual(r["state"], "approved")
        dec = json.loads(rd(self.md[:-3] + ".DECISION.json"))
        self.assertEqual((dec["decision"], dec["sealed_sha256"], dec["via"]), ("approved", self.sha, "cli"))
        self.assertEqual((self.meta()["status"], self.meta()["approved"], self.meta()["approval"]),
                         ("approved", "true", "approved"))
        self.assertEqual(ai.decide_proposal(self.md, "approved", self.sha[:12])["state"], "unchanged")
        with self.assertRaisesRegex(ai.ProposalError, "recorded once"):
            ai.decide_proposal(self.md, "reject", self.sha[:12], reason="changed my mind")

    def test_wrong_or_short_sha_records_nothing(self):
        with self.assertRaisesRegex(ai.ProposalError, "did not review"):
            ai.decide_proposal(self.md, "approve", "0" * 16)
        with self.assertRaisesRegex(ai.ProposalError, "12 hex"):
            ai.decide_proposal(self.md, "approve", self.sha[:8])
        self.assertFalse(os.path.exists(self.md[:-3] + ".DECISION.json"))

    def test_changed_body_or_patch_is_stale(self):
        with open(self.md, "a") as f:
            f.write("sneaky\n")
        with self.assertRaisesRegex(ai.ProposalError, "stale"):
            ai.decide_proposal(self.md, "approve", self.sha)
        self.assertEqual(self.meta()["approval"], "stale")
        self.assertFalse(os.path.exists(self.md[:-3] + ".DECISION.json"))

    def test_changed_patch_is_stale(self):
        with open(self.md[:-3] + ".patch", "a") as f:
            f.write("+- one more\n")
        with self.assertRaisesRegex(ai.ProposalError, "the patch changed"):
            ai.decide_proposal(self.md, "approve", self.sha)

    def test_front_matter_edit_is_not_stale(self):
        txt = rd(self.md).replace("author: worker:rules", "author: worker:rules (edited in Obsidian)")
        wr(self.md, txt)
        self.assertEqual(ai.decide_proposal(self.md, "approve", self.sha)["state"], "approved")

    def test_reject_needs_reason(self):
        with self.assertRaisesRegex(ai.ProposalError, "--reason"):
            ai.decide_proposal(self.md, "reject", self.sha)
        r = ai.decide_proposal(self.md, "rejected", self.sha, reason="keep git owner-only")
        self.assertEqual((r["state"], self.meta()["approved"]), ("rejected", "false"))

    def test_unsealed_cannot_be_decided(self):
        md2 = write_proposal(os.path.join(self.t, "R7-T"), lane="inbox", topic="other", pid="R7-INB-P001")
        with self.assertRaisesRegex(ai.ProposalError, "not sealed yet"):
            ai.decide_proposal(md2, "approve", "a" * 12)

    def test_cli_approve_and_wrong_sha_exit_codes(self):
        cli = [sys.executable, "-B", os.path.join(os.path.dirname(HERE), "agents_inbox.py")]
        bad = subprocess.run(cli + ["approve", self.md, "--expect-sha", "f" * 12], capture_output=True, text=True)
        self.assertEqual(bad.returncode, 1)
        self.assertIn("did not review", bad.stderr)
        ok = subprocess.run(cli + ["approve", self.md, "--expect-sha", self.sha[:16]], capture_output=True, text=True)
        self.assertEqual(ok.returncode, 0, ok.stderr)
        self.assertIn("approved", ok.stdout)


@needs_git
class ModifyAndVault(unittest.TestCase):
    def setUp(self):
        self.t = tempfile.mkdtemp()
        self.addCleanup(subprocess.run, ["rm", "-rf", self.t])
        self.repo, self.base = make_repo(self.t)
        self.md = write_proposal(os.path.join(self.t, "R7-T"), base=self.base)
        self.sha = ai.seal_proposal(self.md, self.repo)["sealed_sha256"]

    def test_modify_keeps_original_sha_and_stores_owner_patch(self):
        edited = PATCH.replace("(status, diff, log, show)", "(status and diff only)")
        p = os.path.join(self.t, "edited.patch")
        wr(p, edited)
        r = ai.decide_proposal(self.md, "modify", self.sha[:12], patch=p)
        dec = r["decision"]
        self.assertEqual((dec["decision"], dec["original_sealed_sha256"]), ("modified", self.sha))
        self.assertEqual(dec["patch_sha256"], ai._sha(edited.encode()))
        self.assertEqual(rd(self.md[:-3] + ".owner.patch"), edited)
        self.assertEqual(rd(self.md[:-3] + ".patch"), PATCH)  # the worker's patch is never rewritten

    def test_modify_refuses_code_and_needs_patch(self):
        with self.assertRaisesRegex(ai.ProposalError, "--patch"):
            ai.decide_proposal(self.md, "modify", self.sha)
        with self.assertRaisesRegex(ai.ProposalError, "L0/L1"):
            ai.decide_proposal(self.md, "modify", self.sha, patch=b"--- a/src/x.py\n+++ b/src/x.py\n@@ -1 +1 @@\n-a\n+b\n")
        self.assertFalse(os.path.exists(self.md[:-3] + ".DECISION.json"))

    def test_from_vault(self):
        self.assertEqual(ai.approve_from_vault(self.md)["state"], "not-approved")
        txt = rd(self.md).replace("approved: false", "approved: true")
        wr(self.md, txt)
        r = ai.approve_from_vault(self.md)
        self.assertEqual((r["state"], r["decision"]["via"], r["decision"]["by"]), ("approved", "vault", "owner (vault)"))

    def test_from_vault_refuses_changed_body(self):
        txt = rd(self.md).replace("approved: false", "approved: true") + "changed in Obsidian\n"
        wr(self.md, txt)
        with self.assertRaisesRegex(ai.ProposalError, "stale"):
            ai.approve_from_vault(self.md)
        self.assertFalse(os.path.exists(self.md[:-3] + ".DECISION.json"))


@needs_git
class HandoffSealHook(unittest.TestCase):
    """R7-INB-007: `pai handoff seal` of a checkpoint also seals that lane's AGENTS proposals (pai/handoff.py, one
    call). A bad proposal is reported in the notes and does not refuse the checkpoint."""

    def setUp(self):
        root = os.path.dirname(os.path.dirname(HERE))
        for d in (root, os.path.join(root, "tests")):
            if d not in sys.path:
                sys.path.insert(0, d)
        from test_pai import Fixture, run_cli
        from test_handoff_v2 import BASE, HEAD, ITEMS, NEXT_PR
        self.t = tempfile.mkdtemp()
        self.addCleanup(subprocess.run, ["rm", "-rf", self.t])
        self.f = Fixture(self.t)
        self.p = self.f.project()
        self.run_cli = run_cli
        work = os.path.join(self.t, "work")
        os.makedirs(work)
        wr(os.path.join(work, "items.txt"), ITEMS)
        self.q = os.path.join(work, "queue")
        for args in (("queue", "init", self.q, "--from", os.path.join(work, "items.txt"), "--checkpoint", "PAI-R6-COR-002",
                      "--write"), ("queue", "mark", self.q, "PAI-R6-COR-001", "done", "--evidence", "tests/test_x.py")):
            rc, out, err = run_cli(*args)
            self.assertEqual(rc, 0, out + err)
        rc, out, err = run_cli("--config", str(self.f.cfg), "handoff", "new", "demo", "--task-id", "PAI-R6-COR-002",
                               "--round", "R7-T", "--lane", "rules", "--checkpoint", "cp-A", "--queue", self.q,
                               "--base-sha", BASE, "--head-sha", HEAD, "--summary", "Block A", "--implementation", "two items",
                               "--source", "implementation=real run", "--validation", "tests/ 141 OK",
                               "--commit", "none (owner-only)", "--merge", "not merged (owner-only)",
                               "--deployment", "none", "--blocker", "none", "--next", "PAI-R6-COR-003")
        self.assertEqual(rc, 0, out + err)
        self.src = os.path.join(work, "cp-A", "HANDOFF.md")
        os.makedirs(os.path.dirname(self.src))
        wr(self.src, rd(out.strip()))
        wr(os.path.join(work, "cp-A", "NEXT-PR.md"), NEXT_PR)
        self.round_dir = os.path.join(self.p.inbox, "R7-T")

    def test_handoff_seal_also_seals_agents_proposals(self):
        md = write_proposal(self.round_dir, lane="rules")
        bad = write_proposal(self.round_dir, lane="rules", topic="code", pid="R7-RUL-P002",
                             patch="--- a/src/x.py\n+++ b/src/x.py\n@@ -1 +1 @@\n-a\n+b\n")
        other = write_proposal(self.round_dir, lane="inbox", topic="mine", pid="R7-INB-P001")
        rc, out, err = self.run_cli("--config", str(self.f.cfg), "handoff", "seal", "demo", self.src, "--queue", self.q)
        self.assertEqual(rc, 0, out + err)
        self.assertTrue(os.path.isfile(md[:-3] + ".SEAL.json"))
        seal = json.loads(rd(md[:-3] + ".SEAL.json"))
        self.assertEqual((seal["checkpoint"], seal["lane"]), ("cp-A", "rules"))
        self.assertIn("AGENTS proposal AGENTS-readonly-git.md: sealed " + seal["sealed_sha256"], out)
        self.assertFalse(os.path.exists(bad[:-3] + ".SEAL.json"))
        self.assertIn("AGENTS proposal AGENTS-code.md: refused", out)
        self.assertFalse(os.path.exists(other[:-3] + ".SEAL.json"), "only the sealed checkpoint's lane")
        rc, out, err = self.run_cli("--config", str(self.f.cfg), "handoff", "seal", "demo", self.src, "--queue", self.q)
        self.assertIn("AGENTS proposal AGENTS-readonly-git.md: unchanged", out)

    def test_dry_run_seals_nothing(self):
        md = write_proposal(self.round_dir, lane="rules")
        rc, out, err = self.run_cli("--config", str(self.f.cfg), "handoff", "seal", "demo", self.src, "--queue", self.q,
                                    "--dry-run")
        self.assertEqual(rc, 0, out + err)
        self.assertFalse(os.path.exists(md[:-3] + ".SEAL.json"))


PATCH2 = ("--- a/AGENTS.md\n+++ b/AGENTS.md\n@@ -7,3 +7,4 @@\n \n ## Style\n - Short lines.\n"
          "+- Agents run every Python command with python3 -B.\n")
PATCH_CLASH = ("--- a/AGENTS.md\n+++ b/AGENTS.md\n@@ -4,2 +4,2 @@\n - Agents never push.\n"
               "-- Agents run no git commands.\n+- Agents run git only when the owner asks.\n")


class Round(unittest.TestCase):
    """A repository, a round folder with ROUND.json and helpers to seal and decide proposals."""

    def setUp(self):
        self.t = tempfile.mkdtemp()
        self.addCleanup(subprocess.run, ["rm", "-rf", self.t])
        self.repo, self.base = make_repo(self.t)
        self.rd = os.path.join(self.t, "vault", "Agent Inbox", "R7-T")
        os.makedirs(self.rd)
        wr(os.path.join(self.rd, "ROUND.json"), json.dumps({
            "format": "pai-round", "version": 1, "round": "R7-T", "project": "demo", "base_branch": "main",
            "base_sha": self.base, "lanes": [
                {"name": "rules", "def": {"scope": {"write": ["swarm/"]}}, "def_sha256": "0" * 64, "l2": None},
                {"name": "inbox", "def": {"scope": {"write": ["web/"]}}, "def_sha256": "1" * 64, "l2": None}]}))

    def sealed(self, lane="rules", topic="readonly-git", pid="R7-RUL-P001", patch=PATCH, jev=None):
        md = write_proposal(self.rd, lane=lane, topic=topic, pid=pid, patch=patch, base=self.base)
        ask = (lambda s, q: {"clear": {"noul": 0.9}, "conflict": {"noul": jev}}) if jev is not None else None
        rec = ai.seal_proposal(md, self.repo, use_jev=jev is not None, jev_ask=ask)
        return md, rec["sealed_sha256"]

    def approve(self, *specs):
        out = []
        for lane, topic, pid, patch in specs:
            md, sha = self.sealed(lane=lane, topic=topic, pid=pid, patch=patch)
            ai.decide_proposal(md, "approve", sha)
            out.append(md)
        return out


@needs_git
class InboxList(Round):
    def test_order_status_and_counts(self):
        a, sa = self.sealed(jev=0.2)
        b, sb = self.sealed(lane="inbox", topic="python", pid="R7-INB-P001", patch=PATCH2, jev=0.9)
        c, sc = self.sealed(lane="inbox", topic="clash", pid="R7-INB-P002", patch=PATCH_CLASH)
        write_proposal(self.rd, lane="inbox", topic="draft", pid="R7-INB-P003")
        ai.decide_proposal(c, "reject", sc, reason="no")
        doc = ai.inbox(self.rd)
        self.assertEqual([e["id"] for e in doc["proposals"]], ["R7-INB-P001", "R7-RUL-P001", "R7-INB-P002"])
        self.assertEqual([e["status"] for e in doc["proposals"]], ["sealed", "sealed", "rejected"])
        self.assertEqual(doc["counts"]["sealed"], 2)
        self.assertEqual(doc["counts"]["rejected"], 1)
        self.assertEqual(doc["unsealed"][0]["id"], "R7-INB-P003")
        e = doc["proposals"][1]
        self.assertIn("-- Agents run no git commands.", e["diff"])
        self.assertEqual(e["affects_lanes"], ["rules", "inbox"])
        self.assertEqual((e["applies"]["at_base"], e["applies"]["at_head"]), (True, True))
        self.assertIn("--expect-sha " + sa[:16], e["approve"])
        self.assertEqual(e["file"], os.path.join("rules", "proposals", "AGENTS-readonly-git.md"))

    def test_changed_after_seal_is_stale_and_inbox_writes_nothing(self):
        md, _ = self.sealed()
        with open(md, "a") as f:
            f.write("edited\n")
        before = rd(md)
        self.assertEqual(ai.inbox(self.rd)["proposals"][0]["status"], "stale")
        self.assertEqual(rd(md), before)

    def test_inbox_note_is_a_view(self):
        self.sealed(jev=0.4)
        path = ai.write_inbox_note(self.rd)
        text = rd(path)
        self.assertEqual(path, os.path.join(self.rd, "AGENTS-INBOX.md"))
        self.assertIn("| sealed | R7-RUL-P001 | rules | L0 | AGENTS.md | rules, inbox | 0.40 / 0.10（en）", text)
        self.assertIn("open: 1", text)
        self.assertIn("改这里不改任何东西", text)

    def test_cli_inbox_and_write_vault(self):
        self.sealed()
        cli = [sys.executable, "-B", os.path.join(os.path.dirname(HERE), "agents_inbox.py")]
        r = subprocess.run(cli + ["inbox", os.path.join(self.rd, "ROUND.json"), "--write-vault"], capture_output=True,
                           text=True)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("sealed    R7-RUL-P001", r.stdout)
        self.assertTrue(os.path.isfile(os.path.join(self.rd, "AGENTS-INBOX.md")))


@needs_git
class DecisionSheet(Round):
    def test_entries_parse_with_pai_decide_and_are_appended_once(self):
        import decide
        self.sealed()
        md2, s2 = self.sealed(lane="inbox", topic="python", pid="R7-INB-P001", patch=PATCH2)
        ai.decide_proposal(md2, "approve", s2)
        sheet = os.path.join(self.rd, "DECISIONS.md")
        wr(sheet, "# 决策单\n\n- [ ] **R7-D9 别的事**：x\n  - 选项：A；B\n")
        added, _ = ai.write_decisions(self.rd, write=True)
        self.assertEqual(added, ["R7-RUL-P001"])  # the approved one needs no decision any more
        items = {d["id"]: d for d in decide.parse(rd(sheet))}
        self.assertEqual(set(items), {"R7-D9", "R7-RUL-P001"})
        d = items["R7-RUL-P001"]
        self.assertFalse(d["answered"])
        self.assertEqual(d["title"], "readonly git")
        self.assertTrue(d["fields"]["default"].startswith("不改规则"))
        self.assertIn("A 批准", d["fields"]["options"])
        self.assertEqual(ai.write_decisions(self.rd, write=True)[0], [])
        open_ids = [x["id"] for x in decide.open_items(sheet)]
        self.assertEqual(open_ids, ["R7-D9", "R7-RUL-P001"])

    def test_answering_the_sheet_is_not_an_approval(self):
        import decide
        self.sealed()
        ai.write_decisions(self.rd, write=True)
        sheet = os.path.join(self.rd, "DECISIONS.md")
        d = [x for x in decide.parse(rd(sheet)) if x["id"] == "R7-RUL-P001"][0]
        decide.answer(sheet, d["id"], d["sha"][:12], "A 批准", write=True)
        self.assertEqual(ai.inbox(self.rd)["proposals"][0]["status"], "sealed")


@needs_git
class PrPlan(Round):

    def test_one_commit_per_approved_proposal_and_repo_untouched(self):
        self.approve(("rules", "readonly-git", "R7-RUL-P001", PATCH), ("inbox", "python", "R7-INB-P001", PATCH2))
        self.sealed(lane="inbox", topic="pending", pid="R7-INB-P009", patch=PATCH2.replace("python3 -B", "pytest"))
        refs = git(self.repo, "for-each-ref")
        plan = ai.prplan(self.rd, self.repo, write=True)
        # order: base_sha, then sealed_at, then id
        self.assertEqual(sorted(c["id"] for c in plan["commits"]), ["R7-INB-P001", "R7-RUL-P001"])
        self.assertEqual(plan["commits"], sorted(plan["commits"], key=lambda c: (
            json.loads(rd(os.path.join(self.rd, c["lane"], "proposals", os.path.basename(c["patch_file"])[:-6]
                                       + ".SEAL.json")))["sealed_at"], c["id"])))
        self.assertEqual(plan["conflicts"], [])
        self.assertEqual(plan["branch"], "rules/R7-T")
        self.assertEqual(plan["base_sha"], self.base)
        for c in plan["commits"]:
            self.assertEqual(c["git_add"], ["AGENTS.md"])
            self.assertTrue(c["message"].startswith("rules: "))
            self.assertIn("sealed_sha256 " + c["sealed_sha256"], c["message"])
            self.assertLessEqual(len(c["message"].split("\n")[0]), 72)
        self.assertEqual(plan["publish_check"], "ok")
        self.assertIn("pai worktree publish PLAN-R7-INB-P001.json --yes --draft", plan["steps"])
        self.assertEqual(git(self.repo, "for-each-ref"), refs)
        self.assertEqual(git(self.repo, "status", "--porcelain"), "")
        self.assertEqual(len(json.loads(rd(os.path.join(self.rd, "AGENTS-PR-PLAN.json")))["commits"]), 2)
        self.assertTrue(os.path.isfile(os.path.join(self.rd, "MSG-R7-RUL-P001.txt")))

    def test_same_lines_are_a_conflict_and_stay_out(self):
        self.approve(("rules", "readonly-git", "R7-RUL-P001", PATCH), ("inbox", "clash", "R7-INB-P002", PATCH_CLASH),
                     ("inbox", "python", "R7-INB-P001", PATCH2))
        plan = ai.prplan(self.rd, self.repo)
        self.assertEqual([c["id"] for c in plan["commits"]], ["R7-INB-P001"])
        self.assertEqual(sorted(plan["conflicts"][0]["ids"]), ["R7-INB-P002", "R7-RUL-P001"])
        self.assertEqual(plan["conflicts"][0]["file"], "AGENTS.md")

    def test_modified_uses_the_owner_patch_and_stale_is_refused(self):
        md, sha = self.sealed()
        edited = PATCH.replace("(status, diff, log, show)", "(status and diff only)").encode()
        ai.decide_proposal(md, "modify", sha, patch=edited)
        md2 = self.approve(("inbox", "python", "R7-INB-P001", PATCH2))[0]
        with open(md2, "a") as f:
            f.write("changed after approval\n")
        plan = ai.prplan(self.rd, self.repo)
        self.assertEqual([c["id"] for c in plan["commits"]], ["R7-RUL-P001"])
        self.assertTrue(plan["commits"][0]["patch_file"].endswith(".owner.patch"))
        self.assertIn("owner patch sha256", plan["commits"][0]["message"])
        self.assertEqual(plan["refused"][0]["id"], "R7-INB-P001")

    def test_does_not_apply_at_base_is_refused(self):
        self.approve(("rules", "readonly-git", "R7-RUL-P001", PATCH))
        wr(os.path.join(self.repo, "AGENTS.md"), "# Rules\n- different\n")
        git(self.repo, "commit", "-qam", "rewrite")
        plan = ai.prplan(self.rd, self.repo)
        self.assertEqual(plan["commits"], [])
        self.assertIn("does not apply", plan["refused"][0]["why"])


@needs_git
class RulesLog(Round):
    def merge(self, plan):
        """What the owner's publish + merge does, in the test repository."""
        for c in plan["commits"]:
            subprocess.run(["git", "-C", self.repo, "apply", c["patch_file"]], check=True, env=ENV)
            git(self.repo, "commit", "-qam", c["message"])
        return git(self.repo, "rev-parse", "HEAD")

    def test_decisions_merge_version_and_revert(self):
        self.approve(("rules", "readonly-git", "R7-RUL-P001", PATCH), ("inbox", "python", "R7-INB-P001", PATCH2))
        plan = ai.prplan(self.rd, self.repo, write=True)
        log = os.path.join(self.t, "vault", "Agent Inbox", "_agents", "demo", "RULES-LOG.jsonl")
        self.assertEqual([r["event"] for r in ai.read_log(log)], ["decision", "decision"])
        with self.assertRaisesRegex(ai.ProposalError, "contains none"):
            ai.log_merged(self.rd, self.repo, "HEAD")
        sha = self.merge(plan)
        rec = ai.log_merged(self.rd, self.repo, sha)
        self.assertEqual((rec["version"], sorted(rec["proposals"]), rec["merge_sha"]), (1, ["R7-INB-P001", "R7-RUL-P001"], sha))
        self.assertEqual(rec["l0_sha256_after"]["AGENTS.md"], ai._sha(rd(os.path.join(self.repo, "AGENTS.md")).encode()))
        self.assertEqual({e["status"] for e in ai.inbox(self.rd)["proposals"]}, {"merged"})
        with self.assertRaisesRegex(ai.ProposalError, "logged already"):
            ai.log_merged(self.rd, self.repo, sha)
        r = ai.revert(self.rd, 1, self.repo)
        self.assertEqual(r["id"], "R7-OWN-P001")
        self.assertEqual((r["sealed"]["applies"]["at_head"], r["sealed"]["layer"]), (True, "L0"))
        self.assertEqual(r["sealed"]["affects_lanes"], ["rules", "inbox"])
        back = ai.parse_patch(rd(r["file"][:-3] + ".patch").encode())
        self.assertIn("- Agents run no git commands.", back[-1]["added"] + back[0]["added"])
        self.assertEqual(ai.read_log(log)[-1]["event"], "revert-proposed")
        self.assertEqual(git(self.repo, "rev-parse", "HEAD"), sha, "revert changes nothing in the repository")
        with self.assertRaisesRegex(ai.ProposalError, "no merged version 7"):
            ai.revert(self.rd, 7)

    def test_invert_patch_roundtrip(self):
        self.assertEqual(ai.invert_patch(ai.invert_patch(PATCH.encode())).decode().rstrip("\n"), PATCH.rstrip("\n"))


if __name__ == "__main__":
    unittest.main()
