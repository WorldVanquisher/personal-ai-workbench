"""pai round web: read-only board. Sign-in, the two GET routes, and refusals: every write (even
with a valid session and CSRF header), the editor's routes, foreign Host/Origin, no session."""
import http.client
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.dirname(HERE))
import round_web  # noqa: E402
from test_round_board import make_round  # noqa: E402


class Web(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp, True)
        os.environ["PAI_ROUND_TMUX_SOCKET"] = os.path.join(self.tmp, "no-tmux")
        self.addCleanup(os.environ.pop, "PAI_ROUND_TMUX_SOCKET", None)
        r = make_round(self.tmp)
        with open(os.path.join(r["vault"], "sheet.md"), "w", encoding="utf-8") as f:
            f.write("- [ ] **D5 网页工作台**：本轮只读。\n  - 推荐：同意\n")
        with open(os.path.join(r["vault"], "secret.md"), "w") as f:
            f.write("do not serve\n")
        self.round_file = os.path.join(r["state_dir"], "ROUND.json")
        with open(self.round_file, "w") as f:
            json.dump(r, f)
        self.token = "tok-" + "x" * 20
        self.httpd, self.app = round_web.serve(self.round_file, 0, self.token)
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()
        self.addCleanup(self.httpd.server_close)
        self.addCleanup(self.httpd.shutdown)
        self.port = self.httpd.server_address[1]
        self.host = "127.0.0.1:%d" % self.port

    def req(self, method, path, body=None, headers=None, host=None):
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        try:
            h = {"Host": host or self.host}
            h.update(headers or {})
            c.request(method, path, body=body, headers=h)
            r = c.getresponse()
            data = r.read()
            return r.status, dict(r.getheaders()), data
        finally:
            c.close()

    def sign_in(self):
        code, h, _ = self.req("GET", "/open?t=" + self.token)
        self.assertEqual(code, 303)
        cookie = h["Set-Cookie"].split(";")[0]
        code, _, data = self.req("GET", "/api/session", headers={"Cookie": cookie})
        return cookie, json.loads(data)["csrf"]

    def test_board_after_sign_in(self):
        cookie, _ = self.sign_in()
        code, h, data = self.req("GET", "/api/round/board", headers={"Cookie": cookie})
        self.assertEqual(code, 200)
        self.assertIn("script-src 'self'", h["Content-Security-Policy"])
        b = json.loads(data)
        self.assertTrue(b["read_only"])
        self.assertEqual([l["name"] for l in b["lanes"]], ["alpha", "beta"])
        self.assertEqual(b["decisions"][0]["id"], "D5")
        self.assertNotIn("vault", b["round"])  # local folders of the vault itself are not echoed
        code, _, data = self.req("GET", "/api/round/status", headers={"Cookie": cookie})
        self.assertEqual(code, 200)
        self.assertEqual({x["state"] for x in json.loads(data)["lanes"]}, {"no-window"})
        code, _, data = self.req("GET", "/", headers={"Cookie": cookie})
        self.assertIn(b"PAI Round", data)
        code, _, _ = self.req("GET", "/static/round.js")
        self.assertEqual(code, 200)

    def test_a_paused_round_is_said_to_be_paused(self):
        cookie, _ = self.sign_in()
        get = lambda path: json.loads(self.req("GET", path, headers={"Cookie": cookie})[2])  # noqa: E731
        for path in ("/api/round/board", "/api/round/status"):
            self.assertIsNone(get(path)["pause"], path)
        with open(self.round_file, encoding="utf-8") as f:
            r = json.load(f)
        r["pause"] = {"paused": True, "paused_at": "2026-12-03T01:02:03Z", "mode": "finish-block", "stopped": [],
                      "resume_plan": [{"order": 1, "lane": "beta", "action": "start", "why": "never started", "commands": []}],
                      "stop_message": {"requested": True, "lanes": [], "text": "not for the page"}}
        with open(self.round_file, "w", encoding="utf-8") as f:
            json.dump(r, f)
        for path in ("/api/round/board", "/api/round/status"):
            self.assertEqual(get(path)["pause"], {"paused_at": "2026-12-03T01:02:03Z", "mode": "finish-block",
                                                  "resume_order": ["start beta"]}, path)
        self.assertIn(b'id="paused"', self.req("GET", "/", headers={"Cookie": cookie})[2])
        self.assertIn(b'$("paused")', self.req("GET", "/static/round.js")[2])
        r["pause"]["paused"] = False
        with open(self.round_file, "w", encoding="utf-8") as f:
            json.dump(r, f)
        self.assertIsNone(get("/api/round/status")["pause"])

    def test_one_time_link_and_no_session(self):
        self.sign_in()
        self.assertEqual(self.req("GET", "/open?t=" + self.token)[0], 401)
        self.assertEqual(self.req("GET", "/api/round/board")[0], 401)
        code, _, data = self.req("GET", "/")
        self.assertIn(b"SIGN IN", data)

    def test_every_write_is_refused_even_with_csrf(self):
        cookie, csrf = self.sign_in()
        h = {"Cookie": cookie, "X-PAI-CSRF": csrf, "Content-Type": "application/json"}
        for path in ("/api/save", "/api/diff", "/api/preview", "/api/round/board", "/api/decide/answer", "/api/pr/publish"):
            with self.subTest(path=path):
                code, hd, _ = self.req("POST", path, body=b"{}", headers=h)
                self.assertEqual(code, 405)
                self.assertEqual(hd.get("Allow"), "GET")
        for m in ("PUT", "PATCH", "DELETE"):
            with self.subTest(method=m):
                self.assertEqual(self.req(m, "/api/round/board", body=b"{}", headers=h)[0], 405)
        self.assertEqual(self.req("POST", "/logout", body=b"{}", headers=h)[0], 200)

    def test_editor_routes_are_not_served(self):
        cookie, _ = self.sign_in()
        for path in ("/api/files?root=0", "/api/file?root=0&path=secret.md", "/static/app.js", "/api/wt/list"):
            with self.subTest(path=path):
                code, _, data = self.req("GET", path, headers={"Cookie": cookie})
                self.assertEqual(code, 404)
                self.assertNotIn(b"do not serve", data)

    def test_foreign_host_or_origin_is_refused(self):
        cookie, csrf = self.sign_in()
        self.assertEqual(self.req("GET", "/api/round/board", headers={"Cookie": cookie}, host="evil.example:80")[0], 403)
        self.assertEqual(self.req("GET", "/api/round/board", headers={"Cookie": cookie, "Origin": "http://evil.example"})[0], 403)
        self.assertEqual(self.req("POST", "/logout", headers={"Cookie": cookie, "X-PAI-CSRF": csrf,
                                                              "Origin": "http://evil.example"})[0], 403)
        self.assertEqual(self.req("GET", "/open?t=" + self.token, host="evil.example")[0], 403)

    def test_listens_on_loopback_only(self):
        self.assertEqual(self.httpd.server_address[0], "127.0.0.1")

