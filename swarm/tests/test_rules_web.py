"""The rules page routes on `pai worktree web` (R7-INB-001, 010, 012): an in-process server on a random
127.0.0.1 port, a disposable repository with one linked worktree, a fake round in a temporary vault.
Every route needs the session cookie; every POST also needs the CSRF header (server.py)."""
import http.client
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import unittest
import urllib.parse

HERE = os.path.dirname(os.path.abspath(__file__))
SWARM = os.path.dirname(HERE)
for d in (SWARM, os.path.join(SWARM, "mdserver"), HERE):
    if d not in sys.path:
        sys.path.insert(0, d)
import helpers  # noqa: E402
import server  # noqa: E402
import wtweb  # noqa: E402
from test_agents_inbox import AGENTS, make_repo, write_proposal, git, rd, wr  # noqa: E402,F401

needs_git = unittest.skipUnless(shutil.which("git"), "git is not installed")


@needs_git  # every class below builds a repository with a local origin in setUp
class Base(unittest.TestCase):
    def setUp(self):
        self.t = os.path.realpath(tempfile.mkdtemp(prefix="pai-rules-web-"))
        self.addCleanup(shutil.rmtree, self.t, True)
        self.repo, self.base = make_repo(self.t)
        origin = os.path.join(self.t, "origin.git")
        subprocess.run(["git", "init", "-q", "--bare", "-b", "main", origin], check=True, capture_output=True)
        helpers.quiet_bare(origin)
        git(self.repo, "remote", "add", "origin", origin)
        git(self.repo, "push", "-q", "origin", "main")
        git(self.repo, "fetch", "-q", "origin")
        self.wt = os.path.join(self.t, "wt-rules")
        git(self.repo, "worktree", "add", "-q", "-b", "worker/R7-T/rules", self.wt)
        self.vault = os.path.join(self.t, "vault")
        os.makedirs(os.path.join(self.vault, ".obsidian"))
        self.rd = os.path.join(self.vault, "Agent Inbox", "R7-T")
        os.makedirs(self.rd)
        self.round = {"format": "pai-round", "version": 1, "round": "R7-T", "project": "demo", "vault": self.vault,
                      "state_dir": self.rd, "base_sha": self.base, "status": "open", "lanes": [
                          {"name": "rules", "worktree": self.wt, "branch": "worker/R7-T/rules",
                           "handoff_dir": os.path.join(self.rd, "rules"),
                           "def": {"agent": "claude", "scope": {"write": ["swarm/lane_l2.py"]}}},
                          {"name": "inbox", "worktree": os.path.join(self.t, "wt-inbox"), "branch": "worker/R7-T/inbox",
                           "handoff_dir": os.path.join(self.rd, "inbox"),
                           "def": {"agent": "claude", "scope": {"write": ["swarm/agents_inbox.py"]}}}]}
        wr(os.path.join(self.rd, "ROUND.json"), json.dumps(self.round))
        old = os.environ.get("PAI_ROUND")
        os.environ["PAI_ROUND"] = os.path.join(self.rd, "ROUND.json")
        self.addCleanup(lambda: os.environ.pop("PAI_ROUND") if old is None else os.environ.__setitem__("PAI_ROUND", old))
        self.web = wtweb.WorktreeWeb(self.repo)
        self.httpd = server.serve({"roots": [], "port": 0, "one_time_token": True}, "tok-123", ready=self.web.install)
        self.port = self.httpd.server_address[1]
        th = threading.Thread(target=self.httpd.serve_forever, daemon=True)
        th.start()
        self.addCleanup(lambda: (self.httpd.shutdown(), self.httpd.server_close()))
        st, hdrs, _ = self.req("GET", "/open?t=tok-123")
        self.assertEqual(st, 303)
        self.cookie = hdrs["Set-Cookie"].split(";")[0]
        self.csrf = self.req("GET", "/api/session", cookie=self.cookie)[2]["csrf"]

    def req(self, method, path, body=None, cookie=None, csrf=None, host=None):
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=30)
        h = {"Host": host or "127.0.0.1:%d" % self.port}
        if cookie:
            h["Cookie"] = cookie
        if csrf:
            h["X-PAI-CSRF"] = csrf
        if body is not None:
            body = json.dumps(body)
            h["Content-Type"] = "application/json"
        c.request(method, path, body=body, headers=h)
        r = c.getresponse()
        data = r.read()
        c.close()
        try:
            data = json.loads(data)
        except ValueError:
            pass
        return r.status, dict(r.getheaders()), data

    def get(self, path):
        st, _, d = self.req("GET", path, cookie=self.cookie)
        return st, d

    def post(self, path, body, csrf=True):
        st, _, d = self.req("POST", path, body, cookie=self.cookie, csrf=self.csrf if csrf else None)
        return st, d


