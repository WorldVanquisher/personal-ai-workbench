"""One JEV usage ledger (R7-INB-024, F28) and its default place (R7-INB-025, F15). Mock endpoint on 127.0.0.1 only."""
import http.server
import json
import os
import subprocess
import shutil
import sys
import tempfile
import threading
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import helpers  # noqa: E402

sys.path.insert(0, helpers.SWARM)
sys.path.insert(0, os.path.dirname(helpers.SWARM))
import jev  # noqa: E402


def slurp(path):
    with open(path, encoding="utf-8") as f:
        return f.read()


class Mock(http.server.BaseHTTPRequestHandler):
    mode = "ok"

    def log_message(self, *a):
        pass

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers.get("Content-Length") or 0)))
        if type(self).mode == "garbage":
            self.send_response(200)
            self.send_header("Content-Length", "5")
            self.end_headers()
            self.wfile.write(b"{torn")
            return
        if type(self).mode == "500":
            self.send_response(500)
            self.send_header("Content-Length", "0")
            self.end_headers()
            return
        ans = {q: {"noul": 0.8} for q, spec in body["questions"].items() if spec["type"] == "noul"}
        data = json.dumps({"answers": ans, "usage": {"input_tokens": 100, "output_tokens": 7}}).encode()
        self.send_response(200)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)


class Base(unittest.TestCase):
    def setUp(self):
        Mock.mode = "ok"
        self.srv = http.server.HTTPServer(("127.0.0.1", 0), Mock)
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()
        self.addCleanup(self.srv.server_close)
        self.addCleanup(self.srv.shutdown)
        self.tmp = tempfile.mkdtemp(prefix="pai-jev-ledger-")
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.log = os.path.join(self.tmp, "ledger.jsonl")
        env = {"TYPESAFE_API_KEY": "fake-key-for-the-mock", "PAI_JEV_CREDENTIAL_STORE": "none",
               "TYPESAFE_BASE_URL": "http://127.0.0.1:%d" % self.srv.server_address[1], "PAI_JEV_USAGE_LOG": self.log}
        p = mock.patch.dict(os.environ, env)
        p.start()
        self.addCleanup(p.stop)

    def rows(self):
        return jev.usage_lines(self.log)[0]


Q = {"clear": {"type": "noul", "instructions": "x"}}


class OneLedger(Base):
    def test_jev_ask_a_timeout_and_a_refused_connection_are_counted(self):
        jev.ask("s", Q, kind="verify")
        self.srv.shutdown()
        self.srv.server_close()
        with self.assertRaises(Exception):
            jev.ask("s", Q, kind="verify")
        rows = self.rows()
        self.assertEqual([r["state"] for r in rows], ["ok", "error"])
        self.assertEqual(jev.usage_summary(self.log)["requests"], 2)

    def test_http_error_is_counted(self):
        Mock.mode = "500"
        with self.assertRaises(RuntimeError):
            jev.ask("s", Q)
        self.assertEqual(self.rows()[0]["http"], 500)

    def test_prompt_lib_request_is_one_line_with_tokens(self):
        from pai import promptjev
        promptjev._jev.clear()
        promptjev._jev.append(jev)
        self.addCleanup(promptjev._jev.clear)
        promptjev.ask("rule text", Q, "lint-rule")
        rows = self.rows()
        self.assertEqual(len(rows), 1, "the real client records it; promptjev adds no second line")
        self.assertEqual((rows[0]["kind"], rows[0]["input_tokens"], rows[0]["output_tokens"]), ("lint-rule", 100, 7))
        self.assertEqual(jev.usage_summary(self.log)["input_tokens"], 100)

    def test_prompt_lib_failure_is_one_error_line_not_two(self):
        from pai import promptjev
        Mock.mode = "500"
        promptjev._jev.clear()
        promptjev._jev.append(jev)
        self.addCleanup(promptjev._jev.clear)
        with self.assertRaises(promptjev.JevError):
            promptjev.ask("rule text", Q, "lint-rule")
        rows = self.rows()
        self.assertEqual([(r["kind"], r["state"], r["http"]) for r in rows], [("lint-rule", "error", 500)])

    def test_a_reply_that_is_not_json_is_counted_too(self):
        Mock.mode = "garbage"
        with self.assertRaises(ValueError):
            jev.ask("s", Q, kind="verify")
        self.assertEqual([r["state"] for r in self.rows()], ["error"])

    def test_agents_inbox_jev_questions_reach_the_ledger(self):
        import agents_inbox
        r = agents_inbox.jev_scores("- old rule", [{"added": ["- new rule"], "removed": [], "path": "AGENTS.md"}])
        self.assertEqual(r["state"], "ok", r)
        self.assertEqual(self.rows()[-1]["kind"], agents_inbox.JEV_KIND)

    def test_handoff_seal_jev_verify_reaches_the_ledger(self):
        from pai import handoff
        sealed = handoff.jev_verify("## Summary\nx\n## State\n\n## Items\n\n## Evidence\n", jev=jev)
        self.assertIn(sealed["verdict"], ("agrees", "DISAGREES", "skipped"))
        self.assertTrue([r for r in self.rows() if r["kind"] == "verify"], "seal --jev-verify wrote nothing")

    def test_round_collect_writes_the_same_ledger(self):
        import round_collect
        if "record_usage" not in slurp(round_collect.__file__):
            self.skipTest("waiting for proposals/round_collect-jev-ledger.patch (rules lane's swarm/round_collect.py)")
        own = os.path.join(self.tmp, "round-usage.jsonl")
        round_collect.jev_ask("state", Q, own, "collect LANE")
        self.assertEqual([r["kind"] for r in self.rows()], ["collect"])
        self.assertEqual(self.rows()[0]["input_tokens"], 100)
        self.assertTrue(os.path.isfile(own), "the round's own per-lane file is still written")