ROUND_JS = os.path.join(os.path.dirname(HERE), "mdserver", "static", "round.js")
PAUSE = {"paused_at": "2026-12-03T01:02:03Z", "mode": "finish-block", "resume_order": ["start beta"]}

# round.js run on a minimal page: every element is an inert object, fetch answers from CASES[scenario].
NODE_PAGE = r"""
const fs = require("fs");
const code = fs.readFileSync(process.argv[1], "utf8");
const board = JSON.parse(process.argv[2]), status = JSON.parse(process.argv[3]);
const els = {};
function el(id) {
  const e = { id, hidden: false, textContent: "", className: "", title: "", children: [],
    appendChild(c) { this.children.push(c); return c; },
    addEventListener() {}, setAttribute() {}, classList: { add() {} },
    querySelector() { return el(id + ">x"); } };
  return e;
}
global.document = {
  getElementById(id) { return els[id] || (els[id] = el(id)); },
  createElement() { return el("new"); },
  querySelectorAll() { return []; },
};
global.window = { matchMedia: () => ({ matches: false, addEventListener() {} }) };
global.fetch = async (path) => {
  const d = path === "/api/round/board" ? board : status;
  return { ok: !d.error, status: d.error ? 500 : 200, json: async () => d };
};
new Function(code)();
(async () => {
  for (let i = 0; i < 200 && !document.getElementById("state").textContent.startsWith("updated") && !document.getElementById("error").textContent; i++)
    await new Promise((r) => setTimeout(r, 5));
  const p = document.getElementById("paused");
  console.log(JSON.stringify({ hidden: p.hidden, text: p.textContent }));
})();
"""


class RoundJsShowsThePause(unittest.TestCase):
    """round.js must draw the pause banner from the board AND from every status refresh. (The page cannot be
    reached by a browser here, so the script is run by node on an inert page when node exists; the source
    check below runs everywhere.)"""

    def test_both_loads_hand_the_pause_to_renderPause(self):
        with open(ROUND_JS, encoding="utf-8") as f:
            src = f.read()
        self.assertEqual(len(re.findall(r"^\s*function renderPause\(", src, re.M)), 1)
        calls = re.findall(r"\brenderPause\((\w+)\.pause\)", src)
        self.assertEqual(sorted(calls), ["b", "s"], "the board load and the status refresh each draw the pause")
        self.assertRegex(src, r"(?s)const b = await get\(\"/api/round/board\"\);(?:(?!\bawait\b).)*?renderPause\(b\.pause\)")
        self.assertRegex(src, r"const s = await get\(\"/api/round/status\"\);\s*renderPause\(s\.pause\)")

    @unittest.skipUnless(shutil.which("node"), "needs node")
    def test_the_banner_follows_the_pause_of_the_board_and_of_the_status(self):
        board = {"lanes": [], "round": {}, "decisions": [], "collect": None}
        status = {"lanes": []}
        for name, b, s, shown in (
                ("only the board says paused (the status request fails)", dict(board, pause=PAUSE), {"error": "no tmux"}, True),
                ("only the status says paused", dict(board, pause=None), dict(status, pause=PAUSE), True),
                ("both say paused", dict(board, pause=PAUSE), dict(status, pause=PAUSE), True),
                ("neither says paused", dict(board, pause=None), dict(status, pause=None), False)):
            with self.subTest(name):
                p = subprocess.run(["node", "-e", NODE_PAGE, "--", ROUND_JS, json.dumps(b), json.dumps(s)],
                                   capture_output=True, text=True, timeout=60)
                self.assertEqual(p.returncode, 0, p.stderr)
                got = json.loads(p.stdout)
                self.assertEqual(got["hidden"], not shown, got)
                if shown:
                    self.assertIn("已暂停（2026-12-03T01:02:03Z", got["text"])
                    self.assertIn("1. start beta", got["text"])
                else:
                    self.assertEqual(got["text"], "")


if __name__ == "__main__":
    unittest.main()