class RulesRoutes(Base):
    def test_wtweb_rules_route_requires_session(self):
        q = "/api/rules/effective?wt=" + urllib.parse.quote(self.wt)
        st, _, d = self.req("GET", q)  # no cookie
        self.assertEqual(st, 401)
        st, _, d = self.req("GET", q, cookie="pai_md=forged")
        self.assertEqual(st, 401)
        st, _, d = self.req("GET", q, cookie=self.cookie, host="evil.example:80")
        self.assertEqual(st, 403)
        st, d = self.get(q)
        self.assertEqual(st, 200, d)
        self.assertEqual((d["format"], d["agent"], d["round"], d["lane"]), ("pai-rules-view", "claude", "R7-T", "rules"))
        self.assertEqual(d["proposals"]["href"], "/api/rules/inbox?round=R7-T")

    def test_effective_refuses_a_path_that_is_not_a_listed_worktree(self):
        st, d = self.get("/api/rules/effective?wt=" + urllib.parse.quote(self.t))
        self.assertEqual(st, 403)
        st, d = self.get("/api/rules/effective?wt=%s&agent=gpt" % urllib.parse.quote(self.wt))
        self.assertEqual(st, 400)

    def test_inbox_route_lists_the_rounds_proposals(self):
        write_proposal(self.rd, base=self.base)
        st, d = self.get("/api/rules/inbox")
        self.assertEqual(st, 200, d)
        self.assertEqual((d["format"], d["round"]), ("pai-agents-inbox", "R7-T"))
        self.assertEqual(len(d["unsealed"]) + len(d["proposals"]), 1)
        self.assertEqual(self.get("/api/rules/inbox?round=..%2Fetc")[0], 400)
        self.assertEqual(self.get("/api/rules/inbox?round=R7-NONE")[0], 404)

    def test_rules_page_and_static_need_no_new_write_route(self):
        st, _, body = self.req("GET", "/rules", cookie=self.cookie)
        self.assertEqual(st, 200)
        self.assertIn(b"/static/rules.js", body)
        st, hdrs, _ = self.req("GET", "/static/rules.js")
        self.assertEqual((st, hdrs["Content-Type"].split(";")[0]), (200, "text/javascript"))
        st, _, body = self.req("GET", "/rules")  # not signed in: the login page
        self.assertIn(b"token", body.lower() if isinstance(body, bytes) else json.dumps(body).encode())


PAI = os.path.join(os.path.dirname(SWARM), "bin", "pai.py")


def sealed_handoff(rd_, lane, cp, project="demo", body="## Summary\nx\n"):
    """A sealed pai-handoff/2 checkpoint folder as `pai handoff seal` leaves it (front matter + SEAL.json)."""
    import hashlib
    d = os.path.join(rd_, lane, cp)
    os.makedirs(d)
    bsha = hashlib.sha256(("\n" + body).encode()).hexdigest()
    wr(os.path.join(d, "HANDOFF.md"), "---\nformat: pai-handoff/2\nstatus: sealed\napproved: false\nproject: %s\nround: %s\n"
       "lane: %s\ncheckpoint: %s\ntask: %s\nbase_sha: %s\nhead_sha: %s\nqueue: none\nqueue_sha256: none\n"
       "created: 2026-11-23T00:00:00Z\ngenerator: worker\nsealed_sha256: %s\napproval: pending\n---\n\n%s"
       % (project, os.path.basename(rd_), lane, cp, "R7-T-%s-001" % lane.upper()[:3], "a" * 40, "a" * 40, bsha, body))
    wr(os.path.join(d, "SEAL.json"), json.dumps({"format": "pai-handoff-seal", "body_sha256": bsha, "source_sha256": bsha,
                                                 "handoff_sha256": bsha, "round": os.path.basename(rd_), "lane": lane,
                                                 "checkpoint": cp}))
    return d, bsha


