"""PAIR5-20261208 hlbatch: O11 `pai round launch L1 L2 ... --headless --detach --write` starts several lanes at once (all or
none to begin with), and O12 a headless run counts the tool calls claude was refused (guard, permission layer, classifier)
in its end summary, ROUND.json, partial report and `pai round wait`. Runs are made by the stand-in claude of
test_round_headless (no model, no network); every background run is ended by pid."""
import json
import os
import re
import shlex
import signal
import stat
import sys
import time
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from test_round_headless import FAKE  # noqa: E402
from test_round_l2 import LANES, L2Fixture, read_text  # noqa: E402
from test_round_new import needs_git, rnd  # noqa: E402
import round_headless  # noqa: E402
import round_wait  # noqa: E402

GUARD = "PreToolUse:Bash hook blocking error: pai-swarm guard: `git push` is disabled for pai-swarm workers [Bash]"
PERM = "Permission to use Bash with command git apply --check /srv/x/SECRET-PATH.patch has been denied."
CLASSIFIER = "Action blocked by the auto mode classifier: it looks like a write outside the project"


@needs_git
@unittest.skipIf(os.name == "nt", "headless runs use POSIX process groups and file locks")
class Batch(L2Fixture):
    def setUp(self):
        super().setUp()
        path = os.path.join(self.tmp, "LANES.toml")
        with open(path, "w") as f:
            f.write((LANES % "R9-TEST").replace('agent = "codex"', 'agent = "claude"'))  # two claude lanes
        code, o, e = self.new("--lanes", path)
        self.assertEqual(code, 0, o + e)
        self.file = os.path.join(self.vault, "Agent Inbox", "R9-TEST", "ROUND.json")
        self.fake = os.path.join(self.tmp, "fake")
        os.makedirs(self.fake)
        prog = os.path.join(self.fake, "claude")
        with open(prog, "w") as f:
            f.write(FAKE % sys.executable)
        os.chmod(prog, os.stat(prog).st_mode | stat.S_IXUSR)
        env = mock.patch.dict(os.environ, {"PAI_ROUND_CLAUDE": prog, "FAKE_HEADLESS": self.fake,
                                           "PAI_ROUND_TMUX_SOCKET": os.path.join(self.tmp, "no-tmux.sock")})
        env.start()
        self.addCleanup(env.stop)
        mock.patch.object(round_wait, "POLL", 0.05).start()
        self.addCleanup(mock.patch.stopall)
        self.pids = []
        self.addCleanup(self.end_background)

    # ---- helpers ---------------------------------------------------------------------------------------------------------
    def lane(self, name="alpha"):
        return rnd.lane(rnd.load_round(self.file), name)

    def behave(self, **b):
        with open(os.path.join(self.fake, "behavior.json"), "w") as f:
            json.dump(b, f)

    def calls(self):
        p = os.path.join(self.fake, "calls.jsonl")
        return len(read_text(p).splitlines()) if os.path.exists(p) else 0

    def batch(self, *lanes, extra=("--detach",)):
        code, out, err = self.run_round("launch", *lanes, "--round-file", self.file, "--headless", "--max-budget-usd", "1",
                                        "--write", *extra)
        for m in re.finditer(r"detached pid (\d+)", out):
            self.pids.append(int(m.group(1)))
        return code, out, err

    def wait(self, *extra):
        return self.run_round("wait", "--round-file", self.file, *extra)

    def end_background(self):
        for pid in self.pids:
            try:
                os.kill(pid, signal.SIGTERM)
            except OSError:
                pass
        deadline = time.time() + 60
        for pid in self.pids:
            while time.time() < deadline and os.path.exists("/proc/%d" % pid):
                try:
                    os.waitpid(pid, os.WNOHANG)
                except ChildProcessError:
                    pass
                time.sleep(0.05)

    def nothing_started(self):
        self.assertEqual(self.calls(), 0)
        for n in ("alpha", "beta"):
            ln = self.lane(n)
            self.assertFalse(round_headless.running(ln))
            self.assertFalse(os.path.exists(round_headless.beat_path(ln)))
            self.assertEqual(ln.get("events") or [], [])
            folder = os.path.join(ln["work_dir"], "headless")
            self.assertEqual(os.listdir(folder) if os.path.isdir(folder) else [], [])  # no .detach.log, no output

    def test_an_old_claude_refuses_the_whole_batch(self):
        """PAIR47 P46CA-002: asked once, before the first lane; nothing is started."""
        with mock.patch.dict(os.environ, {"FAKE_CLAUDE_VERSION": "2.1.200 (Claude Code)"}):
            code, out, err = self.batch("alpha", "beta")
        self.assertEqual(code, 1, out + err)
        self.assertEqual(out.count("REFUSED: Claude Code 2.1.200 is too old"), 1)
        self.assertIn("nothing was started: 2 lane(s) not launched", out)
        self.assertNotIn("detached pid", out)

    # ---- O11 ---------------------------------------------------------------------------------------------------------------
    def test_two_lanes_start_with_one_call_run_to_the_end_and_wait_waits_for_both(self):
        self.behave(sleep=2)
        code, out, err = self.batch("alpha", "beta")
        self.assertEqual((code, err), (0, ""), out)
        self.assertEqual(len(re.findall(r"detached pid \d+", out)), 2)
        for n in ("alpha", "beta"):
            self.assertIn("pai round launch %s --headless --detach" % n, out)
            beat = json.loads(read_text(round_headless.beat_path(self.lane(n))))
            self.assertIn(beat["output"], out)
            self.assertIn(beat["err"], out)
        self.assertEqual(out.strip().splitlines()[-1], "  wait     pai round wait alpha beta --round-file %s" % shlex.quote(self.file))
        self.assertEqual(out.count("pai round wait"), 1)  # one hint, the last line
        self.assertTrue(round_headless.running(self.lane("alpha")) and round_headless.running(self.lane("beta")))
        code, wout, err = self.wait()  # no names: every lane that is going
        self.assertEqual((code, err), (0, ""), wout)
        self.assertIn("lane alpha", wout)
        self.assertIn("lane beta", wout)
        self.assertEqual(wout.count("  ended    exit 0"), 2)
        for n in ("alpha", "beta"):
            self.assertEqual(self.lane(n)["headless"]["runs"], 1)
            self.assertFalse(round_headless.running(self.lane(n)))

    def test_one_lane_that_would_be_refused_starts_none_for_each_of_the_four_reasons(self):
        cases = {}
        # paused round
        self.assertEqual(self.run_round("pause", self.file, "--write")[0], 0)
        cases["pause"] = self.batch("alpha", "beta")
        self.assertEqual(self.run_round("resume", self.file, "--write")[0], 0)
        self.nothing_started()
        # lock of beta held by another run
        held = round_headless.lock(self.lane("beta"))
        try:
            cases["lock"] = self.batch("alpha", "beta")
        finally:
            held.close()
        self.nothing_started_but_lock_file()
        # budget: none given and none in round.toml
        code, out, err = self.run_round("launch", "alpha", "beta", "--round-file", self.file, "--headless", "--detach", "--write")
        cases["budget"] = (code, out, err)
        self.nothing_started_but_lock_file()
        # L2 of beta missing
        l2 = os.path.join(self.lane("beta")["worktree"], "CLAUDE.local.md")
        self.assertTrue(os.path.exists(l2))
        os.remove(l2)
        cases["l2"] = self.batch("alpha", "beta")
        self.nothing_started_but_lock_file()
        for k, (code, out, err) in cases.items():
            self.assertEqual(code, 1, (k, out, err))
        self.assertIn("paused", cases["pause"][1].lower())
        self.assertIn("already going", cases["lock"][1])
        self.assertIn("budget", cases["budget"][1].lower())
        self.assertIn("L2", cases["l2"][1])
        for k, (code, out, err) in cases.items():
            self.assertIn("nothing was started", out, k)
            self.assertNotIn("detached pid", out, k)
        self.assertIn("ok       alpha", cases["lock"][1])  # the lane that was fine is said to be fine
        self.assertIn("REFUSED  beta", cases["lock"][1])

    def nothing_started_but_lock_file(self):
        """The lock probe may leave an empty headless.lock behind; nothing else may exist and nothing may run."""
        self.assertEqual(self.calls(), 0)
        for n in ("alpha", "beta"):
            ln = self.lane(n)
            self.assertFalse(os.path.exists(round_headless.beat_path(ln)))
            self.assertEqual(ln.get("events") or [], [])
            folder = os.path.join(ln["work_dir"], "headless")
            self.assertEqual(os.listdir(folder) if os.path.isdir(folder) else [], [])

    def test_a_timeout_or_grace_that_cannot_be_right_is_refused_before_anything_starts(self):
        """F2: --timeout -1 / 0 / nan / inf and --grace -1 / nan / inf: exit 2, nothing started, for one lane in the
        foreground, one lane with --detach, and several lanes (all or none)."""
        bads = (("--timeout", "-1"), ("--timeout", "0"), ("--timeout", "nan"), ("--timeout", "inf"),
                ("--grace", "-1"), ("--grace", "nan"), ("--grace", "inf"))
        for flag, val in bads:
            for lanes, extra in ((("alpha",), ()), (("alpha",), ("--detach",)), (("alpha", "beta"), ("--detach",))):
                with self.subTest(flag=flag, val=val, lanes=lanes, extra=extra):
                    code, out, err = self.batch(*lanes, extra=(*extra, flag, val))
                    self.assertEqual(code, 2, out + err)
                    self.assertIn("%s %r" % (flag, float(val)), err)
                    self.assertIn("nothing was started", err)
                    self.assertNotIn("Traceback", err)
                    self.assertEqual(self.calls(), 0)
                    for n in lanes:
                        self.assertFalse(os.path.exists(os.path.join(self.lane(n)["work_dir"], "headless")), n)
        # a value that is fine still starts (and the check does not touch the default)
        self.behave(sleep=0)
        code, out, err = self.batch("alpha", "beta", extra=("--detach", "--timeout", "60", "--grace", "0"))
        self.assertEqual(code, 0, out + err)

    def test_an_unknown_lane_and_a_lane_named_twice_start_nothing(self):
        code, out, err = self.batch("alpha", "nosuch")
        self.assertEqual(code, 2, out + err)
        self.assertIn("nosuch", err)
        code, out, err = self.batch("alpha", "alpha")
        self.assertEqual(code, 2, out + err)
        self.assertIn("twice", err)
        self.nothing_started_but_lock_file()

    def test_several_lanes_without_detach_are_refused_clearly(self):
        code, out, err = self.run_round("launch", "alpha", "beta", "--round-file", self.file, "--headless", "--max-budget-usd", "1",
                                        "--write")
        self.assertEqual(code, 2, out + err)
        self.assertIn("--detach", err)
        self.assertIn("several lanes", err)
        code, out, err = self.run_round("launch", "alpha", "beta", "--round-file", self.file, "--headless", "--max-budget-usd", "1",
                                        "--detach")  # a preview: no --write
        self.assertEqual(code, 2, out + err)
        code, out, err = self.run_round("launch", "alpha", "beta", "--round-file", self.file, "--detach", "--write")  # not headless
        self.assertEqual(code, 2, out + err)
        self.assertEqual(self.calls(), 0)
        self.nothing_started_but_lock_file()

    def test_a_lane_that_fails_after_the_check_leaves_the_started_ones_running_and_is_named(self):
        """Through the command line: the check passes for both (made to), then beta's own process finds its lock held and
        refuses; alpha, started before it, goes on, and the exit code says one did not start."""
        self.behave(sleep=2)
        held = round_headless.lock(self.lane("beta"))  # a run of beta that began between the check and its start
        self.addCleanup(held.close)
        with mock.patch.object(round_headless, "precheck", lambda *x: []):
            code, out, err = self.batch("alpha", "beta")
        self.assertEqual((code, err), (1, ""), out)
        self.assertIn("started  alpha", out)
        self.assertIn("NOT started  beta", out)
        self.assertIn("already going", out)
        self.assertEqual(len(re.findall(r"detached pid \d+", out)), 1)
        self.assertEqual(out.strip().splitlines()[-1], "  wait     pai round wait alpha --round-file %s" % shlex.quote(self.file))
        self.assertTrue(round_headless.running(self.lane("alpha")))
        self.assertEqual(self.lane("beta").get("events") or [], [])
        code, wout, err = self.wait("alpha")
        self.assertEqual((code, err), (0, ""), wout)

    def test_one_lane_is_unchanged_and_a_single_launch_prints_what_the_base_printed(self):
        self.behave(sleep=1)
        code, out, err = self.batch("alpha")  # one lane with --detach: the single-lane path, not the batch
        self.assertEqual((code, err), (0, ""), out)
        lines = out.splitlines()
        self.assertEqual(lines[0], "pai round launch alpha --headless --detach")
        self.assertRegex(lines[1], r"^  detached pid \d+ \(its own session; it goes on if this terminal closes\)$")
        self.assertRegex(lines[2], r"^  output   ")
        self.assertRegex(lines[3], r"^  err      ")
        self.assertRegex(lines[4], r"^  log      ")
        self.assertEqual(lines[5], "  wait     pai round wait alpha --round-file %s" % shlex.quote(self.file))
        self.assertEqual(len(lines), 6)
        self.assertNotIn("all or none", out)
        self.assertEqual(self.wait("alpha")[0], 0)

    # ---- O12 ---------------------------------------------------------------------------------------------------------------
    def test_the_three_kinds_of_refusal_are_counted_and_reported_everywhere(self):
        self.behave(refusals=[GUARD, PERM, CLASSIFIER, GUARD], not_refused="a doc says pai-swarm guard: and has been denied")
        code, out, err = self.run_round("launch", "alpha", "--round-file", self.file, "--headless", "--max-budget-usd", "1", "--write")
        self.assertEqual((code, err), (0, ""), out)
        self.assertIn("  refused  guard 2, permission 1, classifier 1", out)
        listed = [x for x in out.splitlines() if re.match(r"^           \d\. ", x)]
        self.assertEqual(len(listed), 3)  # the first 3 of 4
        self.assertTrue(listed[0].split(". ", 1)[1].startswith("guard: "))
        self.assertIn("permission: Permission to use Bash has been denied", listed[1])
        self.assertTrue(listed[2].split(". ", 1)[1].startswith("classifier: "))
        # O14 (PAIR12 wisoallow): the preview's allow and command lines name the default `Bash(git apply --check:*)`
        # rule, so "git apply" is looked for in what the run reported, not in those two lines
        reported = "\n".join(x for x in out.splitlines() if not x.startswith(("  allow ", "  command ")))
        for secret in ("SECRET-COMMAND", "SECRET-PATH", "git apply"):
            self.assertNotIn(secret, reported)  # the refusal text only, not the command
        ev = self.lane()["events"][-1]
        self.assertEqual({k: ev["refused"][k] for k in ("guard", "permission", "classifier")},
                         {"guard": 2, "permission": 1, "classifier": 1})
        self.assertEqual(ev["refused"]["first"], [x.split(". ", 1)[1].strip() for x in listed])
        code, wout, err = self.wait("alpha")
        self.assertEqual(code, 0, wout + err)
        self.assertIn("  refused  guard 2, permission 1, classifier 1", wout)
        self.assertEqual([x for x in wout.splitlines() if x.startswith("  refused") or re.match(r"^           \d\. ", x)],
                         [x for x in out.splitlines() if x.startswith("  refused") or re.match(r"^           \d\. ", x)])

    def test_no_refusal_is_written_as_zero_and_an_old_record_has_no_line(self):
        code, out, err = self.run_round("launch", "alpha", "--round-file", self.file, "--headless", "--max-budget-usd", "1", "--write")
        self.assertEqual(code, 0, out + err)
        self.assertIn("  refused  guard 0, permission 0, classifier 0\n", out)
        ref = self.lane()["events"][-1]["refused"]  # builtin and file came with the PAIR8 waitref lane
        self.assertEqual({k: v for k, v in ref.items() if k != "file"},
                         {"guard": 0, "permission": 0, "classifier": 0, "builtin": 0, "first": []})
        self.assertRegex(ref["file"], r"^headless/.+\.refusals\.jsonl$")
        self.assertIn("  refused  guard 0, permission 0, classifier 0", self.wait("alpha")[1])
        self.assertEqual(round_headless.refused_lines(None), [])  # a record made before the count: nothing is invented

    def test_a_reason_is_cut_at_120_characters_and_a_key_like_text_is_not_kept(self):
        long = "pai-swarm guard: " + "word " * 60
        keyed = "pai-swarm guard: bad value sk-abcdef1234567890ABCDEF and API_KEY=hunter2hunter2 and " + "A1b2C3d4" * 6
        self.behave(refusals=[long, keyed])
        code, out, err = self.run_round("launch", "alpha", "--round-file", self.file, "--headless", "--max-budget-usd", "1", "--write")
        self.assertEqual(code, 0, out + err)
        first = self.lane()["events"][-1]["refused"]["first"]
        self.assertEqual(first[0], ("guard: " + "word " * 60)[:len("guard: ") + 120])
        for bad in ("sk-abcdef", "hunter2", "A1b2C3d4A1b2"):
            self.assertNotIn(bad, first[1])
            self.assertNotIn(bad, out)
        self.assertIn("[redacted]", first[1])
        self.assertTrue(all(len(x) <= len("classifier: ") + 120 for x in first))

    def test_credentials_in_the_forms_a_command_or_a_header_carries_them_are_not_kept(self):
        """Fake values only. Each of the shapes the first pattern missed (12-08 hlbatch review #2)."""
        cases = {
            "Authorization: Bearer fakebearer0123abcd": ("fakebearer0123",),
            "authorization=Basic ZmFrZTpmYWtl": ("ZmFrZTpmYWtl",),
            "curl -H 'X-Api-Key: fakeapikey12345' x": ("fakeapikey12345",),
            "uses Bearer fakebearer9876zyxw here": ("fakebearer9876",),
            "password hunter2fake given": ("hunter2fake",),
            "passwd: hunter3fake": ("hunter3fake",),
            "tool --token fake-tok-1234 now": ("fake-tok-1234",),
            "tool --password=fakepw5678 now": ("fakepw5678",),
            "tool --api-key fakekey4321 now": ("fakekey4321",),
            "git clone https://bob:fakepw1357@host.example/r.git": ("fakepw1357",),
            "fetch ssh://deploy:fakepw2468@10.0.0.1/x": ("fakepw2468",),
            # review roundminorrev: the forms the first set did not pin (each was green with its pattern removed), and quoted values
            "Proxy-Authorization: Digest fakedigest7788": ("fakedigest7788",),
            "Cookie: sid=fakecookie1122": ("fakecookie1122",),
            "Set-Cookie: sid=fakecookie3344": ("fakecookie3344",),
            "passphrase fakephrase5566": ("fakephrase5566",),
            "echo {\"password\": \"fakejson7788\"} x": ("fakejson7788",),
            "login --password \"fake quoted 9900\" x": ("fake quoted 9900", "9900"),
            "login --token='fake quoted 1100' x": ("fake quoted 1100", "1100"),
        }
        for text, secrets in cases.items():
            kind, reason = round_headless.refusal_of("pai-swarm guard: " + text)
            self.assertEqual(kind, "guard")
            self.assertIn("[redacted]", reason, text)
            for secret in secrets:
                self.assertNotIn(secret, reason, text)
        self.assertEqual(round_headless.refusal_of("pai-swarm guard: `git apply` changes the working tree [Bash]")[1],
                         "`git apply` changes the working tree [Bash]")  # the why of an ordinary refusal is kept whole
        self.assertEqual(round_headless.refusal_of("pai-swarm guard: writes to 2 files outside https://example.com/a@b")[1],
                         "writes to 2 files outside https://example.com/a@b")

    def test_a_credential_in_a_refusal_reaches_neither_the_summary_nor_roundjson(self):
        self.behave(refusals=["pai-swarm guard: `curl -H 'Authorization: Bearer fakebearer0123abcd' https://h` is disabled"])
        code, out, err = self.run_round("launch", "alpha", "--round-file", self.file, "--headless", "--max-budget-usd", "1", "--write")
        self.assertEqual(code, 0, out + err)
        self.assertNotIn("fakebearer0123", out)
        self.assertNotIn("fakebearer0123", read_text(self.file))

    def test_a_timeout_names_the_refusals_in_the_partial_report(self):
        self.behave(refusals=[GUARD, PERM], sleep=30)
        code, out, err = self.run_round("launch", "alpha", "--round-file", self.file, "--headless", "--max-budget-usd", "1", "--write",
                                        "--timeout", "2", "--grace", "1")
        self.assertEqual(code, 1, out + err)
        ev = self.lane()["events"][-1]
        text = read_text(ev["partial"])
        self.assertIn("## Refused tool calls", text)
        self.assertIn("refused  guard 1, permission 1, classifier 0", text)
        self.assertNotIn("SECRET-COMMAND", text)
        self.assertEqual(ev["refused"]["guard"], 1)
        self.assertIn("refused  guard 1, permission 1, classifier 0", out)

    def test_secrets_in_the_shapes_of_the_12_08_review_are_masked_behind_a_real_hook_prefix_and_plain_words_are_kept(self):
        """F3 (roundminorrev #3, #5). The refusal text as claude writes it: a hook command line of 400-700 characters, then
        the guard's words. Fake values only. Masked: a key (or option) and a value-like thing; kept: free text."""
        hook = "[/usr/bin/python3 -B /home/u/pai-run/swarm/round_guard.py bash --root /home/u/workers/R/lane" + " --extra /x" * 55 + "]"
        self.assertTrue(400 <= len(hook) <= 700, len(hook))
        masked = {
            """curl -d '{"password": "fakejson1234"}' x""": ("fakejson1234",),
            """echo {"secret":"fakejson5678","a":1}""": ("fakejson5678",),
            """login --password "fake a b c" next""": ("fake a b c", "a b c"),
            """login --password 'fake d e f' next""": ("d e f",),
            "curl -u fakeuser:fakepw1234 https://h.example/x": ("fakepw1234",),
            "curl --user fakeuser:fakepw2345 https://h.example/x": ("fakepw2345",),
            """curl -u "fake user:fakepw 3456" x""": ("fakepw 3456",),
            "mysql -u root -pFAKESECRET99 -h db": ("FAKESECRET99",),
            "mysqldump -pFAKESECRET98 db": ("FAKESECRET98",),
            "secret: fakeval12": ("fakeval12",),
            "token=fakeval34 run": ("fakeval34",),
        }
        for text, secrets in masked.items():
            real = "PreToolUse:Bash hook error: %s: pai-swarm guard: cannot tell where this command writes (%s)" % (hook, text)
            kind, reason = round_headless.refusal_of(real)
            self.assertEqual(kind, "guard", text)
            self.assertIn("[redacted]", reason, text)
            for secret in secrets:
                self.assertNotIn(secret, reason, text)
        kept = ["reading the secret store is not allowed", "the password policy is documented", "no token is needed here",
                "a secret: is not allowed", "passwd: file /etc/passwd is outside the task's paths", "mkdir -p /a/b is fine",
                "mysql -p fakedb asks for the password itself", "find . -perm 644 -print", "curl -u only with a colon: -u x"]
        for text in kept:
            real = "PreToolUse:Bash hook error: %s: pai-swarm guard: %s" % (hook, text)
            self.assertEqual(round_headless.refusal_of(real)[1][:len(text)], text[:round_headless.REFUSE_CUT], text)
        self.assertEqual(round_headless.mask_secrets("--token --other"), "[redacted] --other")  # the flag after it is kept

    def test_a_key_with_a_prefix_is_masked_and_a_timeout_the_run_cannot_wait_for_is_refused(self):
        """roundfixrev: {"client_secret": "x"}, access_token=..., db_password: ... behind a real-length hook command line; and
        --timeout above what Popen.communicate takes (2**31 ms) is refused before anything starts, not after claude has."""
        hook = "[/usr/bin/python3 -B /home/u/pai-run/swarm/round_guard.py bash --root /home/u/workers/R/lane" + " --extra /x" * 55 + "]"
        masked = {"""curl -d '{"client_secret": "fakeCS1234"}' x""": "fakeCS1234", """echo {"access_token":"fakeAT5678"}""": "fakeAT5678",
                  """{"db_password" : "fake db pw"}""": "fake db pw", "export OAUTH_ACCESS_TOKEN=fakeEV12": "fakeEV12",
                  "x-api-key: fakeXK9876": "fakeXK9876", "client_secret=fakeCQ4321": "fakeCQ4321"}
        for text, secret in masked.items():
            real = "PreToolUse:Bash hook error: %s: pai-swarm guard: cannot tell where this command writes (%s)" % (hook, text)
            reason = round_headless.refusal_of(real)[1]
            self.assertIn("[redacted]", reason, text)
            self.assertNotIn(secret, reason, text)
        for text in ("the client secret store is not allowed", "no access token: needed here", "db password policy: strict"):
            real = "PreToolUse:Bash hook error: %s: pai-swarm guard: %s" % (hook, text)
            self.assertEqual(round_headless.refusal_of(real)[1], text, text)
        for val in ("2147484", "1e7", "1e10", "1e300"):
            code, out, err = self.batch("alpha", extra=("--timeout", val))
            self.assertEqual(code, 2, val + out + err)
            self.assertIn("nothing was started", err)
            self.assertEqual(self.calls(), 0, val)
        self.behave(sleep=0)
        self.assertEqual(self.batch("alpha", extra=("--detach", "--timeout", "2000000", "--grace", "0"))[0], 0)

    def test_a_guard_refusal_behind_a_long_hook_command_line_is_counted(self):
        """The shape of a real run (12-08): claude puts the hook's whole command line before the guard's words, 400-700
        characters in; it is still one guard refusal, and a failed command that prints the same words is still none."""
        hook = "[/usr/bin/python3 -B /home/u/pai-run/swarm/round_guard.py bash --root /home/u/workers/R/lane" + " --extra /x" * 60 + "]"
        real = "PreToolUse:Bash hook error: %s: pai-swarm guard: `git apply` changes the working tree [Bash]" % hook
        self.assertGreater(real.index("pai-swarm guard:"), round_headless.REFUSE_HEAD)
        self.assertEqual(round_headless.refusal_of(real)[0], "guard")
        self.assertIn("`git apply` changes the working tree", round_headless.refusal_of(real)[1])
        self.assertIsNone(round_headless.refusal_of("Exit code 1\n" + real))
        self.assertIsNone(round_headless.refusal_of("PreToolUse:Bash hook error: " + hook + "\nTraceback: pai-swarm guard: crashed"))

    def test_a_failed_command_that_prints_the_refusal_words_is_not_a_refusal(self):
        def res(text):
            return json.dumps({"type": "user", "message": {"content": [{"type": "tool_result", "is_error": True, "content": text}]}})
        lines = [res("Exit code 1\nAssertionError: 'pai-swarm guard: `git push` is disabled' not found"),
                 res("Exit code 1\ngrep: auto mode classifier"),
                 res("Exit code 1\nthe docs say Permission to use X has been denied"),
                 res(GUARD), res(PERM), res(CLASSIFIER),
                 res("Permission for this action was denied by the Claude Code auto mode classifier. Reason: [x]")]
        got = round_headless.refusals_in(lines)
        self.assertEqual((got["guard"], got["permission"], got["classifier"]), (1, 1, 2), got)

    def test_refusal_counting_reads_only_error_results_and_survives_bad_lines(self):
        lines = ["", "not json", "[1]", '{"type": "user", "message": 5}', '{"type":"user","message":{"content":[7, {"type":"tool_result"}]}}',
                 json.dumps({"type": "user", "message": {"content": [{"type": "tool_result", "is_error": True,
                                                                        "content": [{"type": "text", "text": CLASSIFIER}]}]}})]
        got = round_headless.refusals_in(lines)
        self.assertEqual((got["guard"], got["permission"], got["classifier"]), (0, 0, 1))
        self.assertEqual(round_headless.refusals_in("")["first"], [])


if __name__ == "__main__":
    unittest.main()