class DefaultPlace(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="pai-jev-home-")
        self.addCleanup(shutil.rmtree, self.tmp, True)

    def env(self, **kw):
        base = {k: v for k, v in os.environ.items() if k not in ("PAI_JEV_USAGE_LOG", "PAI_SWARM_HOME", "HOME")}
        return mock.patch.dict(os.environ, dict(base, **kw), clear=True)

    def test_default_follows_pai_swarm_home(self):
        with self.env(PAI_SWARM_HOME=self.tmp, HOME=os.path.join(self.tmp, "h")):
            self.assertEqual(jev.usage_log_path(), os.path.join(self.tmp, "jev-usage.jsonl"))
            jev.record_usage("check", {"input_tokens": 3}, 0.1)
            self.assertTrue(os.path.isfile(os.path.join(self.tmp, "jev-usage.jsonl")))
            self.assertFalse(os.path.exists(os.path.join(self.tmp, "h", ".cache")), "nothing written under the real home")

    def test_explicit_log_wins_over_the_home(self):
        with self.env(PAI_SWARM_HOME=self.tmp, PAI_JEV_USAGE_LOG=os.path.join(self.tmp, "x.jsonl")):
            self.assertEqual(jev.usage_log_path(), os.path.join(self.tmp, "x.jsonl"))

    def test_old_round_log_is_read_only_and_only_at_the_default_place(self):
        home = os.path.join(self.tmp, "h")
        old = os.path.join(home, ".cache", "pai-round-jev-usage.jsonl")
        os.makedirs(os.path.dirname(old))
        with open(old, "w") as f:
            f.write(json.dumps({"at": "2026-11-20T00:00:00Z", "what": "route", "input_tokens": 50, "output_tokens": 2}) + "\n")
        before = slurp(old)
        with self.env(HOME=home):
            s = jev.usage_summary()
            self.assertEqual((s["requests"], s["input_tokens"], s["legacy_logs"]), (1, 50, [old]))
            jev.record_usage("check", {"input_tokens": 1}, 0.1)
            self.assertEqual(slurp(old), before, "the old file is never written")
            self.assertEqual(jev.usage_summary()["requests"], 2)
        with self.env(HOME=home, PAI_SWARM_HOME=self.tmp):
            self.assertEqual(jev.usage_summary()["legacy_logs"], [], "an isolated home reads only its own ledger")
        with self.env(HOME=home, PAI_JEV_USAGE_LOG=os.path.join(self.tmp, "only.jsonl")):
            self.assertEqual(jev.usage_summary()["requests"], 0)


class RouteLedger(Base):
    """pai-101 (F15, F28): `pai round route --jev` writes the one ledger only, under the isolated home, as kind route;
    the older file in the home folder is never written, so a request is not summed twice."""

    def route(self, **extra):
        import io
        import round_collect
        home = os.path.join(self.tmp, "h")
        env = dict({k: os.environ[k] for k in ("TYPESAFE_API_KEY", "TYPESAFE_BASE_URL", "PAI_JEV_CREDENTIAL_STORE")},
                   HOME=home, **extra)
        ns = type("A", (), {"kind": "design", "jev": True, "text": "Rename a helper in one file"})()
        with mock.patch.dict(os.environ, env, clear=True):
            self.assertEqual(round_collect.route_main(ns, {}, io.StringIO()), 0)
            return os.path.join(home, ".cache", "pai-round-jev-usage.jsonl"), jev.usage_summary()

    def test_at_the_default_place_one_request_is_counted_once(self):
        old, s = self.route()
        self.assertEqual((s["requests"], s["input_tokens"], list(s["by_kind"])), (1, 100, ["route"]))
        self.assertFalse(os.path.exists(old), "the old file is read only")

    def test_an_isolated_home_keeps_every_line_inside_it(self):
        old, s = self.route(PAI_SWARM_HOME=os.path.join(self.tmp, "swarm"))
        self.assertFalse(os.path.exists(os.path.dirname(old)), "nothing written under the home folder")
        self.assertEqual(s["requests"], 1)

    def test_an_explicit_round_usage_file_is_still_written(self):
        path = os.path.join(self.tmp, "u.jsonl")
        old, s = self.route(PAI_ROUND_JEV_USAGE=path)
        self.assertIn('"what": "route design"', slurp(path))
        self.assertFalse(os.path.exists(old))


class SuiteLeavesTheLedgerAlone(unittest.TestCase):
    """PT-JEV: the tests that call a mock JEV must name their own ledger, also under plain `python -m unittest`, where no
    runner does it for them. HOME is a temporary folder: the real default ledger is neither read nor written."""

    def test_round_collect_jev_cases_write_nothing_in_home(self):
        here = os.path.dirname(os.path.abspath(__file__))
        with tempfile.TemporaryDirectory(prefix="pai-led-") as home:
            env = {k: v for k, v in os.environ.items()
                   if k not in ("PAI_SWARM_HOME", "PAI_JEV_USAGE_LOG", "PAI_ROUND_JEV_USAGE")}
            env.update(HOME=home, USERPROFILE=home)
            p = subprocess.run([sys.executable, "-B", "-m", "unittest",
                                "test_round_collect.Collect.test_jev_flags_claims_without_evidence",
                                "test_round_collect.Route.test_jev_tier_is_only_a_suggestion"],
                               cwd=here, env=env, capture_output=True, text=True, timeout=300, stdin=subprocess.DEVNULL)
            self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
            self.assertIn("Ran 2 tests", p.stderr)
            written = [os.path.relpath(os.path.join(d, n), home) for d, _, names in os.walk(home) for n in names
                       if "jev" in n]
            self.assertEqual(written, [])

if __name__ == "__main__":
    unittest.main()