class Decisions(Base):
    def setUp(self):
        super().setUp()
        import agents_inbox as ai
        self.ai = ai
        self.md = write_proposal(self.rd, base=self.base)
        self.psha = ai.seal_proposal(self.md, self.repo)["sealed_sha256"]
        self.md2 = write_proposal(self.rd, lane="inbox", topic="draft-only", pid="R7-INB-P009")  # not sealed: not pending
        ai.write_decisions(self.rd, write=True)
        sheet = os.path.join(self.rd, "DECISIONS.md")
        wr(sheet, rd(sheet) + "\n- [ ] **R7-D7 范围**：x\n  - 选项：A；B\n\n- [x] **R7-D8 已答**：y\n  - 回答：A\n")
        self.cp, self.hsha = sealed_handoff(self.rd, "rules", "cp-A")
        sealed_handoff(self.rd, "inbox", "cp-A")
        agents_inbox_h = ai._handoff()
        agents_inbox_h.decide(os.path.join(self.rd, "inbox", "cp-A"), "approved",
                              json.loads(rd(os.path.join(self.rd, "inbox", "cp-A", "SEAL.json")))["body_sha256"])
        os.makedirs(os.path.join(self.vault, "PAI", "memory"))
        self.cfg = os.path.join(self.t, "pai.toml")
        wr(self.cfg, '[projects.demo]\nname = "Demo"\nrepo = %s\nvault = %s\nmemory = "PAI/memory"\ninbox = "Agent Inbox"\n'
           'budget_chars = 8000\n' % (json.dumps(self.repo), json.dumps(self.vault)))

    def cli(self, *args):
        r = subprocess.run([sys.executable, "-B", PAI] + list(args), capture_output=True, text=True,
                           env=dict(os.environ, PAI_CONFIG=self.cfg))
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        return r.stdout

    def test_round_decisions_is_the_union_of_the_three_commands(self):
        """AC-3: GET /api/round/decisions == pai decide list --open ∪ pai handoff list (sealed, not approved) ∪
        pai agents inbox (sealed, not decided), id by id."""
        want = set()
        for d in json.loads(self.cli("decide", "list", os.path.join(self.rd, "DECISIONS.md"), "--open", "--json")):
            want.add(("decision", d["id"], d["sha"]))
        for line in self.cli("--config", self.cfg, "handoff", "list", "demo").splitlines():
            if line.startswith("- 'R7-T/") and "status=sealed" in line and "approved=false" in line:
                label = line.split("'")[1]
                # `handoff list` prints the file's sha256; approval uses the body's (sealed_sha256): compare by id
                want.add(("handoff", label[:-len("/HANDOFF.md")], None))
        for e in json.loads(self.cli("agents", "inbox", self.rd, "--json"))["proposals"]:
            if e["status"] in ("sealed", "stale"):
                want.add(("proposal", e["id"], e["sealed_sha256"]))
        st, d = self.get("/api/round/decisions")
        self.assertEqual(st, 200, d)
        got = {(x["kind"], x["id"], None if x["kind"] == "handoff" else x["sha"]) for x in d["pending"]}
        self.assertEqual(got, want)
        self.assertEqual(d["counts"], {"decision": 2, "handoff": 1, "proposal": 1})
        self.assertIn(("proposal", "R7-RUL-P001", self.psha), got)
        self.assertIn(("handoff", "R7-T/rules/cp-A", None), got)
        self.assertEqual([x["sha"] for x in d["pending"] if x["kind"] == "handoff"], [self.hsha])
        self.assertEqual([x.get("proposal") for x in d["pending"] if x["id"] == "R7-RUL-P001" and x["kind"] == "decision"],
                         ["R7-RUL-P001"])

    def test_rules_decide_requires_csrf_and_sha(self):
        body = {"id": "R7-RUL-P001", "file": os.path.relpath(self.md, self.rd), "action": "approve",
                "expect_sha": self.psha[:16]}
        st, _ = self.post("/api/rules/decide", body, csrf=False)
        self.assertEqual(st, 403)
        st, _, _ = self.req("POST", "/api/rules/decide", body)  # no session at all
        self.assertEqual(st, 401)
        st, d = self.post("/api/rules/decide", dict(body, expect_sha="0" * 16))
        self.assertEqual(st, 409)
        self.assertIn("did not review", d["error"])
        st, d = self.post("/api/rules/decide", dict(body, expect_sha=self.psha[:8]))
        self.assertEqual(st, 409)
        st, d = self.post("/api/rules/decide", dict(body, file="../../../etc/passwd"))
        self.assertEqual(st, 404)
        st, d = self.post("/api/rules/decide", dict(body, id="R7-OTHER-P1"))
        self.assertEqual(st, 409)
        self.assertFalse(os.path.exists(self.md[:-3] + ".DECISION.json"))
        item = [x for x in self.get("/api/round/decisions")[1]["pending"] if x["kind"] == "decision"
                and x["id"] == "R7-RUL-P001"][0]
        st, d = self.post("/api/rules/decide", dict(body, answer={"sheet": item["sheet"], "sha": item["sha"][:12]}))
        self.assertEqual(st, 200, d)
        self.assertEqual((d["state"], d["decision"]["via"], d["answer"]["state"]), ("approved", "web", "answered"))
        self.assertIn("A 批准", d["answer"]["line"])
        pend = self.get("/api/round/decisions")[1]
        self.assertNotIn("R7-RUL-P001", [x["id"] for x in pend["pending"]])

    def test_modify_and_reject_from_the_page(self):
        edited = rd(self.md[:-3] + ".patch").replace("(status, diff, log, show)", "(status only)")
        body = {"id": "R7-RUL-P001", "file": os.path.relpath(self.md, self.rd), "action": "modify",
                "expect_sha": self.psha, "patch": edited}
        st, d = self.post("/api/rules/decide", body)
        self.assertEqual(st, 200, d)
        self.assertEqual(rd(self.md[:-3] + ".owner.patch"), edited)
        st, d = self.post("/api/rules/decide", dict(body, action="reject", reason="no"))
        self.assertEqual(st, 409)

    def test_handoff_and_decision_answers_on_the_same_page(self):
        body = {"dir": "rules/cp-A", "action": "approve", "expect_sha": "f" * 16}
        st, d = self.post("/api/round/handoff", body)
        self.assertEqual(st, 409)
        st, d = self.post("/api/round/handoff", dict(body, dir="../x"))
        self.assertEqual(st, 400)
        st, d = self.post("/api/round/handoff", dict(body, expect_sha=self.hsha[:16]))
        self.assertEqual((st, d["state"]), (200, "approved"))
        item = [x for x in self.get("/api/round/decisions")[1]["pending"] if x["id"] == "R7-D7"][0]
        st, d = self.post("/api/round/answer", {"sheet": item["sheet"], "id": "R7-D7", "sha": "0" * 12, "choice": "A"})
        self.assertEqual(st, 409)
        st, d = self.post("/api/round/answer", {"sheet": "../../etc/x.md", "id": "R7-D7", "sha": item["sha"], "choice": "A"})
        self.assertEqual(st, 404)
        st, d = self.post("/api/round/answer", {"sheet": item["sheet"], "id": "R7-D7", "sha": item["sha"][:12],
                                                "choice": "A"})
        self.assertEqual((st, d["state"]), (200, "answered"))
        self.assertEqual(self.get("/api/round/decisions")[1]["counts"], {"decision": 1, "handoff": 0, "proposal": 1})


