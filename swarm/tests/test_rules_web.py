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
import server  # noqa: E402
import wtweb  # noqa: E402
from test_agents_inbox import AGENTS, make_repo, write_proposal, git, rd, wr  # noqa: E402,F401


class Base(unittest.TestCase):
    def setUp(self):
        self.t = os.path.realpath(tempfile.mkdtemp(prefix="pai-rules-web-"))
        self.addCleanup(shutil.rmtree, self.t, True)
        self.repo, self.base = make_repo(self.t)
        origin = os.path.join(self.t, "origin.git")
        subprocess.run(["git", "init", "-q", "--bare", "-b", "main", origin], check=True, capture_output=True)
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


if __name__ == "__main__":
    unittest.main()