class PageContract(unittest.TestCase):
    """No browser in this suite (the container smoke covers one): the page's script only uses ids the page has, never
    writes HTML, sends the CSRF header and the sha it showed on every POST."""

    def test_script_and_page_agree(self):
        import re
        static = os.path.join(SWARM, "mdserver", "static")
        html, js = rd(os.path.join(static, "rules.html")), rd(os.path.join(static, "rules.js"))
        ids = set(re.findall(r'id="([^"]+)"', html))
        used = set(re.findall(r'\$\("([^"]+)"\)', js))
        self.assertEqual(used - ids, set())
        self.assertNotIn("innerHTML", js)
        self.assertNotIn("insertAdjacentHTML", js)
        self.assertIn('"X-PAI-CSRF": csrf', js)
        for route in ("/api/rules/decide", "/api/round/handoff", "/api/round/answer"):
            self.assertIn('post("%s"' % route, js)
        self.assertEqual(js.count("expect_sha: p.sealed_sha256"), 1)
        self.assertIn("expect_sha: h.sha", js)


class FolderWithoutRoundJson(Base):
    def test_a_round_folder_kept_by_hand_still_lists_its_pending_decisions(self):
        os.remove(os.path.join(self.rd, "ROUND.json"))
        os.environ["PAI_ROUND"] = self.rd
        import agents_inbox as ai
        md = write_proposal(self.rd, base=self.base)
        sha = ai.seal_proposal(md, self.repo)["sealed_sha256"]
        st, d = self.get("/api/round/decisions")
        self.assertEqual(st, 200, d)
        self.assertEqual((d["round"], [x["id"] for x in d["pending"]]), ("R7-T", ["R7-RUL-P001"]))
        st, d = self.post("/api/rules/decide", {"id": "R7-RUL-P001", "file": os.path.relpath(md, self.rd),
                                                "action": "approve", "expect_sha": sha})
        self.assertEqual((st, d.get("state")), (200, "approved"))
        self.assertEqual(self.get("/api/round/decisions?round=R7-NOPE")[0], 404)


if __name__ == "__main__":
    unittest.main()
